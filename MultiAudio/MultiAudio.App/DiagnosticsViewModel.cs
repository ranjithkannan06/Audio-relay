using System;
using System.Collections.ObjectModel;
using System.Linq;
using MultiAudio.Core;

namespace MultiAudio.App;

public class DeviceDiagItem : ViewModelBase
{
    private float _bufferFillPercent;
    private double _queuedMs;
    private long _underruns;
    private long _overflows;
    private long _underrunEvents;
    private long _underrunFrames;
    private long _overflowEvents;
    private long _overflowFrames;
    private long _skipEvents;
    private double _driftPpm;
    private double _resampleRatio;
    private double _targetMs = 10.0;
    private bool _isStarved;
    private bool _isStandingQueue;
    private double _driverLatencyMs = 25.0;
    private double? _measuredLatencyMs;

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

    public double QueuedMs
    {
        get => _queuedMs;
        set
        {
            if (SetProperty(ref _queuedMs, value))
            {
                OnPropertyChanged(nameof(QueueText));
                OnPropertyChanged(nameof(LatencyBudgetRingText));
                OnPropertyChanged(nameof(LatencyBudgetTotalText));
            }
        }
    }

    public string QueueText => $"{QueuedMs:F0} ms (tgt {TargetMs:F0} ms)";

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

    public long UnderrunEvents
    {
        get => _underrunEvents;
        set
        {
            if (SetProperty(ref _underrunEvents, value))
            {
                OnPropertyChanged(nameof(CountersDetailText));
            }
        }
    }

    public long UnderrunFrames
    {
        get => _underrunFrames;
        set
        {
            if (SetProperty(ref _underrunFrames, value))
            {
                OnPropertyChanged(nameof(CountersDetailText));
            }
        }
    }

    public long OverflowEvents
    {
        get => _overflowEvents;
        set
        {
            if (SetProperty(ref _overflowEvents, value))
            {
                OnPropertyChanged(nameof(CountersDetailText));
            }
        }
    }

    public long OverflowFrames
    {
        get => _overflowFrames;
        set
        {
            if (SetProperty(ref _overflowFrames, value))
            {
                OnPropertyChanged(nameof(CountersDetailText));
            }
        }
    }

    public long SkipEvents
    {
        get => _skipEvents;
        set
        {
            if (SetProperty(ref _skipEvents, value))
            {
                OnPropertyChanged(nameof(SkipEventsText));
            }
        }
    }

    public string SkipEventsText => $"{SkipEvents}";

    public double DriftPpm
    {
        get => _driftPpm;
        set
        {
            if (SetProperty(ref _driftPpm, value))
            {
                OnPropertyChanged(nameof(DriftPpmText));
            }
        }
    }

    public string DriftPpmText => $"{DriftPpm:+0;-0;0} ppm";

    public string CountersDetailText => $"Underruns: {UnderrunEvents} ev ({UnderrunFrames} fr) | Overflows: {OverflowEvents} ev ({OverflowFrames} fr)";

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

    public double TargetMs
    {
        get => _targetMs;
        set
        {
            if (SetProperty(ref _targetMs, value))
            {
                OnPropertyChanged(nameof(QueueText));
                OnPropertyChanged(nameof(LatencyBudgetRingText));
                OnPropertyChanged(nameof(LatencyBudgetTotalText));
            }
        }
    }

    public bool IsStarved
    {
        get => _isStarved;
        set => SetProperty(ref _isStarved, value);
    }

    public bool IsStandingQueue
    {
        get => _isStandingQueue;
        set => SetProperty(ref _isStandingQueue, value);
    }

    public double DriverLatencyMs
    {
        get => _driverLatencyMs;
        set
        {
            if (SetProperty(ref _driverLatencyMs, value))
            {
                OnPropertyChanged(nameof(LatencyBudgetRenderText));
                OnPropertyChanged(nameof(LatencyBudgetTotalText));
            }
        }
    }

    public double? MeasuredLatencyMs
    {
        get => _measuredLatencyMs;
        set
        {
            if (SetProperty(ref _measuredLatencyMs, value))
            {
                OnPropertyChanged(nameof(LatencyBudgetMeasuredText));
            }
        }
    }

    public double CaptureBufferMs => 10.0; // 10ms WASAPI event buffer (measured)
    public double EstimatedTotalMs => CaptureBufferMs + QueuedMs + DriverLatencyMs;

    public string LatencyBudgetCaptureText => $"{CaptureBufferMs:F0} ms (measured)";
    public string LatencyBudgetRingText => $"{QueuedMs:F0} ms (queue)";
    public string LatencyBudgetRenderText => $"{DriverLatencyMs:F0} ms (driver)";
    public string LatencyBudgetMeasuredText => MeasuredLatencyMs.HasValue ? $"{MeasuredLatencyMs.Value:F1} ms (measured)" : "not measured";
    public string LatencyBudgetTotalText => $"{EstimatedTotalMs:F0} ms (estimated)";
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
        Update(snapshot, id => (getDeviceName(id), 25.0, null));
    }

    public void Update(DiagnosticsSnapshot snapshot, Func<string, (string Name, double DriverLatencyMs, double? MeasuredLatencyMs)> getDeviceMetadata)
    {
        CaptureRms = snapshot.CaptureRms;
        ChunksPerSecond = snapshot.ChunksPerSecond;

        foreach (var (devId, diag) in snapshot.Devices)
        {
            var existing = Devices.FirstOrDefault(d => d.DeviceId == devId);
            if (existing == null)
            {
                var meta = getDeviceMetadata(devId);
                existing = new DeviceDiagItem
                {
                    DeviceId = devId,
                    DeviceName = meta.Name,
                    DriverLatencyMs = meta.DriverLatencyMs,
                    MeasuredLatencyMs = meta.MeasuredLatencyMs
                };
                Devices.Add(existing);
            }

            existing.BufferFillPercent = diag.BufferFillPercent;
            existing.QueuedMs = diag.QueuedMs;
            existing.Underruns = diag.Underruns;
            existing.Overflows = diag.Overflows;
            existing.UnderrunEvents = diag.UnderrunEvents;
            existing.UnderrunFrames = diag.UnderrunFrames;
            existing.OverflowEvents = diag.OverflowEvents;
            existing.OverflowFrames = diag.OverflowFrames;
            existing.SkipEvents = diag.SkipEvents;
            existing.DriftPpm = diag.DriftPpm;
            existing.ResampleRatio = diag.ResampleRatio;
            existing.TargetMs = diag.TargetMs > 0 ? diag.TargetMs : 10.0;
            existing.IsStarved = diag.IsStarved;
            existing.IsStandingQueue = diag.IsStandingQueue;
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
