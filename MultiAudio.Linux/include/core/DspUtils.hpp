#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>

namespace multiaudio {

/**
 * Transparent tanh soft limiter at -1 dBFS (0.89125 linear).
 */
inline float SoftLimit(float sample) {
    constexpr float threshold = 0.89125f;
    float absVal = std::abs(sample);
    if (absVal <= threshold) return sample;
    float excess = absVal - threshold;
    float compressed = threshold + (1.0f - threshold) * std::tanh(excess / (1.0f - threshold));
    return (sample < 0.0f ? -1.0f : 1.0f) * std::min(compressed, 0.999f);
}

/**
 * Continuous zero-allocation stereo linear resampler for clock drift compensation
 * and source->sink rate conversion (e.g. 48 kHz capture -> 44.1 kHz Bluetooth sink).
 */
class StereoResampler {
public:
    void Reset(double srcRate = 48000.0, double dstRate = 48000.0) {
        srcRate_ = std::max(1000.0, srcRate);
        dstRate_ = std::max(1000.0, dstRate);
        phase_ = 0.0;
        prevL_ = 0.0f;
        prevR_ = 0.0f;
    }

    void SetRates(double srcRate, double dstRate) {
        srcRate_ = std::max(1000.0, srcRate);
        dstRate_ = std::max(1000.0, dstRate);
    }

    int PrepareInputFrames(int outputFrames) const {
        double ratio = srcRate_ / dstRate_;
        double endPos = phase_ + static_cast<double>(outputFrames) * ratio;
        return std::max(0, static_cast<int>(std::floor(endPos)));
    }

    void Process(const float* inInterleaved, int inFrames, float* outInterleaved, int outFrames) {
        if (outFrames <= 0) return;

        double ratio = srcRate_ / dstRate_;
        double pos = phase_;

        for (int f = 0; f < outFrames; ++f) {
            int idx0 = static_cast<int>(std::floor(pos));
            float frac = static_cast<float>(pos - static_cast<double>(idx0));

            float l0 = SampleChannel(inInterleaved, inFrames, idx0 - 1, 0, prevL_);
            float r0 = SampleChannel(inInterleaved, inFrames, idx0 - 1, 1, prevR_);
            float l1 = SampleChannel(inInterleaved, inFrames, idx0, 0, inFrames > 0 ? inInterleaved[(inFrames - 1) * 2] : prevL_);
            float r1 = SampleChannel(inInterleaved, inFrames, idx0, 1, inFrames > 0 ? inInterleaved[(inFrames - 1) * 2 + 1] : prevR_);

            outInterleaved[f * 2] = l0 + (l1 - l0) * frac;
            outInterleaved[f * 2 + 1] = r0 + (r1 - r0) * frac;
            pos += ratio;
        }

        int consumed = PrepareInputFrames(outFrames);
        if (inFrames > 0) {
            int tailIdx = std::min(inFrames - 1, std::max(0, consumed - 1));
            prevL_ = inInterleaved[tailIdx * 2];
            prevR_ = inInterleaved[tailIdx * 2 + 1];
        }
        phase_ = pos - static_cast<double>(consumed);
        if (phase_ < 0.0) phase_ = 0.0;
        if (phase_ >= 1.0) phase_ -= std::floor(phase_);
    }

private:
    static float SampleChannel(const float* buf, int frames, int frameIdx, int ch, float fallback) {
        if (!buf || frames <= 0 || frameIdx < 0) return fallback;
        if (frameIdx >= frames) return buf[(frames - 1) * 2 + ch];
        return buf[frameIdx * 2 + ch];
    }

    double srcRate_ = 48000.0;
    double dstRate_ = 48000.0;
    double phase_ = 0.0;
    float prevL_ = 0.0f;
    float prevR_ = 0.0f;
};

} // namespace multiaudio
