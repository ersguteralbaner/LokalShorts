import json
import shutil
import subprocess
from pathlib import Path

import pytest
from video_editor.c2a import clean_c2a, apply_c2a, ASSET
from video_editor.overlay import clean_hook, ensure_hook
from video_editor.timeline import EditList


def test_defaults_and_explicit_disable():
    assert clean_c2a() == {'enabled': True, 'seconds': 5, 'sound_enabled': True, 'sound_volume': 1, 'sound_id': 'sparkle'}
    assert clean_c2a({'enabled':False,'seconds':12}) == {**clean_c2a(), 'enabled':False,'seconds':12}
    assert clean_c2a({'seconds':'NaN'})['seconds'] == 5
    assert clean_c2a({'seconds':-3})['seconds'] == .5
    apply_c2a(Path('not-a-video'), clean_c2a({'enabled':False}))


def test_style_is_kept_and_duration_follows_edited_cut(tmp_path):
    hook = {'text':'A title','seconds':86400,'x':.42,'y':.35,'font':'Verdana', 'font_size':105,
            'background':'box','background_color':'#ff5500','background_opacity':.65,
            'color':'#EEEEEE','align':'left','bold':False,'italic':True}
    edit = EditList.from_dict({'keep':[[0,8],[12,20]],'speed':2,'hook':hook}, 20)
    assert edit.hook == {**hook,'seconds':8}
    ass = ensure_hook(None,tmp_path/'hook.ass',edit.hook).read_text()
    assert 'Style: Hook,Verdana,105,' in ass
    assert '&H590055FF' in ass
    assert r'\pos(454,672)' in ass
    assert '0:00:08.00,Hook' in ass
    assert '0,-1,0,0,100,100,0,0,3,8.0,0,4' in ass


def test_old_hook_and_invalid_style(tmp_path):
    old = {'text':'Legacy','seconds':3}
    assert clean_hook(old) == old
    ass = ensure_hook(None,tmp_path/'hook.ass',old).read_text()
    assert 'Arial Black,96' in ass and r'\pos' not in ass
    cleaned = clean_hook({'text':'test','font':'bad,style','x':-2,'y':1.2,'color':'invalid'})
    assert cleaned['font']=='Arial Black' and cleaned['x']==.03 and cleaned['y']==.97
    assert cleaned['color']=='#FFFFFF'


def make_video(path, seconds):
    subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i',f'color=c=gray:s=270x480:r=20:d={seconds}',
                    '-f','lavfi','-i',f'sine=frequency=440:duration={seconds}', '-c:v','libx264','-c:a','aac','-shortest',str(path)],check=True)


def frame(path,t):
    return subprocess.check_output(['ffmpeg','-v','error','-ss',str(t),'-i',str(path),'-frames:v','1','-threads','1','-pix_fmt','rgb24','-f','rawvideo','-'])


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='FFmpeg unavailable')
@pytest.mark.parametrize('length,seconds,before,after',[(7,5,1,3),(7,2,4,6),(2,5,None,1)])
def test_real_overlay_final_seconds(tmp_path,length,seconds,before,after):
    path=tmp_path/'clip.mp4';make_video(path,length)
    baseline=frame(path,after)
    apply_c2a(path,clean_c2a({'seconds':seconds}),{'video':{'encoder':'cpu'}})
    changed=frame(path,after)
    assert sum(a!=b for a,b in zip(changed,baseline)) > 10000
    if before is not None:
        early=frame(path,before)
        assert sum(a!=b for a,b in zip(early,baseline)) < 1000
    info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type,duration','-of','json',str(path)]))
    assert {s['codec_type'] for s in info['streams']}=={'audio','video'}
    assert abs(float(info['streams'][0]['duration'])-length)<.15


