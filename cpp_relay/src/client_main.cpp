#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <conio.h>
#include <iostream>
#include <string>
#include <chrono>
#include <thread>
#include <iomanip>
#include <atomic>
#include <cmath>
#include "UdpRelay.hpp"
#include "AudioPlayer.hpp"
#include "AudioProtocol.hpp"

using namespace Relay;

int main(int argc, char* argv[]) {
    SetConsoleOutputCP(CP_UTF8);

    std::string host_ip = "127.0.0.1";
    uint16_t port = UDP_DEFAULT_PORT;

    if (argc >= 2) {
        host_ip = argv[1];
    }
    if (argc >= 3) {
        port = static_cast<uint16_t>(std::stoi(argv[2]));
    }

    std::cout << "\n" << std::string(64, '=') << "\n";
    std::cout << "      ⚡ SyncSpeaker C++ Ultra-Low Latency Audio Receiver ⚡\n";
    std::cout << std::string(64, '=') << "\n";
    std::cout << " Connecting to host: " << host_ip << ":" << port << " via UDP...\n";

    WasapiAudioPlayer player;
    UdpAudioReceiver  receiver;

    std::atomic<uint64_t> total_packets{0};
    std::atomic<uint64_t> total_bytes{0};
    std::atomic<float> peak_level{0.0f};

    // Callback on receiving audio packet from host
    auto on_audio_packet = [&](const AudioPacketHeader& hdr, const uint8_t* pcm_data, size_t size) {
        total_packets.fetch_add(1, std::memory_order_relaxed);
        total_bytes.fetch_add(size, std::memory_order_relaxed);

        // Compute peak for visual meter
        if (size >= 2) {
            const int16_t* samples = reinterpret_cast<const int16_t*>(pcm_data);
            size_t count = size / 2;
            float local_peak = 0.0f;
            for (size_t i = 0; i < count; ++i) {
                float val = std::fabs(samples[i] / 32768.0f);
                if (val > local_peak) local_peak = val;
            }
            float curr = peak_level.load(std::memory_order_relaxed);
            peak_level.store((std::max)(local_peak, curr * 0.90f), std::memory_order_relaxed);
        }

        // Direct output to local speaker via WASAPI
        player.writePcmStream(pcm_data, size);
    };

    // Start WASAPI render output at 48kHz stereo
    player.startDirectStreamPlayback(48000, 2);

    if (!receiver.connect(host_ip, port, on_audio_packet)) {
        std::cerr << "Failed to connect to host UDP relay.\n";
        return 1;
    }

    std::cout << " [✓] Connected and listening for host audio!\n";
    std::cout << " Press 'q' to quit receiver.\n";
    std::cout << std::string(64, '=') << "\n\n";

    bool running = true;
    while (running) {
        if (_kbhit()) {
            int ch = _getch();
            if (ch == 'q' || ch == 'Q') {
                running = false;
                break;
            }
        }

        float peak = peak_level.load(std::memory_order_relaxed);
        int bars = static_cast<int>((std::min)(1.0f, peak * 2.0f) * 15.0f);
        std::string bar_filled(bars, '#');
        std::string bar_empty(15 - bars, '-');
        int pct = static_cast<int>((std::min)(100.0f, peak * 100.0f));

        uint64_t lat_us = receiver.getMeasuredLatencyUs();
        double lat_ms = static_cast<double>(lat_us) / 1000.0;

        std::cout << "\r[" << bar_filled << bar_empty << "] " 
                  << std::setw(3) << pct << "% | Latency: " 
                  << std::fixed << std::setprecision(1) << lat_ms << " ms | Pkts: "
                  << total_packets.load() << std::flush;

        std::this_thread::sleep_for(std::chrono::milliseconds(60));
    }

    std::cout << "\nStopping receiver...\n";
    receiver.disconnect();
    player.stopDirectStreamPlayback();
    return 0;
}
