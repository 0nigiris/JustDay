"""Backend of the Settings window and the setup wizard: everything returns plain JSON-able data."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as pkg_version
from pathlib import Path

from . import config, kde, providers

SERVICES = ["justday.service", "justday-ui.service", "justday-voice.service", "justday-ollama.service"]
VOICES = [
    {"id": "eugene", "name": "Евгений", "kind": "мужской"},
    {"id": "aidar", "name": "Айдар", "kind": "мужской"},
    {"id": "baya", "name": "Бая", "kind": "женский"},
    {"id": "kseniya", "name": "Ксения", "kind": "женский"},
    {"id": "xenia", "name": "Ксения 2", "kind": "женский"},
]
MODELS = {  # suggested models per provider (any id works)
    "claude": ["sonnet", "opus", "haiku"],
    "ollama": ["qwen3.5:9b", "qwen3.5:4b", "gemma4:e4b"],
    # ollama.com/search?c=cloud, tool-capable (Sept 2026)
    "ollama_cloud": ["kimi-k3:cloud", "glm-5.3:cloud", "minimax-m3:cloud", "qwen3.5:cloud",
                     "gpt-oss:120b-cloud"],
    # free tool-capable models listed by openrouter.ai/api/v1/models (Sept 2026); the list changes over time.
    # openrouter/free picks whichever free model is up
    "openrouter": ["openrouter/free", "nvidia/nemotron-3-ultra-550b-a55b:free", "nvidia/nemotron-3-super-120b-a12b:free",
                   "google/gemma-4-31b-it:free", "nvidia/nemotron-3.5-lightning:free"],
    "deepseek": ["deepseek-v4-pro", "deepseek-flash"],
    "minimax": [],        # название модели называет человек: у сервиса оно меняется
    "moonshot": [],
    "custom": [],
}


def voice_request(req: dict, timeout: float = 600) -> dict:
    """One JSON command to the neural voice service (justday-voice)."""
    import socket

    if config.WINDOWS:  # вместо причины стояло «module 'socket' has no attribute 'AF_UNIX'» и совет про .sh
        return {"ok": False, "error": "нейроголос работает только на Linux"}
    path = config.RUNTIME_DIR / "justday-voice.sock"
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(timeout)
            s.connect(str(path))
            s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode())
            return json.loads(s.makefile().readline() or "{}")
    except (OSError, AttributeError) as e:
        return {"ok": False, "error": f"голосовой сервис недоступен ({e}); scripts/setup-voice.sh"}


def voice_dir(voice_id: str) -> Path | None:
    """Каталог голоса: сначала свои, потом встроенные."""
    for root in (config.SHARED_DATA / "voices", config.REPO_DIR / "voice" / "voices"):
        d = root / voice_id
        if (d / "ref.wav").exists():
            return d
    return None


def voice_tempo(voice_id: str, tempo: float) -> dict:
    """Темп — в сам образец голоса, а не в речь после синтеза.

    Нейроголос копирует образец целиком, вместе с его скоростью. Раньше
    ускорение делалось уже по готовой речи (WSOLA) — отсюда металлический
    призвук, на который и жалуются. Если ускорить образец один раз хорошим
    алгоритмом, модель просто заговорит быстрее, и растягивать больше нечего.

    Встроенный голос при этом не переписывается: ускоренная копия ложится
    в пользовательский каталог голосов и перекрывает встроенную, как любой
    свой голос. `tempo 1.0` просто убирает копию, и всё как было.
    """
    tempo = max(0.6, min(1.6, float(tempo)))
    source = voice_dir(voice_id)
    if source is None:
        return {"ok": False, "error": f"нет такого голоса: {voice_id}"}
    mine = config.SHARED_DATA / "voices" / voice_id
    original = mine / "ref-original.wav"
    if original.exists():  # копия уже делалась: растягиваем всегда исходник
        source_ref = original
    else:
        source_ref = (source / "ref-original.wav") if (source / "ref-original.wav").exists() else source / "ref.wav"
    if abs(tempo - 1.0) < 0.01:
        if mine.exists() and original.exists():
            shutil.copy2(original, mine / "ref.wav")
            return {"ok": True, "voice": voice_id, "tempo": 1.0, "restored": True}
        return {"ok": True, "voice": voice_id, "tempo": 1.0, "restored": False}
    if not shutil.which("ffmpeg"):
        return {"ok": False, "error": "нужен ffmpeg (он умеет растягивать звук без призвука)"}
    mine.mkdir(parents=True, exist_ok=True)
    if not original.exists():
        shutil.copy2(source_ref, original)
    for name in ("ref.txt", "voice.json"):  # текст образца и описание едут вместе со звуком
        if (source / name).exists() and not (mine / name).exists():
            shutil.copy2(source / name, mine / name)
    # rubberband звучит заметно чище atempo, но есть не в каждой сборке ffmpeg
    for chain in (f"rubberband=tempo={tempo:.3f}", f"atempo={tempo:.3f}"):
        tmp = mine / "ref-tempo.wav"
        done = subprocess.run(["ffmpeg", "-y", "-i", str(original), "-filter:a", chain, str(tmp)],
                              capture_output=True, timeout=120)
        if done.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
            tmp.replace(mine / "ref.wav")
            return {"ok": True, "voice": voice_id, "tempo": round(tempo, 3),
                    "filter": chain.split("=")[0], "file": str(mine / "ref.wav")}
        tmp.unlink(missing_ok=True)
    return {"ok": False, "error": "ffmpeg не смог растянуть образец"}


def eleven_voices() -> dict:
    """Voices available on the ElevenLabs account behind the stored key (names and ids, nothing else)."""
    import urllib.error
    import urllib.request

    key = config.secret("ELEVENLABS_API_KEY")
    if not key:
        return {"ok": False, "error": "no key yet: `justday voice key` (paste it on stdin)"}
    req = urllib.request.Request("https://api.elevenlabs.io/v2/voices?page_size=100", headers={"xi-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode())
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "error": f"ElevenLabs: {e}"}
    got = [{"id": v.get("voice_id", ""), "name": v.get("name", ""),
            "labels": ", ".join(f"{k}: {x}" for k, x in (v.get("labels") or {}).items())}
           for v in data.get("voices") or []]
    return {"ok": True, "voices": got, "current": config.load()["tts"].get("eleven_voice", "")}


def voices() -> dict:
    """Neural voices are read from disk (the service may be busy speaking); status comes from systemd."""
    installed = (config.SHARED_DATA / "voice" / ".venv" / "bin" / "python").exists()
    # На Windows systemctl нет: FileNotFoundError ронял settings-data, и окно настроек не открывалось.
    state = "" if config.WINDOWS else subprocess.run(["systemctl", "--user", "is-active", "justday-voice.service"],
                                                     capture_output=True, text=True).stdout.strip()
    items = []
    for root, builtin in ((config.REPO_DIR / "voice" / "voices", True), (config.SHARED_DATA / "voices", False)):
        for d in sorted(root.iterdir()) if root.is_dir() else []:
            if not (d / "ref.wav").exists():
                continue
            meta = json.loads((d / "voice.json").read_text(encoding="utf-8")) if (d / "voice.json").exists() else {}
            items = [v for v in items if v["id"] != d.name]  # user voice overrides a built-in one
            items.append({"id": d.name, "name": meta.get("name", d.name), "description": meta.get("description", ""),
                          "kind": meta.get("kind", ""), "builtin": builtin})
    return {"neural_installed": installed, "neural_running": state == "active", "neural_available": installed and state == "active",
            "neural": items, "silero": VOICES, "eleven_key": bool(config.secret("ELEVENLABS_API_KEY")),
            "fish_key": bool(config.secret("FISH_API_KEY")), "windows_voice": _windows_voice()}


def _windows_voice() -> bool:
    """Есть ли в Windows голос на языке ассистента. Без него SAPI молчит без единой ошибки, и человек на
    английской Windows видел бы ответ в островке и думал, что звук сломан."""
    if not config.WINDOWS:
        return True
    import winreg

    want = "419" if config.load()["user"].get("language", "ru") == "ru" else "409"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Speech\Voices\Tokens") as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                with winreg.OpenKey(root, winreg.EnumKey(root, i) + r"\Attributes") as k:
                    if want in winreg.QueryValueEx(k, "Language")[0].split(";"):
                        return True
    except OSError:
        pass
    return False


RELEASES = "https://api.github.com/repos/0nigiris/JustDay/releases/latest"


def _ver(v: str) -> tuple[int, ...]:
    """«v0.11.0-beta.2» → (0, 11, 0, 0, 2), «0.11.0» → (0, 11, 0, 1, 0): релиз старше любой своей беты.

    Раньше хвост «-beta.N» отрезался, и бета с релизом выходили равны: сидящий на бете так и не
    получил бы вышедший релиз той же версии.
    """
    head, _, tail = v.lstrip("v").partition("-")
    nums = [int(x) for x in re.findall(r"\d+", head)[:3]]
    nums += [0] * (3 - len(nums))
    beta = re.search(r"(?:beta|b)\.?(\d+)", tail or head[len(".".join(map(str, nums))):])
    return (*nums, 0 if beta else 1, int(beta.group(1)) if beta else 0)


def exe_update_status() -> dict:
    """Windows: git-копии там нет, а друг сам за обновлениями не ходит. Сверяем версию с последним
    релизом на GitHub; `url` — установщик, который `modules.update_in_background` поставит тихо."""
    from urllib.request import Request, urlopen

    try:
        # releases/latest не отдаёт pre-release: сидящему на stable беты не предлагаются. Кто сам
        # включил бету, берёт самый новый выпуск любого вида.
        beta = str((config.load().get("updates") or {}).get("channel") or "") == "main"
        with urlopen(Request(RELEASES.replace("/latest", "?per_page=1") if beta else RELEASES,
                             headers={"Accept": "application/vnd.github+json"}), timeout=15) as r:
            rel = json.load(r)
        if isinstance(rel, list):
            rel = rel[0] if rel else {}
    except (OSError, ValueError) as e:
        return {"ok": False, "error": str(e)[:200] or "нет сети"}
    tag, cur = str(rel.get("tag_name", "")), app_version().split()[0]
    url = next((a["browser_download_url"] for a in rel.get("assets", [])
                if a.get("name", "").lower().endswith(".exe")), "")
    newer = bool(url) and _ver(tag) > _ver(cur)
    return {"ok": True, "branch": "release", "on": cur, "behind": int(newer), "changes": [rel.get("name") or tag],
            "local_changes": False, "current": cur, "url": url}


def update_status(fetch: bool = True) -> dict:
    """Is the GitHub copy newer than this install? (git fetch + compare; works for shallow clones too)"""
    if config.WINDOWS and not (config.REPO_DIR / ".git").exists():
        return exe_update_status()
    repo = str(config.REPO_DIR)
    git = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, timeout=60)  # noqa: E731
    if not (config.REPO_DIR / ".git").exists():
        return {"ok": False, "error": "не git-копия"}
    here = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "main"
    # Канал, а не текущая ветка: в main прилетают промежуточные правки по двадцать штук в день, и у
    # тех, кто обновлялся оттуда, док и трей ломались посреди работы. stable двигает человек, когда
    # проверил сам (scripts/promote-stable.sh).
    # Пусто — ехать по той ветке, на которой стоим: поставленный с --beta сидит на main и при
    # обновлении молча переезжал на stable (канал по умолчанию был «stable» для всех, 29 дек.).
    branch = str((config.load().get("updates") or {}).get("channel") or "")
    if branch not in ("stable", "main", "dev"):
        branch = here if here in ("stable", "main", "dev") else "stable"
    if fetch:
        f = git("fetch", "--quiet", "origin", branch)
        if f.returncode != 0:
            return {"ok": False, "error": (f.stderr.strip() or "нет сети")[:200]}
    behind = int(git("rev-list", "--count", f"HEAD..origin/{branch}").stdout.strip() or 0)
    log = git("log", "--format=%s", f"HEAD..origin/{branch}").stdout.strip().splitlines()
    # Сидим на другой ветке (раньше все ставились из main): нужен переход на канал, даже если по счёту отставания нет.
    switch = here != branch and git("rev-parse", "--verify", "--quiet", f"origin/{branch}").returncode == 0
    if switch and not behind:
        behind, log = 1, [f"переход на ветку {branch}"]
    dirty = bool(git("status", "--porcelain", "--untracked-files=no").stdout.strip())
    return {"ok": True, "branch": branch, "on": here, "behind": behind, "changes": log[:10], "local_changes": dirty,
            "current": git("rev-parse", "--short", "HEAD").stdout.strip()}


def app_version() -> str:
    """«0.9.0» для проверенной сборки, «0.9.0 beta · 389d50e» для всего, что ещё не в stable.

    П24: он хочет номера как у Apple — бета и релиз. Номер один и тот же (pyproject), а бетой
    сборка считается, пока её коммит не дошёл до ветки stable: двигает её только человек
    (scripts/promote-stable.sh), так что подпись не врёт, даже если версию забыли поднять.
    """
    # pyproject первым: метаданные пакета пишутся при установке и потом стоят на месте — после
    # обновлений через git показывали 0.2.0, когда в коде была уже 0.9.0.
    try:
        import tomllib
        v = tomllib.loads((config.REPO_DIR / "pyproject.toml").read_text())["project"]["version"]
    except (OSError, KeyError, ValueError):
        try:
            v = pkg_version("justday")
        except PackageNotFoundError:
            return "dev"
    repo = str(config.REPO_DIR)
    git = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, timeout=10)  # noqa: E731
    try:
        if git("merge-base", "--is-ancestor", "HEAD", "origin/stable").returncode == 0:
            return v
        sha = git("rev-parse", "--short", "HEAD").stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return v
    if "beta" in v or re.search(r"\db\d", v):  # номер беты уже сам говорит, что это бета
        return f"{v} · {sha}" if sha else v
    return f"{v} beta · {sha}" if sha else v


def audio_devices() -> dict:
    def listing(kind: str) -> list[dict]:
        try:
            out = subprocess.run(["pactl", "--format=json", "list", kind], capture_output=True, text=True, timeout=5).stdout
            items = json.loads(out or "[]")
        except (OSError, json.JSONDecodeError, subprocess.TimeoutExpired):
            return []
        return [{"name": d["name"], "description": d.get("description") or d["name"]}
                for d in items if not d["name"].endswith(".monitor")]
    return {"sources": listing("sources"), "sinks": listing("sinks")}


def _shortcut(desktop_id: str) -> list[str]:
    """Active keys of a desktop-file shortcut. kglobalshortcutsrc holds only keys changed in System Settings;
    keys equal to the desktop file's X-KDE-Shortcuts defaults are not written there, so fall back to the file."""
    raw = ""
    try:
        # Plasma 6 — вложенная группа [services][id]; Plasma 5 — группа верхнего уровня [id].
        for groups in (["--group", "services", "--group", desktop_id], ["--group", desktop_id]):
            raw = subprocess.run([kde.KREAD, "--file", "kglobalshortcutsrc", *groups, "--key", "_launch"],
                                 capture_output=True, text=True).stdout.strip()
            if raw:
                break
    except OSError:
        raw = ""
    if raw and raw != "none":
        return [k for k in raw.split("\t") if k and k != "none"]
    f = Path.home() / ".local/share/applications" / desktop_id
    m = re.search(r"^X-KDE-Shortcuts=(.*)$", f.read_text(), re.M) if f.exists() else None
    return [k.strip() for k in m.group(1).split(",") if k.strip()] if m else []


