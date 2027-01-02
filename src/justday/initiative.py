"""Инициатива: Джарвис сам поглядывает за компьютером и говорит, что можно улучшить.

Раньше здесь была болтовня «от скуки»: местная модель раз в три часа выдавала «Добрый день! 😊», и
он за три дня ни разу этого не заметил («он мне ни разу ничего не сказал»). 2 января он попросил
другого: пусть смотрит за системой — диск забит, мусор, обновления давно не ставились, драйвер
видеокарты отвалился — и спрашивает, что с этим делать.

Шкала `initiative.level` 0…3 — как часто смотреть (раз в три часа, час, двадцать минут). Всё
найденное только называется и спрашивается: удалить, обновить, перезапустить — решает он, потому
что это необратимо или требует прав. Одна и та же находка повторяется не чаще раза в сутки, а если
всё в порядке — молчим: пустые реплики его злят.

Проверки — файлы и короткие команды, без модели: лимит подписки на присмотр не тратится.
"""
from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import time
from pathlib import Path

from . import events

EVERY = {1: 180, 2: 60, 3: 20}   # минут между взглядами для уровней 1…3
QUIET_HOURS = (23, 9)            # ночью ни слова: человек спит или только проснулся
REPEAT = 86400                   # одна и та же находка — не чаще раза в сутки
GB = 1 << 30


def due(level: int, quiet_minutes: float, now: dt.datetime) -> bool:
    """Пора ли взглянуть: уровень не ноль, с прошлого взгляда прошло достаточно, и сейчас не ночь."""
    every = EVERY.get(max(0, min(3, int(level or 0))))
    if not every or quiet_minutes < every:
        return False
    return QUIET_HOURS[1] <= now.hour < QUIET_HOURS[0]


def _size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path, onerror=lambda e: None):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def _run(*cmd: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None


def findings(home: Path | None = None) -> list[tuple[str, str]]:
    """Что на компьютере можно улучшить: [(ключ, фраза-вопрос)]. Блокирующий вызов: зовут из потока."""
    home = home or Path.home()
    out: list[tuple[str, str]] = []
    du = shutil.disk_usage(home)
    if (pct := du.used * 100 // du.total) >= 85:
        out.append(("disk", f"Диск заполнен на {pct}%, свободно {du.free // GB} ГБ. Посмотреть, что занимает место?"))
    if (trash := _size(home / ".local/share/Trash")) >= GB:
        out.append(("trash", f"В корзине {trash / GB:.1f} ГБ. Очистить её?"))
    if (dl := _size(home / "Downloads")) >= 10 * GB:
        out.append(("downloads", f"В «Загрузках» {dl // GB} ГБ. Разобрать, что оттуда ещё нужно?"))
    if (r := _run("rpm", "-qa", "--qf", "%{INSTALLTIME}\n")) and r.stdout.split():
        days = int((time.time() - max(map(int, r.stdout.split()))) // 86400)
        if days >= 14:
            out.append(("updates", f"Обновления не ставились {days} дней. Напомнить поставить?"))
    if shutil.which("nvidia-smi") and (r := _run("nvidia-smi", "-L")) is not None and r.returncode:
        out.append(("gpu", "Драйвер видеокарты не отвечает: nvidia-smi падает. Разобраться?"))
    for scope in ((), ("--user",)):
        r = _run("systemctl", *scope, "--failed", "--no-legend", "--plain")
        names = [ln.split()[0] for ln in (r.stdout if r else "").splitlines() if ln.split()]
        names = [n for n in names if "equibop" not in n]   # его Discord падает сам по себе, шум
        if names:
            out.append((f"failed{'-user' if scope else ''}",
                        f"Упала служба {', '.join(names[:3])}. Посмотреть, почему?"))
    return out


def remark(now: float | None = None) -> str:
    """Первая находка, о которой сегодня ещё не говорили; пусто — всё в порядке. Запоминает сказанное."""
    now = now or time.time()
    said = dict(events.load_state().get("initiative_said") or {})
    for key, text in findings():
        if key not in said or now - float(said[key]) >= REPEAT:
            said[key] = now
            events.save_state(initiative_said=said)
            return text
    return ""
