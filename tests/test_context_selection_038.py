import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from core.binaries import ffmpeg, ffprobe
from core.state import StateDB
from main import load_config
from server.api import create_app
from server.context_selection import selected_edit, validate_ranges
from server.jobs import Worker


def _ffmpeg(*args):
    return subprocess.run([ffmpeg(), "-v", "error", "-y", *args], check=True,
                          capture_output=True, timeout=90).stdout


def _color(path, at):
    rgb = _ffmpeg("-ss", str(at), "-i", str(path), "-frames:v", "1",
                  "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
    return max(range(3), key=lambda channel: rgb[channel])


def _length(path):
    return float(subprocess.check_output([ffprobe(), "-v", "error", "-show_entries",
                                         "format=duration", "-of", "csv=p=0", str(path)]))


def _make_video(path, spans):
    video = []
    for color, length in spans:
        video += ["-f", "lavfi", "-i", f"color={color}:s=64x64:r=10:d={length}"]
    audio = ["-f","lavfi","-i","sine=frequency=440:sample_rate=48000"]
    graph = "".join(f"[{i}:v]" for i in range(len(spans)))
    _ffmpeg(*video,*audio,"-filter_complex",f"{graph}concat=n={len(spans)}:v=1:a=0[v]",
            "-map","[v]","-map",f"{len(spans)}:a","-shortest","-c:v","libx264","-preset","ultrafast",
            "-g","10","-c:a","aac",str(path))


def _setup(root):
    settings = Path(__file__).resolve().parents[1] / "config/settings.yaml"
    config = load_config(settings)
    config["paths"]["data_dir"] = str(root)
    config["clips"].update(vertical=False, captions=False)
    (root/"downloads").mkdir()
    (root/"transcripts").mkdir()
    db = StateDB(root/"state.db")
    api = TestClient(create_app(config, settings), base_url="http://127.0.0.1",
                     client=("127.0.0.1",50000))
    return config, db, api


def _feed(root, db, video, duration, start, end, keep=None):
    db.upsert_video(video,title="Source",channel_name="Test",duration=duration)
    opts = {"c2a":{"enabled":False}, "watermark":{}, "captions":False,
            "edit":{"keep":keep,"mutes":[[.4,.7]],"muted_words":[{"start":.4,"end":.7,"word":"test"}]}}
    (root/"transcripts"/f"{video}.json").write_text(json.dumps({"language":"de","segments":[]}))
    return db.add_clip(video,start,end,80,"Original clip",title="Original",render_opts=json.dumps(opts))


def test_ranges_keep_existing_cuts_and_move_audio_edits():
    original = {"keep":[[0,1],[2,4]],"mutes":[[2.2,2.4]],"hook":{"text":"Hello","seconds":1}}
    start,end,edit = selected_edit(original,40,44,[(290,292),(2,3),(291,294)])
    assert (start,end)==(2,294)
    assert edit["keep"]==[[0,1],[38,39],[40,42],[288,292]]
    assert edit["mutes"]==[[40.2,40.4]]
    assert edit["hook"]==original["hook"]
    assert original["keep"]==[[0,1],[2,4]]
    for invalid in [[(3,3.2)],[(float("nan"),4)],[(3,301)]]:
        try:
            validate_ranges(invalid,300)
        except ValueError:
            pass
        else:
            raise AssertionError(invalid)


def test_vod_picks_distant_ranges_through_api_and_render_worker():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        config,db,api = _setup(root)
        try:
            video = "foo_source"
            source = root/"downloads"/f"{video}.mp4"
            _make_video(source, [("red",10),("green",270),("blue",20)])
            clip = _feed(root,db,video,300,40,44,[[0,1],[2,4]])
            config["clips"]["captions"] = True
            opts=json.loads(db.get_clip(clip)["render_opts"])
            opts.update(captions=True,caption_lines=[{"start":2.4,"end":3,"text":"Korrigierter Untertitel"}])
            db.set_clip(clip,render_opts=json.dumps(opts))
            other = db.add_clip(video, 4, 8, 75, "Earlier clip")
            endpoint = f"/localshorts/context/{clip}"
            info = api.get(endpoint+"/timeline").raise_for_status().json()
            assert info == {"start":40,"end":44,"duration":300}
            response = api.get(endpoint+"/media",headers={"Range":"bytes=0-63"})
            assert response.status_code == 206 and len(response.content)==64
            assert api.post(endpoint+"/expand",json={"ranges":[[300,301]]}).status_code==400
            assert api.post(endpoint+"/expand",json={"ranges":[[40,41]]}).status_code==400
            queued = api.post(endpoint+"/expand", json={"ranges":[[290,291.5],[2,3]]}).raise_for_status().json()
            assert api.post(endpoint+"/expand",json={"ranges":[[2,3]]}).status_code==409
            assert db.get_clip(clip) is not None
            payload=json.loads(db.get_job(queued["job_id"])["payload"])
            Worker._rerender_clip(SimpleNamespace(config=config),db,payload)
            assert db.get_clip(clip) is None and db.get_clip(other) is not None
            new=next(row for row in db.clips_for_video(video) if row["id"]!=other)
            opts=json.loads(new["render_opts"])
            assert opts["edit"]["keep"]==[[0,1],[38,39],[40,42],[288,289.5]]
            assert opts["edit"]["mutes"]==[[38.4,38.7]]
            assert opts["edit"]["muted_words"][0]["start"]==38.4
            assert opts["caption_lines"]==[{"start":40.4,"end":41,"text":"Korrigierter Untertitel"}]
            assert abs(_length(new["path"])-5.5) <= .15
            assert [_color(new["path"], t) for t in (.5,2.5,4.7)] == [0,1,2]
        finally:
            db.close()


def test_live_picks_continue_across_two_original_blocks():
    with TemporaryDirectory() as directory:
        root=Path(directory)
        config,db,api=_setup(root)
        sid="b"*32
        original=f"local_live_{sid}_00000"
        next_block=f"local_live_{sid}_00001"
        folder=root/"live-recordings"/sid
        folder.mkdir(parents=True)
        (folder/"blocks.csv").write_text("part-00000.ts,0,20\npart-00001.ts,20,40\n")
        try:
            _make_video(root/"downloads"/f"{original}.mp4",[("red",20)])
            _make_video(root/"downloads"/f"{next_block}.mp4",[("blue",20)])
            _ffmpeg("-f","lavfi","-i","color=green:s=64x64:r=10:d=6","-c:v","libx264",
                    "-g","10","-f","mpegts",str(folder/"part-00002.ts"))
            _feed(root,db,next_block,20,1,2)
            clip=_feed(root,db,original,20,14,16)
            endpoint=f"/localshorts/context/{clip}"
            info=api.get(endpoint+"/timeline").raise_for_status().json()
            assert [(b["start"],b["end"]) for b in info["blocks"][:2]]==[(0,20),(20,40)]
            pending=info["blocks"][2]
            assert pending["start"]==40 and 40<pending["end"]<=44
            assert api.get(endpoint+"/media?block=1",headers={"Range":"bytes=0-63"}).status_code==206
            preview=api.get(endpoint+"/media?block=2",headers={"Range":"bytes=0-63"})
            assert preview.status_code==206 and preview.headers["content-type"]=="video/mp4"
            queued=api.post(endpoint+"/expand",json={"ranges":[[3,4],[25,27]]}).raise_for_status().json()
            payload=json.loads(db.get_job(queued["job_id"])["payload"])
            messages=[]
            with patch("server.jobs.broadcaster.publish",messages.append):
                Worker._rerender_clip(SimpleNamespace(config=config),db,payload)
            event=messages[-1]
            assert event["old_video_id"]==original and event["video_id"].startswith("local_ctx_")
            new=db.get_clip(event["new"])
            assert abs(_length(new["path"])-5) <= .25
            assert [_color(new["path"],t) for t in (.5,2.5,4)]==[0,0,2]
        finally:
            db.close()
