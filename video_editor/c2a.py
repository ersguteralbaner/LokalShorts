"""Optional final-timeline call-to-action overlay, independent of captions."""
import json
import math
import subprocess
import time
import uuid
from pathlib import Path

from core.binaries import ffmpeg, ffprobe
from core.paths import discard
from video.encoding import CPU_ARGS, final_movflags, video_encoder_args
from video.file_replace import _replace_with_retry

ASSET = Path(__file__).resolve().parents[1] / 'assets' / 'c2a' / 'overlay.png'
SOUND = ASSET.with_name('sparkle.wav')
SOUND_IDS = ('pop', 'click', 'chime', 'whoosh', 'bubble', 'sparkle')
SOUNDS = {name: ASSET.with_name(name + '.wav') for name in SOUND_IDS}


def clean_c2a(value=None):
    cfg = value if isinstance(value, dict) else {}
    try:
        seconds = float(cfg.get('seconds', 5))
        if not math.isfinite(seconds):
            seconds = 5
    except (ValueError, TypeError):
        seconds = 5
    try:
        volume = float(cfg.get('sound_volume', 1.0))
        if not math.isfinite(volume):
            volume = 1.0
    except (ValueError, TypeError):
        volume = 1.0
    sound = cfg.get('sound_id', 'sparkle')
    if not isinstance(sound, str) or sound not in SOUNDS:
        sound = 'sparkle'
    return {'enabled': cfg.get('enabled', True) is not False,
            'seconds': max(0.5, min(86400, seconds)),
            'sound_enabled': cfg.get('sound_enabled', True) is not False,
            'sound_id': sound,
            'sound_volume': max(0.0, min(1.0, volume))}


def apply_c2a(path: Path, cfg: dict, config=None, *, hook=None, canvas=None, font="Arial Black"):
    cfg = clean_c2a(cfg)
    path = path.resolve()
    started = time.perf_counter()
    if not cfg['enabled']:
        return
    probe = subprocess.run([ffprobe(), '-v', 'error', 
        '-show_entries', 'stream=codec_type,width,height,duration:format=duration', '-of', 'json', str(path)],
        capture_output=True, text=True, check=True)
    data = json.loads(probe.stdout)
    stream = next(s for s in data['streams'] if s['codec_type'] == 'video')
    has_audio = any(s['codec_type'] == 'audio' for s in data['streams'])
    try:
        duration = float(stream['duration'])
    except (KeyError, ValueError, TypeError):
        duration = float(data['format']['duration'])
    start = max(0, duration - cfg['seconds'])
    if hook is not None and hook.get("placement") != "manual":
        # ASS uses centiseconds. Round down so the hook cannot survive into
        # the first frame of the CTA, including a very short intro.
        hook_end = math.floor(min(start,float(hook['seconds']))*100)/100
        hook = {**hook,'seconds':hook_end} if hook_end >= .1 else None
    fade = min(0.25, (duration - start) / 3)
    w, h = int(stream['width']), int(stream['height'])
    # Preserve the artwork aspect ratio even on landscape output.
    ow = max(2, round(min(w, h * 9 / 16) / 2) * 2)
    oh = max(2, round(min(h, w * 16 / 9) / 2) * 2)
    graph = (f'[1:v]scale={ow}:{oh}:flags=lanczos,format=rgba,'
             f'fade=t=in:st={start:.6f}:d={fade:.6f}:alpha=1[cta];'
             f'[0:v][cta]overlay=(W-w)/2:(H-h)/2:enable=gte(t\\,{start:.6f}):shortest=1[v]')
    tmp = path.with_suffix('.c2a.mp4')
    cmd = [ffmpeg(), '-y', '-filter_complex_threads', '1', '-i', str(path),
           '-loop', '1', '-framerate', '30', '-i', str(ASSET)]
    if cfg['sound_enabled'] and cfg['sound_volume'] > 0:
        cmd += ['-i', str(SOUNDS[cfg['sound_id']])]
        delay = round(start * 1000)
        audio_fmt = 'aformat=sample_rates=48000:channel_layouts=stereo'
        graph += (f';[2:a]{audio_fmt},asetpts=PTS-STARTPTS,'
                  f'volume={cfg["sound_volume"]:.6f},adelay={delay}:all=1,'
                  f'apad,atrim=duration={duration:.6f}[pop]')
        if has_audio:
            graph += (f';[0:a:0]{audio_fmt},asetpts=PTS-STARTPTS,apad,'
                      f'atrim=duration={duration:.6f}[voice];'
                      '[voice][pop]amix=inputs=2:duration=first:normalize=0,'
                      'alimiter=limit=0.98:level=0:latency=1[a]')
            audio_map = '[a]'
        else:
            audio_map = '[pop]'
        audio_args = ['-map', audio_map, '-c:a', 'aac', '-b:a', '192k']
    else:
        audio_args = ['-map', '0:a?', '-c:a', 'copy']
    ass = None
    try:
        if hook is not None:
            from video_editor.overlay import ensure_hook
            ass = path.parent / ('ls_hook_' + uuid.uuid4().hex + '.ass')
            ensure_hook(None, ass, hook, canvas=canvas or (w, h),font=font)
            graph += f';[v]subtitles={ass.name}[finalv]'
        enc = video_encoder_args(config)
        prefix = cmd + ['-filter_complex', graph, '-map', '[finalv]' if ass else '[v]', *audio_args]
        for args in (enc, CPU_ARGS) if enc != CPU_ARGS else (enc,):
            result = subprocess.run(prefix + [*args, *final_movflags(), str(tmp)],
                                    cwd=path.parent, capture_output=True, text=True)
            if not result.returncode:
                print(f"      {'C2A + Hook (one pass)' if hook is not None else 'C2A'}: {args[1]} | {time.perf_counter()-started:.1f}s", flush=True)
                break
            if args != CPU_ARGS:
                print('      Overlay GPU encoding failed — retrying on CPU', flush=True)
        else:
            raise RuntimeError('C2A overlay failed: ' + result.stderr[-1500:])
        if not _replace_with_retry(tmp, path, label='C2A Overlay'):
            raise RuntimeError('C2A overlay: video could not be replaced')
    finally:
        if ass is not None:
            discard(ass)
        discard(tmp)
