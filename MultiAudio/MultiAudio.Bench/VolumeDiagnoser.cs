using System;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using NAudio.CoreAudioApi;
using NAudio.Wave;
using NAudio.Wave.SampleProviders;
using MultiAudio.Core;

namespace MultiAudio.Bench;

public class VolumeDiagnoser
{
    public static void Run()
    {
        Console.WriteLine("=== AGENT A1: VOLUME SCALING & ENDPOINT DIAGNOSTICS ===");

        using var enumerator = new MMDeviceEnumerator();

        // 1. Locate CABLE Input and CABLE Output
        MMDevice? cableInput = null;
        MMDevice? cableOutput = null;

        var renderEndpoints = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active);
        var captureEndpoints = enumerator.EnumerateAudioEndPoints(DataFlow.Capture, DeviceState.Active);

        foreach (var d in renderEndpoints)
        {
            if (d.FriendlyName.Contains("CABLE Input", StringComparison.OrdinalIgnoreCase))
            {
                cableInput = d;
                break;
            }
        }

        foreach (var d in captureEndpoints)
        {
            if (d.FriendlyName.Contains("CABLE Output", StringComparison.OrdinalIgnoreCase))
            {
                cableOutput = d;
                break;
            }
        }

        if (cableInput != null)
        {
            float cableVol = cableInput.AudioEndpointVolume.MasterVolumeLevelScalar;
            bool cableMute = cableInput.AudioEndpointVolume.Mute;
            Console.WriteLine($"[CABLE Input Endpoint]: Volume={cableVol * 100:F0}% ({cableInput.AudioEndpointVolume.MasterVolumeLevel:F1} dB), Muted={cableMute}");
        }
        else
        {
            Console.WriteLine("[CABLE Input Endpoint]: Not found");
        }

        if (cableOutput != null)
        {
            float capVol = cableOutput.AudioEndpointVolume.MasterVolumeLevelScalar;
            bool capMute = cableOutput.AudioEndpointVolume.Mute;
            Console.WriteLine($"[CABLE Output Endpoint]: Volume={capVol * 100:F0}% ({cableOutput.AudioEndpointVolume.MasterVolumeLevel:F1} dB), Muted={capMute}");
        }

        // 2. Log Windows Endpoint Volume for all render devices
        Console.WriteLine("\n[Render Endpoints Windows Volume State]:");
        foreach (var d in renderEndpoints)
        {
            if (AudioFiltering.ShouldExcludeEndpoint(d.FriendlyName, d.ID, null)) continue;
            float vol = d.AudioEndpointVolume.MasterVolumeLevelScalar;
            bool mute = d.AudioEndpointVolume.Mute;
            float minDb = d.AudioEndpointVolume.VolumeRange.MinDecibels;
            float maxDb = d.AudioEndpointVolume.VolumeRange.MaxDecibels;
            float curDb = d.AudioEndpointVolume.MasterVolumeLevel;
            bool isBt = OutputDevicePipeline.IsBluetoothDevice(d.FriendlyName);

            Console.WriteLine($"  - {d.FriendlyName}");
            Console.WriteLine($"    Endpoint Volume: {vol * 100:F0}% ({curDb:F1} dB, range [{minDb:F0}..{maxDb:F0}] dB), Mute: {mute}, IsBT: {isBt}");
        }

        // 3. Test whether CABLE Input volume scales the captured signal
        if (cableInput != null && cableOutput != null)
        {
            Console.WriteLine("\n[Testing CABLE Volume Scaling on Captured Signal]:");
            float origVol = cableInput.AudioEndpointVolume.MasterVolumeLevelScalar;
            try
            {
                float[] testVols = new[] { 0.20f, 0.60f, 1.00f };
                foreach (var testVol in testVols)
                {
                    cableInput.AudioEndpointVolume.MasterVolumeLevelScalar = testVol;
                    Thread.Sleep(50);
                    float measuredRms = MeasureToneLoopbackRms(cableInput, cableOutput, 1000.0, 0.5f, 300);
                    Console.WriteLine($"  CABLE Input Volume set to {testVol * 100:F0}% -> Captured 1kHz RMS: {measuredRms:F4} ({20 * Math.Log10(Math.Max(0.00001, measuredRms)):F1} dBFS)");
                }
            }
            finally
            {
                cableInput.AudioEndpointVolume.MasterVolumeLevelScalar = origVol;
                Console.WriteLine($"  Restored CABLE Input Volume to {origVol * 100:F0}%");
            }
        }
    }

    private static float MeasureToneLoopbackRms(MMDevice renderDev, MMDevice captureDev, double frequency, float amplitude, int durationMs)
    {
        using var wasapiOut = new WasapiOut(renderDev, AudioClientShareMode.Shared, true, 20);
        var sine = new SignalGenerator(48000, 2)
        {
            Type = SignalGeneratorType.Sin,
            Frequency = frequency,
            Gain = amplitude
        };
        wasapiOut.Init(sine.ToWaveProvider());
        wasapiOut.Play();

        float maxRms = 0.0f;
        using var wasapiCapture = new WasapiCapture(captureDev, true, 20);
        wasapiCapture.DataAvailable += (s, a) =>
        {
            int bytes = a.BytesRecorded;
            int samples = bytes / 4;
            double sum = 0;
            for (int i = 0; i < bytes; i += 4)
            {
                float sample = BitConverter.ToSingle(a.Buffer, i);
                sum += sample * sample;
            }
            float rms = (float)Math.Sqrt(sum / Math.Max(1, samples));
            if (rms > maxRms) maxRms = rms;
        };

        wasapiCapture.StartRecording();
        Thread.Sleep(durationMs);
        wasapiCapture.StopRecording();
        wasapiOut.Stop();

        return maxRms;
    }
}
