using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net.Http;
using System.Security.Cryptography.X509Certificates;
using System.Threading;
using MultiAudio.Core;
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
    private static readonly string[] VbCableFallbackDownloadUrls =
    {
        VbCableDownloadUrl,
        "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack45.zip"
    };

    /// <summary>
    /// Detects whether virtual render (CABLE Input / MultiCaster) and capture (CABLE Output / MultiCaster Output) endpoints exist.
    /// </summary>
    public static bool CheckDriver()
    {
        try
        {
            using var enumerator = new MMDeviceEnumerator();

            var renderDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active);
            bool cableInputPresent = renderDevices.Any(d => AudioFiltering.IsCableInput(d.FriendlyName));

            var captureDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Capture, DeviceState.Active);
            bool cableOutputPresent = captureDevices.Any(d => AudioFiltering.IsCableOutput(d.FriendlyName));

            return cableInputPresent && cableOutputPresent;
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"[DriverSetup] CheckDriver exception: {ex.Message}");
            return false;
        }
    }

    /// <summary>
    /// Extracts bundled offline driver pack (or downloads as fallback), validates Authenticode signature,
    /// extracts, and launches the elevated installer.
    /// </summary>
    public static DriverInstallResult InstallDriver()
    {
        string tempDir = Path.Combine(Path.GetTempPath(), "MultiAudioDriverSetup");
        string zipPath = Path.Combine(tempDir, "VBCABLE_Driver_Pack.zip");
        string setupExeName = Environment.Is64BitOperatingSystem ? "VBCABLE_Setup_x64.exe" : "VBCABLE_Setup.exe";
        string setupExePath = Path.Combine(tempDir, setupExeName);

        try
        {
            if (Directory.Exists(tempDir))
            {
                try { Directory.Delete(tempDir, recursive: true); } catch { }
            }
            Directory.CreateDirectory(tempDir);

            // 0. Extract embedded offline driver pack from assembly resources
            bool extractedFromResource = false;
            try
            {
                var assembly = typeof(DriverSetup).Assembly;
                string[] resNames = assembly.GetManifestResourceNames();
                string? targetRes = resNames.FirstOrDefault(n =>
                    n.EndsWith("VBCABLE_Driver_Pack.zip", StringComparison.OrdinalIgnoreCase) ||
                    n.Contains("VBCABLE", StringComparison.OrdinalIgnoreCase));
                if (!string.IsNullOrEmpty(targetRes))
                {
                    using var resStream = assembly.GetManifestResourceStream(targetRes);
                    if (resStream != null)
                    {
                        using var fs = new FileStream(zipPath, FileMode.Create, FileAccess.Write, FileShare.None);
                        resStream.CopyTo(fs);
                        extractedFromResource = true;
                    }
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DriverSetup] Failed to extract embedded driver resource: {ex.Message}");
            }

            if (!extractedFromResource)
            {
                // Fall back to local file on disk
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
                    // Fall back to HTTPS download if no embedded or local driver pack is available
                    bool downloaded = false;
                    try
                    {
                        using var httpClient = new HttpClient { Timeout = TimeSpan.FromSeconds(90) };
                        httpClient.DefaultRequestHeaders.UserAgent.ParseAdd("MultiAudio-Setup/1.0");

                        foreach (string url in VbCableFallbackDownloadUrls)
                        {
                            try
                            {
                                using var response = httpClient.GetAsync(url).GetAwaiter().GetResult();
                                if (!response.IsSuccessStatusCode)
                                {
                                    continue;
                                }

                                using var fs = new FileStream(zipPath, FileMode.Create, FileAccess.Write, FileShare.None);
                                response.Content.CopyToAsync(fs).GetAwaiter().GetResult();
                                downloaded = true;
                                break;
                            }
                            catch (Exception innerEx)
                            {
                                Debug.WriteLine($"[DriverSetup] Download attempt from {url} failed: {innerEx.Message}");
                            }
                        }
                    }
                    catch (Exception ex)
                    {
                        Debug.WriteLine($"[DriverSetup] Download failed: {ex.Message}");
                    }

                    if (!downloaded)
                    {
                        OpenWebsiteFallback();
                        return DriverInstallResult.Failed;
                    }
                }
            }

            // 2. Validate zip archive contains expected installer
            try
            {
                using var archive = ZipFile.OpenRead(zipPath);
                bool hasSetupExe = archive.Entries.Any(e =>
                    string.Equals(e.Name, setupExeName, StringComparison.OrdinalIgnoreCase));

                if (!hasSetupExe)
                {
                    Debug.WriteLine($"[DriverSetup] Zip archive does not contain {setupExeName}");
                    return DriverInstallResult.Failed;
                }
            }
            catch (Exception ex)
            {
                Debug.WriteLine($"[DriverSetup] Zip validation failed: {ex.Message}");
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
                    return DriverInstallResult.Failed;
                }
            }

            if (!File.Exists(setupExePath))
            {
                return DriverInstallResult.Failed;
            }

            // 4. Authenticode validation BEFORE launching: accept Vincent Burel / BUREL VINCENT / VB-Audio
            try
            {
#pragma warning disable SYSLIB0057
                using var baseCert = X509Certificate.CreateFromSignedFile(setupExePath);
                using var cert = new X509Certificate2(baseCert);
#pragma warning restore SYSLIB0057
                string subject = cert.Subject ?? string.Empty;
                string issuer = cert.Issuer ?? string.Empty;

                bool isVbAudio = subject.Contains("VB-Audio", StringComparison.OrdinalIgnoreCase) ||
                                 subject.Contains("Vincent Burel", StringComparison.OrdinalIgnoreCase) ||
                                 subject.Contains("BUREL VINCENT", StringComparison.OrdinalIgnoreCase) ||
                                 issuer.Contains("VB-Audio", StringComparison.OrdinalIgnoreCase) ||
                                 issuer.Contains("Vincent Burel", StringComparison.OrdinalIgnoreCase);

                if (!isVbAudio || string.IsNullOrWhiteSpace(issuer))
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
                    Arguments = "-i",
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
                try
                {
                    EndpointRenamer.TryRenameEndpoints();
                    DefaultDeviceSwitcher.MakeCableInputDefault();
                }
                catch { }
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
