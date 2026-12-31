"""Джарвис звонит ему сам: сначала через приложение, потом по сотовому.

Его порядок (31.12): звонок в приложении; не ответил — через 5 минут ещё раз в приложении; снова
не ответил — сотовый через Telnyx. Если Джарвис считает, что услышать надо обязательно («похуй,
что в душе»), после первого неотвеченного звонка в приложении — сразу сотовый.

Почему приложение первым: бесплатно и звук нормальный. Почему сотовый вообще остаётся: Samsung
убивает фоновые приложения, а без интернета и Tailscale приложение звонка просто не получит.
Поэтому если телефон давно не спрашивал «есть ли звонок» — приложение не ждём, звоним сразу.

Сбросил — значит увидел и решил сам: дальше не дозваниваемся, даже по сотовому. Звонок, который
нельзя сбросить, он отключит целиком.

Состояние живёт в памяти демона: звонок, переживший перезапуск, уже никому не нужен.
"""

from __future__ import annotations

import threading
import time
import uuid

RING_S = 30          # сколько звонит в приложении, прежде чем считать «не ответил»
RETRY_S = 5 * 60     # пауза перед вторым звонком в приложении
ONLINE_S = 120       # телефон спрашивал не позже — значит, приложение звонок получит

_lock = threading.Lock()
_cur: dict | None = None
_seen = 0.0


def poll() -> dict:
    """Телефон спрашивает, не звонят ли ему. Заодно отмечаем, что он на связи."""
    global _seen
    with _lock:
        _seen = time.time()
        if _cur and _cur["state"] == "ringing":
            return {"ok": True, "ring": {"id": _cur["id"], "text": _cur["text"]}}
    return {"ok": True, "ring": None}


def reply(ring_id: str, state: str) -> dict:
    """«Ответить» или «Сбросить» с телефона. Опоздавший ответ на старый звонок ничего не меняет."""
    if state not in ("answered", "declined"):
        return {"ok": False, "error": f"непонятный ответ: {state}"}
    with _lock:
        if not _cur or _cur["id"] != ring_id or _cur["state"] != "ringing":
            return {"ok": False, "error": "этот звонок уже закончился"}
        _cur["state"] = state
        return {"ok": True, "text": _cur["text"]}


def online() -> bool:
    return time.time() - _seen < ONLINE_S


def _ring_app(text: str, ring_s: float) -> str:
    """Один звонок в приложении. Возвращает answered / declined / missed."""
    global _cur
    with _lock:
        _cur = {"id": uuid.uuid4().hex[:12], "text": text, "state": "ringing"}
        me = _cur
    deadline = time.monotonic() + ring_s
    while time.monotonic() < deadline and me["state"] == "ringing":
        time.sleep(0.5)
    with _lock:
        if me["state"] == "ringing":
            me["state"] = "missed"
        return me["state"]


def call_him(text: str, must_hear: bool = False, *, ring_s: float = RING_S, retry_s: float = RETRY_S,
             cellular=None) -> dict:
    """Дозвониться по его правилам. Долгое (до ~6 минут): звать из потока, не из цикла событий.

    `cellular(text)` — звонок по сотовому; по умолчанию Telnyx. Подменяется в тестах.
    """
    text = str(text or "").strip()
    if not text:
        return {"ok": False, "error": "нечего сказать"}
    if cellular is None:
        from . import config, telnyx

        def cellular(t: str) -> dict:
            to = ((config.load().get("phone") or {}).get("telnyx") or {}).get("to") or ""
            if not to:
                return {"ok": False, "error": "не знаю его номер: justday config set phone.telnyx.to +34…"}
            return telnyx.call(to, t)

    tries = []
    for attempt in (1, 2):
        if not online():
            tries.append("приложение не на связи")
            break
        got = _ring_app(text, ring_s)
        tries.append(f"приложение: {got}")
        if got == "answered":
            return {"ok": True, "how": "app", "tries": tries}
        if got == "declined":
            return {"ok": True, "how": "declined", "tries": tries}
        if must_hear or attempt == 2:
            break
        time.sleep(retry_s)
    got = cellular(text)
    tries.append(f"сотовый: {'ответил' if got.get('answered') else got.get('error') or 'не ответил'}")
    return {"ok": bool(got.get("ok")), "how": "cellular", "tries": tries}
