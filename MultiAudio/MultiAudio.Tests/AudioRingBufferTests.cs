using System;
using System.Threading.Tasks;
using System.Linq;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using MultiAudio.Core;

namespace MultiAudio.Tests;

[TestClass]
public class AudioRingBufferTests
{
    [TestMethod]
    public void OversizedWritePreservesNewestSamplesAndCountsDiscardedFrames()
    {
        var ring = new AudioRingBuffer(4, 2);
        float[] data = Enumerable.Range(1, 16).Select(i => (float)i).ToArray();
        ring.Write(data, 0, 2);
        Assert.AreEqual(14, ring.Write(data, 1, 14));
        float[] result = new float[4];
        Assert.AreEqual(4, ring.Read(result, 0, 4));
        CollectionAssert.AreEqual(new float[] { 12, 13, 14, 15 }, result);
        Assert.AreEqual(6L, ring.OverflowFrames);
    }

    [TestMethod]
    public void TestRingBuffer_WriteAndReadIntegrity()
    {
        var buffer = new AudioRingBuffer(1024);
        float[] input = new float[256];
        for (int i = 0; i < input.Length; i++)
        {
            input[i] = (float)i / input.Length;
        }

        int written = buffer.Write(input, 0, input.Length);
        Assert.AreEqual(input.Length, written);
        Assert.AreEqual(input.Length, buffer.AvailableSamples);
        Assert.AreEqual(256f / 1024f, buffer.FillPercentage, 0.001f);

        float[] output = new float[256];
        int read = buffer.Read(output, 0, output.Length);
        Assert.AreEqual(256, read);
        Assert.AreEqual(0, buffer.AvailableSamples);

        for (int i = 0; i < input.Length; i++)
        {
            Assert.AreEqual(input[i], output[i], 0.0001f, $"Mismatch at index {i}");
        }
    }

    [TestMethod]
    public void TestRingBuffer_UnderflowHandling()
    {
        var buffer = new AudioRingBuffer(512);

        // Write 100 samples
        float[] input = new float[100];
        Array.Fill(input, 0.75f);
        buffer.Write(input, 0, 100);

        // Try reading 250 samples (150 samples more than available)
        float[] output = new float[250];
        Array.Fill(output, -1.0f); // Pre-fill with marker value

        int read = buffer.Read(output, 0, 250);
        Assert.AreEqual(100, read, "Read should return actual available samples.");

        // First 100 samples should be 0.75f
        for (int i = 0; i < 100; i++)
        {
            Assert.AreEqual(0.75f, output[i], 0.0001f);
        }

        // Remaining 150 samples must be zeroed (silence)
        for (int i = 100; i < 250; i++)
        {
            Assert.AreEqual(0.0f, output[i], 0.0001f, $"Sample at index {i} must be zeroed on underflow.");
        }

        Assert.AreEqual(150, buffer.UnderflowCount, "Underflow count should record missing 150 samples.");
    }

    [TestMethod]
    public void TestRingBuffer_OverflowHandling()
    {
        int capacity = 500;
        var buffer = new AudioRingBuffer(capacity);

        // Fill buffer to capacity
        float[] firstBatch = new float[capacity];
        Array.Fill(firstBatch, 1.0f);
        buffer.Write(firstBatch, 0, capacity);
        Assert.AreEqual(capacity, buffer.AvailableSamples);

        // Now write 200 more samples (causing 200 samples overflow)
        float[] secondBatch = new float[200];
        Array.Fill(secondBatch, 2.0f);
        buffer.Write(secondBatch, 0, 200);

        Assert.AreEqual(capacity, buffer.AvailableSamples, "Buffer should remain at capacity.");
        Assert.AreEqual(200, buffer.OverflowCount, "Overflow count should record 200 dropped samples.");

        // Reading capacity samples should give 300 of firstBatch (1.0f) and 200 of secondBatch (2.0f)
        float[] output = new float[capacity];
        int read = buffer.Read(output, 0, capacity);
        Assert.AreEqual(capacity, read);

        for (int i = 0; i < 300; i++)
        {
            Assert.AreEqual(1.0f, output[i], 0.0001f);
        }
        for (int i = 300; i < capacity; i++)
        {
            Assert.AreEqual(2.0f, output[i], 0.0001f);
        }
    }

    [TestMethod]
    public void TestRingBuffer_PreseedSilence()
    {
        var buffer = new AudioRingBuffer(1000);
        buffer.PreseedSilence(400);

        Assert.AreEqual(400, buffer.AvailableSamples);
        Assert.AreEqual(0.40f, buffer.FillPercentage, 0.001f);

        float[] dest = new float[400];
        int read = buffer.Read(dest, 0, 400);
        Assert.AreEqual(400, read);

        foreach (var sample in dest)
        {
            Assert.AreEqual(0.0f, sample, 0.0001f, "Preseeded samples must be zero silence.");
        }
    }

    [TestMethod]
    public void TestRingBuffer_AdjustDelay()
    {
        var buffer = new AudioRingBuffer(1000);

        // Write 200 active samples of 1.0f
        float[] input = new float[200];
        Array.Fill(input, 1.0f);
        buffer.Write(input, 0, 200);

        // Increase delay by 100 samples
        buffer.AdjustDelay(100);
        Assert.AreEqual(300, buffer.AvailableSamples, "Available samples should increase by 100 after delay increase.");

        // Read 100 samples -> should be 0.0f (inserted delay silence)
        float[] delaySamples = new float[100];
        buffer.Read(delaySamples, 0, 100);
        foreach (var s in delaySamples)
        {
            Assert.AreEqual(0.0f, s, 0.0001f, "Delay expansion must insert silence.");
        }

        // Next 200 samples -> should be original 1.0f samples
        float[] originalSamples = new float[200];
        buffer.Read(originalSamples, 0, 200);
        foreach (var s in originalSamples)
        {
            Assert.AreEqual(1.0f, s, 0.0001f, "Original audio samples should follow delay silence.");
        }

        // Now test decreasing delay: write 300 samples, trim 100
        buffer.Write(input, 0, 200);
        buffer.AdjustDelay(-100);
        Assert.AreEqual(100, buffer.AvailableSamples, "Trimming delay should drop 100 samples.");
    }

    [TestMethod]
    public void TestRingBuffer_ConcurrentReadWriteStress()
    {
        var buffer = new AudioRingBuffer(8192);
        int totalFrames = 50000;
        bool running = true;

        var writeTask = Task.Run(() =>
        {
            float[] chunk = new float[128];
            int framesWritten = 0;
            while (framesWritten < totalFrames)
            {
                for (int i = 0; i < chunk.Length; i++)
                {
                    chunk[i] = (float)Math.Sin(framesWritten + i);
                }
                buffer.Write(chunk, 0, chunk.Length);
                framesWritten += chunk.Length;
            }
            running = false;
        });

        var readTask = Task.Run(() =>
        {
            float[] dest = new float[128];
            long totalRead = 0;
            while (running || buffer.AvailableSamples > 0)
            {
                int r = buffer.Read(dest, 0, dest.Length);
                totalRead += r;
            }
            return totalRead;
        });

        Task.WaitAll(writeTask, readTask);
        Assert.IsTrue(readTask.Result > 0, "Reader should successfully consume streamed audio.");
    }
}
