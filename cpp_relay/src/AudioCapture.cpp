#include "AudioCapture.hpp"
#include <initguid.h>
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <avrt.h>
#include <functiondiscoverykeys_devpkey.h>
#include <iostream>
#include <cmath>
#include <vector>
#include <algorithm>

namespace Relay {

// Explicit GUID definition for MinGW-w64 link compatibility
static const GUID KSDATAFORMAT_SUBTYPE_IEEE_FLOAT_GUID = 
    { 0x00000003, 0x0000, 0x0010, { 0x80, 0x00, 0x00, 0xaa, 0x00, 0x38, 0x9b, 0x71 } };

static std::string wideToUtf8(const std::wstring& wstr) {
    if (wstr.empty()) return {};
    int size = WideCharToMultiByte(CP_UTF8, 0, wstr.data(), (int)wstr.size(), nullptr, 0, nullptr, nullptr);
    std::string result(size, 0);
    WideCharToMultiByte(CP_UTF8, 0, wstr.data(), (int)wstr.size(), &result[0], size, nullptr, nullptr);
    return result;
}

static std::wstring utf8ToWide(const std::string& str) {
    if (str.empty()) return {};
    int size = MultiByteToWideChar(CP_UTF8, 0, str.data(), (int)str.size(), nullptr, 0);
    std::wstring result(size, 0);
    MultiByteToWideChar(CP_UTF8, 0, str.data(), (int)str.size(), &result[0], size);
    return result;
}

WasapiAudioCapture::WasapiAudioCapture() {
    // Initializer
}

WasapiAudioCapture::~WasapiAudioCapture() {
    stop();
}

std::vector<AudioDeviceInfo> WasapiAudioCapture::enumerateDevices() {
    std::vector<AudioDeviceInfo> devices;
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);

    IMMDeviceEnumerator* pEnum = nullptr;
    HRESULT hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, 
                                  __uuidof(IMMDeviceEnumerator), (void**)&pEnum);
    if (FAILED(hr) || !pEnum) {
        CoUninitialize();
        return devices;
    }

    std::wstring default_id;
    IMMDevice* pDefaultDev = nullptr;
    if (SUCCEEDED(pEnum->GetDefaultAudioEndpoint(eRender, eConsole, &pDefaultDev))) {
        LPWSTR pStrId = nullptr;
        if (SUCCEEDED(pDefaultDev->GetId(&pStrId))) {
            default_id = pStrId;
            CoTaskMemFree(pStrId);
        }
        pDefaultDev->Release();
    }

    IMMDeviceCollection* pCol = nullptr;
    if (SUCCEEDED(pEnum->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &pCol))) {
        UINT count = 0;
        pCol->GetCount(&count);
        for (UINT i = 0; i < count; ++i) {
            IMMDevice* pDev = nullptr;
            if (SUCCEEDED(pCol->Item(i, &pDev))) {
                AudioDeviceInfo info;
                LPWSTR pStrId = nullptr;
                if (SUCCEEDED(pDev->GetId(&pStrId))) {
                    info.id = pStrId;
                    CoTaskMemFree(pStrId);
                }

                info.is_default = (!info.id.empty() && info.id == default_id);

                IPropertyStore* pProps = nullptr;
                if (SUCCEEDED(pDev->OpenPropertyStore(STGM_READ, &pProps))) {
                    PROPVARIANT varName;
                    PropVariantInit(&varName);
                    if (SUCCEEDED(pProps->GetValue(PKEY_Device_FriendlyName, &varName))) {
                        if (varName.pwszVal) {
                            info.name = varName.pwszVal;
                            info.name_utf8 = wideToUtf8(info.name);
                        }
                        PropVariantClear(&varName);
                    }
                    pProps->Release();
                }

                // Query sample rate and channels
                IAudioClient* pClient = nullptr;
                if (SUCCEEDED(pDev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, (void**)&pClient))) {
                    WAVEFORMATEX* pwfx = nullptr;
                    if (SUCCEEDED(pClient->GetMixFormat(&pwfx)) && pwfx) {
                        info.sample_rate = pwfx->nSamplesPerSec;
                        info.channels = pwfx->nChannels;
                        CoTaskMemFree(pwfx);
                    }
                    pClient->Release();
                }

                devices.push_back(info);
                pDev->Release();
            }
        }
        pCol->Release();
    }

    pEnum->Release();
    CoUninitialize();
    return devices;
}

