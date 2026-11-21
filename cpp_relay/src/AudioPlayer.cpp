#include "AudioPlayer.hpp"
#include "RingBuffer.hpp"
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <avrt.h>
#include <fstream>
#include <iostream>
#include <chrono>
#include <cstring>
#include <algorithm>

namespace Relay {

#pragma pack(push, 1)
struct RiffHeader {
    char chunk_id[4];     // "RIFF"
    uint32_t chunk_size;
    char format[4];       // "WAVE"
};

struct ChunkHeader {
    char id[4];
    uint32_t size;
};

struct FmtChunk {
    uint16_t audio_format;
    uint16_t num_channels;
    uint32_t sample_rate;
    uint32_t byte_rate;
    uint16_t block_align;
    uint16_t bits_per_sample;
};
#pragma pack(pop)

class WasapiAudioPlayer::DirectStreamImpl {
public:
    LockFreeAudioRingBuffer ring_buffer{1024 * 512};
    std::atomic<bool> running{false};
    uint32_t sample_rate{48000};
    uint16_t channels{2};
};

WasapiAudioPlayer::WasapiAudioPlayer()
    : direct_impl_(std::make_unique<DirectStreamImpl>()) {
}

WasapiAudioPlayer::~WasapiAudioPlayer() {
    stop();
    stopDirectStreamPlayback();
}

bool WasapiAudioPlayer::loadWavFile(const std::string& filepath, WavAudioData& out_data) {
    std::ifstream file(filepath, std::ios::binary);
    if (!file.is_open()) {
        std::cerr << "[WAV Error] Failed to open audio file: " << filepath << "\n";
        return false;
    }

    RiffHeader riff;
    file.read(reinterpret_cast<char*>(&riff), sizeof(riff));
    if (std::memcmp(riff.chunk_id, "RIFF", 4) != 0 || std::memcmp(riff.format, "WAVE", 4) != 0) {
        std::cerr << "[WAV Error] Invalid RIFF WAVE header in " << filepath << "\n";
        return false;
    }

    bool found_fmt = false;
    bool found_data = false;
    FmtChunk fmt{};

    while (file.good() && (!found_fmt || !found_data)) {
        ChunkHeader chunk;
        file.read(reinterpret_cast<char*>(&chunk), sizeof(chunk));
        if (file.gcount() < (std::streamsize)sizeof(chunk)) break;

        if (std::memcmp(chunk.id, "fmt ", 4) == 0) {
            file.read(reinterpret_cast<char*>(&fmt), (std::min)((uint32_t)sizeof(fmt), chunk.size));
            if (chunk.size > sizeof(fmt)) {
                file.seekg(chunk.size - sizeof(fmt), std::ios::cur);
            }
            found_fmt = true;
        } else if (std::memcmp(chunk.id, "data", 4) == 0) {
            out_data.pcm_bytes.resize(chunk.size);
            file.read(reinterpret_cast<char*>(out_data.pcm_bytes.data()), chunk.size);
            found_data = true;
            break;
        } else {
            // Skip unknown chunk
            file.seekg(chunk.size, std::ios::cur);
        }
    }

    if (!found_fmt || !found_data) {
        std::cerr << "[WAV Error] Incomplete WAV file chunks: " << filepath << "\n";
        return false;
    }

    out_data.sample_rate = fmt.sample_rate;
    out_data.channels = fmt.num_channels;
    out_data.bits_per_sample = fmt.bits_per_sample;

    size_t bytes_per_sec = fmt.sample_rate * fmt.num_channels * (fmt.bits_per_sample / 8);
    out_data.duration_seconds = bytes_per_sec > 0 ? (double)out_data.pcm_bytes.size() / bytes_per_sec : 0.0;

    return true;
}

bool WasapiAudioPlayer::playFile(const std::string& filepath, uint64_t scheduled_start_ms, double offset_seconds) {
    stop();

    WavAudioData audio_data;
    if (!loadWavFile(filepath, audio_data)) {
        return false;
    }

    current_file_ = filepath;
    is_playing_.store(true);
    playback_thread_ = std::thread(&WasapiAudioPlayer::playbackWorker, this, 
                                   std::move(audio_data), scheduled_start_ms, offset_seconds);
    return true;
}

void WasapiAudioPlayer::stop() {
    if (is_playing_.load()) {
        is_playing_.store(false);
        if (playback_thread_.joinable()) {
            playback_thread_.join();
        }
    }
    current_position_.store(0.0);
}

double WasapiAudioPlayer::getCurrentPosition() const {
    return current_position_.load(std::memory_order_relaxed);
}

void WasapiAudioPlayer::playbackWorker(WavAudioData audio_data, uint64_t scheduled_start_ms, double offset_seconds) {
    // 1. High-precision scheduled future playback start
    if (scheduled_start_ms > 0) {
        auto now_ms = static_cast<uint64_t>(
            std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::system_clock::now().time_since_epoch()).count());

        if (scheduled_start_ms > now_ms) {
            uint64_t delay_ms = scheduled_start_ms - now_ms;
            std::this_thread::sleep_for(std::chrono::milliseconds(delay_ms));
        }
    }