# Клавиши описаны здесь и в scripts/setup-hotkey.sh — по одной строке на каждую: имя, подпись для
# настроек, значение по умолчанию. Всё остальное (островок, настройки, `justday hotkey`) читает эту
# таблицу, поэтому новая клавиша не требует правок в четырёх местах.
HOTKEYS: tuple[tuple[str, str, str], ...] = (
    ("talk", "Говорить", "Meta+J"),
    ("cancel", "Отменить всё", "Meta+Shift+J"),
    ("type", "Написать текстом", "Meta+K"),
    ("yes", "Да / разрешить", "Meta+Y"),
    ("no", "Нет / отклонить", "Meta+N"),
    ("apps", "Поиск", "Alt+Space"),
    ("clip", "Буфер обмена", "Meta+V"),
    ("emoji", "Эмодзи", "Meta+."),
    ("load", "Нагрузка машины", ""),
    ("chat", "Чат с ассистентом", ""),   # без клавиши по умолчанию: чат лежит глубоко, не на виду
    ("rescue", "Экстренная перезагрузка (с отладкой)", "Meta+Ctrl+R"),
    ("menu", "Меню приложений", "Meta"),
    # Meta забираем у лаунчера Plasma (см. free_key / set_hotkeys). Meta+P — «pin».
    ("pin", "Закрепить в доке", "Meta+P"),
    ("closewin", "Закрыть окно", "Meta+Q"),   # своя клавиша: KDE-шная «Window Close» на Meta+Q у него не срабатывала
    # Meta+1…9 — N-я программа слева направо (как Cmd+N на macOS). Забираем у
    # plasmashell «Activate Task Manager Entry N».
    ("dock1", "Док: слот 1", "Meta+1"),
    ("dock2", "Док: слот 2", "Meta+2"),
    ("dock3", "Док: слот 3", "Meta+3"),
    ("dock4", "Док: слот 4", "Meta+4"),
    ("dock5", "Док: слот 5", "Meta+5"),
    ("dock6", "Док: слот 6", "Meta+6"),
    ("dock7", "Док: слот 7", "Meta+7"),
    ("dock8", "Док: слот 8", "Meta+8"),
    ("dock9", "Док: слот 9", "Meta+9"),
)
HOTKEY_DEFAULTS = {name: default for name, _, default in HOTKEYS}


