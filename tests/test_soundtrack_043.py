import json
import runpy
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from core.binaries import ffmpeg
from server import soundtrack_api
from video_editor.export import apply_edits
from video_editor.timeline import EditList


def _ffmpeg(*args):
    return subprocess.run([ffmpeg(), "-v", "error", "-y", *args], check=True,
                          capture_output=True, timeout=60).stdout


def test_audio_suggestions_import_and_mix():
    helper = runpy.run_path(str(Path(__file__).with_name("test_context_selection_038.py")))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        _, db, api = helper["_setup"](root)
        try:
            clip = helper["_feed"](root, db, "source", 15, 2, 8)
            (root / "transcripts/source.json").write_text(json.dumps({"segments": [
                {"start": 2, "end": 7, "text": "Die Rettungskräfte erreichten das brennende Haus."}
            ]}), encoding="utf-8")

            class Model:
                def generate(self, prompt, *, json_mode):
                    assert json_mode and "brennende Haus" in prompt
                    return '{"mood":"tense","theme":"rescue"}'

            def tracks(queries):
                assert queries == ["suspense rescue", "suspense", "dark ambient"]
                return [{"title": f"Track {i}"} for i in range(5)]

            with patch("llm.registry.create_backend", return_value=Model()), \
                    patch("core.pipeline._with_usable_model", return_value={}), \
                    patch.object(soundtrack_api, "search", side_effect=tracks):
                result = api.post(f"/clips/{clip}/soundtrack/suggestions")
            assert result.status_code == 200 and result.json()["generated"]
            assert "angespannt" in result.json()["mood"] and len(result.json()["tracks"]) == 5

            sample = root / "sound.wav"
            _ffmpeg("-f", "lavfi", "-i", "sine=frequency=660:duration=1", str(sample))
            uploaded = api.post("/soundtrack/upload", params={"name": "Eigene Musik.wav"}, content=sample.read_bytes())
            assert uploaded.status_code == 200, uploaded.text
            track = uploaded.json()
            assert api.get(f"/soundtrack/assets/{track['id']}/media").headers["content-type"] == "audio/mp4"
            assert api.post("/soundtrack/upload", params={"name": "bad.wav"}, content=b"not audio").status_code == 422

            for input_audio in (True, False):
                source = root / f"clip-{input_audio}.mp4"
                output = root / f"mixed-{input_audio}.mp4"
                voice = ["-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:a", "aac"] if input_audio else []
                _ffmpeg("-f", "lavfi", "-i", "color=black:s=160x128:r=24:d=2", *voice, "-c:v", "libx264", str(source))
                edit = EditList.from_dict({"music": {**track, "volume": 0.3, "duck": True}}, 2)
                apply_edits(source, edit, output)
                pcm = _ffmpeg("-i", str(output), "-t", "1.5", "-ac", "1", "-ar", "8000", "-f", "f32le", "-")
                signal = np.frombuffer(pcm, np.float32)
                frequencies = np.fft.rfftfreq(len(signal), 1 / 8000)
                fft = np.abs(np.fft.rfft(signal))
                assert fft[np.abs(frequencies - 660) < 3].max() > 5
                assert (fft[np.abs(frequencies - 440) < 3].max() > 5) == input_audio
        finally:
            db.close()
