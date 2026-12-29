using System;
using System.Linq;
using System.Threading;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using MultiAudio.App;
using MultiAudio.Core;

namespace MultiAudio.Tests;

[TestClass]
public class UiViewModelTests
{
    [TestMethod]
    public void TestDeviceItemViewModel_InitialStateAndFormatting()
    {
        var mockEngine = new MockAudioEngine();
        var info = new DeviceOutputInfo
        {
            Id = "dev-1",
            Name = "Bluetooth Headset",
            SampleRate = 48000,
            BitsPerSample = 24,
            Channels = 2,
            Enabled = true,
            Volume = 0.8f,
            Muted = false,
            DelayMs = 40.0,
            DriverLatencyMs = 25.0,
            MeasuredLatencyMs = 70.0,
            MeasuredDate = new DateTime(2026, 11, 23, 12, 0, 0),
            State = DeviceStreamingState.Playing
        };

        var vm = new DeviceItemViewModel(info, mockEngine);

        Assert.AreEqual("dev-1", vm.Id);
        Assert.AreEqual("Bluetooth Headset", vm.Name);
        Assert.AreEqual("48 kHz, 24-bit", vm.FormatLabel);
        Assert.AreEqual("Driver: 25 ms", vm.DriverLatencyBadge);
        Assert.AreEqual("Measured: 70 ms", vm.MeasuredLatencyBadge);
        Assert.IsTrue(vm.MeasuredTooltip.Contains("2026-11-23"));
        Assert.AreEqual(80, vm.VolumePercent);
        Assert.AreEqual("80%", vm.VolumePercentText);
        Assert.AreEqual("40", vm.DelayText);
        Assert.AreEqual("Playing", vm.StateText);
    }

    [TestMethod]
    public void TestDeviceItemViewModel_DelayAdjustmentsAndClamping()
    {
        var mockEngine = new MockAudioEngine();
        var info = new DeviceOutputInfo
        {
            Id = "dev-2",
            Name = "Speakers",
            DelayMs = 10.0
        };

        var vm = new DeviceItemViewModel(info, mockEngine);

        // Increase by 5
        vm.IncreaseDelayCommand.Execute(null);
        Assert.AreEqual(15.0, vm.DelayMs);
        Assert.AreEqual("15", vm.DelayText);

        // Decrease by 5
        vm.DecreaseDelayCommand.Execute(null);
        Assert.AreEqual(10.0, vm.DelayMs);

        // Test clamping under 0
        vm.DelayMs = -20.0;
        Assert.AreEqual(0.0, vm.DelayMs);

        // Test clamping over 500
        vm.DelayMs = 1500.0;
        Assert.AreEqual(500.0, vm.DelayMs);
        vm.DelayMs = double.NaN;
        Assert.AreEqual(500.0, vm.DelayMs);

        // Direct numeric input text
        vm.DelayText = "125";
        Assert.AreEqual(125.0, vm.DelayMs);
    }

    [TestMethod]
    public void TestDeviceItemViewModel_ResetCommand()
    {
        var mockEngine = new MockAudioEngine();
        var info = new DeviceOutputInfo
        {
            Id = "dev-3",
            Name = "USB DAC",
            Volume = 0.5f,
            Muted = true,
            DelayMs = 200.0
        };

        var vm = new DeviceItemViewModel(info, mockEngine);

        vm.ResetCommand.Execute(null);

        Assert.AreEqual(1.0f, vm.Volume);
        Assert.IsFalse(vm.Muted);
        Assert.AreEqual(0.0, vm.DelayMs);
    }

    [TestMethod]
    public void TestDeviceItemViewModel_ThrottledLevelMeter()
    {
        var mockEngine = new MockAudioEngine();
        var info = new DeviceOutputInfo
        {
            Id = "dev-4",
            Name = "Monitor",
            Enabled = true,
            Volume = 1.0f
        };

        var vm = new DeviceItemViewModel(info, mockEngine);

        Assert.AreEqual(0.0, vm.LevelWidthPercent);

        // Send peak/rms updates
        vm.UpdatePendingLevels(0.75f, 0.60f);

        // Before flush, current display level is still 0
        Assert.AreEqual(0.0, vm.LevelWidthPercent);

        // Flush (simulating 100ms UI timer tick)
        vm.FlushLevels();
        Assert.IsTrue(vm.LevelWidthPercent >= 74.0, $"Expected >= 74, but got {vm.LevelWidthPercent}");
    }

    [TestMethod]
    public void TestDiagnosticsViewModel_Updates()
    {
        var diagVm = new DiagnosticsViewModel();

        var snapshot = new DiagnosticsSnapshot
        {
            CaptureRms = 0.05f,
            ChunksPerSecond = 100
        };
        snapshot.Devices["dev-1"] = new DeviceDiagnostics
        {
            BufferFillPercent = 45.5f,
            Underruns = 2,
            Overflows = 1,
            ResampleRatio = 1.00012
        };

        diagVm.Update(snapshot, id => "Test Device");

        Assert.AreEqual(0.05f, diagVm.CaptureRms, 0.001f);
        Assert.IsTrue(diagVm.CaptureDbText.Contains("dB"));
        Assert.AreEqual(100, diagVm.ChunksPerSecond);
        Assert.AreEqual("100 /s", diagVm.ChunksPerSecondText);

        var devDiag = diagVm.Devices.FirstOrDefault(d => d.DeviceId == "dev-1");
        Assert.IsNotNull(devDiag);
        Assert.AreEqual("46%", devDiag.BufferFillText);
        Assert.AreEqual(2, devDiag.Underruns);
        Assert.AreEqual(1, devDiag.Overflows);
        Assert.IsTrue(devDiag.ResampleRatioText.StartsWith("1.00012"));
    }

    [TestMethod]
    public void TestEngineFactory_CreatesActiveEngine()
    {
        var engine = EngineFactory.CreateEngine();
        Assert.IsNotNull(engine);

        var devices = engine.GetDevices();
        Assert.IsNotNull(devices);

        engine.Dispose();
    }

    [TestMethod]
    public void TestMainViewModel_MasterVolumeUpdatesDeviceEffectiveLevel()
    {
        var mockEngine = new MockAudioEngine();
        var vm = new MainViewModel(mockEngine);
        if (vm.Devices.Count > 0)
        {
            var first = vm.Devices[0];
            first.Muted = false;
            first.Volume = 0.5f;
            vm.MasterMuted = false;
            vm.MasterVolume = 0.5f;

            Assert.AreEqual(25, first.EffectiveLevelPercent);
        }
    }
}
