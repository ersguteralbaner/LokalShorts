"""Longform must concatenate only content, even with a legacy outro flag."""
from pathlib import Path
from types import SimpleNamespace
import pytest
from longform import assemble

@pytest.mark.parametrize("config", [{}, {"clips": {"outro": True}}, {"clips": {"outro": False}}])
def test_only_selected_segments_are_joined(monkeypatch, tmp_path, config):
    monkeypatch.setattr(assemble, "video_encoder_args", lambda: ["-c:v", "libx264"])
    def run(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"video")
        return SimpleNamespace(returncode=0, stderr="")
    monkeypatch.setattr(assemble.subprocess, "run", run)
    def join(listing, dst):
        lines = listing.read_text().splitlines()
        assert len(lines) == 2
        assert "seg_00000.mp4" in lines[0] and "seg_00001.mp4" in lines[1]
        dst.write_bytes(b"joined")
        return SimpleNamespace(returncode=0, stderr="")
    monkeypatch.setattr(assemble, "concat", join)
    src = tmp_path / "in.mp4"
    src.write_bytes(b"source")
    dst = tmp_path / "out.mp4"
    assert assemble.assemble(src, [(0, 3), (6, 9)], dst, "test", config=config) == dst
