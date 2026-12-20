"""Закрыл приложение — а в доке оно осталось, и нажатие по нему ничего не делало (19 дек.)."""
import asyncio
import json
import shutil
import subprocess

import pytest

from justday import aio, desktop, dock, watchers

A, B = {"id": "a", "app": "kate"}, {"id": "b", "app": "dolphin"}


class Daemon(watchers.WatchersMixin):
    WINDOWS_QUIET = 0.02

    def __init__(self, windows: list) -> None:
        self._windows, self._windows_pending, self._windows_sent = windows, None, 1.0
        self._windows_debounce = self._windows_proc = None
        self._last_active_id = ""
        self.sent: list = []

    def publish(self, **kw) -> None:
        self.sent.append(kw["windows"])


def run(daemon: Daemon, monkeypatch, lines: list[list]) -> None:
    class Proc:
        async def wait(self) -> None:
            await asyncio.sleep(0.06)
            raise asyncio.CancelledError

        @property
        def stdout(self):
            async def read():
                for one in lines:
                    yield (desktop.WATCH_TAG + json.dumps(one) + "\n").encode()
            return read()

    async def spawn(*_a, **_k) -> Proc:
        return Proc()

    monkeypatch.setattr(desktop, "backend", lambda: "kwin")
    monkeypatch.setattr(desktop, "watch_start", lambda: True)
    monkeypatch.setattr(desktop, "window_icons", lambda *_a, **_k: True)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    assert aio.die_with_daemon
    asyncio.run(daemon._watch_windows())


def test_closing_the_last_window_empties_the_dock(monkeypatch) -> None:
    """KWin говорит «окон нет» один раз. Демон придерживал это на секунду и забывал."""
    daemon = Daemon([A])
    run(daemon, monkeypatch, [[]])
    assert daemon.sent == [[]]


def test_window_that_flashed_does_not_stay(monkeypatch) -> None:
    daemon = Daemon([])
    run(daemon, monkeypatch, [[A], [A, B], [A]])
    assert daemon.sent[-1] == [A] == daemon._windows


@pytest.mark.skipif(not shutil.which("node"), reason="нужен node")
def test_close_is_told_at_once_even_while_something_moves() -> None:
    """Сглаживание откладывалось каждым новым событием: пока рядом что-то двигалось, закрытое окно висело."""
    script = """
const sig = () => { const f = []; return { connect: g => f.push(g), fire: w => f.forEach(g => g(w)) } };
const win = id => ({ internalId: id, resourceClass: id, caption: id, pid: 1, normalWindow: true, skipTaskbar: false,
                     frameGeometry: { x: 0, y: 0, width: 9, height: 9 }, frameGeometryChanged: sig() });
const a = win("a"), b = win("b"), said = [];
let list = [a, b];
console.warn = s => said.push(s);
global.workspace = { windowList: () => list, activeWindow: null, windowAdded: sig(), windowRemoved: sig(), windowActivated: sig() };
global.QTimer = class { constructor() { this.timeout = sig() } start() {} stop() {} };
new Function(process.argv[1])();
b.frameGeometryChanged.fire();
workspace.windowRemoved.fire(a);      // KWin зовёт, когда окно ещё может быть в списке
console.log(JSON.stringify(said.map(s => JSON.parse(s.slice(s.indexOf("["))).map(w => w.id))));
"""
    out = subprocess.run(["node", "-e", script, desktop._WATCH_JS], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [["a", "b"], ["b"]]


@pytest.mark.skipif(not shutil.which("node"), reason="нужен node")
def test_screenshot_editor_is_in_the_dock_but_the_capture_overlay_is_not() -> None:
    script = """
const sig = () => ({ connect() {} });
const win = (id, w, h, more) => ({ internalId: id, resourceClass: "org.kde.spectacle", caption: id, pid: 1, normalWindow: true,
  frameGeometry: { x: 0, y: 0, width: w, height: h }, output: { name: "A", geometry: { x: 0, y: 0, width: 1920, height: 1080 } }, ...more });
const said = [];
console.warn = s => said.push(s);
global.workspace = { windowList: () => [win("editor", 914, 605), win("maximized", 1920, 1080, { maximizeMode: 3 }),
  win("overlay", 1920, 1080, { fullScreen: true }), win("appearing", 1920, 1080),
  win("game", 1920, 1080, { fullScreen: true, resourceClass: "game" })],
  activeWindow: null, windowAdded: sig(), windowRemoved: sig(), windowActivated: sig() };
new Function(process.argv[1])();
console.log(JSON.stringify(said.map(s => JSON.parse(s.slice(s.indexOf("["))).map(w => w.id))));
"""
    out = subprocess.run(["node", "-e", script, desktop._WATCH_JS], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [["editor", "maximized", "game"]]


def test_screenshot_editor_takes_a_dock_slot_but_the_overlay_does_not(monkeypatch) -> None:
    from justday import dock

    monkeypatch.setattr(dock, "catalog_cached", lambda: {"skip": list(dock.SKIP)})
    monkeypatch.setattr(dock, "_get_separate_instances", lambda: [])
    monkeypatch.setattr(desktop, "windows", lambda *_a, **_k: [
        {"id": "e", "app": "org.kde.spectacle", "full": False}, {"id": "o", "app": "org.kde.spectacle", "full": True}])
    assert [[w["id"] for w in slot["wins"]] for slot in dock.slot_apps() if slot["wins"]] == [["e"]]


def test_password_manager_is_marked_before_the_dock_sees_it(monkeypatch) -> None:
    """Живое превью островок берёт у KWin сам, мимо снимка с его проверкой: запрет едет вместе со списком окон."""
    daemon = Daemon([])
    run(daemon, monkeypatch, [[A, {"id": "k", "app": "org.keepassxc.KeePassXC"}]])
    assert [w.get("private", False) for w in daemon.sent[0]] == [False, True]


def test_dark_icon_theme_falls_back_to_its_full_base(tmp_path, monkeypatch):
    for n, inh in (("Mac-dark", "hicolor,breeze"), ("Mac", "hicolor,breeze"), ("breeze", "")):
        (tmp_path / n).mkdir()
        (tmp_path / n / "index.theme").write_text(f"[Icon Theme]\nInherits={inh}\n")
    monkeypatch.setattr(dock, "ICON_DIRS", (tmp_path,))
    assert dock._theme_chain("Mac-dark") == ["Mac-dark", "Mac", "breeze", "hicolor"]
