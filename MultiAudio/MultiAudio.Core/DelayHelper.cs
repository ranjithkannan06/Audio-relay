using System;

namespace MultiAudio.Core;

public static class DelayHelper
{
    public const double MinDelayMs = 0.0;
    public const double MaxDelayMs = 5000.0;

    /// <summary>
    /// Converts delay in milliseconds to exact audio frames at given sample rate.
    /// </summary>
    public static int DelayMsToFrames(double delayMs, int sampleRate)
    {
        if (delayMs <= 0 || sampleRate <= 0) return 0;
        double clampedMs = Math.Clamp(delayMs, MinDelayMs, MaxDelayMs);
        return (int)Math.Round(clampedMs * sampleRate / 1000.0);
    }

    /// <summary>
    /// Converts audio frames to delay in milliseconds.
    /// </summary>
    public static double FramesToDelayMs(int frames, int sampleRate)
    {
        if (frames <= 0 || sampleRate <= 0) return 0.0;
        return (frames * 1000.0) / sampleRate;
    }

    /// <summary>
    /// Calculates the change in frames between two delay values.
    /// </summary>
    public static int CalculateFrameDelta(double oldDelayMs, double newDelayMs, int sampleRate)
    {
        int oldFrames = DelayMsToFrames(oldDelayMs, sampleRate);
        int newFrames = DelayMsToFrames(newDelayMs, sampleRate);
        return newFrames - oldFrames;
    }
}
