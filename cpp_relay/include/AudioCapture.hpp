#pragma once

#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <string>
#include <vector>
#include <memory>
#include <atomic>
#include <functional>
#include <thread>
#include "RingBuffer.hpp"
#include "AudioProtocol.hpp"

namespace Relay {

struct AudioDeviceInfo {
    std::wstring id;
    std::wstring name;
    std::string  name_utf8;
    bool is_default = false;
    uint32_t channels = 2;
    uint32_t sample_rate = 48000;
};

using AudioCallback = std::function<void(const uint8_t* data, size_t bytes, uint32_t sample_rate, uint16_t channels)>;

class WasapiAudioCapture {
public:
    WasapiAudioCapture();
    ~WasapiAudioCapture();

    // Prevent copies
    WasapiAudioCapture(const WasapiAudioCapture&) = delete;
    WasapiAudioCapture& operator=(const WasapiAudioCapture&) = delete;

    // Enumerate active playback output devices (which can be captured via loopback)
    static std::vector<AudioDeviceInfo> enumerateDevices();

    // Start / Stop capturing loopback audio
    bool start(const std::wstring& device_id = L"", AudioCallback callback = nullptr);
    void stop();

    bool isCapturing() const noexcept { return is_capturing_.load(std::memory_order_relaxed); }

    // Audio signal metering
    float getPeakLevel() const noexcept { return peak_level_.load(std::memory_order_relaxed); }
    float getRmsLevel()  const noexcept { return rms_level_.load(std::memory_order_relaxed); }

    std::string getActiveDeviceName() const;
    std::string getSelectedDevice() const;
    void setSelectedDevice(const std::string& name_or_id);

    uint32_t getSampleRate() const noexcept { return sample_rate_.load(std::memory_order_relaxed); }
    uint16_t getChannels()   const noexcept { return channels_.load(std::memory_order_relaxed); }

    // Lock-free ring buffer access
    LockFreeAudioRingBuffer& getRingBuffer() noexcept { return ring_buffer_; }

private:
    void captureWorker(std::wstring target_device_id);
    IMMDevice* selectTargetDevice(IMMDeviceEnumerator* pEnum, const std::wstring& target_id);
    static float probeDeviceAudioPeak(IMMDevice* pDev, DWORD duration_ms = 40);

    std::atomic<bool> is_capturing_{false};
    std::thread worker_thread_;

    std::atomic<float> peak_level_{0.0f};
    std::atomic<float> rms_level_{0.0f};

    std::atomic<uint32_t> sample_rate_{DEFAULT_SAMPLE_RATE};
    std::atomic<uint16_t> channels_{DEFAULT_CHANNELS};

    std::string active_device_name_{"Auto-Detecting"};
    std::string selected_device_{"auto"};

    std::atomic<bool> device_switch_requested_{false};
    std::wstring requested_device_target_{L"auto"};
    std::mutex switch_lock_;

    AudioCallback callback_{nullptr};
    LockFreeAudioRingBuffer ring_buffer_{1024 * 512}; // 512 KB lock-free buffer
};

} // namespace Relay
