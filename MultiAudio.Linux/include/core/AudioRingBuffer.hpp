#pragma once

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <vector>

namespace multiaudio {

/**
 * Lock-free Single-Producer Single-Consumer (SPSC) circular buffer
 * for interleaved stereo float32 audio samples.
 * Zero allocations on Read / Write hot paths.
 */
class AudioRingBuffer {
public:
    explicit AudioRingBuffer(int capacitySamples = 48000, int channels = 2)
        : capacitySamples_(std::max(channels, capacitySamples)),
          channels_(std::max(1, channels)),
          buffer_(static_cast<size_t>(capacitySamples_), 0.0f) {}

    int CapacitySamples() const { return capacitySamples_; }
    int Channels() const { return channels_; }

    void SetTargetRetainSamples(int samples) {
        targetRetainSamples_.store(std::max(0, samples), std::memory_order_relaxed);
    }

    int TargetRetainSamples() const {
        return targetRetainSamples_.load(std::memory_order_relaxed);
    }

    int AvailableSamples() const {
        int64_t w = writePos_.load(std::memory_order_acquire);
        int64_t r = readPos_.load(std::memory_order_acquire);
        int64_t avail = std::clamp<int64_t>(w - r, 0, capacitySamples_);
        return static_cast<int>(avail);
    }

    float FillPercentage() const {
        return capacitySamples_ > 0 ? static_cast<float>(AvailableSamples()) / static_cast<float>(capacitySamples_) : 0.0f;
    }

    int64_t UnderrunEvents() const { return underflowEvents_.load(std::memory_order_relaxed); }
    int64_t UnderrunFrames() const { return underflowFrames_.load(std::memory_order_relaxed); }
    int64_t OverflowEvents() const { return overflowEvents_.load(std::memory_order_relaxed); }
    int64_t OverflowFrames() const { return overflowFrames_.load(std::memory_order_relaxed); }

    int Write(const float* source, int count) {
        if (!source || count <= 0) return 0;

        int64_t r = readPos_.load(std::memory_order_acquire);
        int64_t w = writePos_.load(std::memory_order_relaxed);

        // Guard if single write exceeds entire ring capacity
        if (count > capacitySamples_) {
            int skip = count - capacitySamples_;
            source += skip;
            count = capacitySamples_;
            overflowEvents_.fetch_add(1, std::memory_order_relaxed);
            overflowFrames_.fetch_add(skip / channels_, std::memory_order_relaxed);
        }

        int64_t available = std::max<int64_t>(0, w - r);
        int64_t freeSpace = capacitySamples_ - available;

        if (count > freeSpace) {
            int64_t overflow = count - freeSpace;
            overflowEvents_.fetch_add(1, std::memory_order_relaxed);
            overflowFrames_.fetch_add(overflow / channels_, std::memory_order_relaxed);

            int64_t drop = overflow;
            int retain = TargetRetainSamples();
            if (retain > 0) {
                int64_t desiredAvail = std::min<int64_t>(retain, capacitySamples_ - count);
                drop = std::max<int64_t>(overflow, (available + count) - desiredAvail);
            }
            r += drop;
            readPos_.store(r, std::memory_order_release);
        }

        int startIdx = WrapIndex(w);
        int first = std::min(count, capacitySamples_ - startIdx);
        std::copy(source, source + first, buffer_.data() + startIdx);

        int second = count - first;
        if (second > 0) {
            std::copy(source + first, source + first + second, buffer_.data());
        }

        writePos_.store(w + count, std::memory_order_release);
        return count;
    }

    int Read(float* destination, int count) {
        if (!destination || count <= 0) return 0;

        int64_t w = writePos_.load(std::memory_order_acquire);
        int64_t r = readPos_.load(std::memory_order_relaxed);

        int64_t available = std::max<int64_t>(0, w - r);
        int toRead = static_cast<int>(std::min<int64_t>(count, available));

        if (toRead > 0) {
            int startIdx = WrapIndex(r);
            int first = std::min(toRead, capacitySamples_ - startIdx);
            std::copy(buffer_.data() + startIdx, buffer_.data() + startIdx + first, destination);

            int second = toRead - first;
            if (second > 0) {
                std::copy(buffer_.data(), buffer_.data() + second, destination + first);
            }

            readPos_.store(r + toRead, std::memory_order_release);
        }

        if (toRead < count) {
            int missing = count - toRead;
            std::fill(destination + toRead, destination + count, 0.0f);
            underflowEvents_.fetch_add(1, std::memory_order_relaxed);
            underflowFrames_.fetch_add(missing / channels_, std::memory_order_relaxed);
        }

        return toRead;
    }

