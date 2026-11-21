#include "UdpRelay.hpp"
#include <iostream>
#include <chrono>
#include <cstring>

namespace Relay {

static uint64_t getCurrentTimeUs() {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count());
}

static uint64_t getCurrentTimeMs() {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count());
}

UdpAudioRelay::UdpAudioRelay() {
    WSADATA wsa;
    WSAStartup(MAKEWORD(2, 2), &wsa);
}

UdpAudioRelay::~UdpAudioRelay() {
    stop();
    WSACleanup();
}

bool UdpAudioRelay::start(uint16_t port) {
    if (is_running_.load()) return true;

    port_ = port;
    sock_ = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (sock_ == INVALID_SOCKET) {
        std::cerr << "[UDP Relay Error] Failed to create socket: " << WSAGetLastError() << "\n";
        return false;
    }

    // Set send and receive buffer sizes to 512 KB
    int buf_size = 512 * 1024;
    setsockopt(sock_, SOL_SOCKET, SO_RCVBUF, reinterpret_cast<const char*>(&buf_size), sizeof(buf_size));
    setsockopt(sock_, SOL_SOCKET, SO_SNDBUF, reinterpret_cast<const char*>(&buf_size), sizeof(buf_size));

    sockaddr_in bind_addr{};
    bind_addr.sin_family = AF_INET;
    bind_addr.sin_addr.s_addr = INADDR_ANY;
    bind_addr.sin_port = htons(port_);

    if (bind(sock_, reinterpret_cast<sockaddr*>(&bind_addr), sizeof(bind_addr)) == SOCKET_ERROR) {
        std::cerr << "[UDP Relay Error] Failed to bind to port " << port_ << ": " << WSAGetLastError() << "\n";
        closesocket(sock_);
        sock_ = INVALID_SOCKET;
        return false;
    }

    is_running_.store(true);
    listener_thread_ = std::thread(&UdpAudioRelay::listenerWorker, this);
    return true;
}

void UdpAudioRelay::stop() {
    if (!is_running_.load()) return;

    is_running_.store(false);
    if (sock_ != INVALID_SOCKET) {
        closesocket(sock_);
        sock_ = INVALID_SOCKET;
    }

    if (listener_thread_.joinable()) {
        listener_thread_.join();
    }

    std::lock_guard<std::mutex> lock(clients_lock_);
    clients_.clear();
}

size_t UdpAudioRelay::getClientCount() const {
    std::lock_guard<std::mutex> lock(clients_lock_);
    return clients_.size();
}

