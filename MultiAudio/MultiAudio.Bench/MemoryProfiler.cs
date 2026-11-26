using System;
using System.Diagnostics;
using System.Threading;
using NAudio.CoreAudioApi;
using MultiAudio.Core;

namespace MultiAudio.Bench;

public class MemoryProfiler
{
    public static void Run()
    {
        Console.WriteLine("=== AGENT A3: MEMORY & CPU PROFILING ===");

        // Force initial GC to establish clean baseline
        GC.Collect();
        GC.WaitForPendingFinalizers();
        GC.Collect();

        using var process = Process.GetCurrentProcess();
        process.Refresh();

        long wsIdle = process.WorkingSet64;
        long pbIdle = process.PrivateMemorySize64;
        Console.WriteLine($"[State 1: Idle Baseline]: WorkingSet={wsIdle / 1024 / 1024} MB, PrivateBytes={pbIdle / 1024 / 1024} MB");

        // Simulate Audio Routing with 3 devices playing
        using var engine = new AudioEngine();
        engine.Start();
        Thread.Sleep(2000); // Allow startup & WASAPI pipelines to stabilize

        process.Refresh();
        long wsPlaying = process.WorkingSet64;
        long pbPlaying = process.PrivateMemorySize64;
        Console.WriteLine($"[State 2: 3 Outputs Playing]: WorkingSet={wsPlaying / 1024 / 1024} MB, PrivateBytes={pbPlaying / 1024 / 1024} MB");

        // Leak check: 50 cycles of snapshot collection & memory check
        Console.WriteLine("\n[Running 50 snapshot cycles (leak check)]...");
        long wsBeforeCycles = process.WorkingSet64;
        for (int i = 0; i < 50; i++)
        {
            var devs = engine.GetDevices();
            Thread.Sleep(20);
        }
        process.Refresh();
        long wsAfterCycles = process.WorkingSet64;
        long pbAfterCycles = process.PrivateMemorySize64;
        Console.WriteLine($"[State 4: After 50 Cycles]: WorkingSet={wsAfterCycles / 1024 / 1024} MB, PrivateBytes={pbAfterCycles / 1024 / 1024} MB (Delta WS={wsAfterCycles - wsBeforeCycles:+#;-#;0} B)");

        engine.Stop();
    }
}