def _hotkey_id(name: str) -> str:
    return "net.local.justday.desktop" if name == "talk" else f"net.local.justday-{name}.desktop"


# ───────────────────── клавиша, которую уже кто-то занял ─────────────────────
#
# Записать сочетание в kglobalshortcutsrc мало. Клавишу держит живой KWin, и если она уже за кем-то
# числится — за KRunner (Alt+Space), за выбиралкой эмодзи (Meta+.), за Klipper (Meta+V), — нажатие
# уходит ему, а наша запись лежит мёртвой. Хуже того, часть этих привязок вообще не описана в
# файле: они встроены в сами программы, и искать их в настройках бесполезно.
#
# Поэтому спрашиваем не файл, а KWin: кто держит вот эту клавишу. И у него же просим отдать —
# убирая из его списка ровно одну клавишу, не трогая остальные (у KRunner их три, и Alt+F2 должен
# остаться). Прежнее значение KDE помнит как «по умолчанию», так что вернуть его можно кнопкой
# «По умолчанию» в системных настройках.

QT_MODS = {"meta": 0x10000000, "super": 0x10000000, "win": 0x10000000,
           "ctrl": 0x04000000, "control": 0x04000000, "alt": 0x08000000, "shift": 0x02000000}
# Голая «Meta» — это не модификатор, а самостоятельная клавиша (Qt::Key_Meta). Так её держит
# plasmashell под меню приложений, так же её должны просить и мы.
QT_KEYS = {"meta": 0x01000022, "super": 0x01000022, "win": 0x01000022,
           "ctrl": 0x01000021, "control": 0x01000021, "alt": 0x01000023, "shift": 0x01000020,
           "space": 0x20, "tab": 0x01000001, "backspace": 0x01000003, "return": 0x01000004,
           "enter": 0x01000005, "esc": 0x01000000, "escape": 0x01000000, "insert": 0x01000006,
           "delete": 0x01000007, "home": 0x01000010, "end": 0x01000011, "pageup": 0x01000016,
           "pagedown": 0x01000017, "left": 0x01000012, "up": 0x01000013, "right": 0x01000014,
           "down": 0x01000015, "print": 0x01000009, "menu": 0x01000055}


