#include "core/AdaptiveBufferTarget.hpp"
#include "core/AudioFiltering.hpp"
#include "core/AudioRingBuffer.hpp"
#include "core/DspUtils.hpp"
#include "core/LatencyServo.hpp"
#include "core/PulseAudioEngine.hpp"
#include "core/SettingsStorage.hpp"
#include <QTemporaryDir>

#include <cassert>
#include <cmath>
#include <cstdio>
#include <iostream>
#include <thread>
#include <vector>

using namespace multiaudio;

namespace {

int g_passed = 0;

#define ASSERT_TRUE(cond) do { \
    if (!(cond)) { \
        std::cerr << "FAIL at " << __FILE__ << ":" << __LINE__ << " -> " << #cond << "\n"; \
        std::abort(); \
    } \
} while(0)

#define ASSERT_NEAR(a, b, tol) do { \
    double _da = static_cast<double>(a), _db = static_cast<double>(b); \
    if (std::abs(_da - _db) > (tol)) { \
        std::cerr << "FAIL at " << __FILE__ << ":" << __LINE__ << " -> " << _da << " vs " << _db << "\n"; \
        std::abort(); \
    } \
} while(0)

void TestRingBufferWriteReadAndOverflow() {
    AudioRingBuffer ring(512, 2);
    ASSERT_TRUE(ring.UnderrunEvents() == 0);
    ASSERT_TRUE(ring.OverflowEvents() == 0);

    std::vector<float> dest(128, -1.0f);
    int r0 = ring.Read(dest.data(), 128);
    ASSERT_TRUE(r0 == 0);
    ASSERT_TRUE(ring.UnderrunEvents() == 1);
    ASSERT_TRUE(ring.UnderrunFrames() == 64);
    ASSERT_NEAR(dest[0], 0.0f, 1e-6);

    std::vector<float> src(1024, 0.25f);
    ring.Write(src.data(), 1024);
    ASSERT_TRUE(ring.OverflowEvents() >= 1);
    ASSERT_TRUE(ring.AvailableSamples() == 512);
    ring.SetTargetRetainSamples(64);
    src.back() = 0.85f;
    ring.Write(src.data(), 1024);
    ASSERT_TRUE(ring.AvailableSamples() == 64);
    ASSERT_TRUE(ring.Read(dest.data(), 64) == 64);
    ASSERT_NEAR(dest[63], 0.85f, 1e-6);

    ring.ResetCounters();
    ASSERT_TRUE(ring.UnderrunEvents() == 0);
    ASSERT_TRUE(ring.OverflowEvents() == 0);
    ++g_passed;
}

void TestRingBufferDelaySafetyAndCrossfade() {
    AudioRingBuffer ring(1000, 2);
    std::vector<float> src(800, 0.5f);
    ring.Write(src.data(), 800);
    ASSERT_TRUE(ring.AvailableSamples() == 800);

    // Attempt to insert more than free space (200 samples free)
    ring.AdjustDelay(500);
    ASSERT_TRUE(ring.AvailableSamples() == 1000);

    ring.DropExcess(100, 20);
    ASSERT_TRUE(ring.AvailableSamples() == 800);

    ring.InsertSilence(500, 20);
    ASSERT_TRUE(ring.AvailableSamples() <= 1000);
    ++g_passed;
}

void TestRingBufferConcurrentSpsc() {
    AudioRingBuffer ring(4096, 2);
    constexpr int totalSamples = 100000;

    std::thread producer([&]() {
        std::vector<float> chunk(256, 0.5f);
        int sent = 0;
        while (sent < totalSamples) {
            int n = std::min(256, totalSamples - sent);
            ring.Write(chunk.data(), n);
            sent += n;
        }
    });

    std::thread consumer([&]() {
        std::vector<float> chunk(256);
        int got = 0;
        while (got < totalSamples) {
            int n = std::min(256, totalSamples - got);
            ring.Read(chunk.data(), n);
            got += n;
        }
    });

    producer.join();
    consumer.join();
    ++g_passed;
}

