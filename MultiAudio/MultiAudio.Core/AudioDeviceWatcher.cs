using System;
using NAudio.CoreAudioApi;
using NAudio.CoreAudioApi.Interfaces;

namespace MultiAudio.Core;

public class AudioDeviceWatcher : IMMNotificationClient
{
    private readonly MMDeviceEnumerator _enumerator;
    private readonly Action<bool> _onDefaultDeviceChanged;
    private readonly Action _onDevicesListChanged;

    public AudioDeviceWatcher(
        MMDeviceEnumerator enumerator,
        Action<bool> onDefaultDeviceChanged,
        Action onDevicesListChanged)
    {
        _enumerator = enumerator ?? throw new ArgumentNullException(nameof(enumerator));
        _onDefaultDeviceChanged = onDefaultDeviceChanged ?? throw new ArgumentNullException(nameof(onDefaultDeviceChanged));
        _onDevicesListChanged = onDevicesListChanged ?? throw new ArgumentNullException(nameof(onDevicesListChanged));
    }

    public void OnDefaultDeviceChanged(DataFlow dataFlow, Role role, string defaultDeviceId)
    {
        if (dataFlow != DataFlow.Render || (role != Role.Multimedia && role != Role.Console))
            return;

        try
        {
            if (string.IsNullOrEmpty(defaultDeviceId))
            {
                _onDefaultDeviceChanged(false);
                return;
            }

            // Use a callback-thread enumerator so COM RCWs never cross STA/MTA apartments.
            using var localEnumerator = new MMDeviceEnumerator();
            using MMDevice defaultDevice = localEnumerator.GetDevice(defaultDeviceId);
            bool isCableInput = AudioFiltering.IsCableInput(defaultDevice.FriendlyName);
            _onDefaultDeviceChanged(isCableInput);
        }
        catch
        {
            _onDefaultDeviceChanged(false);
        }
    }

    public void OnDeviceStateChanged(string deviceId, DeviceState newState)
    {
        _onDevicesListChanged();
    }

    public void OnDeviceAdded(string pwstrDeviceId)
    {
        _onDevicesListChanged();
    }

    public void OnDeviceRemoved(string deviceId)
    {
        _onDevicesListChanged();
    }

    public void OnPropertyValueChanged(string pwstrDeviceId, PropertyKey key)
    {
        // Property change (e.g. volume or name change)
    }
}