def key_code(combo: str) -> int | None:
    """«Meta+Shift+J» → число, каким эту клавишу знает Qt. Непонятное сочетание — None."""
    code = 0
    parts = [p for p in str(combo or "").replace(" ", "").split("+") if p or combo.endswith("+")]
    # «Meta++» — это Meta и знак «плюс»: пустая часть в конце значит именно его.
    if combo.endswith("+") and len(parts) < len(combo.split("+")):
        parts.append("+")
    if not parts:
        return None
    *mods, key = parts
    for mod in mods:
        if (bit := QT_MODS.get(mod.lower())) is None:
            return None
        code |= bit
    key = key.lower()
    if key in QT_KEYS:
        return code | QT_KEYS[key]
    if len(key) == 1:
        return code | ord(key.upper())
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 35:
        return code | (0x01000030 + int(key[1:]) - 1)
    return None


def _accel(method: str, *args: str) -> str:
    """Вызов к kglobalaccel. Его держит KWin, и разговаривать с ним можно только по шине."""
    cmd = ["gdbus", "call", "--session", "--dest", "org.kde.kglobalaccel",
           "--object-path", "/kglobalaccel", "--method", f"org.kde.KGlobalAccel.{method}", *args]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout.strip() if p.returncode == 0 else ""


def shortcut_owners(code: int) -> list[tuple]:
    """Кто сейчас держит эту клавишу: список (action, friendly, component, …, keys, defaults)."""
    import ast

    out = _accel("getGlobalShortcutsByKey", str(code))
    try:
        got = ast.literal_eval(out)
    except (ValueError, SyntaxError):
        return []
    return list(got[0]) if got and isinstance(got[0], list) else []


SHORTCUT_BACKUP = config.DATA_DIR / "backup" / "shortcuts.json"


