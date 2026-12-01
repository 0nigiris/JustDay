"""Silero жил в демоне и держал там torch всю жизнь (Р-35); теперь его держит служба голоса.

Главное, что нельзя сломать: если службы нет — Джарвис говорит сам, а не молчит."""
from __future__ import annotations

import socket
import struct
import threading

import numpy as np
import pytest

from justday import config
from justday import tts as tts_mod


def голос(tmp_path, monkeypatch) -> tts_mod.TTS:
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    (tmp_path / "v5_ru.pt").write_bytes(b"x")  # сама модель службе нужна по пути; здесь служба подставная
    cfg = {"engine": "silero", "speaker": "eugene", "sample_rate": 48000, "speed": 1.0, "lang": "ru",
           "silero_model_url": "https://example.test/v5_ru.pt"}
    t = tts_mod.TTS(cfg)
    monkeypatch.setattr(t, "SOCKET", tmp_path / "voice.sock")
    return t


def служба(path, samples: np.ndarray, asked: list) -> None:
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(str(path))
    srv.listen(1)

    def serve() -> None:
        conn, _ = srv.accept()
        with conn:
            asked.append(conn.makefile("rb").readline())
            data = samples.astype("<i2").tobytes()
            conn.sendall(struct.pack("<I", len(data)) + data + struct.pack("<I", 0))
        srv.close()

    threading.Thread(target=serve, daemon=True).start()


def test_фраза_берётся_из_службы_голоса(tmp_path, monkeypatch) -> None:
    t = голос(tmp_path, monkeypatch)
    asked: list = []
    служба(tmp_path / "voice.sock", np.arange(1000, dtype=np.int16), asked)
    monkeypatch.setattr(t, "_silero", lambda: (_ for _ in ()).throw(AssertionError("torch поднят в демоне")))
    pcm = t.synth("Привет")
    assert len(pcm) == 1000 and b'"silero"' in asked[0]


def test_нет_службы_говорит_демон_сам(tmp_path, monkeypatch) -> None:
    # Без torch synth уходит в espeak-ng — это уже другой путь, и на чистой машине его нет.
    pytest.importorskip("torch")
    t = голос(tmp_path, monkeypatch)

    class Модель:
        def apply_tts(self, **kw):
            import torch
            return torch.zeros(480)

    monkeypatch.setattr(t, "_silero", lambda: Модель())
    assert len(t.synth("Привет")) == 480


def test_при_запуске_голос_не_будят_и_torch_не_грузят(tmp_path, monkeypatch) -> None:
    """Беда (2 дек.): служба голоса поднималась с каждым стартом демона и 40 минут держала 1,3 ГБ."""
    t = голос(tmp_path, monkeypatch)
    (tmp_path / "voice.sock").touch()
    sent: list = []
    monkeypatch.setattr(t, "nudge", lambda cmd, **kw: sent.append((cmd, kw)) or True)
    monkeypatch.setattr(t, "_silero", lambda: (_ for _ in ()).throw(AssertionError("torch поднят в демоне")))
    t.load()
    assert not sent


def test_silero_не_тянет_видеокарту_а_qwen_по_прежнему_получает_её(tmp_path) -> None:
    """Беда (2 дек.): говорил Silero, а в памяти висела CUDA-сборка для Qwen."""
    import ast
    from pathlib import Path

    tree = ast.parse((Path(__file__).parent.parent / "voice/server.py").read_text(encoding="utf-8"))
    ns: dict = {}
    exec(compile(ast.Module([n for n in tree.body if getattr(n, "name", "") == "_needs_full"], []), "s", "exec"), ns)
    full = ns["_needs_full"]
    assert not full({"cmd": "silero"}) and not full({"cmd": "warm", "engine": "silero"}) and not full({"cmd": "ping"})
    assert full({"cmd": "warm"}) and full({"cmd": "say"}) and full({"cmd": "design"}) and full({"cmd": "clone"})
