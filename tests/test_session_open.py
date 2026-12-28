"""Щелчок по работе в «истории» ничего не делал: сессия шла в tmux без окна, и открыть было нечего."""
import subprocess

from justday import sessions


def test_background_work_in_tmux_is_found_by_its_pid(tmp_path, monkeypatch):
    """Работа `claude-session@V1` живёт в tmux на своём сокете: щелчок должен найти, куда подключиться."""
    (tmp_path / "tmux-1000").mkdir()
    (tmp_path / "tmux-1000" / "default").touch()
    (tmp_path / "tmux-1000" / "claude-V1").touch()
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    monkeypatch.setattr(sessions.os, "getuid", lambda: 1000)
    monkeypatch.setattr(sessions, "_parent", lambda pid: 0)
    panes = {"default": "500 other\n", "claude-V1": "1571 V1\n"}

    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, panes[cmd[2]], "")

    monkeypatch.setattr(sessions.subprocess, "run", run)
    assert sessions.tmux_of(1571) == ("claude-V1", "V1")
    assert sessions.tmux_of(42) == ("", "")