def _remember_shortcut(component: str, action: str, comp_friendly: str, friendly: str, keys: list) -> None:
    """Записать, что было у соседа ДО того, как мы отобрали клавишу (Р2-44): без этого удаление
    оставляло Meta и Alt+Space пустыми — ни меню Plasma, ни KRunner. Пишем только первое «было»:
    второй запуск установщика увидел бы уже обеднённый список и затёр бы правду."""
    try:
        saved = json.loads(SHORTCUT_BACKUP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    key = f"{component}/{action}"
    if key in saved:
        return
    saved[key] = {"component": component, "action": action, "comp_friendly": comp_friendly,
                  "friendly": friendly, "keys": [int(k) for k in keys]}
    SHORTCUT_BACKUP.parent.mkdir(parents=True, exist_ok=True)
    SHORTCUT_BACKUP.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")


def restore_shortcuts() -> list[str]:
    """Вернуть соседям клавиши, которые мы у них забирали. Нет записи (ставили до этой версии) — ничего
    не угадываем: наши собственные сочетания снимает `setup-hotkey.sh --remove`, чужих не трогаем."""
    try:
        saved = json.loads(SHORTCUT_BACKUP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    back = []
    for row in saved.values():
        keys = "@ai [" + ", ".join(str(k) for k in row["keys"]) + "]"
        _accel("setShortcut", f"['{row['component']}','{row['action']}','{row['comp_friendly']}','{row['friendly']}']",
               keys, "4")
        back.append(row["friendly"] or row["component"])
    SHORTCUT_BACKUP.unlink(missing_ok=True)
    return back


def free_key(combo: str, keep: str) -> list[str]:
    """Отобрать клавишу у всех, кроме `keep`. Возвращает, у кого отобрали."""
    code = key_code(combo)
    if code is None:
        return []
    taken = []
    for owner in shortcut_owners(code):
        action, friendly, component, comp_friendly = owner[0], owner[1], owner[2], owner[3]
        if component == keep:
            continue
        rest = [k for k in owner[6] if k != code]
        _remember_shortcut(component, action, comp_friendly, friendly, owner[6])
        # Убираем одну клавишу, остальные оставляем: у KRunner их три, и Alt+F2 должен остаться.
        #
        # Порядок в actionId — [составляющая, действие, её подпись, его подпись], и он не
        # украшение: с переставленными подписями kglobalaccel молча ничего не делает и отвечает
        # успехом. Так голая Meta осталась за plasmashell при отчёте «клавиша наша».
        keys = "@ai [" + ", ".join(str(k) for k in rest) + "]"
        _accel("setShortcut", f"['{component}','{action}','{comp_friendly}','{friendly}']", keys, "4")
        taken.append(friendly or component)
    return taken


def claim_key(combo: str, component: str, friendly: str) -> None:
    """Повесить клавишу на нашу запись живьём — иначе она сработает только после перезахода."""
    code = key_code(combo)
    if code is not None:
        _accel("setShortcut", f"['{component}','_launch','{friendly}','{friendly}']",
               f"@ai [{code}]", "4")


def key_is_ours(combo: str, component: str) -> bool:
    """Держим ли мы эту клавишу на самом деле. Единственная проверка, которой стоит верить:
    записи в файле хватает ровно до первого соседа, который занял ту же клавишу."""
    code = key_code(combo)
    return code is not None and any(o[2] == component for o in shortcut_owners(code))


def hotkeys() -> dict:
    """Что сейчас назначено. `extra` — вторая клавиша «говорить» (кнопка мыши)."""
    if config.WINDOWS:  # заданы в island/host.py (WIN_HOTKEYS); меню звало нажать Meta+J, которой там нет
        return {"talk": "Win+J", "type": "Alt+Space", "apps": "Alt+Space", "extra": ""}
    out = {}
    for name, _, _ in HOTKEYS:
        keys = _shortcut(_hotkey_id(name)) or [""]
        out[name] = keys[0]
        if name == "talk":
            out["extra"] = keys[1] if len(keys) > 1 else ""
    return out


_HOTKEYS_CACHE: dict = {"value": {}, "at": 0.0, "busy": False}


def refresh_hotkeys() -> dict:
    """Прочитать клавиши заново (два десятка запусков kreadconfig6, 150–600 мс) и запомнить."""
    try:
        value = hotkeys()
    except (OSError, subprocess.SubprocessError):
        value = _HOTKEYS_CACHE["value"]
    _HOTKEYS_CACHE.update(value=value, at=time.monotonic(), busy=False)
    return value


def hotkeys_cached(max_age: float = 120.0) -> dict:
    """Клавиши из памяти — для снимка настроек, который уходит на каждый шаг ползунка громкости прямо в
    цикле событий демона (Р-31). Протухшее обновляется в фоне, отвечаем тем, что есть; `set_hotkeys`
    сбрасывает срок, потому что только оно меняет клавиши."""
    c = _HOTKEYS_CACHE
    if not c["busy"] and time.monotonic() - c["at"] > max_age:
        c["busy"] = True
        import threading
        threading.Thread(target=refresh_hotkeys, daemon=True, name="hotkeys").start()
    return c["value"]


def hotkey_list() -> list[dict]:
    """Таблица для настроек: имя, подпись, что назначено, что было бы по умолчанию и — главное —
    держим ли мы эту клавишу на самом деле. Запись в файле ничего не значит, если её занял сосед."""
    now = hotkeys()
    out = []
    for name, label, default in HOTKEYS:
        key = now.get(name, "")
        out.append({"name": name, "label": label, "key": key, "default": default,
                    "live": bool(key) and key_is_ours(key, _hotkey_id(name)),
                    "taken_by": [o[1] for o in shortcut_owners(key_code(key) or 0)
                                 if o[2] != _hotkey_id(name)] if key else []})
    return out


def set_hotkeys(*args: str | None, **named: str | None) -> dict:
    """Назначить клавиши. Не названное остаётся как было, пустая строка — снять клавишу.

    Позиционные аргументы приняты ради старого порядка (talk, extra, cancel, type, yes, no):
    его ждут `justday hotkey` и настройки островка."""
    order = ("talk", "extra", "cancel", "type", "yes", "no")
    given = {name: value for name, value in zip(order, args) if value is not None}
    given.update({k: v for k, v in named.items() if v is not None})
    now = hotkeys()
    argv: list[str] = []
    for name, _, default in HOTKEYS:
        value = given.get(name, now.get(name) or default)
        argv += [f"--{name}", value]
    argv += ["--extra", given.get("extra", now.get("extra", ""))]
    script = config.REPO_DIR / "scripts" / "setup-hotkey.sh"
    p = subprocess.run([str(script), *argv], capture_output=True, text=True)

    # Скрипт написал файлы и создал записи. Теперь самое важное: убедиться, что клавиша
    # действительно наша. Занята кем-то — отобрать и повесить заново, иначе привязка есть только
    # на бумаге, а нажатие уходит соседу.
    # Клавиша, которая уже наша, — не трогается вовсе. Это не экономия: у «говорить» их две
    # (Meta+J и F19 с кнопки мыши), и переустановка одной стёрла бы вторую.
    taken: dict[str, list[str]] = {}
    live: dict[str, bool] = {}
    # Скрипт снимает и вешает записи заново, и пока KWin это переваривает, он честно отвечает
    # «клавиша ничья». Ждём, пока уляжется, а не спрашиваем сразу: иначе проверка соврёт про всё.
    first = next(((n, given.get(n, now.get(n) or d), _hotkey_id(n))
                  for n, _, d in HOTKEYS if given.get(n, now.get(n) or d)), None)
    for _ in range(20):
        if first is None or key_is_ours(first[1], first[2]):
            break
        time.sleep(0.25)

    for name, label, default in HOTKEYS:
        key = given.get(name, now.get(name) or default)
        if not key:
            continue
        component = _hotkey_id(name)
        # Always strip co-owners first (KRunner shares Alt+Space; plasmashell Meta). Skipping
        # free_key when we already appear in the owner list left the neighbour holding the key
        # and `hotkey get` showed ✔ ← занято. Do not claim_key if we already own it: talk has
        # two chords (Meta+J + mouse F19) and reclaiming one would wipe the other.
        if (was := free_key(key, component)):
            taken[key] = was
        if key_is_ours(key, component):
            live[name] = True
            continue
        claim_key(key, component, f"JustDay: {label.lower()}")
        live[name] = key_is_ours(key, component)
    _HOTKEYS_CACHE["at"] = 0.0
    return {"ok": p.returncode == 0, "output": (p.stdout + p.stderr).strip(),
            "taken_from": taken, "live": live, **hotkeys()}


_SET_LOCK = threading.Lock()   # два ползунка подряд — две записи в один файл: читать-менять-писать по очереди


def set_setting(key: str, text: str):
    """Записать одну настройку `section.key = text`, приведя текст к типу, который у неё уже есть.

    Общая для `justday config set` и для команды сокета `config_set`: настройки из окна острова раньше шли
    запуском процесса `justday` (Python с импортом пакета на каждый щелчок ползунка); теперь их принимает
    демон. Возвращает записанное значение."""
    if not re.fullmatch(r"[A-Za-z_][\w-]*(\.[A-Za-z_][\w-]*)+", key):   # ключ идёт строкой в TOML: без переводов строк и кавычек
        raise ValueError(f"плохой ключ настройки: {key!r}")
    with _SET_LOCK:
        return _set_setting(key, text)


def _set_setting(key: str, text: str):
    section, name = key.rsplit(".", 1)
    old = config.load()
    for part in key.split("."):
        old = old.get(part) if isinstance(old, dict) else None
    value: object = text
    if isinstance(old, bool):
        value = text.lower() in ("1", "true", "yes", "on", "да")
    elif isinstance(old, int):
        value = int(text)
    elif isinstance(old, float):
        value = float(text)
    elif isinstance(old, list):
        value = [x.strip() for x in text.split(",") if x.strip()]
    elif old is None:  # ключ, которого ещё нет в файле: число остаётся числом, а не строкой
        if text.lower() in ("true", "false"):
            value = text.lower() == "true"
        elif re.fullmatch(r"-?\d+", text):
            value = int(text)
        elif re.fullmatch(r"-?\d+\.\d+", text):
            value = float(text)
    if old != value:
        _remember_change(key, old, value)
    config.set_value(section, name, value)
    if section == "island" and name == "show_osd":
        from . import notifications as notif
        notif.sync_plasma_osd(show_osd=bool(value))
    return value


# Журнал изменённых настроек: Джарвису разрешено менять обратимое без вопроса (9 нояб.), а «обратимое»
# значит, что вернуть можно одной фразой «верни как было». Для этого нужно помнить прежнее значение.
CHANGES_FILE = config.STATE_DIR / "settings-changes.jsonl"
CHANGES_KEEP = 200


def _remember_change(key: str, old, new) -> None:
    CHANGES_FILE.parent.mkdir(parents=True, exist_ok=True)
    lines = CHANGES_FILE.read_text(encoding="utf-8").splitlines() if CHANGES_FILE.exists() else []
    lines.append(json.dumps({"at": time.time(), "key": key, "old": old, "new": new}, ensure_ascii=False))
    CHANGES_FILE.write_text("\n".join(lines[-CHANGES_KEEP:]) + "\n", encoding="utf-8")


def undo_setting() -> dict | None:
    """Вернуть последнюю изменённую настройку к прежнему значению. Сама отмена в журнал не пишется:
    иначе вторая отмена подряд вернула бы первую, а не шла глубже."""
    with _SET_LOCK:
        if not CHANGES_FILE.exists():
            return None
        lines = CHANGES_FILE.read_text(encoding="utf-8").splitlines()
        while lines:
            entry = json.loads(lines.pop())
            if entry.get("old") is None:
                continue   # ключа раньше не было: «вернуть» нечего, идём к предыдущему
            section, name = entry["key"].rsplit(".", 1)
            config.set_value(section, name, entry["old"])
            CHANGES_FILE.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            return entry
        CHANGES_FILE.write_text("", encoding="utf-8")
        return None


def claude_signed_in() -> bool | None:
    """Вошёл ли человек в Claude Code. None — claude не установлен или не ответил.
    Почту и тариф из ответа не берём: островку нужно только «да/нет»."""
    exe = shutil.which("claude")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "auth", "status", "--json"], capture_output=True, text=True, timeout=10)
        return bool(json.loads(r.stdout or "{}").get("loggedIn"))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def models() -> dict:
    b = config.load()["brain"]
    out = []
    for name, p in providers.PROVIDERS.items():
        has_key = True if not p.get("secret") else bool(providers.secret_get(p["secret"]))
        item = {"id": name, "desc": p["desc"], "needs_key": bool(p.get("secret")), "has_key": has_key,
                "suggested": MODELS.get(name, [])}
        if p.get("cloud_signin"):
            item["account"] = providers.cloud_account()
        if name == "claude":
            item["claude_login"] = claude_signed_in()
        out.append(item)
    return {"current": {"provider": b.get("provider", "claude"), "model": b["model"], "base_url": b.get("base_url", ""),
                        "effort": b.get("effort", "low")}, "providers": out}


