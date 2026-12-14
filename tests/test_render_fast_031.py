import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from video.cutter import _cuda_cut_command
from video_editor.timeline import EditList
from video_editor.overlay import shorts_preset
from video_editor.c2a import apply_c2a


def test_hook_only_skips_media_edit():
    edit = EditList.from_dict({'hook': {'text': 'Ein guter Test', 'seconds': 86400}}, 10)
    assert edit is not None and not edit.is_noop() and not edit.needs_media_edit()
    for key, value in [('keep', [[1, 8]]), ('speed', 2), ('volume', .6), ('mutes', [[1, 2]]), ('fade_out', 1), ('mute_all', True)]:
        assert EditList.from_dict({'hook': edit.hook, key: value}, 10).needs_media_edit()


def test_cuda_plan_preserves_seek_and_filter_tail():
    info = {'source_codec_name': 'h264', 'source_pix_fmt': 'yuv420p'}
    cmd = ['ffmpeg', '-hwaccel', 'auto', '-ss', '1.23', '-i', 'in.mp4', '-t', '4.56', '-c:v', 'h264_nvenc', 'out.mp4']
    gpu = _cuda_cut_command(cmd, [], info)
    assert gpu[1:5] == ['-hwaccel', 'cuda', '-hwaccel_output_format', 'cuda']
    assert gpu[5:] == cmd[3:]
    chain = 'scale=1080:1920:force_original_aspect_ratio=decrease:flags=lanczos,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,subtitles=foo.ass'
    gpu = _cuda_cut_command(cmd[:-1]+['-vf', chain, cmd[-1]], [chain], info)
    assert 'scale_cuda=1080:1920' in gpu[gpu.index('-vf')+1]
    assert gpu[gpu.index('-vf')+1].endswith('pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,subtitles=foo.ass')
    assert _cuda_cut_command(cmd, ['crop=100:100'], info) is None
    assert _cuda_cut_command(cmd, [], {**info, 'source_pix_fmt': 'yuv420p10le'}) is None


def test_cuda_failure_uses_standard_then_software(monkeypatch, tmp_path):
    from video import cutter
    from core.models import ClipCandidate
    source = tmp_path/'s.mp4'; source.touch()
    calls=[]
    monkeypatch.setattr(cutter, 'source_probe', lambda p: {'source_codec_name':'h264','source_pix_fmt':'yuv420p'})
    monkeypatch.setattr(cutter, 'video_encoder_args', lambda: ['-c:v','h264_nvenc'])
    monkeypatch.setattr(cutter, 'using_hardware_encoder', lambda: True)
    def run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=1 if len(calls)<3 else 0, stderr='failed')
    monkeypatch.setattr(cutter.subprocess, 'run', run)
    cutter.cut_clip(source, ClipCandidate(1, 3, 80), tmp_path/'out.mp4', final=True)
    assert len(calls)==3 and '-hwaccel_output_format' in calls[0]
    assert 'auto' in calls[1] and 'h264_nvenc' in calls[1]
    assert '-hwaccel' not in calls[2] and 'libx264' in calls[2]
    assert all(c[c.index('-ss')+1]=='1.00' for c in calls)


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg required')
def test_combined_hook_and_cta_real_render(tmp_path):
    from PIL import Image, ImageChops
    source=tmp_path/'clip with space.mp4'
    subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=gray:s=270x480:r=10:d=6','-f','lavfi','-i','sine=frequency=440:duration=6','-c:v','libx264','-c:a','aac','-shortest',str(source)],check=True)
    def frame(t):
        raw=subprocess.check_output(['ffmpeg','-v','error','-ss',str(t),'-i',str(source),'-frames:v','1','-threads','1','-pix_fmt','rgb24','-f','rawvideo','-'])
        return Image.frombytes('RGB',(270,480),raw)
    before=frame(.5)
    h={**shorts_preset(),'text':'Ein guter Test','seconds':86400,'x':.5,'y':.13}
    apply_c2a(source, {'seconds':2}, {'video':{'encoder':'cpu'}}, hook=h,canvas=(270,480))
    early,late=frame(.5),frame(5.5)
    def hook_pixels(image):
        return image.crop((0,0,270,130)).convert('L').point(lambda v:255 if v>225 else 0).getbbox()
    assert hook_pixels(early)
    assert not hook_pixels(late)
    assert ImageChops.difference(early.crop((0,150,270,480)),late.crop((0,150,270,480))).convert('L').point(lambda v:255 if v>20 else 0).getbbox()
    assert not ImageChops.difference(before.crop((0,150,270,480)),early.crop((0,150,270,480))).convert('L').point(lambda v:255 if v>20 else 0).getbbox()
    info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type,duration','-of','json',str(source)]))
    assert {s['codec_type'] for s in info['streams']}=={'audio','video'}
    assert all(abs(float(s['duration'])-6)<.15 for s in info['streams'])
    assert not list(tmp_path.glob('ls_hook_*.ass'))


def test_vram_cap_never_raises_configured_worker_count(monkeypatch):
    from video import encoding
    monkeypatch.setattr(encoding, 'video_encoder_args', lambda *_: ['-c:v', 'h264_nvenc'])
    for stdout, expected in [('4096\n',1), ('24000\n',3), ('4096\n4096\n',3), ('N/A\n',3)]:
        monkeypatch.setattr(encoding.subprocess,'run',lambda *a, **k: SimpleNamespace(stdout=stdout,returncode=0))
        assert encoding.bounded_render_workers(3)==expected
