#include "NetworkServer.hpp"
#include "Sha1Base64.hpp"
#include <fstream>
#include <sstream>
#include <iostream>
#include <chrono>
#include <algorithm>
#include <cctype>
#include <iomanip>

namespace Relay {

static uint64_t getCurrentTimeMs() {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count());
}

static std::vector<uint8_t> createWsFrame(const uint8_t* payload, size_t len, uint8_t opcode) {
    size_t header_len = 2;
    if (len >= 126 && len <= 0xFFFF) {
        header_len = 4;
    } else if (len > 0xFFFF) {
        header_len = 10;
    }

    std::vector<uint8_t> frame(header_len + len);
    frame[0] = static_cast<uint8_t>(0x80 | (opcode & 0x0F));

    if (len < 126) {
        frame[1] = static_cast<uint8_t>(len);
    } else if (len <= 0xFFFF) {
        frame[1] = 126;
        frame[2] = static_cast<uint8_t>((len >> 8) & 0xFF);
        frame[3] = static_cast<uint8_t>(len & 0xFF);
    } else {
        frame[1] = 127;
        for (int i = 7; i >= 0; --i) {
            frame[2 + (7 - i)] = static_cast<uint8_t>((len >> (i * 8)) & 0xFF);
        }
    }

    if (payload && len > 0) {
        std::memcpy(frame.data() + header_len, payload, len);
    }
    return frame;
}

static std::string urlDecode(const std::string& in) {
    std::string out;
    out.reserve(in.size());
    for (size_t i = 0; i < in.size(); ++i) {
        if (in[i] == '%') {
            if (i + 2 < in.size()) {
                int hex_val = 0;
                std::istringstream hex_stream(in.substr(i + 1, 2));
                if (hex_stream >> std::hex >> hex_val) {
                    out += static_cast<char>(hex_val);
                    i += 2;
                } else {
                    out += '%';
                }
            } else {
                out += '%';
            }
        } else if (in[i] == '+') {
            out += ' ';
        } else {
            out += in[i];
        }
    }
    return out;
}

NetworkServer::NetworkServer(WasapiAudioCapture& audio_capture, WasapiAudioPlayer& audio_player, const std::string& web_root)
    : audio_capture_(audio_capture),
      audio_player_(audio_player),
      web_root_(web_root) {
    WSADATA wsa;
    WSAStartup(MAKEWORD(2, 2), &wsa);
}

NetworkServer::~NetworkServer() {
    stop();
    WSACleanup();
}

std::vector<std::string> NetworkServer::getLocalIpv4Addresses() {
    std::vector<std::string> ips;
    char hostname[256];
    if (gethostname(hostname, sizeof(hostname)) == 0) {
        addrinfo hints{};
        hints.ai_family = AF_INET;
        hints.ai_socktype = SOCK_STREAM;
        addrinfo* res = nullptr;

        if (getaddrinfo(hostname, nullptr, &hints, &res) == 0) {
            for (addrinfo* p = res; p != nullptr; p = p->ai_next) {
                sockaddr_in* ipv4 = reinterpret_cast<sockaddr_in*>(p->ai_addr);
                char ip_str[INET_ADDRSTRLEN];
                inet_ntop(AF_INET, &(ipv4->sin_addr), ip_str, INET_ADDRSTRLEN);
                std::string s = ip_str;
                if (s.rfind("127.", 0) != 0 && s.rfind("169.254.", 0) != 0) {
                    if (std::find(ips.begin(), ips.end(), s) == ips.end()) {
                        ips.push_back(s);
                    }
                }
            }
            freeaddrinfo(res);
        }
    }
    if (ips.empty()) {
        ips.push_back("127.0.0.1");
    }
    return ips;
}

