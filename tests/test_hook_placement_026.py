import shutil
import subprocess

import pytest
from video_editor.hook_placement import choose_position, smart_position, hook_extent, overlap, burn_hook
from video_editor.overlay import shorts_preset, ensure_hook


def box(pos, extent):
    x,y=pos; w,h=extent
    return x-w/2,y-h/2,x+w/2,y+h/2


def test_avoids_face_in_later_frame():
    extent=(.46,.08)
    heads=[[],[(.16,.025,.84,.27)],[(.10,.39,.8,.42)]]
    pos=choose_position(extent,heads,reserved=[(.1,.45,.9,.78)])
    assert all(overlap(box(pos,extent),f)==0 for frame in heads for f in frame)
    assert pos[1]<.45


def test_prefers_safe_split_boundary():
    pos=choose_position((.5,.06), [[(.16,.10,.80,.24)]],seams=(.36,),reserved=[(.12,.424,.86,.768)])
    assert abs(pos[1]-.36)<.03


def test_single_video_prefers_top():
    assert choose_position((.5,.06),[[]])[1]<.15


def test_extent_includes_multiline():
    h={**shorts_preset(),'text':'Warum Deutschland\nso teuer ist','seconds':86400}
    w,height=hook_extent(h,(1080,1920))
    assert 0<w<.8 and .05<height<.2


@pytest.mark.skipif(not shutil.which('ffmpeg'),reason='FFmpeg unavailable')
def test_final_frame_hook(tmp_path):
    from PIL import Image
    source=tmp_path/'short.mp4'
    subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=gray:s=270x480:r=10:d=4','-f','lavfi','-i','sine=frequency=440:duration=4','-c:v','libx264','-c:a','aac','-shortest',str(source)],check=True)
    hook={**shorts_preset(),'text':'Das ist ein Test','seconds':86400}
    x,y=smart_position(source,hook,(270,480),c2a=False)
    hook.update(x=x,y=y)
    burn_hook(source,hook,(270,480),{'video':{'encoder':'cpu'}})
    for t in (0,3.8):
        raw=subprocess.check_output(['ffmpeg','-v','error','-ss',str(t),'-i',str(source),'-frames:v','1','-threads','1','-f','rawvideo','-pix_fmt','rgb24','-'])
        im=Image.frombytes('RGB',(270,480),raw).convert('L')
        assert im.point(lambda v:255 if v>225 else 0).getbbox()
    import json
    data=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type,duration','-of','json',str(source)]))
    assert {s['codec_type'] for s in data['streams']}=={'audio','video'}
    assert abs(float(data['streams'][0]['duration'])-4)<.15