def local_models() -> list[str]:
    """Модели на этой видеокарте. Раньше их спрашивали у `ollama list` без $HOME — тот падал,
    и список в настройках «Локальная» был пуст у всех (29 дек.)."""
    import urllib.request

    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=5) as r:
            names = [str(m.get("name") or "") for m in json.load(r).get("models") or []]
    except (OSError, ValueError):
        return []
    # Модели с Hugging Face (`ollama pull hf.co/…`) раньше прятались, и свою скачанную нейросеть
    # нельзя было ни выбрать, ни запустить голосом. `…:cloud` идут на ollama.com, не на эту карту.
    return [n.removesuffix(":latest") for n in names if n and not n.endswith("cloud")]


# Семейство GGUF → встроенный в Ollama разборщик. Шаблон, вшитый в GGUF с Hugging Face, у qwen3.5
# падает на системном сообщении Claude Code («System message must be at the beginning», 29 дек.),
# а встроенный разборщик это умеет и ещё понимает вызовы инструментов.
# ponytail: только известное сломанное семейство; новое добавлять, когда сломается.
RENDERERS = {"qwen35": "qwen3.5"}


def ready_local(model: str) -> str:
    """Имя, под которым `model` годится в мозг: она сама или её копия со встроенным разборщиком.

    Копия делается один раз (`ollama create`, веса не копируются) и зовётся `<имя>-justday`."""
    import urllib.request

    def show(name: str) -> dict:
        req = urllib.request.Request("http://127.0.0.1:11434/api/show", data=json.dumps({"model": name}).encode(),
                                     method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.load(r)

    try:
        info = show(model)
    except (OSError, ValueError):
        return model
    renderer = RENDERERS.get((info.get("details") or {}).get("family", ""))
    mf = info.get("modelfile") or ""
    if not renderer or "\nRENDERER " in "\n" + mf:
        return model
    fixed = model.split("/")[-1].replace(":", "-").lower() + "-justday"
    try:
        show(fixed)
        return fixed
    except (OSError, ValueError):
        pass
    keep = [line for line in mf.splitlines() if line.startswith(("FROM ", "SYSTEM ", "PARAMETER "))]
    body = "\n".join([*keep, "TEMPLATE {{ .Prompt }}", f"RENDERER {renderer}", f"PARSER {renderer}"]) + "\n"
    ollama = config.SHARED_DATA / "ollama" / "bin" / "ollama"
    with tempfile.NamedTemporaryFile("w", suffix=".Modelfile", delete=False) as f:
        f.write(body)
    try:
        p = subprocess.run([str(ollama), "create", fixed, "-f", f.name], capture_output=True, text=True,
                           env={**os.environ, "OLLAMA_HOST": "127.0.0.1:11434"}, timeout=300)
    finally:
        os.unlink(f.name)
    return fixed if p.returncode == 0 else model


def memory_files() -> dict:
    from .brain import BRAIN_DIR
    from .cli import memory_dir

    mem = memory_dir()
    files = []
    for f in sorted(mem.glob("*.md")) if mem.exists() else []:
        if f.name in ("MEMORY.md", "ДОЛГАЯ.md"):  # указатели, а не записи
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        body = text.split("---", 2)[-1].strip() if text.startswith("---") else text
        desc = next((l.split(":", 1)[1].strip() for l in text.splitlines() if l.startswith("description:")), "")
        files.append({"file": str(f), "name": f.stem, "description": desc, "body": body[:600]})
    journal = config.EVENTS_FILE
    # Сколько строк указателя уходит в каждый разговор — без этого порог в настройках был бы числом
    # ни о чём: не видно, далеко ли до него.
    index = mem / "MEMORY.md"
    index_lines = sum(1 for ln in index.read_text(encoding="utf-8", errors="replace").splitlines()
                      if ln.strip().startswith("-")) if index.exists() else 0
    return {"dir": str(mem), "profile": str(BRAIN_DIR / "CLAUDE.md"), "files": files, "index_lines": index_lines,
            "journal": str(journal), "journal_kb": round(journal.stat().st_size / 1024) if journal.exists() else 0}


def new_memory(title: str, text: str) -> dict:
    """A note the user writes by hand, in Claude Code's auto-memory format (+ index line in MEMORY.md)."""
    import re
    import time

    from .cli import memory_dir

    mem = memory_dir()
    mem.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9а-яё]+", "-", title.lower()).strip("-")[:40] or f"note-{int(time.time())}"
    path = mem / f"user_{slug}.md"
    path.write_text(f"---\nname: {slug}\ndescription: {title}\nmetadata:\n  type: user\n---\n\n{text.strip()}\n",
                    encoding="utf-8")
    index = mem / "MEMORY.md"
    line = f"- [{title}]({path.name}) — добавлено вручную в настройках"
    old = index.read_text(encoding="utf-8") if index.exists() else ""
    if path.name not in old:
        index.write_text(old.rstrip("\n") + ("\n" if old else "") + line + "\n", encoding="utf-8")
    return {"ok": True, "file": str(path)}


