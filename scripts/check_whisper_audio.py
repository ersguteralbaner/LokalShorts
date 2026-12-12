"""Check the real Faster-Whisper file decoder without loading an AI model."""
import math
import struct
import tempfile
import wave
from pathlib import Path


def check_audio(decode_audio):
    with tempfile.TemporaryDirectory(prefix="ls-whisper-audio-") as temp:
        path = Path(temp) / "probe.wav"
        with wave.open(str(path), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(8000)
            stream.writeframes(b"".join(struct.pack("<h", int(4000 * math.sin(i / 10))) for i in range(3200)))
        samples = decode_audio(str(path), sampling_rate=16000)
        if len(samples) != 6400 or not all(math.isfinite(float(x)) for x in samples) or not any(abs(float(x)) > .01 for x in samples):
            raise RuntimeError("Whisper-Audiotest: unerwartete dekodierte Audiodaten.")


def main():
    from importlib.metadata import version
    from faster_whisper.audio import decode_audio
    print(f"Faster-Whisper {version('faster-whisper')}, PyAV {version('av')}")
    check_audio(decode_audio)
    print("Whisper-Audiotest erfolgreich (Datei geoeffnet und auf 16 kHz dekodiert).")


if __name__ == "__main__":
    main()
