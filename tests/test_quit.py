"""«Чтобы можно было закрыть JustDay полностью, как будто завершил задачу через диспетчер» (20.12)."""
from pathlib import Path
from types import SimpleNamespace

from justday import config, modules


def test_quit_stops_everything_and_leaves_a_way_back(monkeypatch, tmp_path):
    """Вместе с JustDay исчезают док и меню: без ярлыка вернуть его можно было бы только из терминала."""
    calls = []
    monkeypatch.setattr(config, "WINDOWS", False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(modules, "_systemctl", lambda *a: calls.append(a))
    modules.quit_all()
    assert calls == [("stop", "--no-block", "justday*.service", "justday*.socket")]
    entry = tmp_path / ".local/share/applications/net.local.justday-start.desktop"
    assert "start justday.service justday-ui.service" in entry.read_text(encoding="utf-8")


def test_quit_on_windows_returns_the_taskbar_last(monkeypatch):
    """Живой островок прячет панель задач снова; убитый сам её не вернёт. Поэтому сначала он, потом панель."""
    import sys

    done = []
    monkeypatch.setattr(config, "WINDOWS", True)
    monkeypatch.setattr(modules.subprocess, "run", lambda cmd, **_: done.append(cmd[0]))
    fake = SimpleNamespace(taskbar=lambda hide: done.append(hide))
    monkeypatch.setitem(sys.modules, "justday.winwindows", fake)
    monkeypatch.setattr("justday.winwindows", fake, raising=False)
    modules.quit_all()
    assert done == ["taskkill", False]
