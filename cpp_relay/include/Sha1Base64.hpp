#pragma once

#include <string>
#include <vector>
#include <cstdint>
#include <cstring>

namespace Relay {

// Minimal, fast SHA-1 implementation for RFC 6455 WebSocket Handshake
class SHA1 {
public:
    SHA1() { reset(); }

    void reset() {
        len_ = 0;
        state_[0] = 0x67452301;
        state_[1] = 0xEFCDAB89;
        state_[2] = 0x98BADCFE;
        state_[3] = 0x10325476;
        state_[4] = 0xC3D2E1F0;
    }

    void update(const uint8_t* data, size_t len) {
        for (size_t i = 0; i < len; ++i) {
            buffer_[len_++ % 64] = data[i];
            if (len_ % 64 == 0) {
                transform(buffer_);
            }
        }
    }

    void update(const std::string& str) {
        update(reinterpret_cast<const uint8_t*>(str.data()), str.size());
    }

    std::vector<uint8_t> digest() {
        uint64_t total_bits = len_ * 8;
        uint8_t pad = 0x80;
        update(&pad, 1);
        uint8_t zero = 0x00;
        while (len_ % 64 != 56) {
            update(&zero, 1);
        }
        for (int i = 7; i >= 0; --i) {
            uint8_t b = static_cast<uint8_t>((total_bits >> (i * 8)) & 0xFF);
            update(&b, 1);
        }

        std::vector<uint8_t> result(20);
        for (int i = 0; i < 5; ++i) {
            result[i * 4 + 0] = static_cast<uint8_t>((state_[i] >> 24) & 0xFF);
            result[i * 4 + 1] = static_cast<uint8_t>((state_[i] >> 16) & 0xFF);
            result[i * 4 + 2] = static_cast<uint8_t>((state_[i] >> 8) & 0xFF);
            result[i * 4 + 3] = static_cast<uint8_t>(state_[i] & 0xFF);
        }
        return result;
    }

private:
    static inline uint32_t rol(uint32_t value, size_t bits) {
        return (value << bits) | (value >> (32 - bits));
    }

    void transform(const uint8_t block[64]) {
        uint32_t w[80];
        for (int i = 0; i < 16; ++i) {
            w[i] = (block[i * 4 + 0] << 24) |
                   (block[i * 4 + 1] << 16) |
                   (block[i * 4 + 2] << 8)  |
                   (block[i * 4 + 3]);
        }
        for (int i = 16; i < 80; ++i) {
            w[i] = rol(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
        }

        uint32_t a = state_[0];
        uint32_t b = state_[1];
        uint32_t c = state_[2];
        uint32_t d = state_[3];
        uint32_t e = state_[4];

        for (int i = 0; i < 80; ++i) {
            uint32_t f, k;
            if (i < 20) {
                f = (b & c) | ((~b) & d);
                k = 0x5A827999;
            } else if (i < 40) {
                f = b ^ c ^ d;
                k = 0x6ED9EBA1;
            } else if (i < 60) {
                f = (b & c) | (b & d) | (c & d);
                k = 0x8F1BBCDC;
            } else {
                f = b ^ c ^ d;
                k = 0xCA62C1D6;
            }
            uint32_t temp = rol(a, 5) + f + e + k + w[i];
            e = d;
            d = c;
            c = rol(b, 30);
            b = a;
            a = temp;
        }

        state_[0] += a;
        state_[1] += b;
        state_[2] += c;
        state_[3] += d;
        state_[4] += e;
    }

    uint64_t len_{0};
    uint32_t state_[5];
    uint8_t buffer_[64];
};

// Base64 encoding
inline std::string base64_encode(const uint8_t* data, size_t len) {
    static const char kTable[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    out.reserve(((len + 2) / 3) * 4);

    for (size_t i = 0; i < len; i += 3) {
        uint32_t octet_a = i < len ? data[i] : 0;
        uint32_t octet_b = i + 1 < len ? data[i + 1] : 0;
        uint32_t octet_c = i + 2 < len ? data[i + 2] : 0;

        uint32_t triple = (octet_a << 16) | (octet_b << 8) | octet_c;

        out.push_back(kTable[(triple >> 18) & 0x3F]);
        out.push_back(kTable[(triple >> 12) & 0x3F]);
        out.push_back(i + 1 < len ? kTable[(triple >> 6) & 0x3F] : '=');
        out.push_back(i + 2 < len ? kTable[triple & 0x3F] : '=');
    }
    return out;
}

// Generate RFC 6455 Sec-WebSocket-Accept string from Sec-WebSocket-Key
inline std::string compute_ws_accept(const std::string& key) {
    static const std::string kGuid = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
    SHA1 sha1;
    sha1.update(key + kGuid);
    std::vector<uint8_t> digest = sha1.digest();
    return base64_encode(digest.data(), digest.size());
}

} // namespace Relay
