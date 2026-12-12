"""Regression: branded end cards cannot be activated by old settings."""
from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]

def test_legacy_module_cannot_render_or_append():
    from video import outro
    for name in ("append", "finish", "ensure_outro", "backfill", "enabled"):
        assert not hasattr(outro, name)

def test_renderers_do_not_call_end_card_module():
    for path in ("core/pipeline.py", "longform/assemble.py", "longform/process.py", "main.py"):
        source = (ROOT / path).read_text(encoding="utf-8")
        ast.parse(source)
        assert "from video import outro" not in source
        assert "outro-backfill" not in source

def test_end_card_has_no_settings_or_api():
    for path in ("config/settings.yaml", "ui/src/renderer/src/pages/Settings.tsx", "ui/src/renderer/src/lib/types.ts", "server/api.py"):
        source = (ROOT / path).read_text(encoding="utf-8")
        assert "BrandingCard" not in source
        assert "body.outro" not in source
        assert "outro:" not in source
        assert '"outro":' not in source