    void PreseedSilence(int samples) {
        Clear();
        int seed = std::clamp(samples, 0, capacitySamples_);
        std::fill(buffer_.begin(), buffer_.end(), 0.0f);
        readPos_.store(0, std::memory_order_release);
        writePos_.store(seed, std::memory_order_release);
    }

    void AdjustDelay(int sampleDelta) {
        if (sampleDelta > 0) {
            int maxInsertable = std::max(0, capacitySamples_ - AvailableSamples());
            int safeDelta = std::min(sampleDelta, maxInsertable);
            if (safeDelta <= 0) return;

            int64_t r = readPos_.load(std::memory_order_acquire) - safeDelta;
            readPos_.store(r, std::memory_order_release);

            int startIdx = WrapIndex(r);
            int first = std::min(safeDelta, capacitySamples_ - startIdx);
            std::fill(buffer_.data() + startIdx, buffer_.data() + startIdx + first, 0.0f);
            int second = safeDelta - first;
            if (second > 0) {
                std::fill(buffer_.data(), buffer_.data() + second, 0.0f);
            }
        } else if (sampleDelta < 0) {
            int64_t w = writePos_.load(std::memory_order_acquire);
            int64_t r = readPos_.load(std::memory_order_acquire);
            int64_t avail = std::max<int64_t>(0, w - r);
            int64_t drop = std::min<int64_t>(avail, -sampleDelta);
            readPos_.store(r + drop, std::memory_order_release);
        }
    }

    void DropExcess(int framesToDrop, int crossfadeFrames = 240) {
        if (framesToDrop <= 0) return;
        int64_t w = writePos_.load(std::memory_order_acquire);
        int64_t r = readPos_.load(std::memory_order_relaxed);
        int64_t avail = std::max<int64_t>(0, w - r);
        int samplesToDrop = framesToDrop * channels_;

        if (samplesToDrop >= avail) {
            readPos_.store(w, std::memory_order_release);
            return;
        }

        int xfadeSamples = std::min(crossfadeFrames * channels_, static_cast<int>(avail - samplesToDrop));
        if (xfadeSamples > 0) {
            for (int i = 0; i < xfadeSamples; ++i) {
                float t = static_cast<float>(i) / static_cast<float>(xfadeSamples);
                int oldIdx = WrapIndex(r + i);
                int newIdx = WrapIndex(r + samplesToDrop + i);
                buffer_[newIdx] = (1.0f - t) * buffer_[oldIdx] + t * buffer_[newIdx];
            }
        }
        readPos_.store(r + samplesToDrop, std::memory_order_release);
    }

    void InsertSilence(int framesToInsert, int crossfadeFrames = 240) {
        if (framesToInsert <= 0) return;
        int64_t w = writePos_.load(std::memory_order_acquire);
        int64_t curR = readPos_.load(std::memory_order_relaxed);
        int64_t avail = std::max<int64_t>(0, w - curR);
        int maxInsertSamples = std::max(0, capacitySamples_ - static_cast<int>(avail));
        int samplesToInsert = std::min(framesToInsert * channels_, maxInsertSamples);
        if (samplesToInsert <= 0) return;

        int64_t newR = curR - samplesToInsert;
        int xfadeSamples = std::min(crossfadeFrames * channels_, samplesToInsert);

        for (int i = 0; i < samplesToInsert; ++i) {
            int idx = WrapIndex(newR + i);
            if (i < xfadeSamples) {
                float factor = 1.0f - (static_cast<float>(i) / static_cast<float>(xfadeSamples));
                buffer_[idx] *= factor;
            } else {
                buffer_[idx] = 0.0f;
            }
        }
        readPos_.store(newR, std::memory_order_release);
    }

    void Clear() {
        int64_t w = writePos_.load(std::memory_order_acquire);
        readPos_.store(w, std::memory_order_release);
    }

    void ResetCounters() {
        underflowEvents_.store(0, std::memory_order_relaxed);
        underflowFrames_.store(0, std::memory_order_relaxed);
        overflowEvents_.store(0, std::memory_order_relaxed);
        overflowFrames_.store(0, std::memory_order_relaxed);
    }

private:
    int WrapIndex(int64_t pos) const {
        int idx = static_cast<int>(pos % capacitySamples_);
        return idx < 0 ? idx + capacitySamples_ : idx;
    }

    const int capacitySamples_;
    const int channels_;
    std::vector<float> buffer_;

    alignas(64) std::atomic<int64_t> writePos_{0};
    alignas(64) std::atomic<int64_t> readPos_{0};
    std::atomic<int> targetRetainSamples_{0};

    std::atomic<int64_t> underflowEvents_{0};
    std::atomic<int64_t> underflowFrames_{0};
    std::atomic<int64_t> overflowEvents_{0};
    std::atomic<int64_t> overflowFrames_{0};
};

} // namespace multiaudio