def trash(path: str) -> dict:
    """Move to the desktop trash (recoverable) — used for "forget" actions."""
    p = Path(path)
    if not p.exists():
        return {"ok": False, "error": "нет файла"}
    r = subprocess.run(["gio", "trash", str(p)], capture_output=True, text=True)
    return {"ok": r.returncode == 0, "error": r.stderr.strip()}


def forget_memory(path: Path) -> dict:
    """Trash a memory note and drop its line from the MEMORY.md index, so the model is not pointed at a missing file."""
    r = trash(str(path))
    for index in (path.parent / "MEMORY.md", path.parent / "ДОЛГАЯ.md"):  # строка могла уехать в долгую
        if not (r["ok"] and index.exists()):
            continue
        lines = index.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = [line for line in lines if f"]({path.name})" not in line]
        if len(kept) != len(lines):
            index.write_text("".join(kept), encoding="utf-8")
    return r


def _autostart_windows(state: str | None) -> dict:
    """Автозапуск на Windows — значение в ключе Run пользователя (HKCU): без прав администратора, и его же убирает удаление."""
    import sys
    import winreg

    path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
        if state == "on":
            winreg.SetValueEx(k, "JustDay", 0, winreg.REG_SZ, f'"{sys.executable}"')
        elif state == "off":
            try:
                winreg.DeleteValue(k, "JustDay")
            except FileNotFoundError:
                pass
        try:
            winreg.QueryValueEx(k, "JustDay")
            return {"enabled": True}
        except FileNotFoundError:
            return {"enabled": False}


