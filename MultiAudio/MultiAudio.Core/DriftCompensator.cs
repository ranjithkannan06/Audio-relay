using System;
using System.Diagnostics;

namespace MultiAudio.Core;

/// <summary>
/// Adapts resampler ratios dynamically based on ring buffer fill percentage within +/- 100 ppm
/// to maintain ~50% buffer fill over long sessions.
/// Detects persistent buffer starvation and signals 'Starved' state if clamped for > 3s.
/// </summary>
public class DriftCompensator
{
    public const double MaxPpm = 100.0;
    public const double TargetFillFraction = 0.50; // 50% target fill
    public const double ClampedStarvedDurationSec = 3.0; // 3 seconds threshold

    private readonly double _alpha;
    private double _ewmaFill = TargetFillFraction;

    private long _clampStartTimestamp;
    private bool _isStarved;

    public double CurrentFill { get; private set; } = TargetFillFraction;
    public double EwmaFill => _ewmaFill;
    public double CurrentDriftPpm { get; private set; }
    public bool IsStarved => _isStarved;

    public DriftCompensator(double alpha = 0.005)
    {
        _alpha = Math.Clamp(alpha, 0.0001, 1.0);
    }

    /// <summary>
    /// Computes PPM offset from fill fraction, strictly clamped to [-100, +100] ppm.
    /// </summary>
    public static double CalculatePpm(double fillFraction, double targetFill = TargetFillFraction, double gain = 500.0)
    {
        double error = fillFraction - targetFill;
        return Math.Clamp(error * gain, -MaxPpm, MaxPpm);
    }

    /// <summary>
    /// Computes effective source sample rate for WdlResampler given base rate and PPM.
    /// When buffer fill is higher than target, positive PPM slightly increases effective source rate,
    /// instructing resampler to consume more samples from ring buffer to drain it back to target.
    /// </summary>
    public static double CalculateEffectiveSourceRate(double baseSourceRate, double ppm)
    {
        return baseSourceRate * (1.0 + ppm / 1_000_000.0);
    }

    /// <summary>
    /// Updates smoothed buffer fill, computes effective source rate, and tracks starvation.
    /// </summary>
    public double Update(float instantaneousFillFraction, double baseSourceRate)
    {
        CurrentFill = Math.Clamp(instantaneousFillFraction, 0.0, 1.0);
        _ewmaFill = _alpha * CurrentFill + (1.0 - _alpha) * _ewmaFill;
        CurrentDriftPpm = CalculatePpm(_ewmaFill, TargetFillFraction);

        // Starvation tracking: clamped at negative limit with severe underfill
        if (CurrentDriftPpm <= -MaxPpm + 0.1 && _ewmaFill < 0.35)
        {
            if (_clampStartTimestamp == 0)
            {
                _clampStartTimestamp = Stopwatch.GetTimestamp();
            }
            else
            {
                double durationSec = (double)(Stopwatch.GetTimestamp() - _clampStartTimestamp) / Stopwatch.Frequency;
                if (durationSec >= ClampedStarvedDurationSec)
                {
                    _isStarved = true;
                }
            }
        }
        else if (_ewmaFill >= 0.40)
        {
            _clampStartTimestamp = 0;
            _isStarved = false;
        }

        return CalculateEffectiveSourceRate(baseSourceRate, CurrentDriftPpm);
    }

    public void Reset()
    {
        _ewmaFill = TargetFillFraction;
        CurrentFill = TargetFillFraction;
        CurrentDriftPpm = 0.0;
        _clampStartTimestamp = 0;
        _isStarved = false;
    }
}
