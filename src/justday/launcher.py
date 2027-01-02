"""Поиск программ для островка — то, что в других оболочках зовут «спотлайтом».

Отличие от чужих лаунчеров одно, и оно же главное: поле не обязано быть командой. Не нашлось
программы — строка уходит ассистенту, и «поставь таймер на десять минут» работает там же, где
«открой дискорд». Поэтому лаунчер и живёт внутри островка, а не рядом с ним.

Что он ищет: установленные программы, игры (Steam, Lutris, Heroic — их знает desktop.list_games),
открытые окна и файлы (недавние + лёгкий индекс домашних папок, см. filesearch). Порядок ответов — как у эмодзи: сначала ровное совпадение, потом начало слова,
потом вхождение; при равенстве выше то, что запускали недавно.

Недавние важнее любой хитрой оценки: человек открывает одно и то же, и пустое поле должно
показывать это, а не алфавит.
"""
from __future__ import annotations

import ast
import json
import operator
import time

from . import config, desktop, filesearch, glyphs, media

RECENT_FILE = config.STATE_DIR / "launcher-recent.json"
FAV_FILE = config.STATE_DIR / "launcher-favourites.json"
FOLDERS_FILE = config.STATE_DIR / "launcher-folders.json"
# Что не предлагать в «Избранном» среди недавних: у него эти программы и так в доке (29 дек.).
HIDDEN_FILE = config.STATE_DIR / "launcher-hidden.json"
RECENT_MAX = 40
FAV_MAX = 24


