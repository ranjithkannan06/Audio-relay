using Microsoft.Win32;
using MultiAudio.App;
using System.IO;

namespace MultiAudio.Tests;

[TestClass]
public sealed class TestIsolation
{
    private static readonly string Id = Guid.NewGuid().ToString("N");

    [AssemblyInitialize]
    public static void Initialize(TestContext context)
    {
        DeviceSettingsStorage.SettingsDir = Path.Combine(Path.GetTempPath(), "MultiAudioTests-" + Id);
        DefaultDeviceSwitcher.MultiAudioRegistryPath = @"Software\MultiAudioTests-" + Id;
    }

    [AssemblyCleanup]
    public static void Cleanup()
    {
        DeviceSettingsStorage.FlushImmediate();
        Registry.CurrentUser.DeleteSubKey(@"Software\MultiAudioTests-" + Id, false);
        var file = Path.Combine(DeviceSettingsStorage.SettingsDir, "settings.json");
        if (File.Exists(file)) File.Delete(file);
        if (Directory.Exists(DeviceSettingsStorage.SettingsDir))
            Directory.Delete(DeviceSettingsStorage.SettingsDir);
    }
}
