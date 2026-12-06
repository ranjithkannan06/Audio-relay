#pragma once

#include "Types.hpp"
#include <algorithm>
#include <chrono>

namespace multiaudio {

class AdaptiveBufferTarget {
public:
    AdaptiveBufferTarget(bool isBluetooth, BufferProfile profile = BufferProfile::Balanced)
        : isBluetooth_(isBluetooth) {
        Configure(isBluetooth, profile);
    }

    void Configure(bool isBluetooth, BufferProfile profile) {
        isBluetooth_ = isBluetooth;
        if (isBluetooth) {
            baseTargetMs_ = (profile == BufferProfile::Safe) ? 80.0
                : (profile == BufferProfile::Balanced ? 40.0 : 30.0);
            floorMs_ = 30.0;
            capMs_ = 100.0;
        } else {
            baseTargetMs_ = (profile == BufferProfile::Low || profile == BufferProfile::LowLatencyWiredOnly) ? 10.0
                : (profile == BufferProfile::Balanced ? 20.0 : 40.0);
            floorMs_ = 10.0;
            capMs_ = 50.0;
        }
        Reset();
    }

    double CurrentTargetMs() const { return currentTargetMs_; }
    double FloorMs() const { return floorMs_; }
    double CapMs() const { return capMs_; }

    void RecordUnderrun() {
        lastUnderrun_ = std::chrono::steady_clock::now();
        currentTargetMs_ = std::min(capMs_, currentTargetMs_ + StepUpMs);
    }

    void UpdateStability() {
        auto now = std::chrono::steady_clock::now();
        double secSinceUnderrun = std::chrono::duration<double>(now - lastUnderrun_).count();
        double secSinceStepDown = std::chrono::duration<double>(now - lastStepDown_).count();

        if (secSinceUnderrun >= StabilityHysteresisSec && secSinceStepDown >= StabilityHysteresisSec) {
            if (currentTargetMs_ > floorMs_) {
                currentTargetMs_ = std::max(floorMs_, currentTargetMs_ - StepDownMs);
                lastStepDown_ = now;
            }
        }
    }

    void Reset() {
        currentTargetMs_ = baseTargetMs_;
        auto now = std::chrono::steady_clock::now();
        lastUnderrun_ = now;
        lastStepDown_ = now;
    }

private:
    static constexpr double StepUpMs = 10.0;
    static constexpr double StepDownMs = 5.0;
    static constexpr double StabilityHysteresisSec = 30.0;

    bool isBluetooth_ = false;
    double baseTargetMs_ = 20.0;
    double floorMs_ = 10.0;
    double capMs_ = 50.0;
    double currentTargetMs_ = 20.0;
    std::chrono::steady_clock::time_point lastUnderrun_;
    std::chrono::steady_clock::time_point lastStepDown_;
};

} // namespace multiaudio
