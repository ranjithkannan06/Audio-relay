#pragma once

#include <vector>
#include <atomic>
#include <cstdint>
#include <cstring>
#include <algorithm>

namespace Relay {

// Cache line size on x86_64
constexpr size_t CACHE_LINE_SIZE = 64;

/**
 * Lock-free Single-Producer Single-Consumer (SPSC) Byte Ring Buffer.
 * Designed for ultra-low latency real-time audio threads.
 * No memory allocations on the hot path, cache-aligned head/tail pointers.
 */
class LockFreeAudioRingBuffer {
public:
    explicit LockFreeAudioRingBuffer(size_t capacity_bytes = 1024 * 512) // 512 KB buffer (~2.7 sec at 48kHz stereo 16-bit)
        : capacity_(capacity_bytes),
          buffer_(capacity_bytes) {
        head_.store(0, std::memory_order_relaxed);
        tail_.store(0, std::memory_order_relaxed);
    }

    ~LockFreeAudioRingBuffer() = default;

    // Prevent copies
    LockFreeAudioRingBuffer(const LockFreeAudioRingBuffer&) = delete;
    LockFreeAudioRingBuffer& operator=(const LockFreeAudioRingBuffer&) = delete;

    size_t capacity() const noexcept { return capacity_; }

    /**
     * Producer: Push bytes into ring buffer.
     * If space is insufficient, returns false (or drops oldest in drop_oldest mode).
     */
    bool write(const uint8_t* data, size_t bytes, bool drop_oldest_on_full = true) noexcept {
        if (!data || bytes == 0 || bytes > capacity_) return false;

        size_t current_head = head_.load(std::memory_order_relaxed);
        size_t current_tail = tail_.load(std::memory_order_acquire);

        size_t occupied = (current_head >= current_tail) 
                            ? (current_head - current_tail) 
                            : (capacity_ - (current_tail - current_head));
        size_t free_space = capacity_ - occupied - 1;

        if (bytes > free_space) {
            if (!drop_oldest_on_full) {
                return false;
            }
            // Advance tail to make room (prevent latency buildup / buffer bloat)
            size_t bytes_to_discard = bytes - free_space;
            size_t new_tail = (current_tail + bytes_to_discard) % capacity_;
            tail_.store(new_tail, std::memory_order_release);
        }

        // Write data (potentially split across ring boundary)
        size_t first_chunk = (std::min)(bytes, capacity_ - current_head);
        std::memcpy(&buffer_[current_head], data, first_chunk);

        if (bytes > first_chunk) {
            std::memcpy(&buffer_[0], data + first_chunk, bytes - first_chunk);
        }

        size_t new_head = (current_head + bytes) % capacity_;
        head_.store(new_head, std::memory_order_release);
        return true;
    }

    /**
     * Consumer: Read up to max_bytes from the ring buffer.
     * Returns actual bytes read.
     */
    size_t read(uint8_t* out_data, size_t max_bytes) noexcept {
        if (!out_data || max_bytes == 0) return 0;

        size_t current_tail = tail_.load(std::memory_order_relaxed);
        size_t current_head = head_.load(std::memory_order_acquire);

        if (current_tail == current_head) return 0; // Empty

        size_t available = (current_head >= current_tail)
                               ? (current_head - current_tail)
                               : (capacity_ - (current_tail - current_head));

        size_t to_read = (std::min)(max_bytes, available);

        size_t first_chunk = (std::min)(to_read, capacity_ - current_tail);
        std::memcpy(out_data, &buffer_[current_tail], first_chunk);

        if (to_read > first_chunk) {
            std::memcpy(out_data + first_chunk, &buffer_[0], to_read - first_chunk);
        }

        size_t new_tail = (current_tail + to_read) % capacity_;
        tail_.store(new_tail, std::memory_order_release);
        return to_read;
    }

    size_t available_read() const noexcept {
        size_t current_tail = tail_.load(std::memory_order_relaxed);
        size_t current_head = head_.load(std::memory_order_acquire);
        if (current_tail == current_head) return 0;
        return (current_head >= current_tail)
                   ? (current_head - current_tail)
                   : (capacity_ - (current_tail - current_head));
    }

    void clear() noexcept {
        head_.store(0, std::memory_order_relaxed);
        tail_.store(0, std::memory_order_relaxed);
    }

private:
    const size_t capacity_;
    std::vector<uint8_t> buffer_;

    // Prevent false sharing by putting head and tail on separate cache lines
    alignas(CACHE_LINE_SIZE) std::atomic<size_t> head_{0};
    alignas(CACHE_LINE_SIZE) std::atomic<size_t> tail_{0};
};

} // namespace Relay
