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
        using var engine = new AudioEngine { SyncEndpointVolume = false, AutoAddNewDevices = false };
        engine.Start();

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
        using var engine = new AudioEngine { AutoAddNewDevices = false };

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
        using var engine = new AudioEngine { AutoAddNewDevices = false };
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

    [TestMethod]
    public void TestAudioEngine_CrossApartmentRefreshDoesNotThrow()
    {
        AudioEngine? engine = null;
        Exception? staException = null;

        // Mirror WPF Main(): create and start AudioEngine on an STA thread.
        var staThread = new Thread(() =>
        {
            try
            {
                engine = new AudioEngine { AutoAddNewDevices = false };
                engine.Start();
            }
            catch (Exception ex)
            {
                staException = ex;
            }
        });
        staThread.SetApartmentState(ApartmentState.STA);
        staThread.Start();
        staThread.Join();

        Assert.IsNull(staException, $"STA startup threw: {staException}");
        Assert.IsNotNull(engine);

        try
        {
            // Invoke RefreshDevices from multiple MTA worker threads concurrently.
            var tasks = new System.Threading.Tasks.Task[6];
            for (int i = 0; i < tasks.Length; i++)
            {
                tasks[i] = System.Threading.Tasks.Task.Run(() => engine.RefreshDevices());
            }
            System.Threading.Tasks.Task.WaitAll(tasks);

            var devices = engine.GetDevices();
            Assert.IsNotNull(devices);
        }
        finally
        {
            engine.Dispose();
        }
    }

    [TestMethod]
    public void TestAudioEngine_OwnRenderSessionIsUnmutedAndExtensibleFloatDetected()
    {
        var stdFloat = NAudio.Wave.WaveFormat.CreateIeeeFloatWaveFormat(48000, 2);
        var extFloat = new NAudio.Wave.WaveFormatExtensible(48000, 32, 2);
        var pcm16 = new NAudio.Wave.WaveFormat(48000, 16, 2);

        Assert.IsTrue(AudioFormatHelper.IsFloatFormat(stdFloat));
        Assert.IsTrue(AudioFormatHelper.IsFloatFormat(extFloat));
        Assert.IsFalse(AudioFormatHelper.IsFloatFormat(pcm16));

        using var engine = new AudioEngine { AutoAddNewDevices = false };
        engine.Start();
        Thread.Sleep(300);

        int pid = Environment.ProcessId;
        using var enumerator = new NAudio.CoreAudioApi.MMDeviceEnumerator();
        foreach (var ep in enumerator.EnumerateAudioEndPoints(NAudio.CoreAudioApi.DataFlow.Render, NAudio.CoreAudioApi.DeviceState.Active))
        {
            try
            {
                var sessions = ep.AudioSessionManager?.Sessions;
                if (sessions == null) continue;
                for (int i = 0; i < sessions.Count; i++)
                {
                    var s = sessions[i];
                    if (s.GetProcessID == pid && s.SimpleAudioVolume != null)
                    {
                        Assert.IsFalse(s.SimpleAudioVolume.Mute, $"MultiAudio own session should never stay muted on {ep.FriendlyName}.");
                    }
                }
            }
            finally
            {
                try { ep.Dispose(); } catch { }
            }
        }

        engine.Stop();
    }
}
