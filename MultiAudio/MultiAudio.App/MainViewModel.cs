using System;
using System.Collections.Concurrent;
using System.Collections.ObjectModel;
using System.Diagnostics;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;
using MultiAudio.Core;
using Brush = System.Windows.Media.Brush;
using Color = System.Windows.Media.Color;
using Brushes = System.Windows.Media.Brushes;
using WpfApplication = System.Windows.Application;
using WpfMessageBox = System.Windows.MessageBox;

namespace MultiAudio.App;

public class MainViewModel : ViewModelBase
{
    private readonly IAudioEngine _engine;
    private readonly DispatcherTimer _uiThrottleTimer;
    private bool _isSettingsOpen;
    private bool _isSetupPanelExpanded;
    private bool _isDiagnosticsExpanded;
    private bool _startWithWindows;
    private bool _checkCableInput;
    private bool _checkCableOutput;
    private bool _checkCableDefault;
    private bool _checkSignalReceived;
    private bool _isCableInputDefault;
    private bool _isWindowVisible = false;
    private bool _syncingMasterFromEngine;
    private float _masterVolume;
    private bool _masterMuted;
    private int _refreshInProgress;
    private int _driverInstallInProgress;
    private bool _hasOfferedAutoDriverInstall;
    private readonly ConcurrentDictionary<string, DeviceItemViewModel> _deviceLookup = new(StringComparer.OrdinalIgnoreCase);

    public IAudioEngine Engine => _engine;

    public ObservableCollection<DeviceItemViewModel> Devices { get; } = new();

    public DiagnosticsViewModel Diagnostics { get; } = new();

    public bool IsSettingsOpen
    {
        get => _isSettingsOpen;
        set => SetProperty(ref _isSettingsOpen, value);
    }

    public bool IsSetupPanelExpanded
    {
        get => _isSetupPanelExpanded;
        set => SetProperty(ref _isSetupPanelExpanded, value);
    }

    public bool IsDiagnosticsExpanded
    {
        get => _isDiagnosticsExpanded;
        set => SetProperty(ref _isDiagnosticsExpanded, value);
    }

    public bool IsCableInputDefault
    {
        get => _isCableInputDefault;
        private set
        {
            if (SetProperty(ref _isCableInputDefault, value))
            {
                OnPropertyChanged(nameof(StatusChipText));
                OnPropertyChanged(nameof(StatusChipForeground));
                OnPropertyChanged(nameof(StatusChipBackground));
                OnPropertyChanged(nameof(StatusChipBorder));
            }
        }
    }

    public string StatusChipText => IsCableInputDefault ? "● Active" : "⚠ Setup needed";

    public Brush StatusChipForeground => IsCableInputDefault
        ? new SolidColorBrush(Color.FromRgb(52, 211, 153))    // #34d399 (emerald-400)
        : new SolidColorBrush(Color.FromRgb(251, 191, 36));    // #fbbf24 (amber-400)

    public Brush StatusChipBackground => IsCableInputDefault
        ? new SolidColorBrush(Color.FromArgb(40, 16, 185, 129)) // translucent emerald
        : new SolidColorBrush(Color.FromArgb(40, 245, 158, 11)); // translucent amber

    public Brush StatusChipBorder => IsCableInputDefault
        ? new SolidColorBrush(Color.FromArgb(120, 16, 185, 129))
        : new SolidColorBrush(Color.FromArgb(120, 245, 158, 11));

    public float MasterVolume
    {
        get => _masterVolume;
        set
        {
            var clamped = Math.Clamp(value, 0f, 1f);
            if (SetProperty(ref _masterVolume, clamped))
            {
                if (!_syncingMasterFromEngine)
                {
                    _engine.MasterVolume = clamped;
                }
                OnPropertyChanged(nameof(MasterVolumePercent));
                OnPropertyChanged(nameof(MasterVolumePercentText));
                foreach (var dev in Devices)
                {
                    dev.UpdateEffectiveLevel();
                }
                try
                {
                    var storage = DeviceSettingsStorage.Load();
                    storage.MasterVolume = clamped;
                    storage.Save();
                }
                catch { }
            }
        }
    }

    public double MasterVolumePercent
    {
        get => Math.Round(_masterVolume * 100);
        set => MasterVolume = (float)(value / 100.0);
    }

    public string MasterVolumePercentText => $"{MasterVolumePercent:0}%";