void UdpAudioRelay::listenerWorker() {
    std::vector<uint8_t> recv_buf(2048);

    while (is_running_.load()) {
        sockaddr_in client_addr{};
        int addr_len = sizeof(client_addr);

        int bytes = recvfrom(sock_, reinterpret_cast<char*>(recv_buf.data()), 
                             static_cast<int>(recv_buf.size()), 0,
                             reinterpret_cast<sockaddr*>(&client_addr), &addr_len);

        if (bytes <= 0) {
            if (!is_running_.load()) break;
            Sleep(2);
            continue;
        }

        if (bytes >= static_cast<int>(sizeof(ControlPacket))) {
            const auto* pkt = reinterpret_cast<const ControlPacket*>(recv_buf.data());
            if (pkt->magic == UDP_MAGIC) {
                char ip_buf[INET_ADDRSTRLEN];
                inet_ntop(AF_INET, &client_addr.sin_addr, ip_buf, sizeof(ip_buf));
                uint16_t client_port = ntohs(client_addr.sin_port);

                if (pkt->type == CTRL_HELLO || pkt->type == CTRL_HEARTBEAT) {
                    std::lock_guard<std::mutex> lock(clients_lock_);
                    bool exists = false;
                    for (auto& c : clients_) {
                        if (c.addr.sin_addr.s_addr == client_addr.sin_addr.s_addr &&
                            c.addr.sin_port == client_addr.sin_port) {
                            c.last_seen_ms = getCurrentTimeMs();
                            exists = true;
                            break;
                        }
                    }
                    if (!exists) {
                        UdpClientEndpoint ep;
                        ep.addr = client_addr;
                        ep.last_seen_ms = getCurrentTimeMs();
                        ep.ip_str = ip_buf;
                        ep.port = client_port;
                        clients_.push_back(ep);
                        std::cout << "[UDP Client Connected] " << ep.ip_str << ":" << ep.port << "\n";
                    }

                    // Respond with TIME_PONG
                    ControlPacket resp{};
                    resp.magic = UDP_MAGIC;
                    resp.type = CTRL_TIME_PONG;
                    resp.client_id = pkt->client_id;
                    resp.client_time_us = pkt->client_time_us;
                    resp.server_time_us = getCurrentTimeUs();

                    sendto(sock_, reinterpret_cast<const char*>(&resp), sizeof(resp), 0,
                           reinterpret_cast<const sockaddr*>(&client_addr), sizeof(client_addr));
                } else if (pkt->type == CTRL_GOODBYE) {
                    std::lock_guard<std::mutex> lock(clients_lock_);
                    clients_.erase(std::remove_if(clients_.begin(), clients_.end(),
                        [&](const UdpClientEndpoint& c) {
                            return c.addr.sin_addr.s_addr == client_addr.sin_addr.s_addr &&
                                   c.addr.sin_port == client_addr.sin_port;
                        }), clients_.end());
                }
            }
        }
    }
}

void UdpAudioRelay::broadcastAudioChunk(const uint8_t* pcm_data, size_t bytes, uint32_t sample_rate, uint16_t channels) {
    if (!is_running_.load() || sock_ == INVALID_SOCKET || !pcm_data || bytes == 0) return;

    // Prune stale clients every ~5 seconds
    uint64_t now_ms = getCurrentTimeMs();
    {
        std::lock_guard<std::mutex> lock(clients_lock_);
        if (clients_.empty()) return;

        clients_.erase(std::remove_if(clients_.begin(), clients_.end(),
            [now_ms](const UdpClientEndpoint& c) {
                return (now_ms - c.last_seen_ms) > 10000; // 10s timeout
            }), clients_.end());
    }

    // Construct audio packet
    AudioPacketHeader header{};
    header.magic = UDP_MAGIC;
    header.sequence = sequence_.fetch_add(1, std::memory_order_relaxed);
    header.timestamp_us = getCurrentTimeUs();
    header.sample_rate = sample_rate;
    header.channels = channels;
    header.format = FORMAT_PCM16;
    header.payload_bytes = static_cast<uint32_t>(bytes);

    // Limit chunk size to avoid IP fragmentation (MTU ~ 1472 bytes for standard Ethernet/Wi-Fi)
    // Audio chunks of 10ms at 48kHz stereo 16-bit is 1920 bytes. We can send 1 packet or split.
    std::vector<uint8_t> packet_buf(sizeof(header) + bytes);
    std::memcpy(packet_buf.data(), &header, sizeof(header));
    std::memcpy(packet_buf.data() + sizeof(header), pcm_data, bytes);

    std::lock_guard<std::mutex> lock(clients_lock_);
    for (const auto& client : clients_) {
        sendto(sock_, reinterpret_cast<const char*>(packet_buf.data()), 
               static_cast<int>(packet_buf.size()), 0,
               reinterpret_cast<const sockaddr*>(&client.addr), sizeof(client.addr));
    }
}

// ----------------------------------------------------------------------
// UDP Client Receiver Implementation
// ----------------------------------------------------------------------
UdpAudioReceiver::UdpAudioReceiver() {
    WSADATA wsa;
    WSAStartup(MAKEWORD(2, 2), &wsa);
}

UdpAudioReceiver::~UdpAudioReceiver() {
    disconnect();
    WSACleanup();
}