void TestLatencyServoCoarseAndFine() {
    LatencyServo servo;
    auto res = servo.Update(500.0, 20.0, 48000.0, 0.010);
    ASSERT_TRUE(res.action == ServoCoarseAction::DropExcess);
    ASSERT_TRUE(res.frameDelta > 20000);
    ASSERT_TRUE(servo.SkipEvents() == 1);

    // Clock drift +200 ppm simulation
    LatencyServo driftServo;
    double qMs = 20.0;
    for (int i = 0; i < 1000; ++i) {
        qMs += 0.010 * (200.0 / 1'000'000.0) * 1000.0;
        auto s = driftServo.Update(qMs, 20.0, 48000.0, 0.010);
        if (s.action == ServoCoarseAction::DropExcess) {
            qMs -= (static_cast<double>(s.frameDelta) / 48000.0) * 1000.0;
        }
        qMs -= 0.010 * (driftServo.CurrentPpm() / 1'000'000.0) * 1000.0;
    }
    ASSERT_TRUE(std::abs(qMs - 20.0) < 10.0);
    ASSERT_TRUE(driftServo.CurrentPpm() <= 300.0 && driftServo.CurrentPpm() >= -300.0);
    ++g_passed;
}

void TestAdaptiveTargetAndDsp() {
    AdaptiveBufferTarget wired(false, BufferProfile::Low);
    ASSERT_NEAR(wired.CurrentTargetMs(), 10.0, 1e-6);
    wired.RecordUnderrun();
    ASSERT_NEAR(wired.CurrentTargetMs(), 20.0, 1e-6);
    for (int i = 0; i < 10; ++i) wired.RecordUnderrun();
    ASSERT_NEAR(wired.CurrentTargetMs(), 50.0, 1e-6);

    AdaptiveBufferTarget bt(true, BufferProfile::Balanced);
    ASSERT_NEAR(bt.CurrentTargetMs(), 40.0, 1e-6);
    ASSERT_NEAR(bt.FloorMs(), 30.0, 1e-6);

    // SoftLimiter check
    ASSERT_NEAR(SoftLimit(0.5f), 0.5f, 1e-5);
    ASSERT_TRUE(SoftLimit(2.5f) < 1.0f && SoftLimit(2.5f) > 0.89f);
    ASSERT_TRUE(SoftLimit(-2.5f) > -1.0f && SoftLimit(-2.5f) < -0.89f);

    // Stereo resampler 48k -> 44.1k
    StereoResampler rs;
    rs.Reset(48000.0, 44100.0);
    int inNeed = rs.PrepareInputFrames(441);
    ASSERT_TRUE(inNeed >= 475 && inNeed <= 485);
    std::vector<float> inBuf(static_cast<size_t>(inNeed * 2), 0.5f);
    std::vector<float> outBuf(441 * 2, 0.0f);
    rs.Process(inBuf.data(), inNeed, outBuf.data(), 441);
    ASSERT_NEAR(outBuf[800], 0.5f, 0.01f);
    ++g_passed;
}

void TestAudioFilteringRules() {
    ASSERT_TRUE(AudioFiltering::IsVirtualSink("multiaudio_virtual", "MultiCaster"));
    ASSERT_TRUE(AudioFiltering::ShouldExcludeSink("multiaudio_virtual", "MultiCaster"));
    ASSERT_TRUE(AudioFiltering::ShouldExcludeSink("alsa_output.pci.monitor", "Monitor of Speaker"));
    ASSERT_TRUE(AudioFiltering::ShouldExcludeSink("auto_null", "Dummy Output"));
    ASSERT_TRUE(!AudioFiltering::ShouldExcludeSink("alsa_output.pci-0000_00_1f.3.analog-stereo", "Built-in Audio Analog Stereo"));
    ASSERT_TRUE(!AudioFiltering::IsBluetoothSink("alsa_output.usb", "JBL Bluetooth Headphones"));
    ASSERT_TRUE(AudioFiltering::IsBluetoothSink("bluez_sink.12_34.a2dp_sink", "Wireless"));
    ASSERT_TRUE(AudioFiltering::IsBluetoothSink("bluez_output.AA_BB_CC_DD_EE_FF.1", "JBL Tune 520BT"));
    ASSERT_TRUE(!AudioFiltering::IsBluetoothSink("alsa_output.pci-0000_00_1f.3.analog-stereo", "Built-in Audio"));
    ++g_passed;
}

