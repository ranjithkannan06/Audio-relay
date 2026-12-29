using System;
using System.Windows.Input;
using System.Windows.Media;
using MultiAudio.Core;
using Brush = System.Windows.Media.Brush;
using Color = System.Windows.Media.Color;
using Brushes = System.Windows.Media.Brushes;

namespace MultiAudio.App;

public class DeviceItemViewModel : ViewModelBase
{
    private readonly IAudioEngine _engine;
    private bool _enabled;
    private float _volume;
    private bool _muted;
    private double _delayMs;
    private DeviceStreamingState _state;
    private string? _lastError;
    private float _pendingPeak;
    private float _pendingRms;
    private float _currentDisplayLevel;

    public string Id { get; }
    private string _name;
    public string Name
    {
        get => _name;
        private set => SetProperty(ref _name, value);
    }
    public int SampleRate { get; }
    public int BitsPerSample { get; }
    public int Channels { get; }
    public double DriverLatencyMs { get; private set; }
    public double? MeasuredLatencyMs { get; private set; }
    public DateTime? MeasuredDate { get; private set; }

    public string FormatLabel => $"{SampleRate / 1000.0:0.#} kHz, {BitsPerSample}-bit";

    public string DriverLatencyBadge => $"Driver: {DriverLatencyMs:F0} ms";

    public string MeasuredLatencyBadge => MeasuredLatencyMs.HasValue
        ? $"Measured: {MeasuredLatencyMs.Value:F0} ms"
        : "Measured: not measured";

    public string MeasuredTooltip => MeasuredDate.HasValue
        ? $"Measured on {MeasuredDate.Value:yyyy-MM-dd HH:mm}"
        : "No round-trip calibration recorded yet";

    public bool Enabled
    {
        get => _enabled;
        set
        {
            if (SetProperty(ref _enabled, value))
            {
                _engine.SetDeviceEnabled(Id, value);
                if (!value)
                {
                    _currentDisplayLevel = 0;
                    OnPropertyChanged(nameof(LevelWidthPercent));
                }
                SaveDeviceSettings();
            }
        }
    }

    public float Volume
    {
        get => _volume;
        set
        {
            var clamped = Math.Clamp(value, 0f, 1f);
            if (SetProperty(ref _volume, clamped))
            {
                _engine.SetDeviceVolume(Id, clamped);
                OnPropertyChanged(nameof(VolumePercent));
                OnPropertyChanged(nameof(VolumePercentText));
                OnPropertyChanged(nameof(EffectiveLevelText));
                SaveDeviceSettings();
            }
        }
    }

    public double VolumePercent
    {
        get => Math.Round(_volume * 100);
        set => Volume = (float)(value / 100.0);
    }

    public string VolumePercentText => $"{VolumePercent:0}%";

    public float EffectiveLevelLinear => (_muted || _engine.MasterMuted) ? 0.0f : (_volume * _engine.MasterVolume);
    public int EffectiveLevelPercent => (int)Math.Round(EffectiveLevelLinear * 100);
    public string EffectiveLevelDb => EffectiveLevelLinear <= 0.0001f ? "-∞ dB" : $"{20.0 * Math.Log10(EffectiveLevelLinear):F1} dB";
    public string EffectiveLevelText => $"Effective: {EffectiveLevelPercent}% ({EffectiveLevelDb})";

    public bool Muted
    {
        get => _muted;
        set
        {
            if (SetProperty(ref _muted, value))
            {
                _engine.SetDeviceMuted(Id, value);
                OnPropertyChanged(nameof(MuteIcon));
                OnPropertyChanged(nameof(EffectiveLevelText));
                SaveDeviceSettings();
            }
        }
    }

    public string MuteIcon => _muted ? "🔇" : "🔊";

    public double DelayMs
    {
        get => _delayMs;
        set
        {
            if (!double.IsFinite(value)) return;
            var clamped = Math.Clamp(Math.Round(value), 0.0, 500.0);
            if (SetProperty(ref _delayMs, clamped))
            {
                _engine.SetDeviceDelay(Id, clamped);
                OnPropertyChanged(nameof(DelayText));
                SaveDeviceSettings();
            }
        }
    }