    public bool MasterMuted
    {
        get => _masterMuted;
        set
        {
            if (SetProperty(ref _masterMuted, value))
            {
                if (!_syncingMasterFromEngine)
                {
                    _engine.MasterMuted = value;
                }
                OnPropertyChanged(nameof(MasterMuteIcon));
                foreach (var dev in Devices)
                {
                    dev.UpdateEffectiveLevel();
                }
                try
                {
                    var storage = DeviceSettingsStorage.Load();
                    storage.MasterMuted = value;
                    storage.Save();
                }
                catch { }
            }
        }
    }

    public string MasterMuteIcon => _masterMuted ? "🔇" : "🔊";

    public BufferProfile SelectedBufferProfile
    {
        get => _engine.Profile;
        set
        {
            if (_engine.Profile != value)
            {
                _engine.Profile = value;
                OnPropertyChanged(nameof(SelectedBufferProfile));
                OnPropertyChanged(nameof(IsBufferProfileLow));
                OnPropertyChanged(nameof(IsBufferProfileLowLatencyWiredOnly));
                OnPropertyChanged(nameof(IsBufferProfileBalanced));
                OnPropertyChanged(nameof(IsBufferProfileSafe));
                try
                {
                    var storage = DeviceSettingsStorage.Load();
                    storage.Profile = value;
                    storage.Save();
                }
                catch { }
            }
        }
    }

    public bool IsBufferProfileLow
    {
        get => SelectedBufferProfile == BufferProfile.Low;
        set { if (value) SelectedBufferProfile = BufferProfile.Low; }
    }

    public bool IsBufferProfileLowLatencyWiredOnly
    {
        get => SelectedBufferProfile == BufferProfile.LowLatencyWiredOnly;
        set { if (value) SelectedBufferProfile = BufferProfile.LowLatencyWiredOnly; }
    }

    public bool IsBufferProfileBalanced
    {
        get => SelectedBufferProfile == BufferProfile.Balanced;
        set { if (value) SelectedBufferProfile = BufferProfile.Balanced; }
    }

    public bool IsBufferProfileSafe
    {
        get => SelectedBufferProfile == BufferProfile.Safe;
        set { if (value) SelectedBufferProfile = BufferProfile.Safe; }
    }

    public bool StartWithWindows
    {
        get => _startWithWindows;
        set
        {
            if (SetProperty(ref _startWithWindows, value))
            {
                AutoStartHelper.SetAutoStart(value);
            }
        }
    }

    // Setup Checks
    public bool CheckCableInput
    {
        get => _checkCableInput;
        set
        {
            if (SetProperty(ref _checkCableInput, value))
            {
                OnPropertyChanged(nameof(IsDriverInstalled));
                OnPropertyChanged(nameof(IsDriverMissing));
            }
        }
    }

    public bool CheckCableOutput
    {
        get => _checkCableOutput;
        set
        {
            if (SetProperty(ref _checkCableOutput, value))
            {
                OnPropertyChanged(nameof(IsDriverInstalled));
                OnPropertyChanged(nameof(IsDriverMissing));
            }
        }
    }

    public bool IsDriverInstalled => CheckCableInput && CheckCableOutput;
    public bool IsDriverMissing => !IsDriverInstalled;

    public bool RestorePreviousOutputOnExit
    {
        get => DefaultDeviceSwitcher.RestoreOnExit;
        set
        {
            if (DefaultDeviceSwitcher.RestoreOnExit != value)
            {
                DefaultDeviceSwitcher.RestoreOnExit = value;
                OnPropertyChanged(nameof(RestorePreviousOutputOnExit));
            }
        }
    }

    public bool CheckCableDefault
    {
        get => _checkCableDefault;
        set => SetProperty(ref _checkCableDefault, value);
    }

    public bool CheckSignalReceived
    {
        get => _checkSignalReceived;
        set => SetProperty(ref _checkSignalReceived, value);
    }

    public bool AutoAddNewDevices
    {
        get => _engine.AutoAddNewDevices;
        set
        {
            if (_engine.AutoAddNewDevices != value)
            {
                _engine.AutoAddNewDevices = value;
                OnPropertyChanged(nameof(AutoAddNewDevices));
                var storage = DeviceSettingsStorage.Load();
                storage.AutoAddNewDevices = value;
                storage.Save();
            }
        }
    }

