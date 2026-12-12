"""CUDA graph construction, safe fallback and optional real device comparison."""
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from gaming import compose, layout
from video.encoding import CPU_ARGS


def plan(preset='split', **opts):
    return layout.plan(640, 360, {'preset':preset, 'cam':[0,0,.25,.5], 'game_fit':'fill', **opts})


def test_cuda_crops_and_layer_order_and_tail():
    p=plan(game_fit='fit')
    graph=compose.cuda_filter_graph(p,'eq=saturation=1.1','captions.ass')
    assert graph.startswith('[0:v]format=yuv420p[src]')
    assert 'gblur=sigma=12' in graph and 'interp_algo=bilinear' in graph
    assert 'force_original_aspect_ratio=decrease:force_divisible_by=2' in graph
    assert graph.count('hwdownload')==1
    for i,e in enumerate(p.elements):
        x,y,w,h=e.src
        assert f'[s{i}]crop={w}:{h}:{x}:{y}' in graph
        if i:
            assert f'overlay_cuda=x={e.dest[0]}:y={e.dest[1]}' in graph
    assert graph.endswith('setsar=1,eq=saturation=1.1,subtitles=captions.ass[v]')


def test_cuda_direct_frames_without_cpu_tail_and_circle_fallback():
    graph=compose.cuda_filter_graph(plan())
    assert graph.count('hwdownload')==1
    assert 'scale_cuda=' in graph and 'overlay_cuda=' in graph
    assert graph.endswith('hwdownload,format=yuv420p,setsar=1[v]')
    assert compose.cuda_filter_graph(plan('circle_cam')) is None
    shifted=layout.Plan('custom',(layout.Element('cam',(0,0,320,180),(0,0,1080,960),shift=51),))
    assert 'overlay_cuda=x=0:y=50' in compose.cuda_filter_graph(shifted)
    odd=layout.Plan('custom',(layout.Element('cam',(1,0,320,180),(0,0,1080,960)),))
    assert compose.cuda_filter_graph(odd) is None


def test_cuda_command_preserves_encoding_audio_and_maps():
    cmd=['ffmpeg','-y','-i','in.mp4','-filter_complex','old','-map','[v]','-map','0:a:0?', '-c:v','h264_nvenc','-c:a','aac','out.mp4']
    info={'source_codec_name':'h264','source_pix_fmt':'yuv420p'}
    gpu=compose._cuda_command(cmd,plan(),'','c.ass',info)
    assert gpu[gpu.index('-i')+1]=='in.mp4'
    assert gpu[gpu.index('-map'):]==cmd[cmd.index('-map'):]
    assert '-hwaccel_output_format' in gpu and '-filter_hw_device' in gpu
    assert compose._cuda_command(cmd,plan(),'','',dict(info,source_pix_fmt='yuv420p10le')) is None
    assert compose._cuda_command(cmd,plan('circle_cam'),'','',info) is None


def test_fallback_keeps_cpu_graph_then_cpu_encoder(monkeypatch,tmp_path):
    calls=[]
    monkeypatch.setattr(compose,'_cuda_status',{})
    monkeypatch.setattr(compose,'_cuda_failure',lambda *args:None)
    monkeypatch.setattr(compose,'video_encoder_args',lambda:['-c:v','h264_nvenc'])
    monkeypatch.setattr(compose,'source_probe',lambda p:{'source_codec_name':'h264','source_pix_fmt':'yuv420p'})
    def run(cmd,**kw):
        calls.append((cmd,kw))
        return SimpleNamespace(returncode=1 if len(calls)<4 else 0,stderr='unavailable')
    monkeypatch.setattr(compose.subprocess,'run',run)
    ass=tmp_path/'captions.ass'
    p=plan(); compose.render(tmp_path/'in.mp4',tmp_path/'out.mp4',p,ass_path=ass)
    assert len(calls)==4
    assert 'overlay_cuda=' in calls[0][0][calls[0][0].index('-filter_complex')+1]
    assert 'overlay=' in calls[1][0][calls[1][0].index('-filter_complex')+1]
    assert '-frames:v' in calls[0][0] and '-frames:v' in calls[1][0]
    assert 'h264_nvenc' in calls[2][0] and 'libx264' in calls[3][0]
    assert all(kw['cwd']==tmp_path for _,kw in calls)
    calls.clear()
    def success(cmd, **kw):
        calls.append((cmd,kw))
        return SimpleNamespace(returncode=0,stderr='')
    monkeypatch.setattr(compose.subprocess,'run',success)
    compose.render(tmp_path/'in.mp4',tmp_path/'out.mp4',p,cuda=False)
    assert all('-init_hw_device' not in cmd for cmd,_ in calls)


def test_metrics_survive_short_batch(capsys):
    from video.render_metrics import render_metrics
    with render_metrics('test batch'):
        pass
    assert 'test batch:' in capsys.readouterr().out


@pytest.fixture
def media(tmp_path):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('FFmpeg unavailable')
    source=tmp_path/'sample.mp4'
    subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=blue:s=640x360:r=10:d=1,drawbox=x=0:y=0:w=160:h=180:color=red:t=fill', '-f','lavfi','-i','sine=frequency=440:duration=1','-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-c:a','aac','-shortest',str(source)],check=True)
    ass=tmp_path/'captions.ass'
    ass.write_text('[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: Default,Arial,84,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,2,0,2,10,10,180,1\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,TEST\n',encoding='utf-8')
    return source,ass


def check_output(out):
    info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type,width,height,duration','-of','json',str(out)]))
    video=next(s for s in info['streams'] if s['codec_type']=='video')
    assert (video['width'],video['height'])==(1080,1920)
    assert abs(float(video['duration'])-1)<.15
    assert any(s['codec_type']=='audio' for s in info['streams'])
    from PIL import Image
    raw=subprocess.check_output(['ffmpeg','-v','error','-ss','0.4','-i',str(out),'-frames:v','1','-threads','1','-pix_fmt','rgb24','-f','rawvideo','-'])
    frame=Image.frombytes('RGB',(1080,1920),raw)
    assert frame.getpixel((540,100))[0]>150
    assert frame.getpixel((540,1200))[2]>150
    # Captions appear in the lower middle of the canvas.
    assert frame.crop((300,1550,780,1800)).convert('L').point(lambda x:255 if x>230 else 0).getbbox()


def test_real_cpu_fallback_with_captions(media,monkeypatch,tmp_path):
    source,ass=media
    monkeypatch.setattr(compose,'video_encoder_args',lambda:CPU_ARGS)
    out=compose.render(source,tmp_path/'out.mp4',plan(),ass_path=ass)
    check_output(out)


def test_real_cuda_if_device_available(media,tmp_path,capsys):
    from video.encoding import _probe,_CANDIDATES
    if not _probe(_CANDIDATES['nvenc']):
        pytest.skip('real NVENC device unavailable')
    source,ass=media
    out=compose.render(source,tmp_path/'gpu.mp4',plan(),ass_path=ass,cuda=True)
    assert 'gaming composition (NVDEC / CUDA scale' in capsys.readouterr().out
    check_output(out)
