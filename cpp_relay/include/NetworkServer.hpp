#pragma once

#include <winsock2.h>
#include <ws2tcpip.h>
#include <string>
#include <vector>
#include <memory>
#include <mutex>
#include <atomic>
#include <thread>
#include <functional>
#include <unordered_map>
#include "AudioCapture.hpp"
#include "AudioPlayer.hpp"
#include "AudioProtocol.hpp"

namespace Relay {

struct ConnectedClient {
    SOCKET sock{INVALID_SOCKET};
    std::string id;
    std::string name;
    std::string ip;
    std::string user_agent;
    std::string os;
    bool is_websocket{false};
    uint64_t connected_at_ms{0};
};

class NetworkServer {
public:
    NetworkServer(WasapiAudioCapture& audio_capture, WasapiAudioPlayer& audio_player, const std::string& web_root = "web");
    ~NetworkServer();

    // Prevent copies
    NetworkServer(const NetworkServer&) = delete;
    NetworkServer& operator=(const NetworkServer&) = delete;

    bool start(uint16_t port = HTTP_DEFAULT_PORT);
    void stop();

    // Broadcast audio chunk to all connected WebSocket clients
    void broadcastAudioChunk(const uint8_t* pcm_data, size_t bytes);

    // Broadcast JSON message to all connected WebSocket clients
    void broadcastJson(const std::string& json_str);

    // Broadcast connected devices list to all clients
    void broadcastDeviceList();

    size_t getConnectedDeviceCount() const;
    std::vector<ConnectedClient> getConnectedClients() const;

    static std::vector<std::string> getLocalIpv4Addresses();

private:
    void serverWorker();
    void handleClient(SOCKET client_sock, sockaddr_in client_addr);
    void handleHttpRequest(SOCKET client_sock, const std::string& request_str, const std::string& client_ip);
    void handleWebSocketClient(SOCKET client_sock, const std::string& client_id, const std::string& client_ip);
    void handleWsIncomingFrame(SOCKET client_sock, const std::string& client_id, const uint8_t* payload, size_t len, uint8_t opcode);

    static std::string getMimeType(const std::string& path);
    static std::string detectOs(const std::string& user_agent);

    WasapiAudioCapture& audio_capture_;
    WasapiAudioPlayer& audio_player_;
    std::string web_root_;

    uint16_t port_{HTTP_DEFAULT_PORT};
    SOCKET listen_sock_{INVALID_SOCKET};
    std::atomic<bool> is_running_{false};
    std::thread server_thread_;

    mutable std::mutex clients_lock_;
    std::unordered_map<SOCKET, ConnectedClient> clients_;
};

} // namespace Relay
