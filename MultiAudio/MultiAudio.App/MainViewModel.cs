using System;
using System.Collections.ObjectModel;
using System.Diagnostics;
using System.Linq;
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
    private float _masterVolume;
    private bool _masterMuted;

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

    public string StatusChipText => IsCableInputDefault ? "● Active" : "⚠ MultiAudio is not default output";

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
                _engine.MasterVolume = clamped;
                OnPropertyChanged(nameof(MasterVolumePercent));
                OnPropertyChanged(nameof(MasterVolumePercentText));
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
                _engine.MasterMuted = value;
                OnPropertyChanged(nameof(MasterMuteIcon));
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

    public MainViewModel(IAudioEngine engine)
    {
        _engine = engine;
        var storage = DeviceSettingsStorage.Load();
        if (storage.MasterVolume.HasValue)
        {
            _engine.MasterVolume = storage.MasterVolume.Value;
        }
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
        RenameCableToMultiCasterCommand = new RelayCommand(() => EndpointRenamer.RenameEndpointsElevated());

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
        _engine.DiagnosticsUpdated += OnDiagnosticsUpdated;
        _engine.DevicesListChanged += OnDevicesListChanged;

        // Populate initial devices
        LoadDevices();

        // Run initial setup check
        RunSetupChecks();

        // 10 Hz UI Throttle Timer for smooth, ultra-low CPU level meter animation
        _uiThrottleTimer = new DispatcherTimer(DispatcherPriority.Render)
        {
            Interval = TimeSpan.FromMilliseconds(100)
        };
        _uiThrottleTimer.Tick += OnThrottleTick;
        _uiThrottleTimer.Start();
    }

    [System.Runtime.InteropServices.DllImport("kernel32.dll")]
    private static extern bool SetProcessWorkingSetSize(IntPtr proc, int min, int max);

    public void SetWindowVisibility(bool isVisible)
    {
        if (isVisible)
        {
            if (!_uiThrottleTimer.IsEnabled) _uiThrottleTimer.Start();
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
        // Flush level meters on UI thread ~10 times per second
        foreach (var dev in Devices)
        {
            dev.FlushLevels();
        }
    }

    private void LoadDevices()
    {
        Devices.Clear();
        var storage = DeviceSettingsStorage.Load();
        var list = _engine.GetDevices();
        foreach (var item in list)
        {
            if (storage.Devices.TryGetValue(item.Id, out var saved))
            {
                item.Enabled = saved.Enabled;
                item.Volume = saved.Volume;
                item.Muted = saved.Muted;
                item.DelayMs = saved.DelayMs;
                _engine.SetDeviceVolume(item.Id, saved.Volume);
                _engine.SetDeviceMuted(item.Id, saved.Muted);
                _engine.SetDeviceDelay(item.Id, saved.DelayMs);
                _engine.SetDeviceEnabled(item.Id, saved.Enabled);
            }
            Devices.Add(new DeviceItemViewModel(item, _engine));
        }
    }

    public void RunSetupChecks()
    {
        var result = SetupChecker.RunChecks(CheckSignalReceived);
        CheckCableInput = result.CableInputPresent;
        CheckCableOutput = result.CableOutputPresent;
        CheckCableDefault = result.CableInputIsDefault;
        IsCableInputDefault = result.CableInputIsDefault || _engine.IsCableInputDefault;
        OnPropertyChanged(nameof(IsDriverInstalled));
        OnPropertyChanged(nameof(IsDriverMissing));

        // Automatically expand setup panel if any check fails
        if (!result.CableInputPresent || !result.CableOutputPresent || !result.CableInputIsDefault)
        {
            IsSetupPanelExpanded = true;
        }
    }

    private void MakeCableInputDefault()
    {
        bool success = DefaultDeviceSwitcher.MakeCableInputDefault();
        RunSetupChecks();
        if (!success)
        {
            WpfMessageBox.Show("Could not set MultiAudio (CABLE Input) as default device automatically. Windows Sound Settings has been opened for manual selection.", "MultiAudio", MessageBoxButton.OK, MessageBoxImage.Information);
        }
    }

    private void RestorePreviousDefault()
    {
        bool success = DefaultDeviceSwitcher.RestorePreviousDefault();
        RunSetupChecks();
        if (!success)
        {
            WpfMessageBox.Show("No previous default audio device was saved or the device is no longer available.", "MultiAudio", MessageBoxButton.OK, MessageBoxImage.Information);
        }
    }

    private async void InstallDriver()
    {
        var result = await System.Threading.Tasks.Task.Run(() => DriverSetup.InstallDriver());
        RunSetupChecks();
        RefreshDevices();

        if (result == DriverInstallResult.Success)
        {
            WpfMessageBox.Show("VB-CABLE Driver installed successfully!", "MultiAudio Setup", MessageBoxButton.OK, MessageBoxImage.Information);
        }
        else if (result == DriverInstallResult.RestartRequired)
        {
            WpfMessageBox.Show("VB-CABLE Driver was installed, but Windows requires a system restart before the audio endpoints become active.", "System Restart Required", MessageBoxButton.OK, MessageBoxImage.Information);
        }
        else
        {
            WpfMessageBox.Show("Could not complete driver installation automatically. The VB-Audio website has been opened in your browser for manual download.", "MultiAudio Driver Setup", MessageBoxButton.OK, MessageBoxImage.Warning);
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

    private void RefreshDevices()
    {
        _engine.RefreshDevices();
        LoadDevices();
        RunSetupChecks();
    }

    private void OnDefaultDeviceChanged(bool isDefault)
    {
        WpfApplication.Current?.Dispatcher.InvokeAsync(() =>
        {
            IsCableInputDefault = isDefault;
            CheckCableDefault = isDefault;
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
        // Thread-safe update into pending buffers (non-blocking)
        var dev = Devices.FirstOrDefault(d => d.Id == deviceId);
        if (dev != null)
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
