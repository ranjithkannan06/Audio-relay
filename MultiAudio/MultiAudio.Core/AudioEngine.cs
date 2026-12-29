using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using NAudio.CoreAudioApi;
using NAudio.Dmo;
using NAudio.Wave;

namespace MultiAudio.Core;

public class AudioEngine : IAudioEngine, IMasterGainProvider
{
    private readonly MMDeviceEnumerator _deviceEnumerator;
    private readonly AudioDeviceWatcher _deviceWatcher;
    private volatile OutputDevicePipeline[] _outputs = Array.Empty<OutputDevicePipeline>();
    private readonly ConcurrentDictionary<string, OutputDevicePipeline> _pipelines = new();
    private readonly object _engineLock = new();

    private WasapiCapture? _capture;
    private MMDevice? _captureDevice;
    private string? _captureDeviceId;
    private bool _captureMmcssRegistered;
    private MmcssHelper.MmcssScope? _captureMmcssScope;
    private System.Threading.Timer? _diagnosticsTimer;

    private float _masterVolume = 1.0f;
    private bool _masterMuted;
    private BufferProfile _profile = BufferProfile.Balanced;
    private bool _isStarted;
    private bool _isDisposed;

    // Capture telemetry
    private int _captureChunksCounter;
    private float _currentCaptureRms;

    // Scratch buffer for capture conversion
    private float[] _captureStereoBuffer = Array.Empty<float>();

    public bool IsCableInputDefault { get; private set; }
    public bool IsCableDevicesFound { get; private set; }
    public bool IsRoutingActive => _isStarted && IsCableDevicesFound && IsCableInputDefault;

    public bool AutoAddNewDevices { get; set; } = true;
    public bool KeepMultiCasterAsDefault { get; set; } = true;
    public string? ManualOverrideNotice { get; private set; }
    public Action? RequestAssertDefaultDevice { get; set; }

    private readonly List<DateTime> _manualSwitchTimes = new();
    private readonly object _timerLock = new();
    private readonly object _cableInputLock = new();
    private System.Threading.Timer? _reassertTimer;
    private System.Threading.Timer? _refreshDebounceTimer;
    private MMDevice? _cableInputRenderDevice;
    private AudioEndpointVolumeNotificationDelegate? _cableInputVolumeHandler;

    private volatile bool _updatingCableEndpointVolume;

    public float MasterVolume
    {
        get => _masterVolume;
        set
        {
            float clamped = Math.Clamp(value, 0.0f, 1.0f);
            _masterVolume = clamped;
            SyncCableEndpointVolume(clamped, _masterMuted);
        }
    }

    public bool MasterMuted
    {
        get => _masterMuted;
        set
        {
            _masterMuted = value;
            SyncCableEndpointVolume(_masterVolume, value);
        }
    }

    private void SyncCableEndpointVolume(float volume, bool muted)
    {
        if (_updatingCableEndpointVolume) return;
        lock (_cableInputLock)
        {
            if (_cableInputRenderDevice == null || _isDisposed) return;
            _updatingCableEndpointVolume = true;
            try
            {
                var epVol = _cableInputRenderDevice.AudioEndpointVolume;
                if (Math.Abs(epVol.MasterVolumeLevelScalar - volume) > 0.005f)
                {
                    epVol.MasterVolumeLevelScalar = volume;
                }
                if (epVol.Mute != muted)
                {
                    epVol.Mute = muted;
                }
            }
            catch { }
            finally
            {
                _updatingCableEndpointVolume = false;
            }
        }
    }

    public BufferProfile Profile
    {
        get => _profile;
        set
        {
            if (_profile != value)
            {
                _profile = value;
                ReconfigureProfileOnActivePipelines();
            }
        }
    }

    public event Action<bool>? DefaultDeviceChanged;
    public event Action<string, DeviceStreamingState, string?>? DeviceStateChanged;
    public event Action<string, float, float>? DeviceLevelsUpdated;
    public event Action<float, bool>? MasterVolumeChanged;
    public event Action<DiagnosticsSnapshot>? DiagnosticsUpdated;
    public event Action? DevicesListChanged;

    public AudioEngine()
    {
        _deviceEnumerator = new MMDeviceEnumerator();
        _deviceWatcher = new AudioDeviceWatcher(
            _deviceEnumerator,
            OnDefaultDeviceNotification,
            OnDevicesListNotification
        );

        try
        {
            _deviceEnumerator.RegisterEndpointNotificationCallback(_deviceWatcher);
        }
        catch { }

        CheckDefaultDevice();
    }