    private void SaveDeviceSettings()
    {
        try
        {
            var storage = DeviceSettingsStorage.Load();
            storage.Devices[Id] = new SavedDeviceSettings
            {
                DeviceId = Id,
                DeviceName = Name,
                Enabled = _enabled,
                Volume = _volume,
                Muted = _muted,
                DelayMs = _delayMs
            };
            storage.Save();
        }
        catch { }
    }

    public string DelayText
    {
        get => $"{_delayMs:0}";
        set
        {
            if (double.TryParse(value, out var d))
            {
                DelayMs = d;
            }
            else
            {
                OnPropertyChanged(nameof(DelayText));
            }
        }
    }

    private double _targetMs = 10.0;
    public double TargetMs
    {
        get => _targetMs;
        set
        {
            if (SetProperty(ref _targetMs, value))
            {
                OnPropertyChanged(nameof(BufferTargetText));
            }
        }
    }

    public string BufferTargetText => $"buffer target: {TargetMs:F0} ms (auto)";

    public DeviceStreamingState State
    {
        get => _state;
        set
        {
            if (SetProperty(ref _state, value))
            {
                OnPropertyChanged(nameof(StateText));
                OnPropertyChanged(nameof(StateBrush));
                OnPropertyChanged(nameof(StateBackground));
            }
        }
    }

    public string StateText => State switch
    {
        DeviceStreamingState.Playing => !_engine.IsRoutingActive ? "Paused" : "Playing",
        DeviceStreamingState.Gated => "Gated",
        DeviceStreamingState.Resetting => "Resetting",
        DeviceStreamingState.Starved => "Starved",
        DeviceStreamingState.Stalled => "Stalled",
        DeviceStreamingState.Disconnected => "Disconnected",
        DeviceStreamingState.Error => "Error",
        _ => State.ToString()
    };

    public Brush StateBrush => State switch
    {
        DeviceStreamingState.Playing => !_engine.IsRoutingActive
            ? new SolidColorBrush(Color.FromRgb(245, 158, 11))  // #f59e0b (amber)
            : new SolidColorBrush(Color.FromRgb(34, 197, 94)),   // #22c55e (green)
        DeviceStreamingState.Gated => new SolidColorBrush(Color.FromRgb(161, 161, 170)), // #a1a1aa (gray)
        DeviceStreamingState.Resetting => new SolidColorBrush(Color.FromRgb(245, 158, 11)), // #f59e0b (amber)
        DeviceStreamingState.Starved => new SolidColorBrush(Color.FromRgb(239, 68, 68)),    // #ef4444 (red)
        DeviceStreamingState.Stalled => new SolidColorBrush(Color.FromRgb(245, 158, 11)),    // #f59e0b (amber)
        DeviceStreamingState.Disconnected => new SolidColorBrush(Color.FromRgb(161, 161, 170)), // #a1a1aa (gray)
        DeviceStreamingState.Error => new SolidColorBrush(Color.FromRgb(239, 68, 68)),    // #ef4444 (red)
        _ => Brushes.Gray
    };

    public Brush StateBackground => State switch
    {
        DeviceStreamingState.Playing => !_engine.IsRoutingActive
            ? new SolidColorBrush(Color.FromArgb(40, 245, 158, 11)) // translucent amber
            : new SolidColorBrush(Color.FromArgb(40, 34, 197, 94)),
        DeviceStreamingState.Gated => new SolidColorBrush(Color.FromArgb(40, 161, 161, 170)),
        DeviceStreamingState.Resetting => new SolidColorBrush(Color.FromArgb(40, 245, 158, 11)),
        DeviceStreamingState.Starved => new SolidColorBrush(Color.FromArgb(40, 239, 68, 68)),
        DeviceStreamingState.Stalled => new SolidColorBrush(Color.FromArgb(40, 245, 158, 11)),
        DeviceStreamingState.Disconnected => new SolidColorBrush(Color.FromArgb(40, 161, 161, 170)),
        DeviceStreamingState.Error => new SolidColorBrush(Color.FromArgb(40, 239, 68, 68)),
        _ => Brushes.Transparent
    };

