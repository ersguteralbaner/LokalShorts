import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from core.binaries import ffmpeg
from core.models import ClipCandidate
from core.pipeline import _render_files
from video_editor.hook_placement import choose_position
from video_editor.overlay import shorts_preset


def test_center_above_captions_or_away_from_faces():
    band = (0,.66,1,.80)
    options = dict(protected=[band],preferred_y=.59,centered=True)
    assert choose_position((.65,.08),[[]],**options) == (.5,.59)
    with_face = choose_position((.65,.08),[[(.22,.48,.78,.62)]],**options)
    assert with_face and with_face[0] == .5 and with_face[1] < .4
    assert choose_position((.65,.08),[[(0,.08,1,.85)]],**options) is None


def test_existing_permanent_hook_avoids_captions_and_ends_before_cta():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        source = root/"clip.mp4"

        def av(*args):
            return subprocess.run([ffmpeg(),"-v","error","-y",*args],check=True,
                                  capture_output=True,timeout=90).stdout

        av("-f","lavfi","-i","color=gray:s=270x480:r=12:d=8","-f","lavfi","-i",
           "sine=frequency=440:duration=8","-c:v","libx264","-c:a","aac","-shortest",str(source))
        opts = {
            "caption_lines":[{"start":0,"end":8,"text":"CAPTIONS BLEIBEN LESBAR"}],
            "caption_style":{"position":"bottom","color":"#00FF00","highlight":False,"font_size":92},
            "edit":{"hook":{**shorts_preset(),"text":"Welchen Anime schauen\nwir?","placement":"auto",
                           "background_color":"#FF00FF","font_size":68,"seconds":86400,"x":.3,"y":.75}},
            "c2a":{"enabled":True,"seconds":2.7,"sound_enabled":False},
            "watermark":{"enabled":False},
        }
        rendered, stored = _render_files(source,ClipCandidate(0,8,90),[],root/"out",
                                         {"paths":{"data_dir":str(root)},"clips":{"vertical":False}},opts)
        hook = json.loads(stored)["edit"]["hook"]
        assert hook["x"] == .5 and hook["y"] < .68 and hook["seconds"] == 86400

        def frame(t):
            raw = av("-ss",str(t),"-i",str(rendered),"-frames:v","1","-threads","1",
                     "-f","rawvideo","-pix_fmt","rgb24","-")
            return np.frombuffer(raw,np.uint8).reshape((480,270,3))

        def magenta(rgb):
            return (rgb[:,:,0]>150)&(rgb[:,:,1]<100)&(rgb[:,:,2]>150)

        def green(rgb):
            return (rgb[:,:,0]<110)&(rgb[:,:,1]>140)&(rgb[:,:,2]<110)

        early = frame(5)
        assert magenta(early).any() and green(early).any()
        assert np.where(magenta(early))[0].max() < np.where(green(early))[0].min()
        assert not magenta(frame(5.5)).any()
