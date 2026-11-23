using System;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using NAudio.CoreAudioApi;
using NAudio.Dmo;
using NAudio.Dsp;
using NAudio.Wave;

namespace MultiAudio.Core;

public interface IMasterGainProvider
{
    float MasterVolume { get; }
    bool MasterMuted { get; }
}

public class OutputDevicePipeline : IDisposable, IWaveProvider
{
    private enum FadeMode
    {
        None,
        FadingIn,
        FadingOut
    }

    private readonly MMDevice _device;
    private readonly IMasterGainProvider _masterGain;
    private readonly Action<string, DeviceStreamingState, string?>? _stateChangedCallback;
    private readonly Action<string, float, float>? _levelsUpdatedCallback;

    private WasapiOut? _wasapiOut;
    private WaveFormat _mixFormat;
    private AudioRingBuffer _ringBuffer;
    private WdlResampler _resampler;
    private DriftCompensator _driftCompensator;

    private readonly object _controlLock = new();
    private bool _isDisposed;
    private CancellationTokenSource? _retryCts;

    // Fade state
    private FadeMode _fadeMode = FadeMode.None;
    private int _fadePos;
    private int _fadeLen;

    // Gain smoothing
    private float _currentGain = 1.0f;

    // Scratch buffers for audio rendering to avoid GC allocations
    private float[] _scratchResampled = Array.Empty<float>();
    private float[] _scratchMixed = Array.Empty<float>();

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

        Info = new DeviceOutputInfo
        {
            Id = device.ID,
            Name = device.FriendlyName,
            SampleRate = _mixFormat.SampleRate,
            Channels = _mixFormat.Channels,
            BitsPerSample = _mixFormat.BitsPerSample,
            Enabled = true,
            Volume = 1.0f,
            Muted = false,
            DelayMs = 0.0,
            State = DeviceStreamingState.Gated
        };

        // 2.0-second float ring buffer for stereo frames
        int ringCapacitySamples = 48000 * 2 * 2; // 2 seconds at 48kHz stereo
        _ringBuffer = new AudioRingBuffer(ringCapacityCapacityForDevice(ringCapacitySamples));

        _resampler = new WdlResampler();
        _resampler.SetMode(interp: true, filtercnt: 2, sinc: false, sinc_size: 0, sinc_interpsize: 0);
        _resampler.SetFilterParms(1.0f, 0.707f);
        _resampler.SetRates(48000.0, Info.SampleRate);

        _driftCompensator = new DriftCompensator(alpha: 0.005);
        _fadeLen = Math.Max(64, (int)Math.Round(0.015 * Info.SampleRate));

