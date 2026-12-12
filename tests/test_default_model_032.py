"""Local model defaults, migration and restart persistence without Ollama or media."""
import ast
import os
from pathlib import Path

import pytest
import yaml
from llm.manager import (
    DEFAULT_MODEL, has_explicit_model_selection, migrate_legacy_model,
    recommend_for, switch_model, usable_model_in,
)

ROOT = Path(__file__).resolve().parents[1]


def load_config_function():
    # Exercise the actual startup config loader, without importing optional
    # downloader/transcription/rendering modules in a lightweight test.
    tree = ast.parse((ROOT / 'main.py').read_text(encoding='utf-8'))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'load_config')
    scope = {'Path': Path, 'yaml': yaml, 'os': os, 'resolve_data_dir': lambda cfg: Path('.')}
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'main.py', 'exec'), scope)
    return scope['load_config']


@pytest.mark.parametrize('old', ['gemma:7b', 'ollama/gemma:7b', '"gemma:7b"', "'gemma:7b'"])
def test_legacy_default_migrates_on_start(tmp_path, old):
    settings = tmp_path / 'settings.yaml'
    settings.write_text(f'model: {old}  # my comment\nchannel: test\nllm:\n  num_ctx: 12345\n', encoding='utf-8')
    load = load_config_function()
    assert load(settings)['llm']['backend'] == 'ollama/gemma4:12b'
    assert settings.read_text() == 'model: gemma4:12b  # my comment\nchannel: test\nllm:\n  num_ctx: 12345\n'
    assert load(settings)['llm']['num_ctx'] == 12345
    assert load(settings)['llm']['backend'] == 'ollama/gemma4:12b'


@pytest.mark.parametrize('model', ['gemma4:12b','qwen3:8b','gemma:7b','openrouter/vendor/model'])
def test_user_selection_survives_restart(tmp_path, model):
    settings = tmp_path/'settings.yaml'
    settings.write_text('model: gemma4:12b  # keep\nchannel: test\n', encoding='utf-8')
    spec = switch_model(settings, model)
    assert has_explicit_model_selection(settings)
    assert load_config_function()(settings)['llm']['backend'] == spec
    assert 'channel: test' in settings.read_text() and '# keep' in settings.read_text()


def test_existing_other_choice_not_replaced(tmp_path):
    settings = tmp_path/'settings.yaml'
    text = 'model: qwen3:8b\nchannel: test\n'
    settings.write_text(text, encoding='utf-8')
    assert load_config_function()(settings)['llm']['backend'] == 'ollama/qwen3:8b'
    assert settings.read_text() == text


def test_new_and_missing_default(tmp_path):
    settings = tmp_path/'settings.yaml'
    settings.write_text('channel: test\n', encoding='utf-8')
    assert load_config_function()(settings)['llm']['backend'] == 'ollama/gemma4:12b'
    assert yaml.safe_load((ROOT/'config/settings.yaml').read_text())['model'] == DEFAULT_MODEL
    assert recommend_for(24)['model'] == DEFAULT_MODEL


def test_selection_and_fallback_order():
    installed = ['gemma:7b','qwen3:8b','gemma4:12b']
    assert usable_model_in('qwen3:8b', installed) == 'qwen3:8b'
    assert usable_model_in('', installed) == DEFAULT_MODEL
    assert usable_model_in('missing:tag', installed) == DEFAULT_MODEL
    assert usable_model_in('missing:tag', ['gemma:7b','qwen3:8b']) == 'qwen3:8b'
    assert usable_model_in('gemma:7b', installed) == 'gemma:7b'