    public bool KeepMultiCasterAsDefault
    {
        get => _engine.KeepMultiCasterAsDefault;
        set
        {
            if (_engine.KeepMultiCasterAsDefault != value)
            {
                _engine.KeepMultiCasterAsDefault = value;
                OnPropertyChanged(nameof(KeepMultiCasterAsDefault));
                var storage = DeviceSettingsStorage.Load();
                storage.KeepMultiCasterAsDefault = value;
                storage.Save();
            }
        }
    }

    public string? ManualOverrideNotice => _engine.ManualOverrideNotice;
    public bool HasManualOverrideNotice => !string.IsNullOrEmpty(_engine.ManualOverrideNotice);

    public ICommand ToggleSettingsCommand { get; }
    public ICommand CloseSettingsCommand { get; }
    public ICommand ToggleMasterMuteCommand { get; }
    public ICommand RefreshDevicesCommand { get; }
    public ICommand OpenSoundSettingsCommand { get; }
    public ICommand RecheckSetupCommand { get; }
    public ICommand ToggleSetupPanelCommand { get; }
    public ICommand ToggleDiagnosticsCommand { get; }
    public ICommand MakeCableInputDefaultCommand { get; }
    public ICommand RestorePreviousDefaultCommand { get; }
    public ICommand InstallDriverCommand { get; }
    public ICommand RenameCableToMultiCasterCommand { get; }
    public ICommand QuitApplicationCommand { get; }

    public MainViewModel(IAudioEngine engine)
    {
        _engine = engine;
        var storage = DeviceSettingsStorage.Load();
        if (storage.MasterVolume.HasValue)
        {
            _engine.MasterVolume = storage.MasterVolume.Value;
        }
        _engine.MasterMuted = storage.MasterMuted;
        _engine.Profile = storage.Profile == BufferProfile.LowLatencyWiredOnly
            ? BufferProfile.Balanced : storage.Profile;
        _engine.AutoAddNewDevices = storage.AutoAddNewDevices;
        _engine.KeepMultiCasterAsDefault = storage.KeepMultiCasterAsDefault;

        _masterVolume = _engine.MasterVolume;
        _masterMuted = _engine.MasterMuted;
        _isCableInputDefault = _engine.IsCableInputDefault;
        _startWithWindows = AutoStartHelper.IsAutoStartEnabled();

        ToggleSettingsCommand = new RelayCommand(() => IsSettingsOpen = !IsSettingsOpen);
        CloseSettingsCommand = new RelayCommand(() => IsSettingsOpen = false);
        ToggleMasterMuteCommand = new RelayCommand(() => MasterMuted = !MasterMuted);
        RefreshDevicesCommand = new RelayCommand(RefreshDevices);
        OpenSoundSettingsCommand = new RelayCommand(OpenSoundSettings);
        RecheckSetupCommand = new RelayCommand(RunSetupChecks);
        ToggleSetupPanelCommand = new RelayCommand(() => IsSetupPanelExpanded = !IsSetupPanelExpanded);
        ToggleDiagnosticsCommand = new RelayCommand(() => IsDiagnosticsExpanded = !IsDiagnosticsExpanded);
        MakeCableInputDefaultCommand = new RelayCommand(MakeCableInputDefault);
        RestorePreviousDefaultCommand = new RelayCommand(RestorePreviousDefault);
        InstallDriverCommand = new RelayCommand(InstallDriver);
        RenameCableToMultiCasterCommand = new RelayCommand(RenameEndpoints);
        QuitApplicationCommand = new RelayCommand(() =>
        {
            if (WpfApplication.Current?.MainWindow is MainWindow mw)
            {
                mw.AllowClose = true;
            }
            DeviceSettingsStorage.FlushImmediate();
            WpfApplication.Current?.Shutdown();
        });

        if (_engine is AudioEngine audioEngine)
        {
            audioEngine.RequestAssertDefaultDevice = () =>
            {
                WpfApplication.Current?.Dispatcher.InvokeAsync(MakeCableInputDefault);
            };
        }

        // Bind engine events
        _engine.DefaultDeviceChanged += OnDefaultDeviceChanged;
        _engine.DeviceStateChanged += OnDeviceStateChanged;
        _engine.DeviceLevelsUpdated += OnDeviceLevelsUpdated;
        _engine.MasterVolumeChanged += OnEngineMasterVolumeChanged;
        _engine.DiagnosticsUpdated += OnDiagnosticsUpdated;
        _engine.DevicesListChanged += OnDevicesListChanged;

        // Populate initial devices synchronously (fast cache already loaded), then run COM setup check non-blocking
        LoadDevices();
        _ = RunSetupChecksAsync();

        // 10 Hz UI Throttle Timer for smooth, ultra-low CPU level meter animation
        _uiThrottleTimer = new DispatcherTimer(DispatcherPriority.Render)
        {
            Interval = TimeSpan.FromMilliseconds(100)
        };
        _uiThrottleTimer.Tick += OnThrottleTick;
        if (_isWindowVisible) _uiThrottleTimer.Start();
    }

