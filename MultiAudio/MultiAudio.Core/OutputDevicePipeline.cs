using System;
using System.Diagnostics;
using System.Threading;
using System.Threading.Tasks;
using NAudio.CoreAudioApi;
using NAudio.Dsp;
using NAudio.Wave;

namespace MultiAudio.Core;

public interface IMasterGainProvider
{
    float MasterVolume { get; }
    bool MasterMuted { get; }
}

public class OutputDevicePipeline : IWaveProvider, IDisposable
{
    private enum FadeMode
    {
        None,
        FadingIn,
        FadingOut
    }

    private MMDevice _device;
    private readonly IMasterGainProvider _masterGain;
    private readonly Action<string, DeviceStreamingState, string?>? _stateChangedCallback;
    private readonly Action<string, float, float>? _levelsUpdatedCallback;

    private WasapiOut? _wasapiOut;
    private WaveFormat _mixFormat;
    private AudioRingBuffer _ringBuffer;
    private WdlResampler _resampler;
    private DriftCompensator _driftCompensator;
    private readonly LatencyServo _latencyServo = new();
    private AdaptiveBufferTargetController _targetController;
    private long _lastCallbackTimestamp;

    private readonly object _controlLock = new();
    private bool _isDisposed;
    private CancellationTokenSource? _retryCts;

    // Real-time hygiene: MMCSS registration and preallocated buffers
    private bool _mmcssRegistered;
    private MmcssHelper.MmcssScope? _mmcssScope;
    private volatile bool _isRoutingActive = false;

    // Fade state
    private FadeMode _fadeMode = FadeMode.None;
    private int _fadePos;
    private int _fadeLen;
    private volatile int _sourceSampleRate = 48000;

    // Gain smoothing
    private float _currentGain = 1.0f;

    // Preallocated scratch buffers (generous capacity to guarantee ZERO allocations in callback)
    private readonly float[] _scratchResampled = new float[192000 * 2];
    private readonly float[] _scratchMixed = new float[192000 * 8];

    public DeviceOutputInfo Info { get; }
    public DeviceDiagnostics Diagnostics { get; } = new();

    public WaveFormat WaveFormat => _mixFormat;

    public OutputDevicePipeline(
        MMDevice device,
        IMasterGainProvider masterGain,
        BufferProfile profile,
        Action<string, DeviceStreamingState, string?>? stateChangedCallback = null,
        Action<string, float, float>? levelsUpdatedCallback = null)
    {
        _device = device ?? throw new ArgumentNullException(nameof(device));
        _masterGain = masterGain ?? throw new ArgumentNullException(nameof(masterGain));
        _stateChangedCallback = stateChangedCallback;
        _levelsUpdatedCallback = levelsUpdatedCallback;

        _mixFormat = device.AudioClient.MixFormat;

        bool isBt = IsBluetoothDevice(device.FriendlyName);

        float safeInitialVol = 0.30f;
        try
        {
            float winVol = device.AudioEndpointVolume.MasterVolumeLevelScalar;
            safeInitialVol = Math.Clamp(winVol, 0.10f, 0.50f);
        }
        catch { }

        Info = new DeviceOutputInfo
        {
            Id = device.ID,
            Name = device.FriendlyName,
            SampleRate = _mixFormat.SampleRate,
            Channels = _mixFormat.Channels,
            BitsPerSample = _mixFormat.BitsPerSample,
            Enabled = true,
            Volume = safeInitialVol,
            Muted = false,
            DelayMs = 0.0,
            State = DeviceStreamingState.Gated,
            IsBluetooth = isBt,
            TargetMs = isBt ? 40.0 : 10.0
        };

        _targetController = new AdaptiveBufferTargetController(isBt, profile);

        // 500ms float ring buffer for stereo frames up to 192kHz max safe capacity (48kHz default = 48000 samples)
        int ringCapacitySamples = ringCapacityCapacityForDevice(48000);
        _ringBuffer = new AudioRingBuffer(ringCapacitySamples, 2);

        _resampler = new WdlResampler();
        _resampler.SetMode(interp: true, filtercnt: 2, sinc: false, sinc_size: 0, sinc_interpsize: 0);
        _resampler.SetFilterParms(1.0f, 0.707f);
        _resampler.SetRates(_sourceSampleRate, Info.SampleRate);

        _driftCompensator = new DriftCompensator(alpha: 0.005);
        _fadeLen = Math.Max(64, (int)Math.Round(0.400 * Info.SampleRate)); // 400ms smooth fade-in

        WarmUpDsp();
        InitializeStream(profile);
    }

