using System;

namespace MultiAudio.Core;

/// <summary>
/// Thread-safe circular buffer for interleaved multi-channel float audio samples.
/// Supports smooth delay adjustments, underflow zero-fill, and overflow tracking.
/// </summary>
public class AudioRingBuffer
{
    private readonly float[] _buffer;
    private readonly int _capacitySamples;
    private readonly object _lock = new();

    private int _readPos;
    private int _writePos;
    private int _availableSamples;

    public int CapacitySamples => _capacitySamples;
    public int AvailableSamples
    {
        get
        {
            lock (_lock)
            {
                return _availableSamples;
            }
        }
    }

    public float FillPercentage
    {
        get
        {
            lock (_lock)
            {
                return _capacitySamples > 0 ? (float)_availableSamples / _capacitySamples : 0f;
            }
        }
    }

    public long UnderflowCount { get; private set; }
    public long OverflowCount { get; private set; }

    public AudioRingBuffer(int capacitySamples)
    {
        if (capacitySamples <= 0)
            throw new ArgumentOutOfRangeException(nameof(capacitySamples), "Capacity must be positive.");

        _capacitySamples = capacitySamples;
        _buffer = new float[capacitySamples];
    }

    public int Write(float[] source, int offset, int count)
    {
        if (source == null) throw new ArgumentNullException(nameof(source));
        if (offset < 0 || count < 0 || offset + count > source.Length)
            throw new ArgumentOutOfRangeException(nameof(count));

        if (count == 0) return 0;

        lock (_lock)
        {
            int freeSpace = _capacitySamples - _availableSamples;
            if (count > freeSpace)
            {
                int overflow = count - freeSpace;
                OverflowCount += overflow;
                // Drop oldest samples to make room for new audio
                _readPos = (_readPos + overflow) % _capacitySamples;
                _availableSamples -= overflow;
            }

            int first = Math.Min(count, _capacitySamples - _writePos);
            Array.Copy(source, offset, _buffer, _writePos, first);
            int second = count - first;
            if (second > 0)
            {
                Array.Copy(source, offset + first, _buffer, 0, second);
            }

            _writePos = (_writePos + count) % _capacitySamples;
            _availableSamples += count;
            return count;
        }
    }

    public int Read(float[] destination, int offset, int count)
    {
        if (destination == null) throw new ArgumentNullException(nameof(destination));
        if (offset < 0 || count < 0 || offset + count > destination.Length)
            throw new ArgumentOutOfRangeException(nameof(count));

        if (count == 0) return 0;

        lock (_lock)
        {
            int toRead = Math.Min(count, _availableSamples);

            if (toRead > 0)
            {
                int first = Math.Min(toRead, _capacitySamples - _readPos);
                Array.Copy(_buffer, _readPos, destination, offset, first);
                int second = toRead - first;
                if (second > 0)
                {
                    Array.Copy(_buffer, 0, destination, offset + first, second);
                }

                _readPos = (_readPos + toRead) % _capacitySamples;
                _availableSamples -= toRead;
            }

            // Handle underflow: zero-fill missing samples
            if (toRead < count)
            {
                int missing = count - toRead;
                Array.Clear(destination, offset + toRead, missing);
                UnderflowCount += missing;
            }

            return toRead;
        }
    }

    public void PreseedSilence(int samples)
    {
        lock (_lock)
        {
            Clear();
            int seed = Math.Min(samples, _capacitySamples);
            Array.Clear(_buffer, 0, _capacitySamples);
            _readPos = 0;
            _writePos = seed % _capacitySamples;
            _availableSamples = seed;
        }
    }

    public void AdjustDelay(int sampleDelta)
    {
        lock (_lock)
        {
            if (sampleDelta > 0)
            {
                // Increasing delay: shift read position back (insert silence at read head)
                int safeDelta = Math.Min(sampleDelta, _capacitySamples);
                _readPos = (_readPos - safeDelta + _capacitySamples) % _capacitySamples;
                _availableSamples = Math.Min(_capacitySamples, _availableSamples + safeDelta);

                // Zero out the newly inserted delay region
                int first = Math.Min(safeDelta, _capacitySamples - _readPos);
                Array.Clear(_buffer, _readPos, first);
                int second = safeDelta - first;
                if (second > 0)
                {
                    Array.Clear(_buffer, 0, second);
                }
            }
            else if (sampleDelta < 0)
            {
                // Decreasing delay: advance read pointer to drop backlog
                int drop = Math.Min(_availableSamples, -sampleDelta);
                _readPos = (_readPos + drop) % _capacitySamples;
                _availableSamples -= drop;
            }
        }
    }

    public void Clear()
    {
        lock (_lock)
        {
            _readPos = 0;
            _writePos = 0;
            _availableSamples = 0;
            Array.Clear(_buffer, 0, _capacitySamples);
        }
    }

    public void ResetStats()
    {
        lock (_lock)
        {
            UnderflowCount = 0;
            OverflowCount = 0;
        }
    }
}
