"""FFmpeg compatibility regression for the web release (no GPU required)."""
import shutil
import subprocess
from unittest.mock import patch

import pytest
from core.models import ClipCandidate
from video import cutter, encoding


def test_cut_uses_modern_cfr_and_preserves_cpu_fallback(tmp_path):
    calls = []
    def run(cmd, **kwargs):
        calls.append(cmd)
        assert '-vsync' not in cmd
        assert cmd[cmd.index('-fps_mode') + 1] == 'cfr'
        return subprocess.CompletedProcess(cmd, 1 if len(calls) == 1 else 0, '', 'GPU error')
    with patch.object(encoding, '_selected', ('nvenc', encoding._CANDIDATES['nvenc'])), patch.object(cutter.subprocess, 'run', run):
        # Avoid resolving the binary while subprocess.run is mocked.
        with patch.object(cutter, 'ffmpeg', return_value='ffmpeg'):
            cutter.cut_clip(tmp_path/'in.mp4', ClipCandidate(0, 1, 80), tmp_path/'out.mp4')
    assert len(calls) == 2
    assert 'h264_nvenc' in calls[0] and 'libx264' in calls[1]


def test_bad_option_is_not_retried_as_cpu(tmp_path):
    with patch.object(encoding, '_selected', ('nvenc', encoding._CANDIDATES['nvenc'])), patch.object(cutter, 'ffmpeg', return_value='ffmpeg'), patch.object(cutter.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', "Unrecognized option 'example'.\nError splitting the argument list: Option not found")) as run:
        with pytest.raises(RuntimeError, match='Unrecognized option'):
            cutter.cut_clip(tmp_path/'in.mp4', ClipCandidate(0,1,80), tmp_path/'out.mp4')
        assert run.call_count == 1


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='FFmpeg required')
def test_real_cut_and_sample(tmp_path):
    source = tmp_path/'source.mp4'
    target = tmp_path/'cut.mp4'
    subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i','testsrc2=s=160x96:r=20:d=2','-f','lavfi','-i','sine=frequency=440:duration=2','-c:v','libx264','-c:a','aac','-shortest',str(source)],check=True)
    with patch.object(encoding, '_selected', ('cpu', encoding.CPU_ARGS)):
        cutter.cut_clip(source, ClipCandidate(.25,1.25,80), target, normalize=True, final=True)
    assert encoding.readable_video(target)
    duration = float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0',str(target)]))
    assert .9 <= duration <= 1.15
    frames = list(encoding.sampled_frames(target, every=4, width=160, height=96, hwaccel=False))
    assert len(frames) == 5
    assert [i for i,_ in frames] == [0,4,8,12,16]
    assert frames[0][1].shape == (96,160,3)
