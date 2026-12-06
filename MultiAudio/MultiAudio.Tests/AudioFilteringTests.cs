using Microsoft.VisualStudio.TestTools.UnitTesting;
using MultiAudio.Core;

namespace MultiAudio.Tests;

[TestClass]
public class AudioFilteringTests
{
    [TestMethod]
    [DataRow("CABLE Output (VB-Audio Virtual Cable)", true)]
    [DataRow("CABLE Input (VB-Audio Virtual Cable)", true)]
    [DataRow("MultiCaster", true)]
    [DataRow("MultiCaster Output", true)]
    [DataRow("VB-Audio VoiceMeeter VAIO", true)]
    [DataRow("FxSound Speakers (FxSound Audio Enhancer)", true)]
    [DataRow("Speakers (2- Realtek(R) Audio)", false)]
    [DataRow("Headphones (ZEB-DUKE PRO)", false)]
    [DataRow("Headphones (JBL Tune 520BT)", false)]
    [DataRow("Digital Audio (S/PDIF)", false)]
    public void TestShouldExcludeEndpoint(string deviceName, bool expectedExclude)
    {
        bool excluded = AudioFiltering.ShouldExcludeEndpoint(deviceName, "test-id-123");
        Assert.AreEqual(expectedExclude, excluded, $"Endpoint '{deviceName}' exclusion status mismatch.");
    }

    [TestMethod]
    public void TestCableIdentification_SupportsRenamedMultiCasterEndpoints()
    {
        Assert.IsTrue(AudioFiltering.IsCableInput("CABLE Input (VB-Audio Virtual Cable)"));
        Assert.IsTrue(AudioFiltering.IsCableInput("MultiCaster"));
        Assert.IsFalse(AudioFiltering.IsCableInput("MultiCaster Output"));

        Assert.IsTrue(AudioFiltering.IsCableOutput("CABLE Output (VB-Audio Virtual Cable)"));
        Assert.IsTrue(AudioFiltering.IsCableOutput("MultiCaster Output"));
        Assert.IsFalse(AudioFiltering.IsCableOutput("MultiCaster"));
    }

    [TestMethod]
    public void TestShouldExcludeEndpoint_CaptureDeviceMatching()
    {
        string captureId = "{0.0.0.00000000}.{capture-guid}";
        bool excluded = AudioFiltering.ShouldExcludeEndpoint("Generic Speaker", captureId, captureId);
        Assert.IsTrue(excluded, "Endpoint matching capture device ID must be excluded.");
    }
}
