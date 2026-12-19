"""Боковые кнопки мыши управляют музыкой JustDay (его просьба 19.12).

Передняя (G5): нажал — громче на 5 %, дважды — следующий трек, держишь — громкость растёт.
Задняя (G4) — то же в обратную сторону. Обе сразу — пауза или продолжить.

Сочетаниями KDE это не сделать: они сообщают только «нажато», а здесь важно, сколько держат и что
зажато вместе. Поэтому нажатия читаются прямо с мыши, а обычные «назад» и «вперёд» на это время
глушит сам KWin — иначе каждое «тише» ещё и листало бы страницу в браузере."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import struct
import subprocess
from collections.abc import Callable
from ctypes import addressof, create_string_buffer
from pathlib import Path

log = logging.getLogger("justday.mousekeys")

BACK, FORWARD = 0x113, 0x114   # BTN_SIDE, BTN_EXTRA
DOUBLE_S = 0.3    # столько ждём второго нажатия, прежде чем счесть первое одиночным
HOLD_S = 0.35
RAMP_S = 0.1
STEP, RAMP_STEP = 5, 2

_EVENT = struct.Struct("llHHi")
_EVIOCSMASK = 0x40104593
_REBINDS = ("--file", "kcminputrc", "--group", "ButtonRebinds", "--group", "Mouse", "--key")
_KWIN_NAMES = ("ExtraButton1", "ExtraButton2")


class Gestures:
    """Нажатия → действия: volume ±N, next, prev, toggle. `later(секунды, функция)` — как loop.call_later."""

    def __init__(self, later: Callable, act: Callable[[str, int], None]) -> None:
        self._later, self._act = later, act
        self._timer = None
        self._down: set[int] = set()
        self._first = 0       # кнопка, которую отпустили и, может быть, нажмут второй раз
        self._done = False    # нажатие уже сработало: ждём, пока отпустят всё

    def _wait(self, seconds: float = 0, fn: Callable | None = None) -> None:
        if self._timer:
            self._timer.cancel()
        self._timer = self._later(seconds, fn) if fn else None

    def _volume(self, button: int, step: int) -> None:
        self._act("volume", step if button == FORWARD else -step)

    def press(self, button: int) -> None:
        self._down.add(button)
        if self._done:
            return
        first, self._first = self._first, 0
        if len(self._down) > 1:
            self._done = True
            self._wait()
            self._act("toggle", 0)
        elif first == button:
            self._done = True
            self._wait()
            self._act("next" if button == FORWARD else "prev", 0)
        else:
            if first:   # быстро нажал другую: первая была одиночной
                self._volume(first, STEP)
            self._wait(HOLD_S, lambda: self._hold(button))

    def _hold(self, button: int) -> None:
        self._done = True
        self._volume(button, RAMP_STEP)
        self._wait(RAMP_S, lambda: self._hold(button))

    def release(self, button: int) -> None:
        if button not in self._down:
            return
        self._down.discard(button)
        if self._done:
            self._wait()
            self._done = bool(self._down)
            return
        self._first = button
        self._wait(DOUBLE_S, self._single)

    def _single(self) -> None:
        button, self._first = self._first, 0
        self._volume(button, STEP)

    def reset(self) -> None:
        """Мышь выдернули с зажатой кнопкой: отпускания не будет, а громкость не должна расти вечно."""
        self._wait()
        self._down.clear()
        self._first, self._done = 0, False


def _has_side_buttons(event: str) -> bool:
    try:
        words = Path(f"/sys/class/input/{event}/device/capabilities/key").read_text().split()
    except OSError:
        return False
    bits = 0
    for w in words:
        bits = bits << 64 | int(w, 16)
    # 0x110 — левая кнопка: без неё это не мышь, а планшет или клавиатура
    return all(bits >> code & 1 for code in (0x110, BACK, FORWARD))


def _only_side_buttons(fd: int) -> None:
    """Ядро само отсеет движение: иначе демон просыпался бы тысячу раз в секунду, пока водят мышью."""
    import fcntl   # здесь, а не сверху: на Windows его нет, а модуль импортирует весь демон

    for kind, size, codes in ((0, 8, (0, 1)), (1, 96, (BACK, FORWARD))):   # виды событий, затем кнопки
        buf = create_string_buffer(sum(1 << c for c in codes).to_bytes(size, "little"), size)
        fcntl.ioctl(fd, _EVIOCSMASK, struct.pack("IIQ", kind, size, addressof(buf)))


class SideButtons:
    """Мыши с боковыми кнопками. `scan()` зовут время от времени: мышь могли воткнуть позже."""

    def __init__(self, gestures: Gestures) -> None:
        self.gestures = gestures
        self._fds: dict[str, int] = {}
        self._seen: set[str] = set()
        self._muted = False

    def scan(self) -> None:
        now = {p.name for p in Path("/dev/input").glob("event*")}
        for name in now - self._seen:
            if not _has_side_buttons(name):
                continue
            try:
                fd = os.open(f"/dev/input/{name}", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as e:
                log.warning("боковые кнопки: %s не читается (%s), нужна группа input", name, e.strerror)
                continue
            try:
                _only_side_buttons(fd)
            except OSError as e:
                log.warning("боковые кнопки: %s", e)
                os.close(fd)
                continue
            self._fds[name] = fd
            asyncio.get_running_loop().add_reader(fd, self._read, name, fd)
        self._seen = now

    def _read(self, name: str, fd: int) -> None:
        try:
            data = os.read(fd, _EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:   # мышь выдернули
            self._drop(name)
            return
        for _, _, kind, code, value in _EVENT.iter_unpack(data):
            if kind == 1 and code in (BACK, FORWARD) and value in (0, 1):
                (self.gestures.press if value else self.gestures.release)(code)

    def _drop(self, name: str) -> None:
        fd = self._fds.pop(name)
        asyncio.get_running_loop().remove_reader(fd)
        os.close(fd)
        self._seen.discard(name)
        self.gestures.reset()

    def close(self) -> None:
        for name in list(self._fds):
            self._drop(name)
        self._seen.clear()

    def mute(self) -> None:
        """Обычные «назад» и «вперёд» молчат, только пока нажатия действительно читаем мы."""
        want = bool(self._fds)
        if want != self._muted:
            self._muted = want
            _rebind(want)

    def stop(self) -> None:
        self.close()
        self.mute()


def _rebind(off: bool) -> None:
    read, write = shutil.which("kreadconfig6"), shutil.which("kwriteconfig6")
    if not read or not write:
        return
    for name in _KWIN_NAMES:
        now = subprocess.run([read, *_REBINDS, name], capture_output=True, text=True, timeout=5).stdout.strip()
        if now not in ("", "Disabled"):   # человек сам что-то назначил в настройках KDE — не наше дело
            continue
        if off and not now:
            subprocess.run([write, *_REBINDS, name, "--notify", "Disabled"], timeout=5, check=False)
        elif not off and now:
            subprocess.run([write, *_REBINDS, name, "--notify", "--delete"], timeout=5, check=False)
