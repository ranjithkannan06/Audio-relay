import os
import sounddevice as sd
import soundfile as sf

_is_playing = False
_current_file = None

def resolve_audio_path(filename):
    """Resolve an audio filename across common project directories."""
    candidates = [
        filename,
        os.path.join(os.path.dirname(os.path.abspath(__file__)), filename),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "audio", os.path.basename(filename)),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "audio", os.path.basename(filename)),
    ]
    for cand in candidates:
        if os.path.exists(cand):
            return cand
    return filename

def play_audio(filename, start_offset=0.0):
    """Play audio file locally using sounddevice starting from start_offset seconds."""
    global _is_playing, _current_file
    filepath = resolve_audio_path(filename)
    if not os.path.exists(filepath):
        print(f"[Player Error] Audio file not found: {filename}")
        _is_playing = False
        return False

    try:
        data, samplerate = sf.read(filepath, dtype="float32")
        start_frame = int(max(0.0, start_offset) * samplerate)
        if start_frame < len(data):
            sd.stop()
            sd.play(data[start_frame:], samplerate)
            _is_playing = True
            _current_file = filepath
            return True
        else:
            _is_playing = False
            return False
    except Exception as e:
        print(f"[Player Warning] Local audio output unavailable: {e}")
        _is_playing = False
        return False

def stop_audio():
    """Stop any local audio playback."""
    global _is_playing
    try:
        sd.stop()
    except Exception:
        pass
    _is_playing = False

def is_playing():
    """Check if local audio is currently playing."""
    return _is_playing