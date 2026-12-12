"""LokalShorts default watermark for fresh clips, with explicit overrides."""
import json
import shutil
import subprocess

import pytest
from video_editor import watermark


def test_default_matches_requested_settings():
    cfg = watermark.resolve_watermark({}, {})
    assert cfg == dict(type='text', text='@ersguteralbaner', font='Arial Black',
                       font_size=42, color='#FFFFFF', opacity=.85, position='moving',
                       padding=.06, scale=.18, rotation=0, shadow=True)
    cfg['text'] = 'changed'
    assert watermark.resolve_watermark({}, {})['text'] == '@ersguteralbaner'


def test_explicit_choices_win():
    custom = {'type':'text', 'text':'@custom'}
    assert watermark.resolve_watermark({}, {'watermark':custom}) == custom
    assert watermark.resolve_watermark({'watermark':None}, {'watermark':custom}) is None
    assert watermark.resolve_watermark({'watermark':{}}, {}) is None
    assert watermark.resolve_watermark({'watermark':custom}, {}) == custom


def test_moving_text_has_edge_padding_and_alternates(tmp_path):
    cfg = watermark.resolve_watermark({}, {})
    path = watermark.ensure_text(None, tmp_path/'wm.ass', cfg, (1080,1920), duration=7)
    ass = path.read_text()
    assert r'\an6\move(1015,960,' in ass
    assert r'\an4\move(113,960,' in ass
    assert '0:00:07.00,Watermark' in ass
    assert 'Watermark,Arial Black,42,&H26FFFFFF' in ass


@pytest.mark.parametrize('explicit', [False, True])
def test_render_persists_watermark_even_with_captions_off(tmp_path, monkeypatch, explicit):
    from core import pipeline, modes
    from core.models import ClipCandidate
    seen = []
    monkeypatch.setattr(modes, 'probe_size', lambda _: (1080,1920))
    def cut(source, candidate, output, ass_path=None, **kw):
        seen.append(ass_path.read_text() if ass_path else None)
        output.write_bytes(b'clip')
    from video_editor import c2a
    monkeypatch.setattr(c2a, "apply_c2a", lambda *_a, **_kw: None)
    monkeypatch.setattr(pipeline, 'cut_clip', cut)
    cfg = {'clips': {'vertical_live': True, 'captions': False}, 'paths': {'data_dir': str(tmp_path)}}
    opts = {'watermark': None} if explicit else None
    _, saved = pipeline._render_files(tmp_path/'source.mp4', ClipCandidate(start=0,end=8,score=80), [], tmp_path/'out', cfg, opts)
    assert json.loads(saved)['watermark'] == (None if explicit else watermark.resolve_watermark({},{}))
    assert (seen[0] is None) == explicit
    if not explicit:
        assert '@ersguteralbaner' in seen[0] and '0:00:08.40,Watermark' in seen[0]


def test_real_ffmpeg_text_switches_sides(tmp_path):
    binary = shutil.which('ffmpeg')
    if not binary:
        pytest.skip('FFmpeg unavailable')
    cfg = watermark.resolve_watermark({}, {})
    watermark.ensure_text(None, tmp_path/'wm.ass', cfg, (1080,1920), duration=5)
    for t, side in [(1,'right'), (4,'left')]:
        raw = subprocess.check_output([binary,'-v','error','-f','lavfi','-i','color=black:s=1080x1920:r=10:d=5', '-vf','subtitles=wm.ass,scale=270:480,format=gray','-ss',str(t),'-frames:v','1','-threads','1','-pix_fmt','gray','-f','rawvideo','-'],cwd=tmp_path)
        left = sum(sum(v > 32 for v in raw[i:i+135]) for i in range(0,len(raw),270))
        right = sum(sum(v > 32 for v in raw[i+135:i+270]) for i in range(0,len(raw),270))
        assert (right > left*2) if side == 'right' else (left > right*2)
