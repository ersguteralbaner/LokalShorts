import json
import runpy
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np

from core.binaries import ffmpeg
from server.jobs import Worker
from video_editor.overlay import shorts_preset


def test_legacy_manual_hook_is_burned_at_its_position_in_manager_render():
    helper = runpy.run_path(str(Path(__file__).with_name("test_context_selection_038.py")))
    with TemporaryDirectory() as directory:
        root = Path(directory)
        config, db, client = helper["_setup"](root)
        try:
            video = "youtube_editor"
            source = root/"downloads"/f"{video}.mp4"
            subprocess.run([ffmpeg(),"-v","error","-f","lavfi","-i","color=gray:s=270x480:r=12:d=8",
                            "-f","lavfi","-i","sine=frequency=440:duration=8","-c:v","libx264",
                            "-c:a","aac","-shortest",str(source)],check=True,timeout=60)
            clip = helper["_feed"](root,db,video,8,0,8)
            original_clip = root / "initial-clip.mp4"
            shutil.copyfile(source, original_clip)
            db.set_clip(clip, path=str(original_clip))
            hook = {**shorts_preset(),"text":"Manual title","seconds":86400,"x":.36,"y":.13,
                    "background_color":"#FF00FF","font_size":68}
            response = client.post(f"/send-queue/{clip}/from-editor",json={
                "metadata":{"title":"Manual title","description":"","tags":[],"made_for_kids":False},
                "render_first":{"render_opts":{"edit":{"hook":hook},
                    "c2a":{"enabled":True,"seconds":5,"sound_enabled":False}}},
            }).raise_for_status().json()
            payload = json.loads(db.get_job(response["job_id"])["payload"])
            Worker._rerender_clip(SimpleNamespace(config=config),db,payload)
            item = client.get("/send-queue").raise_for_status().json()["items"][0]
            assert item["has_video"] and item["hook_rendered"] is True
            row = db.get_clip(item["clip_id"])
            saved = json.loads(row["render_opts"])["edit"]["hook"]
            assert (saved["placement"],saved["x"],saved["y"],saved["seconds"]) == ("manual",.36,.13,86400)
            for time in ("0.8","6"):
                raw = subprocess.check_output([ffmpeg(),"-v","error","-ss",time,"-i",row["path"],
                    "-frames:v","1","-threads","1","-pix_fmt","rgb24","-f","rawvideo","-"],timeout=30)
                rgb=np.frombuffer(raw,np.uint8).reshape((480,270,3))
                hit=(rgb[:,:,0]>150)&(rgb[:,:,1]<100)&(rgb[:,:,2]>150)
                y,x=np.where(hit[:115])
                assert len(y)>50 and abs(x.mean()/270-.36)<.04 and abs(y.mean()/480-.13)<.04
        finally:
            db.close()