bool UdpAudioReceiver::connect(const std::string& host_ip, uint16_t port, PacketCallback callback) {
    disconnect();

    sock_ = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (sock_ == INVALID_SOCKET) return false;

    int buf_size = 512 * 1024;
    setsockopt(sock_, SOL_SOCKET, SO_RCVBUF, reinterpret_cast<const char*>(&buf_size), sizeof(buf_size));

    // Bind to any local ephemeral port
    sockaddr_in local_addr{};
    local_addr.sin_family = AF_INET;
    local_addr.sin_addr.s_addr = INADDR_ANY;
    local_addr.sin_port = 0;
    bind(sock_, reinterpret_cast<sockaddr*>(&local_addr), sizeof(local_addr));

    callback_ = callback;
    is_connected_.store(true);
    worker_thread_ = std::thread(&UdpAudioReceiver::receiverWorker, this, host_ip, port);
    return true;
}

void UdpAudioReceiver::disconnect() {
    if (!is_connected_.load()) return;

    is_connected_.store(false);
    if (sock_ != INVALID_SOCKET) {
        closesocket(sock_);
        sock_ = INVALID_SOCKET;
    }
    if (worker_thread_.joinable()) {
        worker_thread_.join();
    }
}

void UdpAudioReceiver::receiverWorker(std::string host_ip, uint16_t port) {
    sockaddr_in server_addr{};
    server_addr.sin_family = AF_INET;
    server_addr.sin_port = htons(port);
    inet_pton(AF_INET, host_ip.c_str(), &server_addr.sin_addr);

    // Send initial HELLO packet
    ControlPacket hello{};
    hello.magic = UDP_MAGIC;
    hello.type = CTRL_HELLO;
    hello.client_id = 1001;
    hello.client_time_us = getCurrentTimeUs();

    sendto(sock_, reinterpret_cast<const char*>(&hello), sizeof(hello), 0,
           reinterpret_cast<const sockaddr*>(&server_addr), sizeof(server_addr));

    std::vector<uint8_t> buffer(65536);
    uint64_t last_heartbeat = getCurrentTimeMs();

    while (is_connected_.load()) {
        uint64_t now_ms = getCurrentTimeMs();
        if (now_ms - last_heartbeat > 2000) {
            last_heartbeat = now_ms;
            ControlPacket hb{};
            hb.magic = UDP_MAGIC;
            hb.type = CTRL_HEARTBEAT;
            hb.client_time_us = getCurrentTimeUs();
            sendto(sock_, reinterpret_cast<const char*>(&hb), sizeof(hb), 0,
                   reinterpret_cast<const sockaddr*>(&server_addr), sizeof(server_addr));
        }

        int bytes = recv(sock_, reinterpret_cast<char*>(buffer.data()), static_cast<int>(buffer.size()), 0);
        if (bytes <= 0) {
            if (!is_connected_.load()) break;
            Sleep(1);
            continue;
        }

        if (bytes > static_cast<int>(sizeof(AudioPacketHeader))) {
            const auto* hdr = reinterpret_cast<const AudioPacketHeader*>(buffer.data());
            if (hdr->magic == UDP_MAGIC) {
                uint64_t now_us = getCurrentTimeUs();
                if (now_us >= hdr->timestamp_us) {
                    latency_us_.store(now_us - hdr->timestamp_us, std::memory_order_relaxed);
                }

                if (callback_) {
                    const uint8_t* pcm_data = buffer.data() + sizeof(AudioPacketHeader);
                    size_t pcm_len = bytes - sizeof(AudioPacketHeader);
                    callback_(*hdr, pcm_data, pcm_len);
                }
            }
        }
    }

    // Send GOODBYE
    ControlPacket bye{};
    bye.magic = UDP_MAGIC;
    bye.type = CTRL_GOODBYE;
    sendto(sock_, reinterpret_cast<const char*>(&bye), sizeof(bye), 0,
           reinterpret_cast<const sockaddr*>(&server_addr), sizeof(server_addr));
}

} // namespace Relay
