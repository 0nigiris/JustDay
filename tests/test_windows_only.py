"""То, что на Windows молча не работало, а на Linux проверить нельзя: /proc там нет."""
import os
import socket
import subprocess
import sys

import pytest

from justday import config, providers, sysload

pytestmark = pytest.mark.skipif(not config.WINDOWS, reason="только Windows")


def test_the_load_panel_was_empty_on_windows():
    load = sysload.Load()
    load.snapshot()
    sum(i * i for i in range(3_000_000))
    snap = load.snapshot()
    assert snap["memory"]["total"] > 500 and snap["memory"]["avail"] > 0
    assert 0 < snap["cpu"]["percent"] <= 100 and len(snap["cpu"]["cores"]) == os.cpu_count()
    assert snap["disks"] and snap["uptime"] > 1 and snap["top"]


def test_the_brain_could_approve_itself_on_windows():
    """Токен демона лежит в профиле, а Claude едет внутри exe: прочитал — и разрешил себе сам."""
    s = socket.create_server(("127.0.0.1", 0))
    code = f"import socket; c=socket.create_connection(('127.0.0.1',{s.getsockname()[1]})); c.recv(1)"
    child = subprocess.Popen([sys.executable, "-c", code])
    conn, peer = s.accept()
    assert providers.spawned_by_ai_win(peer, os.getpid())       # потомок демона
    assert not providers.spawned_by_ai_win(peer, 999_999)       # чужая программа человека
    assert providers.spawned_by_ai_win(("127.0.0.1", 1), 999_999)  # не узнали — нельзя
    conn.close()
    child.wait(10)


def test_voice_key_went_to_a_plain_file_on_windows(monkeypatch, tmp_path):
    """Ключ ElevenLabs шёл через secret-tool, которого нет: ложился в secrets.env открытым текстом."""
    import keyring

    box = {}
    monkeypatch.setattr(keyring, "get_password", lambda s, n: box.get(n))
    monkeypatch.setattr(keyring, "set_password", lambda s, n, v: box.__setitem__(n, v))
    monkeypatch.setattr(keyring, "delete_password", lambda s, n: box.pop(n))
    monkeypatch.setattr(config, "SECRETS_FILE", tmp_path / "secrets.env")
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    config._KEYRING_CACHE.clear()
    providers._SECRETS.clear()
    config.set_secret("ELEVENLABS_API_KEY", "voice")
    assert box == {"elevenlabs": "voice"} and not config.SECRETS_FILE.exists()
    assert config.secret("ELEVENLABS_API_KEY") == "voice"
    config.set_secret("ELEVENLABS_API_KEY", "")
    assert not box and not config.secret("ELEVENLABS_API_KEY")
