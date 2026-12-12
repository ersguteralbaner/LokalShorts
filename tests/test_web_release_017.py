import hashlib
import json
from pathlib import Path
import pytest
from scripts.check_web_release import verify_release, VERSION


def test_mixed_version_is_rejected(tmp_path):
    p = tmp_path / 'video' / 'cutter.py'
    p.parent.mkdir()
    p.write_bytes(b'correct\n')
    (tmp_path/'WEB-RELEASE.json').write_text(json.dumps({'version':VERSION,'files':{'video/cutter.py':hashlib.sha256(b'correct\n').hexdigest()}}))
    verify_release(tmp_path)
    p.write_bytes(b'correct\r\n')
    verify_release(tmp_path)
    p.write_text('old cutter')
    with pytest.raises(RuntimeError, match='video/cutter.py'):
        verify_release(tmp_path)


def test_full_release_manifest():
    verify_release(Path(__file__).resolve().parents[1])
