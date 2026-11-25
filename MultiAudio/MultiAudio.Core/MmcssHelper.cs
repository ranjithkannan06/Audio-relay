using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;

namespace MultiAudio.Core;

/// <summary>
/// Registers audio threads with Windows Multimedia Class Scheduler Service (MMCSS)
/// under the "Pro Audio" profile and configures real-time thread priority.
/// </summary>
public static class MmcssHelper
{
    [DllImport("avrt.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern IntPtr AvSetMmThreadCharacteristics(string taskName, ref int taskIndex);

    [DllImport("avrt.dll", SetLastError = true)]
    private static extern bool AvRevertMmThreadCharacteristics(IntPtr avrtHandle);

    public sealed class MmcssScope : IDisposable
    {
        private IntPtr _handle;

        public MmcssScope(IntPtr handle)
        {
            _handle = handle;
        }

        public void Dispose()
        {
            if (_handle != IntPtr.Zero)
            {
                AvRevertMmThreadCharacteristics(_handle);
                _handle = IntPtr.Zero;
            }
        }
    }

    /// <summary>
    /// Registers the calling thread with MMCSS as "Pro Audio" and elevates priority to Highest.
    /// </summary>
    public static MmcssScope? RegisterProAudio()
    {
        try
        {
            Thread.CurrentThread.Priority = ThreadPriority.Highest;

            int taskIndex = 0;
            IntPtr handle = AvSetMmThreadCharacteristics("Pro Audio", ref taskIndex);
            if (handle != IntPtr.Zero)
            {
                return new MmcssScope(handle);
            }
        }
        catch (Exception ex)
        {
            Debug.WriteLine($"[MmcssHelper] Failed to register thread with MMCSS: {ex.Message}");
        }

        return null;
    }
}