    private void WarmUpDsp()
    {
        try
        {
            float[] dummyOut = new float[512];
            int inFrames = _resampler.ResamplePrepare(128, 2, out float[] inBuf, out int inOffset);
            _resampler.ResampleOut(dummyOut, 0, inFrames, 128, 2);
        }
        catch { }
    }

    public static bool IsBluetoothDevice(string deviceName)
    {
        if (string.IsNullOrWhiteSpace(deviceName)) return false;
        return deviceName.Contains("Bluetooth", StringComparison.OrdinalIgnoreCase)
            || deviceName.Contains("ZEB", StringComparison.OrdinalIgnoreCase)
            || deviceName.Contains("JBL", StringComparison.OrdinalIgnoreCase)
            || deviceName.Contains("Buds", StringComparison.OrdinalIgnoreCase)
            || deviceName.Contains("Headphones", StringComparison.OrdinalIgnoreCase)
            || deviceName.Contains("AirPods", StringComparison.OrdinalIgnoreCase);
    }

    private int ringCapacityCapacityForDevice(int defaultCapacity)
    {
        return 48000; // 500ms max capacity
    }

    private int GetLatencyMsForProfile(BufferProfile profile)
    {
        return profile switch
        {
            BufferProfile.Low => 15,
            BufferProfile.LowLatencyWiredOnly => 15,
            BufferProfile.Balanced => 25,
            BufferProfile.Safe => 50,
            _ => 25
        };
    }

    public void SetSourceSampleRate(int sourceSampleRate)
    {
        int clamped = Math.Clamp(sourceSampleRate, 8000, 192000);
        if (_sourceSampleRate == clamped) return;

        lock (_controlLock)
        {
            _sourceSampleRate = clamped;
            _resampler.SetRates(_sourceSampleRate, Info.SampleRate);
            double desiredMs = _targetController.CurrentTargetMs + Info.DelayMs;
            int seedSamples = (int)Math.Round((desiredMs * _sourceSampleRate / 1000.0) * 2);
            _ringBuffer.TargetRetainSamples = seedSamples;
        }
    }

    public void InitializeStream(BufferProfile profile)
    {
        lock (_controlLock)
        {
            if (_isDisposed) return;

            try
            {
                // Acquire a fresh thread-local MMDevice so AudioClient / WasapiOut never cross COM apartments.
                MMDevice streamDevice = _device;
                try
                {
                    using var enumerator = new MMDeviceEnumerator();
                    streamDevice = enumerator.GetDevice(Info.Id);
                }
                catch
                {
                    // Fall back to existing device reference if endpoint lookup fails in synthetic test hosts.
                }

                _mixFormat = streamDevice.AudioClient.MixFormat;
                Info.SampleRate = _mixFormat.SampleRate;
                Info.Channels = _mixFormat.Channels;
                Info.BitsPerSample = _mixFormat.BitsPerSample;

                double srcRate = _sourceSampleRate;
                _resampler.SetRates(srcRate, Info.SampleRate);
                _fadeLen = Math.Max(64, (int)Math.Round(0.400 * Info.SampleRate)); // 400ms fade-in

                int latencyMs = GetLatencyMsForProfile(profile);
                Info.DriverLatencyMs = latencyMs;

                // Preseed ring buffer with initial desired queue depth
                double desiredMs = _targetController.CurrentTargetMs + Info.DelayMs;
                int seedSamples = (int)Math.Round((desiredMs * srcRate / 1000.0) * 2);
                _ringBuffer.PreseedSilence(seedSamples);
                _ringBuffer.TargetRetainSamples = seedSamples;
                _latencyServo.Reset();

                try { _wasapiOut?.Stop(); } catch { }
                try { _wasapiOut?.Dispose(); } catch { }
                _wasapiOut = null;

                if (!ReferenceEquals(_device, streamDevice))
                {
                    try { _device?.Dispose(); } catch { }
                    _device = streamDevice;
                }

                _wasapiOut = new WasapiOut(_device, AudioClientShareMode.Shared, useEventSync: true, latency: latencyMs);
                _wasapiOut.Init(this);
                _wasapiOut.Play();

                // Ensure Windows per-app Volume Mixer never silently mutes MultiAudio's render session.
                EnsureOwnSessionUnmuted(_device);

                SetStreamingState(Info.Enabled ? DeviceStreamingState.Playing : DeviceStreamingState.Gated, null);
            }
            catch (Exception ex)
            {
                SetStreamingState(DeviceStreamingState.Error, ex.Message);
                ScheduleReconnect(profile);
            }
        }
    }