    [System.Runtime.InteropServices.DllImport("kernel32.dll")]
    private static extern bool SetProcessWorkingSetSize(IntPtr proc, int min, int max);

    public void SetWindowVisibility(bool isVisible)
    {
        _isWindowVisible = isVisible;
        if (isVisible)
        {
            if (!_uiThrottleTimer.IsEnabled) _uiThrottleTimer.Start();
            LoadDevices();
        }
        else
        {
            _uiThrottleTimer.Stop();
            try
            {
                GC.Collect(1, GCCollectionMode.Optimized);
                SetProcessWorkingSetSize(Process.GetCurrentProcess().Handle, -1, -1);
            }
            catch { }
        }
    }

    private void OnThrottleTick(object? sender, EventArgs e)
    {
        if (!_isWindowVisible) return;
        // Flush level meters on UI thread ~10 times per second
        foreach (var dev in Devices)
        {
            dev.FlushLevels();
        }
    }

    private void LoadDevices()
    {
        var storage = DeviceSettingsStorage.Load();
        var list = _engine.GetDevices();
        var activeIds = list.Select(x => x.Id).ToHashSet(StringComparer.OrdinalIgnoreCase);

        for (int i = Devices.Count - 1; i >= 0; i--)
        {
            if (!activeIds.Contains(Devices[i].Id))
            {
                _deviceLookup.TryRemove(Devices[i].Id, out _);
                Devices.RemoveAt(i);
            }
        }

        foreach (var item in list)
        {
            var existing = Devices.FirstOrDefault(d => string.Equals(d.Id, item.Id, StringComparison.OrdinalIgnoreCase));
            if (existing != null)
            {
                existing.UpdateFrom(item);
                _deviceLookup[existing.Id] = existing;
                continue;
            }

            if (storage.Devices.TryGetValue(item.Id, out var saved))
            {
                item.Enabled = saved.Enabled;
                item.Volume = saved.Volume;
                item.Muted = saved.Muted;
                item.DelayMs = Math.Clamp(saved.DelayMs, 0, 500);
                _engine.SetDeviceVolume(item.Id, saved.Volume);
                _engine.SetDeviceMuted(item.Id, saved.Muted);
                _engine.SetDeviceDelay(item.Id, saved.DelayMs);
                _engine.SetDeviceEnabled(item.Id, saved.Enabled);
            }
            else
            {
                // Persist first-seen safe initial volume so device remembers safe level across restarts
                _engine.SetDeviceEnabled(item.Id, _engine.AutoAddNewDevices);
                storage.Devices[item.Id] = new SavedDeviceSettings
                {
                    DeviceId = item.Id,
                    DeviceName = item.Name,
                    Enabled = item.Enabled,
                    Volume = item.Volume,
                    Muted = item.Muted,
                    DelayMs = item.DelayMs
                };
                storage.Save();
            }

            var addedVm = new DeviceItemViewModel(item, _engine);
            _deviceLookup[addedVm.Id] = addedVm;
            Devices.Add(addedVm);
        }
    }

    public void RunSetupChecks()
    {
        var result = SetupChecker.RunChecks(CheckSignalReceived);
        ApplySetupCheckStatus(result);
    }

    private async Task RunSetupChecksAsync()
    {
        var result = await Task.Run(() => SetupChecker.RunChecks(CheckSignalReceived));
        var dispatcher = WpfApplication.Current?.Dispatcher;
        if (dispatcher != null)
        {
            await dispatcher.InvokeAsync(() => ApplySetupCheckStatus(result));
        }
        else
        {
            ApplySetupCheckStatus(result);
        }
    }

