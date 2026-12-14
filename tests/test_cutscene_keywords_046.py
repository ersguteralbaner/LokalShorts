import json
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from PIL import Image

from core.models import Segment
from server.jobs import Worker
from video_editor import cutscenes


def test_favorite_and_original_context_keep_transcript_keyword():
    helper = runpy.run_path(str(Path(__file__).with_name("test_context_selection_038.py")))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        config, db, client = helper["_setup"](root)
        try:
            video = "case_context"
            source = root / "downloads" / f"{video}.mp4"
            helper["_make_video"](source, [("red", 20)])
            clip = helper["_feed"](root, db, video, 20, 6, 10)
            db.upsert_video(video, title="Ägypten " * 22, channel_name="Podcast " * 12, duration=20)
            asset = "photo-pixabay-7"
            image = cutscenes.path_for(root, asset)
            image.parent.mkdir()
            Image.new("RGB", (64, 64), "blue").save(image)

            favorites = "/cutscenes/favorites"
            saved = client.post(favorites,json={"id":asset,"keyword":"  Qualität  ","query":"quality inspection"})
            assert saved.status_code == 200 and saved.json()[0]["keyword"] == "Qualität"
            assert client.get(favorites).json()[0]["query"] == "quality inspection"
            assert client.post(favorites,json={"id":asset,"keyword":"Qualität","query":"quality inspection"}).json() == saved.json()

            opts = json.loads(db.get_clip(clip)["render_opts"])
            opts["cutscenes"] = [{"id":asset,"start":.5,"end":2,"query":"quality inspection","keyword":"Qualität"}]
            db.set_clip(clip,render_opts=json.dumps(opts))
            queued = client.post(f"/localshorts/context/{clip}/expand",json={"ranges":[[1,3]]}).raise_for_status().json()
            payload = json.loads(db.get_job(queued["job_id"])["payload"])
            Worker._rerender_clip(SimpleNamespace(config=config),db,payload)
            new = db.clips_for_video(video)[0]
            assert Path(new["path"]).parent == root / "clips" / "schnittkontext" / str(clip)
            assert abs(helper["_length"](new["path"])-6) < .16
            assert [helper["_color"](new["path"],t) for t in (1,3,5)] == [0,2,0]
            assert json.loads(new["render_opts"])["cutscenes"][0]["keyword"] == "Qualität"
        finally:
            db.close()


def test_ai_separates_transcript_keyword_from_visual_search():
    class Model:
        def generate(self, prompt, *, json_mode):
            assert "exact word or short phrase" in prompt
            return '{"scenes":[{"start":2,"keyword":"Qualität","query":"quality inspection"}]}'

    scene = cutscenes.propose(Model(),[Segment(2,7,"Wir prüfen die Qualität.")],0,10)[0]
    assert scene["keyword"] == "Qualität"
    assert scene["query"] == "quality inspection"
