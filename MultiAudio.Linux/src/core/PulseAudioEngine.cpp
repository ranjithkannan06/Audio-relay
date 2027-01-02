#include "core/PulseAudioEngine.hpp"
#include "core/AdaptiveBufferTarget.hpp"
#include "core/AudioFiltering.hpp"
#include "core/AudioRingBuffer.hpp"
#include "core/DspUtils.hpp"
#include "core/LatencyServo.hpp"
#include "core/SettingsStorage.hpp"

#include <pulse/pulseaudio.h>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>

namespace multiaudio {

class OutputSinkPipeline {
public:
    OutputSinkPipeline(
        const std::string& id,
        const std::string& name,
        int sampleRate,
        int /*channels*/,
        float initialWinVol,
        BufferProfile profile,
        bool isBt)
        : ringBuffer_(96000, 2),
          targetController_(isBt, profile) {
        info_.id = id;
        info_.name = name;
        info_.sampleRate = std::clamp(sampleRate, 8000, 192000);
        info_.channels = 2;
        info_.bitsPerSample = 32;
        info_.enabled = true;
        info_.volume = std::clamp(initialWinVol, 0.10f, 0.50f);
        info_.muted = false;
        info_.delayMs = 0.0;
        info_.driverLatencyMs = ProfileToLatencyMs(profile);
        info_.state = DeviceStreamingState::Gated;
        info_.isBluetooth = isBt;
        info_.targetMs = targetController_.CurrentTargetMs();

        resampler_.Reset(48000.0, static_cast<double>(info_.sampleRate));
        fadeLenFrames_ = std::max(64, static_cast<int>(std::llround(0.400 * info_.sampleRate)));

        scratchIn_.assign(48000 * 2, 0.0f);
        scratchResampled_.assign(192000 * 2, 0.0f);
        scratchMixed_.assign(192000 * 2, 0.0f);
    }

    ~OutputSinkPipeline() {
        CloseStreamLocked();
    }

    static int ProfileToLatencyMs(BufferProfile p) {
        switch (p) {
            case BufferProfile::Low: return 15;
            case BufferProfile::LowLatencyWiredOnly: return 15;
            case BufferProfile::Balanced: return 25;
            case BufferProfile::Safe: return 50;
        }
        return 25;
    }

    bool ConnectStreamLocked(pa_context* ctx, BufferProfile profile, std::atomic<float>* masterVol, std::atomic<bool>* masterMute) {
        CloseStreamLocked();
        masterVolumePtr_ = masterVol;
        masterMutedPtr_ = masterMute;

        if (!ctx || pa_context_get_state(ctx) != PA_CONTEXT_READY) {
            SetState(DeviceStreamingState::Error, "Audio server unavailable");
            return false;
        }

        pa_sample_spec spec{};
        spec.format = PA_SAMPLE_FLOAT32LE;
        spec.rate = static_cast<uint32_t>(info_.sampleRate);
        spec.channels = 2;

        std::string streamName = "MultiAudio -> " + info_.name;
        stream_ = pa_stream_new(ctx, streamName.c_str(), &spec, nullptr);
        if (!stream_) {
            SetState(DeviceStreamingState::Error, pa_strerror(pa_context_errno(ctx)));
            return false;
        }

        int latencyMs = ProfileToLatencyMs(profile);
        info_.driverLatencyMs = latencyMs;
        double desiredMs = targetController_.CurrentTargetMs() + info_.delayMs;
        int seedSamples = static_cast<int>(std::llround((desiredMs * 48000.0 / 1000.0) * 2));
        ringBuffer_.PreseedSilence(seedSamples);
        ringBuffer_.SetTargetRetainSamples(seedSamples);
        servo_.Reset();
        resampler_.Reset(48000.0, static_cast<double>(info_.sampleRate));

        pa_buffer_attr attr{};
        uint32_t targetBytes = static_cast<uint32_t>((info_.sampleRate * latencyMs / 1000) * 2 * sizeof(float));
        targetBytes = std::max<uint32_t>(targetBytes, 512);
        attr.maxlength = targetBytes * 4;
        attr.tlength = targetBytes;
        attr.prebuf = targetBytes / 2;
        attr.minreq = targetBytes / 3;
        attr.fragsize = static_cast<uint32_t>(-1);

        pa_stream_set_write_callback(stream_, &OutputSinkPipeline::WriteCallbackTrampoline, this);
        pa_stream_set_state_callback(stream_, &OutputSinkPipeline::StreamStateTrampoline, this);

        int flags = static_cast<int>(PA_STREAM_ADJUST_LATENCY | PA_STREAM_AUTO_TIMING_UPDATE | PA_STREAM_DONT_MOVE);
        if (pa_stream_connect_playback(stream_, info_.id.c_str(), &attr, static_cast<pa_stream_flags_t>(flags), nullptr, nullptr) != 0) {
            std::string err = pa_strerror(pa_context_errno(ctx));
            pa_stream_unref(stream_);
            stream_ = nullptr;
            SetState(DeviceStreamingState::Error, err);
            return false;
        }

        fadePos_ = 0;
        fadeMode_ = info_.enabled ? FadeMode::FadingIn : FadeMode::None;
        SetState(info_.enabled ? DeviceStreamingState::Playing : DeviceStreamingState::Gated, "");
        return true;
    }

    void CloseStreamLocked() {
        disposing_.store(true);
        if (stream_) {
            pa_stream_set_write_callback(stream_, nullptr, nullptr);
            pa_stream_set_state_callback(stream_, nullptr, nullptr);
            pa_stream_disconnect(stream_);
            pa_stream_unref(stream_);
            stream_ = nullptr;
        }
        disposing_.store(false);
    }

    void SetRoutingActive(bool active) {
        routingActive_.store(active);
        if (!active) {
            ringBuffer_.Clear();
        } else {
            ringBuffer_.ResetCounters();
            targetController_.Reset();
            servo_.Reset();
            double desiredMs = targetController_.CurrentTargetMs() + info_.delayMs;
            int seedSamples = static_cast<int>(std::llround((desiredMs * 48000.0 / 1000.0) * 2));
            ringBuffer_.PreseedSilence(seedSamples);
            ringBuffer_.SetTargetRetainSamples(seedSamples);
        }
    }

    void PushAudio(const float* samples, int count) {
        if (disposing_.load() || !routingActive_.load()) return;
        std::lock_guard<std::mutex> lk(ctrlMutex_);
        if (!info_.enabled || info_.state == DeviceStreamingState::Disconnected || info_.state == DeviceStreamingState::Stalled) {
            return;
        }
        ringBuffer_.Write(samples, count);
    }