    CoInitializeEx(nullptr, COINIT_MULTITHREADED);

    DWORD taskIndex = 0;
    HANDLE hAvrt = AvSetMmThreadCharacteristicsW(L"Pro Audio", &taskIndex);

    IMMDeviceEnumerator* pEnum = nullptr;
    if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                                __uuidof(IMMDeviceEnumerator), (void**)&pEnum))) {
        CoUninitialize();
        is_playing_.store(false);
        return;
    }

    IMMDevice* pDev = nullptr;
    if (FAILED(pEnum->GetDefaultAudioEndpoint(eRender, eConsole, &pDev))) {
        pEnum->Release();
        CoUninitialize();
        is_playing_.store(false);
        return;
    }

    IAudioClient* pAudioClient = nullptr;
    if (FAILED(pDev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, (void**)&pAudioClient))) {
        pDev->Release();
        pEnum->Release();
        CoUninitialize();
        is_playing_.store(false);
        return;
    }

    WAVEFORMATEX wfx{};
    wfx.wFormatTag = WAVE_FORMAT_PCM;
    wfx.nChannels = audio_data.channels;
    wfx.nSamplesPerSec = audio_data.sample_rate;
    wfx.wBitsPerSample = 16;
    wfx.nBlockAlign = wfx.nChannels * (wfx.wBitsPerSample / 8);
    wfx.nAvgBytesPerSec = wfx.nSamplesPerSec * wfx.nBlockAlign;

    REFERENCE_TIME hnsBuffer = 200000; // 20ms buffer
    WAVEFORMATEX* pClosest = nullptr;
    HRESULT hr = pAudioClient->IsFormatSupported(AUDCLNT_SHAREMODE_SHARED, &wfx, &pClosest);
    WAVEFORMATEX* pFormatToUse = (hr == S_OK) ? &wfx : pClosest;

    if (!pFormatToUse) {
        pAudioClient->GetMixFormat(&pFormatToUse);
    }

    hr = pAudioClient->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, hnsBuffer, 0, pFormatToUse, nullptr);
    if (FAILED(hr)) {
        if (pClosest && pClosest != &wfx) CoTaskMemFree(pClosest);
        pAudioClient->Release();
        pDev->Release();
        pEnum->Release();
        CoUninitialize();
        is_playing_.store(false);
        return;
    }

    IAudioRenderClient* pRender = nullptr;
    pAudioClient->GetService(__uuidof(IAudioRenderClient), (void**)&pRender);

    UINT32 buffer_frame_count = 0;
    pAudioClient->GetBufferSize(&buffer_frame_count);

    pAudioClient->Start();

    const size_t bytes_per_frame = wfx.nBlockAlign;
    size_t byte_offset = static_cast<size_t>(offset_seconds * wfx.nSamplesPerSec * bytes_per_frame);
    byte_offset = (std::min)(byte_offset, audio_data.pcm_bytes.size());

    while (is_playing_.load(std::memory_order_relaxed) && byte_offset < audio_data.pcm_bytes.size()) {
        UINT32 padding = 0;
        pAudioClient->GetCurrentPadding(&padding);

        UINT32 frames_available = buffer_frame_count - padding;
        if (frames_available > 0) {
            size_t bytes_remaining = audio_data.pcm_bytes.size() - byte_offset;
            size_t frames_to_write = (std::min)((size_t)frames_available, bytes_remaining / bytes_per_frame);

            if (frames_to_write > 0) {
                BYTE* pData = nullptr;
                if (SUCCEEDED(pRender->GetBuffer((UINT32)frames_to_write, &pData)) && pData) {
                    size_t bytes_to_copy = frames_to_write * bytes_per_frame;
                    std::memcpy(pData, &audio_data.pcm_bytes[byte_offset], bytes_to_copy);
                    pRender->ReleaseBuffer((UINT32)frames_to_write, 0);

                    byte_offset += bytes_to_copy;
                    current_position_.store((double)byte_offset / (double)(wfx.nSamplesPerSec * bytes_per_frame));
                }
            } else {
                break; // Finished
            }
        }
        Sleep(5);
    }

    pAudioClient->Stop();
    pRender->Release();
    if (pClosest && pClosest != &wfx) CoTaskMemFree(pClosest);
    pAudioClient->Release();
    pDev->Release();
    pEnum->Release();

    if (hAvrt) AvRevertMmThreadCharacteristics(hAvrt);
    CoUninitialize();

    is_playing_.store(false);
}

