using System;

namespace MultiAudio.Core;

public static class AudioFiltering
{
    private static readonly string[] ExcludedKeywords = new[]
    {
        "CABLE",
        "VB-Audio",
        "FxSound",
        MultiAudioConstants.DeviceDisplayName,
        MultiAudioConstants.AppDisplayNameLegacy
    };

    /// <summary>
    /// Determines whether an audio endpoint should be excluded from routing.
    /// Excludes virtual loopback endpoints ("CABLE", "VB-Audio", "FxSound", "MultiCaster", "MultiAudio")
    /// or endpoints matching the capture device ID to avoid acoustic feedback loops.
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
        return deviceName.Contains(MultiAudioConstants.VbCableCaptureDefaultName, StringComparison.OrdinalIgnoreCase)
            || deviceName.Contains(MultiAudioConstants.CaptureDisplayName, StringComparison.OrdinalIgnoreCase)
            || (deviceName.Contains(MultiAudioConstants.AppDisplayNameLegacy, StringComparison.OrdinalIgnoreCase)
                && deviceName.Contains("Output", StringComparison.OrdinalIgnoreCase));
    }

    public static bool IsCableInput(string? deviceName)
    {
        if (string.IsNullOrWhiteSpace(deviceName)) return false;
        if (deviceName.Contains(MultiAudioConstants.VbCableRenderDefaultName, StringComparison.OrdinalIgnoreCase))
            return true;

        bool isLegacyOrBrand = deviceName.Contains(MultiAudioConstants.DeviceDisplayName, StringComparison.OrdinalIgnoreCase)
                            || deviceName.Contains(MultiAudioConstants.AppDisplayNameLegacy, StringComparison.OrdinalIgnoreCase);

        return isLegacyOrBrand && !deviceName.Contains("Output", StringComparison.OrdinalIgnoreCase);
    }
}