@pytest.mark.skipif(not shutil.which('ffmpeg'),reason='FFmpeg unavailable')
def test_real_hook_background_and_position(tmp_path):
    source=tmp_path/'base.mp4';make_video(source,3)
    ass=ensure_hook(None,tmp_path/'hook.ass',{'text':'HOOK','seconds':1,'x':.4,'y':.4,'font':'Arial','font_size':140,'background':'box','background_color':'#ff0000','background_opacity':1})
    path=tmp_path/'hook.mp4'
    subprocess.run(['ffmpeg','-v','error','-y','-i',str(source),'-vf',f'ass={ass}','-c:a','copy',str(path)],check=True)
    raw=frame(path,.5); red=[]
    for i in range(0,len(raw),3):
        if raw[i]>170 and raw[i+1]<90 and raw[i+2]<90:
            red.append((i//3%270,i//3//270))
    assert len(red)>100
    assert 80<sum(x for x,y in red)/len(red)<140 and 150<sum(y for x,y in red)/len(red)<230
    assert sum(a!=b for a,b in zip(frame(path,2),frame(source,2)))<1000


def audio_samples(path, start, duration):
    import array
    pcm = subprocess.check_output(['ffmpeg','-v','error','-ss',str(start),'-i',str(path),'-t',str(duration),'-vn','-ac','1','-ar','48000','-f','f32le','-'])
    return array.array('f', pcm)


def rms(samples):
    return (sum(x*x for x in samples)/max(1,len(samples)))**.5


@pytest.mark.skipif(not shutil.which('ffmpeg'),reason='FFmpeg unavailable')
@pytest.mark.parametrize('has_audio', [True, False])
def test_c2a_sound_at_overlay_start(tmp_path, has_audio):
    path=tmp_path/'clip.mp4'
    if has_audio:
        make_video(path, 7)
        original = rms(audio_samples(path, .5, .3))
    else:
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=c=gray:s=270x480:r=20:d=7','-c:v','libx264',str(path)],check=True)
        original=0
    apply_c2a(path,clean_c2a({'seconds':5,'sound_id':'pop','sound_volume':.25}),{'video':{'encoder':'cpu'}})
    early=rms(audio_samples(path,.5,.3)); late=rms(audio_samples(path,4,.3))
    assert abs(early-original)<.015 and abs(late-original)<.015
    # The sound is a brief frequency sweep near 660Hz; the source has only 440Hz.
    import math
    def band(start):
        x=audio_samples(path,start,.15)
        return max(abs(sum(v*complex(math.cos(2*math.pi*f*i/48000),math.sin(2*math.pi*f*i/48000)) for i,v in enumerate(x)))/len(x) for f in (660,680,700))
    assert band(2) > .003 and band(.5) < .001 and band(4) < .001
    info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_entries','stream=codec_type,duration','-of','json',str(path)]))
    assert all(abs(float(s['duration'])-7)<.1 for s in info['streams'])


def test_sound_options():
    assert clean_c2a({'sound_enabled':False,'sound_volume':2})['sound_enabled'] is False
    assert clean_c2a({'sound_volume':2})['sound_volume']==1
    assert clean_c2a({'sound_volume':-1})['sound_volume']==0
    assert clean_c2a({'sound_volume':'NaN'})['sound_volume']==1


@pytest.mark.skipif(not shutil.which('ffmpeg'),reason='FFmpeg unavailable')
def test_sound_off_keeps_original_audio(tmp_path):
    path=tmp_path/'clip.mp4';make_video(path,3)
    def encoded_audio():
        return subprocess.check_output(['ffmpeg','-v','error','-i',str(path),'-map','0:a','-c','copy','-f','adts','-'])
    before=encoded_audio()
    apply_c2a(path,clean_c2a({'sound_enabled':False}),{'video':{'encoder':'cpu'}})
    assert encoded_audio()==before


def test_sound_assets_and_safe_selection():
    import wave
    from video_editor.c2a import SOUNDS
    root = Path(__file__).resolve().parents[1]
    for key, path in SOUNDS.items():
        assert clean_c2a({'sound_id':key})['sound_id']==key
        assert path.read_bytes() == (root/'ui/src/renderer/src/assets/c2a-sounds'/path.name).read_bytes()
        with wave.open(str(path)) as wav:
            assert wav.getframerate()==48000 and 0 < wav.getnframes()/48000 < .5
    assert len({p.read_bytes() for p in SOUNDS.values()})==6
    for bad in ('../../outside', None, [], {}, 23):
        assert clean_c2a({'sound_id':bad})['sound_id']=='sparkle'


@pytest.mark.skipif(not shutil.which('ffmpeg'),reason='FFmpeg unavailable')
@pytest.mark.parametrize('sound_id', ['click','chime','whoosh','bubble','sparkle'])
def test_selected_sound_mixes_at_correct_time(tmp_path, sound_id):
    from video_editor.c2a import SOUNDS
    path=tmp_path/'clip.mp4'
    subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','color=c=gray:s=270x480:r=20:d=3','-c:v','libx264',str(path)],check=True)
    apply_c2a(path,{'seconds':1} if sound_id=='sparkle' else {'seconds':1,'sound_id':sound_id,'sound_volume':1}, {'video':{'encoder':'cpu'}})
    assert rms(audio_samples(path,.5,.3))<.001
    assert rms(audio_samples(path,2,.1))>.005
    assert rms(audio_samples(path,2.6,.2))<.001
    # Compare against the actual selected source waveform, not just any sound.
    a=audio_samples(path,2,.45); b=audio_samples(SOUNDS[sound_id],0,.45)
    n=min(len(a),len(b)); a=a[:n]; b=b[:n]
    similarity=sum(x*y for x,y in zip(a,b))/(max(1e-12,sum(x*x for x in a)*sum(y*y for y in b))**.5)
    assert similarity > .65


def test_new_defaults_preserve_saved_choices():
    old = {'sound_id':'pop','sound_volume':.25,'sound_enabled':False}
    assert clean_c2a(old) == {**clean_c2a(), **old}
    assert clean_c2a({'sound_volume':0})['sound_volume']==0
