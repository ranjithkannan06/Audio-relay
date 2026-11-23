using System;
using System.Linq;
using NAudio.CoreAudioApi;

namespace MultiAudio.App;

public class SetupCheckStatus
{
    public bool CableInputPresent { get; set; }
    public bool CableOutputPresent { get; set; }
    public bool CableInputIsDefault { get; set; }
    public bool SignalDetected { get; set; }
    public string DefaultDeviceName { get; set; } = "";
    public bool AllPassed => CableInputPresent && CableOutputPresent && CableInputIsDefault && SignalDetected;
}

public static class SetupChecker
{
    public static SetupCheckStatus RunChecks(bool existingSignalDetected = false)
    {
        var status = new SetupCheckStatus
        {
            SignalDetected = existingSignalDetected
        };

        try
        {
            using var enumerator = new MMDeviceEnumerator();

            // 1. Check CABLE Input (Render / Playback)
            try
            {
                var renderDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active);
                status.CableInputPresent = renderDevices.Any(d =>
                    d.FriendlyName.Contains("CABLE Input", StringComparison.OrdinalIgnoreCase) ||
                    d.FriendlyName.Contains("MultiAudio", StringComparison.OrdinalIgnoreCase));
            }
            catch
            {
                status.CableInputPresent = false;
            }

            // 2. Check CABLE Output (Capture / Recording)
            try
            {
                var captureDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Capture, DeviceState.Active);
                status.CableOutputPresent = captureDevices.Any(d =>
                    d.FriendlyName.Contains("CABLE Output", StringComparison.OrdinalIgnoreCase) ||
                    d.FriendlyName.Contains("MultiAudio", StringComparison.OrdinalIgnoreCase));
            }
            catch
            {
                status.CableOutputPresent = false;
            }

            // 3. Check if CABLE Input is Windows Default Output
            try
            {
                var defaultEndpoint = enumerator.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia);
                if (defaultEndpoint != null)
                {
                    status.DefaultDeviceName = defaultEndpoint.FriendlyName;
                    status.CableInputIsDefault = defaultEndpoint.FriendlyName.Contains("CABLE Input", StringComparison.OrdinalIgnoreCase) ||
                                                 defaultEndpoint.FriendlyName.Contains("MultiAudio", StringComparison.OrdinalIgnoreCase);
                }
            }
            catch
            {
                status.CableInputIsDefault = false;
            }
        }
        catch
        {
            // If CoreAudioApi fails on test runner or environment
        }

        return status;
    }
}