    public void SetRoutingActive(bool active)
    {
        _isRoutingActive = active;
        if (!active)
        {
            _ringBuffer.Clear();
            _fadeMode = FadeMode.None;
            if (Info.State == DeviceStreamingState.Playing)
            {
                SetStreamingState(DeviceStreamingState.Gated, null);
            }
        }
        else
        {
            _ringBuffer.ResetCounters();
            _driftCompensator.Reset();
            _targetController.Reset();
            _latencyServo.Reset();

            double desiredMs = _targetController.CurrentTargetMs + Info.DelayMs;
            int seedSamples = (int)Math.Round((desiredMs * _sourceSampleRate / 1000.0) * 2);
            _ringBuffer.PreseedSilence(seedSamples);
            _ringBuffer.TargetRetainSamples = seedSamples;

            if (Info.Enabled)
            {
                _fadePos = 0;
                _fadeMode = FadeMode.FadingIn;
                SetStreamingState(DeviceStreamingState.Playing, null);
            }
            else
            {
                SetStreamingState(DeviceStreamingState.Gated, null);
            }
        }
    }

    public void PushAudio(float[] floatSamples, int count)
    {
        if (_isDisposed || !_isRoutingActive || !Info.Enabled || Info.State == DeviceStreamingState.Stalled || Info.State == DeviceStreamingState.Disconnected) return;
        _ringBuffer.Write(floatSamples, 0, count);
    }

    public void SetEnabled(bool enabled)
    {
        lock (_controlLock)
        {
            if (Info.Enabled == enabled) return;
            Info.Enabled = enabled;

            if (Info.State == DeviceStreamingState.Error || Info.State == DeviceStreamingState.Resetting || Info.State == DeviceStreamingState.Disconnected)
                return;

            if (enabled)
            {
                double desiredMs = _targetController.CurrentTargetMs + Info.DelayMs;
                int seedSamples = (int)Math.Round((desiredMs * _sourceSampleRate / 1000.0) * 2);
                _ringBuffer.PreseedSilence(seedSamples);
                _ringBuffer.TargetRetainSamples = seedSamples;
                _latencyServo.Reset();

                if (_fadeMode == FadeMode.FadingOut)
                {
                    _fadePos = Math.Max(0, _fadeLen - _fadePos);
                }
                else
                {
                    _fadePos = 0;
                }
                _fadeMode = FadeMode.FadingIn;
                SetStreamingState(DeviceStreamingState.Playing, null);
            }
            else
            {
                _ringBuffer.Clear();
                bool callbackIdle = _lastCallbackTimestamp == 0 ||
                    ((double)(Stopwatch.GetTimestamp() - _lastCallbackTimestamp) * 1000.0 / Stopwatch.Frequency) > 150.0;
                if (callbackIdle || Info.State == DeviceStreamingState.Stalled || Info.State == DeviceStreamingState.Starved)
                {
                    _fadeMode = FadeMode.None;
                    SetStreamingState(DeviceStreamingState.Gated, null);
                    return;
                }

                if (_fadeMode == FadeMode.FadingIn)
                {
                    _fadePos = Math.Max(0, _fadeLen - _fadePos);
                }
                else
                {
                    _fadePos = 0;
                }
                _fadeMode = FadeMode.FadingOut;
            }
        }
    }

    public void SetVolume(float volume)
    {
        lock (_controlLock)
        {
            Info.Volume = Math.Clamp(volume, 0.0f, 1.0f);
        }
    }

    public void SetMuted(bool muted)
    {
        lock (_controlLock)
        {
            Info.Muted = muted;
        }
    }

