#pragma once

#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <string>
#include <vector>
#include <atomic>
#include <thread>
#include <cstdint>
#include <memory>

namespace Relay {

struct WavAudioData {
    uint32_t sample_rate = 48000;
    uint16_t channels = 2;
    uint16_t bits_per_sample = 16;
    std::vector<uint8_t> pcm_bytes;
    double duration_seconds = 0.0;
};

class WasapiAudioPlayer {
public:
    WasapiAudioPlayer();
    ~WasapiAudioPlayer();

    // Prevent copies
    WasapiAudioPlayer(const WasapiAudioPlayer&) = delete;
    WasapiAudioPlayer& operator=(const WasapiAudioPlayer&) = delete;

    // Load a WAV file into memory
    static bool loadWavFile(const std::string& filepath, WavAudioData& out_data);

    // Play WAV file locally with microsecond-precision scheduled start
    bool playFile(const std::string& filepath, uint64_t scheduled_start_ms = 0, double offset_seconds = 0.0);

    // Stop playback
    void stop();

    // Stream raw incoming PCM frames directly to speakers (used by Relay Client)
    bool startDirectStreamPlayback(uint32_t sample_rate = 48000, uint16_t channels = 2);
    void writePcmStream(const uint8_t* pcm_data, size_t bytes);
    void stopDirectStreamPlayback();

    bool isPlaying() const noexcept { return is_playing_.load(std::memory_order_relaxed); }
    double getCurrentPosition() const;

private:
    void playbackWorker(WavAudioData audio_data, uint64_t scheduled_start_ms, double offset_seconds);

    std::atomic<bool> is_playing_{false};
    std::thread playback_thread_;
    std::string current_file_;
    std::atomic<double> current_position_{0.0};

    // Direct stream playback members (for receiver client)
    std::atomic<bool> direct_stream_active_{false};
    std::thread direct_render_thread_;
    class DirectStreamImpl;
    std::unique_ptr<DirectStreamImpl> direct_impl_;
};

} // namespace Relay
