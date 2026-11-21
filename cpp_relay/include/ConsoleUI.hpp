#pragma once

#include <string>
#include <vector>
#include "AudioCapture.hpp"
#include "NetworkServer.hpp"
#include "UdpRelay.hpp"

namespace Relay {

class ConsoleUI {
public:
    static void printBanner(const std::vector<std::string>& local_ips, uint16_t http_port, uint16_t udp_port,
                            const std::string& active_device);

    static void printStatus(const WasapiAudioCapture& audio_capture, 
                            const NetworkServer& net_server, 
                            const UdpAudioRelay& udp_relay);

    static void printDevices(const WasapiAudioCapture& audio_capture,
                             const NetworkServer& net_server,
                             const UdpAudioRelay& udp_relay);

    static void interactiveSwitchDevice(WasapiAudioCapture& audio_capture);

    static void printLiveVuMeter(float peak_level, const std::string& device_name);
};

} // namespace Relay