void TestSettingsPersistenceRoundtrip() {
    QTemporaryDir directory;
    ASSERT_TRUE(directory.isValid());
    const auto tmpPath = directory.filePath("nested/settings.json").toStdString();
    ASSERT_TRUE(!SettingsStorage::SaveImmediateToPath({}, ""));
    ASSERT_TRUE(!SettingsStorage::SaveImmediateToPath({}, directory.path().toStdString()));

    AppSettings s;
    s.masterVolume = 0.65f;
    s.masterMuted = true;
    s.autoAddNewDevices = false;
    s.keepMultiCasterAsDefault = true;
    s.restorePreviousOutputOnExit = false;
    s.profile = BufferProfile::LowLatencyWiredOnly;
    s.previousDefaultSink = "alsa_output.analog";
    SavedDeviceSettings dev;
    dev.deviceId = "bluez_output.test";
    dev.deviceName = "JBL Headphones";
    dev.volume = 0.42f;
    dev.muted = false;
    dev.delayMs = 120.0;
    dev.enabled = true;
    s.devices[dev.deviceId] = dev;

    ASSERT_TRUE(SettingsStorage::SaveImmediateToPath(s, tmpPath));
    AppSettings loaded = SettingsStorage::LoadFromPath(tmpPath);

    ASSERT_NEAR(loaded.masterVolume, 0.65f, 0.001f);
    ASSERT_TRUE(loaded.masterMuted);
    ASSERT_TRUE(!loaded.autoAddNewDevices);
    ASSERT_TRUE(loaded.keepMultiCasterAsDefault);
    ASSERT_TRUE(!loaded.restorePreviousOutputOnExit);
    ASSERT_TRUE(loaded.profile == BufferProfile::LowLatencyWiredOnly);
    ASSERT_TRUE(loaded.previousDefaultSink == "alsa_output.analog");
    ASSERT_TRUE(loaded.devices.count("bluez_output.test") == 1);
    ASSERT_NEAR(loaded.devices["bluez_output.test"].volume, 0.42f, 0.001f);
    ASSERT_NEAR(loaded.devices["bluez_output.test"].delayMs, 120.0, 0.1);

    std::remove(tmpPath.c_str());
    ++g_passed;
}

void TestPulseEngineSafeFallbackWithoutDaemon() {
    PulseAudioEngine engine;
    engine.Start();
    // Regardless of whether PulseAudio daemon runs in CI/WSL container, must not crash
    auto devices = engine.GetDevices();
    (void)devices;
    auto snap = engine.GetDiagnosticsSnapshot();
    (void)snap;
    engine.Stop();
    ++g_passed;
}

} // namespace

int main() {
    TestRingBufferWriteReadAndOverflow();
    TestRingBufferDelaySafetyAndCrossfade();
    TestRingBufferConcurrentSpsc();
    TestLatencyServoCoarseAndFine();
    TestAdaptiveTargetAndDsp();
    TestAudioFilteringRules();
    TestSettingsPersistenceRoundtrip();
    TestPulseEngineSafeFallbackWithoutDaemon();

    std::cout << "Passed! - Failed: 0, Passed: " << g_passed << ", Total: " << g_passed << "\n";
    return 0;
}
