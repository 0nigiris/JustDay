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


def test_the_clipboard_history_was_empty_on_windows(tmp_path, monkeypatch):
    from justday import clipboard, glyphs, winclip

    monkeypatch.setattr(clipboard, "STORE", tmp_path / "clip.jsonl")
    monkeypatch.setattr(clipboard, "BLOBS", tmp_path / "blobs")
    seen: dict = {}
    clipboard.poll_once(seen)
    assert glyphs.to_clipboard("привет 🙂 мир")
    assert winclip.text() == "привет 🙂 мир"
    assert clipboard.poll_once(seen)["ok"] and clipboard.poll_once(seen) is None
    assert [i["preview"] for i in clipboard.items()] == ["привет 🙂 мир"]


def test_a_copied_picture_survives_the_windows_clipboard(tmp_path):
    from PySide6.QtGui import QColor, QImage

    from justday import winclip

    img = QImage(7, 5, QImage.Format.Format_RGB32)
    img.fill(QColor("#336699"))
    img.save(str(tmp_path / "a.png"))
    assert winclip.put_image(str(tmp_path / "a.png"))
    assert QImage.fromData(winclip.image()).pixelColor(3, 2) == QColor("#336699")
    dib = winclip._bytes  # без готового PNG — из DIB, как кладут Paint и PrintScreen
    with winclip._Open():
        raw = dib(winclip.CF_DIB)
    assert QImage.fromData(winclip._dib_to_png(raw)).pixelColor(3, 2) == QColor("#336699")
    assert winclip.text() is None


def test_server_mode_on_windows_reported_success_and_did_nothing(tmp_path, monkeypatch):
    """Состояние писалось в /tmp, которого нет, а экран, звук и замок звали программы Linux."""
    from justday import server

    monkeypatch.setattr(server, "here", lambda: True)  # человек рядом: гасить и запирать на CI нечего
    assert server.on("проверка")["ok"] and server.state()["waiting"]
    assert server.status()["guard_alive"]
    assert server.tick() is False
    was = server.state()
    was["since"] = 0  # срок вышел — машину возвращает сам демон, systemd-таймера тут нет
    server._save(was)
    server.tick()
    assert not server.state().get("on")
    assert server.unlocked() in (True, False)


def test_the_mixer_lists_programs_on_windows():
    """«Discord на 50» и строки Микшера: громкость программ на Windows не читалась вовсе."""
    from justday import winaudio

    try:
        got = winaudio.sessions()
    except Exception as e:
        pytest.skip(f"звуковой карты нет: {e}")  # раннер GitHub бывает без звука
    assert all(0 <= s["volume"] <= 1 and s["pid"] and s["name"] for s in got)
    assert winaudio.set_session(999_999_999, level=0.5) is False


def test_background_jobs_called_bash_on_windows(tmp_path, monkeypatch):
    """Фоновое дело на Windows падало: звали bash, а «остановить» — os.killpg, которых там нет."""
    import asyncio

    from justday import jobs

    monkeypatch.setattr(jobs, "DIR", tmp_path)

    async def go():
        done = asyncio.Queue()
        j = jobs.Jobs(lambda: None, done.put_nowait)
        first = await j.start("привет", "Write-Output hello")
        end = await asyncio.wait_for(done.get(), 60)
        assert end["state"] == "done" and "hello" in j.tail(first["id"])
        second = await j.start("долго", "Start-Sleep 120")
        assert j.stop(second["id"])
        assert (await asyncio.wait_for(done.get(), 30))["state"] == "stopped"

    asyncio.run(go())


def test_rescue_and_the_microphone_choice_died_without_systemctl(tmp_path, monkeypatch):
    """Экстренная перезагрузка и смена микрофона падали на Windows: ни systemctl, ни pactl там нет."""
    from justday import audio, cli, modules, rescue

    calls = []
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(cli, "control", lambda cmd, **kw: calls.append((cmd, kw["id"])))
    monkeypatch.setattr(modules, "restart", lambda mid: calls.append(("restart", mid)))
    (tmp_path / "island.log").write_text("хвост журнала", encoding="utf-8")
    assert audio.find_node("Samson") is None
    assert "хвост журнала" in rescue.restart().read_text(encoding="utf-8")
    assert calls == [("module_restart", "daemon"), ("restart", "ui")]
