import wave
from pathlib import Path

import pytest
from scripts.check_whisper_audio import check_audio

ROOT = Path(__file__).resolve().parents[1]


def test_probe_uses_real_wav_and_checks_resampling():
    def decode(path, sampling_rate):
        with wave.open(path, 'rb') as f:
            assert (f.getframerate(), f.getnframes(), f.getnchannels()) == (8000, 3200, 1)
        assert sampling_rate == 16000
        return [0.1] * 6400
    check_audio(decode)


def test_probe_rejects_bad_decode():
    with pytest.raises(RuntimeError):
        check_audio(lambda *a, **k: [0.0] * 6400)


def test_pin_and_repair_are_consistent():
    assert 'av==18.1.0' in (ROOT / 'requirements.txt').read_text().splitlines()
    repair = (ROOT / 'Repair-Whisper.ps1').read_text()
    assert 'av==18.1.0' in repair and '--no-deps' in repair
    assert 'Get-WebVenvPython' in repair
    assert 'check_whisper_audio.py' in repair
    assert 'check_whisper_audio.py' in (ROOT / 'Setup.ps1').read_text()
    assert 'Repair-Whisper.cmd' in (ROOT / 'Start-Web.ps1').read_text()


def test_real_whisper_decoder_if_installed():
    pytest.importorskip('av')
    pytest.importorskip('faster_whisper')
    from faster_whisper.audio import decode_audio
    check_audio(decode_audio)
