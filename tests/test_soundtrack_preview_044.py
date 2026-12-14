import json
import runpy
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core.binaries import ffmpeg
from server import soundtrack_api


def test_preview_serves_local_byte_ranges_and_reuses_file_on_import():
    helper = runpy.run_path(str(Path(__file__).with_name("test_context_selection_038.py")))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        _, db, client = helper["_setup"](root)
        sample = root / "sample.mp3"
        subprocess.run(
            [ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(sample)],
            capture_output=True, check=True, timeout=30,
        )
        asset_id = "9e753e56-aadf-4fe7-8c43-aa203d122af9"
        item = {"id": asset_id, "preview": "https://prod-1.storage.jamendo.com/test.mp3", "title": "Test"}
        endpoint = f"/soundtrack/tracks/{asset_id}/preview"
        try:
            with (
                patch.object(soundtrack_api, "_catalog_track", return_value=item) as lookup,
                patch.object(soundtrack_api, "_download",
                             side_effect=lambda url, target: shutil.copyfile(sample, target)) as download,
            ):
                first = client.get(endpoint, headers={"Range": "bytes=0-63"})
                assert first.status_code == 206
                assert first.headers["content-type"] == "audio/mp4"
                assert first.headers["content-range"].startswith("bytes 0-63/")
                assert b"ftyp" in first.content
                second = client.get(endpoint)
                assert second.content[:64] == first.content and len(second.content) > 64
                lookup.assert_called_once()
                selected = client.post(f"/soundtrack/tracks/{asset_id}").json()
                assert Path(selected["path"]).read_bytes() == second.content
                download.assert_called_once()
        finally:
            db.close()


def test_pixabay_suggests_searches_without_calling_the_music_catalog():
    helper = runpy.run_path(str(Path(__file__).with_name("test_context_selection_038.py")))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        _, db, client = helper["_setup"](root)
        try:
            clip = helper["_feed"](root, db, "source", 15, 2, 8)
            (root / "transcripts/source.json").write_text(json.dumps({"segments": [
                {"start": 2, "end": 7, "text": "Besorgniserregender Vorfall."}
            ]}), encoding="utf-8")
            with (
                patch("llm.registry.create_backend"),
                patch("core.pipeline._with_usable_model", return_value={}),
                patch.object(soundtrack_api, "mood_for", return_value=("tense", "rescue")),
                patch.object(soundtrack_api, "search") as search,
            ):
                reply = client.post(f"/clips/{clip}/soundtrack/suggestions?provider=pixabay")
            assert reply.status_code == 200 and reply.json()["generated"]
            assert reply.json()["terms"] == [
                "suspense rescue", "suspense", "dark ambient", "suspense instrumental", "dark ambient background",
            ]
            assert reply.json()["tracks"] == []
            search.assert_not_called()
        finally:
            db.close()
