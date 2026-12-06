using System;
using System.Linq;
using MultiAudio.Core;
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

            // 1. Check virtual render endpoint (CABLE Input / MultiCaster / MultiAudio)
            try
            {
                var renderDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active);
                status.CableInputPresent = renderDevices.Any(d => AudioFiltering.IsCableInput(d.FriendlyName));
            }
            catch
            {
                status.CableInputPresent = false;
            }

            // 2. Check virtual capture endpoint (CABLE Output / MultiCaster Output)
            try
            {
                var captureDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Capture, DeviceState.Active);
                status.CableOutputPresent = captureDevices.Any(d => AudioFiltering.IsCableOutput(d.FriendlyName));
            }
            catch
            {
                status.CableOutputPresent = false;
            }

            // 3. Check if virtual render endpoint is Windows Default Output
            try
            {
                using var defaultEndpoint = enumerator.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia);
                if (defaultEndpoint != null)
                {
                    status.DefaultDeviceName = defaultEndpoint.FriendlyName;
                    status.CableInputIsDefault = AudioFiltering.IsCableInput(defaultEndpoint.FriendlyName);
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
