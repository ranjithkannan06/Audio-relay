using System;
using NAudio.Wave;

namespace MultiAudio.Core;

public static class AudioFormatHelper
{
    public static readonly Guid KSDATAFORMAT_SUBTYPE_IEEE_FLOAT = new("00000003-0000-0010-8000-00aa00389b71");
    public static readonly Guid KSDATAFORMAT_SUBTYPE_PCM = new("00000001-0000-0010-8000-00aa00389b71");

    public static bool IsFloatFormat(WaveFormat format)
    {
        if (format.Encoding == WaveFormatEncoding.IeeeFloat)
            return true;

        if (format is WaveFormatExtensible wfe)
        {
            return wfe.SubFormat == KSDATAFORMAT_SUBTYPE_IEEE_FLOAT;
        }

        return false;
    }
}
