using System;
using System.IO;
using System.Runtime;
using System.Threading;
using System.Windows;
using MultiAudio.Core;
using WpfApplication = System.Windows.Application;

namespace MultiAudio.App;

public partial class App : WpfApplication
{
    private IAudioEngine? _engine;
    private TrayService? _trayService;
    internal Dashboard? Mixer { get; private set; }
    private static Mutex? _singleInstanceMutex;
    private static EventWaitHandle? _showEvent;
    private static Thread? _listenerThread;

    protected override void OnStartup(StartupEventArgs e)
    {
        RegisterGlobalExceptionHandlers();
        base.OnStartup(e);

        // Real-Time Hygiene: Configure GC for sustained low latency audio processing
        try
        {
            GCSettings.LatencyMode = GCLatencyMode.SustainedLowLatency;
        }
        catch { }

        // Check command-line arguments BEFORE launching GUI
        if (e.Args.Length > 0)
        {
            string flag = e.Args[0].Trim().ToLowerInvariant();

            if (flag == "--check-driver")
            {
                bool isInstalled = DriverSetup.CheckDriver();
                Environment.Exit(isInstalled ? 0 : 1);
                return;
            }

            if (flag == "--install-driver")
            {
                var result = DriverSetup.InstallDriver();
                Environment.Exit((int)result);
                return;
            }

            if (flag == "--restore-default")
            {
                DefaultDeviceSwitcher.RestorePreviousDefault();
                Environment.Exit(0);
                return;
            }

            if (flag == "--rename-endpoints")
            {
                bool ok = EndpointRenamer.TryRenameEndpoints();
                Environment.Exit(ok ? 0 : 1);
                return;
            }

            if (flag == "--restore-endpoints")
            {
                bool ok = EndpointRenamer.TryRestoreEndpoints();
                Environment.Exit(ok ? 0 : 1);
                return;
            }
        }

        // Single Instance Check: ensure only one GUI instance runs and wake it up
        const string mutexName = "MultiAudio_SingleInstance_Mutex";
        const string eventName = "MultiAudio_Show_Event";

        bool isNewInstance;
        _singleInstanceMutex = new Mutex(true, mutexName, out isNewInstance);
        if (!isNewInstance)
        {
            try
            {
                using var showEvt = EventWaitHandle.OpenExisting(eventName);
                showEvt.Set();
            }
            catch { }
            Environment.Exit(0);
            return;
        }

        try
        {
            _showEvent = new EventWaitHandle(false, EventResetMode.AutoReset, eventName);
            _listenerThread = new Thread(() =>
            {
                while (_showEvent != null)
                {
                    try
                    {
                        if (_showEvent.WaitOne())
                        {
                            Dispatcher.Invoke(() =>
                            {
                                _trayService?.ShowWindow();
                            });
                        }
                    }
                    catch { break; }
                }
            })
            {
                IsBackground = true
            };
            _listenerThread.Start();
        }
        catch { }

        try
        {
            _engine = EngineFactory.CreateEngine();
            var viewModel = new MainViewModel(_engine);
            var mainWindow = new MainWindow(viewModel);
            MainWindow = mainWindow;
            Mixer = new Dashboard(viewModel, Dispatcher);

            _trayService = new TrayService(mainWindow, viewModel);

            bool startMinimized = e.Args.Length > 0 && e.Args[0].Equals("--minimized", StringComparison.OrdinalIgnoreCase);
            if (!startMinimized)
            {
                _trayService.ShowWindow();
            }
        }
        catch (Exception ex)
        {
            LogUnhandledException("App.OnStartup", ex);
            System.Windows.MessageBox.Show($"Error during MultiAudio initialization:\n\n{ex.GetBaseException().Message}\n\nDetails:\n{ex}", "MultiAudio Error", MessageBoxButton.OK, MessageBoxImage.Error);
            Shutdown();
        }
    }

    private void RegisterGlobalExceptionHandlers()
    {
        DispatcherUnhandledException += (_, args) =>
        {
            LogUnhandledException("DispatcherUnhandledException", args.Exception);
            // Keep audio routing alive if UI window is initialized and exception is recoverable.
            if (MainWindow != null)
            {
                args.Handled = true;
            }
        };

        AppDomain.CurrentDomain.UnhandledException += (_, args) =>
        {
            if (args.ExceptionObject is Exception ex)
            {
                LogUnhandledException("AppDomain.UnhandledException", ex);
            }
        };

        System.Threading.Tasks.TaskScheduler.UnobservedTaskException += (_, args) =>
        {
            LogUnhandledException("TaskScheduler.UnobservedTaskException", args.Exception);
            args.SetObserved();
        };
    }

    internal static void LogUnhandledException(string source, Exception ex)
    {
        try
        {
            string logDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "MultiAudio");
            Directory.CreateDirectory(logDir);
            string logPath = Path.Combine(logDir, "crash.log");
            string entry = $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss.fff}] [{source}] {ex.GetBaseException().GetType().FullName}: {ex.GetBaseException().Message}{Environment.NewLine}{ex}{Environment.NewLine}---{Environment.NewLine}";
            File.AppendAllText(logPath, entry);
        }
        catch { }
    }

    protected override void OnExit(ExitEventArgs e)
    {
        DeviceSettingsStorage.FlushImmediate();
        _showEvent?.Dispose();
        _singleInstanceMutex?.Dispose();
        if (_engine?.IsCableInputDefault == true && DefaultDeviceSwitcher.RestoreOnExit)
        {
            try
            {
                DefaultDeviceSwitcher.RestorePreviousDefault();
            }
            catch { }
        }

        if (Mixer != null) _ = Mixer.Stop();
        _trayService?.Dispose();
        _engine?.Dispose();
        try
        {
            GCSettings.LatencyMode = GCLatencyMode.Interactive;
        }
        catch { }
        base.OnExit(e);
    }
}
