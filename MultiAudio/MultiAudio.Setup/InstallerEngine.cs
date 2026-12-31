using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Win32;

namespace MultiAudio.Setup;

public sealed record InstallOutcome(bool Success, bool RestartRequired, string Message);

public static class InstallerEngine
{
    public const string AppName = "MultiAudio";
    public const string AppVersion = "1.0.0";
    public const string AppPublisher = "MultiAudio";
    public const string AppExeName = "MultiAudio.exe";
    public const string UninstallerExeName = "uninstaller.exe";
    private const string PayloadResourceName = "MultiAudio.Payload.MultiAudio.exe";
    private const string UninstallRegKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\MultiAudio";
    private const string RunRegKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Run";

    public static string InstallDirectory => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
        AppName);

    public static string InstalledExePath => Path.Combine(InstallDirectory, AppExeName);
    public static string UninstallerPath => Path.Combine(InstallDirectory, UninstallerExeName);

    public static async Task<InstallOutcome> InstallAsync(
        bool installDriver,
        bool createDesktopShortcut,
        bool startWithWindows,
        bool launchAfterInstall,
        Action<string> reportProgress)
    {
        return await Task.Run(() =>
        {
            reportProgress("Checking for a running copy...");
            CheckAppClosed();

            Directory.CreateDirectory(InstallDirectory);

            reportProgress("Installing MultiAudio application files...");
            ExtractMainBinary(InstalledExePath);
            CopySelfAsUninstaller();

            reportProgress("Creating Start Menu and Windows shortcuts...");
            CreateShortcuts(createDesktopShortcut);

            ConfigureAutoStart(startWithWindows);
            RegisterUninstallMetadata();

            RunNetsh($"advfirewall firewall delete rule name=\"{AppName}\" program=\"{InstalledExePath}\"");

            bool restartRequired = false;
            if (installDriver)
            {
                reportProgress("Checking virtual audio driver (VB-CABLE)...");
                int checkExit = RunProcess(InstalledExePath, "--check-driver", InstallDirectory, hidden: true);
                if (checkExit != 0 && checkExit != 1)
                    throw new InvalidOperationException("MultiAudio was installed, but the VB-CABLE check failed or timed out. Retry or finish driver setup in the app.");
                if (checkExit == 1)
                {
                    reportProgress("Preparing VB-CABLE. Follow the prompts in the driver window.");
                    int driverExit = RunProcess(InstalledExePath, "--install-driver", InstallDirectory, hidden: false);
                    if (driverExit == 3)
                    {
                        restartRequired = true;
                    }
                    else if (driverExit != 0)
                    {
                        return new InstallOutcome(
                            true,
                            false,
                            "MultiAudio was installed into Windows, but VB-CABLE driver setup did not complete. You can run driver setup from the MultiAudio Setup panel.");
                    }
                }
            }

            if (launchAfterInstall && !restartRequired)
            {
                reportProgress("Starting MultiAudio...");
                LaunchInstalledApp();
            }

            return restartRequired
                ? new InstallOutcome(true, true, "MultiAudio is installed and VB-CABLE was set up. Please restart Windows to activate the audio driver.")
                : new InstallOutcome(true, false, "MultiAudio is installed. Open it from the Start menu.");
        });
    }

    public static async Task<InstallOutcome> UninstallAsync(Action<string> reportProgress)
    {
        return await Task.Run(() =>
        {
            reportProgress("Checking for a running copy...");
            CheckAppClosed();

            if (File.Exists(InstalledExePath))
            {
                reportProgress("Restoring default Windows playback device...");
                RunProcess(InstalledExePath, "--restore-default", InstallDirectory, hidden: true);
                RunProcess(InstalledExePath, "--restore-endpoints", InstallDirectory, hidden: true);
            }

            reportProgress("Removing firewall rules, registry entries, and shortcuts...");
            RunNetsh($"advfirewall firewall delete rule name=\"{AppName}\" program=\"{InstalledExePath}\"");
            RemoveAutoStartEntries();
            RemoveShortcuts();
            RemoveUninstallMetadata();

            reportProgress("Removing application directory...");
            ScheduleInstallDirectoryCleanup();

            return new InstallOutcome(
                true,
                false,
                "MultiAudio has been uninstalled. VB-CABLE (if present) was kept so any other apps using it continue working; it can be removed from Windows Installed Apps if desired.");
        });
    }

    private static void ExtractMainBinary(string destinationPath)
    {
        var assembly = typeof(InstallerEngine).Assembly;
        string? resName = assembly.GetManifestResourceNames()
            .FirstOrDefault(n => string.Equals(n, PayloadResourceName, StringComparison.OrdinalIgnoreCase)
                              || n.EndsWith("MultiAudio.exe", StringComparison.OrdinalIgnoreCase));

        if (!string.IsNullOrEmpty(resName))
        {
            using var res = assembly.GetManifestResourceStream(resName);
            if (res != null)
            {
                using var fs = new FileStream(destinationPath, FileMode.Create, FileAccess.Write, FileShare.None);
                res.CopyTo(fs);
                return;
            }
        }

        // Fallback: allow side-by-side MultiAudio.exe next to Setup binary
        string siblingExe = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, AppExeName);
        if (File.Exists(siblingExe))
        {
            File.Copy(siblingExe, destinationPath, overwrite: true);
            return;
        }

        throw new FileNotFoundException("Embedded MultiAudio.exe payload was not found inside the installer.");
    }

    private static void CopySelfAsUninstaller()
    {
        string? self = Environment.ProcessPath;
        if (!string.IsNullOrEmpty(self) &&
            File.Exists(self) &&
            !string.Equals(Path.GetFullPath(self), Path.GetFullPath(UninstallerPath), StringComparison.OrdinalIgnoreCase))
        {
            File.Copy(self, UninstallerPath, overwrite: true);
        }
    }

    private static void CheckAppClosed()
    {
        foreach (var proc in Process.GetProcessesByName("MultiAudio"))
        {
            using (proc)
            {
                if (string.Equals(proc.MainModule?.FileName, InstalledExePath, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException("Choose Exit MultiAudio from the system tray, then try again.");
            }
        }
    }

    private static void CreateShortcuts(bool createDesktopShortcut)
    {
        string commonPrograms = Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms);
        string appMenuDir = Path.Combine(commonPrograms, AppName);
        Directory.CreateDirectory(appMenuDir);

        CreateShortcut(
            Path.Combine(appMenuDir, $"{AppName}.lnk"),
            InstalledExePath,
            string.Empty,
            InstallDirectory,
            "Multi-Device Audio Output Router");

        CreateShortcut(
            Path.Combine(appMenuDir, $"Uninstall {AppName}.lnk"),
            UninstallerPath,
            "--uninstall",
            InstallDirectory,
            $"Uninstall {AppName}");

        if (createDesktopShortcut)
        {
            string desktopDir = Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory);
            CreateShortcut(
                Path.Combine(desktopDir, $"{AppName}.lnk"),
                InstalledExePath,
                string.Empty,
                InstallDirectory,
                "Multi-Device Audio Output Router");
        }
    }

    private static void RemoveShortcuts()
    {
        try
        {
            string commonPrograms = Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms);
            string appMenuDir = Path.Combine(commonPrograms, AppName);
            if (Directory.Exists(appMenuDir))
            {
                Directory.Delete(appMenuDir, recursive: true);
            }
        }
        catch { }

        try
        {
            string desktopLink = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory),
                $"{AppName}.lnk");
            if (File.Exists(desktopLink))
            {
                File.Delete(desktopLink);
            }
        }
        catch { }
    }

    private static void CreateShortcut(string shortcutPath, string targetPath, string arguments, string workingDir, string description)
    {
        try
        {
            var shellType = Type.GetTypeFromProgID("WScript.Shell");
            if (shellType == null) return;
            dynamic shell = Activator.CreateInstance(shellType)!;
            dynamic shortcut = shell.CreateShortcut(shortcutPath);
            shortcut.TargetPath = targetPath;
            shortcut.Arguments = arguments;
            shortcut.WorkingDirectory = workingDir;
            shortcut.Description = description;
            shortcut.IconLocation = $"{InstalledExePath},0";
            shortcut.Save();
        }
        catch { }
    }

    private static void ConfigureAutoStart(bool enabled)
    {
        try
        {
            RemoveAutoStartEntries();
            using var key = Registry.CurrentUser.CreateSubKey(RunRegKey);
            if (enabled)
            {
                key?.SetValue(AppName, $"\"{InstalledExePath}\" --minimized", RegistryValueKind.String);
            }
            else
            {
                key?.DeleteValue(AppName, throwOnMissingValue: false);
            }
        }
        catch { }
    }

    private static void RemoveAutoStartEntries()
    {
        try
        {
            using var hklm = Registry.LocalMachine.OpenSubKey(RunRegKey, writable: true);
            hklm?.DeleteValue(AppName, throwOnMissingValue: false);
        }
        catch { }

        try
        {
            using var hkcu = Registry.CurrentUser.OpenSubKey(RunRegKey, writable: true);
            hkcu?.DeleteValue(AppName, throwOnMissingValue: false);
        }
        catch { }
    }

    private static void RegisterUninstallMetadata()
    {
        long sizeKb = 75000;
        try
        {
            if (File.Exists(InstalledExePath))
            {
                sizeKb = Math.Max(1, new FileInfo(InstalledExePath).Length / 1024);
            }
        }
        catch { }

        using var key = Registry.LocalMachine.CreateSubKey(UninstallRegKey);
        if (key == null) return;
        key.SetValue("DisplayName", AppName, RegistryValueKind.String);
        key.SetValue("DisplayVersion", AppVersion, RegistryValueKind.String);
        key.SetValue("Publisher", AppPublisher, RegistryValueKind.String);
        key.SetValue("InstallLocation", InstallDirectory, RegistryValueKind.String);
        key.SetValue("DisplayIcon", InstalledExePath, RegistryValueKind.String);
        key.SetValue("UninstallString", $"\"{UninstallerPath}\" --uninstall", RegistryValueKind.String);
        key.SetValue("QuietUninstallString", $"\"{UninstallerPath}\" --uninstall --silent", RegistryValueKind.String);
        key.SetValue("NoModify", 1, RegistryValueKind.DWord);
        key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        key.SetValue("EstimatedSize", (int)sizeKb, RegistryValueKind.DWord);
    }

    private static void RemoveUninstallMetadata()
    {
        try
        {
            Registry.LocalMachine.DeleteSubKeyTree(UninstallRegKey, throwOnMissingSubKey: false);
        }
        catch { }
    }

    private static void ScheduleInstallDirectoryCleanup()
    {
        File.Delete(InstalledExePath);
        // The running uninstaller is locked until this process exits. Leave
        // unrelated files in place, even if someone added them after setup.
        var cleanup = new ProcessStartInfo
        {
            FileName = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
            WorkingDirectory = Environment.SystemDirectory,
            CreateNoWindow = true,
            UseShellExecute = false
        };
        cleanup.Environment["MULTIAUDIO_REMOVE"] = UninstallerPath;
        cleanup.ArgumentList.Add("-NoProfile");
        cleanup.ArgumentList.Add("-NonInteractive");
        cleanup.ArgumentList.Add("-Command");
        cleanup.ArgumentList.Add(
            $"Wait-Process -Id {Environment.ProcessId} -Timeout 60 -ErrorAction SilentlyContinue; " +
            "[IO.File]::Delete($env:MULTIAUDIO_REMOVE); " +
            "$dir = [IO.Path]::GetDirectoryName($env:MULTIAUDIO_REMOVE); " +
            "if ([IO.Directory]::Exists($dir) -and ![IO.Directory]::GetFileSystemEntries($dir).Length) " +
            "{ [IO.Directory]::Delete($dir, $false) }");
        using var child = Process.Start(cleanup) ?? throw new IOException("Unable to schedule removal.");
    }

    private static void RunNetsh(string args)
    {
        RunProcess("netsh.exe", args, Environment.SystemDirectory, hidden: true);
    }

    private static int RunProcess(string fileName, string args, string workingDir, bool hidden)
    {
        try
        {
            using var proc = Process.Start(new ProcessStartInfo
            {
                FileName = fileName,
                Arguments = args,
                WorkingDirectory = workingDir,
                CreateNoWindow = hidden,
                WindowStyle = hidden ? ProcessWindowStyle.Hidden : ProcessWindowStyle.Normal,
                UseShellExecute = !hidden
            });
            if (proc == null) return -1;
            if (hidden && !proc.WaitForExit(45000))
            {
                try { proc.Kill(); } catch (InvalidOperationException) { }
                return -1;
            }
            if (!hidden) proc.WaitForExit();
            return proc.ExitCode;
        }
        catch
        {
            return -1;
        }
    }

    private static void LaunchInstalledApp()
    {
        try
        {
            // Launch via explorer shell so the app starts under standard user session context when available.
            Process.Start(new ProcessStartInfo
            {
                FileName = "explorer.exe",
                Arguments = $"\"{InstalledExePath}\"",
                UseShellExecute = true
            });
        }
        catch
        {
            try
            {
                Process.Start(new ProcessStartInfo
                {
                    FileName = InstalledExePath,
                    WorkingDirectory = InstallDirectory,
                    UseShellExecute = true
                });
            }
            catch { }
        }
    }
}