    void SetEnabled(bool enabled) {
        std::lock_guard<std::mutex> lk(ctrlMutex_);
        if (info_.enabled == enabled) return;
        info_.enabled = enabled;
        if (info_.state == DeviceStreamingState::Error || info_.state == DeviceStreamingState::Disconnected) return;

        if (enabled) {
            double desiredMs = targetController_.CurrentTargetMs() + info_.delayMs;
            int seedSamples = static_cast<int>(std::llround((desiredMs * 48000.0 / 1000.0) * 2));
            ringBuffer_.PreseedSilence(seedSamples);
            ringBuffer_.SetTargetRetainSamples(seedSamples);
            servo_.Reset();
            fadePos_ = (fadeMode_ == FadeMode::FadingOut) ? std::max(0, fadeLenFrames_ - fadePos_) : 0;
            fadeMode_ = FadeMode::FadingIn;
            SetState(DeviceStreamingState::Playing, "");
        } else {
            ringBuffer_.Clear();
            fadePos_ = (fadeMode_ == FadeMode::FadingIn) ? std::max(0, fadeLenFrames_ - fadePos_) : 0;
            fadeMode_ = FadeMode::FadingOut;
            auto now = std::chrono::steady_clock::now();
            if (!hasCallback_ || std::chrono::duration<double>(now - lastCallbackTime_).count() > 0.2) {
                fadeMode_ = FadeMode::None;
                SetState(DeviceStreamingState::Gated, "");
            }
        }
    }

    void SetVolume(float vol) {
        std::lock_guard<std::mutex> lk(ctrlMutex_);
        info_.volume = std::clamp(vol, 0.0f, 1.0f);
    }

    void SetMuted(bool muted) {
        std::lock_guard<std::mutex> lk(ctrlMutex_);
        info_.muted = muted;
    }

    void SetDelay(double delayMs) {
        std::lock_guard<std::mutex> lk(ctrlMutex_);
        double clamped = std::clamp(delayMs, 0.0, 500.0);
        int oldFrames = static_cast<int>(std::llround(info_.delayMs * 48000.0 / 1000.0));
        int newFrames = static_cast<int>(std::llround(clamped * 48000.0 / 1000.0));
        info_.delayMs = clamped;
        int delta = newFrames - oldFrames;
        if (delta != 0) {
            ringBuffer_.AdjustDelay(delta * 2);
        }
    }

    void ReconfigureProfile(BufferProfile profile) {
        std::lock_guard<std::mutex> lk(ctrlMutex_);
        targetController_.Configure(info_.isBluetooth, profile);
        info_.driverLatencyMs = ProfileToLatencyMs(profile);
        info_.targetMs = targetController_.CurrentTargetMs() + info_.delayMs;
        ringBuffer_.Clear();
        ringBuffer_.ResetCounters();
        servo_.Reset();
        double desiredMs = info_.targetMs;
        int seedSamples = static_cast<int>(std::llround((desiredMs * 48000.0 / 1000.0) * 2));
        ringBuffer_.PreseedSilence(seedSamples);
        ringBuffer_.SetTargetRetainSamples(seedSamples);
        fadePos_ = 0;
        fadeMode_ = info_.enabled ? FadeMode::FadingIn : FadeMode::None;
    }

    void MarkDisconnectedLocked() {
        CloseStreamLocked();
        std::lock_guard<std::mutex> lk(ctrlMutex_);
        SetState(DeviceStreamingState::Disconnected, "Endpoint disconnected");
        ringBuffer_.Clear();
    }

    bool ReconnectLocked(pa_context* ctx, const std::string& newDesc, int sampleRate, BufferProfile profile, std::atomic<float>* mv, std::atomic<bool>* mm) {
        {
            std::lock_guard<std::mutex> lk(ctrlMutex_);
            info_.name = newDesc;
            info_.sampleRate = std::clamp(sampleRate, 8000, 192000);
            fadeLenFrames_ = std::max(64, static_cast<int>(std::llround(0.400 * info_.sampleRate)));
            resampler_.Reset(48000.0, static_cast<double>(info_.sampleRate));
        }
        return ConnectStreamLocked(ctx, profile, mv, mm);
    }

    void CheckStall() {
        std::lock_guard<std::mutex> lk(ctrlMutex_);
        if (!info_.enabled || !routingActive_.load() || info_.state == DeviceStreamingState::Disconnected) return;
        if (hasCallback_) {
            double gap = std::chrono::duration<double>(std::chrono::steady_clock::now() - lastCallbackTime_).count();
            if (gap > 0.6 && info_.state == DeviceStreamingState::Playing) {
                SetState(DeviceStreamingState::Stalled, "Audio stream stalled");
            }
        }
    }

    DeviceOutputInfo GetInfoSnapshot() const {
        std::lock_guard<std::mutex> lk(ctrlMutex_);
        DeviceOutputInfo copy = info_;
        copy.peakLevel = atomicPeak_.load(std::memory_order_relaxed);
        copy.rmsLevel = atomicRms_.load(std::memory_order_relaxed);
        return copy;
    }

    DeviceDiagnostics GetDiagnostics() const {
        std::lock_guard<std::mutex> lk(ctrlMutex_);
        DeviceDiagnostics d;
        d.bufferFillPercent = ringBuffer_.FillPercentage() * 100.0f;
        d.queuedMs = info_.queuedMs;
        d.targetMs = info_.targetMs;
        d.underrunEvents = ringBuffer_.UnderrunEvents();
        d.underrunFrames = ringBuffer_.UnderrunFrames();
        d.overflowEvents = ringBuffer_.OverflowEvents();
        d.overflowFrames = ringBuffer_.OverflowFrames();
        d.skipEvents = servo_.SkipEvents();
        d.driftPpm = servo_.CurrentPpm();
        d.resampleRatio = 1.0 + servo_.CurrentPpm() / 1'000'000.0;
        d.isStarved = info_.isStarved;
        d.isStandingQueue = servo_.IsStandingQueue();
        return d;
    }

private:
    enum class FadeMode { None, FadingIn, FadingOut };

    void SetState(DeviceStreamingState st, const std::string& err) {
        info_.state = st;
        info_.lastError = err;
    }

    static void WriteCallbackTrampoline(pa_stream* s, size_t nbytes, void* userdata) {
        auto* self = static_cast<OutputSinkPipeline*>(userdata);
        if (self) self->OnWrite(s, nbytes);
    }

    static void StreamStateTrampoline(pa_stream* s, void* userdata) {
        auto* self = static_cast<OutputSinkPipeline*>(userdata);
        if (!self || !s) return;
        pa_stream_state_t st = pa_stream_get_state(s);
        if (st == PA_STREAM_FAILED) {
            std::lock_guard<std::mutex> lk(self->ctrlMutex_);
            self->SetState(DeviceStreamingState::Error, "PulseAudio stream failed");
        }
    }

