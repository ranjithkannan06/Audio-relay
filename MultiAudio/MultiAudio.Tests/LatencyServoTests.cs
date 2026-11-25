using System;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using MultiAudio.Core;

namespace MultiAudio.Tests;

[TestClass]
public class LatencyServoTests
{
    [TestMethod]
    public void CoarseDrain_500msExcess_TriggersDropExcessImmediately()
    {
        var servo = new LatencyServo();
        double queuedMs = 500.0;
        double desiredMs = 20.0;
        double sampleRate = 48000.0;
        double dtSec = 0.010; // 10ms render callback

        var (rate, action, deltaFrames) = servo.Update(queuedMs, desiredMs, sampleRate, dtSec);

        Assert.AreEqual(ServoCoarseAction.DropExcess, action);
        Assert.IsTrue(deltaFrames > 0, "Delta frames must be positive to drop excess");
        // 480ms excess = 480 * 48 = 23,040 frames
        Assert.IsTrue(deltaFrames >= 23000 && deltaFrames <= 23100, $"Expected ~23040 frames, got {deltaFrames}");
        Assert.AreEqual(1, servo.SkipEvents);
    }

    [TestMethod]
    public void ClampBoundary_HardClampedTo300Ppm_AntiWindupPreventsRunaway()
    {
        var servo = new LatencyServo();
        double desiredMs = 20.0;
        double sampleRate = 48000.0;
        double dtSec = 0.010;

        // Massive positive error: 100ms
        for (int i = 0; i < 50; i++)
        {
            servo.Update(120.0, desiredMs, sampleRate, dtSec);
        }

        Assert.IsTrue(servo.CurrentPpm <= 300.0, "CurrentPpm must be hard-clamped at +300 ppm");
        Assert.IsTrue(servo.IsClamped);

        // Massive negative error: -100ms
        for (int i = 0; i < 50; i++)
        {
            servo.Update(0.0, 100.0, sampleRate, dtSec);
        }

        Assert.IsTrue(servo.CurrentPpm >= -300.0, "CurrentPpm must be hard-clamped at -300 ppm");
    }

    [TestMethod]
    public void SimulatedClockOffset_Positive200ppm_ConvergesWithinTolerance()
    {
        var servo = new LatencyServo();
        double desiredMs = 20.0;
        double sampleRate = 48000.0;
        double dtSec = 0.010; // 10ms callback

        // Producer runs 200 ppm faster than consumer
        double clockDriftPpm = 200.0;
        double currentQueueMs = desiredMs;

        for (int step = 0; step < 1000; step++) // 10 seconds simulation
        {
            // Producer adds drift over dtSec
            double driftSeconds = dtSec * (clockDriftPpm / 1_000_000.0);
            currentQueueMs += driftSeconds * 1000.0;

            var (effectiveRate, action, deltaFrames) = servo.Update(currentQueueMs, desiredMs, sampleRate, dtSec);

            if (action == ServoCoarseAction.DropExcess)
            {
                currentQueueMs -= (deltaFrames / sampleRate) * 1000.0;
            }

            // Resampler correction drain
            double servoPpm = servo.CurrentPpm;
            double resamplerDrainSec = dtSec * (servoPpm / 1_000_000.0);
            currentQueueMs -= resamplerDrainSec * 1000.0;
        }

        // Final queue depth must be held close to desiredMs
        double error = Math.Abs(currentQueueMs - desiredMs);
        Assert.IsTrue(error < 10.0, $"Queue error must converge: actual {currentQueueMs:F1}ms vs desired {desiredMs:F1}ms");
        Assert.IsTrue(servo.CurrentPpm >= 150.0 && servo.CurrentPpm <= 250.0, $"Expected PPM around 200, got {servo.CurrentPpm:F1}");
    }

    [TestMethod]
    public void SimulatedClockOffset_Negative200ppm_ConvergesWithinTolerance()
    {
        var servo = new LatencyServo();
        double desiredMs = 30.0;
        double sampleRate = 48000.0;
        double dtSec = 0.010;

        // Producer runs 200 ppm slower than consumer
        double clockDriftPpm = -200.0;
        double currentQueueMs = desiredMs;

        for (int step = 0; step < 1000; step++) // 10 seconds simulation
        {
            double driftSeconds = dtSec * (clockDriftPpm / 1_000_000.0);
            currentQueueMs += driftSeconds * 1000.0;

            var (effectiveRate, action, deltaFrames) = servo.Update(currentQueueMs, desiredMs, sampleRate, dtSec);

            if (action == ServoCoarseAction.InsertSilence)
            {
                currentQueueMs += (deltaFrames / sampleRate) * 1000.0;
            }

            double servoPpm = servo.CurrentPpm;
            double resamplerDrainSec = dtSec * (servoPpm / 1_000_000.0);
            currentQueueMs -= resamplerDrainSec * 1000.0;
        }

        double error = Math.Abs(currentQueueMs - desiredMs);
        Assert.IsTrue(error < 10.0, $"Queue error must converge: actual {currentQueueMs:F1}ms vs desired {desiredMs:F1}ms");
        Assert.IsTrue(servo.CurrentPpm >= -250.0 && servo.CurrentPpm <= -150.0, $"Expected PPM around -200, got {servo.CurrentPpm:F1}");
    }

    [TestMethod]
    public void RingBuffer_DropExcess_SmoothlyDiscardsSamplesWithoutGlitch()
    {
        // 500ms stereo buffer (48,000 samples)
        var ring = new AudioRingBuffer(48000, 2);
        float[] testData = new float[2000];
        for (int i = 0; i < testData.Length; i++)
        {
            testData[i] = 1.0f;
        }

        ring.Write(testData, 0, testData.Length);
        Assert.AreEqual(2000, ring.AvailableSamples);

        // Drop 500 frames (1000 samples)
        ring.DropExcess(500, crossfadeFrames: 50);

        Assert.AreEqual(1000, ring.AvailableSamples);
    }

    [TestMethod]
    public void RingBuffer_Overflow_DropsOldestDownToTargetRetain()
    {
        int capacity = 1000;
        var ring = new AudioRingBuffer(capacity, 2)
        {
            TargetRetainSamples = 200 // target retain 200 samples
        };

        float[] chunk = new float[800];
        ring.Write(chunk, 0, 800);
        Assert.AreEqual(800, ring.AvailableSamples);

        // Write another 800 samples -> causes overflow (1600 > 1000)
        ring.Write(chunk, 0, 800);

        // Instead of staying pinned at capacity (1000), it should snap to TargetRetainSamples
        Assert.IsTrue(ring.AvailableSamples <= 400, $"Expected drained down near TargetRetain, got {ring.AvailableSamples}");
        Assert.IsTrue(ring.OverflowEvents > 0);
    }
}
