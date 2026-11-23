using System;
using System.Collections.ObjectModel;
using System.Linq;
using MultiAudio.Core;

namespace MultiAudio.App;

public class DeviceDiagItem : ViewModelBase
{
    private float _bufferFillPercent;
    private long _underruns;
    private long _overflows;
    private double _resampleRatio;

    public string DeviceId { get; set; } = "";
    public string DeviceName { get; set; } = "";

    public float BufferFillPercent
    {
        get => _bufferFillPercent;
        set
        {
            if (SetProperty(ref _bufferFillPercent, value))
            {
                OnPropertyChanged(nameof(BufferFillText));
            }
        }
    }

    public string BufferFillText => $"{BufferFillPercent:F0}%";

    public long Underruns
    {
        get => _underruns;
        set => SetProperty(ref _underruns, value);
    }

    public long Overflows
    {
        get => _overflows;
        set => SetProperty(ref _overflows, value);
    }

    public double ResampleRatio
    {
        get => _resampleRatio;
        set
        {
            if (SetProperty(ref _resampleRatio, value))
            {
                OnPropertyChanged(nameof(ResampleRatioText));
            }
        }
    }

    public string ResampleRatioText => $"{ResampleRatio:F5}x";
}

public class DiagnosticsViewModel : ViewModelBase
{
    private float _captureRms;
    private int _chunksPerSecond;

    public float CaptureRms
    {
        get => _captureRms;
        set
        {
            if (SetProperty(ref _captureRms, value))
            {
                OnPropertyChanged(nameof(CaptureRmsText));
                OnPropertyChanged(nameof(CaptureDbText));
            }
        }
    }

    public string CaptureRmsText => $"{CaptureRms:F3}";

    public string CaptureDbText
    {
        get
        {
            if (_captureRms <= 0.00001f) return "-∞ dB";
            var db = 20.0 * Math.Log10(_captureRms);
            return $"{db:F1} dB";
        }
    }

    public int ChunksPerSecond
    {
        get => _chunksPerSecond;
        set
        {
            if (SetProperty(ref _chunksPerSecond, value))
            {
                OnPropertyChanged(nameof(ChunksPerSecondText));
            }
        }
    }

    public string ChunksPerSecondText => $"{ChunksPerSecond} /s";

    public ObservableCollection<DeviceDiagItem> Devices { get; } = new();

    public void Update(DiagnosticsSnapshot snapshot, Func<string, string> getDeviceName)
    {
        CaptureRms = snapshot.CaptureRms;
        ChunksPerSecond = snapshot.ChunksPerSecond;

        foreach (var (devId, diag) in snapshot.Devices)
        {
            var existing = Devices.FirstOrDefault(d => d.DeviceId == devId);
            if (existing == null)
            {
                existing = new DeviceDiagItem
                {
                    DeviceId = devId,
                    DeviceName = getDeviceName(devId)
                };
                Devices.Add(existing);
            }

            existing.BufferFillPercent = diag.BufferFillPercent;
            existing.Underruns = diag.Underruns;
            existing.Overflows = diag.Overflows;
            existing.ResampleRatio = diag.ResampleRatio;
        }

        // Remove devices that are no longer in snapshot
        for (int i = Devices.Count - 1; i >= 0; i--)
        {
            if (!snapshot.Devices.ContainsKey(Devices[i].DeviceId))
            {
                Devices.RemoveAt(i);
            }
        }
    }
}