    void OnWrite(pa_stream* s, size_t nbytes) {
        if (disposing_.load() || !s || nbytes == 0) return;

        size_t framesReq = nbytes / (sizeof(float) * 2);
        if (framesReq == 0) return;
        if (framesReq > scratchMixed_.size() / 2) {
            framesReq = scratchMixed_.size() / 2;
        }

        auto now = std::chrono::steady_clock::now();

        bool enabled = false;
        float devVol = 0.0f;
        bool devMuted = false;
        double delayMs = 0.0;
        int sinkRate = 48000;
        DeviceStreamingState curState = DeviceStreamingState::Gated;

        {
            std::lock_guard<std::mutex> lk(ctrlMutex_);
            hasCallback_ = true;
            lastCallbackTime_ = now;
            enabled = info_.enabled;
            devVol = info_.volume;
            devMuted = info_.muted;
            delayMs = info_.delayMs;
            sinkRate = info_.sampleRate;
            curState = info_.state;
        }

        float mVol = masterVolumePtr_ ? masterVolumePtr_->load(std::memory_order_relaxed) : 1.0f;
        bool mMuted = masterMutedPtr_ ? masterMutedPtr_->load(std::memory_order_relaxed) : false;
        float targetGain = (devMuted || mMuted) ? 0.0f : (mVol * devVol);

        bool isGated = (!enabled && fadeMode_ != FadeMode::FadingOut) || !routingActive_.load();
        if (isGated) {
            std::fill(scratchMixed_.begin(), scratchMixed_.begin() + framesReq * 2, 0.0f);
            atomicPeak_.store(0.0f, std::memory_order_relaxed);
            atomicRms_.store(0.0f, std::memory_order_relaxed);
            currentGain_ = targetGain;
            pa_stream_write(s, scratchMixed_.data(), framesReq * 2 * sizeof(float), nullptr, 0, PA_SEEK_RELATIVE);
            return;
        }

        if (curState == DeviceStreamingState::Stalled) {
            std::lock_guard<std::mutex> lk(ctrlMutex_);
            SetState(enabled ? DeviceStreamingState::Playing : DeviceStreamingState::Gated, "");
        }

        targetController_.UpdateStability();
        double desiredQueueMs = targetController_.CurrentTargetMs() + delayMs;
        ringBuffer_.SetTargetRetainSamples(static_cast<int>(std::llround((desiredQueueMs * 48000.0 / 1000.0) * 2)));

        double queuedMs = (static_cast<double>(ringBuffer_.AvailableSamples()) / 2.0 / 48000.0) * 1000.0;
        double dtSec = static_cast<double>(framesReq) / std::max(1, sinkRate);

        ServoUpdateResult srv = servo_.Update(queuedMs, desiredQueueMs, 48000.0, dtSec);
        if (srv.action == ServoCoarseAction::DropExcess) {
            ringBuffer_.DropExcess(srv.frameDelta, 240);
        } else if (srv.action == ServoCoarseAction::InsertSilence) {
            ringBuffer_.InsertSilence(srv.frameDelta, 240);
        }

        resampler_.SetRates(srv.effectiveRate, static_cast<double>(sinkRate));

        int inFramesNeeded = resampler_.PrepareInputFrames(static_cast<int>(framesReq));
        inFramesNeeded = std::min<int>(inFramesNeeded, static_cast<int>(scratchIn_.size() / 2));

        int64_t prevUnderruns = ringBuffer_.UnderrunEvents();
        if (inFramesNeeded > 0) {
            ringBuffer_.Read(scratchIn_.data(), inFramesNeeded * 2);
        }
        if (ringBuffer_.UnderrunEvents() > prevUnderruns) {
            targetController_.RecordUnderrun();
        }

        resampler_.Process(scratchIn_.data(), inFramesNeeded, scratchResampled_.data(), static_cast<int>(framesReq));

        float gainStart = currentGain_;
        float gainDelta = (targetGain - gainStart) / static_cast<float>(std::max<size_t>(1, framesReq));
        float peak = 0.0f;
        double sumSquares = 0.0;

        for (size_t f = 0; f < framesReq; ++f) {
            float g = gainStart + gainDelta * static_cast<float>(f);
            float gate = 1.0f;
            if (fadeMode_ == FadeMode::FadingOut) {
                int pos = fadePos_ + static_cast<int>(f);
                gate = (pos >= fadeLenFrames_) ? 0.0f : 0.5f * (1.0f + std::cos(3.14159265f * pos / fadeLenFrames_));
            } else if (fadeMode_ == FadeMode::FadingIn) {
                int pos = fadePos_ + static_cast<int>(f);
                gate = (pos >= fadeLenFrames_) ? 1.0f : 0.5f * (1.0f - std::cos(3.14159265f * pos / fadeLenFrames_));
            }

            float mult = g * gate;
            float l = SoftLimit(scratchResampled_[f * 2] * mult);
            float r = SoftLimit(scratchResampled_[f * 2 + 1] * mult);
            scratchMixed_[f * 2] = l;
            scratchMixed_[f * 2 + 1] = r;

            float fp = std::max(std::abs(l), std::abs(r));
            if (fp > peak) peak = fp;
            sumSquares += static_cast<double>(l) * l + static_cast<double>(r) * r;
        }

        currentGain_ = targetGain;

        if (fadeMode_ == FadeMode::FadingOut) {
            fadePos_ += static_cast<int>(framesReq);
            if (fadePos_ >= fadeLenFrames_) {
                fadeMode_ = FadeMode::None;
                std::lock_guard<std::mutex> lk(ctrlMutex_);
                SetState(DeviceStreamingState::Gated, "");
            }
        } else if (fadeMode_ == FadeMode::FadingIn) {
            fadePos_ += static_cast<int>(framesReq);
            if (fadePos_ >= fadeLenFrames_) {
                fadeMode_ = FadeMode::None;
            }
        }

        float rms = static_cast<float>(std::sqrt(sumSquares / static_cast<double>(std::max<size_t>(1, framesReq * 2))));
        atomicPeak_.store(std::clamp(peak, 0.0f, 1.0f), std::memory_order_relaxed);
        atomicRms_.store(std::clamp(rms, 0.0f, 1.0f), std::memory_order_relaxed);

        {
            std::lock_guard<std::mutex> lk(ctrlMutex_);
            info_.targetMs = targetController_.CurrentTargetMs() + delayMs;
            info_.queuedMs = queuedMs;
            info_.skipEvents = servo_.SkipEvents();
            info_.driftPpm = servo_.CurrentPpm();
            info_.isStandingQueue = servo_.IsStandingQueue();
            info_.isStarved = (servo_.IsClamped() && queuedMs < 5.0);
        }

        pa_stream_write(s, scratchMixed_.data(), framesReq * 2 * sizeof(float), nullptr, 0, PA_SEEK_RELATIVE);
    }

    mutable std::mutex ctrlMutex_;
    pa_stream* stream_ = nullptr;
    DeviceOutputInfo info_;
    AudioRingBuffer ringBuffer_;
    AdaptiveBufferTarget targetController_;
    LatencyServo servo_;
    StereoResampler resampler_;

    std::atomic<bool> routingActive_{false};
    std::atomic<bool> disposing_{false};
    std::atomic<float> atomicPeak_{0.0f};
    std::atomic<float> atomicRms_{0.0f};
    std::atomic<float>* masterVolumePtr_ = nullptr;
    std::atomic<bool>* masterMutedPtr_ = nullptr;

