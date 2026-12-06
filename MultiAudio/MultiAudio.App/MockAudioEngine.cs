using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using MultiAudio.Core;
using Timer = System.Threading.Timer;

namespace MultiAudio.App;

public class MockAudioEngine : IAudioEngine
{
    private readonly List<DeviceOutputInfo> _devices = new();
    private readonly Timer? _meterTimer;
    private readonly Timer? _diagnosticsTimer;
    private float _masterVolume = 1.0f;
    private bool _masterMuted = false;
    private BufferProfile _profile = BufferProfile.Balanced;
    private bool _isDisposed = false;
    private double _timeCounter = 0;

    public bool IsCableInputDefault { get; set; } = true;
    public bool IsCableDevicesFound { get; set; } = true;
    public bool IsRoutingActive { get; set; } = true;
    public bool AutoAddNewDevices { get; set; } = true;
    public bool KeepMultiCasterAsDefault { get; set; } = true;
    public string? ManualOverrideNotice { get; set; }

    public float MasterVolume
    {
        get => _masterVolume;
        set
        {
            float clamped = Math.Clamp(value, 0f, 1f);
            if (Math.Abs(_masterVolume - clamped) > 0.001f)
            {
                _masterVolume = clamped;
                MasterVolumeChanged?.Invoke(_masterVolume, _masterMuted);
            }
        }
    }

    public bool MasterMuted
    {
        get => _masterMuted;
        set
        {
            if (_masterMuted != value)
            {
                _masterMuted = value;
                MasterVolumeChanged?.Invoke(_masterVolume, _masterMuted);
            }
        }
    }

    public BufferProfile Profile
    {
        get => _profile;
        set => _profile = value;
    }

    public event Action<bool>? DefaultDeviceChanged;
    public event Action<string, DeviceStreamingState, string?>? DeviceStateChanged;
    public event Action<string, float, float>? DeviceLevelsUpdated;
    public event Action<float, bool>? MasterVolumeChanged;
    public event Action<DiagnosticsSnapshot>? DiagnosticsUpdated;
    public event Action? DevicesListChanged;

    public MockAudioEngine()
    {
        _devices.Add(new DeviceOutputInfo
        {
            Id = "device-realtek-speakers",
            Name = "Speakers (Realtek(R) Audio)",
            SampleRate = 48000,
            BitsPerSample = 24,
            Channels = 2,
            Enabled = true,
            Volume = 1.0f,
            Muted = false,
            DelayMs = 0.0,
            DriverLatencyMs = 12.0,
            MeasuredLatencyMs = 14.5,
            MeasuredDate = DateTime.Now.AddMinutes(-45),
            State = DeviceStreamingState.Playing
        });

        _devices.Add(new DeviceOutputInfo
        {
            Id = "device-bluetooth-headphones",
            Name = "Headphones (WH-1000XM4 Bluetooth)",
            SampleRate = 44100,
            BitsPerSample = 16,
            Channels = 2,
            Enabled = true,
            Volume = 0.85f,
            Muted = false,
            DelayMs = 85.0,
            DriverLatencyMs = 140.0,
            MeasuredLatencyMs = 158.0,
            MeasuredDate = DateTime.Now.AddHours(-2),
            State = DeviceStreamingState.Playing
        });

        _devices.Add(new DeviceOutputInfo
        {
            Id = "device-usb-dac",
            Name = "Line Out (FiiO USB DAC)",
            SampleRate = 96000,
            BitsPerSample = 32,
            Channels = 2,
            Enabled = false,
            Volume = 0.70f,
            Muted = false,
            DelayMs = 0.0,
            DriverLatencyMs = 8.0,
            MeasuredLatencyMs = null,
            State = DeviceStreamingState.Gated
        });

        // 10 Hz simulated meter updates
        _meterTimer = new Timer(OnMeterTick, null, 100, 100);

        // 1 Hz simulated diagnostics updates
        _diagnosticsTimer = new Timer(OnDiagnosticsTick, null, 1000, 1000);
    }

