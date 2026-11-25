using System;
using System.Diagnostics;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using NAudio.CoreAudioApi;
using NAudio.Wave;
using MultiAudio.Core;

namespace MultiAudio.Bench;

public class EndpointProbe : IWaveProvider
{
    public WaveFormat WaveFormat { get; }
    public long CallbackCount = 0;
    public long ConsumedFrames = 0;
    public long LastCallbackTimestamp = 0;

    public EndpointProbe(WaveFormat format)
    {
        WaveFormat = format;
    }

    public int Read(byte[] buffer, int offset, int count)
    {
        Interlocked.Increment(ref CallbackCount);
        int blockAlign = WaveFormat.BlockAlign > 0 ? WaveFormat.BlockAlign : WaveFormat.Channels * (WaveFormat.BitsPerSample / 8);
        int frames = count / blockAlign;
        Interlocked.Add(ref ConsumedFrames, frames);
        Volatile.Write(ref LastCallbackTimestamp, Stopwatch.GetTimestamp());
        Array.Clear(buffer, offset, count);
        return count;
    }
}

public static class EndpointTester
{
    public static async Task RunDiagnose()
    {
        Console.WriteLine("\n=== RUNNING PHASE 0 LIVE HARDWARE ENDPOINT DIAGNOSIS ===");
        using var enumerator = new MMDeviceEnumerator();
        var endpoints = enumerator.EnumerateAudioEndPoints(DataFlow.Render, DeviceState.Active)
            .Where(d => !AudioFiltering.ShouldExcludeEndpoint(d.FriendlyName, d.ID, null))
            .ToList();

        Console.WriteLine($"Found {endpoints.Count} active non-excluded render endpoints.");
        foreach (var ep in endpoints)
        {
            Console.WriteLine($"Endpoint: '{ep.FriendlyName}' (ID: {ep.ID})");
        }

        // Test each endpoint alone for 4 seconds
        Console.WriteLine("\n--- 1. Testing Each Endpoint Alone (4 seconds) ---");
        foreach (var ep in endpoints)
        {
            await TestEndpoint(ep, 4);
        }

        // Test all endpoints concurrently for 4 seconds
        if (endpoints.Count > 1)
        {
            Console.WriteLine("\n--- 2. Testing All Endpoints Simultaneously (4 seconds) ---");
            await TestAllEndpointsTogether(endpoints, 4);
        }
    }

    private static async Task TestEndpoint(MMDevice ep, int seconds)
    {
        Console.WriteLine($"\n[Testing Single Endpoint]: {ep.FriendlyName}");
        WasapiOut? wasapi = null;
        try
        {
            var mixFormat = ep.AudioClient.MixFormat;
            var probe = new EndpointProbe(mixFormat);
            wasapi = new WasapiOut(ep, AudioClientShareMode.Shared, useEventSync: true, latency: 25);
            wasapi.Init(probe);
            wasapi.Play();

            for (int sec = 1; sec <= seconds; sec++)
            {
                long prevCallbacks = probe.CallbackCount;
                long prevFrames = probe.ConsumedFrames;
                await Task.Delay(1000);
                long deltaCallbacks = probe.CallbackCount - prevCallbacks;
                long deltaFrames = probe.ConsumedFrames - prevFrames;
                long lastTs = Volatile.Read(ref probe.LastCallbackTimestamp);
                double msSinceLast = lastTs > 0 ? (double)(Stopwatch.GetTimestamp() - lastTs) / Stopwatch.Frequency * 1000.0 : -1;
                Console.WriteLine($"  Sec {sec}: Callbacks/sec={deltaCallbacks,3}, Frames/sec={deltaFrames,6} (expected ~{mixFormat.SampleRate}), LastCb={msSinceLast:F1}ms ago, PlayState={wasapi.PlaybackState}");
            }
        }
        catch (Exception ex)
        {
            Console.WriteLine($"  [ERROR] {ex.Message}");
        }
        finally
        {
            wasapi?.Stop();
            wasapi?.Dispose();
        }
    }

    private static async Task TestAllEndpointsTogether(System.Collections.Generic.List<MMDevice> endpoints, int seconds)
    {
        var wasapis = new System.Collections.Generic.List<WasapiOut>();
        var probes = new System.Collections.Generic.List<(string Name, int Rate, EndpointProbe Probe, WasapiOut Wasapi)>();

        try
        {
            foreach (var ep in endpoints)
            {
                var mixFormat = ep.AudioClient.MixFormat;
                var probe = new EndpointProbe(mixFormat);
                var wasapi = new WasapiOut(ep, AudioClientShareMode.Shared, useEventSync: true, latency: 25);
                wasapi.Init(probe);
                wasapis.Add(wasapi);
                probes.Add((ep.FriendlyName, mixFormat.SampleRate, probe, wasapi));
            }

            foreach (var w in wasapis)
            {
                w.Play();
            }

            for (int sec = 1; sec <= seconds; sec++)
            {
                Console.WriteLine($"\n-- Simultaneous Second {sec} --");
                var snapshots = probes.Select(p => (p.Name, p.Rate, p.Probe.CallbackCount, p.Probe.ConsumedFrames, p.Probe.LastCallbackTimestamp, p.Wasapi.PlaybackState)).ToList();
                await Task.Delay(1000);
                for (int i = 0; i < probes.Count; i++)
                {
                    var curr = probes[i];
                    var prev = snapshots[i];
                    long deltaCb = curr.Probe.CallbackCount - prev.Item3;
                    long deltaFrames = curr.Probe.ConsumedFrames - prev.Item4;
                    long lastTs = Volatile.Read(ref curr.Probe.LastCallbackTimestamp);
                    double msSinceLast = lastTs > 0 ? (double)(Stopwatch.GetTimestamp() - lastTs) / Stopwatch.Frequency * 1000.0 : -1;
                    Console.WriteLine($"  {curr.Name,-30} | Cb/s={deltaCb,3} | Frames/s={deltaFrames,6} (exp {curr.Rate}) | LastCb={msSinceLast:F1}ms | State={curr.Wasapi.PlaybackState}");
                }
            }
        }
        catch (Exception ex)
        {
            Console.WriteLine($"  [ERROR] {ex.Message}");
        }
        finally
        {
            foreach (var w in wasapis)
            {
                try { w.Stop(); w.Dispose(); } catch { }
            }
        }
    }
}