float WasapiAudioCapture::probeDeviceAudioPeak(IMMDevice* pDev, DWORD duration_ms) {
    if (!pDev) return 0.0f;
    IAudioClient* pClient = nullptr;
    if (FAILED(pDev->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, (void**)&pClient))) {
        return 0.0f;
    }

    WAVEFORMATEX* pwfx = nullptr;
    if (FAILED(pClient->GetMixFormat(&pwfx)) || !pwfx) {
        pClient->Release();
        return 0.0f;
    }

    REFERENCE_TIME hnsBuffer = 100000; // 10ms
    HRESULT hr = pClient->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK, hnsBuffer, 0, pwfx, nullptr);
    if (FAILED(hr)) {
        CoTaskMemFree(pwfx);
        pClient->Release();
        return 0.0f;
    }

    IAudioCaptureClient* pCapture = nullptr;
    if (FAILED(pClient->GetService(__uuidof(IAudioCaptureClient), (void**)&pCapture))) {
        CoTaskMemFree(pwfx);
        pClient->Release();
        return 0.0f;
    }

    pClient->Start();

    float peak = 0.0f;
    DWORD start_tick = GetTickCount();
    while (GetTickCount() - start_tick < duration_ms) {
        Sleep(5);
        UINT32 packet_len = 0;
        if (SUCCEEDED(pCapture->GetNextPacketSize(&packet_len)) && packet_len > 0) {
            BYTE* pData = nullptr;
            UINT32 num_frames = 0;
            DWORD flags = 0;
            if (SUCCEEDED(pCapture->GetBuffer(&pData, &num_frames, &flags, nullptr, nullptr))) {
                if (!(flags & AUDCLNT_BUFFERFLAGS_SILENT) && pData) {
                    bool is_float = (pwfx->wFormatTag == WAVE_FORMAT_IEEE_FLOAT) ||
                        (pwfx->wFormatTag == WAVE_FORMAT_EXTENSIBLE && 
                         IsEqualGUID(reinterpret_cast<WAVEFORMATEXTENSIBLE*>(pwfx)->SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT_GUID));

                    if (is_float) {
                        const float* floats = reinterpret_cast<const float*>(pData);
                        size_t total_samples = num_frames * pwfx->nChannels;
                        for (size_t s = 0; s < total_samples; ++s) {
                            float val = std::fabs(floats[s]);
                            if (val > peak) peak = val;
                        }
                    }
                }
                pCapture->ReleaseBuffer(num_frames);
            }
        }
    }

    pClient->Stop();
    pCapture->Release();
    CoTaskMemFree(pwfx);
    pClient->Release();
    return peak;
}

