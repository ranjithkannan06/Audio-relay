using System;
using System.Threading;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using MultiAudio.App;
using MultiAudio.Core;

namespace MultiAudio.Tests;

[TestClass]
public class DriverAndDefaultSwitcherTests
{
    [TestMethod]
    public void TestDriverSetup_ConstantsAndCheckDriver()
    {
        Assert.AreEqual("https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack43.zip", DriverSetup.VbCableDownloadUrl);
        Assert.AreEqual("https://vb-audio.com/Cable/", DriverSetup.VbCableWebsiteUrl);

        // CheckDriver executes without throwing
        bool result = DriverSetup.CheckDriver();
        // Result is boolean (true if VB-CABLE installed on test runner, false otherwise)
        var checks = SetupChecker.RunChecks();
        Assert.AreEqual(checks.CableInputPresent && checks.CableOutputPresent, result);
    }

    [TestMethod]
    public void TestDefaultDeviceSwitcher_RestoreOnExitRegistry()
    {
        bool originalSetting = DefaultDeviceSwitcher.RestoreOnExit;

        try
        {
            DefaultDeviceSwitcher.RestoreOnExit = false;
            Assert.IsFalse(DefaultDeviceSwitcher.RestoreOnExit);

            DefaultDeviceSwitcher.RestoreOnExit = true;
            Assert.IsTrue(DefaultDeviceSwitcher.RestoreOnExit);
        }
        finally
        {
            DefaultDeviceSwitcher.RestoreOnExit = originalSetting;
        }
    }

    [TestMethod]
    public void TestDefaultDeviceSwitcher_GetSavedPreviousDefaultDevice()
    {
        // Safe check without throwing
        string? prev = DefaultDeviceSwitcher.GetSavedPreviousDefaultDevice();
        Assert.IsTrue(prev == null || !string.IsNullOrEmpty(prev));
    }

    [TestMethod]
    public void TestMainViewModel_DriverAndDefaultCommands()
    {
        var mockEngine = new MockAudioEngine();
        var vm = new MainViewModel(mockEngine);

        Assert.IsNotNull(vm.MakeCableInputDefaultCommand);
        Assert.IsNotNull(vm.RestorePreviousDefaultCommand);
        Assert.IsNotNull(vm.InstallDriverCommand);

        // Check driver status flags
        vm.CheckCableInput = true;
        vm.CheckCableOutput = true;
        Assert.IsTrue(vm.IsDriverInstalled);
        Assert.IsFalse(vm.IsDriverMissing);

        vm.CheckCableInput = false;
        Assert.IsFalse(vm.IsDriverInstalled);
        Assert.IsTrue(vm.IsDriverMissing);

        // Setting toggle
        bool original = vm.RestorePreviousOutputOnExit;
        try
        {
            vm.RestorePreviousOutputOnExit = !original;
            Assert.AreEqual(!original, vm.RestorePreviousOutputOnExit);
        }
        finally
        {
            vm.RestorePreviousOutputOnExit = original;
        }
    }

    [TestMethod]
    public void TestSetupPanel_InstantiationOnStaThread()
    {
        Exception? failure = null;
        var thread = new Thread(() =>
        {
            try
            {
                var app = new MultiAudio.App.App();
                app.InitializeComponent();
                using var engine = new MockAudioEngine();
                var window = new MainWindow(new MainViewModel(engine));
                foreach (var width in new[] { 440, 590, 1040 })
                {
                    window.Width = width;
                    window.Measure(new System.Windows.Size(width, 640));
                    window.Arrange(new System.Windows.Rect(0, 0, width, 640));
                    window.UpdateLayout();
                    Assert.IsNotNull(window.Content);
                }
                window.AllowClose = true;
                window.Close();
            }
            catch (Exception ex) { failure = ex; }
        });
        thread.SetApartmentState(ApartmentState.STA);
        thread.Start();
        Assert.IsTrue(thread.Join(TimeSpan.FromSeconds(20)));
        Assert.IsNull(failure, failure?.ToString());
    }
}
