using System;
using System.Diagnostics;

namespace MultiAudio.Core;

public enum ServoCoarseAction
{
    None = 0,
    DropExcess = 1,
    InsertSilence = 2
}

/// <summary>
/// Two-stage latency servo controller:
/// - Coarse Stage: crossfaded skip/insert when |error| > 20ms (down to within +/-5ms), rate-limited to 250ms.
/// - Fine Stage: PI controller on resample ratio hard-clamped to +/-300 ppm with anti-windup.
/// Detects standing queues (|e| > 20ms for > 2s) and triggers coarse skip if clamped for > 5s.
/// </summary>
public class LatencyServo
{
    public const double DefaultCoarseThresholdMs = 20.0;
    public const double TargetToleranceMs = 5.0;
    public const double CoarseRateLimitSec = 0.250; // 250ms
    public const double MaxPpm = 300.0;
    public const double ClampTimeoutSec = 5.0;
    public const double StandingQueueThresholdSec = 2.0;

    // PI gains: tuned for agile clock drift tracking and zero steady-state error
    public double Kp { get; set; } = 20.0;
    public double Ki { get; set; } = 15.0;
    public double CoarseThresholdMs { get; set; } = DefaultCoarseThresholdMs;

    private double _integral;
    private long _lastCoarseSkipTimestamp;
    private long _clampStartTimestamp;
    private long _standingQueueStartTimestamp;
    private long _skipEvents;
    private bool _isStandingQueue;

    public double CurrentPpm { get; private set; }
    public double LastErrorMs { get; private set; }
    public long SkipEvents => _skipEvents;
    public bool IsStandingQueue => _isStandingQueue;
    public bool IsClamped => Math.Abs(CurrentPpm) >= (MaxPpm - 0.1);

    public LatencyServo()
    {
        Reset();
    }

    /// <summary>
    /// Evaluates the servo given current queued ms, desired target ms, and elapsed seconds.
    /// Returns the effective sample rate and any required coarse action with sample frame delta.
    /// </summary>
    public (double EffectiveRate, ServoCoarseAction Action, int FrameDelta) Update(
        double queuedMs,
        double desiredQueueMs,
        double baseSampleRate,
        double dtSec)
    {
        double errorMs = queuedMs - desiredQueueMs;
        LastErrorMs = errorMs;
        long now = Stopwatch.GetTimestamp();

        // 1. Standing Queue Detection (|e| > 20ms for > 2 seconds)
        if (Math.Abs(errorMs) > CoarseThresholdMs)
        {
            if (_standingQueueStartTimestamp == 0)
            {
                _standingQueueStartTimestamp = now;
            }
            else
            {
                double durationSec = (double)(now - _standingQueueStartTimestamp) / Stopwatch.Frequency;
                if (durationSec >= StandingQueueThresholdSec)
                {
                    _isStandingQueue = true;
                }
            }
        }
        else
        {
            _standingQueueStartTimestamp = 0;
            _isStandingQueue = false;
        }

        // 2. Check Coarse Trigger: |error| > 20ms OR (clamped for > 5 seconds and |error| > 5ms)
        bool coarseDueToError = Math.Abs(errorMs) > CoarseThresholdMs;
        bool coarseDueToProlongedClamp = false;

        if (IsClamped && Math.Abs(errorMs) > TargetToleranceMs)
        {
            if (_clampStartTimestamp == 0)
            {
                _clampStartTimestamp = now;
            }
            else
            {
                double clampDuration = (double)(now - _clampStartTimestamp) / Stopwatch.Frequency;
                if (clampDuration >= ClampTimeoutSec)
                {
                    coarseDueToProlongedClamp = true;
                }
            }
        }
        else
        {
            _clampStartTimestamp = 0;
        }

        ServoCoarseAction action = ServoCoarseAction.None;
        int frameDelta = 0;

        double timeSinceLastSkip = _lastCoarseSkipTimestamp == 0
            ? 999.0
            : (double)(now - _lastCoarseSkipTimestamp) / Stopwatch.Frequency;

        if ((coarseDueToError || coarseDueToProlongedClamp) && timeSinceLastSkip >= CoarseRateLimitSec)
        {
            _lastCoarseSkipTimestamp = now;
            _skipEvents++;
            _clampStartTimestamp = 0;
            _integral = 0; // reset PI accumulator on coarse correction

            // Drain/insert down to within target window (bring error down to 0)
            double framesToAdjust = Math.Round((Math.Abs(errorMs) * baseSampleRate) / 1000.0);
            frameDelta = Math.Max(1, (int)framesToAdjust);

            if (errorMs > 0)
            {
                action = ServoCoarseAction.DropExcess;
            }
            else
            {
                action = ServoCoarseAction.InsertSilence;
            }
        }

        // 3. Fine PI Resampler Control
        // Anti-windup integration: only accumulate if not clamped in the error direction
        double pTerm = Kp * errorMs;
        bool canIntegrate = !(CurrentPpm >= MaxPpm && errorMs > 0) && !(CurrentPpm <= -MaxPpm && errorMs < 0);
        if (canIntegrate && dtSec > 0 && dtSec < 1.0)
        {
            _integral += Ki * errorMs * dtSec;
            // Bound integral to avoid windup
            _integral = Math.Clamp(_integral, -MaxPpm, MaxPpm);
        }

        CurrentPpm = Math.Clamp(pTerm + _integral, -MaxPpm, MaxPpm);

        double effectiveRate = baseSampleRate * (1.0 + CurrentPpm / 1_000_000.0);
        return (effectiveRate, action, frameDelta);
    }

    public void Reset()
    {
        _integral = 0;
        CurrentPpm = 0;
        LastErrorMs = 0;
        _clampStartTimestamp = 0;
        _standingQueueStartTimestamp = 0;
        _isStandingQueue = false;
        _lastCoarseSkipTimestamp = 0;
    }

    public void ResetStats()
    {
        _skipEvents = 0;
    }
}
