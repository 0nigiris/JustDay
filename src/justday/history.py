"""История разговоров: что человек сказал, что ответили и когда.

Сказанное и без того пишется в журнал событий, но человеку журнал не виден: он наговорил длинную
задачу и не нашёл её нигде. Здесь тот же журнал читается как переписка, с поиском по словам.

Чего здесь нет нарочно: писем и паролей. Ответ, прочитанный вслух из письма, — это содержимое чужого
письма, а не наш разговор, поэтому реплики хода, где трогали почту, пропускаются целиком. Реплики,
где есть слово, похожее на ключ или пароль, тоже (`clipboard.looks_secret`).
"""
from __future__ import annotations

import re

from . import clipboard, events

MAIL = re.compile(r"mail|inbox|почт|письм", re.I)


def items(query: str = "", limit: int = 80) -> list[dict]:
    """Реплики от новых к старым: {ts, who: "you" | "jarvis", text}. `query` — слова через пробел, все."""
    words = query.lower().split()
    out: list[dict] = []
    mailish = False                      # в этом ходе трогали почту: его ответы — чужие письма
    for ev in events.read():
        kind = ev.get("kind")
        if kind == "heard":
            mailish = False
        elif kind == "tool" and MAIL.search(f"{ev.get('name', '')} {ev.get('desc', '')} {ev.get('input', '')}"):
            mailish = True
        if kind not in ("heard", "say") or (mailish and kind == "say"):
            continue
        text = str(ev.get("text") or "").strip()
        if not text or clipboard.looks_secret(text) or any(_secret_word(w) for w in text.split()) or any(w not in text.lower() for w in words):
            continue
        out.append({"ts": ev.get("ts", ""), "who": "you" if kind == "heard" else "jarvis", "text": text, "src": ev.get("source", "")})
    return out[::-1][:limit]


def _secret_word(w: str) -> bool:
    """Слово из речи похоже на ключ. Мерка буфера тут слишком строга: «Запомнил.» и «вечером.» —
    восемь знаков двух родов, и `justday said` молча терял почти все ответы. В речи пароль — это
    цифры среди букв или смесь трёх родов знаков, без знаков препинания по краям."""
    w = w.strip(".,!?;:«»\"'()—…")
    return clipboard.looks_secret(w) and (clipboard._classes(w) >= 3 or any(c.isdigit() for c in w))


REMOTE = ("telegram", "phone")
_seen: dict[str, float] = {}


def elsewhere(here: str, hours: float = 3, n: int = 6) -> str:
    """Последние реплики из других мест разговора — заметкой к ходу.

    Голос и Telegram — два разных разговора мозга: написал с телефона «напомни про это дома», а дома
    Джарвис не знал, о чём речь (30 дек., «один Джарвис везде»). Свежий хвост другого места
    подкладывается к ходу, и разговор продолжается, где бы он ни шёл."""
    import time

    from . import chats

    since = time.time() - hours * 3600
    lines: list[tuple[float, str]] = []
    if here in REMOTE:                   # пишет издалека — подложить, что было голосом
        for r in items(limit=40):
            ts = _epoch(r["ts"])
            if ts >= since and r["src"] not in REMOTE:
                lines.append((ts, f"{'он' if r['who'] == 'you' else 'ты'}: {r['text'][:300]}"))
    state = events.load_state()
    for src in REMOTE:
        cid = state.get(f"chat_{src}")
        if src == here or not cid or not chats.exists(cid):
            continue
        for m in chats.messages(cid)[-n:]:
            if m.get("ts", 0) >= since and m.get("text"):
                lines.append((m["ts"], f"{'он' if m['role'] == 'user' else 'ты'} ({src}): {str(m['text'])[:300]}"))
    # Уже подложенное не повторять: разговор мозга помнит его сам, а каждый ход платит за каждую строку.
    lines = [x for x in lines if x[0] > _seen.get(here, 0)]
    if not lines:
        return ""
    _seen[here] = max(ts for ts, _ in lines)
    body = "\n".join(t for _, t in sorted(lines)[-n:])
    return f"(Недавно в другом месте разговора — тот же ты, продолжай с учётом этого:\n{body})"


def _epoch(ts: str) -> float:
    import datetime as dt

    try:
        return dt.datetime.fromisoformat(ts).timestamp()
    except ValueError:
        return 0.0
