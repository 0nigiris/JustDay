"""Говорит Silero, а на диске лежали окружения двух других голосов: 20 ГБ, и убрать их было нечем."""
import importlib.util
from pathlib import Path

import pytest

from justday import parts


@pytest.fixture
def disk(tmp_path, monkeypatch):
    monkeypatch.setattr(parts.config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(parts.config, "SHARED_DATA", tmp_path / "data")
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setattr(parts.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(parts.subprocess, "run", lambda *a, **k: None)
    for d in ("data/chatterbox/.venv", "data/voice/.venv", "data/voice/voices", "data/voices/мой",
              "hf/hub/models--Qwen--Qwen3-TTS-12Hz-0.6B-Base", "hf/hub/models--Systran--faster-whisper-large-v3"):
        (tmp_path / d).mkdir(parents=True)
        (tmp_path / d / "файл").write_bytes(b"x" * 9000)
    return tmp_path


def names(engine):
    return [x.what for x in parts.leftovers({"tts": {"engine": engine}})]


def test_the_voice_in_use_is_never_a_leftover(disk):
    assert names("silero") == ["голос Chatterbox", "голос Qwen"]
    assert names("qwen") == ["голос Chatterbox"]
    assert names("chatterbox") == ["голос Qwen"]


def test_clean_keeps_his_own_voices_and_whisper(disk):
    parts.clean(parts.leftovers({"tts": {"engine": "silero"}}))
    assert names("silero") == []
    for kept in ("data/voices/мой/файл", "hf/hub/models--Systran--faster-whisper-large-v3/файл"):
        assert (disk / kept).exists()


def test_silero_speaks_without_the_qwen_environment():
    pytest.importorskip("torch")
    spec = importlib.util.spec_from_file_location("voice_server", Path(__file__).parent.parent / "voice/server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    light, full = Path("light"), Path("full")
    assert server._pick("silero", light, None, False) == light
    assert server._pick("silero", light, full, False) == light
    assert server._pick("qwen", light, full, False) == full
    assert server._pick("silero", light, full, True) == full    # «Qwen» попросили у лёгкой службы
