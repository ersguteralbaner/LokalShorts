import runpy
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core.binaries import ffmpeg
from video_editor import cutscenes


def test_video_upload_and_preview_before_inserting():
    helper = runpy.run_path(str(Path(__file__).with_name("test_context_selection_038.py")))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        _, db, client = helper["_setup"](root)
        try:
            path = root / "test.webm"
            subprocess.run(
                [ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x128:r=24:d=2",
                 "-c:v", "libvpx-vp9", str(path)], capture_output=True, check=True, timeout=30,
            )
            reply = client.post("/cutscenes/uploads?name=Meine%20Datei.webm", content=path.read_bytes())
            assert reply.status_code == 200, reply.text
            item = reply.json()
            assert item["author"] == "Meine Datei" and item["provider"] == "Eigene Datei"
            assert client.get("/cutscenes/uploads").json() == [item]
            asset = item["id"]
            preview = client.get(f"/cutscenes/assets/{asset}/preview", headers={"Range":"bytes=0-63"})
            assert preview.status_code == 206 and b"ftyp" in preview.content
            assert preview.headers["content-type"] == "video/mp4"
            assert client.post(f"/cutscenes/assets/{asset}").json() == item
            assert cutscenes.normalize(root,[{"id":asset,"start":0,"end":2}],4)[0]["id"] == asset
            assert client.post("/cutscenes/uploads?name=falsch.mp4", content=b"not video").status_code == 422

            remote = "video-pixabay-42"
            def cache(data, asset_id):
                cutscenes.path_for(data, asset_id).write_bytes(cutscenes.path_for(data,asset).read_bytes())
            with patch.object(cutscenes,"download",side_effect=cache) as download:
                reply = client.get(f"/cutscenes/assets/{remote}/preview")
                assert reply.status_code == 200 and b"ftyp" in reply.content[:32]
                assert client.get(f"/cutscenes/assets/{remote}/preview").status_code == 200
                download.assert_called_once_with(root.resolve(),remote)
        finally:
            db.close()
