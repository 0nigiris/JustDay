"""Выбиралка эмодзи: поиск по-русски, недавние, вставка в то окно, где курсор.

Зачем своя. Системные выбиралки ищут по английским словам («cat», не «кот»), открываются отдельным
окном поверх всего и ничего не знают о том, что человек уже выбирал. Здесь набор лежит рядом —
``data/emoji.json``, собранный из Unicode и CLDR (см. ``scripts/make-emoji.py``), — поиск идёт по
русским названиям и словам, а порядок начинается с того, что берут чаще.

Почему в демоне, а не в островке. Поиск один и тот же нужен двоим: сетке на экране и ассистенту.
«Вставь эмодзи с котиком» и открытая руками сетка должны находить одно и то же, а для этого искать
должно одно место.

    justday emoji            # сетку показывает островок
    justday emoji кот        # первый подходящий — сразу в то окно, где курсор
    justday emoji --list кот # что нашлось, без вставки
"""
from __future__ import annotations

import functools
import json
import logging
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import config

log = logging.getLogger("justday.glyphs")

DATA = config.REPO_DIR / "data" / "emoji.json"
RECENT_FILE = config.STATE_DIR / "emoji-recent.json"
RECENT_MAX = 48
# Пока панель островка закрывается, клавиатура принадлежит ей, а не тому окну, куда человек
# печатал. Символ, набранный раньше времени, уходит в никуда: панель уже не слушает, а окно ещё не
# слушает. 0,12 с на это не хватало — композитор возвращает фокус заметно медленнее.
PASTE_DELAY = 0.28

_SET: dict | None = None


def _font_chars(font: Path) -> set[int]:
    """Символы, для которых в шрифте есть рисунок (таблица cmap, формат 12).

    Набор новее шрифта Windows: свежие эмодзи показывались в сетке пустыми дырами, а вставленные —
    квадратом. Пустой ответ (нет файла, другой формат) значит «не знаем» — тогда показываем всё."""
    out: set[int] = set()
    try:
        b = font.read_bytes()
        tabs = [struct.unpack_from(">4sLLL", b, 12 + 16 * i) for i in range(struct.unpack_from(">H", b, 4)[0])]
        cmap = next(off for tag, _sum, off, _len in tabs if tag == b"cmap")
        for i in range(struct.unpack_from(">H", b, cmap + 2)[0]):
            at = cmap + struct.unpack_from(">L", b, cmap + 4 + 8 * i + 4)[0]
            if struct.unpack_from(">H", b, at)[0] == 12:
                for g in range(struct.unpack_from(">L", b, at + 12)[0]):
                    lo, hi, _glyph = struct.unpack_from(">LLL", b, at + 16 + 12 * g)
                    out.update(range(lo, hi + 1))
    except (OSError, struct.error, StopIteration):
        return set()
    return out