IMMDevice* WasapiAudioCapture::selectTargetDevice(IMMDeviceEnumerator* pEnum, const std::wstring& target_id) {
    if (!pEnum) return nullptr;

    // 1. If a specific device ID or friendly name was requested (not auto/empty)
    if (!target_id.empty() && target_id != L"auto") {
        // Direct ID lookup
        IMMDevice* pDev = nullptr;
        if (SUCCEEDED(pEnum->GetDevice(target_id.c_str(), &pDev)) && pDev) {
            return pDev;
        }

        // Match by friendly name across all active audio endpoints
        IMMDeviceCollection* pCol = nullptr;
        if (SUCCEEDED(pEnum->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &pCol)) && pCol) {
            UINT count = 0;
            pCol->GetCount(&count);
            for (UINT i = 0; i < count; ++i) {
                IMMDevice* pCandidate = nullptr;
                if (SUCCEEDED(pCol->Item(i, &pCandidate)) && pCandidate) {
                    IPropertyStore* pProps = nullptr;
                    if (SUCCEEDED(pCandidate->OpenPropertyStore(STGM_READ, &pProps)) && pProps) {
                        PROPVARIANT varName;
                        PropVariantInit(&varName);
                        if (SUCCEEDED(pProps->GetValue(PKEY_Device_FriendlyName, &varName)) && varName.pwszVal) {
                            std::wstring candidate_name = varName.pwszVal;
                            std::wstring target_lower = target_id;
                            std::wstring cand_lower = candidate_name;
                            std::transform(target_lower.begin(), target_lower.end(), target_lower.begin(), ::towlower);
                            std::transform(cand_lower.begin(), cand_lower.end(), cand_lower.begin(), ::towlower);

                            if (cand_lower == target_lower ||
                                cand_lower.find(target_lower) != std::wstring::npos ||
                                target_lower.find(cand_lower) != std::wstring::npos) {
                                PropVariantClear(&varName);
                                pProps->Release();
                                pCol->Release();
                                return pCandidate; // Exact or partial name match found!
                            }
                        }
                        PropVariantClear(&varName);
                        pProps->Release();
                    }
                    pCandidate->Release();
                }
            }
            pCol->Release();
        }
    }

    // 2. Auto mode: Probe active devices to find one with active sound (e.g. YouTube or Spotify playing)
    IMMDeviceCollection* pCol = nullptr;
    if (SUCCEEDED(pEnum->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &pCol)) && pCol) {
        UINT count = 0;
        pCol->GetCount(&count);
        for (UINT i = 0; i < count; ++i) {
            IMMDevice* pDev = nullptr;
            if (SUCCEEDED(pCol->Item(i, &pDev)) && pDev) {
                float peak = probeDeviceAudioPeak(pDev, 30);
                if (peak > 0.002f) {
                    pCol->Release();
                    return pDev; // Found endpoint currently playing active audio!
                }
                pDev->Release();
            }
        }
        pCol->Release();
    }

    // 3. Fallback: ALWAYS default to the primary Windows console audio endpoint
    // This matches what YouTube, Spotify, and games are playing through by default.
    IMMDevice* pDefault = nullptr;
    if (SUCCEEDED(pEnum->GetDefaultAudioEndpoint(eRender, eConsole, &pDefault)) && pDefault) {
        return pDefault;
    }
    return nullptr;
}

std::string WasapiAudioCapture::getActiveDeviceName() const {
    return active_device_name_;
}

std::string WasapiAudioCapture::getSelectedDevice() const {
    return selected_device_;
}

void WasapiAudioCapture::setSelectedDevice(const std::string& name_or_id) {
    std::lock_guard<std::mutex> lock(switch_lock_);
    selected_device_ = name_or_id;
    requested_device_target_ = (name_or_id == "auto") ? L"auto" : utf8ToWide(name_or_id);
    device_switch_requested_.store(true, std::memory_order_release);
}

bool WasapiAudioCapture::start(const std::wstring& device_id, AudioCallback callback) {
    if (callback) {
        callback_ = callback;
    }
    if (is_capturing_.load()) {
        return true;
    }

    is_capturing_.store(true);
    ring_buffer_.clear();

    worker_thread_ = std::thread(&WasapiAudioCapture::captureWorker, this, device_id);
    return true;
}

void WasapiAudioCapture::stop() {
    if (!is_capturing_.load()) {
        return;
    }

    is_capturing_.store(false);
    if (worker_thread_.joinable()) {
        worker_thread_.join();
    }
    peak_level_.store(0.0f);
    rms_level_.store(0.0f);
}

