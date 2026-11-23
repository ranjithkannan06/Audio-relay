using System;
using System.Linq;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using NAudio.CoreAudioApi;
using NAudio.Wave;

namespace MultiAudio.Tests;

[TestClass]
public class DeviceEnumerationTests
{
    [TestMethod]
    public void ListEndpointsAndVerifyCable()
    {
        var enumerator = new MMDeviceEnumerator();
        
        Console.WriteLine("=== RENDER ENDPOINTS ===");
        var renderDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active);
        bool cableInputFound = false;
        
        foreach (var device in renderDevices)
        {
            var format = device.AudioClient.MixFormat;
            Console.WriteLine($"Render Device: {device.FriendlyName}");
            Console.WriteLine($"  ID: {device.ID}");
            Console.WriteLine($"  SampleRate: {format.SampleRate} Hz, BitsPerSample: {format.BitsPerSample}, Channels: {format.Channels}");
            Console.WriteLine($"  State: {device.State}");
            
            if (device.FriendlyName.Contains("CABLE Input", StringComparison.OrdinalIgnoreCase))
            {
                cableInputFound = true;
            }
        }

        Console.WriteLine("\n=== CAPTURE ENDPOINTS ===");
        var captureDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Capture, DeviceState.Active);
        bool cableOutputFound = false;

        foreach (var device in captureDevices)
        {
            var format = device.AudioClient.MixFormat;
            Console.WriteLine($"Capture Device: {device.FriendlyName}");
            Console.WriteLine($"  ID: {device.ID}");
            Console.WriteLine($"  SampleRate: {format.SampleRate} Hz, BitsPerSample: {format.BitsPerSample}, Channels: {format.Channels}");
            Console.WriteLine($"  State: {device.State}");

            if (device.FriendlyName.Contains("CABLE Output", StringComparison.OrdinalIgnoreCase))
            {
                cableOutputFound = true;
            }
        }

        MMDevice? defaultRender = null;
        try
        {
            defaultRender = enumerator.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia);
            Console.WriteLine($"\nDefault Render: {defaultRender.FriendlyName} ({defaultRender.ID})");
        }
        catch (Exception ex)
        {
            Console.WriteLine($"\nDefault Render error: {ex.Message}");
        }

        Console.WriteLine($"\nCABLE Input Present: {cableInputFound}");
        Console.WriteLine($"CABLE Output Present: {cableOutputFound}");

        Assert.IsTrue(cableInputFound, "CABLE Input must be present among active render devices.");
        Assert.IsTrue(cableOutputFound, "CABLE Output must be present among active capture devices.");
    }

    [TestMethod]
    public void TestWdlResamplerUsage()
    {
        var resampler = new NAudio.Dsp.WdlResampler();
        resampler.SetMode(true, 2, false, 0, 0); // or default
        resampler.SetRates(48000.0, 44100.0);

        int outFramesRequested = 441;
        int channels = 2;

        float[] inBuffer;
        int inBufferOffset;
        int inFramesNeeded = resampler.ResamplePrepare(outFramesRequested, channels, out inBuffer, out inBufferOffset);
        Console.WriteLine($"In frames needed: {inFramesNeeded}, inBuffer length: {inBuffer.Length}, offset: {inBufferOffset}");

        // fill inBuffer with dummy stereo samples
        for (int i = 0; i < inFramesNeeded * channels; i++)
        {
            inBuffer[inBufferOffset + i] = 0.5f;
        }

        float[] outBuffer = new float[outFramesRequested * channels];
        int outProduced = resampler.ResampleOut(outBuffer, 0, inFramesNeeded, outFramesRequested, channels);
        Console.WriteLine($"Out produced: {outProduced}");
        Assert.AreEqual(outFramesRequested, outProduced);
    }
}
