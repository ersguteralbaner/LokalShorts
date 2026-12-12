"""Custom caption coordinates survive normal and highlighted ASS rendering."""
import shutil
import subprocess
import pytest
from video.captions import build_captions, custom_caption_center, custom_caption_position
from core.models import ClipCandidate

@pytest.mark.parametrize('highlight', [False, True])
@pytest.mark.parametrize('canvas', [(1080,1920),(1920,1080)])
def test_custom_events(tmp_path, highlight, canvas):
    p = build_captions([], ClipCandidate(0, 3, 80), tmp_path/'cap.ass',
        style={'position':'custom','x':.37,'y':.42,'highlight':highlight},
        lines=[{'start':0,'end':2,'text':'Hallo Welt'}],canvas=canvas)
    events=[line for line in p.read_text().splitlines() if line.startswith('Dialogue:')]
    assert len(events)==(2 if highlight else 1)
    assert all(r'{\an5\pos(%d,%d)}' % (round(.37*canvas[0]),round(.42*canvas[1])) in e for e in events)

@pytest.mark.parametrize('pos', ['top','middle','bottom'])
def test_presets_unchanged(tmp_path, pos):
    p=build_captions([], ClipCandidate(0,3,80),tmp_path/'cap.ass', style={'position':pos,'x':.2,'y':.3}, lines=[{'start':0,'end':2,'text':'Hallo'}])
    assert r'\pos' not in p.read_text()

def test_invalid_coordinates():
    assert custom_caption_center({'position':'custom','x':float('nan'),'y':'bad'}) == (.5,.72)
    assert custom_caption_center({'position':'custom','x':-1,'y':2}) == (.03,.97)

@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='no ffmpeg')
def test_render_position(tmp_path):
    from PIL import Image
    canvas=(270,480)
    p=build_captions([], ClipCandidate(0,3,80), tmp_path/'cap.ass', style={'position':'custom','x':.38,'y':.35}, lines=[{'start':0,'end':2,'text':'HALLO'}], canvas=canvas)
    data=subprocess.check_output(['ffmpeg','-v','error','-f','lavfi','-i','color=gray:s=270x480:r=1:d=1','-vf',f'ass={p}','-frames:v','1','-threads','1','-pix_fmt','rgb24','-f','rawvideo','-'])
    mask=Image.frombytes('RGB',canvas,data).convert('L').point(lambda v: 255 if v>225 else 0)
    x1,y1,x2,y2=mask.getbbox()
    assert abs((x1+x2)/2-canvas[0]*.38)<8
    assert abs((y1+y2)/2-canvas[1]*.35)<8
