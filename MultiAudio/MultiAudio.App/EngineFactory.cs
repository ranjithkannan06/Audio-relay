using MultiAudio.Core;

namespace MultiAudio.App;

public static class EngineFactory
{
    public static IAudioEngine CreateEngine()
    {
        var engine = new AudioEngine();
        try
        {
            // Keep new outputs gated until the view model restores preferences.
            engine.AutoAddNewDevices = false;
            engine.Start();
            return engine;
        }
        catch
        {
            engine.Dispose();
            throw;
        }
    }
}
