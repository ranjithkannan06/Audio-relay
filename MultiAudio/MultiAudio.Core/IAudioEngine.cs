using System;
using System.Collections.Generic;

namespace MultiAudio.Core;

public enum DeviceStreamingState
{
    Playing,
    Gated,
    Resetting,
    Error,
    Starved,
    Stalled,
    Disconnected
}

public enum BufferProfile
{
    Low,                 // ~10ms buffer
    Balanced,            // ~25ms buffer
    Safe,                // ~50ms buffer
    LowLatencyWiredOnly  // ~10ms buffer, wired only (Bluetooth excluded)
}

public class DeviceOutputInfo
{
    public string Id { get; set; } = "";
    public string Name { get; set; } = "";
    public int SampleRate { get; set; }
    public int BitsPerSample { get; set; }
    public int Channels { get; set; }
    public bool Enabled { get; set; } = true;
    public float Volume { get; set; } = 1.0f; // 0.0 to 1.0
    public bool Muted { get; set; } = false;
    public double DelayMs { get; set; } = 0.0;
    public double DriverLatencyMs { get; set; }
    public double? MeasuredLatencyMs { get; set; }
    public DateTime? MeasuredDate { get; set; }
    public DeviceStreamingState State { get; set; } = DeviceStreamingState.Gated;
    public float PeakLevel { get; set; } // 0.0 to 1.0
    public float RmsLevel { get; set; } // 0.0 to 1.0
    public string? LastError { get; set; }
    public double TargetMs { get; set; } = 10.0;
    public double QueuedMs { get; set; }
    public long SkipEvents { get; set; }
    public double DriftPpm { get; set; }
    public bool IsBluetooth { get; set; }
    public bool IsStarved { get; set; }
    public bool IsStandingQueue { get; set; }
}

public class DeviceDiagnostics
{
    public float BufferFillPercent { get; set; }
    public double QueuedMs { get; set; }
    public long Underruns { get; set; }
    public long Overflows { get; set; }
    public long UnderrunEvents { get; set; }
    public long UnderrunFrames { get; set; }
    public long OverflowEvents { get; set; }
    public long OverflowFrames { get; set; }
    public long SkipEvents { get; set; }
    public double DriftPpm { get; set; }
    public double ResampleRatio { get; set; }
    public double TargetMs { get; set; }
    public bool IsStarved { get; set; }
    public bool IsStandingQueue { get; set; }
}

public class DiagnosticsSnapshot
{
    public float CaptureRms { get; set; }
    public int ChunksPerSecond { get; set; }
    public Dictionary<string, DeviceDiagnostics> Devices { get; set; } = new();
}

public interface IAudioEngine : IDisposable
{
    bool IsCableInputDefault { get; }
    bool IsCableDevicesFound { get; }
    bool IsRoutingActive { get; }
    float MasterVolume { get; set; }
    bool MasterMuted { get; set; }
    BufferProfile Profile { get; set; }
    bool AutoAddNewDevices { get; set; }
    bool KeepMultiCasterAsDefault { get; set; }
    string? ManualOverrideNotice { get; }

    IReadOnlyList<DeviceOutputInfo> GetDevices();
    void SetDeviceEnabled(string deviceId, bool enabled);
    void SetDeviceVolume(string deviceId, float volume);
    void SetDeviceMuted(string deviceId, bool muted);
    void SetDeviceDelay(string deviceId, double delayMs);
    void ResetDevice(string deviceId);

    event Action<bool>? DefaultDeviceChanged; // isCableInputDefault
    event Action<string, DeviceStreamingState, string?>? DeviceStateChanged; // deviceId, state, error
    event Action<string, float, float>? DeviceLevelsUpdated; // deviceId, peak, rms
    event Action<float, bool>? MasterVolumeChanged; // masterVolume, masterMuted
    event Action<DiagnosticsSnapshot>? DiagnosticsUpdated; // ~1 Hz
    event Action? DevicesListChanged;

    void Start();
    void Stop();
    void RefreshDevices();
}