def recents() -> list[str]:
    """Что запускали, самое свежее первым. Ключ — «вид:идентификатор»."""
    try:
        got = json.loads(RECENT_FILE.read_text(encoding="utf-8"))
        return [str(k) for k in got][:RECENT_MAX] if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def remember(kind: str, ident: str) -> None:
    key = f"{kind}:{ident}"
    keep = [key] + [k for k in recents() if k != key]
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        RECENT_FILE.write_text(json.dumps(keep[:RECENT_MAX], ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


# Раскладка, в которой начали печатать. «Вшысщкв» — это Discord, набранный не глядя на строку;
# без этого лаунчер отвечает пустотой ровно в тот момент, когда человек спешит.
RU_KEYS = "йцукенгшщзхъфывапролджэячсмитьбю.ёЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮ,Ё"
EN_KEYS = "qwertyuiop[]asdfghjkl;'zxcvbnm,./`QWERTYUIOP{}ASDFGHJKL:\"ZXCVBNM<>?~"
_TO_EN = str.maketrans(RU_KEYS, EN_KEYS)
_TO_RU = str.maketrans(EN_KEYS, RU_KEYS)


def swap_layout(text: str) -> str:
    """Та же строка, набранная в другой раскладке."""
    ru = sum(1 for c in text if c in RU_KEYS)
    return text.translate(_TO_EN) if ru > len(text) / 2 else text.translate(_TO_RU)


def _flat(text: str) -> str:
    return str(text or "").lower().replace("ё", "е")


def _score(words: list[str], name: str, extra: list[str]) -> int:
    """Насколько запись подходит запросу. Меньше — лучше, 99 — не подходит."""
    name = _flat(name)
    extra = [_flat(e) for e in extra if e]
    best = 0
    for word in words:
        if name == word:
            hit = 0
        elif name.startswith(word):
            hit = 1
        elif any(part.startswith(word) for part in name.replace("-", " ").replace(".", " ").split()):
            hit = 2
        elif word in name:
            hit = 3
        elif any(e.startswith(word) for e in extra):
            hit = 4
        elif any(word in e for e in extra):
            hit = 5
        else:
            return 99
        best = max(best, hit)
    return best


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv}


def calc(text: str) -> str | None:
    """Посчитать «2+2*3», «(10-3)/4», «2^10». Только числа и знаки: eval здесь не нужен и опасен.
    Не выражение (просто слово или число) → None, иначе «1» превращалось бы в строку «= 1»."""
    def walk(n: ast.AST) -> float:
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = walk(n.left), walk(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 1000:
                raise ValueError("слишком большая степень")
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return -walk(n.operand) if isinstance(n.op, ast.USub) else walk(n.operand)
        raise ValueError("не арифметика")
    src = text.strip().replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", ".").replace(" ", "")
    if not src or not any(c in src[1:] for c in "+-*/%"):
        return None
    try:
        value = walk(ast.parse(src, mode="eval").body)
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, RecursionError):
        return None
    return f"{value:.10g}".replace(".", ",") if isinstance(value, float) else str(value)


def items(query: str = "", limit: int = 40, *, windows: bool = True) -> list[dict]:
    """Что показать на запрос. Пустой запрос — недавние, потом остальное по алфавиту.

    Ничего не нашлось — пробуем ту же строку в другой раскладке, и только потом отвечаем пустотой."""
    # Вставленная ссылка YouTube — одна строка «Включить по ссылке», выше всего остального (Р2-33).
    # Так же и плейлист Spotify / Deezer / Apple Music / Tidal: песни найдутся на YouTube (media.resolve).
    if media.parse_youtube(query) or media.FOREIGN.match(query.strip()):
        return [{"kind": "link", "id": query.strip(), "name": "Включить по ссылке", "icon": "media-playback-start",
                 "sub": query.strip()}]
    got = _items(query, limit, windows=windows)
    if (answer := calc(query)) is not None:
        got.insert(0, {"kind": "calc", "id": answer, "name": f"= {answer}", "icon": "accessories-calculator",
                       "sub": "Нажмите, чтобы скопировать"})
    if not got and query.strip():
        got = _items(swap_layout(query), limit, windows=windows)
    return got


# Свои окна JustDay: «чат», «звук» в поиске — сразу туда, без похода по меню островка (Р2-48, п.7d).
# id — страница инструментов (`JD.openTools`), кроме чата: у него своё окно.
TOOLS = (("chat", "Чат с ассистентом", "internet-chat", "чат chat переписка написать ассистенту джарвис"),
         ("mixer", "Звук", "audio-volume-high", "звук микшер громкость mixer volume sound"),
         ("clip", "Буфер обмена", "edit-paste", "буфер история копирования clipboard"),
         ("emoji", "Эмодзи", "face-smile", "эмодзи смайлики символы emoji"),
         ("day", "План на сегодня", "view-calendar-day", "план день распорядок сегодня расписание дела day schedule"),
         ("plans", "Планы", "view-calendar-tasks", "планы задачи дела plans"),
         ("load", "Нагрузка машины", "utilities-system-monitor", "нагрузка процессор память cpu load"),
         ("quit", "Закрыть JustDay полностью", "application-exit", "закрыть выйти выход завершить justday quit exit"))


_WINDOWS_SEEN: tuple[float, list[dict]] = (-1e9, [])


def _open_windows() -> list[dict]:
    """Список окон на пару секунд. Каждый запрос — это скрипт, загруженный в KWin, и чтение журнала:
    на каждую букву в поиске выходило 0,13 с и строка в системном журнале, а пока человек печатает,
    окна не меняются."""
    global _WINDOWS_SEEN
    if time.monotonic() - _WINDOWS_SEEN[0] > 3:
        _WINDOWS_SEEN = (time.monotonic(), desktop.windows("list"))
    return _WINDOWS_SEEN[1]


def _items(query: str, limit: int, *, windows: bool) -> list[dict]:
    words = [w for w in _flat(query).split() if w]
    order = {key: n for n, key in enumerate(recents())}
    # Четыре числа на запись: насколько подходит, какого она рода, как давно её брали, и имя —
    # чтобы одинаковое шло одинаково. Род важнее давности: «диск» должен находить Discord, а не
    # файл со словом discord в имени, даже если файл трогали вчера, а Discord — на той неделе.
    # Раньше род был подмешан в давность (файлам добавляли 500), и программа, которой нет в
    # недавних, получала 999 — то есть проигрывала любому файлу. Discord оказывался четвёртым.
    APP, FILE, WINDOW = 1, 2, 0
    rows: list[tuple[int, int, int, str, dict]] = []

    for app in desktop.list_apps():
        name = app.get("name_ru") or app.get("name") or app["id"]
        extra = [app.get("name", ""), app.get("generic", ""), app["id"], *app.get("keywords", "").split(";")]
        score = _score(words, name, extra) if words else 0
        if score >= 99:
            continue
        rows.append((score, APP, order.get(f"app:{app['id']}", 999), _flat(name),
                     {"kind": "app", "id": app["id"], "name": name, "icon": app.get("icon", ""),
                      "sub": app.get("generic", "")}))

    for ident, name, icon, words_of in TOOLS if words else ():
        score = _score(words, name, words_of.split())
        if score < 99:
            rows.append((score, APP, order.get(f"tool:{ident}", 999), _flat(name),
                         {"kind": "tool", "id": ident, "name": name, "icon": icon, "sub": "JustDay"}))

    for game in desktop.list_games():
        # Игра «desktop» — это тот же ярлык, что уже стоит выше программой: на «steam» Spotlight
        # показывал Steam дважды подряд.
        if game["source"] == "desktop":
            continue
        score = _score(words, game["name"], [game.get("source", "")]) if words else 0
        if score >= 99:
            continue
        rows.append((score, APP, order.get(f"game:{game['id']}", 999), _flat(game["name"]),
                     {"kind": "game", "id": str(game["id"]), "name": game["name"],
                      "icon": game.get("icon", "applications-games"), "sub": game.get("source", "")}))

    # Открытые окна: «перейти к дискорду» — это не запуск второго дискорда, а переход к тому,
    # что уже открыто. Поэтому они идут отдельным видом и, при равном совпадении, выше запуска.
    if windows and words:
        try:
            for win in _open_windows():
                title, app = win.get("title", ""), win.get("app", "")
                score = _score(words, title or app, [app])
                if score >= 99:
                    continue
                rows.append((score, WINDOW, -1, _flat(title),
                             {"kind": "window", "id": str(win.get("id") or win.get("win") or ""),
                              "name": title or app, "icon": win.get("icon") or "preferences-system-windows",
                              "sub": "открыто · " + app}))
        except Exception:
            pass    # окнами может быть нечем управлять — это не повод ломать поиск программ

    # Файлы: недавние всегда; по запросу — ещё индекс домашних папок / plocate / fd.
    try:
        file_limit = min(limit, 20) if words else min(8, limit)
        for f in filesearch.search(query, limit=file_limit):
            score = _score(words, f["name"], [f.get("sub", ""), f["id"]]) if words else 2
            if score >= 99:
                continue
            rows.append((score, FILE, order.get(f"file:{f['id']}", 999), _flat(f["name"]), f))
    except Exception:
        pass

    # С запросом главное — совпадение, потом род, потом давность. Без запроса показывать нечего,
    # кроме недавнего, и тогда давность впереди: человек открыл пустой поиск, чтобы вернуться к
    # тому, с чем работал, а не чтобы посмотреть на алфавит.
    rows.sort(key=lambda r: (r[0], r[1], r[2], r[3]) if words else (r[2], r[1], r[3]))
    out, seen = [], set()
    for *_, row in rows:
        key = (row["kind"], row["id"])
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
        if len(out) >= limit:
            break
    return out


def run(kind: str, ident: str, files: list[str] | None = None) -> dict:
    """Запустить программу или игру, перейти к окну, открыть файл. files — то, что на неё бросили."""
    try:
        if kind == "window":
            desktop.windows("focus", ident)
            return {"ok": True, "kind": kind, "id": ident}
        if kind == "calc":
            glyphs.to_clipboard(ident)
            return {"ok": True, "kind": kind, "id": ident}
        if kind == "file":
            got = filesearch.open_path(ident)
            if got.get("ok"):
                remember("file", ident)
            return got
        if kind == "game":
            got = desktop.launch_game(ident)
            remember(kind, ident)
            return {"ok": True, "kind": kind, "name": got.get("name", ident)}
        desktop.launch_app_id(f"{ident}.desktop" if not ident.endswith(".desktop") else ident, files)
        remember("app", ident)
        return {"ok": True, "kind": "app", "id": ident, "files": len(files or [])}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def stats() -> dict:
    """Что лаунчер видит — для `justday test launcher`."""
    fs = filesearch.stats()
    return {"apps": len(desktop.list_apps()), "games": len(desktop.list_games()),
            "recent": len(recents()), "files_indexed": fs.get("indexed", 0),
            "plocate": fs.get("plocate"), "at": time.time()}


# ──────────────────────────── разделы меню ────────────────────────────
#
# Freedesktop раскладывает программы по десяткам меток сразу: Kate — это и Utility, и TextEditor, и
# Development. Меню же должно показать её в одном месте, иначе человек ищет её трижды. Поэтому
# разделы разбираются по порядку сверху вниз и первый подошедший забирает программу себе; порядок и
# есть решение, какой признак важнее («редактор кода» важнее, чем «утилита»).
#
# Разделов нарочно мало. У KDE их полтора десятка, и половина пустая — раздел, в котором ничего нет,
# это лишний щелчок, а не порядок.

CATEGORIES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("fav", "Избранное", "star", ()),
    ("all", "Все программы", "layout-grid", ()),
    ("net", "Интернет", "globe", ("Network", "WebBrowser", "Email", "InstantMessaging", "Chat")),
    ("media", "Музыка и видео", "music", ("AudioVideo", "Audio", "Video", "Player", "Music")),
    ("graphics", "Графика", "palette", ("Graphics", "Photography", "RasterGraphics", "VectorGraphics", "3DGraphics")),
    ("games", "Игры", "gamepad-2", ("Game",)),
    ("dev", "Разработка", "code", ("Development", "IDE", "TextEditor", "Debugger")),
    ("office", "Документы", "file-text", ("Office", "WordProcessor", "Spreadsheet", "Presentation", "Viewer")),
    ("learn", "Обучение", "book-open", ("Education", "Science", "Math")),
    ("system", "Система", "settings", ("System", "Settings", "TerminalEmulator", "Monitor", "Security")),
    ("tools", "Утилиты", "package", ("Utility", "Accessories", "Archiving", "FileTools")),
)
_REAL = tuple(c for c in CATEGORIES if c[0] not in ("fav", "all"))
OTHER = "tools"                                    # некуда положить — пусть будет утилитой


