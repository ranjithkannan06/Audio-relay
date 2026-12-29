#pragma once

#include "core/Types.hpp"
#include <atomic>
#include <condition_variable>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

struct pa_threaded_mainloop;
struct pa_context;
struct pa_stream;
struct pa_sink_info;
struct pa_server_info;

namespace multiaudio {

class OutputSinkPipeline;

class PulseAudioEngine {
public:
    using BoolCallback = std::function<void(bool)>;
    using DiagnosticsCallback = std::function<void(const DiagnosticsSnapshot&)>;
    using VoidCallback = std::function<void()>;
    using MasterVolCallback = std::function<void(float, bool)>;

    PulseAudioEngine();
    ~PulseAudioEngine();

    PulseAudioEngine(const PulseAudioEngine&) = delete;
    PulseAudioEngine& operator=(const PulseAudioEngine&) = delete;

    bool Start();
    void Stop(bool allowRestore = true);

    bool IsDaemonConnected() const { return daemonConnected_.load(); }
    bool IsVirtualSinkFound() const { return virtualSinkFound_.load(); }
    bool IsVirtualSinkDefault() const { return virtualSinkDefault_.load(); }
    bool IsRoutingActive() const { return started_.load() && virtualSinkFound_.load() && virtualSinkDefault_.load(); }
    std::string LastError() const;

    float MasterVolume() const { return masterVolume_.load(); }
    void SetMasterVolume(float vol);

    bool MasterMuted() const { return masterMuted_.load(); }
    void SetMasterMuted(bool muted);

    BufferProfile Profile() const { return profile_.load(); }
    void SetProfile(BufferProfile p);

    bool AutoAddNewDevices() const { return autoAddNewDevices_.load(); }
    void SetAutoAddNewDevices(bool v);

    bool KeepMultiCasterAsDefault() const { return keepMultiCasterAsDefault_.load(); }
    void SetKeepMultiCasterAsDefault(bool v);

    bool RestorePreviousOutputOnExit() const { return restorePreviousOutputOnExit_.load(); }
    void SetRestorePreviousOutputOnExit(bool v);

    std::string ManualOverrideNotice() const;
    std::string CurrentDefaultSinkName() const;

    std::vector<DeviceOutputInfo> GetDevices() const;
    DiagnosticsSnapshot GetDiagnosticsSnapshot() const;

    void SetDeviceEnabled(const std::string& deviceId, bool enabled);
    void SetDeviceVolume(const std::string& deviceId, float volume);
    void SetDeviceMuted(const std::string& deviceId, bool muted);
    void SetDeviceDelay(const std::string& deviceId, double delayMs);
    void ResetDevice(const std::string& deviceId);

    void RefreshDevices();
    bool SetupVirtualSinkAndDefault();
    bool MakeVirtualSinkDefault();
    bool RestorePreviousDefaultSink();

    // Callbacks (invoked from worker thread — marshal to GUI thread cleanly)
    void SetDefaultChangedCallback(BoolCallback cb) { defaultChangedCb_ = std::move(cb); }
    void SetDevicesChangedCallback(VoidCallback cb) { devicesChangedCb_ = std::move(cb); }
    void SetMasterVolumeChangedCallback(MasterVolCallback cb) { masterVolChangedCb_ = std::move(cb); }
    void SetDiagnosticsCallback(DiagnosticsCallback cb) { diagnosticsCb_ = std::move(cb); }

    // CLI helpers without launching full GUI
    static bool CheckVirtualSinkCli();
    static int InstallVirtualSinkCli();
    static bool RestoreDefaultCli();

    // PulseAudio C callbacks
    void HandleContextState();
    void HandleSubscribeEvent(int eventFacilityAndType, uint32_t idx);
    void HandleServerInfo(const pa_server_info* info);
    void HandleSinkInfo(const pa_sink_info* info, int eol);
    void HandleModuleLoaded(uint32_t idx);
    void HandleCaptureData(pa_stream* stream);

private:
    void MonitorLoop();
    void ConnectPulseContext();
    void DisconnectPulseContext();
    void StartCaptureLocked();
    void StopCaptureLocked();
    void ApplySavedSettingsLocked();
    void RequestDebouncedRefresh();
    void FlushSavedSettingsLocked();

    std::recursive_mutex connectionMutex_;
    mutable std::mutex stateMutex_;
    mutable std::mutex settingsMutex_;

    pa_threaded_mainloop* mainloop_ = nullptr;
    pa_context* context_ = nullptr;
    pa_stream* captureStream_ = nullptr;
    uint32_t loadedModuleIdx_ = 0xFFFFFFFFu;

    std::atomic<bool> started_{false};
    std::atomic<bool> stopRequested_{false};
    std::atomic<bool> daemonConnected_{false};
    std::atomic<bool> virtualSinkFound_{false};
    std::atomic<bool> virtualSinkDefault_{false};

    std::atomic<float> masterVolume_{0.80f};
    std::atomic<bool> masterMuted_{false};
    std::atomic<BufferProfile> profile_{BufferProfile::Balanced};
    std::atomic<bool> autoAddNewDevices_{true};
    std::atomic<bool> keepMultiCasterAsDefault_{true};
    std::atomic<bool> restorePreviousOutputOnExit_{true};

    std::atomic<float> currentCaptureRms_{0.0f};
    std::atomic<int> captureChunksCounter_{0};
    float lastVirtSinkVol_ = -1.0f;
    bool lastVirtSinkMuted_ = false;

    std::string lastError_;
    std::string currentDefaultSink_;
    std::string manualOverrideNotice_;
    AppSettings settings_;
    bool settingsDirty_ = false;

    std::vector<std::chrono::steady_clock::time_point> manualSwitchTimes_;
    bool reassertPending_ = false;
    std::chrono::steady_clock::time_point reassertDeadline_;

    bool refreshPending_ = false;
    std::chrono::steady_clock::time_point refreshDeadline_;

    std::unordered_map<std::string, std::shared_ptr<OutputSinkPipeline>> pipelines_;

    // Temporary sink enumeration staging inside mainloop callback
    struct EnumSinkEntry {
        std::string name;
        std::string description;
        int sampleRate = 48000;
        int channels = 2;
        float currentVolume = 0.5f;
        bool muted = false;
        bool suspended = false;
        double monitorLatencyMs = 20.0;
    };
    std::vector<EnumSinkEntry> stagingSinks_;

    std::thread monitorThread_;
    std::mutex cvMutex_;
    std::condition_variable cv_;
    std::mutex ctxWaitMutex_;
    std::condition_variable ctxWaitCv_;
    std::atomic<int> rawContextState_{0};

    BoolCallback defaultChangedCb_;
    VoidCallback devicesChangedCb_;
    MasterVolCallback masterVolChangedCb_;
    DiagnosticsCallback diagnosticsCb_;
};

} // namespace multiaudio
