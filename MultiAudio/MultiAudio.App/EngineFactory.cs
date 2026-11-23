using System;
using System.Linq;
using System.Reflection;
using MultiAudio.Core;

namespace MultiAudio.App;

public static class EngineFactory
{
    public static IAudioEngine CreateEngine()
    {
        try
        {
            // Look for concrete implementation of IAudioEngine in MultiAudio.Core
            var coreAssembly = typeof(IAudioEngine).Assembly;
            var engineType = coreAssembly.GetTypes().FirstOrDefault(t =>
                typeof(IAudioEngine).IsAssignableFrom(t) &&
                !t.IsInterface &&
                !t.IsAbstract &&
                t.Name == "AudioEngine");

            if (engineType == null)
            {
                // Also check if any type ending with "AudioEngine" exists
                engineType = coreAssembly.GetTypes().FirstOrDefault(t =>
                    typeof(IAudioEngine).IsAssignableFrom(t) &&
                    !t.IsInterface &&
                    !t.IsAbstract);
            }

            if (engineType != null)
            {
                var instance = Activator.CreateInstance(engineType) as IAudioEngine;
                if (instance != null)
                {
                    instance.Start();
                    return instance;
                }
            }
        }
        catch (Exception ex)
        {
            System.Diagnostics.Debug.WriteLine($"Failed to instantiate core AudioEngine: {ex.Message}. Falling back to MockAudioEngine.");
        }

        // Fallback to high-fidelity mock engine
        var mock = new MockAudioEngine();
        mock.Start();
        return mock;
    }
}
