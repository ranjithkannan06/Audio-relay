#pragma once

#include <cstdint>
#include <string>
#include <unordered_map>

namespace multiaudio {

inline constexpr const char* VIRTUAL_SINK_NAME = "multiaudio_virtual";
inline constexpr const char* VIRTUAL_SINK_DESC = "MultiCaster";
inline constexpr const char* VIRTUAL_MONITOR_SUFFIX = ".monitor";

enum class DeviceStreamingState {
    Playing,
    Gated,
    Resetting,
    Error,
    Starved,
    Stalled,
    Disconnected
};

enum class BufferProfile {
    Low = 0,
    Balanced = 1,
    Safe = 2,
    LowLatencyWiredOnly = 3
};

inline const char* StreamingStateToString(DeviceStreamingState state, bool routingActive = true) {
    switch (state) {
        case DeviceStreamingState::Playing: return routingActive ? "Playing" : "Paused";
        case DeviceStreamingState::Gated: return "Gated";
        case DeviceStreamingState::Resetting: return "Resetting";
        case DeviceStreamingState::Error: return "Error";
        case DeviceStreamingState::Starved: return "Starved";
        case DeviceStreamingState::Stalled: return "Stalled";
        case DeviceStreamingState::Disconnected: return "Disconnected";
    }
    return "Unknown";
}

struct DeviceOutputInfo {
    std::string id; // PulseAudio sink name
    std::string name; // Human-readable description
    int sampleRate = 48000;
    int bitsPerSample = 32;
    int channels = 2;
    bool enabled = true;
    float volume = 0.30f; // 0.0 to 1.0
    bool muted = false;
    double delayMs = 0.0;
    double driverLatencyMs = 25.0;
    DeviceStreamingState state = DeviceStreamingState::Gated;
    float peakLevel = 0.0f;
    float rmsLevel = 0.0f;
    std::string lastError;
    double targetMs = 10.0;
    double queuedMs = 0.0;
    int64_t skipEvents = 0;
    double driftPpm = 0.0;
    bool isBluetooth = false;
    bool isStarved = false;
    bool isStandingQueue = false;
};

struct DeviceDiagnostics {
    float bufferFillPercent = 0.0f;
    double queuedMs = 0.0;
    int64_t underrunEvents = 0;
    int64_t underrunFrames = 0;
    int64_t overflowEvents = 0;
    int64_t overflowFrames = 0;
    int64_t skipEvents = 0;
    double driftPpm = 0.0;
    double resampleRatio = 1.0;
    double targetMs = 10.0;
    bool isStarved = false;
    bool isStandingQueue = false;
};

struct DiagnosticsSnapshot {
    float captureRms = 0.0f;
    int chunksPerSecond = 0;
    std::unordered_map<std::string, DeviceDiagnostics> devices;
};

struct SavedDeviceSettings {
    std::string deviceId;
    std::string deviceName;
    float volume = 0.35f;
    bool muted = false;
    double delayMs = 0.0;
    bool enabled = true;
};

struct AppSettings {
    float masterVolume = 0.80f;
    bool masterMuted = false;
    bool autoAddNewDevices = true;
    bool keepMultiCasterAsDefault = true;
    bool restorePreviousOutputOnExit = true;
    bool startMinimizedOnAutostart = true;
    BufferProfile profile = BufferProfile::Balanced;
    std::string previousDefaultSink;
    std::unordered_map<std::string, SavedDeviceSettings> devices;
};

} // namespace multiaudio
