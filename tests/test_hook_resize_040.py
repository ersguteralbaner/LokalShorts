import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from core.binaries import ffmpeg
from video_editor.overlay import clean_hook, ensure_hook, hook_preview_layout, shorts_preset


HOOK = {**shorts_preset(),"font_size":68,"text":"Warum sich dieser Clip lohnt","seconds":2}


def test_preview_and_ass_share_the_width_and_keep_the_same_font_size():
    canvas = (1080,1920)
    with TemporaryDirectory() as directory:
        ass = Path(directory)/"hook.ass"
        for width, expected in ((.53,2),(.98,1)):
            hook = {**HOOK,"max_width":width}
            result = hook_preview_layout(hook,canvas)
            assert len(result["lines"]) == expected
            assert result["width"] <= width
            ensure_hook(None,ass,hook,canvas)
            content = ass.read_text(encoding="utf-8")
            dialogue = [line for line in content.splitlines() if line.startswith(("Dialogue: 100,","Dialogue: 101,"))]
            assert [line.rsplit('}',1)[-1] for line in dialogue] == result["lines"]
            assert "Style: Hook,Arial,68," in content


def test_manual_line_breaks_and_other_backgrounds_still_work():
    hook = {**HOOK,"max_width":.98,"text":"Erste Zeile\nZweite Zeile"}
    assert hook_preview_layout(hook,(1080,1920))["lines"] == ["Erste Zeile","Zweite Zeile"]
    assert clean_hook({**hook,"max_width":1})["max_width"] == .98
    with TemporaryDirectory() as directory:
        for background in ("none","box"):
            ass = Path(directory)/"hook.ass"
            ensure_hook(None,ass,{**hook,"background":background})
            assert r"Erste Zeile\NZweite Zeile" in ass.read_text(encoding="utf-8")


def test_ffmpeg_renders_one_band_after_widening():
    canvas = (270,480)
    with TemporaryDirectory() as directory:
        ass = Path(directory)/"hook.ass"
        for width, expected in ((.53,2),(.98,1)):
            ensure_hook(None,ass,{**HOOK,"max_width":width},canvas)
            result = subprocess.run([ffmpeg(),"-v","error","-f","lavfi","-i","color=black:s=270x480",
                                     "-vf","subtitles=hook.ass","-frames:v","1","-threads","1",
                                     "-f","rawvideo","-pix_fmt","gray","-"],
                                    cwd=ass.parent,capture_output=True,check=True)
            frame = Image.frombytes("L",canvas,result.stdout)
            active = [frame.crop((0,y,270,y+1)).getextrema()[1]>180 for y in range(480)]
            bands = sum(row and (not i or not active[i-1]) for i,row in enumerate(active))
            assert bands==expected
