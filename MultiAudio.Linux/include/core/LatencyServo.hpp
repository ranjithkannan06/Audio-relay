#pragma once

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>

namespace multiaudio {

enum class ServoCoarseAction {
    None = 0,
    DropExcess = 1,
    InsertSilence = 2
};

struct ServoUpdateResult {
    double effectiveRate = 48000.0;
    ServoCoarseAction action = ServoCoarseAction::None;
    int frameDelta = 0;
};

/**
 * Two-stage latency servo controller:
 * - Coarse Stage: crossfaded skip/insert when |error| > 20ms, rate-limited to 250ms.
 * - Fine Stage: PI controller clamped to +/-300 ppm with anti-windup.
 */
class LatencyServo {
public:
    static constexpr double DefaultCoarseThresholdMs = 20.0;
    static constexpr double TargetToleranceMs = 5.0;
    static constexpr double CoarseRateLimitSec = 0.250;
    static constexpr double MaxPpm = 300.0;
    static constexpr double ClampTimeoutSec = 5.0;
    static constexpr double StandingQueueThresholdSec = 2.0;

    double Kp = 20.0;
    double Ki = 15.0;
    double CoarseThresholdMs = DefaultCoarseThresholdMs;

    LatencyServo() { Reset(); }

    double CurrentPpm() const { return currentPpm_; }
    double LastErrorMs() const { return lastErrorMs_; }
    int64_t SkipEvents() const { return skipEvents_; }
    bool IsStandingQueue() const { return isStandingQueue_; }
    bool IsClamped() const { return std::abs(currentPpm_) >= (MaxPpm - 0.1); }

    ServoUpdateResult Update(double queuedMs, double desiredQueueMs, double baseSampleRate, double dtSec) {
        double errorMs = queuedMs - desiredQueueMs;
        lastErrorMs_ = errorMs;

        auto now = std::chrono::steady_clock::now();

        // 1. Standing Queue detection
        if (std::abs(errorMs) > CoarseThresholdMs) {
            if (!hasStandingStart_) {
                hasStandingStart_ = true;
                standingStart_ = now;
            } else {
                double dur = std::chrono::duration<double>(now - standingStart_).count();
                if (dur >= StandingQueueThresholdSec) {
                    isStandingQueue_ = true;
                }
            }
        } else {
            hasStandingStart_ = false;
            isStandingQueue_ = false;
        }

        // 2. Coarse correction check
        bool coarseDueToError = std::abs(errorMs) > CoarseThresholdMs;
        bool coarseDueToClamp = false;

        if (IsClamped() && std::abs(errorMs) > TargetToleranceMs) {
            if (!hasClampStart_) {
                hasClampStart_ = true;
                clampStart_ = now;
            } else {
                double dur = std::chrono::duration<double>(now - clampStart_).count();
                if (dur >= ClampTimeoutSec) {
                    coarseDueToClamp = true;
                }
            }
        } else {
            hasClampStart_ = false;
        }

        ServoCoarseAction action = ServoCoarseAction::None;
        int frameDelta = 0;

        double timeSinceLastSkip = !hasLastSkip_
            ? 999.0
            : std::chrono::duration<double>(now - lastSkip_).count();

        if ((coarseDueToError || coarseDueToClamp) && timeSinceLastSkip >= CoarseRateLimitSec) {
            hasLastSkip_ = true;
            lastSkip_ = now;
            ++skipEvents_;
            hasClampStart_ = false;
            integral_ = 0.0;

            frameDelta = std::max(1, static_cast<int>(std::llround((std::abs(errorMs) * baseSampleRate) / 1000.0)));
            action = errorMs > 0.0 ? ServoCoarseAction::DropExcess : ServoCoarseAction::InsertSilence;
        }

        // 3. Fine PI resampler control with anti-windup
        double pTerm = Kp * errorMs;
        bool canIntegrate = !(currentPpm_ >= MaxPpm && errorMs > 0.0) && !(currentPpm_ <= -MaxPpm && errorMs < 0.0);
        if (canIntegrate && dtSec > 0.0 && dtSec < 1.0) {
            integral_ = std::clamp(integral_ + Ki * errorMs * dtSec, -MaxPpm, MaxPpm);
        }

        currentPpm_ = std::clamp(pTerm + integral_, -MaxPpm, MaxPpm);
        double effectiveRate = baseSampleRate * (1.0 + currentPpm_ / 1'000'000.0);
        return { effectiveRate, action, frameDelta };
    }

    void Reset() {
        integral_ = 0.0;
        currentPpm_ = 0.0;
        lastErrorMs_ = 0.0;
        hasClampStart_ = false;
        hasStandingStart_ = false;
        isStandingQueue_ = false;
        hasLastSkip_ = false;
    }

    void ResetStats() {
        skipEvents_ = 0;
    }

private:
    double integral_ = 0.0;
    double currentPpm_ = 0.0;
    double lastErrorMs_ = 0.0;
    int64_t skipEvents_ = 0;
    bool isStandingQueue_ = false;

    bool hasLastSkip_ = false;
    bool hasClampStart_ = false;
    bool hasStandingStart_ = false;
    std::chrono::steady_clock::time_point lastSkip_;
    std::chrono::steady_clock::time_point clampStart_;
    std::chrono::steady_clock::time_point standingStart_;
};

} // namespace multiaudio
