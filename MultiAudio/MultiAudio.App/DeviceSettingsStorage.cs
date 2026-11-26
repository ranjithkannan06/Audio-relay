using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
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

    public static AppSettingsModel Load() => LoadSettings();

    public static AppSettingsModel LoadSettings()
    {
        lock (FileLock)
        {
            try
            {
                if (File.Exists(SettingsFilePath))
                {
                    string json = File.ReadAllText(SettingsFilePath);
                    var settings = JsonSerializer.Deserialize<AppSettingsModel>(json);
                    if (settings != null) return settings;
                }
            }
            catch { }
            return new AppSettingsModel();
        }
    }

    public static void SaveSettings(AppSettingsModel model)
    {
        lock (FileLock)
        {
            try
            {
                Directory.CreateDirectory(SettingsDir);
                string json = JsonSerializer.Serialize(model, new JsonSerializerOptions { WriteIndented = true });
                string temp = SettingsFilePath + ".tmp";
                File.WriteAllText(temp, json);
                File.Move(temp, SettingsFilePath, true);
            }
            catch { }
        }
    }
}
