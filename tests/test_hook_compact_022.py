"""The compact Shorts style must cover less picture in the real renderer."""
import shutil
import subprocess

import pytest
from PIL import Image
from video_editor.overlay import clean_hook, ensure_hook, shorts_preset


def test_compact_defaults_and_custom_width():
    p = shorts_preset()
    assert p['font_size'] == 54 and p['background_padding'] == 8
    assert p['max_width'] == .76
    assert clean_hook({**p, 'max_width': .1})['max_width'] == .35
    assert 'max_width' not in clean_hook({'text': 'Legacy', 'seconds': 3})


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='FFmpeg unavailable')
@pytest.mark.parametrize('title', ['Was ist denn HIER LOS', 'Die Psychologie des Panikverkaufs'])
def test_compact_render_covers_less_picture(tmp_path, title):
    new = {**shorts_preset(), 'text': title, 'seconds': 3}
    old = {**new, 'font_size': 76, 'background_radius': 18, 'background_padding': 22}
    old.pop('max_width')
    bounds=[]; areas=[]
    for name, hook in [('old', old), ('new', new)]:
        ass = ensure_hook(None, tmp_path / (name+'.ass'), hook)
        raw = subprocess.check_output(['ffmpeg','-v','error','-f','lavfi','-i','color=c=gray:s=1080x1920:r=1:d=1','-vf',f'ass={ass}','-frames:v','1','-threads','1','-pix_fmt','rgb24','-f','rawvideo','-'])
        im=Image.frombytes('RGB',(1080,1920),raw).convert('L')
        mask=im.point(lambda v: 255 if v>225 else 0)
        bounds.append(mask.getbbox()); areas.append(mask.histogram()[255])
    assert bounds[1] and areas[1] < areas[0]*.65
    assert bounds[1][2]-bounds[1][0] <= 1080*.77
    print(title, bounds, areas)
