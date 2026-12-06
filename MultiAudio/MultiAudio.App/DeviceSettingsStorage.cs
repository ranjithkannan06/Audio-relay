using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Threading;
using MultiAudio.Core;

namespace MultiAudio.App;

public class DeviceSettingsEntry
{
    public string DeviceId { get; set; } = "";
    public string DeviceName { get; set; } = "";
    public float Volume { get; set; } = 0.5f;
    public bool Muted { get; set; }
    public double DelayMs { get; set; }
    public bool Enabled { get; set; } = true;
}

public class SavedDeviceSettings : DeviceSettingsEntry
{
}

public class AppSettingsModel
{
    public float? MasterVolume { get; set; } = 0.8f;
    public bool MasterMuted { get; set; }
    public bool AutoAddNewDevices { get; set; } = true;
    public bool KeepMultiCasterAsDefault { get; set; } = true;
    public BufferProfile Profile { get; set; } = BufferProfile.Balanced;
    public Dictionary<string, DeviceSettingsEntry> Devices { get; set; } = new(StringComparer.OrdinalIgnoreCase);

    public void Save()
    {
        DeviceSettingsStorage.SaveSettings(this);
    }
}

public static class DeviceSettingsStorage
{
    private static readonly string SettingsDir = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "MultiAudio");
    private static readonly string SettingsFilePath = Path.Combine(SettingsDir, "settings.json");
    private static readonly object FileLock = new();
    private static readonly JsonSerializerOptions SerializerOptions = new() { WriteIndented = true };

    private static AppSettingsModel? _cachedModel;
    private static System.Threading.Timer? _debounceTimer;
    private static bool _dirty;

    public static AppSettingsModel Load() => LoadSettings();

    public static AppSettingsModel LoadSettings()
    {
        lock (FileLock)
        {
            if (_cachedModel != null)
            {
                return _cachedModel;
            }

            try
            {
                if (File.Exists(SettingsFilePath))
                {
                    string json = File.ReadAllText(SettingsFilePath);
                    var settings = JsonSerializer.Deserialize<AppSettingsModel>(json);
                    if (settings != null)
                    {
                        settings.Devices ??= new(StringComparer.OrdinalIgnoreCase);
                        _cachedModel = settings;
                        return _cachedModel;
                    }
                }
            }
            catch { }

            _cachedModel = new AppSettingsModel();
            return _cachedModel;
        }
    }

    public static void SaveSettings(AppSettingsModel model)
    {
        lock (FileLock)
        {
            _cachedModel = model;
            _dirty = true;
            _debounceTimer?.Dispose();
            _debounceTimer = new System.Threading.Timer(_ => FlushImmediate(), null, 350, Timeout.Infinite);
        }
    }

    public static void FlushImmediate()
    {
        lock (FileLock)
        {
            _debounceTimer?.Dispose();
            _debounceTimer = null;

            if (!_dirty || _cachedModel == null)
            {
                return;
            }

            _dirty = false;
            try
            {
                Directory.CreateDirectory(SettingsDir);
                string json = JsonSerializer.Serialize(_cachedModel, SerializerOptions);
                string temp = SettingsFilePath + ".tmp";
                File.WriteAllText(temp, json);
                File.Move(temp, SettingsFilePath, true);
            }
            catch { }
        }
    }
}