    private void ApplySetupCheckStatus(SetupCheckStatus result)
    {
        CheckCableInput = result.CableInputPresent;
        CheckCableOutput = result.CableOutputPresent;
        CheckCableDefault = result.CableInputIsDefault;
        IsCableInputDefault = result.CableInputIsDefault || _engine.IsCableInputDefault;
        OnPropertyChanged(nameof(IsDriverInstalled));
        OnPropertyChanged(nameof(IsDriverMissing));
        OnPropertyChanged(nameof(ManualOverrideNotice));
        OnPropertyChanged(nameof(HasManualOverrideNotice));

        // Automatically expand setup panel if any check fails
        if (!result.CableInputPresent || !result.CableOutputPresent || !result.CableInputIsDefault)
        {
            IsSetupPanelExpanded = true;
        }

        if ((!result.CableInputPresent || !result.CableOutputPresent) &&
            !_hasOfferedAutoDriverInstall &&
            Volatile.Read(ref _driverInstallInProgress) == 0 &&
            _isWindowVisible &&
            WpfApplication.Current?.MainWindow is { IsVisible: true } mainWindow)
        {
            _hasOfferedAutoDriverInstall = true;
            mainWindow.Dispatcher.BeginInvoke(new Action(() =>
            {
                var answer = WpfMessageBox.Show(
                    "MultiCaster Virtual Audio Driver (VB-CABLE) is required and not installed on this PC.\n\nDownload/extract and install VB-CABLE automatically now?",
                    "MultiAudio Driver Setup",
                    MessageBoxButton.YesNo,
                    MessageBoxImage.Question);

                if (answer == MessageBoxResult.Yes)
                {
                    InstallDriver();
                }
            }));
        }
    }

    private async void MakeCableInputDefault()
    {
        try
        {
            bool success = await Task.Run(() => DefaultDeviceSwitcher.MakeCableInputDefault());
            await Task.Run(() => _engine.RefreshDevices());
            LoadDevices();
            await RunSetupChecksAsync();
            if (!success)
            {
                WpfMessageBox.Show("Could not set MultiCaster (CABLE Input) as default device automatically. Windows Sound Settings has been opened for manual selection.", "MultiAudio", MessageBoxButton.OK, MessageBoxImage.Information);
            }
        }
        catch (Exception ex)
        {
            App.LogUnhandledException("MainViewModel.MakeCableInputDefault", ex);
        }
    }

    private async void RestorePreviousDefault()
    {
        try
        {
            bool success = await Task.Run(() => DefaultDeviceSwitcher.RestorePreviousDefault());
            await RunSetupChecksAsync();
            if (!success)
            {
                WpfMessageBox.Show("No previous default audio device was saved or the device is no longer available.", "MultiAudio", MessageBoxButton.OK, MessageBoxImage.Information);
            }
        }
        catch (Exception ex)
        {
            App.LogUnhandledException("MainViewModel.RestorePreviousDefault", ex);
        }
    }

    private async void RenameEndpoints()
    {
        try
        {
            bool ok = await Task.Run(() => EndpointRenamer.RenameEndpointsElevated());
            await Task.Run(() => _engine.RefreshDevices());
            LoadDevices();
            await RunSetupChecksAsync();
            if (ok)
            {
                WpfMessageBox.Show("Virtual cable endpoint renamed to MultiCaster.", "MultiAudio", MessageBoxButton.OK, MessageBoxImage.Information);
            }
        }
        catch (Exception ex)
        {
            App.LogUnhandledException("MainViewModel.RenameEndpoints", ex);
        }
    }

    private async void InstallDriver()
    {
        if (Interlocked.CompareExchange(ref _driverInstallInProgress, 1, 0) != 0)
            return;

        try
        {
            var result = await Task.Run(() => DriverSetup.InstallDriver());
            await Task.Run(() => _engine.RefreshDevices());
            LoadDevices();
            await RunSetupChecksAsync();

            if (result == DriverInstallResult.Success)
            {
                WpfMessageBox.Show("MultiCaster virtual audio driver installed and activated!", "MultiAudio Setup", MessageBoxButton.OK, MessageBoxImage.Information);
            }
            else if (result == DriverInstallResult.RestartRequired)
            {
                WpfMessageBox.Show("Driver was installed, but Windows requires a system restart before the virtual audio endpoints become active.", "System Restart Required", MessageBoxButton.OK, MessageBoxImage.Information);
            }
            else
            {
                WpfMessageBox.Show("Could not complete driver installation. Please make sure you accepted the administrator prompt and have internet access if downloading VB-CABLE.", "MultiAudio Driver Setup", MessageBoxButton.OK, MessageBoxImage.Warning);
            }
        }
        catch (Exception ex)
        {
            App.LogUnhandledException("MainViewModel.InstallDriver", ex);
        }
        finally
        {
            Interlocked.Exchange(ref _driverInstallInProgress, 0);
        }
    }

