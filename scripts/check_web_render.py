"""Verify the actual FFmpeg selected by the engine before a long analysis."""
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from core.binaries import ffmpeg, ffprobe
from core.models import ClipCandidate
from video import cutter, encoding


def run_command(args):
    p = subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    if p.returncode:
        raise RuntimeError(f'{args[0]} (Exit {p.returncode}):\n{p.stderr[-5000:]}')
    return p.stdout


def check_render():
    binary = ffmpeg()
    print('FFmpeg:', binary, flush=True)
    print(run_command([binary, '-version']).splitlines()[0], flush=True)
    print('FFprobe:', ffprobe(), flush=True)
    with tempfile.TemporaryDirectory(prefix='ls-render-check-') as d:
        src, dst = Path(d)/'source.mp4', Path(d)/'clip.mp4'
        run_command([binary, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=160x96:r=20:d=1',
                     '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1', '-c:v', 'libx264',
                     '-c:a', 'aac', '-shortest', str(src)])
        # Exercise the actual cutter and shared flags; do not change the app's chosen encoder.
        with patch.object(encoding, '_selected', ('cpu', encoding.CPU_ARGS)):
            cutter.cut_clip(src, ClipCandidate(0, .8, 80), dst, normalize=True, final=True)
        duration = float(run_command([ffprobe(), '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(dst)]).strip())
        if not .65 <= duration <= 1:
            raise RuntimeError(f'Unexpected render duration: {duration}')
        # Verify the exact frame extraction flags too, including fps_mode.
        frames = list(encoding.sampled_frames(dst, every=4, width=160, height=96, hwaccel=False))
        if not frames:
            raise RuntimeError('FFmpeg frame sampling failed')
    print('FFmpeg-Schnitttest und Frame-Extraktion erfolgreich (CPU).', flush=True)


if __name__ == '__main__':
    check_render()
