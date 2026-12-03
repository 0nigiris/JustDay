"""На Windows демон слушает TCP-порт на 127.0.0.1, а его видят все процессы машины.

Без токена любая программа на компьютере могла бы велеть Джарвису что угодно; токен лежит в
профиле человека, и демон обрывает тех, кто его не прислал первой строкой."""
import asyncio
import json
import socket
from types import SimpleNamespace

from justday import config
from justday.daemon import Daemon


def test_a_stranger_without_the_token_cannot_command_jarvis(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TOKEN_FILE", tmp_path / "control.token")
    monkeypatch.setattr(config, "CONTROL_PORT", 0)
    heard = []

    async def client(reader, writer):
        heard.append(json.loads(await reader.readline()))
        writer.write(b'{"ok": true}\n')
        await writer.drain()
        writer.close()

    async def main():
        server = await Daemon._serve_tcp(SimpleNamespace(_client=client))
        port = server.sockets[0].getsockname()[1]
        assert server.sockets[0].getsockname()[0] == "127.0.0.1"
        loop = asyncio.get_running_loop()

        def stranger():
            with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                s.sendall(b'{"cmd": "say"}\n')
                return s.recv(100)

        def owner():
            monkeypatch.setattr(config, "WINDOWS", True)
            monkeypatch.setattr(config, "CONTROL_PORT", port)
            with config.control_socket(5) as s:
                s.sendall(b'{"cmd": "status"}\n')
                return s.recv(100)

        assert await loop.run_in_executor(None, stranger) == b""
        assert await loop.run_in_executor(None, owner) == b'{"ok": true}\n'
        server.close()

    asyncio.run(main())
    assert heard == [{"cmd": "status"}]


def test_whisper_unload_froze_the_whole_daemon_on_windows(monkeypatch):
    """На Windows деструктор CTranslate2 виснет с GIL: через 15 минут тишины демон вставал целиком."""
    from justday.stt import STT
    monkeypatch.setattr(config, "WINDOWS", True)
    stt = STT({"language": "ru", "model": "x"})
    stt._model = object()
    assert stt.unload() is False and stt._model is not None


def test_a_hung_daemon_showed_a_python_traceback(monkeypatch):
    """`justday status` против зависшего демона печатал трассировку вместо понятной фразы."""
    from justday import cli
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    monkeypatch.setattr(config, "control_socket", lambda t: socket.create_connection(srv.getsockname(), timeout=0.2))
    r = cli.control("status")
    srv.close()
    assert r["ok"] is False and "завис" in r["error"]


def test_mute_voice_got_a_green_tick(monkeypatch):
    """В английской Windows без русского голоса doctor писал «✔ tts 0.0s audio», а Джарвис молчал."""
    import numpy as np
    import pytest

    from justday import cli, tts

    monkeypatch.setattr(tts.TTS, "synth", lambda self, text: np.zeros(0, dtype=np.int16))
    monkeypatch.setattr(cli.config, "load", lambda: {"tts": {"engine": "silero", "sample_rate": 48000, "speaker": "x"},
                                                      "audio": {"output": ""}})
    with pytest.raises(RuntimeError, match="молчит"):
        cli.t_tts()


def test_tools_widgets_answered_no_such_panel():
    """`justday tools widgets` предлагался в --help, а демон отвечал «нет такой панели» (3 дек., ВМ)."""
    import ast
    import re
    from pathlib import Path

    from justday import cli, commands
    src = Path(cli.__file__).read_text(encoding="utf-8")
    choices = ast.literal_eval(re.search(r'"which", nargs="\?", default="apps", choices=(\[.*?\])', src).group(1))
    me = SimpleNamespace(publish=lambda **kw: None)
    for which in choices:
        got = asyncio.run(commands.CommandsMixin._cmd_panel(me, {"which": which}, None))
        assert got["ok"], (which, got)
