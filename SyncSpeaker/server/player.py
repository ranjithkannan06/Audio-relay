import sounddevice as sd
import soundfile as sf

def play_audio(filename):
    data, samplerate = sf.read(filename, dtype='float32')
    sd.play(data, samplerate)
    sd.wait()