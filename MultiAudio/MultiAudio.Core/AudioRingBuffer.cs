using System;
using System.Threading;

namespace MultiAudio.Core;

/// <summary>
/// High-performance lock-free Single-Producer Single-Consumer (SPSC) circular buffer
/// for interleaved multi-channel float audio samples.
/// Supports smooth delay adjustments, underflow zero-fill, and separate tracking
/// of events, frames, and raw samples.
/// </summary>
public class AudioRingBuffer
{
    private readonly float[] _buffer;
    private readonly int _capacitySamples;
    private readonly int _channels;

    // SPSC monotonic sequence counters
    private long _writePos;
    private long _readPos;

    private long _underflowEvents;
    private long _underflowFrames;
    private long _underflowSamples;
    private long _overflowEvents;
    private long _overflowFrames;
    private long _overflowSamples;

    public int CapacitySamples => _capacitySamples;
    public int Channels => _channels;
    public int TargetRetainSamples { get; set; }

    public int AvailableSamples
    {
        get
        {
            long w = Volatile.Read(ref _writePos);
            long r = Volatile.Read(ref _readPos);
            long avail = w - r;
            return (int)Math.Clamp(avail, 0, _capacitySamples);
        }
    }

    public float FillPercentage
    {
        get
        {
            int avail = AvailableSamples;
            return _capacitySamples > 0 ? (float)avail / _capacitySamples : 0f;
        }
    }

    public long UnderrunEvents => Volatile.Read(ref _underflowEvents);
    public long UnderrunFrames => Volatile.Read(ref _underflowFrames);
    public long OverflowEvents => Volatile.Read(ref _overflowEvents);
    public long OverflowFrames => Volatile.Read(ref _overflowFrames);

    // Backward-compatible properties (report raw samples for existing test assertions)
    public long UnderflowCount => Volatile.Read(ref _underflowSamples);
    public long OverflowCount => Volatile.Read(ref _overflowSamples);

    public AudioRingBuffer(int capacitySamples, int channels = 2)
    {
        if (capacitySamples <= 0)
            throw new ArgumentOutOfRangeException(nameof(capacitySamples), "Capacity must be positive.");

        _capacitySamples = capacitySamples;
        _channels = Math.Max(1, channels);
        _buffer = new float[_capacitySamples];
    }

    /// <summary>
    /// Writes audio samples into the ring buffer (Producer thread only).
    /// Drops oldest samples and records overflow if buffer capacity is exceeded.
    /// Lock-free SPSC.
    /// </summary>
    public int Write(float[] source, int offset, int count)
    {
        if (source == null) throw new ArgumentNullException(nameof(source));
        if (offset < 0 || count < 0 || offset > source.Length - count)
            throw new ArgumentOutOfRangeException(nameof(count));

        if (count == 0) return 0;

        int consumed = count;
        long r = Volatile.Read(ref _readPos);
        long w = _writePos; // only producer writes to _writePos

        long available = Math.Max(0, w - r);
        if (available + count > _capacitySamples)
        {
            // An incoming block may itself exceed the target. Keep its newest
            // samples without advancing the reader past the published writer.
            int target = TargetRetainSamples;
            int keep = target > 0 ? Math.Min(target, _capacitySamples) : _capacitySamples;
            long drop = available + count - keep;
            Interlocked.Increment(ref _overflowEvents);
            Interlocked.Add(ref _overflowFrames, drop / _channels);
            Interlocked.Add(ref _overflowSamples, drop);

            int skip = Math.Max(0, count - keep);
            offset += skip;
            count -= skip;
            long floor = w - (keep - count);
            while (r < floor)
            {
                long observed = Interlocked.CompareExchange(ref _readPos, floor, r);
                if (observed == r) break;
                r = observed;
            }
        }

        // Circular copy into buffer
        int startIdx = (int)((w % _capacitySamples + _capacitySamples) % _capacitySamples);
        int first = Math.Min(count, _capacitySamples - startIdx);
        Array.Copy(source, offset, _buffer, startIdx, first);

        int second = count - first;
        if (second > 0)
        {
            Array.Copy(source, offset + first, _buffer, 0, second);
        }

        Volatile.Write(ref _writePos, w + count);
        return consumed; // Includes input dropped and recorded in the overflow counters.
    }

    /// <summary>
    /// Reads audio samples from the ring buffer (Consumer thread only).
    /// Zero-fills missing samples and records underrun if starved.
    /// Lock-free SPSC.
    /// </summary>
    public int Read(float[] destination, int offset, int count)
    {
        if (destination == null) throw new ArgumentNullException(nameof(destination));
        if (offset < 0 || count < 0 || offset > destination.Length - count)
            throw new ArgumentOutOfRangeException(nameof(count));

        if (count == 0) return 0;

        long w = Volatile.Read(ref _writePos);
        long r = Volatile.Read(ref _readPos);

        long available = w - r;
        int toRead = (int)Math.Min(count, Math.Max(0, available));

        if (toRead > 0)
        {
            int startIdx = (int)((r % _capacitySamples + _capacitySamples) % _capacitySamples);
            int first = Math.Min(toRead, _capacitySamples - startIdx);
            Array.Copy(_buffer, startIdx, destination, offset, first);

            int second = toRead - first;
            if (second > 0)
            {
                Array.Copy(_buffer, 0, destination, offset + first, second);
            }

            // Discard a stale copy if overflow advanced the cursor mid-read.
            if (Interlocked.CompareExchange(ref _readPos, r + toRead, r) != r)
                toRead = 0;
        }

        // Handle underrun: zero-fill remaining requested samples
        if (toRead < count)
        {
            int missing = count - toRead;
            Array.Clear(destination, offset + toRead, missing);
            Interlocked.Increment(ref _underflowEvents);
            Interlocked.Add(ref _underflowFrames, missing / _channels);
            Interlocked.Add(ref _underflowSamples, missing);
        }

        return toRead;
    }