    public void NotifyRoutingStateChanged()
    {
        OnPropertyChanged(nameof(StateText));
        OnPropertyChanged(nameof(StateBrush));
        OnPropertyChanged(nameof(StateBackground));
    }

    public void UpdateEffectiveLevel()
    {
        OnPropertyChanged(nameof(EffectiveLevelLinear));
        OnPropertyChanged(nameof(EffectiveLevelPercent));
        OnPropertyChanged(nameof(EffectiveLevelDb));
        OnPropertyChanged(nameof(EffectiveLevelText));
    }

    public string? LastError
    {
        get => _lastError;
        set => SetProperty(ref _lastError, value);
    }

    public double LevelWidthPercent => Math.Clamp(_currentDisplayLevel * 100.0, 0.0, 100.0);

    public ICommand DecreaseDelayCommand { get; }
    public ICommand IncreaseDelayCommand { get; }
    public ICommand ToggleMuteCommand { get; }
    public ICommand ResetCommand { get; }

    public DeviceItemViewModel(DeviceOutputInfo info, IAudioEngine engine)
    {
        _engine = engine;
        Id = info.Id;
        _name = info.Name;
        SampleRate = info.SampleRate;
        BitsPerSample = info.BitsPerSample;
        Channels = info.Channels;
        DriverLatencyMs = info.DriverLatencyMs;
        MeasuredLatencyMs = info.MeasuredLatencyMs;
        MeasuredDate = info.MeasuredDate;

        _enabled = info.Enabled;
        _volume = info.Volume;
        _muted = info.Muted;
        _delayMs = info.DelayMs;
        _state = info.State;
        _lastError = info.LastError;
        _targetMs = info.TargetMs > 0 ? info.TargetMs : 10.0;

        DecreaseDelayCommand = new RelayCommand(() => DelayMs -= 5.0);
        IncreaseDelayCommand = new RelayCommand(() => DelayMs += 5.0);
        ToggleMuteCommand = new RelayCommand(() => Muted = !Muted);
        ResetCommand = new RelayCommand(Reset);
    }

    public void UpdateFrom(DeviceOutputInfo info)
    {
        Name = info.Name;
        if (Math.Abs(DriverLatencyMs - info.DriverLatencyMs) > 0.1)
        {
            DriverLatencyMs = info.DriverLatencyMs;
            OnPropertyChanged(nameof(DriverLatencyBadge));
        }
        UpdateState(info.State, info.LastError);
        if (info.TargetMs > 0)
        {
            TargetMs = info.TargetMs;
        }
    }

    public void UpdatePendingLevels(float peak, float rms)
    {
        _pendingPeak = peak;
        _pendingRms = rms;
    }

    public void FlushLevels()
    {
        if (!_enabled || _muted)
        {
            if (_currentDisplayLevel > 0.001f)
            {
                _currentDisplayLevel = 0;
                OnPropertyChanged(nameof(LevelWidthPercent));
            }
            return;
        }

        // Smooth decay/attack for visual meter
        float target = Math.Max(_pendingPeak, _pendingRms);
        if (target < 0) target = 0;
        if (target > 1) target = 1;

        if (target >= _currentDisplayLevel)
            _currentDisplayLevel = target;
        else
            _currentDisplayLevel = _currentDisplayLevel * 0.75f + target * 0.25f;

        OnPropertyChanged(nameof(LevelWidthPercent));
    }

    public void UpdateState(DeviceStreamingState state, string? error)
    {
        State = state;
        LastError = error;
    }

    public void Reset()
    {
        Volume = 1.0f;
        Muted = false;
        DelayMs = 0.0;
        _engine.ResetDevice(Id);
    }
}
