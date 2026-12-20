"""Модули JustDay, которые можно перезапустить по одному, и обновление без терминала.

Беда. Любая правка кончалась `systemctl restart justday justday-ui`: на несколько секунд пропадал
док, а он должен быть всегда. Перезапускать надо ровно то, что сломалось: голос — голос, демон —
демон. Остров по умолчанию не перезапускается совсем: Quickshell сам перечитывает QML, когда файл
меняется, поэтому «перерисовать остров» — это `touch`, а не смерть процесса.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import config

# id → (название, юнит или None, можно ли тронуть, не уронив док)
MODULES: dict[str, tuple[str, str | None]] = {
    "daemon": ("Мозг и команды", "justday.service"),
    "island": ("Остров, док и лоток (перерисовать)", None),
    "ui": ("Остров целиком (заново, с новым размером)", "justday-ui.service"),
    "voice": ("Распознавание речи", "justday-voice.service"),
    "tts": ("Голос нейросети", "justday-chatterbox.service"),
    "ollama": ("Местная модель", "justday-ollama.service"),
}
UPDATE_UNIT = "justday-update"
START_UNITS = ("justday.service", "justday-ui.service")   # голос и модель демон поднимает сам


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=30)


def _installed(unit: str) -> bool:
    return (Path.home() / ".config/systemd/user" / unit).exists()


def listing() -> list[dict]:
    if config.WINDOWS:  # служб нет: есть только демон и островок, оба — JustDay.exe
        return [{"id": m, "title": MODULES[m][0], "state": "active", "active": True} for m in ("daemon", "ui")]
    out = []
    for mid, (title, unit) in MODULES.items():
        if unit and not _installed(unit):
            continue
        state = _systemctl("is-active", unit).stdout.strip() if unit else "active"
        out.append({"id": mid, "title": title, "state": state, "active": state == "active"})
    return out


def restart(mid: str) -> dict:
    """Перезапустить один модуль. Остров только перерисовывается: док остаётся на экране."""
    if mid not in MODULES:
        return {"ok": False, "error": f"нет такого модуля: {mid}"}
    if config.WINDOWS:
        return _restart_on_windows(mid)
    unit = MODULES[mid][1]
    if unit is None:
        shell = config.REPO_DIR / "island" / "shell.qml"
        try:
            os.utime(shell)   # Quickshell следит за файлами и перечитывает сам
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "how": "reload"}
    done = _systemctl("restart", unit)
    return {"ok": done.returncode == 0, "how": "restart", "error": done.stderr.strip()[:200]}


def quit_all() -> None:
    """Закрыть JustDay совсем: остров, демон, голос, местную модель. «Не скрыть, а как будто завершил задачу» (20.12).

    Автозапуск не трогаем: при следующем входе JustDay поднимется, как обычно."""
    if config.WINDOWS:
        from . import winwindows

        # Одной командой и остров, и демона: порознь островок успевал бы поднять его снова. /T нельзя — мы сами потомок островка.
        subprocess.run(["taskkill", "/F", "/IM", "JustDay.exe", "/FI", f"PID ne {os.getpid()}"], capture_output=True, timeout=30)
        winwindows.taskbar(False)   # убитый островок панель задач уже не вернёт
        return
    # Ярлык, чтобы было чем вернуться: доку и меню JustDay после этого взяться неоткуда.
    entry = Path.home() / ".local/share/applications/net.local.justday-start.desktop"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text("[Desktop Entry]\nType=Application\nName=JustDay\nComment=Запустить JustDay\nIcon=justday\n"
                     f"Exec=systemctl --user start {' '.join(START_UNITS)}\nCategories=Utility;\n", encoding="utf-8")
    # --no-block: нас самих остановят вместе с островом, из которого нажали кнопку.
    _systemctl("stop", "--no-block", "justday*.service", "justday*.socket")


def restart_daemon() -> None:
    """Перезапуск демона снаружи — из командной строки и мастера настройки."""
    if not config.WINDOWS:
        _systemctl("restart", "justday.service")
        return
    from . import cli

    cli.control("module_restart", id="daemon")  # systemctl нет: мастер и части падали после сделанной работы


def _restart_on_windows(mid: str) -> dict:
    """Зовётся внутри демона. Его самого поднимает островок (host._wake_jarvis), островок — мы."""
    if mid == "daemon":
        os._exit(0)
    try:
        pid = int((config.STATE_DIR / "island.lock").read_text(encoding="utf-8").splitlines()[0])
    except (OSError, ValueError, IndexError):
        pid = 0
    if pid:
        subprocess.run(["taskkill", "/F", "/PID", str(pid), "/FI", "IMAGENAME eq JustDay.exe"], capture_output=True, timeout=15)
    # Через проводник: островок-потомок демона сошёл бы за нейросеть, и ему запретили бы настройки (spawned_by_ai_win).
    subprocess.Popen(["explorer.exe", sys.executable])
    return {"ok": True, "how": "restart"}


def _why(log: Path) -> str:
    """Причина провала — последняя непустая строка журнала, для уведомления (П23). Раньше там стояло
    «Не удалось: justday update», и человек не знал, сеть это, его правки или сломанная зависимость."""
    return f"$(grep -v '^[[:space:]]*$' '{log}' | tail -n1 | cut -c1-200 | tr -d '\"$`\\\\') (журнал: {log})"


def update_in_background(back: bool = False) -> dict:
    """`justday update` отдельной службой systemd: она переживает рестарт демона, который сама и вызывает,
    и ничего не открывает на экране. Остров не перезапускается (`JUSTDAY_KEEP_UI`), QML подхватится сам.
    По окончании приходит обычное уведомление."""
    if config.WINDOWS and not back:
        return _exe_update()
    cli = shutil.which("justday")
    if not cli or not shutil.which("systemd-run"):
        return {"ok": False, "error": "нет justday или systemd-run"}
    if _systemctl("is-active", f"{UPDATE_UNIT}.service").stdout.strip() == "active":
        return {"ok": True, "already": True}
    log = config.STATE_DIR / "update.log"
    done_text = "Прошлая версия возвращена" if back else "Обновление готово"
    notify = ("notify-send -a JustDay -i software-update-available JustDay "
              f"\"$( [ $rc = 0 ] && echo '{done_text}' || echo \"Не удалось: {_why(log)}\" )\"")
    script = f'{cli} update{" --back" if back else ""} >"{log}" 2>&1; rc=$?; {notify}'
    done = subprocess.run(
        ["systemd-run", "--user", "--collect", f"--unit={UPDATE_UNIT}", "--setenv=JUSTDAY_KEEP_UI=1",
         "--description=JustDay: обновление", "bash", "-c", script],
        capture_output=True, text=True, timeout=15)
    return {"ok": done.returncode == 0, "error": done.stderr.strip()[:200]}


def _exe_update(wait: bool = False) -> dict:
    """Windows: скачать установщик последнего релиза и поставить его поверх. Установщик сам закрывает
    JustDay (CloseApplications=force), поэтому ждёт и перезапускает его отдельный PowerShell, а не мы."""
    import tempfile
    import threading
    from urllib.request import urlretrieve

    from . import manage

    st = manage.exe_update_status()
    if not st.get("ok") or not st.get("url"):
        return {"ok": False, "error": st.get("error") or "новой версии нет"}

    def go() -> None:
        setup = os.path.join(tempfile.gettempdir(), "JustDay-Setup-update.exe")
        urlretrieve(st["url"], setup)
        # Пути — через окружение, а не в строке команды: в имени папки пользователя бывает кириллица и пробелы.
        ps = ("Start-Process -Wait $env:JD_SETUP -ArgumentList '/SILENT','/SUPPRESSMSGBOXES','/NORESTART';"
              "Start-Process $env:JD_EXE")
        subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                         env={**os.environ, "JD_SETUP": setup, "JD_EXE": sys.executable},
                         creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP

    if wait:  # из команды: поток-демон умер бы вместе с ней, не докачав
        go()
    else:
        threading.Thread(target=go, daemon=True, name="exe-update").start()
    return {"ok": True}


def parts_in_background(names: list[str], changed=lambda: None) -> dict:
    """Доставить необязательные части (речь, голос, CUDA) службой systemd: этап 2 установки идёт в фоне, пока
    человек уже пользуется островом. Имена проверяются по списку: в командную строку попадает только известное."""
    from . import parts

    bad = [n for n in names if n not in parts.PARTS]
    cli = shutil.which("justday")
    if bad or not names:
        return {"ok": False, "error": f"неизвестные части: {', '.join(bad) or 'не названы'}"}
    if config.WINDOWS:
        return _parts_on_windows(names, changed)
    if not cli or not shutil.which("systemd-run"):
        return {"ok": False, "error": "нет justday или systemd-run"}
    # Голос знакомство качает само, а студию человек выбирает позже, пока тот ещё идёт: раньше второй
    # запрос отвечал «уже идёт» и студия молча не ставилась. Теперь она ждёт своей очереди.
    unit, wait = "justday-parts", ""
    if _systemctl("is-active", "justday-parts.service").stdout.strip() == "active":
        unit, wait = "justday-parts-next", "while systemctl --user -q is-active justday-parts; do sleep 10; done; "
        if _systemctl("is-active", f"{unit}.service").stdout.strip() == "active":
            return {"ok": True, "already": True}
    log = config.STATE_DIR / ("parts.log" if not wait else "parts-next.log")
    notify = ("notify-send -a JustDay JustDay "
              f"\"$( [ $rc = 0 ] && echo 'Части установлены' || echo \"Часть не поставилась: {_why(log)}\" )\"")
    script = f'{wait}{cli} parts add {" ".join(names)} >"{log}" 2>&1; rc=$?; {notify}'
    done = subprocess.run(["systemd-run", "--user", "--collect", f"--unit={unit}",
                           "--description=JustDay: доставка частей", "bash", "-c", script],
                          capture_output=True, text=True, timeout=15)
    return {"ok": done.returncode == 0, "error": done.stderr.strip()[:200]}


_win_parts: dict = {}


def parts_state() -> dict:
    """Что с частями Windows: {"music": {"done": true}, "studio": {"error": …}}. На Linux пусто."""
    from . import parts

    if not config.WINDOWS:
        return {}
    got = {n: _win_parts.get(n) or {"done": parts.have(n)} for n in parts.PARTS}
    # Без NVIDIA знакомство всё равно предлагало «Студию на видеокарте»: человек ждал 25 ГБ, а получал отказ.
    if "studio" in got and "studio" not in _win_parts and not got["studio"]["done"] and not parts.gpu():
        got["studio"] = {"nogpu": True}
    return got


def _parts_on_windows(names: list[str], changed=lambda: None) -> dict:
    """Windows: systemd нет, качаем потоком внутри демона. Оборвётся с демоном — при следующем запросе
    файл докачается с того же места (winparts._get)."""
    import threading

    from . import winparts

    names = [n for n in names if n in winparts.INSTALL and not _win_parts.get(n, {}).get("running")]
    if not names:
        return {"ok": True, "already": True}
    log = config.STATE_DIR / "parts.log"

    def run():
        for n in names:
            _win_parts[n] = {"running": True}
            changed()
            try:
                with open(log, "a", encoding="utf-8") as f:
                    winparts.INSTALL[n](lambda line: print(line, file=f, flush=True))
                _win_parts[n] = {"done": True}
            except Exception as e:  # причина уходит в журнал
                _win_parts[n] = {"error": str(e)[:200]}
                with open(log, "a", encoding="utf-8") as f:
                    print(f"{n}: {e}", file=f)
            changed()

    threading.Thread(target=run, daemon=True, name="parts").start()
    return {"ok": True}


def parts_stop() -> dict:
    """Остановить докачку частей. Знакомство начинает её само, не спросив (27 нояб.: «чтобы не ждать»),
    поэтому человеку нужен способ отказаться — гигабайт на мобильном интернете не всем по карману."""
    done = _systemctl("stop", "justday-parts.service")
    return {"ok": done.returncode == 0, "error": done.stderr.strip()[:200]}