def load() -> dict:
    """Набор целиком: {"groups": [...], "items": [{c, n, g, k, e}]}. Читается один раз."""
    global _SET
    if _SET is None:
        try:
            _SET = json.loads(DATA.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _SET = {"groups": [], "items": []}
        if sys.platform == "win32":
            have = _font_chars(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "seguiemj.ttf")
            if have:
                _SET["items"] = [i for i in _SET["items"] if {ord(c) for c in i["c"]} - {0xFE0F, 0x200D} <= have]
        for i, item in enumerate(_SET["items"]):
            item["i"] = i        # канонический порядок: им же разрешаем ничьи в поиске
    return _SET


def _flat(text: str) -> str:
    """К одному виду перед сравнением: ё и е — одна буква. В CLDR «самолет» без ё, а пишут его с ё,
    и без этого «самолёт» находил сначала пилотов, а сам самолёт — пятым."""
    return text.lower().replace("ё", "е")


def _names(item: dict) -> list[str]:
    """Названия символа: русское и английское. Английское — тоже название, а не слово для поиска:
    иначе «rocket» находил бы сначала космонавта, у которого это слово в описании."""
    return [_flat(item["n"]), _flat(item.get("e", ""))]


def _words(item: dict) -> list[str]:
    return [_flat(w) for w in item.get("k", []) if w]


def _stem(word: str) -> str:
    """Огрызок слова для последней попытки. Русский склоняется, и «россия» не начало «российской»,
    а «сердце» не начало «сердечек» — зато пять первых букв у них общие. Это не морфология, а
    ровно та мелочь, без которой поиск по-русски выглядит сломанным.

    Четыре буквы, а не пять: у «сердце» и «сердечки» пятая уже расходится."""
    return word[:4]


def _score(item: dict, words: list[str]) -> int:
    """Насколько символ подходит запросу. Меньше — лучше, 99 — не подходит.

    Порядок ровно такой, каким его ждут руки: «кот» сначала даёт кошку, а не «кота в шоке» — потому
    что у 🐱 название «морда кошки», а слово «кот» стоит в описании ровно. Слова запроса должны
    найтись все: «кот сердце» — это 😻, а не кот и сердце по отдельности."""
    best = 0
    names, extra = _names(item), _words(item)
    for word in words:
        if word in names:
            hit = 0
        elif any(n.startswith(word) for n in names) or word in extra:
            hit = 1
        elif any(part.startswith(word) for n in names for part in n.split()):
            hit = 2
        elif any(word in n for n in names):
            hit = 3
        elif any(h.startswith(word) for h in extra):
            hit = 4
        elif any(word in h for h in extra):
            hit = 5
        elif len(word) >= 4 and any(_stem(h).startswith(_stem(word)) or _stem(word).startswith(_stem(h))
                                    for h in names + extra if h):
            hit = 6
        else:
            return 99
        best = max(best, hit)
    return best


def search(query: str = "", limit: int = 400, group: str = "") -> list[dict]:
    """Символы под запрос. Пустой запрос — недавние, потом весь набор по порядку."""
    items = load()["items"]
    if group:
        items = [i for i in items if i["g"] == group]
    words = [w for w in _flat(query or "").split() if w]
    if not words:
        recent = [] if group else [i for i in (by_char(c) for c in recents()) if i]
        rest = [i for i in items if i not in recent]
        return (recent + rest)[:limit]
    scored = [(s, i["i"], i) for i in items if (s := _score(i, words)) < 99]
    scored.sort(key=lambda t: (t[0], t[1]))
    return [i for _, _, i in scored[:limit]]


def by_char(ch: str) -> dict | None:
    return next((i for i in load()["items"] if i["c"] == ch), None)


# ───────────────────────────── недавние ─────────────────────────────


def recents() -> list[str]:
    try:
        got = json.loads(RECENT_FILE.read_text(encoding="utf-8"))
        return [str(c) for c in got][:RECENT_MAX] if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def remember(ch: str) -> None:
    """Взятый символ — в начало списка. Порядок «чем недавнее, тем раньше», без счётчиков: частота
    ошибается ровно там, где человек однажды перебрал десяток символов и выбрал один."""
    if not ch:
        return
    keep = [ch] + [c for c in recents() if c != ch]
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        RECENT_FILE.write_text(json.dumps(keep[:RECENT_MAX], ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


# ───────────────────────────── вставка ─────────────────────────────


def _clipboard_text() -> str | None:
    """Текст из буфера до того, как мы его займём. Нет текста (картинка, пусто) — None: вернуть нечего."""
    if os.name == "nt":
        from . import winclip

        try:
            return winclip.text()
        except OSError:
            return None
    if not shutil.which("wl-paste"):
        return None
    try:
        types = subprocess.run(["wl-paste", "--list-types"], capture_output=True, text=True, timeout=2).stdout
        if "text/plain" not in types:
            return None
        got = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, timeout=2)
        return got.stdout.decode(errors="replace") if got.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def to_clipboard(text: str) -> bool:
    """Положить в буфер обмена. Wayland — wl-copy, X11 — xclip."""
    from . import face

    if os.name == "nt":
        from . import winclip

        try:
            return winclip.put_text(text)
        except OSError:
            return False
    cmd = (["wl-copy", "--"] if face.session() == "wayland" and shutil.which("wl-copy")
           else ["xclip", "-selection", "clipboard"] if shutil.which("xclip") else [])
    if not cmd:
        return False
    try:
        # В аргументы символ не передаём: в буфер должен лечь ровно он, без перевода строки,
        # который добавил бы echo, и без забот о том, как оболочка понимает эмодзи.
        subprocess.run(cmd, input=text.encode(), timeout=5, check=False)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def _ydotool_socket() -> str:
    run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return f"{run}/.ydotool_socket"


def _ydotool_ready() -> bool:
    """Поднять ydotoold, если его нет. Он нужен один на сеанс и живёт сам.

    ydotool печатает через /dev/uinput, то есть мимо композитора, — и потому работает там, где
    виртуальная клавиатура запрещена. Демон нужен затем, что открывать uinput на каждый символ
    дорого и небезопасно; права на устройство проверяет система, мы их не трогаем.
    """
    sock = _ydotool_socket()
    if os.path.exists(sock):
        return True
    if not shutil.which("ydotoold") or not os.access("/dev/uinput", os.W_OK):
        return False
    try:
        subprocess.Popen(["ydotoold", f"--socket-path={sock}"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    for _ in range(20):          # демон поднимается за десятые доли секунды
        time.sleep(0.05)
        if os.path.exists(sock):
            return True
    return False


@functools.lru_cache(maxsize=1)
def _kwin() -> bool:
    """Мы на KWin? Спросить один раз: там `wtype` бессилен, и каждая попытка стоила лишнего запуска
    процесса перед тем, как дело делал ydotool."""
    here = (os.environ.get("XDG_CURRENT_DESKTOP", "") + os.environ.get("XDG_SESSION_DESKTOP", "")).lower()
    return "kde" in here or "plasma" in here or bool(os.environ.get("KDE_SESSION_VERSION"))


def type_out(text: str) -> tuple[bool, str]:
    """Напечатать символ в то окно, где курсор.

    Почему не только `wtype`. Он печатает через протокол виртуальной клавиатуры, а KWin его не
    поддерживает вовсе: «Compositor does not support the virtual keyboard protocol». То есть на
    Plasma 6 эмодзи никогда не вставлялся сам — человек выбирал его и получал «в буфере, вставьте
    Ctrl+V», хотя просил ровно обратного. На других композиторах (Sway, Hyprland) wtype работает,
    поэтому его пробуем первым и не выбрасываем.

    Запасной путь — `ydotool`: он пишет в /dev/uinput, то есть мимо композитора, и потому
    работает везде, где система дала права на это устройство.

    Возвращает (получилось, чем). Не получилось — символ всё равно уже в буфере, и об этом
    говорит островок: «в буфере, вставьте Ctrl+V»."""
    from . import face

    if os.name == "nt":
        from . import winwindows

        return bool(winwindows.type_text(text)["ok"]), "user32"
    tries: list[tuple[str, list[str]]] = []
    if face.session() == "wayland":
        if shutil.which("wtype") and not _kwin():
            tries.append(("wtype", ["wtype", "--", text]))
        if shutil.which("ydotool") and _ydotool_ready():
            tries.append(("ydotool", ["ydotool", "type", "--", text]))
    elif face.session() == "x11" and shutil.which("xdotool"):
        tries.append(("xdotool", ["xdotool", "type", "--clearmodifiers", "--", text]))
    if not tries:
        return False, ""
    env = {**os.environ, "YDOTOOL_SOCKET": _ydotool_socket()}
    last = ""
    for how, cmd in tries:
        last = how
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=10, env=env)
        except (OSError, subprocess.SubprocessError):
            continue
        if p.returncode == 0:
            return True, how
    return False, last


# Терминалы не вставляют по Ctrl+V: там это управляющий символ (^V), вставка — Ctrl+Shift+V.
TERMINALS = ("kitty", "konsole", "alacritty", "foot", "wezterm")


def is_terminal(app: str) -> bool:
    """`app` — resourceClass окна; у foot он бывает «foot» и «footclient», у wezterm — «org.wezfurlong.wezterm»."""
    app = (app or "").lower()
    return any(t in app for t in TERMINALS)


def paste_chord(terminal: bool = False) -> tuple[bool, str]:
    """Вставить из буфера: Ctrl+V в то окно, где курсор (как ⌘V на macOS); в терминал — Ctrl+Shift+V.

    Нужно для длинного и многострочного текста: набирать его посимвольно через
    type_out нельзя — редактор получит Enter на каждый перевод строки.

    Та же беда, что у type_out: на KWin wtype бессилен, и за ним идёт ydotool.
    """
    from . import face

    if os.name == "nt":
        from . import winwindows

        return bool(winwindows.keys("ctrl+v")["ok"]), "user32-ctrl-v"  # и консоль Windows вставляет по нему же
    name = "ctrl-shift-v" if terminal else "ctrl-v"
    tries: list[tuple[str, list[str]]] = []
    if face.session() == "wayland":
        if shutil.which("wtype") and not _kwin():
            mods = ["-M", "ctrl"] + (["-M", "shift"] if terminal else [])
            unmods = (["-m", "shift"] if terminal else []) + ["-m", "ctrl"]
            tries.append((f"wtype-{name}", ["wtype", *mods, "-k", "v", *unmods]))
        if shutil.which("ydotool") and _ydotool_ready():
            # 29 — Ctrl, 42 — Shift, 47 — V (коды evdev)
            down, up = (["29:1", "42:1"], ["42:0", "29:0"]) if terminal else (["29:1"], ["29:0"])
            tries.append((f"ydotool-{name}", ["ydotool", "key", *down, "47:1", "47:0", *up]))
    elif face.session() == "x11" and shutil.which("xdotool"):
        tries.append((f"xdotool-{name}", ["xdotool", "key", "--clearmodifiers", "ctrl+shift+v" if terminal else "ctrl+v"]))
    if not tries:
        return False, ""
    env = {**os.environ, "YDOTOOL_SOCKET": _ydotool_socket()}
    last = ""
    for how, cmd in tries:
        last = how
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=5, env=env)
        except (OSError, subprocess.SubprocessError):
            continue
        if p.returncode == 0:
            return True, how
    return False, last


def use(ch: str, *, paste: bool = True, ready=None, app: str = "") -> dict:
    """Выбрали символ: запомнить, положить в буфер и напечатать, если есть чем.

    Печатаем, а не только кладём в буфер: человек выбирает эмодзи, стоя курсором в строке, и
    «скопировано, вставьте сами» — это лишний шаг ровно там, где его меньше всего ждут.

    `ready` — «окно, куда печатали, снова слушает клавиатуру»: демон знает это по событиям KWin и
    отвечает за десятки миллисекунд. Без него (командная строка) ждём вслепую PASTE_DELAY: фиксированная
    пауза в полсекунды была заметна глазом, а событие приходит почти сразу. Вернул False — окна нет,
    Ctrl+V ушёл бы в никуда, и символ остаётся в буфере. `app` — класс окна, куда вставляем: терминалу
    нужен Ctrl+Shift+V.
    """
    t0 = time.monotonic()
    remember(ch)
    before = _clipboard_text() if paste else None
    copied = to_clipboard(ch)
    typed, how = (False, "")
    if paste:
        if ready is None:
            time.sleep(PASTE_DELAY)
        elif not ready():
            paste = False
    if paste:
        # Всегда аккорд из буфера: `ydotool type` знает только латиницу, а посимвольная печать
        # медленнее. Печать — запасной путь, когда буфера нет или аккорд не прошёл.
        if copied:
            typed, how = paste_chord(is_terminal(app))
        if not typed and ch.isascii():
            typed, how = type_out(ch)
        if typed:
            restore_later(before, ch)
    ms = round((time.monotonic() - t0) * 1000)
    log.info("paste_ms=%d how=%s", ms, how or "-")
    return {"ok": copied or typed, "char": ch, "typed": typed, "copied": copied, "how": how, "paste_ms": ms,
            "note": "" if typed else ("в буфере обмена — вставьте Ctrl+V" if copied
                                      else "нечем ни вставить, ни положить в буфер")}


RESTORE_AFTER = 0.5


def restore_later(before: str | None, ours: str) -> None:
    """Вернуть буфер, который человек копировал сам: на Windows выбранный эмодзи его не занимает.

    Не сразу и не в том же потоке: окну нужен миг забрать вставку, а ответ островку не должен ждать.
    Если за это время в буфере уже не наш текст, человек успел скопировать своё — его не затираем."""
    if before is None:
        return

    def back() -> None:
        if _clipboard_text() == ours:
            to_clipboard(before)

    t = threading.Timer(RESTORE_AFTER, back)
    t.daemon = True
    t.start()


def note_for(ch: str) -> str:
    item = by_char(ch)
    return f"{ch}  {item['n']}" if item else ch


def paste_hint() -> str:
    """Чем на этой машине будет вставляться символ — для настроек и `justday doctor`."""
    from . import face

    if face.session() == "wayland":
        # wtype на KWin не работает: композитор не даёт виртуальную клавиатуру. Там спасает
        # ydotool, который пишет в /dev/uinput мимо композитора.
        if shutil.which("ydotool") and os.access("/dev/uinput", os.W_OK):
            return "ydotool" if not shutil.which("wtype") else "wtype, иначе ydotool"
        if shutil.which("wtype"):
            return "wtype (на KWin не работает — поставьте ydotool)"
        return "нет ни wtype, ни ydotool — только в буфер обмена"
    if face.session() == "x11":
        return "xdotool" if shutil.which("xdotool") else "нет xdotool — только в буфер обмена"
    return "сеанс не опознан — только в буфер обмена"


def stats() -> dict:
    """Что в наборе — для `justday test glyphs`."""
    got = load()
    counts: dict[str, int] = {}
    for item in got["items"]:
        counts[item["g"]] = counts.get(item["g"], 0) + 1
    return {"total": len(got["items"]), "groups": counts, "recent": len(recents()),
            "paste": paste_hint(), "data": str(DATA) if DATA.is_file() else "нет файла"}


if __name__ == "__main__":  # быстрый взгляд: python -m justday.glyphs кот
    import sys

    for found in search(" ".join(sys.argv[1:]), limit=12):
        print(found["c"], found["n"], "·", ", ".join(found.get("k", [])[:4]))
    print(os.linesep + json.dumps(stats(), ensure_ascii=False, indent=2))