// ----------------------------------------------------------------------
// Direct Stream Playback (Used by C++ Receiver Client)
// ----------------------------------------------------------------------
bool WasapiAudioPlayer::startDirectStreamPlayback(uint32_t sample_rate, uint16_t channels) {
    stopDirectStreamPlayback();

    direct_impl_->sample_rate = sample_rate;
    direct_impl_->channels = channels;
    direct_impl_->running.store(true);
    direct_impl_->ring_buffer.clear();

    direct_render_thread_ = std::thread([this]() {
        CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        DWORD taskIndex = 0;
        HANDLE hAvrt = AvSetMmThreadCharacteristicsW(L"Pro Audio", &taskIndex);

        IMMDeviceEnumerator* pEnum = nullptr;
        CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                         __uuidof(IMMDeviceEnumerator), (void**)&pEnum);
        if (!pEnum) {
            CoUninitialize();
            return;
        }

        IMMDevice* pDev = nullptr;
        pEnum->GetDefaultAudioEndpoint(eRender, eConsole, &pDev);
        if (!pDev) {
            pEnum->Release();
            CoUninitialize();
            return;
        }

        IAudioClient* pAudioClient = nullptr;
        pDev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, (void**)&pAudioClient);
        if (!pAudioClient) {
            pDev->Release();
            pEnum->Release();
            CoUninitialize();
            return;
        }

        WAVEFORMATEX wfx{};
        wfx.wFormatTag = WAVE_FORMAT_PCM;
        wfx.nChannels = direct_impl_->channels;
        wfx.nSamplesPerSec = direct_impl_->sample_rate;
        wfx.wBitsPerSample = 16;
        wfx.nBlockAlign = wfx.nChannels * (wfx.wBitsPerSample / 8);
        wfx.nAvgBytesPerSec = wfx.nSamplesPerSec * wfx.nBlockAlign;

        REFERENCE_TIME hnsBuffer = 100000; // 10ms render buffer for minimal latency
        HRESULT hr = pAudioClient->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, hnsBuffer, 0, &wfx, nullptr);
        if (FAILED(hr)) {
            // Fallback to mix format if strict format rejected
            WAVEFORMATEX* pMix = nullptr;
            pAudioClient->GetMixFormat(&pMix);
            hr = pAudioClient->Initialize(AUDCLNT_SHAREMODE_SHARED, 0, hnsBuffer, 0, pMix, nullptr);
            CoTaskMemFree(pMix);
        }

        IAudioRenderClient* pRender = nullptr;
        pAudioClient->GetService(__uuidof(IAudioRenderClient), (void**)&pRender);

        UINT32 buffer_frames = 0;
        pAudioClient->GetBufferSize(&buffer_frames);
        pAudioClient->Start();

        const size_t bytes_per_frame = wfx.nBlockAlign;

        while (direct_impl_->running.load(std::memory_order_relaxed)) {
            UINT32 padding = 0;
            pAudioClient->GetCurrentPadding(&padding);
            UINT32 frames_needed = buffer_frames - padding;

            if (frames_needed > 0) {
                BYTE* pData = nullptr;
                if (SUCCEEDED(pRender->GetBuffer(frames_needed, &pData)) && pData) {
                    size_t bytes_to_fetch = frames_needed * bytes_per_frame;
                    size_t bytes_read = direct_impl_->ring_buffer.read(pData, bytes_to_fetch);

                    // If underflow, fill remaining with silence
                    if (bytes_read < bytes_to_fetch) {
                        std::memset(pData + bytes_read, 0, bytes_to_fetch - bytes_read);
                    }

                    pRender->ReleaseBuffer(frames_needed, 0);
                }
            }
            Sleep(3);
        }

        pAudioClient->Stop();
        pRender->Release();
        pAudioClient->Release();
        pDev->Release();
        pEnum->Release();

        if (hAvrt) AvRevertMmThreadCharacteristics(hAvrt);
        CoUninitialize();
    });

    return true;
}

void WasapiAudioPlayer::writePcmStream(const uint8_t* pcm_data, size_t bytes) {
    if (direct_impl_ && direct_impl_->running.load()) {
        direct_impl_->ring_buffer.write(pcm_data, bytes, /*drop_oldest=*/true);
    }
}

void WasapiAudioPlayer::stopDirectStreamPlayback() {
    if (direct_impl_ && direct_impl_->running.load()) {
        direct_impl_->running.store(false);
        if (direct_render_thread_.joinable()) {
            direct_render_thread_.join();
        }
    }
}

} // namespace Relay
