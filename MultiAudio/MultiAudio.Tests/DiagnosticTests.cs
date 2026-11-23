using System;
using System.Diagnostics;
using System.Threading;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using NAudio.CoreAudioApi;

namespace MultiAudio.Tests;

[TestClass]
public class SessionDiagnosticTests
{
    [TestMethod]
    public void DiagnoseAudioSessionsAndCapture()
    {
        var enumerator = new MMDeviceEnumerator();

        Console.WriteLine("=== DEFAULT ENDPOINTS ===");
        try
        {
            var defRender = enumerator.GetDefaultAudioEndpoint(DataFlow.Render, Role.Multimedia);
            Console.WriteLine($"Default Render (Multimedia): {defRender.FriendlyName} ({defRender.ID})");
        }
        catch (Exception ex)
        {
            Console.WriteLine($"Default Render error: {ex.Message}");
        }

        try
        {
            var defCapture = enumerator.GetDefaultAudioEndpoint(DataFlow.Capture, Role.Multimedia);
            Console.WriteLine($"Default Capture (Multimedia): {defCapture.FriendlyName} ({defCapture.ID})");
        }
        catch (Exception ex)
        {
            Console.WriteLine($"Default Capture error: {ex.Message}");
        }

        Console.WriteLine("\n=== ACTIVE AUDIO SESSIONS ACROSS ALL RENDER ENDPOINTS ===");
        var renderDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active);
        foreach (var dev in renderDevices)
        {
            var sessionMgr = dev.AudioSessionManager;
            var sessionCount = sessionMgr.Sessions.Count;
            var format = dev.AudioClient.MixFormat;
            Console.WriteLine($"\nEndpoint: {dev.FriendlyName}");
            Console.WriteLine($"  ID: {dev.ID}");
            Console.WriteLine($"  MixFormat: {format.SampleRate} Hz, {format.BitsPerSample}-bit, {format.Channels} ch, Encoding: {format.Encoding}");
            Console.WriteLine($"  Total Sessions: {sessionCount}");

            for (int i = 0; i < sessionCount; i++)
            {
                var session = sessionMgr.Sessions[i];
                var pid = session.GetProcessID;
                string procName = "System";
                if (pid > 0)
                {
                    try { procName = Process.GetProcessById((int)pid).ProcessName; }
                    catch { procName = "Exited"; }
                }
                var state = session.State; // AudioSessionState: Inactive = 0, Active = 1, Expired = 2
                var vol = session.SimpleAudioVolume.Volume;
                var mute = session.SimpleAudioVolume.Mute;
                Console.WriteLine($"   -> Session [{i}]: PID={pid} ({procName}) | State={state} | Vol={vol:F2} | Mute={mute}");
            }
        }

        Console.WriteLine("\n=== CABLE OUTPUT CAPTURE PROBE ===");
        var captureDevices = enumerator.EnumerateAudioEndPoints(DataFlow.Capture, DeviceState.Active);
        MMDevice? cableOut = null;
        foreach (var dev in captureDevices)
        {
            if (dev.FriendlyName.Contains("CABLE Output", StringComparison.OrdinalIgnoreCase) && 
                !dev.FriendlyName.Contains("16ch", StringComparison.OrdinalIgnoreCase))
            {
                cableOut = dev;
                break;
            }
        }

        if (cableOut == null)
        {
            Console.WriteLine("FAIL: CABLE Output (2ch) NOT FOUND!");
            return;
        }

        var capFormat = cableOut.AudioClient.MixFormat;
        Console.WriteLine($"Found CABLE Output: {cableOut.FriendlyName}");
        Console.WriteLine($"  ID: {cableOut.ID}");
        Console.WriteLine($"  Channels: {capFormat.Channels} (Expected: 2)");
        Console.WriteLine($"  SampleRate: {capFormat.SampleRate} Hz (Expected: 44100 or 48000)");
        Console.WriteLine($"  BitsPerSample: {capFormat.BitsPerSample} (Expected: 32 float)");
        Console.WriteLine($"  State: {cableOut.State}");

        int callbackCount = 0;
        long totalBytes = 0;
        bool allZero = true;
        float maxPeak = 0.0f;
        double sumSquares = 0.0;
        long totalSamples = 0;

        using (var capture = new WasapiCapture(cableOut, useEventSync: true, audioBufferMillisecondsLength: 10))
        {
            capture.DataAvailable += (s, e) =>
            {
                callbackCount++;
                totalBytes += e.BytesRecorded;
                int floatCount = e.BytesRecorded / 4;
                for (int i = 0; i < floatCount; i++)
                {
                    float val = BitConverter.ToSingle(e.Buffer, i * 4);
                    float absVal = Math.Abs(val);
                    if (absVal > 0.00001f) allZero = false;
                    if (absVal > maxPeak) maxPeak = absVal;
                    sumSquares += val * val;
                    totalSamples++;
                }
            };

            capture.StartRecording();
            Thread.Sleep(2000);
            capture.StopRecording();
        }

        double rms = totalSamples > 0 ? Math.Sqrt(sumSquares / totalSamples) : 0.0;
        Console.WriteLine($"\nCapture Telemetry over 2.0s:");
        Console.WriteLine($"  Callbacks Fired: {callbackCount} ({callbackCount / 2.0:F1} callbacks/sec)");
        Console.WriteLine($"  Total Bytes: {totalBytes}");
        Console.WriteLine($"  All Zeros: {allZero}");
        Console.WriteLine($"  Max Peak: {maxPeak:F6}");
        Console.WriteLine($"  Measured RMS: {rms:F6}");
    }
}