    private void OnMeterTick(object? state)
    {
        if (_isDisposed) return;
        _timeCounter += 0.1;

        float masterMult = _masterMuted ? 0f : _masterVolume;

        foreach (var dev in _devices)
        {
            if (!dev.Enabled || dev.Muted || _masterMuted)
            {
                dev.PeakLevel = 0f;
                dev.RmsLevel = 0f;
            }
            else
            {
                // Generate simulated dynamic audio pulse
                double wave = Math.Sin(_timeCounter * 3.0) * 0.4 + 0.5;
                float rms = (float)(wave * dev.Volume * masterMult);
                float peak = Math.Min(1.0f, rms * 1.25f);

                dev.RmsLevel = rms;
                dev.PeakLevel = peak;
            }

            DeviceLevelsUpdated?.Invoke(dev.Id, dev.PeakLevel, dev.RmsLevel);
        }
    }

    private void OnDiagnosticsTick(object? state)
    {
        if (_isDisposed) return;

        var snapshot = new DiagnosticsSnapshot
        {
            CaptureRms = _masterMuted ? 0f : 0.038f * _masterVolume,
            ChunksPerSecond = 100
        };

        foreach (var dev in _devices)
        {
            snapshot.Devices[dev.Id] = new DeviceDiagnostics
            {
                BufferFillPercent = dev.Enabled ? 48.5f + (float)(Math.Sin(_timeCounter) * 4.0) : 0f,
                Underruns = 0,
                Overflows = 0,
                ResampleRatio = 1.00004
            };
        }

        DiagnosticsUpdated?.Invoke(snapshot);
    }

    public IReadOnlyList<DeviceOutputInfo> GetDevices()
    {
        lock (_devices)
        {
            return _devices.ToList();
        }
    }

    public void SetDeviceEnabled(string deviceId, bool enabled)
    {
        lock (_devices)
        {
            var dev = _devices.FirstOrDefault(d => d.Id == deviceId);
            if (dev != null)
            {
                dev.Enabled = enabled;
                dev.State = enabled ? DeviceStreamingState.Playing : DeviceStreamingState.Gated;
                DeviceStateChanged?.Invoke(deviceId, dev.State, null);
            }
        }
    }

    public void SetDeviceVolume(string deviceId, float volume)
    {
        lock (_devices)
        {
            var dev = _devices.FirstOrDefault(d => d.Id == deviceId);
            if (dev != null)
            {
                dev.Volume = Math.Clamp(volume, 0f, 1f);
            }
        }
    }

    public void SetDeviceMuted(string deviceId, bool muted)
    {
        lock (_devices)
        {
            var dev = _devices.FirstOrDefault(d => d.Id == deviceId);
            if (dev != null)
            {
                dev.Muted = muted;
            }
        }
    }

    public void SetDeviceDelay(string deviceId, double delayMs)
    {
        lock (_devices)
        {
            var dev = _devices.FirstOrDefault(d => d.Id == deviceId);
            if (dev != null)
            {
                dev.DelayMs = Math.Clamp(delayMs, 0.0, 1000.0);
            }
        }
    }

    public void ResetDevice(string deviceId)
    {
        lock (_devices)
        {
            var dev = _devices.FirstOrDefault(d => d.Id == deviceId);
            if (dev != null)
            {
                dev.Volume = 1.0f;
                dev.Muted = false;
                dev.DelayMs = 0.0;
                dev.State = DeviceStreamingState.Resetting;
                DeviceStateChanged?.Invoke(deviceId, DeviceStreamingState.Resetting, null);

                // Simulate brief reset then playing
                ThreadPool.QueueUserWorkItem(_ =>
                {
                    Thread.Sleep(300);
                    lock (_devices)
                    {
                        dev.State = dev.Enabled ? DeviceStreamingState.Playing : DeviceStreamingState.Gated;
                        DeviceStateChanged?.Invoke(deviceId, dev.State, null);
                    }
                });
            }
        }
    }

    public void Start()
    {
        IsRoutingActive = true;
    }

    public void Stop()
    {
        IsRoutingActive = false;
    }

    public void RefreshDevices()
    {
        DefaultDeviceChanged?.Invoke(IsCableInputDefault);
        DevicesListChanged?.Invoke();
    }

    public void Dispose()
    {
        _isDisposed = true;
        _meterTimer?.Dispose();
        _diagnosticsTimer?.Dispose();
    }
}
