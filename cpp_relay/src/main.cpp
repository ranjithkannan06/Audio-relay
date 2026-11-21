#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <conio.h>
#include <iostream>
#include <chrono>
#include <thread>
#include <atomic>
#include "AudioCapture.hpp"
#include "AudioPlayer.hpp"
#include "UdpRelay.hpp"
#include "NetworkServer.hpp"
#include "ConsoleUI.hpp"

using namespace Relay;

int main() {
    // Ensure UTF-8 console output
    SetConsoleOutputCP(CP_UTF8);

    std::cout << "Starting C++ Low-Latency Audio Relay Server...\n";

    WasapiAudioCapture audio_capture;
    WasapiAudioPlayer  audio_player;
    UdpAudioRelay      udp_relay;
    NetworkServer      network_server(audio_capture, audio_player, "web");

    // 1. Start UDP Server on port 5001 (sub-millisecond streaming)
    if (!udp_relay.start(5001)) {
        std::cerr << "[Warning] Could not start UDP relay on port 5001.\n";
    }

    // 2. Start HTTP + RFC 6455 WebSocket Server on port 5000
    if (!network_server.start(5000)) {
        std::cerr << "[Error] Could not start HTTP/WebSocket server on port 5000.\n";
        return 1;
    }

    // 3. Connect audio capture stream directly to network broadcasters
    // Audio callback is invoked from the MMCSS high-priority capture thread
    auto audio_callback = [&](const uint8_t* pcm_data, size_t bytes, uint32_t sample_rate, uint16_t channels) {
        // Fast dual-broadcast (UDP + WebSocket)
        udp_relay.broadcastAudioChunk(pcm_data, bytes, sample_rate, channels);
        network_server.broadcastAudioChunk(pcm_data, bytes);
    };

    // 4. Start live system audio capture automatically
    audio_capture.start(L"", audio_callback);

    // Sleep briefly so devices are enumerated and active name is ready
    std::this_thread::sleep_for(std::chrono::milliseconds(200));

    // 5. Print startup banner and network connection links
    auto local_ips = NetworkServer::getLocalIpv4Addresses();
    ConsoleUI::printBanner(local_ips, 5000, 5001, audio_capture.getActiveDeviceName());

    std::atomic<bool> running{true};

    // Background loop for terminal input
    while (running.load()) {
        if (_kbhit()) {
            int ch = _getch();
            if (ch == 'q' || ch == 'Q') {
                std::cout << "\n[Server] Shutting down C++ Audio Relay cleanly...\n";
                running.store(false);
                break;
            } else if (ch == 'l' || ch == 'L' || ch == '\r' || ch == '\n') {
                if (audio_capture.isCapturing()) {
                    audio_capture.stop();
                    std::cout << "\n⚪ [Live Stream] Stopped.\n";
                    network_server.broadcastJson("{\"event\":\"stream_stopped\"}");
                } else {
                    audio_player.stop();
                    audio_capture.start(L"", audio_callback);
                    std::cout << "\n🔴 [Live Stream] Started capturing from: '" << audio_capture.getActiveDeviceName() << "'\n";
                    network_server.broadcastJson("{\"event\":\"stream_started\",\"active_device\":\"" + audio_capture.getActiveDeviceName() + "\"}");
                }
            } else if (ch == 'a' || ch == 'A') {
                ConsoleUI::interactiveSwitchDevice(audio_capture);
            } else if (ch == 'p' || ch == 'P') {
                audio_capture.stop();
                uint64_t start_time = static_cast<uint64_t>(
                    std::chrono::duration_cast<std::chrono::milliseconds>(
                        std::chrono::system_clock::now().time_since_epoch()).count()) + 300;
                std::cout << "\n🎵 [Sync File Play] Playing 'web/audio/sample.wav' scheduled at +300ms across all devices...\n";
                audio_player.playFile("web/audio/sample.wav", start_time);
                network_server.broadcastJson("{\"event\":\"play\",\"file\":\"audio/sample.wav\",\"start_time\":" + std::to_string(start_time) + "}");
            } else if (ch == 's' || ch == 'S') {
                audio_capture.stop();
                audio_player.stop();
                std::cout << "\n⏹️ [Stop] Stopped all playback and live stream.\n";
                network_server.broadcastJson("{\"event\":\"stop\"}");
            } else if (ch == 'd' || ch == 'D') {
                ConsoleUI::printDevices(audio_capture, network_server, udp_relay);
            }
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }

    // Clean shutdown
    audio_capture.stop();
    audio_player.stop();
    network_server.stop();
    udp_relay.stop();

    std::cout << "[Server] Goodbye!\n";
    return 0;
}