    public void SetDelay(double delayMs)
    {
        lock (_controlLock)
        {
            double clamped = Math.Clamp(delayMs, 0.0, 500.0);
            int srcRate = _sourceSampleRate;
            int oldFrames = DelayHelper.DelayMsToFrames(Info.DelayMs, srcRate);
            int newFrames = DelayHelper.DelayMsToFrames(clamped, srcRate);
            int frameDelta = newFrames - oldFrames;

            Info.DelayMs = clamped;

            if (frameDelta != 0)
            {
                _ringBuffer.AdjustDelay(frameDelta * 2);
            }
        }
    }

    public void Reset(BufferProfile profile)
    {
        lock (_controlLock)
        {
            SetStreamingState(DeviceStreamingState.Resetting, null);
            _ringBuffer.Clear();
            _ringBuffer.ResetCounters();
            _driftCompensator.Reset();
            _targetController.Reset();
            _currentGain = 0.0f;
            InitializeStream(profile);
        }
    }

    private void SetStreamingState(DeviceStreamingState state, string? error)
    {
        Info.State = state;
        Info.LastError = error;
        _stateChangedCallback?.Invoke(Info.Id, state, error);
    }

    private void ScheduleReconnect(BufferProfile profile)
    {
        _retryCts?.Cancel();
        _retryCts = new CancellationTokenSource();
        var token = _retryCts.Token;

        Task.Run(async () =>
        {
            int delayMs = 1000;
            while (!token.IsCancellationRequested && !_isDisposed)
            {
                await Task.Delay(delayMs, token).ConfigureAwait(false);
                if (token.IsCancellationRequested || _isDisposed) break;

                try
                {
                    InitializeStream(profile);
                    if (Info.State != DeviceStreamingState.Error)
                    {
                        break;
                    }
                }
                catch
                {
                    delayMs = Math.Min(5000, delayMs * 2);
                }
            }
        }, token);
    }

