using Microsoft.VisualStudio.TestTools.UnitTesting;
using MultiAudio.Core;
using NAudio.Dsp;

namespace MultiAudio.Tests;

[TestClass]
public class DriftCompensationTests
{
    [TestMethod]
    public void TestDriftPpm_AtTargetFill_ReturnsZero()
    {
        double ppm = DriftCompensator.CalculatePpm(0.50, 0.50);
        Assert.AreEqual(0.0, ppm, 0.0001, "At target fill (50%), drift PPM should be exactly 0.");
    }

    [TestMethod]
    public void TestDriftPpm_ClampedTo100Ppm()
    {
        // High fill: 90% (error = +0.40) -> 0.40 * 500 = 200 -> clamps to +100
        double ppmHigh = DriftCompensator.CalculatePpm(0.90, 0.50);
        Assert.AreEqual(100.0, ppmHigh, 0.0001, "Drift PPM must clamp to +100 ppm.");

        // Very high fill: 100%
        double ppmMax = DriftCompensator.CalculatePpm(1.0, 0.50);
        Assert.AreEqual(100.0, ppmMax, 0.0001, "Drift PPM at 100% fill must clamp to +100 ppm.");

        // Low fill: 10% (error = -0.40) -> clamps to -100
        double ppmLow = DriftCompensator.CalculatePpm(0.10, 0.50);
        Assert.AreEqual(-100.0, ppmLow, 0.0001, "Drift PPM must clamp to -100 ppm.");

        // Empty fill: 0%
        double ppmEmpty = DriftCompensator.CalculatePpm(0.0, 0.50);
        Assert.AreEqual(-100.0, ppmEmpty, 0.0001, "Drift PPM at 0% fill must clamp to -100 ppm.");
    }

    [TestMethod]
    public void TestCalculateEffectiveSourceRate()
    {
        double baseRate = 48000.0;

        // Zero drift
        double rateZero = DriftCompensator.CalculateEffectiveSourceRate(baseRate, 0.0);
        Assert.AreEqual(48000.0, rateZero, 0.0001);

        // +100 ppm -> 48000 * (1 + 0.000100) = 48004.8
        double ratePlus100 = DriftCompensator.CalculateEffectiveSourceRate(baseRate, 100.0);
        Assert.AreEqual(48004.8, ratePlus100, 0.001);

        // -100 ppm -> 48000 * (1 - 0.000100) = 47995.2
        double rateMinus100 = DriftCompensator.CalculateEffectiveSourceRate(baseRate, -100.0);
        Assert.AreEqual(47995.2, rateMinus100, 0.001);
    }

    [TestMethod]
    public void TestDriftCompensator_EwmaSmoothing()
    {
        var compensator = new DriftCompensator(alpha: 0.1);
        Assert.AreEqual(0.50, compensator.EwmaFill, 0.001);

        // Feed step input of 0.80 repeatedly
        for (int i = 0; i < 5; i++)
        {
            compensator.Update(0.80f, 48000.0);
        }

        // Ewma should have smoothly moved toward 0.80 without jumping instantly
        Assert.IsTrue(compensator.EwmaFill > 0.50, "EWMA should increase.");
        Assert.IsTrue(compensator.EwmaFill < 0.80, "EWMA should smoothly lag the step input.");
        Assert.IsTrue(compensator.CurrentDriftPpm > 0.0, "Drift PPM should be positive for high fill.");
    }

    [TestMethod]
    public void TestWdlResamplerWithDriftRates()
    {
        var resampler = new WdlResampler();
        resampler.SetMode(true, 2, false, 0, 0);

        double baseRate = 48000.0;
        double targetRate = 44100.0;
        double effectiveRate = DriftCompensator.CalculateEffectiveSourceRate(baseRate, 100.0);

        resampler.SetRates(effectiveRate, targetRate);

        int outFramesRequested = 441;
        int inNeeded = resampler.ResamplePrepare(outFramesRequested, 2, out float[] inBuf, out int inOffset);
        Assert.IsTrue(inNeeded > 0, "Resampler should request input frames.");

        for (int i = 0; i < inNeeded * 2; i++)
        {
            inBuf[inOffset + i] = 0.5f;
        }

        float[] outBuf = new float[outFramesRequested * 2];
        int outProduced = resampler.ResampleOut(outBuf, 0, inNeeded, outFramesRequested, 2);
        Assert.AreEqual(outFramesRequested, outProduced);

        // Verify output values are finite and non-NaN
        for (int i = 0; i < outProduced * 2; i++)
        {
            Assert.IsFalse(float.IsNaN(outBuf[i]), "Resampled output must not be NaN.");
            Assert.IsFalse(float.IsInfinity(outBuf[i]), "Resampled output must not be Infinity.");
        }
    }
}
