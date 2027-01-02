"""JustDay на этой машине — то же, что делает остров, только с телефона.

Ассистент уже слушает свой сокет в ``$XDG_RUNTIME_DIR/justday.sock`` и понимает там
однострочный JSON. Агент просто говорит с ним на том же языке: ничего не запускает,
ничего не хранит и ничего не умеет сверх того, что умеет сам JustDay.

Сокет принадлежит тому же пользователю и виден только ему — наружу он не смотрит
никогда. Всё, что уходит в сеть, проходит обычный путь агента: токен, затем контроллер.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from remo32_core.errors import ActionInvalidError, DeviceTimeoutError, DeviceUnreachableError
from remo32_core.log import get_logger

log = get_logger("agent.justday")

DEFAULT_TIMEOUT = 15.0
# «Скажи Джарвису» — это целый ход модели: он бывает и минуту.
ASK_TIMEOUT = 180.0


def socket_path() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(os.environ.get("JUSTDAY_SOCKET", f"{runtime}/justday.sock"))


def available() -> bool:
    """Есть ли на этой машине живой JustDay. Проверка дешёвая: существование сокета."""
    path = socket_path()
    return path.exists() and path.is_socket()


async def call(command: str, *, timeout: float = DEFAULT_TIMEOUT, **payload: Any) -> dict[str, Any]:
    """Одна команда ассистенту. Ответ — его же JSON, как его видит остров."""
    path = socket_path()
    if not available():
        raise DeviceUnreachableError("JustDay на этой машине не запущен")
    request = json.dumps({"cmd": command, **payload}, ensure_ascii=False) + "\n"
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(str(path)), timeout=5.0
        )
    except (OSError, TimeoutError) as exc:
        raise DeviceUnreachableError(f"JustDay не отвечает: {exc}") from exc
    try:
        writer.write(request.encode())
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=timeout)
    except TimeoutError as exc:
        raise DeviceTimeoutError(f"JustDay думает дольше {timeout:.0f} с") from exc
    except OSError as exc:
        raise DeviceUnreachableError(f"связь с JustDay оборвалась: {exc}") from exc
    finally:
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()
    if not line:
        raise DeviceUnreachableError("JustDay закрыл соединение молча")
    try:
        answer: dict[str, Any] = json.loads(line)
    except ValueError as exc:
        raise DeviceUnreachableError("JustDay ответил не JSON") from exc
    return answer


async def status() -> dict[str, Any]:
    """Чем занят ассистент, что играет, что стоит в таймерах."""
    state = await call("status")
    player = await call("media", action="status")
    reminders = await call("reminders")
    return {
        "available": True,
        "state": state.get("state", ""),
        "brain_busy": bool(state.get("brain_busy")),
        "silent": state.get("silent", ""),
        "model": state.get("model", ""),
        "wakeword": bool(state.get("wakeword")),
        # Громкость голоса ассистента — не системная и не музыкальная: её
        # и настраивают чаще всего, поэтому она едет вместе с состоянием.
        "volume": state.get("volume"),
        # Сценарии приходят вместе со статусом: пульт делает из них кнопки,
        # а список задаётся на компьютере — телефон его не придумывает.
        "scenes": state.get("scenes") or [],
        "player": player.get("music") or player.get("player") or {},
        # Видео телефон раньше не видел вовсе: шло кино — плеер писал «ничего не играет»,
        # хотя пауза с той же кнопки работала. Остров показывает и то, и другое; теперь и пульт.
        "video": player.get("island_video") or player.get("window") or {},
        "reminders": reminders.get("reminders") or [],
    }


async def ask(text: str, *, silent: bool = False) -> dict[str, Any]:
    """Просьба — та же, что голосом. Ответ приходит текстом и звучит на компьютере."""
    return await call("ask", text=text, silent=silent, timeout=ASK_TIMEOUT)


async def say(text: str) -> dict[str, Any]:
    """Сказать голосом на компьютере — например, позвать кого-то в комнате."""
    return await call("say", text=text, timeout=60.0)


async def player(action: str, value: Any = None) -> dict[str, Any]:
    return await call("media", action=action, value=value)


async def voice_volume(value: int) -> dict[str, Any]:
    """Громкость самого ассистента (голос и сигналы), 0–100."""
    return await call("volume", value=max(0, min(100, int(value))))


async def dictate(
    audio: bytes, suffix: str = ".webm", *, to_inbox: bool = False, created: float = 0.0
) -> dict[str, Any]:
    """Надиктованное с телефона. Звук ложится во временный файл и распознаётся ассистентом —
    той же моделью, что слушает микрофон на столе. Файл удаляется сразу после ответа:
    записи голоса не накапливаются нигде.

    Распознавание может занять несколько секунд, поэтому ждём столько же, сколько и просьбу.

    `to_inbox` — запись, наговоренная без связи: её не выполняют сразу, а кладут в список
    сообщений. Час спустя «поставь таймер на десять минут» значит уже не то, что значило."""
    # mkstemp, а не NamedTemporaryFile: файл должен пережить запись и дожить до конца
    # распознавания, а закрыть его нужно раньше — читает его другой процесс. Права 0600
    # ставит сам mkstemp, так что чужой пользователь запись не прочтёт.
    fd, path = tempfile.mkstemp(prefix="justday-dictate-", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(audio)
        return await call(
            "dictate", path=path, inbox=to_inbox, created=created, timeout=ASK_TIMEOUT
        )
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)


# Обложки ассистент складывает к себе в кэш, музыку — в свою папку. Больше
# ниоткуда картинку не отдаём: путь приходит от ассистента, но проверяет его
# агент — телефон в этот момент просит просто «дай обложку», без путей.
ART_DIRS = ("/.cache/justday/", "/Music/")
ART_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def _art_file(path: str) -> tuple[bytes, str]:
    real = Path(path).resolve()
    kind = ART_TYPES.get(real.suffix.lower())
    if not kind or not any(part in str(real) for part in ART_DIRS) or not real.is_file():
        raise ActionInvalidError("обложки нет")
    if real.stat().st_size > 8 * 1024 * 1024:
        raise ActionInvalidError("обложка слишком большая")
    return real.read_bytes(), kind


async def artwork() -> tuple[bytes, str]:
    """Обложка играющего трека — файлом, как он лежит на компьютере."""
    state = await call("media", action="status")
    path = str((state.get("music") or {}).get("thumb") or "")
    if not path:
        raise ActionInvalidError("сейчас ничего не играет")
    return await asyncio.to_thread(_art_file, path)


async def inbox_add(text: str, created: float = 0.0) -> dict[str, Any]:
    """Сообщение, оставленное на телефоне. Компьютер мог быть выключен — ассистент
    прочитает его, когда проснётся, и сам решит, что с ним делать."""
    return await call("inbox_add", text=text, source="phone", created=created)


async def inbox_photo(
    image: bytes, suffix: str = ".jpg", created: float = 0.0
) -> dict[str, Any]:
    """Фото-доказательство с телефона. Файл живёт ровно столько, сколько идёт вызов:
    демон сам делает копию в своём состоянии, поэтому здесь его удаляем."""
    fd, path = tempfile.mkstemp(prefix="justday-photo-", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(image)
        return await call("inbox_photo", path=path, created=created)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)


async def ring(action: str, ring_id: str = "") -> dict[str, Any]:
    """Звонок Джарвиса: телефон спрашивает («poll») и отвечает («answered»/«declined»)."""
    return await call("ring", action=action, id=ring_id)


async def inbox_list(limit: int = 20) -> dict[str, Any]:
    return await call("inbox_list", limit=limit)


async def scene(scene_id: str) -> dict[str, Any]:
    """Сценарий: «я сел работать» — окна, музыка, тишина одной кнопкой."""
    return await call("scene_run", id=scene_id, timeout=60.0)


async def work() -> dict[str, Any]:
    """Ход ночной работы: идёт ли, хвост журнала, что ждёт человека. Только чтение."""
    return await call("work")


async def work_next(text: str) -> dict[str, Any]:
    """Задача на следующий круг ночи. Только текст — ночь читает его как просьбу человека."""
    return await call("work_next", text=text)


async def work_drop(task_id: str) -> dict[str, Any]:
    """Снять задачу с очереди ночи, пока та её не взяла. Имя проверяет демон."""
    return await call("work_drop", id=task_id)


async def day(action: str = "now", what: str = "", minutes: int = 0) -> dict[str, Any]:
    """Распорядок дня: очередь дел, которая сдвигается от вставок."""
    return await call("day", action=action, what=what, minutes=minutes)


async def plans(only_open: bool = True) -> dict[str, Any]:
    """Планы из хранилища Obsidian."""
    return await call("plan_list", open=only_open)


async def plan_add(text: str, note: str = "") -> dict[str, Any]:
    return await call("plan_add", text=text, note=note)


async def plan_done(which: str) -> dict[str, Any]:
    return await call("plan_done", which=which)


async def session(action: str) -> dict[str, Any]:
    """«Я ушёл» / «я вернулся»: закрыть открытые программы и вернуть их обратно."""
    return await call("session", action=action, timeout=60.0)