void WasapiAudioCapture::captureWorker(std::wstring target_device_id) {
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);

    // MMCSS Pro Audio real-time thread scheduling
    DWORD taskIndex = 0;
    HANDLE hAvrt = AvSetMmThreadCharacteristicsW(L"Pro Audio", &taskIndex);
    if (!hAvrt) {
        hAvrt = AvSetMmThreadCharacteristicsW(L"Audio", &taskIndex);
    }

    while (is_capturing_.load(std::memory_order_relaxed)) {
        {
            std::lock_guard<std::mutex> lock(switch_lock_);
            if (!requested_device_target_.empty() && (target_device_id.empty() || target_device_id == L"auto")) {
                target_device_id = requested_device_target_;
            }
        }

        IMMDeviceEnumerator* pEnum = nullptr;
        HRESULT hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                                      __uuidof(IMMDeviceEnumerator), (void**)&pEnum);
        if (FAILED(hr) || !pEnum) {
            Sleep(50);
            continue;
        }

        IMMDevice* pDevice = selectTargetDevice(pEnum, target_device_id);
        if (!pDevice) {
            std::cerr << "[WASAPI Capture Warning] No suitable audio device found, retrying in 200ms...\n";
            pEnum->Release();
            Sleep(200);
            continue;
        }

        // Extract device name
        IPropertyStore* pProps = nullptr;
        if (SUCCEEDED(pDevice->OpenPropertyStore(STGM_READ, &pProps))) {
            PROPVARIANT varName;
            PropVariantInit(&varName);
            if (SUCCEEDED(pProps->GetValue(PKEY_Device_FriendlyName, &varName))) {
                if (varName.pwszVal) {
                    active_device_name_ = wideToUtf8(varName.pwszVal);
                }
                PropVariantClear(&varName);
            }
            pProps->Release();
        }

        IAudioClient* pAudioClient = nullptr;
        hr = pDevice->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, (void**)&pAudioClient);
        if (FAILED(hr) || !pAudioClient) {
            std::cerr << "[WASAPI Capture Error] Failed to activate IAudioClient: " << hr << "\n";
            pDevice->Release();
            pEnum->Release();
            Sleep(200);
            continue;
        }

        WAVEFORMATEX* pwfx = nullptr;
        hr = pAudioClient->GetMixFormat(&pwfx);
        if (FAILED(hr) || !pwfx) {
            pAudioClient->Release();
            pDevice->Release();
            pEnum->Release();
            Sleep(200);
            continue;
        }

        sample_rate_.store(pwfx->nSamplesPerSec);
        channels_.store(pwfx->nChannels);

        // 10ms loopback buffer (100,000 100-nanosecond units) for ultra-low latency
        REFERENCE_TIME hnsBuffer = 100000;
        hr = pAudioClient->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK, hnsBuffer, 0, pwfx, nullptr);
        if (FAILED(hr)) {
            std::cerr << "[WASAPI Capture Error] IAudioClient::Initialize failed: " << hr << "\n";
            CoTaskMemFree(pwfx);
            pAudioClient->Release();
            pDevice->Release();
            pEnum->Release();
            Sleep(200);
            continue;
        }

        IAudioCaptureClient* pCapture = nullptr;
        hr = pAudioClient->GetService(__uuidof(IAudioCaptureClient), (void**)&pCapture);
        if (FAILED(hr) || !pCapture) {
            CoTaskMemFree(pwfx);
            pAudioClient->Release();
            pDevice->Release();
            pEnum->Release();
            Sleep(200);
            continue;
        }

    pAudioClient->Start();

    const bool is_float = (pwfx->wFormatTag == WAVE_FORMAT_IEEE_FLOAT) ||
        (pwfx->wFormatTag == WAVE_FORMAT_EXTENSIBLE &&
         IsEqualGUID(reinterpret_cast<WAVEFORMATEXTENSIBLE*>(pwfx)->SubFormat, KSDATAFORMAT_SUBTYPE_IEEE_FLOAT_GUID));
    const uint32_t srate = pwfx->nSamplesPerSec;
    const uint16_t ch = pwfx->nChannels;

    const size_t TARGET_CHUNK_FRAMES = 1440; // ~30ms at 48kHz for rock-solid Wi-Fi playback
    std::vector<int16_t> chunk_accumulator;
    chunk_accumulator.reserve(TARGET_CHUNK_FRAMES * 2);

    std::vector<int16_t> pcm16_conversion_buffer;
    pcm16_conversion_buffer.reserve(4096 * 2);

    int silent_loop_count = 0;
    const int max_silent_loops_before_probe = 200; // ~2 seconds of silence

    while (is_capturing_.load(std::memory_order_relaxed)) {
        // 1. Check if user requested to switch audio capture device on-the-fly
        if (device_switch_requested_.load(std::memory_order_acquire)) {
            device_switch_requested_.store(false, std::memory_order_relaxed);
            std::wstring next_target;
            {
                std::lock_guard<std::mutex> lock(switch_lock_);
                next_target = requested_device_target_;
            }
            target_device_id = next_target;
            std::cout << "[WASAPI Capture] Switching capture device to: '" << selected_device_ << "'...\n";
            break; // Break inner loop to re-open recorder with new target device
        }

        UINT32 packet_len = 0;
        hr = pCapture->GetNextPacketSize(&packet_len);

        if (FAILED(hr)) {
            Sleep(3);
            continue;
        }

        if (packet_len == 0) {
            // High-resolution sleep (3ms) to avoid CPU spin
            Sleep(3);
            silent_loop_count++;

            // Flush any partially accumulated audio
            if (!chunk_accumulator.empty()) {
                const uint8_t* raw_bytes = reinterpret_cast<const uint8_t*>(chunk_accumulator.data());
                size_t byte_count = chunk_accumulator.size() * sizeof(int16_t);
                ring_buffer_.write(raw_bytes, byte_count, /*drop_oldest=*/true);
                if (callback_) {
                    callback_(raw_bytes, byte_count, srate, 2);
                }
                chunk_accumulator.clear();
            }

            // Keepalive: If silence persists, send a tiny silent frame every ~30ms so client audio clock stays active
            if (silent_loop_count % 10 == 0) {
                std::vector<int16_t> silent_chunk(480 * 2, 0);
                const uint8_t* raw_bytes = reinterpret_cast<const uint8_t*>(silent_chunk.data());
                size_t byte_count = silent_chunk.size() * sizeof(int16_t);
                ring_buffer_.write(raw_bytes, byte_count, /*drop_oldest=*/true);
                if (callback_) {
                    callback_(raw_bytes, byte_count, srate, 2);
                }
            }

            // If in auto mode and system has been silent, probe for other active audio devices
            if (selected_device_ == "auto" && silent_loop_count >= max_silent_loops_before_probe) {
                silent_loop_count = 0;
                IMMDevice* alt_dev = selectTargetDevice(pEnum, L"auto");
                if (alt_dev) {
                    LPWSTR alt_id = nullptr;
                    LPWSTR curr_id = nullptr;
                    pDevice->GetId(&curr_id);
                    alt_dev->GetId(&alt_id);
                    if (alt_id && curr_id && wcscmp(alt_id, curr_id) != 0) {
                        std::cout << "\n[WASAPI Audio] Auto-switched to active audio source!\n";
                        CoTaskMemFree(alt_id);
                        CoTaskMemFree(curr_id);
                        alt_dev->Release();
                        break;
                    }
                    if (alt_id) CoTaskMemFree(alt_id);
                    if (curr_id) CoTaskMemFree(curr_id);
                    alt_dev->Release();
                }
            }
            continue;
        }

        silent_loop_count = 0;

        BYTE* pData = nullptr;
        UINT32 num_frames = 0;
        DWORD flags = 0;
        UINT64 dev_pos = 0;
        UINT64 qpc_pos = 0;

        hr = pCapture->GetBuffer(&pData, &num_frames, &flags, &dev_pos, &qpc_pos);
        if (FAILED(hr)) {
            Sleep(2);
            continue;
        }

        if (num_frames > 0) {
            size_t total_samples = num_frames * 2; // Target 2-channel stereo
            pcm16_conversion_buffer.resize(total_samples);

            float peak = 0.0f;
            double sum_sq = 0.0;

            if (flags & AUDCLNT_BUFFERFLAGS_SILENT) {
                std::fill(pcm16_conversion_buffer.begin(), pcm16_conversion_buffer.end(), 0);
            } else if (is_float) {
                const float* f_in = reinterpret_cast<const float*>(pData);
                for (UINT32 f = 0; f < num_frames; ++f) {
                    float left = 0.0f;
                    float right = 0.0f;

                    if (ch >= 2) {
                        left = f_in[f * ch + 0];
                        right = f_in[f * ch + 1];
                    } else if (ch == 1) {
                        left = right = f_in[f];
                    }

                    left = (std::max)(-1.0f, (std::min)(1.0f, left));
                    right = (std::max)(-1.0f, (std::min)(1.0f, right));

                    int16_t s_left = static_cast<int16_t>(left * 32767.0f);
                    int16_t s_right = static_cast<int16_t>(right * 32767.0f);

                    pcm16_conversion_buffer[f * 2 + 0] = s_left;
                    pcm16_conversion_buffer[f * 2 + 1] = s_right;

                    float abs_l = std::fabs(left);
                    float abs_r = std::fabs(right);
                    if (abs_l > peak) peak = abs_l;
                    if (abs_r > peak) peak = abs_r;
                    sum_sq += (left * left + right * right) * 0.5;
                }
            } else if (pwfx->wBitsPerSample == 16) {
                const int16_t* in16 = reinterpret_cast<const int16_t*>(pData);
                for (UINT32 f = 0; f < num_frames; ++f) {
                    int16_t left = in16[f * ch + 0];
                    int16_t right = (ch >= 2) ? in16[f * ch + 1] : left;

                    pcm16_conversion_buffer[f * 2 + 0] = left;
                    pcm16_conversion_buffer[f * 2 + 1] = right;

                    float norm_l = std::fabs(left / 32768.0f);
                    float norm_r = std::fabs(right / 32768.0f);
                    if (norm_l > peak) peak = norm_l;
                    if (norm_r > peak) peak = norm_r;
                    sum_sq += (norm_l * norm_l + norm_r * norm_r) * 0.5;
                }
            }

            // Smooth VU meter animation
            float current_peak = peak_level_.load(std::memory_order_relaxed);
            peak_level_.store((std::max)(peak, current_peak * 0.88f), std::memory_order_relaxed);

            float rms = static_cast<float>(std::sqrt(sum_sq / (double)num_frames));
            rms_level_.store(rms, std::memory_order_relaxed);

            // Accumulate frames into chunk buffer
            chunk_accumulator.insert(chunk_accumulator.end(), 
                                    pcm16_conversion_buffer.begin(), 
                                    pcm16_conversion_buffer.end());

            // When accumulated chunk reaches target size (1440 stereo frames = 30ms), broadcast it!
            if (chunk_accumulator.size() >= TARGET_CHUNK_FRAMES * 2) {
                const uint8_t* raw_bytes = reinterpret_cast<const uint8_t*>(chunk_accumulator.data());
                size_t byte_count = chunk_accumulator.size() * sizeof(int16_t);

                ring_buffer_.write(raw_bytes, byte_count, /*drop_oldest=*/true);

                if (callback_) {
                    callback_(raw_bytes, byte_count, srate, 2);
                }
                chunk_accumulator.clear();
            }
        }

        pCapture->ReleaseBuffer(num_frames);
    }

        pAudioClient->Stop();
        pCapture->Release();
        CoTaskMemFree(pwfx);
        pAudioClient->Release();
        pDevice->Release();
        pEnum->Release();
    }

    if (hAvrt) {
        AvRevertMmThreadCharacteristics(hAvrt);
    }
    CoUninitialize();
}

} // namespace Relay
