using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Principal;
using Microsoft.Win32;
using NAudio.CoreAudioApi;
using MultiAudio.Core;

namespace MultiAudio.App;

public static class EndpointRenamer
{
    private const string FriendlyNamePropKey = "{a45c254e-df1c-4efd-8020-67d146a850e0},14";
    private const string InterfaceNamePropKey = "{a45c254e-df1c-4efd-8020-67d146a850e0},2";
    private const string DeviceDescPropKey = "{b3f8fa53-0004-438e-9003-51a46e139bfc},6";

    public static bool IsAdministrator()
    {
        using var identity = WindowsIdentity.GetCurrent();
        var principal = new WindowsPrincipal(identity);
        return principal.IsInRole(WindowsBuiltInRole.Administrator);
    }

    public static bool TryRenameEndpoints(string newRenderName = MultiAudioConstants.DeviceDisplayName, string newCaptureName = MultiAudioConstants.CaptureDisplayName)
    {
        if (!IsAdministrator())
        {
            return RequestElevatedRename();
        }

        bool renderRenamed = RenameEndpoint(DataFlow.Render, "CABLE Input", newRenderName);
        bool captureRenamed = RenameEndpoint(DataFlow.Capture, "CABLE Output", newCaptureName);
        return renderRenamed || captureRenamed;
    }

    public static bool RenameEndpointsElevated() => TryRenameEndpoints();
    public static bool RestoreEndpointsElevated() => TryRestoreEndpoints();

    public static bool TryRestoreEndpoints()
    {
        if (!IsAdministrator())
        {
            return RequestElevatedRestore();
        }

        bool renderRestored = RestoreEndpoint(DataFlow.Render, "CABLE Input");
        bool captureRestored = RestoreEndpoint(DataFlow.Capture, "CABLE Output");
        return renderRestored || captureRestored;
    }

    private static bool RequestElevatedRename()
    {
        try
        {
            var psi = new ProcessStartInfo
            {
                FileName = Environment.ProcessPath ?? "MultiAudio.exe",
                Arguments = "--rename-endpoints",
                Verb = "runas",
                UseShellExecute = true,
                WindowStyle = ProcessWindowStyle.Hidden
            };
            using var proc = Process.Start(psi);
            proc?.WaitForExit();
            return proc != null && proc.ExitCode == 0;
        }
        catch
        {
            return false;
        }
    }

    private static bool RequestElevatedRestore()
    {
        try
        {
            var psi = new ProcessStartInfo
            {
                FileName = Environment.ProcessPath ?? "MultiAudio.exe",
                Arguments = "--restore-endpoints",
                Verb = "runas",
                UseShellExecute = true,
                WindowStyle = ProcessWindowStyle.Hidden
            };
            using var proc = Process.Start(psi);
            proc?.WaitForExit();
            return proc != null && proc.ExitCode == 0;
        }
        catch
        {
            return false;
        }
    }

    private static bool RenameEndpoint(DataFlow dataFlow, string expectedDefaultName, string newName)
    {
        string subKeyPath = dataFlow == DataFlow.Render
            ? @"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
            : @"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture";

        try
        {
            using var rootKey = Registry.LocalMachine.OpenSubKey(subKeyPath, writable: true);
            if (rootKey == null) return false;

            foreach (var subKeyName in rootKey.GetSubKeyNames())
            {
                using var propsKey = rootKey.OpenSubKey($@"{subKeyName}\Properties", writable: true);
                if (propsKey == null) continue;

                string? desc = propsKey.GetValue(DeviceDescPropKey) as string;
                string? ifaceName = propsKey.GetValue(InterfaceNamePropKey) as string;

                // Strict safety check: must be 2-channel VB-Audio Virtual Cable (never touch 16ch or other drivers)
                if (desc != null && desc.Contains("VB-Audio Virtual Cable", StringComparison.OrdinalIgnoreCase) &&
                    ifaceName != null && ifaceName.Contains(expectedDefaultName, StringComparison.OrdinalIgnoreCase))
                {
                    propsKey.SetValue(FriendlyNamePropKey, newName, RegistryValueKind.String);
                    return true;
                }
            }
        }
        catch { }
        return false;
    }

    private static bool RestoreEndpoint(DataFlow dataFlow, string expectedDefaultName)
    {
        string subKeyPath = dataFlow == DataFlow.Render
            ? @"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
            : @"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture";

        try
        {
            using var rootKey = Registry.LocalMachine.OpenSubKey(subKeyPath, writable: true);
            if (rootKey == null) return false;

            foreach (var subKeyName in rootKey.GetSubKeyNames())
            {
                using var propsKey = rootKey.OpenSubKey($@"{subKeyName}\Properties", writable: true);
                if (propsKey == null) continue;

                string? desc = propsKey.GetValue(DeviceDescPropKey) as string;
                string? ifaceName = propsKey.GetValue(InterfaceNamePropKey) as string;

                if (desc != null && desc.Contains("VB-Audio Virtual Cable", StringComparison.OrdinalIgnoreCase) &&
                    ifaceName != null && ifaceName.Contains(expectedDefaultName, StringComparison.OrdinalIgnoreCase))
                {
                    try { propsKey.DeleteValue(FriendlyNamePropKey, throwOnMissingValue: false); } catch { }
                    return true;
                }
            }
        }
        catch { }
        return false;
    }
}