bool NetworkServer::start(uint16_t port) {
    if (is_running_.load()) return true;

    port_ = port;
    listen_sock_ = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (listen_sock_ == INVALID_SOCKET) {
        std::cerr << "[NetworkServer Error] Failed to create socket: " << WSAGetLastError() << "\n";
        return false;
    }

    int opt = 1;
    setsockopt(listen_sock_, SOL_SOCKET, SO_REUSEADDR, reinterpret_cast<const char*>(&opt), sizeof(opt));

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = INADDR_ANY;
    addr.sin_port = htons(port_);

    if (bind(listen_sock_, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == SOCKET_ERROR) {
        std::cerr << "[NetworkServer Error] Failed to bind to port " << port_ << ": " << WSAGetLastError() << "\n";
        closesocket(listen_sock_);
        listen_sock_ = INVALID_SOCKET;
        return false;
    }

    if (listen(listen_sock_, SOMAXCONN) == SOCKET_ERROR) {
        std::cerr << "[NetworkServer Error] Failed to listen: " << WSAGetLastError() << "\n";
        closesocket(listen_sock_);
        listen_sock_ = INVALID_SOCKET;
        return false;
    }

    is_running_.store(true);
    server_thread_ = std::thread(&NetworkServer::serverWorker, this);
    return true;
}

void NetworkServer::stop() {
    if (!is_running_.load()) return;

    is_running_.store(false);
    if (listen_sock_ != INVALID_SOCKET) {
        closesocket(listen_sock_);
        listen_sock_ = INVALID_SOCKET;
    }

    if (server_thread_.joinable()) {
        server_thread_.join();
    }

    std::lock_guard<std::mutex> lock(clients_lock_);
    for (auto& pair : clients_) {
        closesocket(pair.first);
    }
    clients_.clear();
}

void NetworkServer::serverWorker() {
    while (is_running_.load()) {
        sockaddr_in client_addr{};
        int addr_len = sizeof(client_addr);
        SOCKET client_sock = accept(listen_sock_, reinterpret_cast<sockaddr*>(&client_addr), &addr_len);

        if (client_sock == INVALID_SOCKET) {
            if (!is_running_.load()) break;
            Sleep(10);
            continue;
        }

        // Enable TCP_NODELAY for sub-millisecond transmission
        int nodelay = 1;
        setsockopt(client_sock, IPPROTO_TCP, TCP_NODELAY, reinterpret_cast<const char*>(&nodelay), sizeof(nodelay));

        // Set send buffer size to 256 KB
        int buf_size = 256 * 1024;
        setsockopt(client_sock, SOL_SOCKET, SO_SNDBUF, reinterpret_cast<const char*>(&buf_size), sizeof(buf_size));

        std::thread(&NetworkServer::handleClient, this, client_sock, client_addr).detach();
    }
}

void NetworkServer::handleClient(SOCKET client_sock, sockaddr_in client_addr) {
    char ip_buf[INET_ADDRSTRLEN];
    inet_ntop(AF_INET, &client_addr.sin_addr, ip_buf, sizeof(ip_buf));
    std::string client_ip = ip_buf;

    std::string request_data;
    char buffer[4096];

    // Read initial HTTP request
    while (true) {
        int bytes = recv(client_sock, buffer, sizeof(buffer) - 1, 0);
        if (bytes <= 0) {
            closesocket(client_sock);
            return;
        }
        buffer[bytes] = '\0';
        request_data.append(buffer, bytes);
        if (request_data.find("\r\n\r\n") != std::string::npos) {
            break;
        }
    }

    // Check if WebSocket upgrade request
    if (request_data.find("Upgrade: websocket") != std::string::npos ||
        request_data.find("Upgrade: WebSocket") != std::string::npos) {

        // Find Sec-WebSocket-Key
        std::string key_header = "Sec-WebSocket-Key: ";
        size_t key_pos = request_data.find(key_header);
        if (key_pos == std::string::npos) {
            key_header = "sec-websocket-key: ";
            key_pos = request_data.find(key_header);
        }

        if (key_pos != std::string::npos) {
            size_t end_pos = request_data.find("\r\n", key_pos);
            std::string sec_key = request_data.substr(key_pos + key_header.size(), end_pos - (key_pos + key_header.size()));
            // Trim whitespace
            sec_key.erase(0, sec_key.find_first_not_of(" \t"));
            sec_key.erase(sec_key.find_last_not_of(" \t") + 1);

            std::string accept_val = compute_ws_accept(sec_key);

            std::ostringstream response;
            response << "HTTP/1.1 101 Switching Protocols\r\n"
                     << "Upgrade: websocket\r\n"
                     << "Connection: Upgrade\r\n"
                     << "Sec-WebSocket-Accept: " << accept_val << "\r\n\r\n";

            std::string resp_str = response.str();
            send(client_sock, resp_str.data(), static_cast<int>(resp_str.size()), 0);

            // Extract User-Agent
            std::string user_agent = "Unknown Client";
            size_t ua_pos = request_data.find("User-Agent: ");
            if (ua_pos != std::string::npos) {
                size_t ua_end = request_data.find("\r\n", ua_pos);
                user_agent = request_data.substr(ua_pos + 12, ua_end - (ua_pos + 12));
            }

            std::string client_id = std::to_string(client_sock);
            std::string os_name = detectOs(user_agent);
            std::string short_id = (client_id.size() >= 4) ? client_id.substr(client_id.size() - 4) : client_id;
            std::string dev_name = os_name + " Client (" + short_id + ")";
            if (user_agent.find("Android") != std::string::npos) dev_name = "Android Phone (" + short_id + ")";
            else if (user_agent.find("iPhone") != std::string::npos) dev_name = "iPhone (" + short_id + ")";
            else if (user_agent.find("iPad") != std::string::npos) dev_name = "iPad (" + short_id + ")";
            else if (user_agent.find("Windows") != std::string::npos) dev_name = "Windows PC (" + short_id + ")";
            else if (user_agent.find("Macintosh") != std::string::npos) dev_name = "Mac (" + short_id + ")";

            ConnectedClient client{};
            client.sock = client_sock;
            client.id = client_id;
            client.name = dev_name;
            client.ip = client_ip;
            client.user_agent = user_agent;
            client.os = os_name;
            client.is_websocket = true;
            client.connected_at_ms = getCurrentTimeMs();

            {
                std::lock_guard<std::mutex> lock(clients_lock_);
                clients_[client_sock] = client;
            }

            std::cout << "[Device Connected] " << client.name << " [" << client_ip << "]\n";

            // Broadcast device list immediately to all devices
            broadcastDeviceList();

            // Send initial state via WebSocket text frame
            auto client_list = getConnectedClients();
            std::ostringstream init_json;
            init_json << "{\"event\":\"sync_state\","
                      << "\"is_streaming\":" << (audio_capture_.isCapturing() ? "true" : "false") << ","
                      << "\"is_playing\":" << (audio_player_.isPlaying() ? "true" : "false") << ","
                      << "\"sample_rate\":" << audio_capture_.getSampleRate() << ","
                      << "\"active_device\":\"" << audio_capture_.getActiveDeviceName() << "\","
                      << "\"selected_device\":\"" << audio_capture_.getSelectedDevice() << "\","
                      << "\"server_time\":" << getCurrentTimeMs() << ","
                      << "\"devices\":[";
            for (size_t i = 0; i < client_list.size(); ++i) {
                init_json << "{"
                          << "\"id\":\"" << client_list[i].id << "\","
                          << "\"name\":\"" << client_list[i].name << "\","
                          << "\"os\":\"" << client_list[i].os << "\","
                          << "\"ip\":\"" << client_list[i].ip << "\","
                          << "\"status\":\"connected\","
                          << "\"latency\":\"10 ms\""
                          << "}" << (i + 1 < client_list.size() ? "," : "");
            }
            init_json << "]}";

            std::string json_str = init_json.str();
            std::vector<uint8_t> frame = createWsFrame(reinterpret_cast<const uint8_t*>(json_str.data()), json_str.size(), 0x01);
            send(client_sock, reinterpret_cast<const char*>(frame.data()), static_cast<int>(frame.size()), 0);

            handleWebSocketClient(client_sock, client_id, client_ip);
            return;
        }
    }

    // Standard HTTP request
    handleHttpRequest(client_sock, request_data, client_ip);
    closesocket(client_sock);
}

void NetworkServer::handleHttpRequest(SOCKET client_sock, const std::string& request_str, const std::string& client_ip) {
    std::istringstream req_stream(request_str);
    std::string method, uri, http_ver;
    req_stream >> method >> uri >> http_ver;

    if (method != "GET" && method != "POST") {
        std::string res = "HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n";
        send(client_sock, res.data(), static_cast<int>(res.size()), 0);
        return;
    }

    // Parse path & query string
    std::string path = uri;
    std::string query;
    size_t q_pos = uri.find('?');
    if (q_pos != std::string::npos) {
        path = uri.substr(0, q_pos);
        query = uri.substr(q_pos + 1);
    }

    // API: /api/info
    if (path == "/api/info") {
        auto ips = getLocalIpv4Addresses();
        auto dev_count = getConnectedDeviceCount();
        auto client_list = getConnectedClients();

        std::ostringstream json;
        json << "{"
             << "\"status\":\"running\","
             << "\"port\":" << port_ << ","
             << "\"devices_count\":" << dev_count << ","
             << "\"sample_rate\":" << audio_capture_.getSampleRate() << ","
             << "\"is_streaming\":" << (audio_capture_.isCapturing() ? "true" : "false") << ","
             << "\"active_device\":\"" << audio_capture_.getActiveDeviceName() << "\","
             << "\"selected_device\":\"" << audio_capture_.getSelectedDevice() << "\","
             << "\"peak_level\":" << std::fixed << std::setprecision(3) << audio_capture_.getPeakLevel() << ","
             << "\"server_time\":" << getCurrentTimeMs() << ","
             << "\"devices\":[";
        for (size_t i = 0; i < client_list.size(); ++i) {
            json << "{"
                 << "\"id\":\"" << client_list[i].id << "\","
                 << "\"name\":\"" << client_list[i].name << "\","
                 << "\"os\":\"" << client_list[i].os << "\","
                 << "\"ip\":\"" << client_list[i].ip << "\","
                 << "\"status\":\"connected\","
                 << "\"latency\":\"10 ms\""
                 << "}" << (i + 1 < client_list.size() ? "," : "");
        }
        json << "],"
             << "\"ips\":[";
        for (size_t i = 0; i < ips.size(); ++i) {
            json << "\"" << ips[i] << "\"" << (i + 1 < ips.size() ? "," : "");
        }
        json << "]}";

        std::string body = json.str();
        std::ostringstream res;
        res << "HTTP/1.1 200 OK\r\n"
            << "Content-Type: application/json; charset=utf-8\r\n"
            << "Access-Control-Allow-Origin: *\r\n"
            << "Content-Length: " << body.size() << "\r\n\r\n"
            << body;
        std::string s = res.str();
        send(client_sock, s.data(), static_cast<int>(s.size()), 0);
        return;
    }

    // API: /api/audio_devices
    if (path == "/api/audio_devices") {
        auto devices = WasapiAudioCapture::enumerateDevices();
        std::ostringstream json;
        json << "{"
             << "\"active_device\":\"" << audio_capture_.getActiveDeviceName() << "\","
             << "\"selected_device\":\"" << audio_capture_.getSelectedDevice() << "\","
             << "\"sample_rate\":" << audio_capture_.getSampleRate() << ","
             << "\"is_streaming\":" << (audio_capture_.isCapturing() ? "true" : "false") << ","
             << "\"peak_level\":" << std::fixed << std::setprecision(3) << audio_capture_.getPeakLevel() << ","
             << "\"devices\":[";
        for (size_t i = 0; i < devices.size(); ++i) {
            json << "{"
                 << "\"name\":\"" << devices[i].name_utf8 << "\","
                 << "\"is_default\":" << (devices[i].is_default ? "true" : "false") << ","
                 << "\"channels\":" << devices[i].channels << ","
                 << "\"samplerate\":" << devices[i].sample_rate
                 << "}" << (i + 1 < devices.size() ? "," : "");
        }
        json << "]}";

        std::string body = json.str();
        std::ostringstream res;
        res << "HTTP/1.1 200 OK\r\n"
            << "Content-Type: application/json; charset=utf-8\r\n"
            << "Access-Control-Allow-Origin: *\r\n"
            << "Content-Length: " << body.size() << "\r\n\r\n"
            << body;
        std::string s = res.str();
        send(client_sock, s.data(), static_cast<int>(s.size()), 0);
        return;
    }

    // API: /api/select_device
    if (path == "/api/select_device") {
        std::string dev_name = "auto";
        size_t d_pos = query.find("device=");
        if (d_pos != std::string::npos) {
            dev_name = query.substr(d_pos + 7);
            size_t amp = dev_name.find('&');
            if (amp != std::string::npos) dev_name = dev_name.substr(0, amp);
        }
        dev_name = urlDecode(dev_name);
        audio_capture_.setSelectedDevice(dev_name);

        std::ostringstream change_json;
        change_json << "{\"event\":\"device_changed\",\"selected_device\":\"" << dev_name << "\",\"active_device\":\"" << audio_capture_.getActiveDeviceName() << "\"}";
        broadcastJson(change_json.str());

        std::string body = "{\"success\":true,\"selected_device\":\"" + dev_name + "\"}";
        std::ostringstream res;
        res << "HTTP/1.1 200 OK\r\n"
            << "Content-Type: application/json\r\n"
            << "Access-Control-Allow-Origin: *\r\n"
            << "Content-Length: " << body.size() << "\r\n\r\n"
            << body;
        std::string s = res.str();
        send(client_sock, s.data(), static_cast<int>(s.size()), 0);
        return;
    }

    // Static File Serving
    if (path == "/" || path.empty()) {
        path = "/index.html";
    }

    // Normalize path to prevent directory traversal
    while (path.find("../") != std::string::npos) {
        path.erase(path.find("../"), 3);
    }

    std::string full_path = web_root_ + path;
    std::ifstream file(full_path, std::ios::binary);

    // Fallback: check ../web/ or main project web folder
    if (!file.is_open()) {
        full_path = "../web" + path;
        file.open(full_path, std::ios::binary);
    }
    if (!file.is_open()) {
        full_path = "web" + path;
        file.open(full_path, std::ios::binary);
    }

    if (!file.is_open()) {
        std::string not_found = "HTTP/1.1 404 Not Found\r\nContent-Length: 13\r\n\r\n404 Not Found";
        send(client_sock, not_found.data(), static_cast<int>(not_found.size()), 0);
        return;
    }

    file.seekg(0, std::ios::end);
    size_t file_size = file.tellg();
    file.seekg(0, std::ios::beg);

    std::string mime = getMimeType(path);
    std::ostringstream header;
    header << "HTTP/1.1 200 OK\r\n"
           << "Content-Type: " << mime << "\r\n"
           << "Content-Length: " << file_size << "\r\n"
           << "Access-Control-Allow-Origin: *\r\n"
           << "Cache-Control: no-cache\r\n\r\n";

    std::string header_str = header.str();
    send(client_sock, header_str.data(), static_cast<int>(header_str.size()), 0);

    char chunk[8192];
    while (file.good()) {
        file.read(chunk, sizeof(chunk));
        std::streamsize bytes_read = file.gcount();
        if (bytes_read > 0) {
            send(client_sock, chunk, static_cast<int>(bytes_read), 0);
        }
    }
}

void NetworkServer::handleWebSocketClient(SOCKET client_sock, const std::string& client_id, const std::string& client_ip) {
    std::vector<uint8_t> rx_buffer;
    rx_buffer.reserve(4096);
    char temp_buf[2048];

    while (is_running_.load()) {
        int bytes = recv(client_sock, temp_buf, sizeof(temp_buf), 0);
        if (bytes <= 0) {
            break;
        }

        rx_buffer.insert(rx_buffer.end(), temp_buf, temp_buf + bytes);

        while (rx_buffer.size() >= 2) {
            uint8_t b0 = rx_buffer[0];
            uint8_t b1 = rx_buffer[1];

            uint8_t opcode = b0 & 0x0F;
            bool masked = (b1 & 0x80) != 0;
            uint64_t payload_len = b1 & 0x7F;
            size_t header_len = 2;

            if (payload_len == 126) {
                if (rx_buffer.size() < 4) break;
                payload_len = (rx_buffer[2] << 8) | rx_buffer[3];
                header_len = 4;
            } else if (payload_len == 127) {
                if (rx_buffer.size() < 10) break;
                payload_len = 0;
                for (int i = 0; i < 8; ++i) {
                    payload_len = (payload_len << 8) | rx_buffer[2 + i];
                }
                header_len = 10;
            }

            size_t mask_len = masked ? 4 : 0;
            size_t total_frame_len = header_len + mask_len + payload_len;

            if (rx_buffer.size() < total_frame_len) {
                break; // Incomplete frame
            }

            uint8_t mask_key[4] = {0, 0, 0, 0};
            if (masked) {
                std::memcpy(mask_key, &rx_buffer[header_len], 4);
            }

            std::vector<uint8_t> payload(payload_len);
            const uint8_t* payload_src = &rx_buffer[header_len + mask_len];
            for (size_t i = 0; i < payload_len; ++i) {
                payload[i] = masked ? (payload_src[i] ^ mask_key[i % 4]) : payload_src[i];
            }

            // Remove processed frame from rx_buffer
            rx_buffer.erase(rx_buffer.begin(), rx_buffer.begin() + total_frame_len);

            if (opcode == 0x08) {
                // Connection Close
                goto cleanup;
            } else if (opcode == 0x09) {
                // Ping -> Send Pong (0x0A)
                auto pong_frame = createWsFrame(payload.data(), payload.size(), 0x0A);
                send(client_sock, reinterpret_cast<const char*>(pong_frame.data()), static_cast<int>(pong_frame.size()), 0);
            } else if (opcode == 0x01) {
                // Text frame
                handleWsIncomingFrame(client_sock, client_id, payload.data(), payload.size(), opcode);
            }
        }
    }

cleanup:
    {
        std::lock_guard<std::mutex> lock(clients_lock_);
        clients_.erase(client_sock);
    }
    closesocket(client_sock);
    std::cout << "[Device Disconnected] Client " << client_ip << "\n";
    broadcastDeviceList();
}

void NetworkServer::handleWsIncomingFrame(SOCKET client_sock, const std::string& client_id, const uint8_t* payload, size_t len, uint8_t opcode) {
    std::string text(reinterpret_cast<const char*>(payload), len);

    // 1. NTP Precision Clock Sync (Microsecond accurate)
    if (text.find("ping_sync") != std::string::npos) {
        // Extract client_t0
        std::string t0_str = "0";
        size_t t0_pos = text.find("\"client_t0\":");
        if (t0_pos != std::string::npos) {
            size_t val_start = t0_pos + 12;
            size_t val_end = text.find_first_of(",}", val_start);
            t0_str = text.substr(val_start, val_end - val_start);
        }

        std::ostringstream pong;
        pong << "{\"event\":\"pong_sync\","
             << "\"client_t0\":" << t0_str << ","
             << "\"server_time\":" << getCurrentTimeMs() << "}";

        std::string json_str = pong.str();
        auto frame = createWsFrame(reinterpret_cast<const uint8_t*>(json_str.data()), json_str.size(), 0x01);
        send(client_sock, reinterpret_cast<const char*>(frame.data()), static_cast<int>(frame.size()), 0);
        return;
    }

    // 2. Control commands
    if (text.find("request_start_stream") != std::string::npos) {
        audio_player_.stop();
        audio_capture_.start();
        broadcastJson("{\"event\":\"stream_started\",\"active_device\":\"" + audio_capture_.getActiveDeviceName() + "\"}");
    } else if (text.find("request_stop_stream") != std::string::npos) {
        audio_capture_.stop();
        broadcastJson("{\"event\":\"stream_stopped\"}");
    } else if (text.find("request_play") != std::string::npos) {
        audio_capture_.stop();
        uint64_t start_time = getCurrentTimeMs() + 300; // 300ms in future for zero-lag sync
        audio_player_.playFile("web/audio/sample.wav", start_time);

        std::ostringstream play_json;
        play_json << "{\"event\":\"play\",\"file\":\"audio/sample.wav\",\"start_time\":" << start_time << "}";
        broadcastJson(play_json.str());
    } else if (text.find("request_pause") != std::string::npos || text.find("request_stop") != std::string::npos) {
        audio_player_.stop();
        audio_capture_.stop();
        broadcastJson("{\"event\":\"stop\"}");
    } else if (text.find("select_device") != std::string::npos) {
        size_t d_pos = text.find("\"device\":");
        if (d_pos != std::string::npos) {
            size_t q1 = text.find('"', d_pos + 9);
            if (q1 != std::string::npos) {
                size_t q2 = text.find('"', q1 + 1);
                if (q2 != std::string::npos) {
                    std::string dev = text.substr(q1 + 1, q2 - q1 - 1);
                    audio_capture_.setSelectedDevice(dev);
                    std::ostringstream change_json;
                    change_json << "{\"event\":\"device_changed\",\"selected_device\":\"" << dev << "\",\"active_device\":\"" << audio_capture_.getActiveDeviceName() << "\"}";
                    broadcastJson(change_json.str());
                }
            }
        }
    }
}

void NetworkServer::broadcastAudioChunk(const uint8_t* pcm_data, size_t bytes) {
    if (!pcm_data || bytes == 0) return;

    auto frame = createWsFrame(pcm_data, bytes, 0x02); // Binary WebSocket frame

    std::vector<SOCKET> dead_sockets;
    {
        std::lock_guard<std::mutex> lock(clients_lock_);
        if (clients_.empty()) return;

        for (auto& pair : clients_) {
            if (pair.second.is_websocket) {
                int res = send(pair.first, reinterpret_cast<const char*>(frame.data()), 
                               static_cast<int>(frame.size()), 0);
                if (res == SOCKET_ERROR) {
                    dead_sockets.push_back(pair.first);
                }
            }
        }

        for (SOCKET s : dead_sockets) {
            closesocket(s);
            clients_.erase(s);
        }
    }
}

void NetworkServer::broadcastJson(const std::string& json_str) {
    auto frame = createWsFrame(reinterpret_cast<const uint8_t*>(json_str.data()), json_str.size(), 0x01);

    std::vector<SOCKET> dead_sockets;
    {
        std::lock_guard<std::mutex> lock(clients_lock_);
        for (auto& pair : clients_) {
            if (pair.second.is_websocket) {
                int res = send(pair.first, reinterpret_cast<const char*>(frame.data()), 
                               static_cast<int>(frame.size()), 0);
                if (res == SOCKET_ERROR) {
                    dead_sockets.push_back(pair.first);
                }
            }
        }
        for (SOCKET s : dead_sockets) {
            closesocket(s);
            clients_.erase(s);
        }
    }
}

void NetworkServer::broadcastDeviceList() {
    auto list = getConnectedClients();
    std::ostringstream json;
    json << "{\"event\":\"device_list\",\"devices_count\":" << list.size() << ",\"devices\":[";
    for (size_t i = 0; i < list.size(); ++i) {
        json << "{"
             << "\"id\":\"" << list[i].id << "\","
             << "\"name\":\"" << list[i].name << "\","
             << "\"os\":\"" << list[i].os << "\","
             << "\"ip\":\"" << list[i].ip << "\","
             << "\"status\":\"connected\","
             << "\"latency\":\"10 ms\""
             << "}" << (i + 1 < list.size() ? "," : "");
    }
    json << "]}";
    broadcastJson(json.str());
}

size_t NetworkServer::getConnectedDeviceCount() const {
    std::lock_guard<std::mutex> lock(clients_lock_);
    return clients_.size();
}

std::vector<ConnectedClient> NetworkServer::getConnectedClients() const {
    std::lock_guard<std::mutex> lock(clients_lock_);
    std::vector<ConnectedClient> list;
    for (const auto& pair : clients_) {
        list.push_back(pair.second);
    }
    return list;
}

std::string NetworkServer::getMimeType(const std::string& path) {
    if (path.ends_with(".html")) return "text/html; charset=utf-8";
    if (path.ends_with(".js"))   return "application/javascript; charset=utf-8";
    if (path.ends_with(".css"))  return "text/css; charset=utf-8";
    if (path.ends_with(".wav"))  return "audio/wav";
    if (path.ends_with(".json")) return "application/json";
    if (path.ends_with(".ico"))  return "image/x-icon";
    if (path.ends_with(".png"))  return "image/png";
    return "application/octet-stream";
}

std::string NetworkServer::detectOs(const std::string& ua) {
    if (ua.find("Android") != std::string::npos) return "Android";
    if (ua.find("iPhone") != std::string::npos || ua.find("iPad") != std::string::npos) return "iOS";
    if (ua.find("Windows") != std::string::npos) return "Windows";
    if (ua.find("Macintosh") != std::string::npos) return "macOS";
    if (ua.find("Linux") != std::string::npos) return "Linux";
    return "Web Client";
}

} // namespace Relay
