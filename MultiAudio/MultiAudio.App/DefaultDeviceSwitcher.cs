using System;
using System.Diagnostics;
using System.Linq;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using NAudio.CoreAudioApi;

namespace MultiAudio.App;

public enum ERole : uint
{
    eConsole = 0,
    eMultimedia = 1,
    eCommunications = 2
}

[ComImport, Guid("870C65BB-6CEF-4309-842D-05524380BBE0")]
internal class CPolicyConfigClientVista { }

[ComImport, Guid("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9")]
internal class CPolicyConfigClientModern { }

[ComImport, Guid("F8679F50-850A-412F-BC75-011F07C0E758"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
internal interface IPolicyConfigVista
{
    [PreserveSig] int GetMixFormat(string wszDeviceId, IntPtr pWaveFormatEx);
    [PreserveSig] int GetDeviceFormat(string wszDeviceId, int bDefault, IntPtr pWaveFormatEx);
    [PreserveSig] int ResetDeviceFormat(string wszDeviceId);
    [PreserveSig] int SetDeviceFormat(string wszDeviceId, IntPtr pEndpointFormat, IntPtr pMixFormat);
    [PreserveSig] int GetProcessingPeriod(string wszDeviceId, int bDefault, IntPtr pmftDefaultPeriod, IntPtr pmftMinimumPeriod);
    [PreserveSig] int SetProcessingPeriod(string wszDeviceId, IntPtr pmftPeriod);
    [PreserveSig] int GetShareMode(string wszDeviceId, IntPtr pMode);
    [PreserveSig] int SetShareMode(string wszDeviceId, IntPtr mode);
    [PreserveSig] int GetPropertyValue(string wszDeviceId, IntPtr key, IntPtr pv);
    [PreserveSig] int SetPropertyValue(string wszDeviceId, IntPtr key, IntPtr pv);
    [PreserveSig] int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string wszDeviceId, ERole eRole);
    [PreserveSig] int SetEndpointVisibility(string wszDeviceId, int bVisible);
}

[ComImport, Guid("F8679F50-850A-41CF-9C72-430F290290C8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
internal interface IPolicyConfigModern
{
    [PreserveSig] int GetMixFormat(string wszDeviceId, IntPtr pWaveFormatEx);
    [PreserveSig] int GetDeviceFormat(string wszDeviceId, int bDefault, IntPtr pWaveFormatEx);
    [PreserveSig] int ResetDeviceFormat(string wszDeviceId);
    [PreserveSig] int SetDeviceFormat(string wszDeviceId, IntPtr pEndpointFormat, IntPtr pMixFormat);
    [PreserveSig] int GetProcessingPeriod(string wszDeviceId, int bDefault, IntPtr pmftDefaultPeriod, IntPtr pmftMinimumPeriod);
    [PreserveSig] int SetProcessingPeriod(string wszDeviceId, IntPtr pmftPeriod);
    [PreserveSig] int GetShareMode(string wszDeviceId, IntPtr pMode);
    [PreserveSig] int SetShareMode(string wszDeviceId, IntPtr mode);
    [PreserveSig] int GetPropertyValue(string wszDeviceId, IntPtr key, IntPtr pv);
    [PreserveSig] int SetPropertyValue(string wszDeviceId, IntPtr key, IntPtr pv);
    [PreserveSig] int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string wszDeviceId, ERole eRole);
    [PreserveSig] int SetEndpointVisibility(string wszDeviceId, int bVisible);
}

public static class DefaultDeviceSwitcher
{
    private const string MultiAudioRegistryPath = @"Software\MultiAudio";
    private const string PreviousDefaultValueName = "PreviousDefaultDevice";
    private const string RestoreOnExitValueName = "RestorePreviousOutputOnExit";

    /// <summary>
    /// Setting: "Restore previous output when MultiAudio exits" (boolean, default ON).
    /// Stored in Registry HKCU\Software\MultiAudio.
    /// </summary>
    public static bool RestoreOnExit
    {
        get
        {
            try
            {
                using var key = Registry.CurrentUser.OpenSubKey(MultiAudioRegistryPath, false);
                if (key == null) return true; // Default ON
                var val = key.GetValue(RestoreOnExitValueName);
                if (val is int intVal) return intVal != 0;
                return true;
            }
            catch
            {
                return true;
            }
        }
        set
        {
            try
            {
                using var key = Registry.CurrentUser.CreateSubKey(MultiAudioRegistryPath);
                key?.SetValue(RestoreOnExitValueName, value ? 1 : 0, RegistryValueKind.DWord);
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DefaultDeviceSwitcher] Failed to set RestoreOnExit: {ex.Message}");
            }
        }
    }

    /// <summary>
    /// Makes CABLE Input the default Windows render endpoint for Console, Multimedia,
    /// and Communications. Saves previous default device ID to registry beforehand.
    /// Returns true on success; on failure, falls back to opening ms-settings:sound and returns false.
    /// </summary>
    public static bool MakeCableInputDefault()
    {
        try
        {
            using var enumerator = new MMDeviceEnumerator();

            // 1. Save current default render endpoint ID to registry BEFORE switching
            try
            {
                var currentDefault = enumerator.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia);
                if (currentDefault != null)
                {
                    bool isAlreadyCable = currentDefault.FriendlyName.Contains("CABLE Input", StringComparison.OrdinalIgnoreCase) ||
                                          currentDefault.FriendlyName.Contains("MultiAudio", StringComparison.OrdinalIgnoreCase);

                    if (!isAlreadyCable)
                    {
                        SavePreviousDefaultDevice(currentDefault.ID);
                    }
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DefaultDeviceSwitcher] Failed saving current default device: {ex.Message}");
            }

            // 2. Find MMDevice for "CABLE Input"
            var renderDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active);
            var cableDevice = renderDevices.FirstOrDefault(d =>
                d.FriendlyName.Contains("CABLE Input", StringComparison.OrdinalIgnoreCase) ||
                d.FriendlyName.Contains("MultiAudio", StringComparison.OrdinalIgnoreCase));

            if (cableDevice == null)
            {
                Debug.WriteLine("[DefaultDeviceSwitcher] CABLE Input endpoint not found.");
                OpenSoundSettings();
                return false;
            }

            // 3. SetDefaultEndpoint for Console, Multimedia, and Communications
            bool successConsole = SetDefaultEndpointForRole(cableDevice.ID, ERole.eConsole);
            bool successMultimedia = SetDefaultEndpointForRole(cableDevice.ID, ERole.eMultimedia);
            bool successCommunications = SetDefaultEndpointForRole(cableDevice.ID, ERole.eCommunications);

            if (!successConsole && !successMultimedia && !successCommunications)
            {
                Debug.WriteLine("[DefaultDeviceSwitcher] Failed setting default endpoint via COM.");
                OpenSoundSettings();
                return false;
            }

            return true;
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"[DefaultDeviceSwitcher] MakeCableInputDefault exception: {ex.Message}");
            OpenSoundSettings();
            return false;
        }
    }

    /// <summary>
    /// Restores the previously saved default device across Console, Multimedia, and Communications roles.
    /// </summary>
    public static bool RestorePreviousDefault()
    {
        try
        {
            string? prevId = GetSavedPreviousDefaultDevice();
            if (string.IsNullOrWhiteSpace(prevId))
            {
                Debug.WriteLine("[DefaultDeviceSwitcher] No previous default device saved.");
                return false;
            }

            using var enumerator = new MMDeviceEnumerator();

            // Verify device exists and is available
            try
            {
                var dev = enumerator.GetDevice(prevId);
                if (dev == null)
                {
                    Debug.WriteLine($"[DefaultDeviceSwitcher] Saved device ID {prevId} not found in MMDeviceEnumerator.");
                    return false;
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DefaultDeviceSwitcher] Device validation error: {ex.Message}");
                return false;
            }

            bool c1 = SetDefaultEndpointForRole(prevId, ERole.eConsole);
            bool c2 = SetDefaultEndpointForRole(prevId, ERole.eMultimedia);
            bool c3 = SetDefaultEndpointForRole(prevId, ERole.eCommunications);

            return c1 || c2 || c3;
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"[DefaultDeviceSwitcher] RestorePreviousDefault exception: {ex.Message}");
            return false;
        }
    }

    public static string? GetSavedPreviousDefaultDevice()
    {
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(MultiAudioRegistryPath, false);
            return key?.GetValue(PreviousDefaultValueName) as string;
        }
        catch
        {
            return null;
        }
    }

    private static void SavePreviousDefaultDevice(string deviceId)
    {
        try
        {
            using var key = Registry.CurrentUser.CreateSubKey(MultiAudioRegistryPath);
            key?.SetValue(PreviousDefaultValueName, deviceId, RegistryValueKind.String);
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"[DefaultDeviceSwitcher] SavePreviousDefaultDevice failed: {ex.Message}");
        }
    }

    private static bool SetDefaultEndpointForRole(string deviceId, ERole role)
    {
        object? comObj = null;

        // Try Vista/7 CLSID {870C65BB-6CEF-4309-842D-05524380BBE0} first
        try
        {
            comObj = new CPolicyConfigClientVista();
        }
        catch
        {
            // Fall back to Modern CLSID {870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}
            try
            {
                comObj = new CPolicyConfigClientModern();
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DefaultDeviceSwitcher] Failed instantiating COM client: {ex.Message}");
                return false;
            }
        }

        if (comObj == null) return false;

        try
        {
            if (comObj is IPolicyConfigModern modern)
            {
                int hr = modern.SetDefaultEndpoint(deviceId, role);
                return hr == 0;
            }

            if (comObj is IPolicyConfigVista vista)
            {
                int hr = vista.SetDefaultEndpoint(deviceId, role);
                return hr == 0;
            }

            // Direct IID query fallback for {F8679F50-850A-412F-BC75-011F07C0E758}
            IntPtr pUnk = Marshal.GetIUnknownForObject(comObj);
            try
            {
                Guid iidVista = new Guid("F8679F50-850A-412F-BC75-011F07C0E758");
                if (Marshal.QueryInterface(pUnk, ref iidVista, out IntPtr ppv) == 0 && ppv != IntPtr.Zero)
                {
                    try
                    {
                        var iface = (IPolicyConfigVista)Marshal.GetObjectForIUnknown(ppv);
                        return iface.SetDefaultEndpoint(deviceId, role) == 0;
                    }
                    finally
                    {
                        Marshal.Release(ppv);
                    }
                }

                Guid iidModern = new Guid("F8679F50-850A-41CF-9C72-430F290290C8");
                if (Marshal.QueryInterface(pUnk, ref iidModern, out ppv) == 0 && ppv != IntPtr.Zero)
                {
                    try
                    {
                        var iface = (IPolicyConfigModern)Marshal.GetObjectForIUnknown(ppv);
                        return iface.SetDefaultEndpoint(deviceId, role) == 0;
                    }
                    finally
                    {
                        Marshal.Release(ppv);
                    }
                }
            }
            finally
            {
                Marshal.Release(pUnk);
            }
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"[DefaultDeviceSwitcher] SetDefaultEndpoint invocation error: {ex.Message}");
        }

        return false;
    }

    public static void OpenSoundSettings()
    {
        try
        {
            Process.Start(new ProcessStartInfo
            {
                FileName = "ms-settings:sound",
                UseShellExecute = true
            });
        }
        catch { }
    }
}
