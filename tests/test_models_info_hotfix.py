"""The web UI's configured/effective model contract."""
import ast
from pathlib import Path

import pytest
from fastapi import HTTPException


@pytest.mark.parametrize('backend,tags,expected', [
    ('ollama/qwen3:8b', ['qwen3:8b'], ('qwen3:8b', True, 'qwen3:8b')),
    ('ollama/gemma:7b', ['qwen3:8b'], ('gemma:7b', False, 'qwen3:8b')),
    ('ollama/gemma:7b', [], ('gemma:7b', False, None)),
    ('ollama/gemma3', ['gemma3:12b'], ('gemma3', True, 'gemma3:12b')),
    ('openrouter/vendor/model', ['qwen3:8b'], None),
])
def test_model_status(monkeypatch, backend, tags, expected):
    # Exercise the actual route function with fake Ollama and hardware, without
    # importing the unrelated downloader/worker dependencies in a lightweight test.
    import llm.manager
    monkeypatch.setattr(llm.manager, 'installed_models', lambda host: [
        {'name': tag, 'size_gb': 1.0} for tag in tags])
    source = Path(__file__).resolve().parents[1] / 'server' / 'api.py'
    tree = ast.parse(source.read_text(encoding='utf-8'))
    route = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                 and node.name == 'models' and any(isinstance(d, ast.Call) and
                 isinstance(d.func, ast.Attribute) and d.func.attr == 'get' and
                 d.args and isinstance(d.args[0], ast.Constant) and d.args[0].value == '/models'
                 for d in node.decorator_list))
    route.decorator_list = []
    env = {'config': {'llm': {'backend': backend}}, 'ollama_host': 'http://localhost:11434',
           '_nvidia_vram_gb': lambda: 24, 'HTTPException': HTTPException}
    exec(compile(ast.Module(body=[route], type_ignores=[]), str(source), 'exec'), env)
    data = env['models']()
    assert data['active'] == backend
    assert [m['name'] for m in data['installed']] == tags
    keys = ('configured_model', 'configured_installed', 'effective_model')
    if expected is None:
        assert all(key not in data for key in keys)
    else:
        assert tuple(data[key] for key in keys) == expected
