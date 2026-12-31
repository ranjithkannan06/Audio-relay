using System;
using System.Linq;
using System.Windows;

namespace MultiAudio.Setup;

public partial class App : Application
{
    protected override async void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);

        bool uninstallMode = e.Args.Any(a =>
            a.Equals("--uninstall", StringComparison.OrdinalIgnoreCase) ||
            a.Equals("/uninstall", StringComparison.OrdinalIgnoreCase));
        bool silentMode = e.Args.Any(a =>
            a.Equals("--silent", StringComparison.OrdinalIgnoreCase) ||
            a.Equals("/silent", StringComparison.OrdinalIgnoreCase) ||
            a.Equals("/verysilent", StringComparison.OrdinalIgnoreCase));

        if (silentMode)
        {
            try
            {
                if (uninstallMode)
                {
                    await InstallerEngine.UninstallAsync(_ => { });
                }
                else
                {
                    await InstallerEngine.InstallAsync(
                        installDriver: !e.Args.Any(a => a.Equals("--skip-driver", StringComparison.OrdinalIgnoreCase)),
                        createDesktopShortcut: false,
                        startWithWindows: false,
                        launchAfterInstall: false,
                        progress => { });
                }
                Shutdown(0);
            }
            catch
            {
                Shutdown(1);
            }
            return;
        }

        var window = new InstallerWindow(uninstallMode);
        MainWindow = window;
        window.Show();
    }
}