    FadeMode fadeMode_ = FadeMode::None;
    int fadePos_ = 0;
    int fadeLenFrames_ = 19200;
    float currentGain_ = 1.0f;
    bool hasCallback_ = false;
    std::chrono::steady_clock::time_point lastCallbackTime_;

    std::vector<float> scratchIn_;
    std::vector<float> scratchResampled_;
    std::vector<float> scratchMixed_;
};

// =========================================================================
// PulseAudio C callbacks
// =========================================================================
namespace {

void ContextStateCb(pa_context* /*c*/, void* userdata) {
    if (auto* eng = static_cast<PulseAudioEngine*>(userdata)) eng->HandleContextState();
}

void SubscribeCb(pa_context* /*c*/, pa_subscription_event_type_t t, uint32_t idx, void* userdata) {
    if (auto* eng = static_cast<PulseAudioEngine*>(userdata)) eng->HandleSubscribeEvent(static_cast<int>(t), idx);
}

void ServerInfoCb(pa_context* /*c*/, const pa_server_info* info, void* userdata) {
    if (auto* eng = static_cast<PulseAudioEngine*>(userdata)) eng->HandleServerInfo(info);
}

void SinkInfoCb(pa_context* /*c*/, const pa_sink_info* info, int eol, void* userdata) {
    if (auto* eng = static_cast<PulseAudioEngine*>(userdata)) eng->HandleSinkInfo(info, eol);
}

void ModuleIndexCb(pa_context* /*c*/, uint32_t idx, void* userdata) {
    if (auto* eng = static_cast<PulseAudioEngine*>(userdata)) eng->HandleModuleLoaded(idx);
}

// Call with the PulseAudio loop locked and the engine connection held.
// Always detach callbacks before the caller's result variable goes away.
bool WaitForReply(pa_threaded_mainloop* loop, pa_operation* op) {
    if (!op) return false;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(2);
    while (pa_operation_get_state(op) == PA_OPERATION_RUNNING &&
           std::chrono::steady_clock::now() < deadline) {
        pa_threaded_mainloop_unlock(loop);
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
        pa_threaded_mainloop_lock(loop);
    }
    const bool done = pa_operation_get_state(op) == PA_OPERATION_DONE;
    if (!done) pa_operation_cancel(op);
    pa_operation_unref(op);
    return done;
}

bool SelectDefault(pa_threaded_mainloop* loop, pa_context* context, const char* name) {
    bool accepted = false;
    auto result = [](pa_context*, int success, void* output) {
        *static_cast<bool*>(output) = success != 0;
    };
    return WaitForReply(loop, pa_context_set_default_sink(context, name, result, &accepted)) && accepted;
}

void CaptureReadCb(pa_stream* s, size_t /*nbytes*/, void* userdata) {
    if (auto* eng = static_cast<PulseAudioEngine*>(userdata)) eng->HandleCaptureData(s);
}

} // namespace

PulseAudioEngine::PulseAudioEngine() {
    settings_ = SettingsStorage::Load();
    masterVolume_.store(settings_.masterVolume);
    masterMuted_.store(settings_.masterMuted);
    profile_.store(settings_.profile == BufferProfile::LowLatencyWiredOnly ? BufferProfile::Balanced : settings_.profile);
    autoAddNewDevices_.store(settings_.autoAddNewDevices);
    keepMultiCasterAsDefault_.store(settings_.keepMultiCasterAsDefault);
    restorePreviousOutputOnExit_.store(settings_.restorePreviousOutputOnExit);
}

PulseAudioEngine::~PulseAudioEngine() {
    Stop();
}

bool PulseAudioEngine::Start() {
    if (started_.load()) return daemonConnected_.load();
    stopRequested_.store(false);
    started_.store(true);

    ConnectPulseContext();
    monitorThread_ = std::thread(&PulseAudioEngine::MonitorLoop, this);
    return daemonConnected_.load();
}

void PulseAudioEngine::Stop(bool allowRestore) {
    if (!started_.exchange(false)) return;
    stopRequested_.store(true);
    cv_.notify_all();
    if (monitorThread_.joinable()) {
        monitorThread_.join();
    }

    if (allowRestore && restorePreviousOutputOnExit_.load() && virtualSinkDefault_.load()) {
        RestorePreviousDefaultSink();
    }

    {
        std::lock_guard<std::mutex> lk(settingsMutex_);
        if (settingsDirty_) {
            SettingsStorage::SaveImmediate(settings_);
            settingsDirty_ = false;
        }
    }

    DisconnectPulseContext();
}

void PulseAudioEngine::ConnectPulseContext() {
    std::lock_guard<std::recursive_mutex> guard(connectionMutex_);
    rawContextState_.store(PA_CONTEXT_UNCONNECTED);
    mainloop_ = pa_threaded_mainloop_new();
    if (!mainloop_) {
        std::lock_guard<std::mutex> lk(stateMutex_);
        lastError_ = "Failed to allocate PulseAudio mainloop";
        return;
    }

    pa_mainloop_api* api = pa_threaded_mainloop_get_api(mainloop_);
    context_ = pa_context_new(api, "MultiAudio");
    if (!context_) {
        std::lock_guard<std::mutex> lk(stateMutex_);
        lastError_ = "Failed to create PulseAudio context";
        pa_threaded_mainloop_free(mainloop_);
        mainloop_ = nullptr;
        return;
    }

    pa_context_set_state_callback(context_, ContextStateCb, this);

    pa_threaded_mainloop_lock(mainloop_);
    if (pa_threaded_mainloop_start(mainloop_) < 0 || pa_context_connect(context_, nullptr, PA_CONTEXT_NOFLAGS, nullptr) < 0) {
        {
            std::lock_guard<std::mutex> lk(stateMutex_);
            lastError_ = "Could not connect to PulseAudio / PipeWire-Pulse daemon";
        }
        pa_threaded_mainloop_unlock(mainloop_);
        DisconnectPulseContext();
        return;
    }
    pa_threaded_mainloop_unlock(mainloop_);

    auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(2500);
    {
        std::unique_lock<std::mutex> wlk(ctxWaitMutex_);
        ctxWaitCv_.wait_until(wlk, deadline, [&]() {
            int st = rawContextState_.load();
            return st == PA_CONTEXT_READY || st == PA_CONTEXT_FAILED || st == PA_CONTEXT_TERMINATED;
        });
    }

    pa_threaded_mainloop_lock(mainloop_);
    pa_context_state_t finalState = context_ ? pa_context_get_state(context_) : PA_CONTEXT_FAILED;
    if (finalState == PA_CONTEXT_READY) {
        daemonConnected_.store(true);
    } else if (finalState == PA_CONTEXT_FAILED || finalState == PA_CONTEXT_TERMINATED) {
        daemonConnected_.store(false);
        std::lock_guard<std::mutex> lk(stateMutex_);
        lastError_ = "PulseAudio / PipeWire-Pulse audio server is not running";
    } else {
        daemonConnected_.store(false);
        std::lock_guard<std::mutex> lk(stateMutex_);
        lastError_ = "Timed out waiting for PulseAudio server";
    }

    if (daemonConnected_.load()) {
        pa_context_set_subscribe_callback(context_, SubscribeCb, this);
        pa_operation* subOp = pa_context_subscribe(
            context_,
            static_cast<pa_subscription_mask_t>(PA_SUBSCRIPTION_MASK_SINK | PA_SUBSCRIPTION_MASK_SERVER),
            nullptr, nullptr);
        if (subOp) pa_operation_unref(subOp);

        pa_operation* srvOp = pa_context_get_server_info(context_, ServerInfoCb, this);
        if (srvOp) pa_operation_unref(srvOp);

        stagingSinks_.clear();
        pa_operation* listOp = pa_context_get_sink_info_list(context_, SinkInfoCb, this);
        if (!WaitForReply(mainloop_, listOp)) {
            daemonConnected_.store(false);
            std::lock_guard<std::mutex> lk(stateMutex_);
            lastError_ = "Failed to enumerate audio outputs";
        }
    }

    pa_threaded_mainloop_unlock(mainloop_);
}

void PulseAudioEngine::DisconnectPulseContext() {
    std::lock_guard<std::recursive_mutex> guard(connectionMutex_);
    if (!mainloop_) return;

    pa_threaded_mainloop_lock(mainloop_);
    StopCaptureLocked();

    {
        std::lock_guard<std::mutex> lk(stateMutex_);
        for (auto& [id, p] : pipelines_) {
            p->CloseStreamLocked();
        }
        pipelines_.clear();
    }

    if (context_ && loadedModuleIdx_ != 0xFFFFFFFFu && pa_context_get_state(context_) == PA_CONTEXT_READY) {
        pa_operation* op = pa_context_unload_module(context_, loadedModuleIdx_, nullptr, nullptr);
        if (op) pa_operation_unref(op);
        loadedModuleIdx_ = 0xFFFFFFFFu;
    }

    if (context_) {
        pa_context_set_state_callback(context_, nullptr, nullptr);
        pa_context_set_subscribe_callback(context_, nullptr, nullptr);
        pa_context_disconnect(context_);
        pa_context_unref(context_);
        context_ = nullptr;
    }
    pa_threaded_mainloop_unlock(mainloop_);

    pa_threaded_mainloop_stop(mainloop_);
    pa_threaded_mainloop_free(mainloop_);
    mainloop_ = nullptr;
    daemonConnected_.store(false);
}

void PulseAudioEngine::HandleContextState() {
    if (!context_) return;
    pa_context_state_t st = pa_context_get_state(context_);
    {
        std::lock_guard<std::mutex> lock(ctxWaitMutex_);
        rawContextState_.store(static_cast<int>(st));
    }
    if (st == PA_CONTEXT_READY) {
        daemonConnected_.store(true);
    } else if (st == PA_CONTEXT_FAILED || st == PA_CONTEXT_TERMINATED) {
        daemonConnected_.store(false);
    }
    ctxWaitCv_.notify_all();
    if (mainloop_) pa_threaded_mainloop_signal(mainloop_, 0);
}

void PulseAudioEngine::HandleSubscribeEvent(int eventFacilityAndType, uint32_t /*idx*/) {
    int facility = eventFacilityAndType & PA_SUBSCRIPTION_EVENT_FACILITY_MASK;
    if (facility == PA_SUBSCRIPTION_EVENT_SERVER) {
        if (context_) {
            pa_operation* op = pa_context_get_server_info(context_, ServerInfoCb, this);
            if (op) pa_operation_unref(op);
        }
        RequestDebouncedRefresh();
    } else if (facility == PA_SUBSCRIPTION_EVENT_SINK) {
        RequestDebouncedRefresh();
    }
}

void PulseAudioEngine::HandleServerInfo(const pa_server_info* info) {
    if (!info || !info->default_sink_name) return;

    std::string defSink = info->default_sink_name;
    bool isVirtDefault = AudioFiltering::IsVirtualSink(defSink, "");
    bool changed = false;

    {
        std::lock_guard<std::mutex> lk(stateMutex_);
        if (currentDefaultSink_ != defSink) {
            if (!isVirtDefault && !defSink.empty() && defSink != "auto_null") {
                std::lock_guard<std::mutex> slk(settingsMutex_);
                settings_.previousDefaultSink = defSink;
                settingsDirty_ = true;
            }
            currentDefaultSink_ = defSink;
        }
    }

    if (virtualSinkDefault_.exchange(isVirtDefault) != isVirtDefault) {
        changed = true;
    }

    if (changed) {
        if (!isVirtDefault && virtualSinkFound_.load()) {
            auto now = std::chrono::steady_clock::now();
            manualSwitchTimes_.erase(
                std::remove_if(manualSwitchTimes_.begin(), manualSwitchTimes_.end(),
                    [&](const auto& t) { return std::chrono::duration<double>(now - t).count() > 10.0; }),
                manualSwitchTimes_.end());
            manualSwitchTimes_.push_back(now);

            if (manualSwitchTimes_.size() >= 2) {
                std::lock_guard<std::mutex> lk(stateMutex_);
                manualOverrideNotice_ = "MultiCaster default re-assertion paused (2 manual switches within 10s detected).";
            } else if (keepMultiCasterAsDefault_.load()) {
                std::lock_guard<std::mutex> lk(stateMutex_);
                reassertPending_ = true;
                reassertDeadline_ = now + std::chrono::milliseconds(1000);
            }
        } else if (isVirtDefault) {
            std::lock_guard<std::mutex> lk(stateMutex_);
            manualOverrideNotice_.clear();
            reassertPending_ = false;
        }

        std::lock_guard<std::mutex> lk(stateMutex_);
        for (auto& [id, p] : pipelines_) {
            p->SetRoutingActive(isVirtDefault);
        }
        if (defaultChangedCb_) {
            defaultChangedCb_(isVirtDefault);
        }
    }
}

void PulseAudioEngine::HandleSinkInfo(const pa_sink_info* info, int eol) {
    if (eol < 0) { stagingSinks_.clear(); return; }
    if (eol > 0) {
        // Complete sink list received inside mainloop lock
        bool hasVirt = false;
        std::unordered_map<std::string, EnumSinkEntry> activeHardware;

        for (const auto& entry : stagingSinks_) {
            if (AudioFiltering::IsVirtualSink(entry.name, entry.description)) {
                hasVirt = true;
                // Only sync external OS volume key changes on the virtual sink to Master controls
                float sinkVol = std::clamp(entry.currentVolume, 0.0f, 1.0f);
                bool sinkMuted = entry.muted;
                if (lastVirtSinkVol_ < 0.0f) {
                    lastVirtSinkVol_ = sinkVol;
                    lastVirtSinkMuted_ = sinkMuted;
                } else if (std::abs(lastVirtSinkVol_ - sinkVol) > 0.01f || lastVirtSinkMuted_ != sinkMuted) {
                    lastVirtSinkVol_ = sinkVol;
                    lastVirtSinkMuted_ = sinkMuted;
                    masterVolume_.store(sinkVol);
                    masterMuted_.store(sinkMuted);
                    if (masterVolChangedCb_) masterVolChangedCb_(sinkVol, sinkMuted);
                }
                continue;
            }
            if (AudioFiltering::IsBluetoothSink(entry.name, entry.description) &&
                !AudioFiltering::ShouldExcludeSink(entry.name, entry.description)) {
                activeHardware[entry.name] = entry;
            }
        }

        virtualSinkFound_.store(hasVirt);
        if (hasVirt && started_.load() && !captureStream_) {
            StartCaptureLocked();
        } else if (!hasVirt && captureStream_) {
            StopCaptureLocked();
        }

        BufferProfile prof = profile_.load();
        bool autoAdd = autoAddNewDevices_.load();
        bool routeNow = IsRoutingActive();

        std::lock_guard<std::mutex> lk(stateMutex_);
        for (const auto& [id, entry] : activeHardware) {
            auto it = pipelines_.find(id);
            if (it != pipelines_.end()) {
                auto snap = it->second->GetInfoSnapshot();
                if (snap.state == DeviceStreamingState::Disconnected) {
                    it->second->ReconnectLocked(context_, entry.description, entry.sampleRate, prof, &masterVolume_, &masterMuted_);
                    it->second->SetRoutingActive(routeNow);
                }
            } else {
                bool isBt = AudioFiltering::IsBluetoothSink(entry.name, entry.description);
                auto pipeline = std::make_shared<OutputSinkPipeline>(
                    id, entry.description, entry.sampleRate, entry.channels, entry.currentVolume, prof, isBt);

                {
                    std::lock_guard<std::mutex> slk(settingsMutex_);
                    auto sit = settings_.devices.find(id);
                    if (sit != settings_.devices.end()) {
                        pipeline->SetVolume(sit->second.volume);
                        pipeline->SetMuted(sit->second.muted);
                        pipeline->SetDelay(sit->second.delayMs);
                        pipeline->SetEnabled(sit->second.enabled);
                    } else {
                        if (!autoAdd) pipeline->SetEnabled(false);
                        SavedDeviceSettings saved;
                        saved.deviceId = id;
                        saved.deviceName = entry.description;
                        auto snap = pipeline->GetInfoSnapshot();
                        saved.volume = snap.volume;
                        saved.muted = snap.muted;
                        saved.delayMs = snap.delayMs;
                        saved.enabled = snap.enabled;
                        settings_.devices[id] = saved;
                        settingsDirty_ = true;
                    }
                }

                pipeline->ConnectStreamLocked(context_, prof, &masterVolume_, &masterMuted_);
                pipeline->SetRoutingActive(routeNow);
                pipelines_[id] = pipeline;
            }
        }

        for (auto& [id, p] : pipelines_) {
            if (activeHardware.find(id) == activeHardware.end()) {
                if (p->GetInfoSnapshot().state != DeviceStreamingState::Disconnected) {
                    p->MarkDisconnectedLocked();
                }
            }
        }

        stagingSinks_.clear();
        if (devicesChangedCb_) devicesChangedCb_();
        return;
    }

    if (!info || !info->name) return;
    EnumSinkEntry e;
    e.name = info->name;
    e.description = info->description ? info->description : info->name;
    e.sampleRate = static_cast<int>(info->sample_spec.rate);
    e.channels = static_cast<int>(info->sample_spec.channels);
    pa_volume_t avgVol = pa_cvolume_avg(&info->volume);
    e.currentVolume = static_cast<float>(avgVol) / static_cast<float>(PA_VOLUME_NORM);
    e.muted = (info->mute != 0);
    e.suspended = (info->state == PA_SINK_SUSPENDED);
    stagingSinks_.push_back(std::move(e));
}

void PulseAudioEngine::HandleModuleLoaded(uint32_t idx) {
    loadedModuleIdx_ = idx;
    RequestDebouncedRefresh();
}

void PulseAudioEngine::StartCaptureLocked() {
    StopCaptureLocked();
    if (!context_ || pa_context_get_state(context_) != PA_CONTEXT_READY) return;

    pa_sample_spec spec{};
    spec.format = PA_SAMPLE_FLOAT32LE;
    spec.rate = 48000;
    spec.channels = 2;

    captureStream_ = pa_stream_new(context_, "MultiAudio Capture Monitor", &spec, nullptr);
    if (!captureStream_) return;

    pa_buffer_attr attr{};
    uint32_t fragBytes = static_cast<uint32_t>(480 * 2 * sizeof(float)); // 10ms @ 48kHz stereo
    attr.maxlength = fragBytes * 6;
    attr.fragsize = fragBytes;
    attr.tlength = static_cast<uint32_t>(-1);
    attr.prebuf = static_cast<uint32_t>(-1);
    attr.minreq = static_cast<uint32_t>(-1);

    std::string monitorSrc = std::string(VIRTUAL_SINK_NAME) + VIRTUAL_MONITOR_SUFFIX;
    pa_stream_set_read_callback(captureStream_, CaptureReadCb, this);
    if (pa_stream_connect_record(
            captureStream_,
            monitorSrc.c_str(),
            &attr,
            static_cast<pa_stream_flags_t>(PA_STREAM_ADJUST_LATENCY)) != 0) {
        pa_stream_unref(captureStream_);
        captureStream_ = nullptr;
    }
}

void PulseAudioEngine::StopCaptureLocked() {
    if (!captureStream_) return;
    pa_stream_set_read_callback(captureStream_, nullptr, nullptr);
    pa_stream_disconnect(captureStream_);
    pa_stream_unref(captureStream_);
    captureStream_ = nullptr;
}

void PulseAudioEngine::HandleCaptureData(pa_stream* stream) {
    if (!stream) return;
    const void* raw = nullptr;
    size_t nbytes = 0;

    while (pa_stream_readable_size(stream) > 0) {
        if (pa_stream_peek(stream, &raw, &nbytes) < 0 || nbytes == 0) {
            break;
        }
        if (!raw) {
            pa_stream_drop(stream);
            continue;
        }

        if (!IsRoutingActive()) {
            currentCaptureRms_.store(0.0f, std::memory_order_relaxed);
            pa_stream_drop(stream);
            continue;
        }

        int sampleCount = static_cast<int>(nbytes / sizeof(float));
        const float* samples = static_cast<const float*>(raw);

        if (sampleCount > 0) {
            captureChunksCounter_.fetch_add(1, std::memory_order_relaxed);
            double sumSq = 0.0;
            for (int i = 0; i < sampleCount; ++i) {
                sumSq += static_cast<double>(samples[i]) * samples[i];
            }
            float rms = static_cast<float>(std::sqrt(sumSq / static_cast<double>(sampleCount)));
            currentCaptureRms_.store(rms, std::memory_order_relaxed);

            BufferProfile prof = profile_.load();
            std::lock_guard<std::mutex> lk(stateMutex_);
            for (auto& [id, p] : pipelines_) {
                if (prof == BufferProfile::LowLatencyWiredOnly && p->GetInfoSnapshot().isBluetooth) {
                    continue;
                }
                p->PushAudio(samples, sampleCount);
            }
        }
        pa_stream_drop(stream);
    }
}

void PulseAudioEngine::RequestDebouncedRefresh() {
    std::lock_guard<std::mutex> lk(cvMutex_);
    refreshPending_ = true;
    refreshDeadline_ = std::chrono::steady_clock::now() + std::chrono::milliseconds(150);
    cv_.notify_all();
}

void PulseAudioEngine::RefreshDevices() {
    std::lock_guard<std::recursive_mutex> guard(connectionMutex_);
    if (!mainloop_ || !context_ || !daemonConnected_.load()) return;
    pa_threaded_mainloop_lock(mainloop_);
    if (pa_context_get_state(context_) == PA_CONTEXT_READY) {
        if (pa_operation* op1 = pa_context_get_server_info(context_, ServerInfoCb, this)) pa_operation_unref(op1);
        stagingSinks_.clear();
        if (pa_operation* op2 = pa_context_get_sink_info_list(context_, SinkInfoCb, this)) pa_operation_unref(op2);
    }
    pa_threaded_mainloop_unlock(mainloop_);
}

bool PulseAudioEngine::SetupVirtualSinkAndDefault() {
    std::lock_guard<std::recursive_mutex> guard(connectionMutex_);
    if (!mainloop_ || !context_ || !daemonConnected_.load()) return false;

    if (!virtualSinkFound_.load()) {
        pa_threaded_mainloop_lock(mainloop_);
        bool loaded = false;
        if (pa_context_get_state(context_) == PA_CONTEXT_READY) {
            std::string args = std::string("sink_name=") + VIRTUAL_SINK_NAME +
                " rate=48000 channels=2 sink_properties=device.description=" + VIRTUAL_SINK_DESC;
            pa_operation* op = pa_context_load_module(context_, "module-null-sink", args.c_str(), ModuleIndexCb, this);
            loaded = WaitForReply(mainloop_, op) && loadedModuleIdx_ != PA_INVALID_INDEX;
        }
        pa_threaded_mainloop_unlock(mainloop_);
        if (!loaded) return false;
    }

    return MakeVirtualSinkDefault();
}

bool PulseAudioEngine::MakeVirtualSinkDefault() {
    std::lock_guard<std::recursive_mutex> guard(connectionMutex_);
    if (!mainloop_ || !context_ || !daemonConnected_.load()) return false;
    pa_threaded_mainloop_lock(mainloop_);
    bool ok = false;
    if (pa_context_get_state(context_) == PA_CONTEXT_READY) {
        ok = SelectDefault(mainloop_, context_, VIRTUAL_SINK_NAME);
    }
    pa_threaded_mainloop_unlock(mainloop_);
    RefreshDevices();
    return ok;
}

bool PulseAudioEngine::RestorePreviousDefaultSink() {
    std::lock_guard<std::recursive_mutex> guard(connectionMutex_);
    if (!mainloop_ || !context_ || !daemonConnected_.load()) return false;
    std::string prev;
    {
        std::lock_guard<std::mutex> lk(settingsMutex_);
        prev = settings_.previousDefaultSink;
    }
    if (prev.empty()) return false;

    pa_threaded_mainloop_lock(mainloop_);
    bool ok = false;
    if (pa_context_get_state(context_) == PA_CONTEXT_READY) {
        ok = SelectDefault(mainloop_, context_, prev.c_str());
    }
    pa_threaded_mainloop_unlock(mainloop_);
    return ok;
}

void PulseAudioEngine::MonitorLoop() {
    auto retryAt = std::chrono::steady_clock::now() + std::chrono::seconds(2);
    bool resumeRouting = false;
    auto nextDiag = std::chrono::steady_clock::now() + std::chrono::seconds(1);
    while (!stopRequested_.load()) {
        std::unique_lock<std::mutex> lk(cvMutex_);
        cv_.wait_for(lk, std::chrono::milliseconds(150), [&] { return stopRequested_.load(); });
        if (stopRequested_.load()) break;

        auto now = std::chrono::steady_clock::now();
        bool doRefresh = refreshPending_ && now >= refreshDeadline_;
        if (doRefresh) refreshPending_ = false;
        lk.unlock();

        if (!daemonConnected_.load() && now >= retryAt) {
            std::lock_guard<std::recursive_mutex> guard(connectionMutex_);
            resumeRouting = resumeRouting || virtualSinkDefault_.load();
            DisconnectPulseContext();
            stagingSinks_.clear();
            loadedModuleIdx_ = PA_INVALID_INDEX;
            virtualSinkDefault_.store(false);
            virtualSinkFound_.store(false);
            currentCaptureRms_.store(0);
            if (devicesChangedCb_) devicesChangedCb_();
            if (stopRequested_.load()) break;
            ConnectPulseContext();
            retryAt = std::chrono::steady_clock::now() + std::chrono::seconds(4);
        }
        if (resumeRouting && daemonConnected_.load() && !stopRequested_.load() && virtualSinkFound_.load()) {
            resumeRouting = !MakeVirtualSinkDefault();
        } else if (resumeRouting && daemonConnected_.load() && now >= retryAt && !stopRequested_.load()) {
            resumeRouting = !SetupVirtualSinkAndDefault();
            retryAt = std::chrono::steady_clock::now() + std::chrono::seconds(4);
        }

        if (doRefresh) {
            RefreshDevices();
        }

        bool doReassert = false;
        {
            std::lock_guard<std::mutex> slk(stateMutex_);
            if (reassertPending_ && now >= reassertDeadline_) {
                reassertPending_ = false;
                doReassert = keepMultiCasterAsDefault_.load() && !virtualSinkDefault_.load();
            }
        }
        if (doReassert) {
            MakeVirtualSinkDefault();
        }

        if (now >= nextDiag) {
            nextDiag = now + std::chrono::seconds(1);
            {
                std::lock_guard<std::mutex> slk(stateMutex_);
                for (auto& [id, p] : pipelines_) {
                    p->CheckStall();
                }
            }
            if (diagnosticsCb_) {
                diagnosticsCb_(GetDiagnosticsSnapshot());
            }
            {
                std::lock_guard<std::mutex> slk(settingsMutex_);
                if (settingsDirty_) {
                    SettingsStorage::SaveImmediate(settings_);
                    settingsDirty_ = false;
                }
            }
        }
    }
}

void PulseAudioEngine::FlushSavedSettingsLocked() {
    settingsDirty_ = true;
}

void PulseAudioEngine::SetMasterVolume(float vol) {
    float c = std::clamp(vol, 0.0f, 1.0f);
    masterVolume_.store(c);
    std::lock_guard<std::mutex> lk(settingsMutex_);
    settings_.masterVolume = c;
    FlushSavedSettingsLocked();
}

void PulseAudioEngine::SetMasterMuted(bool muted) {
    masterMuted_.store(muted);
    std::lock_guard<std::mutex> lk(settingsMutex_);
    settings_.masterMuted = muted;
    FlushSavedSettingsLocked();
}

void PulseAudioEngine::SetProfile(BufferProfile p) {
    if (profile_.exchange(p) != p) {
        {
            std::lock_guard<std::mutex> lk(stateMutex_);
            for (auto& [id, pl] : pipelines_) {
                if (p == BufferProfile::LowLatencyWiredOnly && pl->GetInfoSnapshot().isBluetooth) {
                    pl->SetEnabled(false);
                }
                pl->ReconfigureProfile(p);
            }
        }
        std::lock_guard<std::mutex> lk(settingsMutex_);
        settings_.profile = p;
        FlushSavedSettingsLocked();
    }
}

void PulseAudioEngine::SetAutoAddNewDevices(bool v) {
    autoAddNewDevices_.store(v);
    std::lock_guard<std::mutex> lk(settingsMutex_);
    settings_.autoAddNewDevices = v;
    FlushSavedSettingsLocked();
}

void PulseAudioEngine::SetKeepMultiCasterAsDefault(bool v) {
    keepMultiCasterAsDefault_.store(v);
    std::lock_guard<std::mutex> lk(settingsMutex_);
    settings_.keepMultiCasterAsDefault = v;
    FlushSavedSettingsLocked();
}

void PulseAudioEngine::SetRestorePreviousOutputOnExit(bool v) {
    restorePreviousOutputOnExit_.store(v);
    std::lock_guard<std::mutex> lk(settingsMutex_);
    settings_.restorePreviousOutputOnExit = v;
    FlushSavedSettingsLocked();
}

std::string PulseAudioEngine::LastError() const {
    std::lock_guard<std::mutex> lk(stateMutex_);
    return lastError_;
}

std::string PulseAudioEngine::ManualOverrideNotice() const {
    std::lock_guard<std::mutex> lk(stateMutex_);
    return manualOverrideNotice_;
}

std::string PulseAudioEngine::CurrentDefaultSinkName() const {
    std::lock_guard<std::mutex> lk(stateMutex_);
    return currentDefaultSink_;
}

std::vector<DeviceOutputInfo> PulseAudioEngine::GetDevices() const {
    std::vector<DeviceOutputInfo> out;
    std::lock_guard<std::mutex> lk(stateMutex_);
    out.reserve(pipelines_.size());
    for (const auto& [id, p] : pipelines_) {
        auto info = p->GetInfoSnapshot();
        if (info.state != DeviceStreamingState::Disconnected) out.push_back(info);
    }
    std::sort(out.begin(), out.end(), [](const auto& a, const auto& b) {
        return a.name < b.name;
    });
    return out;
}

DiagnosticsSnapshot PulseAudioEngine::GetDiagnosticsSnapshot() const {
    DiagnosticsSnapshot snap;
    snap.captureRms = currentCaptureRms_.load(std::memory_order_relaxed);
    snap.chunksPerSecond = const_cast<PulseAudioEngine*>(this)->captureChunksCounter_.exchange(0, std::memory_order_relaxed);
    std::lock_guard<std::mutex> lk(stateMutex_);
    for (const auto& [id, p] : pipelines_) {
        snap.devices[id] = p->GetDiagnostics();
    }
    return snap;
}

void PulseAudioEngine::SetDeviceEnabled(const std::string& deviceId, bool enabled) {
    std::lock_guard<std::mutex> lk(stateMutex_);
    auto it = pipelines_.find(deviceId);
    if (it != pipelines_.end()) {
        it->second->SetEnabled(enabled);
        std::lock_guard<std::mutex> slk(settingsMutex_);
        settings_.devices[deviceId].enabled = enabled;
        FlushSavedSettingsLocked();
    }
}

void PulseAudioEngine::SetDeviceVolume(const std::string& deviceId, float volume) {
    float c = std::clamp(volume, 0.0f, 1.0f);
    std::lock_guard<std::mutex> lk(stateMutex_);
    auto it = pipelines_.find(deviceId);
    if (it != pipelines_.end()) {
        it->second->SetVolume(c);
        std::lock_guard<std::mutex> slk(settingsMutex_);
        settings_.devices[deviceId].volume = c;
        FlushSavedSettingsLocked();
    }
}

void PulseAudioEngine::SetDeviceMuted(const std::string& deviceId, bool muted) {
    std::lock_guard<std::mutex> lk(stateMutex_);
    auto it = pipelines_.find(deviceId);
    if (it != pipelines_.end()) {
        it->second->SetMuted(muted);
        std::lock_guard<std::mutex> slk(settingsMutex_);
        settings_.devices[deviceId].muted = muted;
        FlushSavedSettingsLocked();
    }
}

void PulseAudioEngine::SetDeviceDelay(const std::string& deviceId, double delayMs) {
    double c = std::clamp(delayMs, 0.0, 500.0);
    std::lock_guard<std::mutex> lk(stateMutex_);
    auto it = pipelines_.find(deviceId);
    if (it != pipelines_.end()) {
        it->second->SetDelay(c);
        std::lock_guard<std::mutex> slk(settingsMutex_);
        settings_.devices[deviceId].delayMs = c;
        FlushSavedSettingsLocked();
    }
}

void PulseAudioEngine::ResetDevice(const std::string& deviceId) {
    std::lock_guard<std::mutex> lk(stateMutex_);
    auto it = pipelines_.find(deviceId);
    if (it != pipelines_.end()) {
        it->second->SetVolume(1.0f);
        it->second->SetMuted(false);
        it->second->SetDelay(0.0);
        it->second->ReconfigureProfile(profile_.load());
        std::lock_guard<std::mutex> slk(settingsMutex_);
        auto& entry = settings_.devices[deviceId];
        entry.volume = 1.0f;
        entry.muted = false;
        entry.delayMs = 0.0;
        FlushSavedSettingsLocked();
    }
}

bool PulseAudioEngine::CheckVirtualSinkCli() {
    PulseAudioEngine eng;
    bool ok = eng.Start();
    if (!ok) return false;
    bool found = eng.IsVirtualSinkFound();
    eng.Stop(false);
    return found;
}

int PulseAudioEngine::InstallVirtualSinkCli() {
    PulseAudioEngine eng;
    if (!eng.Start()) return 2;
    bool ok = eng.SetupVirtualSinkAndDefault();
    // --install-driver leaves the sink present until the audio session ends.
    if (ok) {
        std::lock_guard<std::recursive_mutex> lock(eng.connectionMutex_);
        eng.loadedModuleIdx_ = PA_INVALID_INDEX;
    }
    eng.Stop(false);
    return ok ? 0 : 2;
}

bool PulseAudioEngine::RestoreDefaultCli() {
    PulseAudioEngine eng;
    if (!eng.Start()) return false;
    bool ok = eng.RestorePreviousDefaultSink();
    eng.Stop(false);
    return ok;
}

} // namespace multiaudio
