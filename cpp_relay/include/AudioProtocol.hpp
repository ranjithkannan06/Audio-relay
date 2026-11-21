#pragma once

#include <cstdint>
#include <string>

namespace Relay {

// Audio constants
constexpr uint32_t DEFAULT_SAMPLE_RATE = 48000;
constexpr uint16_t DEFAULT_CHANNELS = 2;
constexpr uint32_t DEFAULT_BUFFER_FRAMES = 480; // 10ms at 48kHz
constexpr uint16_t FORMAT_PCM16 = 1;
constexpr uint16_t FORMAT_FLOAT32 = 2;

constexpr uint32_t UDP_MAGIC = 0x53594E43; // 'SYNC'
constexpr uint16_t UDP_DEFAULT_PORT = 5001;
constexpr uint16_t HTTP_DEFAULT_PORT = 5000;

#pragma pack(push, 1)
// Fixed 28-byte header for ultra-low latency UDP audio transmission
struct AudioPacketHeader {
    uint32_t magic;         // 0x53594E43
    uint32_t sequence;      // Monotonic sequence number
    uint64_t timestamp_us;  // Host capture timestamp in microseconds
    uint32_t sample_rate;   // Sample rate (e.g. 48000 or 44100)
    uint16_t channels;      // Channel count (usually 2)
    uint16_t format;        // 1 = PCM 16-bit, 2 = Float32
    uint32_t payload_bytes; // Size of raw PCM audio data payload
};

// Client registration & control packet
struct ControlPacket {
    uint32_t magic;         // 0x53594E43
    uint8_t  type;          // 1 = HELLO, 2 = HEARTBEAT, 3 = GOODBYE, 4 = TIME_PING, 5 = TIME_PONG
    uint32_t client_id;     // Assigned or ephemeral client ID
    uint64_t client_time_us;// Client microsecond timestamp
    uint64_t server_time_us;// Server microsecond timestamp
};
#pragma pack(pop)

enum ControlType : uint8_t {
    CTRL_HELLO = 1,
    CTRL_HEARTBEAT = 2,
    CTRL_GOODBYE = 3,
    CTRL_TIME_PING = 4,
    CTRL_TIME_PONG = 5
};

} // namespace Relay
