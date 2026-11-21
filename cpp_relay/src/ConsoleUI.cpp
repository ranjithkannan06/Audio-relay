#include "ConsoleUI.hpp"
#include <windows.h>
#include <iostream>
#include <iomanip>
#include <cmath>
#include <sstream>

namespace Relay {

void ConsoleUI::printBanner(const std::vector<std::string>& local_ips, uint16_t http_port, uint16_t udp_port,
                            const std::string& active_device) {
    SetConsoleOutputCP(CP_UTF8);

    std::cout << "\n" << std::string(68, '=') << "\n";
    std::cout << "     🎵  SyncSpeaker (C++ Low-Latency Audio Relay Engine)  🎵\n";
    std::cout << std::string(68, '=') << "\n";
    std::cout << " [✓] High-Performance C++ Audio Server is ACTIVE & READY!\n\n";

    std::cout << " 🔴 LIVE LAPTOP AUDIO STREAM: ACTIVE\n";
    std::cout << "     Active Audio Capture Source: '" << active_device << "'\n";
    std::cout << "     Capturing Windows WASAPI system audio with MMCSS Pro Audio priority.\n";
    std::cout << "     Latency: Sub-10ms capture loop + Zero-Copy Network Broadcasting!\n\n";

    bool has_campus_ip = false;
    for (const auto& ip : local_ips) {
        if (ip.rfind("10.", 0) == 0) {
            has_campus_ip = true;
            break;
        }
    }

    if (has_campus_ip) {
        std::cout << " ⚠️  CAMPUS / COLLEGE WI-FI DETECTED:\n";
        std::cout << "     Network router may enforce AP Isolation.\n";
        std::cout << "     👉 TIP: Turn on Mobile Hotspot on phone or laptop for direct connection!\n\n";
    }

    std::cout << " 📱 CONNECT CLIENT DEVICES (Phones / Tablets / Laptops):\n";
    std::cout << "     Open any browser on the same Wi-Fi network:\n";
    for (const auto& ip : local_ips) {
        std::cout << "     👉  http://" << ip << ":" << http_port << "\n";
    }

    std::cout << "\n ⚡ LOW-LATENCY UDP STREAMING ENDPOINT:\n";
    for (const auto& ip : local_ips) {
        std::cout << "     👉  udp://" << ip << ":" << udp_port << " (For C++ Relay Client)\n";
    }

    std::cout << "\n 💻 ON THIS HOST LAPTOP:\n";
    std::cout << "     👉  http://localhost:" << http_port << "\n";
    std::cout << std::string(68, '=') << "\n";

    // Audio Devices List
    auto devices = WasapiAudioCapture::enumerateDevices();
    std::cout << " 🎛️  AVAILABLE AUDIO SOURCES (Loopback Capture):\n";
    std::cout << "     [0] ⚡ Auto-Detect active sound\n";
    for (size_t i = 0; i < devices.size(); ++i) {
        std::string def_tag = devices[i].is_default ? " [Default Speaker]" : "";
        std::cout << "     [" << (i + 1) << "] " << devices[i].name_utf8 << def_tag << "\n";
    }

    std::cout << std::string(68, '=') << "\n";
    std::cout << " ⌨️  KEYBOARD COMMANDS:\n";
    std::cout << "     [l] or [ENTER] : Toggle LIVE LAPTOP AUDIO STREAM (on/off)\n";
    std::cout << "     [a]            : Switch Host Audio Capture Device\n";
    std::cout << "     [p]            : Play synchronized sample audio file\n";
    std::cout << "     [s]            : Stop all playback and streaming\n";
    std::cout << "     [d]            : Show connected devices & live status\n";
    std::cout << "     [q]            : Shut down server cleanly\n";
    std::cout << std::string(68, '=') << "\n\n";
}

void ConsoleUI::printStatus(const WasapiAudioCapture& audio_capture, 
                            const NetworkServer& net_server, 
                            const UdpAudioRelay& udp_relay) {
    std::cout << "\n--- Server Status ---\n";
    std::cout << "Capture State     : " << (audio_capture.isCapturing() ? "🔴 ACTIVE" : "⚪ Stopped") << "\n";
    std::cout << "Active Device     : " << audio_capture.getActiveDeviceName() << "\n";
    std::cout << "Selected Device   : " << audio_capture.getSelectedDevice() << "\n";
    std::cout << "Sample Rate       : " << audio_capture.getSampleRate() << " Hz\n";
    std::cout << "Channels          : " << audio_capture.getChannels() << " (Stereo)\n";
    std::cout << "WebSocket Clients : " << net_server.getConnectedDeviceCount() << "\n";
    std::cout << "UDP Clients       : " << udp_relay.getClientCount() << "\n";
    std::cout << "---------------------\n\n";
}

void ConsoleUI::printDevices(const WasapiAudioCapture& audio_capture,
                             const NetworkServer& net_server,
                             const UdpAudioRelay& udp_relay) {
    std::cout << "\n--- Connected Clients ---\n";
    auto ws_clients = net_server.getConnectedClients();
    if (ws_clients.empty() && udp_relay.getClientCount() == 0) {
        std::cout << "  No client devices connected yet.\n";
        std::cout << "  Open the browser URL on your phone or launch relay_receiver.exe!\n";
    } else {
        int idx = 1;
        for (const auto& c : ws_clients) {
            std::cout << "  " << idx++ << ". " << c.name << " | Platform: " << c.os << " | IP: " << c.ip << "\n";
        }
        if (udp_relay.getClientCount() > 0) {
            std::cout << "  - Active UDP Stream Subscribers: " << udp_relay.getClientCount() << " client(s)\n";
        }
    }

    float peak = audio_capture.getPeakLevel();
    int bars = static_cast<int>((std::min)(1.0f, peak * 2.0f) * 15.0f);
    std::string vu_filled(bars, '#');
    std::string vu_empty(15 - bars, '-');
    int pct = static_cast<int>((std::min)(100.0f, peak * 120.0f));

    std::cout << "\nLive Stream Status : " << (audio_capture.isCapturing() ? "🔴 ACTIVE" : "⚪ Inactive") << "\n";
    std::cout << "Active Audio Source: '" << audio_capture.getActiveDeviceName() << "'\n";
    if (audio_capture.isCapturing()) {
        if (peak > 0.005f) {
            std::cout << "Live Audio Signal  : [" << vu_filled << vu_empty << "] " << pct << "% [SOUND DETECTED 🔊]\n";
        } else {
            std::cout << "Live Audio Signal  : [" << vu_filled << vu_empty << "] 0% (Silent — play YouTube/sound, or press 'a' to switch device)\n";
        }
    }
    std::cout << "-------------------------\n\n";
}

void ConsoleUI::interactiveSwitchDevice(WasapiAudioCapture& audio_capture) {
    auto devices = WasapiAudioCapture::enumerateDevices();
    std::cout << "\nSelect Host Audio Capture Source:\n";
    std::cout << "  [0] auto  : ⚡ Auto-Detect active sound automatically\n";
    for (size_t i = 0; i < devices.size(); ++i) {
        std::string def_tag = devices[i].is_default ? " [Default Speaker]" : "";
        std::cout << "  [" << (i + 1) << "] " << devices[i].name_utf8 << def_tag << "\n";
    }

    std::cout << "\nEnter source number (0 for auto): ";
    std::string choice;
    if (std::cin >> choice) {
        if (choice == "0" || choice == "auto" || choice == "a") {
            audio_capture.setSelectedDevice("auto");
            audio_capture.stop();
            audio_capture.start();
            std::cout << "✓ Set host audio source to: Auto-Detect\n\n";
        } else {
            try {
                int num = std::stoi(choice);
                if (num >= 1 && num <= static_cast<int>(devices.size())) {
                    std::string target = devices[num - 1].name_utf8;
                    audio_capture.setSelectedDevice(target);
                    audio_capture.stop();
                    audio_capture.start(devices[num - 1].id);
                    std::cout << "✓ Set host audio source to: '" << target << "'\n\n";
                } else {
                    std::cout << "Invalid choice.\n";
                }
            } catch (...) {
                std::cout << "Invalid choice.\n";
            }
        }
    }
}

void ConsoleUI::printLiveVuMeter(float peak_level, const std::string& device_name) {
    int bars = static_cast<int>((std::min)(1.0f, peak_level * 2.0f) * 20.0f);
    std::string filled(bars, '=');
    std::string empty(20 - bars, ' ');
    int pct = static_cast<int>((std::min)(100.0f, peak_level * 100.0f));

    std::cout << "\r[" << filled << empty << "] " << std::setw(3) << pct << "% | Source: " << device_name << std::flush;
}

} // namespace Relay
