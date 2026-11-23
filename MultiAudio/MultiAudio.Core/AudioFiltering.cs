using System;

namespace MultiAudio.Core;

public static class AudioFiltering
{
    private static readonly string[] ExcludedKeywords = new[]
    {
        "CABLE",
        "VB-Audio",
        "FxSound"
    };

    /// <summary>
    /// Determines whether an audio endpoint should be excluded from routing.
    /// Excludes endpoints containing "CABLE", "VB-Audio", "FxSound" (case-insensitive)
    /// or matching the capture device ID.
    /// </summary>
    public static bool ShouldExcludeEndpoint(string? deviceName, string? deviceId, string? captureDeviceId = null)
    {
        if (string.IsNullOrWhiteSpace(deviceName))
            return true;

        if (!string.IsNullOrEmpty(captureDeviceId) && 
            string.Equals(deviceId, captureDeviceId, StringComparison.OrdinalIgnoreCase))
        {
            return true;
        }

        foreach (var keyword in ExcludedKeywords)
        {
            if (deviceName.Contains(keyword, StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
        }

        return false;
    }

    public static bool IsCableOutput(string? deviceName)
    {
        if (string.IsNullOrWhiteSpace(deviceName)) return false;
        return deviceName.Contains("CABLE Output", StringComparison.OrdinalIgnoreCase);
    }

    public static bool IsCableInput(string? deviceName)
    {
        if (string.IsNullOrWhiteSpace(deviceName)) return false;
        return deviceName.Contains("CABLE Input", StringComparison.OrdinalIgnoreCase);
    }
}