def category_of(categories: str) -> str:
    """«Qt;KDE;Utility;TextEditor;» → идентификатор раздела."""
    marks = {m.strip() for m in str(categories or "").split(";") if m.strip()}
    for cat_id, _, _, marks_of in _REAL:
        if marks & set(marks_of):
            return cat_id
    return OTHER


def favourites() -> list[str]:
    """Закреплённые, в том порядке, в каком их закрепляли. Ключ — «вид:идентификатор»."""
    try:
        got = json.loads(FAV_FILE.read_text(encoding="utf-8"))
        return [str(k) for k in got][:FAV_MAX] if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def _save_favourites(keep: list[str]) -> None:
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        FAV_FILE.write_text(json.dumps(keep[:FAV_MAX], ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def pin(kind: str, ident: str, on: bool | None = None) -> dict:
    """Закрепить или открепить. on=None — переключить."""
    key = f"{kind}:{ident}"
    have = favourites()
    on = key not in have if on is None else bool(on)
    _save_favourites(([k for k in have if k != key] + [key]) if on else [k for k in have if k != key])
    return {"ok": True, "pinned": on, "favourites": favourites()}


def hidden() -> list[str]:
    try:
        got = json.loads(HIDDEN_FILE.read_text(encoding="utf-8"))
        return [str(k) for k in got] if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


def unsuggest(kind: str, ident: str) -> dict:
    """Больше не предлагать среди недавних. Закрепить по-прежнему можно, и закреплённое видно."""
    key = f"{kind}:{ident}"
    keep = [k for k in hidden() if k != key] + [key]
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        HIDDEN_FILE.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
    except OSError:
        return {"ok": False}
    return {"ok": True}


def folders() -> dict[str, list[str]]:
    """Свои каталоги: имя → ключи программ. Порядок — в каком создавал."""
    try:
        got = json.loads(FOLDERS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(got, dict):
        return {}
    return {str(n): [str(k) for k in v] for n, v in got.items() if isinstance(v, list)}


def folder(name: str, kind: str, ident: str, on: bool | None = None) -> dict:
    """Положить программу в свой каталог или вынуть. on=None — переключить.

    Каталог появляется с первой программой и пропадает с последней: отдельные «создать» и
    «удалить» — лишние щелчки ради пустой папки, которой всё равно не пользуются.
    """
    name, key = " ".join(str(name).split())[:40], f"{kind}:{ident}"
    if not name or not ident:
        return {"ok": False, "error": "нужны имя каталога и программа"}
    have = folders()
    apps = have.get(name, [])
    on = key not in apps if on is None else bool(on)
    apps = [k for k in apps if k != key] + ([key] if on else [])
    if apps:
        have[name] = apps
    else:
        have.pop(name, None)
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        FOLDERS_FILE.write_text(json.dumps(have, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "in": on, "folders": have}


def _row(app: dict) -> dict:
    name = app.get("name_ru") or app.get("name") or app["id"]
    return {"kind": "app", "id": app["id"], "name": name, "icon": app.get("icon", ""),
            "sub": app.get("generic", ""), "cat": category_of(app.get("categories", ""))}


def catalog() -> dict:
    """Всё меню разом: разделы с числом программ, сами программы и закреплённые.

    Отдаётся одним куском нарочно. Меню открывается по клавише и обязано нарисоваться сразу, а не
    досылать разделы по одному — на слабой машине это видно глазом.
    """
    rows = [_row(a) for a in desktop.list_apps()]
    for game in desktop.list_games():
        rows.append({"kind": "game", "id": str(game["id"]), "name": game["name"],
                     "icon": game.get("icon", "applications-games"), "sub": game.get("source", ""), "cat": "games"})
    # Steam и flatpak раскладывают одну и ту же вещь дважды: и как программу, и как игру. В меню это
    # две одинаковые плитки подряд — не богатство выбора, а ощущение, что список сломан. Оставляем
    # первую, и порядок ключа делает выбор предсказуемым: программа важнее записи в игровом лаунчере.
    rows.sort(key=lambda r: (_flat(r["name"]), r["kind"] != "app", r["id"]))
    seen: set[str] = set()
    rows = [r for r in rows if not (_flat(r["name"]) in seen or seen.add(_flat(r["name"])))]

    fav, order = favourites(), {k: n for n, k in enumerate(recents())}
    by_key = {f"{r['kind']}:{r['id']}": r for r in rows}
    # Закреплённые, а за ними недавние. Раньше недавние показывались, только пока избранное пусто:
    # первое же закреплённое их вытесняло, и он закрепил половину программ, чтобы было что открыть.
    pinned = [by_key[k] for k in fav if k in by_key]
    off = set(hidden())
    pinned += [by_key[k] for k in recents() if k in by_key and k not in fav and k not in off][:12]

    counts: dict[str, int] = {}
    for r in rows:
        counts[r["cat"]] = counts.get(r["cat"], 0) + 1
    groups = [{"id": c, "name": name, "icon": icon,
               "count": len(pinned) if c == "fav" else len(rows) if c == "all" else counts.get(c, 0)}
              for c, name, icon, _ in CATEGORIES]

    # Свои каталоги — сразу за «Избранным»: он их собрал сам, значит, ищет там в первую очередь
    # (28.12: Anycraft, Effectcraft, Filmcraft лежали по разным разделам, и не найти).
    mine = []
    for name, keys in folders().items():
        got = [k for k in keys if k in by_key]
        for k in got:
            by_key[k].setdefault("folders", []).append(name)
        if got:
            mine.append({"id": "my:" + name, "name": name, "icon": "folder-open", "count": len(got), "mine": True})
    groups[1:1] = mine

    return {"groups": [g for g in groups if g["count"] or g["id"] in ("fav", "all")],
            "apps": rows, "favourites": fav, "pinned": [f"{r['kind']}:{r['id']}" for r in pinned],
            "recent": [k for k in order]}
