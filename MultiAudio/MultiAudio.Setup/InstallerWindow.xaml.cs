using System;
using System.Diagnostics;
using System.Windows;

namespace MultiAudio.Setup;

public partial class InstallerWindow : Window
{
    private readonly bool _uninstallMode;
    private bool _completed;
    private bool _busy;

    public InstallerWindow(bool uninstallMode)
    {
        InitializeComponent();
        _uninstallMode = uninstallMode;
        Width = Math.Min(Width, SystemParameters.WorkArea.Width - 16);
        Height = Math.Min(uninstallMode ? 440 : Height, SystemParameters.WorkArea.Height - 16);
        SourceInitialized += (_, _) =>
        {
            int dark = 1;
            DwmSetWindowAttribute(new System.Windows.Interop.WindowInteropHelper(this).Handle, 20, ref dark, sizeof(int));
        };

        InstallPathText.Text = InstallerEngine.InstallDirectory;
        if (_uninstallMode)
        {
            Title = "Uninstall MultiAudio";
            TitleText.Text = "Uninstall MultiAudio";
            SubtitleText.Text = "Restore your previous Windows playback device and remove MultiAudio from Program Files, Start Menu, and Installed Apps.";
            Preferences.Visibility = Visibility.Collapsed;
            ActionButton.Content = "Uninstall";
            StatusText.Text = "Click Uninstall to remove MultiAudio from Windows.";
        }
    }

    [System.Runtime.InteropServices.DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    protected override void OnClosing(System.ComponentModel.CancelEventArgs e)
    {
        if (_busy) e.Cancel = true;
        base.OnClosing(e);
    }

    private async void OnActionClick(object sender, RoutedEventArgs e)
    {
        if (_completed)
        {
            Close();
            return;
        }
        if (_busy) return;

        _busy = true;
        ActionButton.Content = _uninstallMode ? "Removing..." : "Installing...";
        StatusText.Foreground = System.Windows.Media.Brushes.White;
        ActionButton.IsEnabled = false;
        CancelButton.IsEnabled = false;
        OptionsPanel.IsEnabled = false;
        Progress.IsIndeterminate = true;

        try
        {
            InstallOutcome outcome;
            if (_uninstallMode)
            {
                outcome = await InstallerEngine.UninstallAsync(msg => Dispatcher.Invoke(() => StatusText.Text = msg));
            }
            else
            {
                bool installDriver = DriverCheckBox.IsChecked == true;
                bool desktopShortcut = DesktopShortcutCheckBox.IsChecked == true;
                bool autoStart = StartupCheckBox.IsChecked == true;
                bool launch = LaunchCheckBox.IsChecked == true;

                outcome = await InstallerEngine.InstallAsync(
                    installDriver,
                    desktopShortcut,
                    autoStart,
                    launch,
                    msg => Dispatcher.Invoke(() => StatusText.Text = msg));
            }

            Progress.IsIndeterminate = false;
            Progress.Value = 100;
            StatusText.Text = outcome.Message;
            _completed = true;
            ActionButton.Content = "Finish";
            ActionButton.IsEnabled = true;
            CancelButton.Visibility = Visibility.Collapsed;

            if (outcome.RestartRequired)
            {
                var answer = MessageBox.Show(
                    "VB-CABLE driver was installed, and Windows requires a restart to activate it.\n\nRestart your computer now?",
                    "Restart Required",
                    MessageBoxButton.YesNo,
                    MessageBoxImage.Information);
                if (answer == MessageBoxResult.Yes)
                {
                    Process.Start(new ProcessStartInfo("shutdown.exe", "/r /t 5") { CreateNoWindow = true, UseShellExecute = false });
                    _busy = false;
                    Close();
                }
            }
        }
        catch (Exception ex)
        {
            Progress.IsIndeterminate = false;
            ActionButton.Content = "Retry";
            StatusText.Foreground = System.Windows.Media.Brushes.PeachPuff;
            StatusText.Text = $"Setup failed: {ex.Message}";
            ActionButton.IsEnabled = true;
            CancelButton.IsEnabled = true;
            OptionsPanel.IsEnabled = true;
        }
        finally
        {
            _busy = false;
        }
    }

    private void OnCloseClick(object sender, RoutedEventArgs e)
    {
        if (!_busy) Close();
    }
}
