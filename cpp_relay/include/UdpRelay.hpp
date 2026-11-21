#pragma once

#include <winsock2.h>
#include <ws2tcpip.h>
#include <vector>
#include <string>
#include <atomic>
#include <thread>
#include <mutex>
#include <functional>
#include <unordered_map>
#include "AudioProtocol.hpp"

namespace Relay {

struct UdpClientEndpoint {
    sockaddr_in addr;
    uint64_t last_seen_ms;
    std::string ip_str;
    uint16_t port;
};

class UdpAudioRelay {
public:
    UdpAudioRelay();
    ~UdpAudioRelay();

    // Prevent copies
    UdpAudioRelay(const UdpAudioRelay&) = delete;
    UdpAudioRelay& operator=(const UdpAudioRelay&) = delete;

    // Start UDP server on specified port (e.g. 5001)
    bool start(uint16_t port = UDP_DEFAULT_PORT);
    void stop();

    // Broadcast audio chunk to all connected UDP clients
    void broadcastAudioChunk(const uint8_t* pcm_data, size_t bytes, uint32_t sample_rate, uint16_t channels);

    size_t getClientCount() const;
    uint16_t getPort() const { return port_; }

private:
    void listenerWorker();

    std::atomic<bool> is_running_{false};
    uint16_t port_{UDP_DEFAULT_PORT};
    SOCKET sock_{INVALID_SOCKET};
    std::thread listener_thread_;

    mutable std::mutex clients_lock_;
    std::vector<UdpClientEndpoint> clients_;

    std::atomic<uint32_t> sequence_{0};
};

// Standalone UDP receiver for the client application
class UdpAudioReceiver {
public:
    using PacketCallback = std::function<void(const AudioPacketHeader& header, const uint8_t* data, size_t size)>;

    UdpAudioReceiver();
    ~UdpAudioReceiver();

    bool connect(const std::string& host_ip, uint16_t port = UDP_DEFAULT_PORT, PacketCallback callback = nullptr);
    void disconnect();

    bool isConnected() const { return is_connected_.load(); }
    uint64_t getMeasuredLatencyUs() const { return latency_us_.load(); }

private:
    void receiverWorker(std::string host_ip, uint16_t port);

    std::atomic<bool> is_connected_{false};
    SOCKET sock_{INVALID_SOCKET};
    std::thread worker_thread_;
    PacketCallback callback_{nullptr};
    std::atomic<uint64_t> latency_us_{0};
};

} // namespace Relay