    public int Read(byte[] destinationBuffer, int offset, int count)
    {
        if (_isDisposed)
        {
            Array.Clear(destinationBuffer, offset, count);
            return count;
        }

        // Register MMCSS on render callback thread once
        if (!_mmcssRegistered)
        {
            _mmcssRegistered = true;
            _mmcssScope = MmcssHelper.RegisterProAudio();
        }

        long now = Stopwatch.GetTimestamp();
        if (_lastCallbackTimestamp != 0)
        {
            double gapMs = (double)(now - _lastCallbackTimestamp) * 1000.0 / Stopwatch.Frequency;
            if (gapMs > 100.0)
            {
                // Callback stalled for > 100ms and resumed: flush and preseed with desiredQueueMs
                double desiredMs = _targetController.CurrentTargetMs + Info.DelayMs;
                int seedSamples = (int)Math.Round((desiredMs * _sourceSampleRate / 1000.0) * 2);
                _ringBuffer.PreseedSilence(seedSamples);
                _ringBuffer.TargetRetainSamples = seedSamples;
                _latencyServo.Reset();
                if (Info.State == DeviceStreamingState.Stalled)
                {
                    SetStreamingState(Info.Enabled ? DeviceStreamingState.Playing : DeviceStreamingState.Gated, null);
                }
            }
        }
        _lastCallbackTimestamp = now;

        try
        {
            int bytesPerSample = _mixFormat.BitsPerSample / 8;
            int channels = _mixFormat.Channels;
            int blockAlign = _mixFormat.BlockAlign;
            if (blockAlign <= 0) blockAlign = bytesPerSample * channels;

            int framesRequested = count / blockAlign;
            int totalOutSamples = framesRequested * 2;

            // Target gain calculation
            float masterVol = Math.Clamp(_masterGain.MasterVolume, 0.0f, 1.0f);
            bool masterMuted = _masterGain.MasterMuted;
            float targetGain = (Info.Muted || masterMuted) ? 0.0f : (masterVol * Info.Volume);

            // REAL-TIME HYGIENE: If device is gated or routing inactive, output silence immediately.
            // Do NOT read or drain from the ring buffer!
            bool isGated = !Info.Enabled && _fadeMode != FadeMode.FadingOut;
            if (isGated || !_isRoutingActive)
            {
                Array.Clear(destinationBuffer, offset, count);
                Info.PeakLevel = 0.0f;
                Info.RmsLevel = 0.0f;
                _currentGain = targetGain;
                UpdateDiagnostics(_sourceSampleRate);
                return count;
            }

            double srcRate = _sourceSampleRate;

            // Adaptive target stability update
            _targetController.UpdateStability();
            double desiredQueueMs = _targetController.CurrentTargetMs + Info.DelayMs;
            Info.TargetMs = desiredQueueMs;
            _ringBuffer.TargetRetainSamples = (int)Math.Round((desiredQueueMs * srcRate / 1000.0) * 2);

            // Current queued ms
            double queuedMs = (_ringBuffer.AvailableSamples / 2.0 / srcRate) * 1000.0;
            Info.QueuedMs = queuedMs;

            // Two-Stage Latency Servo (Coarse skip crossfade + Fine PI resample within +/-300 ppm)
            double dtSec = (double)framesRequested / Math.Max(1.0, Info.SampleRate);
            var (effectiveSourceRate, coarseAction, frameDelta) = _latencyServo.Update(queuedMs, desiredQueueMs, srcRate, dtSec);

            if (coarseAction == ServoCoarseAction.DropExcess)
            {
                _ringBuffer.DropExcess(frameDelta, crossfadeFrames: 240);
            }
            else if (coarseAction == ServoCoarseAction.InsertSilence)
            {
                _ringBuffer.InsertSilence(frameDelta, crossfadeFrames: 240);
            }

            _resampler.SetRates(effectiveSourceRate, Info.SampleRate);

            // Starvation tracking
            if (_latencyServo.IsClamped && queuedMs < 5.0)
            {
                Info.IsStarved = true;
                if (Info.State == DeviceStreamingState.Playing)
                {
                    SetStreamingState(DeviceStreamingState.Starved, "Starved (buffer depleted, drift clamped)");
                }
            }
            else if (Info.IsStarved && queuedMs >= 10.0)
            {
                Info.IsStarved = false;
                if (Info.State == DeviceStreamingState.Starved)
                {
                    SetStreamingState(DeviceStreamingState.Playing, null);
                }
            }

            Info.IsStandingQueue = _latencyServo.IsStandingQueue;
            Info.SkipEvents = _latencyServo.SkipEvents;
            Info.DriftPpm = _latencyServo.CurrentPpm;

            // Pull and Resample from Ring Buffer (Lock-free SPSC, preallocated arrays)
            long prevUnderruns = _ringBuffer.UnderrunEvents;
            int inFramesNeeded = _resampler.ResamplePrepare(framesRequested, 2, out float[] inBuf, out int inOffset);
            _ringBuffer.Read(inBuf, inOffset, inFramesNeeded * 2);

            if (_ringBuffer.UnderrunEvents > prevUnderruns)
            {
                _targetController.RecordUnderrun();
                Info.TargetMs = _targetController.CurrentTargetMs + Info.DelayMs;
            }

            _resampler.ResampleOut(_scratchResampled, 0, inFramesNeeded, framesRequested, 2);

            // Apply Linear Gain Ramp across frames to eliminate zipper noise/clicks
            float gainStart = _currentGain;
            float gainDelta = (targetGain - gainStart) / Math.Max(1, framesRequested);

            // Apply Gating Fades and Gain
            float peak = 0.0f;
            double sumSquares = 0.0;
            int sampleCount = framesRequested * channels;

            for (int f = 0; f < framesRequested; f++)
            {
                float frameGain = gainStart + gainDelta * f;

                float gateMultiplier = 1.0f;
                if (_fadeMode == FadeMode.FadingOut)
                {
                    int pos = _fadePos + f;
                    if (pos >= _fadeLen)
                    {
                        gateMultiplier = 0.0f;
                    }
                    else
                    {
                        gateMultiplier = 0.5f * (1.0f + (float)Math.Cos(Math.PI * pos / _fadeLen));
                    }
                }
                else if (_fadeMode == FadeMode.FadingIn)
                {
                    int pos = _fadePos + f;
                    if (pos >= _fadeLen)
                    {
                        gateMultiplier = 1.0f;
                    }
                    else
                    {
                        gateMultiplier = 0.5f * (1.0f - (float)Math.Cos(Math.PI * pos / _fadeLen));
                    }
                }

                float finalFactor = frameGain * gateMultiplier;
                float left = SoftLimit(_scratchResampled[f * 2] * finalFactor);
                float right = SoftLimit(_scratchResampled[f * 2 + 1] * finalFactor);

                if (channels == 2)
                {
                    _scratchMixed[f * 2] = left;
                    _scratchMixed[f * 2 + 1] = right;
                }
                else if (channels == 1)
                {
                    _scratchMixed[f] = 0.5f * (left + right);
                }
                else
                {
                    _scratchMixed[f * channels] = left;
                    _scratchMixed[f * channels + 1] = right;
                    for (int ch = 2; ch < channels; ch++)
                    {
                        _scratchMixed[f * channels + ch] = 0.0f;
                    }
                }

                float framePeak = Math.Max(Math.Abs(left), Math.Abs(right));
                if (framePeak > peak) peak = framePeak;
                sumSquares += left * left + right * right;
            }

            _currentGain = targetGain;

            if (_fadeMode == FadeMode.FadingOut)
            {
                _fadePos += framesRequested;
                if (_fadePos >= _fadeLen)
                {
                    _fadeMode = FadeMode.None;
                    SetStreamingState(DeviceStreamingState.Gated, null);
                }
            }
            else if (_fadeMode == FadeMode.FadingIn)
            {
                _fadePos += framesRequested;
                if (_fadePos >= _fadeLen)
                {
                    _fadeMode = FadeMode.None;
                }
            }

            // Meter calculations
            float rms = (float)Math.Sqrt(sumSquares / Math.Max(1, framesRequested * 2));
            Info.PeakLevel = Math.Clamp(peak, 0.0f, 1.0f);
            Info.RmsLevel = Math.Clamp(rms, 0.0f, 1.0f);
            _levelsUpdatedCallback?.Invoke(Info.Id, Info.PeakLevel, Info.RmsLevel);

            // Convert float to target sample format
            ConvertFloatToFormat(_scratchMixed, destinationBuffer, offset, framesRequested, channels, _mixFormat);

            UpdateDiagnostics(effectiveSourceRate);
            return count;
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"[OutputDevicePipeline] Read exception on {Info.Name}: {ex.Message}");
            Array.Clear(destinationBuffer, offset, count);
            return count;
        }
    }

    private static void EnsureOwnSessionUnmuted(MMDevice device)
    {
        try
        {
            int currentPid = Environment.ProcessId;
            var sessions = device.AudioSessionManager?.Sessions;
            if (sessions == null) return;

            for (int i = 0; i < sessions.Count; i++)
            {
                var session = sessions[i];
                try
                {
                    if (session.GetProcessID == currentPid && session.SimpleAudioVolume != null)
                    {
                        if (session.SimpleAudioVolume.Mute)
                        {
                            session.SimpleAudioVolume.Mute = false;
                        }
                        if (session.SimpleAudioVolume.Volume < 0.999f)
                        {
                            session.SimpleAudioVolume.Volume = 1.0f;
                        }
                    }
                }
                catch { }
            }
        }
        catch { }
    }

    private static void ConvertFloatToFormat(float[] samples, byte[] destination, int offset, int frames, int channels, WaveFormat format)
    {
        int totalSamples = frames * channels;
        int bits = format.BitsPerSample;

        if (AudioFormatHelper.IsFloatFormat(format))
        {
            Buffer.BlockCopy(samples, 0, destination, offset, totalSamples * sizeof(float));
        }
        else if (bits == 16)
        {
            int destPos = offset;
            for (int i = 0; i < totalSamples; i++)
            {
                short val = (short)Math.Clamp((int)Math.Round(samples[i] * 32767.0f), short.MinValue, short.MaxValue);
                destination[destPos++] = (byte)(val & 0xFF);
                destination[destPos++] = (byte)((val >> 8) & 0xFF);
            }
        }
        else if (bits == 24)
        {
            int destPos = offset;
            for (int i = 0; i < totalSamples; i++)
            {
                int val = Math.Clamp((int)Math.Round(samples[i] * 8388607.0f), -8388608, 8388607);
                destination[destPos++] = (byte)(val & 0xFF);
                destination[destPos++] = (byte)((val >> 8) & 0xFF);
                destination[destPos++] = (byte)((val >> 16) & 0xFF);
            }
        }
        else
        {
            Buffer.BlockCopy(samples, 0, destination, offset, Math.Min(destination.Length - offset, totalSamples * sizeof(float)));
        }
    }

    private void UpdateDiagnostics(double effectiveSourceRate)
    {
        double srcRate = _sourceSampleRate;
        double desiredQueueMs = _targetController.CurrentTargetMs + Info.DelayMs;
        double queuedMs = (_ringBuffer.AvailableSamples / 2.0 / srcRate) * 1000.0;

        Diagnostics.BufferFillPercent = _ringBuffer.FillPercentage * 100.0f;
        Diagnostics.QueuedMs = queuedMs;
        Diagnostics.TargetMs = desiredQueueMs;
        Diagnostics.Underruns = _ringBuffer.UnderrunFrames;
        Diagnostics.Overflows = _ringBuffer.OverflowFrames;
        Diagnostics.UnderrunEvents = _ringBuffer.UnderrunEvents;
        Diagnostics.UnderrunFrames = _ringBuffer.UnderrunFrames;
        Diagnostics.OverflowEvents = _ringBuffer.OverflowEvents;
        Diagnostics.OverflowFrames = _ringBuffer.OverflowFrames;
        Diagnostics.SkipEvents = _latencyServo.SkipEvents;
        Diagnostics.DriftPpm = _latencyServo.CurrentPpm;
        Diagnostics.IsStarved = Info.IsStarved;
        Diagnostics.IsStandingQueue = _latencyServo.IsStandingQueue;
        Diagnostics.ResampleRatio = effectiveSourceRate / srcRate;
    }

    public void CheckStall()
    {
        if (_isDisposed || !Info.Enabled || !_isRoutingActive) return;
        long now = Stopwatch.GetTimestamp();
        if (_lastCallbackTimestamp != 0)
        {
            double stallMs = (double)(now - _lastCallbackTimestamp) * 1000.0 / Stopwatch.Frequency;
            if (stallMs > 500.0 && Info.State != DeviceStreamingState.Stalled)
            {
                SetStreamingState(DeviceStreamingState.Stalled, "Stalled (endpoint inactive)");
            }
        }
    }

    /// <summary>
    /// Soft limiter at -1 dBFS (0.89125 linear). Uses smooth tanh saturation above threshold
    /// to avoid clipping while preserving dynamic range.
    /// </summary>
    [System.Runtime.CompilerServices.MethodImpl(System.Runtime.CompilerServices.MethodImplOptions.AggressiveInlining)]
    public static float SoftLimit(float sample)
    {
        const float threshold = 0.89125f; // -1 dBFS
        float abs = Math.Abs(sample);
        if (abs <= threshold) return sample;
        float excess = abs - threshold;
        float compressed = threshold + (1.0f - threshold) * (float)Math.Tanh(excess / (1.0f - threshold));
        return Math.Sign(sample) * Math.Min(compressed, 0.999f);
    }

    public void MarkDisconnected()
    {
        lock (_controlLock)
        {
            SetStreamingState(DeviceStreamingState.Disconnected, "Endpoint disconnected");
            try
            {
                _wasapiOut?.Stop();
                _wasapiOut?.Dispose();
            }
            catch { }
            _wasapiOut = null;
            _ringBuffer.Clear();
        }
    }

    public void Reconnect(MMDevice device, BufferProfile profile)
    {
        lock (_controlLock)
        {
            if (_isDisposed)
            {
                try { device.Dispose(); } catch { }
                return;
            }

            try
            {
                Info.Name = device.FriendlyName;
            }
            catch { }

            if (_device != null && !ReferenceEquals(_device, device))
            {
                try { _device.Dispose(); } catch { }
            }
            _device = device;
            InitializeStream(profile);
            if (Info.Enabled)
            {
                _fadePos = 0;
                _fadeMode = FadeMode.FadingIn;
                SetStreamingState(DeviceStreamingState.Playing, null);
            }
        }
    }

    public void Dispose()
    {
        lock (_controlLock)
        {
            if (_isDisposed) return;
            _isDisposed = true;

            _retryCts?.Cancel();
            _retryCts?.Dispose();

            _mmcssScope?.Dispose();
            _mmcssScope = null;

            try
            {
                _wasapiOut?.Stop();
                _wasapiOut?.Dispose();
            }
            catch { }
            _wasapiOut = null;

            try
            {
                _device?.Dispose();
            }
            catch { }
        }
    }
}
