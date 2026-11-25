using System;
using System.Diagnostics;

namespace MultiAudio.Core;

/// <summary>
/// Controls adaptive ring buffer targets per device type (wired vs. Bluetooth).
/// On underruns, steps up the target to prevent continuous starvation.
/// After sustained stability, slowly lowers the target with hysteresis.
/// </summary>
public class AdaptiveBufferTargetController
{
    public bool IsBluetooth { get; }
    public double BaseTargetMs { get; }
    public double FloorMs { get; }
    public double CapMs { get; }
    public double StepUpMs { get; } = 10.0;
    public double StepDownMs { get; } = 5.0;
    public double StabilityHysteresisSec { get; } = 30.0;

    private double _currentTargetMs;
    private long _lastUnderrunTimestamp;
    private long _lastStepDownTimestamp;

    public double CurrentTargetMs => _currentTargetMs;

    public AdaptiveBufferTargetController(bool isBluetooth, BufferProfile profile = BufferProfile.Balanced)
    {
        IsBluetooth = isBluetooth;

        if (isBluetooth)
        {
            // Bluetooth requires larger headroom due to 20-30ms packet jitter
            BaseTargetMs = profile == BufferProfile.Safe ? 80.0 : (profile == BufferProfile.Balanced ? 40.0 : 30.0);
            FloorMs = 30.0;
            CapMs = 100.0;
        }
        else
        {
            // Wired hardware endpoints can operate reliably at lower latency
            BaseTargetMs = profile == BufferProfile.Low ? 10.0 : (profile == BufferProfile.Balanced ? 20.0 : 40.0);
            FloorMs = 10.0;
            CapMs = 50.0;
        }

        _currentTargetMs = BaseTargetMs;
        _lastUnderrunTimestamp = Stopwatch.GetTimestamp();
        _lastStepDownTimestamp = _lastUnderrunTimestamp;
    }

    /// <summary>
    /// Called when an underrun event occurs to immediately adapt target upwards.
    /// </summary>
    public void RecordUnderrun()
    {
        _lastUnderrunTimestamp = Stopwatch.GetTimestamp();
        _currentTargetMs = Math.Min(CapMs, _currentTargetMs + StepUpMs);
    }

    /// <summary>
    /// Periodic check (e.g. called once per second) to step down target when stable.
    /// </summary>
    public void UpdateStability()
    {
        long now = Stopwatch.GetTimestamp();
        double secSinceUnderrun = (double)(now - _lastUnderrunTimestamp) / Stopwatch.Frequency;
        double secSinceLastStepDown = (double)(now - _lastStepDownTimestamp) / Stopwatch.Frequency;

        if (secSinceUnderrun >= StabilityHysteresisSec && secSinceLastStepDown >= StabilityHysteresisSec)
        {
            if (_currentTargetMs > FloorMs)
            {
                _currentTargetMs = Math.Max(FloorMs, _currentTargetMs - StepDownMs);
                _lastStepDownTimestamp = now;
            }
        }
    }

    public void Reset()
    {
        _currentTargetMs = BaseTargetMs;
        _lastUnderrunTimestamp = Stopwatch.GetTimestamp();
        _lastStepDownTimestamp = _lastUnderrunTimestamp;
    }
}
