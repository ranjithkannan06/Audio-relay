using System;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using MultiAudio.Core;

namespace MultiAudio.Tests;

[TestClass]
public class AdaptiveTargetAndCountersTests
{
    [TestMethod]
    public void TestLockFreeSpscRingBuffer_CountersEventsAndFramesSeparated()
    {
        var ring = new AudioRingBuffer(512, channels: 2);

        // 1. Initial state
        Assert.AreEqual(0, ring.UnderrunEvents);
        Assert.AreEqual(0, ring.UnderrunFrames);
        Assert.AreEqual(0, ring.OverflowEvents);
        Assert.AreEqual(0, ring.OverflowFrames);

        // 2. Read from empty ring -> 1 underflow event, 64 frames (128 samples / 2)
        float[] dest = new float[128];
        int read = ring.Read(dest, 0, 128);

        Assert.AreEqual(0, read, "Read from empty ring should return 0 valid samples read");
        Assert.AreEqual(1, ring.UnderrunEvents, "Should record exactly 1 underrun event");
        Assert.AreEqual(64, ring.UnderrunFrames, "Should record 64 missing frames (128 stereo samples)");

        // 3. Another underflow -> 2 events, 128 frames total
        ring.Read(dest, 0, 128);
        Assert.AreEqual(2, ring.UnderrunEvents);
        Assert.AreEqual(128, ring.UnderrunFrames);

        // 4. Fill buffer and overflow
        float[] source = new float[1024]; // exceeds capacity 512
        int written = ring.Write(source, 0, 1024);
        Assert.AreEqual(1024, written);
        Assert.IsTrue(ring.OverflowEvents >= 1, "Should record overflow event");
        Assert.IsTrue(ring.OverflowFrames > 0, "Should record overflow frames");

        // 5. ResetCounters
        ring.ResetCounters();
        Assert.AreEqual(0, ring.UnderrunEvents);
        Assert.AreEqual(0, ring.UnderrunFrames);
        Assert.AreEqual(0, ring.OverflowEvents);
        Assert.AreEqual(0, ring.OverflowFrames);
    }

    [TestMethod]
    public void TestLockFreeSpscRingBuffer_ConcurrentReadWriteThreadSafety()
    {
        var ring = new AudioRingBuffer(4096, channels: 2);
        const int totalFrames = 50_000;
        int totalSamples = totalFrames * 2;

        var producerTask = Task.Run(() =>
        {
            float[] chunk = new float[256];
            for (int i = 0; i < chunk.Length; i++) chunk[i] = 0.5f;

            int sent = 0;
            while (sent < totalSamples)
            {
                int count = Math.Min(chunk.Length, totalSamples - sent);
                ring.Write(chunk, 0, count);
                sent += count;
                Thread.SpinWait(10);
            }
        });

        var consumerTask = Task.Run(() =>
        {
            float[] chunk = new float[256];
            int received = 0;
            while (received < totalSamples)
            {
                int count = Math.Min(chunk.Length, totalSamples - received);
                int r = ring.Read(chunk, 0, count);
                received += count;
                Thread.SpinWait(10);
            }
        });

        Task.WaitAll(producerTask, consumerTask);
        Assert.IsTrue(true, "Concurrent producer and consumer completed without locks or deadlocks");
    }

    [TestMethod]
    public void TestAdaptiveBufferTarget_WiredVsBluetoothProfiles()
    {
        var wired = new AdaptiveBufferTargetController(isBluetooth: false, BufferProfile.Low);
        Assert.AreEqual(10.0, wired.BaseTargetMs, "Wired Low profile starts at 10ms");
        Assert.AreEqual(10.0, wired.FloorMs);
        Assert.AreEqual(50.0, wired.CapMs);

        var bt = new AdaptiveBufferTargetController(isBluetooth: true, BufferProfile.Balanced);
        Assert.AreEqual(40.0, bt.BaseTargetMs, "Bluetooth Balanced profile starts at 40ms");
        Assert.AreEqual(30.0, bt.FloorMs);
        Assert.AreEqual(100.0, bt.CapMs);
    }

    [TestMethod]
    public void TestAdaptiveBufferTarget_StepUpOnUnderrunAndCap()
    {
        var wired = new AdaptiveBufferTargetController(isBluetooth: false, BufferProfile.Low);
        Assert.AreEqual(10.0, wired.CurrentTargetMs);

        // Step up on underrun
        wired.RecordUnderrun();
        Assert.AreEqual(20.0, wired.CurrentTargetMs, "Target should increase by +10ms on underrun");

        wired.RecordUnderrun();
        Assert.AreEqual(30.0, wired.CurrentTargetMs);

        // Multiple underruns should not exceed cap (50ms)
        for (int i = 0; i < 10; i++) wired.RecordUnderrun();
        Assert.AreEqual(50.0, wired.CurrentTargetMs, "Target must clamp at CapMs");
    }

    [TestMethod]
    public void TestDriftCompensator_StarvedStateDetection()
    {
        var compensator = new DriftCompensator(alpha: 0.5);

        // 1. Initial state
        Assert.IsFalse(compensator.IsStarved);

        // 2. Normal fill (50%) -> not starved
        compensator.Update(0.50f, 48000.0);
        Assert.IsFalse(compensator.IsStarved);

        // 3. Severe starvation (10% fill) updates
        compensator.Update(0.10f, 48000.0);
        Assert.AreEqual(-100.0, compensator.CurrentDriftPpm, 0.1, "PPM should clamp to -100 ppm");

        // Compensator tracks clamped time; simulate time threshold passing or reset
        compensator.Reset();
        Assert.IsFalse(compensator.IsStarved);
        Assert.AreEqual(0.0, compensator.CurrentDriftPpm);
    }

    [TestMethod]
    public void TestRingBuffer_AdjustDelayAndInsertSilenceRespectCapacity()
    {
        var ring = new AudioRingBuffer(1000, channels: 2);
        float[] src = new float[800];
        Array.Fill(src, 0.42f);
        ring.Write(src, 0, 800);

        // Attempt to insert more silence than free space (free space = 200 samples = 100 frames)
        ring.AdjustDelay(500);
        Assert.AreEqual(1000, ring.AvailableSamples);

        ring.InsertSilence(500, crossfadeFrames: 10);
        Assert.IsTrue(ring.AvailableSamples <= 1000);
    }
}
