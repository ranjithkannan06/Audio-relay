using System;
using System.Windows;
using MultiAudio.Core;
using WpfApplication = System.Windows.Application;

namespace MultiAudio.App;

public partial class App : WpfApplication
{
    private IAudioEngine? _engine;
    private TrayService? _trayService;

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);

        try
        {
            _engine = EngineFactory.CreateEngine();
            var viewModel = new MainViewModel(_engine);
            var mainWindow = new MainWindow(viewModel);

            _trayService = new TrayService(mainWindow, viewModel);

            bool startMinimized = e.Args.Length > 0 && e.Args[0].Equals("--minimized", StringComparison.OrdinalIgnoreCase);
            if (!startMinimized)
            {
                _trayService.ShowWindow();
            }
        }
        catch (Exception ex)
        {
            System.Windows.MessageBox.Show($"Error during MultiAudio initialization: {ex.Message}", "MultiAudio Error", MessageBoxButton.OK, MessageBoxImage.Error);
            Shutdown();
        }
    }

    protected override void OnExit(ExitEventArgs e)
    {
        _trayService?.Dispose();
        _engine?.Dispose();
        base.OnExit(e);
    }
}
