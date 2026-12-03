"""Без микрофона Whisper всё равно грузился при старте и держал полгигабайта памяти зря (3 дек., ВМ)."""
import sys
from types import SimpleNamespace

from justday import daemon


def _run(monkeypatch, query):
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(query_devices=query))
    loaded = []
    daemon._warm_stt(SimpleNamespace(load=lambda: loaded.append(1)))
    return loaded


def test_no_input_device_no_whisper(monkeypatch):
    def none(kind):
        raise ValueError("No input device matching")
    assert _run(monkeypatch, none) == []


def test_with_mic_still_warmed(monkeypatch):
    assert _run(monkeypatch, lambda kind: {"name": "mic"}) == [1]
