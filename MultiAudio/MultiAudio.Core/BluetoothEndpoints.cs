using Microsoft.Win32;

namespace MultiAudio.Core;

// Windows groups the software audio endpoint and its physical PnP device by
// container ID. A friendly name is user-editable and cannot identify transport.
public sealed class BluetoothEndpoints
{
    private const string Root = @"SYSTEM\CurrentControlSet\Enum\";
    private readonly HashSet<Guid> containers = new();

    public BluetoothEndpoints()
    {
        foreach (string bus in new[] { "BTHENUM", "BTHLEDEVICE", "BTHHFENUM", "BTHLE" })
        {
            try
            {
                using var devices = Registry.LocalMachine.OpenSubKey(Root + bus);
                if (devices == null) continue;
                foreach (var model in devices.GetSubKeyNames())
                {
                    using var instances = devices.OpenSubKey(model);
                    if (instances == null) continue;
                    foreach (var instance in instances.GetSubKeyNames())
                    {
                        using var key = instances.OpenSubKey(instance);
                        if (ReadContainer(key) is Guid id) containers.Add(id);
                    }
                }
            }
            catch (UnauthorizedAccessException) { }
            catch (IOException) { }
        }
    }

    private static Guid? ReadContainer(RegistryKey? key)
    {
        if (!Guid.TryParse(key?.GetValue("ContainerID") as string, out var id)) return null;
        // Root container shared by devices built into the computer.
        return id == Guid.Empty || id == new Guid("00000000-0000-0000-ffff-ffffffffffff") ? null : id;
    }

    public bool Contains(string endpointId)
    {
        using var key = Registry.LocalMachine.OpenSubKey(Root + @"SWD\MMDEVAPI\" + endpointId);
        return ReadContainer(key) is Guid id && containers.Contains(id);
    }
}