    private void OpenSoundSettings()
    {
        try
        {
            Process.Start(new ProcessStartInfo
            {
                FileName = "ms-settings:sound",
                UseShellExecute = true
            });
        }
        catch (Exception ex)
        {
            WpfMessageBox.Show($"Could not open Windows Sound settings: {ex.Message}", "MultiAudio", MessageBoxButton.OK, MessageBoxImage.Warning);
        }
    }

    private async void RefreshDevices()
    {
        if (Interlocked.CompareExchange(ref _refreshInProgress, 1, 0) != 0)
            return;

        try
        {
            await Task.Run(() => _engine.RefreshDevices());
            LoadDevices();
            await RunSetupChecksAsync();
        }
        catch (Exception ex)
        {
            App.LogUnhandledException("MainViewModel.RefreshDevices", ex);
        }
        finally
        {
            Interlocked.Exchange(ref _refreshInProgress, 0);
        }
    }

    private void OnDefaultDeviceChanged(bool isDefault)
    {
        WpfApplication.Current?.Dispatcher.InvokeAsync(() =>
        {
            IsCableInputDefault = isDefault;
            CheckCableDefault = isDefault;
            OnPropertyChanged(nameof(ManualOverrideNotice));
            OnPropertyChanged(nameof(HasManualOverrideNotice));
            foreach (var dev in Devices)
            {
                dev.NotifyRoutingStateChanged();
            }
        });
    }

    private void OnEngineMasterVolumeChanged(float volume, bool muted)
    {
        WpfApplication.Current?.Dispatcher.InvokeAsync(() =>
        {
            _syncingMasterFromEngine = true;
            try
            {
                MasterVolume = volume;
                MasterMuted = muted;
            }
            finally
            {
                _syncingMasterFromEngine = false;
            }
        });
    }

    private void OnDeviceStateChanged(string deviceId, DeviceStreamingState state, string? error)
    {
        WpfApplication.Current?.Dispatcher.InvokeAsync(() =>
        {
            var dev = Devices.FirstOrDefault(d => d.Id == deviceId);
            dev?.UpdateState(state, error);
        });
    }

    private void OnDeviceLevelsUpdated(string deviceId, float peak, float rms)
    {
        if (!_isWindowVisible) return;
        // Thread-safe lookup from snapshot dictionary (never enumerate ObservableCollection from WASAPI thread).
        if (_deviceLookup.TryGetValue(deviceId, out var dev))
        {
            dev.UpdatePendingLevels(peak, rms);
            if (rms > 0.001f && !_checkSignalReceived)
            {
                _checkSignalReceived = true;
                WpfApplication.Current?.Dispatcher.InvokeAsync(() => OnPropertyChanged(nameof(CheckSignalReceived)));
            }
        }
    }

    private void OnDiagnosticsUpdated(DiagnosticsSnapshot snapshot)
    {
        if (!_isWindowVisible && !IsDiagnosticsExpanded)
        {
            if (snapshot.CaptureRms > 0.001f && !CheckSignalReceived)
            {
                WpfApplication.Current?.Dispatcher.InvokeAsync(() => CheckSignalReceived = true);
            }
            return;
        }

        WpfApplication.Current?.Dispatcher.InvokeAsync(() =>
        {
            Diagnostics.Update(snapshot, id =>
            {
                var dev = Devices.FirstOrDefault(d => d.Id == id);
                return (dev?.Name ?? id, dev?.DriverLatencyMs ?? 25.0, dev?.MeasuredLatencyMs);
            });

            // Update TargetMs on active device item view models
            foreach (var (devId, diag) in snapshot.Devices)
            {
                var dev = Devices.FirstOrDefault(d => d.Id == devId);
                if (dev != null && diag.TargetMs > 0)
                {
                    dev.TargetMs = diag.TargetMs;
                }
            }

            if (snapshot.CaptureRms > 0.001f && !CheckSignalReceived)
            {
                CheckSignalReceived = true;
            }
        });
    }

    private void OnDevicesListChanged()
    {
        WpfApplication.Current?.Dispatcher.InvokeAsync(LoadDevices);
    }
}
