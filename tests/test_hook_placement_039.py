import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops

from core.binaries import ffmpeg, ffprobe
from video_editor.hook_placement import (
    TOP_MARGIN, _seams, burn_hook, choose_position, hook_extent, overlap, smart_position,
)
from video_editor.overlay import shorts_preset


def _box(position, extent):
    x,y = position
    w,h = extent
    return x-w/2,y-h/2,x+w/2,y+h/2


def test_upper_hook_wins_even_with_a_busy_background():
    faces = [[(.19,.235,.77,.58)]]
    extent = (.66,.075)
    position = choose_position(extent,faces,activity=lambda b: 1 if b[1]<.3 else 0)
    box = _box(position,extent)
    assert position[0]==.5 and TOP_MARGIN <= box[1] < .15 and box[3] < faces[0][0][1]


def test_center_exactly_on_clear_divider_and_avoid_later_face():
    extent = (.62,.09)
    faces = [[(.16,.12,.8,.29),(.24,.54,.75,.9)]]
    assert choose_position(extent,faces,seams=(.42,)) == (.5,.42)
    faces.append([(.20,.411,.80,.55)])
    position = choose_position(extent,faces,seams=(.42,))
    assert position is not None and position[1]!=.42
    assert all(overlap(_box(position,extent),f)==0 for frame in faces for f in frame)


def test_top_margin_includes_two_lines_and_unsafe_hook_is_omitted():
    hook = {**shorts_preset(),"font_size":68,"text":"Die ganze Geschichte\nin zwei Zeilen"}
    extent = hook_extent(hook,(1080,1920))
    assert extent[1] > .07
    assert _box(choose_position(extent,[[]]),extent)[1]>=TOP_MARGIN
    assert choose_position(extent,[[(0,.06,1,.95)]]) is None


def test_metadata_beats_image_edges_and_pip_does_not_infer_a_divider():
    import numpy as np
    frame = np.vstack((np.full((160,270),50,np.uint8),np.full((320,270),160,np.uint8)))
    assert _seams([frame,frame],{"hook_seam":.47})==(.47,)
    assert _seams([frame,frame],{"used_preset":"small_cam"})==()
    assert abs(_seams([frame,frame],None)[0] - 1/3)<.01


def test_real_burn_on_divider_preserves_audio_and_uses_readable_size():
    canvas = (270,480)
    with TemporaryDirectory() as directory:
        original = Path(directory)/"picture.mp4"
        changed = Path(directory)/"hook.mp4"
        subprocess.run([ffmpeg(),"-v","error","-y","-f","lavfi","-i",
                        "color=black:s=270x480:r=12:d=1.5","-f","lavfi","-i",
                        "sine=frequency=440:duration=1.5","-c:v","libx264","-c:a","aac",
                        "-shortest",str(original)],check=True)
        changed.write_bytes(original.read_bytes())
        hook={**shorts_preset(),"font_size":68,"text":"Warum das passiert\nDer zweite Teil","seconds":86400}
        x,y=smart_position(changed,hook,canvas,gaming={"hook_seam":.44},c2a=False)
        assert (x,y)==(.5,.44)
        burn_hook(changed,{**hook,"x":x,"y":y},canvas,{})
        def capture(path):
            rgb=subprocess.check_output([ffmpeg(),"-v","error","-ss","0.8","-i",str(path),
                                         "-frames:v","1","-threads","1","-f","rawvideo","-pix_fmt","rgb24","-"])
            return Image.frombytes("RGB",canvas,rgb).convert("L")
        x0,y0,x1,y1=ImageChops.difference(capture(changed),capture(original)).point(
            lambda v: 255 if v>80 else 0).getbbox()
        assert abs((y0+y1)/2 - 480*.44) <= 3
        assert x1-x0>=120 and y1-y0>=36
        data=json.loads(subprocess.check_output([ffprobe(),"-v","error","-show_entries",
                                                "stream=codec_type","-of","json",str(changed)]))
        assert {s["codec_type"] for s in data["streams"]}=={"video","audio"}