    public void PreseedSilence(int samples)
    {
        Clear();
        int seed = Math.Min(samples, _capacitySamples);
        Array.Clear(_buffer, 0, _capacitySamples);
        Volatile.Write(ref _readPos, 0);
        Volatile.Write(ref _writePos, seed);
    }

    public void AdjustDelay(int sampleDelta)
    {
        if (sampleDelta > 0)
        {
            // Increasing delay: shift read position back without overflowing ring capacity
            int maxInsertable = Math.Max(0, _capacitySamples - AvailableSamples);
            int safeDelta = Math.Min(sampleDelta, maxInsertable);
            if (safeDelta <= 0) return;

            long r = Volatile.Read(ref _readPos) - safeDelta;
            Volatile.Write(ref _readPos, r);

            // Zero out newly inserted delay region
            int startIdx = (int)((r % _capacitySamples + _capacitySamples) % _capacitySamples);
            int first = Math.Min(safeDelta, _capacitySamples - startIdx);
            Array.Clear(_buffer, startIdx, first);
            int second = safeDelta - first;
            if (second > 0)
            {
                Array.Clear(_buffer, 0, second);
            }
        }
        else if (sampleDelta < 0)
        {
            // Decreasing delay: advance read pointer to drop backlog
            long available = Volatile.Read(ref _writePos) - Volatile.Read(ref _readPos);
            long drop = Math.Min(Math.Max(0, available), -sampleDelta);
            long r = Volatile.Read(ref _readPos) + drop;
            Volatile.Write(ref _readPos, r);
        }
    }

    /// <summary>
    /// Drops excess frames from the read position with crossfading (Consumer thread only).
    /// </summary>
    public void DropExcess(int framesToDrop, int crossfadeFrames = 240)
    {
        if (framesToDrop <= 0) return;
        long w = Volatile.Read(ref _writePos);
        long r = _readPos;
        long avail = w - r;
        int samplesToDrop = framesToDrop * _channels;

        if (samplesToDrop >= avail)
        {
            Volatile.Write(ref _readPos, w);
            return;
        }

        int xfadeSamples = Math.Min(crossfadeFrames * _channels, (int)(avail - samplesToDrop));
        if (xfadeSamples > 0)
        {
            for (int i = 0; i < xfadeSamples; i++)
            {
                float t = (float)i / xfadeSamples;
                int oldIdx = (int)(((r + i) % _capacitySamples + _capacitySamples) % _capacitySamples);
                int newIdx = (int)(((r + samplesToDrop + i) % _capacitySamples + _capacitySamples) % _capacitySamples);
                _buffer[newIdx] = (1.0f - t) * _buffer[oldIdx] + t * _buffer[newIdx];
            }
        }

        Volatile.Write(ref _readPos, r + samplesToDrop);
    }

    /// <summary>
    /// Inserts silence before the read position with crossfading (Consumer thread only).
    /// </summary>
    public void InsertSilence(int framesToInsert, int crossfadeFrames = 240)
    {
        if (framesToInsert <= 0) return;
        long w = Volatile.Read(ref _writePos);
        long avail = Math.Max(0, w - _readPos);
        int maxInsertSamples = Math.Max(0, _capacitySamples - (int)avail);
        int samplesToInsert = Math.Min(framesToInsert * _channels, maxInsertSamples);
        if (samplesToInsert <= 0) return;

        long r = _readPos - samplesToInsert;

        int xfadeSamples = Math.Min(crossfadeFrames * _channels, samplesToInsert);
        for (int i = 0; i < samplesToInsert; i++)
        {
            int idx = (int)(((r + i) % _capacitySamples + _capacitySamples) % _capacitySamples);
            if (i < xfadeSamples)
            {
                float factor = 1.0f - ((float)i / xfadeSamples);
                _buffer[idx] *= factor;
            }
            else
            {
                _buffer[idx] = 0.0f;
            }
        }

        Volatile.Write(ref _readPos, r);
    }

    public void Clear()
    {
        long w = Volatile.Read(ref _writePos);
        Volatile.Write(ref _readPos, w);
    }

    public void ResetCounters()
    {
        Interlocked.Exchange(ref _underflowEvents, 0);
        Interlocked.Exchange(ref _underflowFrames, 0);
        Interlocked.Exchange(ref _underflowSamples, 0);
        Interlocked.Exchange(ref _overflowEvents, 0);
        Interlocked.Exchange(ref _overflowFrames, 0);
        Interlocked.Exchange(ref _overflowSamples, 0);
    }

    public void ResetStats() => ResetCounters();
}
