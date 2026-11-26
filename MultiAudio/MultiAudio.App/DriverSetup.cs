using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net.Http;
using System.Security.Cryptography.X509Certificates;
using System.Threading;
using NAudio.CoreAudioApi;

namespace MultiAudio.App;

public enum DriverInstallResult
{
    Success = 0,
    Failed = 2,
    RestartRequired = 3
}

public static class DriverSetup
{
    public const string VbCableDownloadUrl = "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack43.zip";
    public const string VbCableWebsiteUrl = "https://vb-audio.com/Cable/";

    /// <summary>
    /// Detects whether CABLE Input (Render) and CABLE Output (Capture) endpoints exist
    /// in MMDeviceEnumerator and are in Active state.
    /// </summary>
    public static bool CheckDriver()
    {
        try
        {
            using var enumerator = new MMDeviceEnumerator();

            var renderDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active);
            bool cableInputPresent = renderDevices.Any(d =>
                d.FriendlyName.Contains("CABLE Input", StringComparison.OrdinalIgnoreCase) ||
                d.FriendlyName.Contains("MultiAudio", StringComparison.OrdinalIgnoreCase));

            var captureDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Capture, DeviceState.Active);
            bool cableOutputPresent = captureDevices.Any(d =>
                d.FriendlyName.Contains("CABLE Output", StringComparison.OrdinalIgnoreCase) ||
                d.FriendlyName.Contains("MultiAudio", StringComparison.OrdinalIgnoreCase));

            return cableInputPresent && cableOutputPresent;
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"[DriverSetup] CheckDriver exception: {ex.Message}");
            return false;
        }
    }

    /// <summary>
    /// Downloads VB-CABLE driver pack, validates Authenticode signature,
    /// extracts, and launches the elevated installer with a visible UI.
    /// </summary>
    public static DriverInstallResult InstallDriver()
    {
        string tempDir = Path.Combine(Path.GetTempPath(), "MultiAudioDriverSetup");
        string zipPath = Path.Combine(tempDir, "VBCABLE_Driver_Pack43.zip");
        string setupExePath = Path.Combine(tempDir, "VBCABLE_Setup_x64.exe");

        try
        {
            Directory.CreateDirectory(tempDir);

            // 0. Check for offline driver pack in app or working directory first
            string? localZip = null;
            try
            {
                localZip = Directory.GetFiles(AppDomain.CurrentDomain.BaseDirectory, "VBCABLE_Driver_Pack*.zip").FirstOrDefault()
                    ?? Directory.GetFiles(Environment.CurrentDirectory, "VBCABLE_Driver_Pack*.zip").FirstOrDefault();
            }
            catch { }

            if (!string.IsNullOrEmpty(localZip) && File.Exists(localZip))
            {
                File.Copy(localZip, zipPath, overwrite: true);
            }
            else
            {
                // 1. Download VB-CABLE driver pack over HTTPS
                try
                {
                    using var httpClient = new HttpClient { Timeout = TimeSpan.FromSeconds(60) };
                    using var response = httpClient.GetAsync(VbCableDownloadUrl).GetAwaiter().GetResult();
                    response.EnsureSuccessStatusCode();

                    using var fs = new FileStream(zipPath, FileMode.Create, FileAccess.Write, FileShare.None);
                    response.Content.CopyToAsync(fs).GetAwaiter().GetResult();
                }
                catch (Exception ex)
                {
                    Debug.WriteLine($"[DriverSetup] Download failed: {ex.Message}");
                    OpenWebsiteFallback();
                    return DriverInstallResult.Failed;
                }
            }

            // 2. Validate zip archive contains VBCABLE_Setup_x64.exe
            try
            {
                using var archive = ZipFile.OpenRead(zipPath);
                bool hasSetupExe = archive.Entries.Any(e =>
                    string.Equals(e.Name, "VBCABLE_Setup_x64.exe", StringComparison.OrdinalIgnoreCase));

                if (!hasSetupExe)
                {
                    Debug.WriteLine("[DriverSetup] Zip archive does not contain VBCABLE_Setup_x64.exe");
                    OpenWebsiteFallback();
                    return DriverInstallResult.Failed;
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DriverSetup] Zip validation failed: {ex.Message}");
                OpenWebsiteFallback();
                return DriverInstallResult.Failed;
            }

            // 3. Extract contents to temp folder
            try
            {
                ZipFile.ExtractToDirectory(zipPath, tempDir, overwriteFiles: true);
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DriverSetup] Extraction failed: {ex.Message}");
                if (!File.Exists(setupExePath))
                {
                    OpenWebsiteFallback();
                    return DriverInstallResult.Failed;
                }
            }

            if (!File.Exists(setupExePath))
            {
                OpenWebsiteFallback();
                return DriverInstallResult.Failed;
            }

            // 4. Authenticode validation BEFORE launching: verify publisher is VB-Audio Software / Vincent Burel
            try
            {
#pragma warning disable SYSLIB0057
                using var cert = X509Certificate.CreateFromSignedFile(setupExePath);
#pragma warning restore SYSLIB0057
                string subject = cert.Subject ?? string.Empty;
                string issuer = cert.Issuer ?? string.Empty;

                bool isVbAudio = subject.Contains("VB-Audio", StringComparison.OrdinalIgnoreCase) ||
                                 subject.Contains("Vincent Burel", StringComparison.OrdinalIgnoreCase) ||
                                 issuer.Contains("VB-Audio", StringComparison.OrdinalIgnoreCase) ||
                                 issuer.Contains("Vincent Burel", StringComparison.OrdinalIgnoreCase);

                if (!isVbAudio)
                {
                    Debug.WriteLine($"[DriverSetup] Authenticode verification failed. Subject: {subject}, Issuer: {issuer}");
                    return DriverInstallResult.Failed;
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DriverSetup] Authenticode check threw exception: {ex.Message}");
                return DriverInstallResult.Failed;
            }

            // 5. Launch VBCABLE_Setup_x64.exe elevated with normal visible window
            Process? installerProcess;
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = setupExePath,
                    WorkingDirectory = tempDir,
                    Verb = "runas",
                    UseShellExecute = true,
                    WindowStyle = ProcessWindowStyle.Normal
                };

                installerProcess = Process.Start(psi);
                if (installerProcess == null)
                {
                    return DriverInstallResult.Failed;
                }
            }
            catch (Exception ex)
            {
                // Elevation cancelled by user or launch error
                Debug.WriteLine($"[DriverSetup] Failed to launch installer: {ex.Message}");
                return DriverInstallResult.Failed;
            }

            // 6. Wait for installer exit or user completion
            try
            {
                installerProcess.WaitForExit();
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DriverSetup] WaitForExit failed: {ex.Message}");
                return DriverInstallResult.Failed;
            }

            // Allow brief settling time for Windows PnP audio endpoint enumeration
            Thread.Sleep(1500);

            // 7. Re-check devices to determine if reboot is required
            bool installed = CheckDriver();
            if (installed)
            {
                return DriverInstallResult.Success; // Exit code 0
            }
            else
            {
                return DriverInstallResult.RestartRequired; // Exit code 3
            }
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"[DriverSetup] InstallDriver general exception: {ex.Message}");
            return DriverInstallResult.Failed; // Exit code 2
        }
    }

    private static void OpenWebsiteFallback()
    {
        try
        {
            Process.Start(new ProcessStartInfo
            {
                FileName = VbCableWebsiteUrl,
                UseShellExecute = true
            });
        }
        catch { }
    }
}
