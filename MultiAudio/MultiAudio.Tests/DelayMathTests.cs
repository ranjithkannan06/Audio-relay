using Microsoft.VisualStudio.TestTools.UnitTesting;
using MultiAudio.Core;

namespace MultiAudio.Tests;

[TestClass]
public class DelayMathTests
{
    [TestMethod]
    [DataRow(0.0, 48000, 0)]
    [DataRow(10.0, 48000, 480)]
    [DataRow(25.0, 48000, 1200)]
    [DataRow(100.0, 48000, 4800)]
    [DataRow(210.0, 48000, 10080)]
    [DataRow(10.0, 44100, 441)]
    [DataRow(20.0, 44100, 882)]
    [DataRow(100.0, 44100, 4410)]
    public void TestDelayMsToFrames_ExactCalculations(double delayMs, int sampleRate, int expectedFrames)
    {
        int frames = DelayHelper.DelayMsToFrames(delayMs, sampleRate);
        Assert.AreEqual(expectedFrames, frames, $"Delay {delayMs}ms at {sampleRate}Hz should be {expectedFrames} frames.");
    }

    [TestMethod]
    public void TestDelayMsToFrames_Clamping()
    {
        Assert.AreEqual(0, DelayHelper.DelayMsToFrames(-50.0, 48000), "Negative delay must clamp to 0 frames.");
        int maxFrames = DelayHelper.DelayMsToFrames(6000.0, 48000);
        int expectedMaxFrames = DelayHelper.DelayMsToFrames(5000.0, 48000);
        Assert.AreEqual(expectedMaxFrames, maxFrames, "Delays above 5000ms must clamp to 5000ms frames.");
    }

    [TestMethod]
    public void TestFramesToDelayMs_RoundTrip()
    {
        int sampleRate = 48000;
        double originalMs = 150.0;
        int frames = DelayHelper.DelayMsToFrames(originalMs, sampleRate);
        double convertedMs = DelayHelper.FramesToDelayMs(frames, sampleRate);
        Assert.AreEqual(originalMs, convertedMs, 0.001, "Round trip conversion ms -> frames -> ms should be exact.");
    }

    [TestMethod]
    public void TestCalculateFrameDelta()
    {
        int sampleRate = 48000;

        // Increasing delay: delta is positive
        int deltaInc = DelayHelper.CalculateFrameDelta(50.0, 100.0, sampleRate);
        Assert.AreEqual(2400, deltaInc, "Increasing delay by 50ms should yield +2400 frames at 48kHz.");

        // Decreasing delay: delta is negative
        int deltaDec = DelayHelper.CalculateFrameDelta(100.0, 50.0, sampleRate);
        Assert.AreEqual(-2400, deltaDec, "Decreasing delay by 50ms should yield -2400 frames at 48kHz.");

        // Unchanged delay: delta is zero
        int deltaZero = DelayHelper.CalculateFrameDelta(75.0, 75.0, sampleRate);
        Assert.AreEqual(0, deltaZero, "Unchanged delay should yield 0 delta frames.");
    }
}
