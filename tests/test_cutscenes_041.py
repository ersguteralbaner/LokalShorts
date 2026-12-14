from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import subprocess

from PIL import Image

from core.binaries import ffmpeg
from core.models import ClipCandidate, Segment
from video_editor import cutscenes
from video_editor.timeline import EditList


def test_automatic_selects_and_downloads_matching_stock():
    class Model:
        def generate(self,prompt,*,json_mode):
            assert json_mode and "Deutschland" in prompt
            return '{"scenes":[{"start":2,"query":"Berlin skyline Germany","reason":"Germany"}]}'
    with TemporaryDirectory() as directory:
        root = Path(directory)
        candidate = ClipCandidate(10,30,85)
        with patch.object(cutscenes,"search",return_value=[{"id":"video-7"}]) as search, \
             patch.object(cutscenes,"download",return_value={"id":"video-7"}) as download:
            answer = cutscenes.automatic(root,candidate,[Segment(12,17,"Deutschland.")],Model())
        assert answer[0]["id"]=="video-7" and answer[0]["start"]==2
        search.assert_called_once_with(root,"Berlin skyline Germany","video")
        download.assert_called_once_with(root,"video-7")


def test_original_clock_is_remapped_through_keeps_and_speed():
    e = EditList(duration=10,keep=[(0,3),(6,10)],speed=2)
    assert list(cutscenes.output_spans([{"id":"video-7","start":2,"end":7}],e,10)) == [
        ("video-7",1,1.5),("video-7",1.5,2)
    ]


def test_ffmpeg_cuts_in_picture_and_preserves_aac_payload():
    with TemporaryDirectory() as directory:
        root=Path(directory)
        path=root/"original.mp4"
        def av(*args):
            return subprocess.run([ffmpeg(),"-v","error","-y",*args],check=True,capture_output=True).stdout
        av("-f","lavfi","-i","color=red:s=64x96:r=24:d=4","-f","lavfi","-i","sine=frequency=440:duration=4",
           "-c:v","libx264","-c:a","aac","-shortest",str(path))
        picture=cutscenes.path_for(root,"photo-7")
        picture.parent.mkdir()
        Image.new("RGB",(96,64),"blue").save(picture)
        video=cutscenes.path_for(root,"video-8")
        av("-f","lavfi","-i","color=green:s=64x96:r=24:d=0.4","-c:v","libx264",str(video))
        sound=av("-i",str(path),"-vn","-c:a","copy","-f","adts","-")
        cutscenes.apply(path,root,[("photo-7",1,1.8),("video-8",2,3)],None,{})
        assert sound==av("-i",str(path),"-vn","-c:a","copy","-f","adts","-")
        def color(at):
            rgb=av("-ss",str(at),"-i",str(path),"-frames:v","1","-threads","1","-pix_fmt","rgb24","-f","rawvideo","-")
            return max(range(3),key=lambda c:rgb[c])
        assert [color(t) for t in (0.5,1.4,2.7,3.3)]==[0,2,1,0]