        InitializeStream(profile);
    }

    private int ringCapacityCapacityForDevice(int defaultCapacity)
    {
        return Math.Max(defaultCapacity, 48000 * 2 * 2);
    }

    private int GetLatencyMsForProfile(BufferProfile profile)
    {
        return profile switch
        {
            BufferProfile.Low => 15,
            BufferProfile.Balanced => 25,
            BufferProfile.Safe => 50,
            _ => 25
        };
    }

    public void InitializeStream(BufferProfile profile)
    {
        lock (_controlLock)
        {
            try
            {
                _mixFormat = _device.AudioClient.MixFormat;
                Info.SampleRate = _mixFormat.SampleRate;
                Info.Channels = _mixFormat.Channels;
                Info.BitsPerSample = _mixFormat.BitsPerSample;

                _resampler.SetRates(48000.0, Info.SampleRate);
                _fadeLen = Math.Max(64, (int)Math.Round(0.015 * Info.SampleRate));

                int latencyMs = GetLatencyMsForProfile(profile);
                Info.DriverLatencyMs = latencyMs;

                // Preseed ring buffer with initial delay + safety watermark
                int delayFrames = DelayHelper.DelayMsToFrames(Info.DelayMs, 48000);
                int safetyFrames = DelayHelper.DelayMsToFrames(latencyMs, 48000);
                _ringBuffer.PreseedSilence((delayFrames + safetyFrames) * 2);

                _wasapiOut?.Dispose();
                _wasapiOut = new WasapiOut(_device, AudioClientShareMode.Shared, useEventSync: true, latency: latencyMs);
                _wasapiOut.Init(this);
                _wasapiOut.Play();

                SetStreamingState(Info.Enabled ? DeviceStreamingState.Playing : DeviceStreamingState.Gated, null);
            }
            catch (Exception ex)
            {
                SetStreamingState(DeviceStreamingState.Error, ex.Message);
                ScheduleReconnect(profile);
            }
        }
    }

    public void PushAudio(float[] floatSamples, int count)
    {
        if (_isDisposed) return;
        _ringBuffer.Write(floatSamples, 0, count);
    }

    public void SetEnabled(bool enabled)
    {
        lock (_controlLock)
        {
            if (Info.Enabled == enabled) return;
            Info.Enabled = enabled;

            if (Info.State == DeviceStreamingState.Error || Info.State == DeviceStreamingState.Resetting)
                return;

            if (enabled)
            {
                // Smooth fade-in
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
                // Smooth fade-out, keep stream playing silence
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
            double oldDelay = Info.DelayMs;
            double clamped = Math.Clamp(delayMs, DelayHelper.MinDelayMs, DelayHelper.MaxDelayMs);
            Info.DelayMs = clamped;

            // Frame delta in 48kHz source domain (as ring buffer holds stereo float samples)
            int deltaFrames = DelayHelper.CalculateFrameDelta(oldDelay, clamped, 48000);
            if (deltaFrames != 0)
            {
                _ringBuffer.AdjustDelay(deltaFrames * 2);
            }
        }
    }

    public void Reset(BufferProfile profile)
    {
        lock (_controlLock)
        {
            SetStreamingState(DeviceStreamingState.Resetting, null);
            _ringBuffer.Clear();
            _driftCompensator.Reset();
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

        try
        {
            int bytesPerSample = _mixFormat.BitsPerSample / 8;
            int channels = _mixFormat.Channels;
            int blockAlign = _mixFormat.BlockAlign;
            if (blockAlign <= 0) blockAlign = bytesPerSample * channels;

            int framesRequested = count / blockAlign;
            int totalOutSamples = framesRequested * 2; // stereo internal

            if (_scratchResampled.Length < totalOutSamples)
            {
                _scratchResampled = new float[totalOutSamples];
            }
            if (_scratchMixed.Length < framesRequested * channels)
            {
                _scratchMixed = new float[framesRequested * channels];
            }

            // Drift Compensation: update resampler effective input rate
            float fillFraction = _ringBuffer.FillPercentage;
            double effectiveSourceRate = _driftCompensator.Update(fillFraction, 48000.0);
            _resampler.SetRates(effectiveSourceRate, Info.SampleRate);

            // Pull and Resample from Ring Buffer
            int inFramesNeeded = _resampler.ResamplePrepare(framesRequested, 2, out float[] inBuf, out int inOffset);
            _ringBuffer.Read(inBuf, inOffset, inFramesNeeded * 2);
            _resampler.ResampleOut(_scratchResampled, 0, inFramesNeeded, framesRequested, 2);

            // Target gain calculation
            float masterVol = Math.Clamp(_masterGain.MasterVolume, 0.0f, 1.0f);
            bool masterMuted = _masterGain.MasterMuted;
            float targetGain = (Info.Muted || masterMuted) ? 0.0f : (masterVol * Info.Volume);

            // Check if device is Gated and not in transition
            bool isGated = !Info.Enabled && _fadeMode != FadeMode.FadingOut;
            if (isGated)
            {
                Array.Clear(destinationBuffer, offset, count);
                Info.PeakLevel = 0.0f;
                Info.RmsLevel = 0.0f;
                _currentGain = targetGain;
                UpdateDiagnostics(effectiveSourceRate);
                return count;
            }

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
                float left = _scratchResampled[f * 2] * finalFactor;
                float right = _scratchResampled[f * 2 + 1] * finalFactor;

                if (channels == 2)
                {
                    _scratchMixed[f * 2] = left;
                    _scratchMixed[f * 2 + 1] = right;
                }
                else if (channels == 1)
                {
                    _scratchMixed[f] = (left + right) * 0.5f;
                }
                else
                {
                    // Multi-channel (e.g. 5.1/7.1): assign to L/R, zero others
                    int baseIdx = f * channels;
                    _scratchMixed[baseIdx] = left;
                    _scratchMixed[baseIdx + 1] = right;
                    for (int c = 2; c < channels; c++)
                    {
                        _scratchMixed[baseIdx + c] = 0.0f;
                    }
                }
            }

            _currentGain = targetGain;

            // Update fade progress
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
                    SetStreamingState(DeviceStreamingState.Playing, null);
                }
            }

            // Calculate Peak and RMS telemetry
            for (int s = 0; s < sampleCount; s++)
            {
                float val = _scratchMixed[s];
                float abs = Math.Abs(val);
                if (abs > peak) peak = abs;
                sumSquares += val * val;
            }

            float rms = sampleCount > 0 ? (float)Math.Sqrt(sumSquares / sampleCount) : 0.0f;
            Info.PeakLevel = Math.Clamp(peak, 0.0f, 1.0f);
            Info.RmsLevel = Math.Clamp(rms, 0.0f, 1.0f);
            _levelsUpdatedCallback?.Invoke(Info.Id, Info.PeakLevel, Info.RmsLevel);

            // Encode to output format (Float32 or PCM16/PCM24/PCM32)
            EncodeSamplesToBuffer(_scratchMixed, destinationBuffer, offset, framesRequested * channels);

            UpdateDiagnostics(effectiveSourceRate);
            return count;
        }
        catch (Exception ex)
        {
            SetStreamingState(DeviceStreamingState.Error, ex.Message);
            Array.Clear(destinationBuffer, offset, count);
            return count;
        }
    }

    private void EncodeSamplesToBuffer(float[] samples, byte[] destination, int offset, int totalSamples)
    {
        bool isFloat = AudioFormatHelper.IsFloatFormat(_mixFormat);

        if (isFloat && _mixFormat.BitsPerSample == 32)
        {
            Buffer.BlockCopy(samples, 0, destination, offset, totalSamples * sizeof(float));
            return;
        }

        int destPos = offset;
        if (_mixFormat.BitsPerSample == 16)
        {
            for (int i = 0; i < totalSamples; i++)
            {
                short s = (short)Math.Clamp((int)Math.Round(samples[i] * 32767.0f), -32768, 32767);
                destination[destPos++] = (byte)(s & 0xFF);
                destination[destPos++] = (byte)((s >> 8) & 0xFF);
            }
        }
        else if (_mixFormat.BitsPerSample == 32)
        {
            for (int i = 0; i < totalSamples; i++)
            {
                int val = (int)Math.Clamp((long)Math.Round(samples[i] * 2147483647.0), -2147483648, 2147483647);
                destination[destPos++] = (byte)(val & 0xFF);
                destination[destPos++] = (byte)((val >> 8) & 0xFF);
                destination[destPos++] = (byte)((val >> 16) & 0xFF);
                destination[destPos++] = (byte)((val >> 24) & 0xFF);
            }
        }
        else if (_mixFormat.BitsPerSample == 24)
        {
            for (int i = 0; i < totalSamples; i++)
            {
                int val = (int)Math.Clamp((long)Math.Round(samples[i] * 8388607.0), -8388608, 8388607);
                destination[destPos++] = (byte)(val & 0xFF);
                destination[destPos++] = (byte)((val >> 8) & 0xFF);
                destination[destPos++] = (byte)((val >> 16) & 0xFF);
            }
        }
        else
        {
            // Fallback: block copy
            Buffer.BlockCopy(samples, 0, destination, offset, Math.Min(destination.Length - offset, totalSamples * sizeof(float)));
        }
    }

    private void UpdateDiagnostics(double effectiveSourceRate)
    {
        Diagnostics.BufferFillPercent = _ringBuffer.FillPercentage * 100.0f;
        Diagnostics.Underruns = _ringBuffer.UnderflowCount;
        Diagnostics.Overflows = _ringBuffer.OverflowCount;
        Diagnostics.ResampleRatio = Info.SampleRate / Math.Max(1.0, effectiveSourceRate);
    }

    public void Dispose()
    {
        lock (_controlLock)
        {
            if (_isDisposed) return;
            _isDisposed = true;

            _retryCts?.Cancel();
            _retryCts?.Dispose();

            try
            {
                _wasapiOut?.Stop();
                _wasapiOut?.Dispose();
            }
            catch { }
            _wasapiOut = null;
        }
    }
}
