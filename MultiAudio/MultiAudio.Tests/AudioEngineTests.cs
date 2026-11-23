using System;
using System.Threading;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using MultiAudio.Core;

namespace MultiAudio.Tests;

[TestClass]
public class AudioEngineTests
{
    [TestMethod]
    public void TestAudioEngine_LifecycleAndFiltering()
    {
        using var engine = new AudioEngine();

        // Enumerate filtered devices
        var devices = engine.GetDevices();
        Assert.IsNotNull(devices);

        // Verify none of the filtered devices contain excluded terms
        foreach (var dev in devices)
        {
            Assert.IsFalse(dev.Name.Contains("CABLE", StringComparison.OrdinalIgnoreCase), $"Device {dev.Name} should not contain 'CABLE'.");
            Assert.IsFalse(dev.Name.Contains("VB-Audio", StringComparison.OrdinalIgnoreCase), $"Device {dev.Name} should not contain 'VB-Audio'.");
            Assert.IsFalse(dev.Name.Contains("FxSound", StringComparison.OrdinalIgnoreCase), $"Device {dev.Name} should not contain 'FxSound'.");
        }

        // Test Master controls
        engine.MasterVolume = 0.8f;
        Assert.AreEqual(0.8f, engine.MasterVolume, 0.001f);

        engine.MasterMuted = true;
        Assert.IsTrue(engine.MasterMuted);

        // Test Profile adjustment
        engine.Profile = BufferProfile.Low;
        Assert.AreEqual(BufferProfile.Low, engine.Profile);

        engine.Profile = BufferProfile.Safe;
        Assert.AreEqual(BufferProfile.Safe, engine.Profile);
    }

    [TestMethod]
    public void TestAudioEngine_StartStopAndDiagnostics()
    {
        using var engine = new AudioEngine();

        bool diagnosticsReceived = false;
        DiagnosticsSnapshot? receivedSnapshot = null;

        engine.DiagnosticsUpdated += snapshot =>
        {
            diagnosticsReceived = true;
            receivedSnapshot = snapshot;
        };

        engine.Start();

        // Allow diagnostics timer to tick
        Thread.Sleep(1200);

        engine.Stop();

        Assert.IsTrue(diagnosticsReceived, "DiagnosticsUpdated event should be emitted periodically.");
        Assert.IsNotNull(receivedSnapshot);
    }

    [TestMethod]
    public void TestAudioEngine_DeviceControlMethods()
    {
        using var engine = new AudioEngine();
        engine.Start();

        var devices = engine.GetDevices();
        if (devices.Count > 0)
        {
            var first = devices[0];

            engine.SetDeviceVolume(first.Id, 0.5f);
            Assert.AreEqual(0.5f, first.Volume, 0.001f);

            engine.SetDeviceMuted(first.Id, true);
            Assert.IsTrue(first.Muted);

            engine.SetDeviceDelay(first.Id, 45.0);
            Assert.AreEqual(45.0, first.DelayMs, 0.001f);

            engine.SetDeviceEnabled(first.Id, false);
            Assert.IsFalse(first.Enabled);

            engine.ResetDevice(first.Id);
        }

        engine.Stop();
    }
}
