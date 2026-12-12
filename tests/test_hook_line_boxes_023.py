import shutil
import subprocess

import pytest
from video_editor.overlay import ensure_hook, shorts_preset


def test_multiline_hook_generates_per_line_backgrounds(tmp_path):
    hook = {**shorts_preset(), 'text': 'Die Psychologie des Panikverkaufs', 'seconds': 3}
    ass = ensure_hook(None, tmp_path/'hook.ass', hook).read_text(encoding='utf-8')
    # two background drawings + two text events expected for the wrapped title
    assert ass.count('Dialogue:') >= 4
    assert 'Die Psychologie' in ass or 'Psychologie des' in ass


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='FFmpeg unavailable')
def test_multiline_compact_boxes_render(tmp_path):
    hook = {**shorts_preset(), 'text': 'Die Psychologie des Panikverkaufs', 'seconds': 1}
    ass = ensure_hook(None, tmp_path/'hook.ass', hook)
    raw = subprocess.check_output(['ffmpeg','-v','error','-f','lavfi','-i','color=c=gray:s=1080x1920:r=1:d=1','-vf',f'ass={ass}','-frames:v','1','-threads','1','-pix_fmt','rgb24','-f','rawvideo','-'])
    assert len(raw) == 1080*1920*3
