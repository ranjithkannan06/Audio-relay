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
        set => SetProperty(ref _checkCableInput, value);
    }

    public bool CheckCableOutput
    {
        get => _checkCableOutput;
        set => SetProperty(ref _checkCableOutput, value);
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

    public ICommand ToggleSettingsCommand { get; }
    public ICommand CloseSettingsCommand { get; }
    public ICommand ToggleMasterMuteCommand { get; }
    public ICommand RefreshDevicesCommand { get; }
    public ICommand OpenSoundSettingsCommand { get; }
    public ICommand RecheckSetupCommand { get; }
    public ICommand ToggleSetupPanelCommand { get; }
    public ICommand ToggleDiagnosticsCommand { get; }

    public MainViewModel(IAudioEngine engine)
    {
        _engine = engine;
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
        var list = _engine.GetDevices();
        foreach (var item in list)
        {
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

        // Automatically expand setup panel if any check fails
        if (!result.CableInputPresent || !result.CableOutputPresent || !result.CableInputIsDefault)
        {
            IsSetupPanelExpanded = true;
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
            Diagnostics.Update(snapshot, id => Devices.FirstOrDefault(d => d.Id == id)?.Name ?? id);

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