def autostart(state: str | None = None) -> dict:
    if config.WINDOWS:
        return _autostart_windows(state)
    units = [u for u in SERVICES if (Path.home() / ".config/systemd/user" / u).exists()]
    if state in ("on", "off"):
        subprocess.run(["systemctl", "--user", "enable" if state == "on" else "disable", *units], capture_output=True)
    enabled = subprocess.run(["systemctl", "--user", "is-enabled", "justday.service"], capture_output=True, text=True).stdout.strip()
    return {"enabled": enabled == "enabled"}


def services() -> list[dict]:
    if config.WINDOWS:  # служб systemd там нет; демона будит сам островок
        return []
    out = []
    for u in SERVICES:
        state = subprocess.run(["systemctl", "--user", "is-active", u], capture_output=True, text=True).stdout.strip()
        out.append({"unit": u, "active": state == "active", "state": state})
    return out


def doctor() -> list[dict]:
    from . import cli

    results = []
    for name, fn in cli.TESTS.items():
        if name in ("llm", "mcp", "mic", "tts", "stt"):  # slow, model-loading or billed checks stay in the terminal doctor
            continue
        try:
            results.append({"name": name, "ok": True, "detail": fn() or ""})
        except Exception as e:
            results.append({"name": name, "ok": False, "detail": str(e)})
    return results


def about() -> dict:
    claude = shutil.which(config.load()["brain"]["claude_cli"])
    cv = subprocess.run([claude, "--version"], capture_output=True, text=True).stdout.strip() if claude else ""
    return {"version": app_version(), "repo": str(config.REPO_DIR), "claude": cv,
            "manual": str(config.REPO_DIR / "docs" / "MANUAL.md"), "config": str(config.CONFIG_FILE)}


def overview() -> dict:
    """Everything the Settings window shows on open, in one call."""
    cfg = config.load()
    return {"config": cfg, "voices": voices(), "devices": audio_devices(), "hotkeys": hotkeys(), "models": models(),
            "local_models": local_models(), "mail_password": bool(providers.secret_get("mail")),
            "calendar": len(__import__("justday.calendar_lane", fromlist=["urls"]).urls()),
            "memory": memory_files(), "autostart": autostart(), "services": services(), "about": about(),
            "guard": guard(), "filin": __import__("justday.filin", fromlist=["control"]).control()}


GUARD_UNIT = "justday-guard.service"


def guard(action: str = "status") -> dict:
    """Предупреждение перед выключением компьютера.

    Служба ничего не рисует сама: она берёт у logind блокирующую задержку, и окно выхода
    KDE показывает её причину вместе с кнопкой «всё равно выключить». Поэтому включение —
    это ровно enable/disable пользовательской службы."""
    if config.WINDOWS:  # logind и systemd там нет; без этой строки падало всё окно настроек
        return {"on": False, "unit": GUARD_UNIT, "state": "unsupported"}
    unit_dir = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd/user"
    if action in ("on", "off"):
        if action == "on":
            unit_dir.mkdir(parents=True, exist_ok=True)
            (unit_dir / GUARD_UNIT).write_text(
                (config.REPO_DIR / "systemd" / GUARD_UNIT).read_text(encoding="utf-8"), encoding="utf-8")
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=20)
        subprocess.run(["systemctl", "--user", "enable" if action == "on" else "disable", "--now", GUARD_UNIT],
                       capture_output=True, timeout=30)
    state = subprocess.run(["systemctl", "--user", "is-active", GUARD_UNIT],
                           capture_output=True, text=True, timeout=10).stdout.strip()
    return {"on": state == "active", "unit": GUARD_UNIT, "state": state}