    public void Start()
    {
        lock (_engineLock)
        {
            if (_isDisposed || _isStarted) return;
            _isStarted = true;

            RefreshDevices();

            _diagnosticsTimer = new System.Threading.Timer(
                OnDiagnosticsTimerTick,
                null,
                1000,
                1000
            );
        }
    }

    public void Stop()
    {
        lock (_engineLock)
        {
            if (!_isStarted) return;
            _isStarted = false;

            _diagnosticsTimer?.Dispose();
            _diagnosticsTimer = null;

            StopCapture();

            foreach (var pipeline in _pipelines.Values)
            {
                pipeline.Dispose();
            }
            _pipelines.Clear();
            _outputs = Array.Empty<OutputDevicePipeline>();
        }
    }

    private void CheckDefaultDevice()
    {
        try
        {
            using var enumerator = new MMDeviceEnumerator();
            using var defaultRender = enumerator.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia);
            IsCableInputDefault = defaultRender != null && AudioFiltering.IsCableInput(defaultRender.FriendlyName);

            // Hook CABLE / MultiCaster Input volume callback for hardware volume keys
            lock (_cableInputLock)
            {
                if (_cableInputRenderDevice == null && !_isDisposed)
                {
                    var endpoints = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active);
                    foreach (var ep in endpoints)
                    {
                        bool matched = false;
                        try
                        {
                            if (_cableInputRenderDevice == null && AudioFiltering.IsCableInput(ep.FriendlyName))
                            {
                                matched = true;
                                _cableInputRenderDevice = ep;
                                _cableInputVolumeHandler = (data) =>
                                {
                                    if (_updatingCableEndpointVolume) return;
                                    float newVol = Math.Clamp(data.MasterVolume, 0.0f, 1.0f);
                                    bool newMute = data.Muted;
                                    if (Math.Abs(_masterVolume - newVol) > 0.001f || _masterMuted != newMute)
                                    {
                                        _masterVolume = newVol;
                                        _masterMuted = newMute;
                                        MasterVolumeChanged?.Invoke(_masterVolume, _masterMuted);
                                    }
                                };
                                _cableInputRenderDevice.AudioEndpointVolume.OnVolumeNotification += _cableInputVolumeHandler;
                            }
                        }
                        catch
                        {
                            if (matched)
                            {
                                _cableInputRenderDevice = null;
                            }
                        }

                        if (!matched)
                        {
                            try { ep.Dispose(); } catch { }
                        }
                    }
                }
            }
        }
        catch
        {
            IsCableInputDefault = false;
        }
    }

    private void OnDefaultDeviceNotification(bool isCableInput)
    {
        bool changed = IsCableInputDefault != isCableInput;
        IsCableInputDefault = isCableInput;

        if (changed)
        {
            DefaultDeviceChanged?.Invoke(isCableInput);

            if (!isCableInput)
            {
                var now = DateTime.UtcNow;
                _manualSwitchTimes.RemoveAll(t => (now - t).TotalSeconds > 10.0);
                _manualSwitchTimes.Add(now);

                if (_manualSwitchTimes.Count >= 2)
                {
                    ManualOverrideNotice = "MultiCaster default re-assertion paused (2 manual switches within 10s detected).";
                }
                else if (KeepMultiCasterAsDefault)
                {
                    lock (_timerLock)
                    {
                        _reassertTimer?.Dispose();
                        _reassertTimer = new System.Threading.Timer(_ =>
                        {
                            if (!_isDisposed && KeepMultiCasterAsDefault && !IsCableInputDefault)
                            {
                                RequestAssertDefaultDevice?.Invoke();
                            }
                        }, null, 1000, Timeout.Infinite);
                    }
                }
            }
            else
            {
                ManualOverrideNotice = null;
            }

            // Gate/resume routing without clobbering user per-device Enabled settings.
            lock (_engineLock)
            {
                foreach (var pipeline in _pipelines.Values)
                {
                    pipeline.SetRoutingActive(isCableInput);
                }
            }
        }
    }

    private void OnDevicesListNotification()
    {
        if (_isDisposed) return;

        // Debounce bursty COM MMDevice plug/unplug notifications (e.g. Bluetooth spin-up bursts)
        lock (_timerLock)
        {
            if (_isDisposed) return;
            _refreshDebounceTimer?.Dispose();
            _refreshDebounceTimer = new System.Threading.Timer(_ =>
            {
                if (!_isDisposed && _isStarted)
                {
                    RefreshDevices();
                    DevicesListChanged?.Invoke();
                }
            }, null, 150, Timeout.Infinite);
        }
    }

    private void InitializeCapture()
    {
        StopCapture();

        try
        {
            using var enumerator = new MMDeviceEnumerator();
            var captureEndpoints = enumerator.EnumerateAudioEndPoints(DataFlow.Capture, DeviceState.Active);
            MMDevice? matchedCapture = null;
            string? matchedId = null;

            foreach (var ep in captureEndpoints)
            {
                bool matched = false;
                try
                {
                    if (matchedCapture == null && AudioFiltering.IsCableOutput(ep.FriendlyName))
                    {
                        matchedCapture = ep;
                        matchedId = ep.ID;
                        matched = true;
                    }
                }
                catch { }

                if (!matched)
                {
                    try { ep.Dispose(); } catch { }
                }
            }
            _captureDevice = matchedCapture;
            _captureDeviceId = matchedId;

            if (_captureDevice == null)
            {
                IsCableDevicesFound = false;
                return;
            }

            IsCableDevicesFound = true;
            // 10ms WASAPI shared event-driven capture
            _capture = new WasapiCapture(_captureDevice, useEventSync: true, audioBufferMillisecondsLength: 10);
            int captureRate = _capture.WaveFormat.SampleRate;
            foreach (var pipeline in _pipelines.Values)
            {
                pipeline.SetSourceSampleRate(captureRate);
            }
            _capture.DataAvailable += OnCaptureDataAvailable;
            _capture.RecordingStopped += OnCaptureRecordingStopped;
            _capture.StartRecording();
        }
        catch
        {
            StopCapture();
            IsCableDevicesFound = false;
        }
    }

    private void StopCapture()
    {
        if (_capture != null)
        {
            try
            {
                _capture.DataAvailable -= OnCaptureDataAvailable;
                _capture.RecordingStopped -= OnCaptureRecordingStopped;
                _capture.StopRecording();
                _capture.Dispose();
            }
            catch { }
            _capture = null;
        }

        _captureDeviceId = null;
        try { _captureDevice?.Dispose(); } catch { }
        _captureDevice = null;

        _captureMmcssScope?.Dispose();
        _captureMmcssScope = null;
        _captureMmcssRegistered = false;
    }

    private void OnCaptureRecordingStopped(object? sender, StoppedEventArgs e)
    {
        if (!_isStarted || _isDisposed) return;

        // Defer capture recovery off the dying WASAPI capture callback thread.
        System.Threading.Tasks.Task.Run(async () =>
        {
            await System.Threading.Tasks.Task.Delay(250).ConfigureAwait(false);
            lock (_engineLock)
            {
                if (_isStarted && !_isDisposed && ReferenceEquals(sender, _capture))
                {
                    InitializeCapture();
                }
            }
        });
    }

    private void OnCaptureDataAvailable(object? sender, WaveInEventArgs e)
    {
        if (e.BytesRecorded <= 0 || _capture == null) return;

        // REAL-TIME HYGIENE: Gate capture push when routing is not active
        if (!IsRoutingActive)
        {
            _currentCaptureRms = 0.0f;
            return;
        }

        // Register MMCSS on capture thread
        if (!_captureMmcssRegistered)
        {
            _captureMmcssRegistered = true;
            _captureMmcssScope = MmcssHelper.RegisterProAudio();
        }

        Interlocked.Increment(ref _captureChunksCounter);

        var fmt = _capture.WaveFormat;
        int bytesPerSample = fmt.BitsPerSample / 8;
        int channels = fmt.Channels;
        int blockAlign = fmt.BlockAlign > 0 ? fmt.BlockAlign : bytesPerSample * channels;
        int frames = e.BytesRecorded / blockAlign;
        if (frames <= 0) return;

        int requiredStereoSamples = frames * 2;
        if (_captureStereoBuffer.Length < requiredStereoSamples)
        {
            _captureStereoBuffer = new float[requiredStereoSamples];
        }

        byte[] rawBuffer = e.Buffer;
        bool isFloat = AudioFormatHelper.IsFloatFormat(fmt);

        double sumSquares = 0.0;

        for (int f = 0; f < frames; f++)
        {
            float leftSample;
            float rightSample;

            if (isFloat && fmt.BitsPerSample == 32)
            {
                int baseByte = f * blockAlign;
                leftSample = BitConverter.ToSingle(rawBuffer, baseByte);
                rightSample = channels > 1 ? BitConverter.ToSingle(rawBuffer, baseByte + 4) : leftSample;
            }
            else if (fmt.BitsPerSample == 16)
            {
                int baseByte = f * blockAlign;
                short l = BitConverter.ToInt16(rawBuffer, baseByte);
                short r = channels > 1 ? BitConverter.ToInt16(rawBuffer, baseByte + 2) : l;
                leftSample = l / 32768.0f;
                rightSample = r / 32768.0f;
            }
            else if (fmt.BitsPerSample == 24)
            {
                int baseByte = f * blockAlign;
                int l = rawBuffer[baseByte] | (rawBuffer[baseByte + 1] << 8) | ((sbyte)rawBuffer[baseByte + 2] << 16);
                int r = channels > 1
                    ? (rawBuffer[baseByte + 3] | (rawBuffer[baseByte + 4] << 8) | ((sbyte)rawBuffer[baseByte + 5] << 16))
                    : l;
                leftSample = l / 8388608.0f;
                rightSample = r / 8388608.0f;
            }
            else if (fmt.BitsPerSample == 32)
            {
                int baseByte = f * blockAlign;
                int l = BitConverter.ToInt32(rawBuffer, baseByte);
                int r = channels > 1 ? BitConverter.ToInt32(rawBuffer, baseByte + 4) : l;
                leftSample = l / 2147483648.0f;
                rightSample = r / 2147483648.0f;
            }
            else
            {
                leftSample = 0.0f;
                rightSample = 0.0f;
            }

            _captureStereoBuffer[f * 2] = leftSample;
            _captureStereoBuffer[f * 2 + 1] = rightSample;

            sumSquares += leftSample * leftSample + rightSample * rightSample;
        }

        _currentCaptureRms = (float)Math.Sqrt(sumSquares / (frames * 2));

        // A cached snapshot avoids copying the dictionary on every audio callback.
        foreach (var pipeline in _outputs)
        {
            if (_profile == BufferProfile.LowLatencyWiredOnly && pipeline.Info.IsBluetooth)
            {
                continue;
            }
            pipeline.PushAudio(_captureStereoBuffer, requiredStereoSamples);
        }
    }

    public void RefreshDevices()
    {
        lock (_engineLock)
        {
            if (_isDisposed) return;

            CheckDefaultDevice();

            using var enumerator = new MMDeviceEnumerator();
            MMDeviceCollection renderEndpoints;
            try
            {
                renderEndpoints = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active);
            }
            catch
            {
                return;
            }

            // Use cached capture endpoint ID instead of dereferencing _captureDevice across COM apartments.
            string? captureId = _captureDeviceId;
            var bluetooth = new BluetoothEndpoints();
            var activeIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            foreach (var device in renderEndpoints)
            {
                string id;
                string name;
                try
                {
                    id = device.ID;
                    name = device.FriendlyName;
                    if (!bluetooth.Contains(id))
                    {
                        device.Dispose();
                        continue;
                    }
                }
                catch
                {
                    try { device.Dispose(); } catch { }
                    continue;
                }

                // Filtering: exclude virtual loopback cables and capture device
                if (AudioFiltering.ShouldExcludeEndpoint(name, id, captureId))
                {
                    try { device.Dispose(); } catch { }
                    continue;
                }

                activeIds.Add(id);

                if (_pipelines.TryGetValue(id, out var existingPipeline))
                {
                    if (existingPipeline.Info.State == DeviceStreamingState.Disconnected)
                    {
                        existingPipeline.Reconnect(device, _profile);
                        if (_capture != null)
                        {
                            existingPipeline.SetSourceSampleRate(_capture.WaveFormat.SampleRate);
                        }
                    }
                    else
                    {
                        try { device.Dispose(); } catch { }
                    }
                }
                else
                {
                    try
                    {
                        var pipeline = new OutputDevicePipeline(
                            device,
                            this,
                            _profile,
                            stateChangedCallback: (dId, state, err) => DeviceStateChanged?.Invoke(dId, state, err),
                            levelsUpdatedCallback: (dId, peak, rms) => DeviceLevelsUpdated?.Invoke(dId, peak, rms)
                        );
                        if (_capture != null)
                        {
                            pipeline.SetSourceSampleRate(_capture.WaveFormat.SampleRate);
                        }
                        if (!AutoAddNewDevices) pipeline.SetEnabled(false);
                        if (IsCableInputDefault) pipeline.SetRoutingActive(true);
                        _pipelines[id] = pipeline;
                    }
                    catch
                    {
                        try { device.Dispose(); } catch { }
                    }
                }
            }

            // Mark disconnected for devices that are no longer active
            foreach (var id in _pipelines.Keys)
            {
                if (!activeIds.Contains(id))
                {
                    if (_pipelines.TryGetValue(id, out var pipeline) && pipeline.Info.State != DeviceStreamingState.Disconnected)
                    {
                        pipeline.MarkDisconnected();
                    }
                }
            }

            _outputs = _pipelines.Values.ToArray();

            // Also recheck CABLE capture device presence
            if (_capture == null && _isStarted)
            {
                InitializeCapture();
            }
        }
    }

    public IReadOnlyList<DeviceOutputInfo> GetDevices()
    {
        return _pipelines.Values.Select(p => p.Info).Where(d => d.State != DeviceStreamingState.Disconnected).ToList();
    }

    public void SetDeviceEnabled(string deviceId, bool enabled)
    {
        if (_pipelines.TryGetValue(deviceId, out var pipeline))
        {
            pipeline.SetEnabled(enabled);
        }
    }

    public void SetDeviceVolume(string deviceId, float volume)
    {
        if (_pipelines.TryGetValue(deviceId, out var pipeline))
        {
            pipeline.SetVolume(volume);
        }
    }

    public void SetDeviceMuted(string deviceId, bool muted)
    {
        if (_pipelines.TryGetValue(deviceId, out var pipeline))
        {
            pipeline.SetMuted(muted);
        }
    }

    public void SetDeviceDelay(string deviceId, double delayMs)
    {
        if (_pipelines.TryGetValue(deviceId, out var pipeline))
        {
            pipeline.SetDelay(delayMs);
        }
    }

    public void ResetDevice(string deviceId)
    {
        if (_pipelines.TryGetValue(deviceId, out var pipeline))
        {
            pipeline.Reset(_profile);
        }
    }

    private void ReconfigureProfileOnActivePipelines()
    {
        lock (_engineLock)
        {
            foreach (var pipeline in _pipelines.Values)
            {
                if (_profile == BufferProfile.LowLatencyWiredOnly && pipeline.Info.IsBluetooth)
                {
                    pipeline.SetEnabled(false);
                }
                pipeline.Reset(_profile);
            }
        }
    }

    private void OnDiagnosticsTimerTick(object? state)
    {
        if (!_isStarted || _isDisposed) return;

        int chunksPerSecond = Interlocked.Exchange(ref _captureChunksCounter, 0);

        foreach (var pipeline in _pipelines.Values)
        {
            pipeline.CheckStall();
        }

        var snapshot = new DiagnosticsSnapshot
        {
            CaptureRms = _currentCaptureRms,
            ChunksPerSecond = chunksPerSecond,
            Devices = _pipelines.ToDictionary(kvp => kvp.Key, kvp => new DeviceDiagnostics
            {
                BufferFillPercent = kvp.Value.Diagnostics.BufferFillPercent,
                QueuedMs = kvp.Value.Diagnostics.QueuedMs,
                Underruns = kvp.Value.Diagnostics.Underruns,
                Overflows = kvp.Value.Diagnostics.Overflows,
                UnderrunEvents = kvp.Value.Diagnostics.UnderrunEvents,
                UnderrunFrames = kvp.Value.Diagnostics.UnderrunFrames,
                OverflowEvents = kvp.Value.Diagnostics.OverflowEvents,
                OverflowFrames = kvp.Value.Diagnostics.OverflowFrames,
                SkipEvents = kvp.Value.Diagnostics.SkipEvents,
                DriftPpm = kvp.Value.Diagnostics.DriftPpm,
                ResampleRatio = kvp.Value.Diagnostics.ResampleRatio,
                TargetMs = kvp.Value.Diagnostics.TargetMs,
                IsStarved = kvp.Value.Diagnostics.IsStarved,
                IsStandingQueue = kvp.Value.Diagnostics.IsStandingQueue
            })
        };

        DiagnosticsUpdated?.Invoke(snapshot);
    }

    public void Dispose()
    {
        lock (_engineLock)
        {
            if (_isDisposed) return;
            _isDisposed = true;

            lock (_timerLock)
            {
                _reassertTimer?.Dispose();
                _reassertTimer = null;

                _refreshDebounceTimer?.Dispose();
                _refreshDebounceTimer = null;
            }

            lock (_cableInputLock)
            {
                if (_cableInputRenderDevice != null && _cableInputVolumeHandler != null)
                {
                    try
                    {
                        _cableInputRenderDevice.AudioEndpointVolume.OnVolumeNotification -= _cableInputVolumeHandler;
                    }
                    catch { }
                }
                try { _cableInputRenderDevice?.Dispose(); } catch { }
                _cableInputRenderDevice = null;
            }

            Stop();
            try { _captureDevice?.Dispose(); } catch { }
            _captureDevice = null;

            try
            {
                _deviceEnumerator.UnregisterEndpointNotificationCallback(_deviceWatcher);
            }
            catch { }

            _deviceEnumerator.Dispose();
        }
    }
}
