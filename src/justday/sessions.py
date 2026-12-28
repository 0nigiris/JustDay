"""Живые сессии Claude Code: что каждая из них делает прямо сейчас.

Зачем. Сейчас островок говорит «Клод работает ×3» — и это всё, что человек знает о трёх сессиях,
которые в этот момент правят его файлы. Три работают, одна, может быть, застряла, другая делает не
то, — не видно ничего. «Работает» — это не сведения, это только обещание, что что-то происходит.

Поэтому здесь берётся то, что и так лежит на диске: Claude Code ведёт стенограмму каждой сессии
построчно, и в ней видно каждый вызов инструмента. Хвоста в несколько сотен строк хватает, чтобы
сказать, что сессия читает, что правит и что запускает.

Два решения, которые стоит объяснить.

Читаем **хвост**, а не файл: стенограмма растёт до десятков мегабайт, и читать её целиком ради
последней строки — это десятая доля секунды на каждую сессию и ничего взамен.

Показываем **глаголами**, а не именами инструментов. «Read» и «Edit» — слова для того, кто писал
агента; человеку нужно «читает» и «правит», и он должен понимать их, ни разу не открыв документацию.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

HOME = Path.home()
TAIL_BYTES = 256 * 1024      # хвост стенограммы: сотни строк, доли миллисекунды
MAX_STEPS = 12

# Инструмент → что он значит по-человечески. Чего нет в таблице, показывается своим именем: соврать
# тут хуже, чем признаться, что мы такого не знаем.
VERBS = {
    "Read": ("читает", "file_path"),
    "Edit": ("правит", "file_path"),
    "Write": ("пишет", "file_path"),
    "NotebookEdit": ("правит", "notebook_path"),
    "Bash": ("запускает", "command"),
    "Grep": ("ищет", "pattern"),
    "Glob": ("ищет файлы", "pattern"),
    "WebFetch": ("смотрит", "url"),
    "WebSearch": ("ищет в сети", "query"),
    "Task": ("поручает", "description"),
    "TodoWrite": ("планирует", ""),
    "AskUserQuestion": ("спрашивает", ""),
}


def _short(value: str, limit: int = 70) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _pretty(name: str, args: dict) -> dict:
    verb, key = VERBS.get(name, (name.lower(), ""))
    what = args.get(key, "") if key else ""
    if key and key.endswith("path"):
        # Путь целиком в строку не влезает и не нужен: человек узнаёт свой файл по имени.
        what = os.path.basename(str(what)) or str(what)
    return {"verb": verb, "what": _short(what), "tool": name}


def _tail(path: Path) -> list[str]:
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            if size > TAIL_BYTES:
                fh.seek(size - TAIL_BYTES)
                fh.readline()          # первая строка после прыжка почти наверняка обрезана
            return fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def fingerprint() -> tuple[int, int]:
    """(сколько стенограмм, когда менялась последняя). Дёшево: только `stat`, без чтения и без `claude agents`.

    Сессия что-то сделала — стенограмма выросла, появилась новая — число изменилось. Пока отпечаток тот же,
    перечитывать список незачем: так демон перестал каждые две секунды запускать `claude agents --json`."""
    count = newest = 0
    for path in (HOME / ".claude" / "projects").glob("*/*.jsonl"):
        try:
            newest = max(newest, path.stat().st_mtime_ns)
        except OSError:
            continue
        count += 1
    return count, newest


def steps_of(session_id: str) -> list[dict]:
    """Последние шаги сессии, от старых к новым."""
    hits = list((HOME / ".claude" / "projects").glob(f"*/{session_id}.jsonl"))
    if not hits:
        return []
    out: list[dict] = []
    for line in _tail(max(hits, key=lambda p: p.stat().st_mtime)):
        if '"tool_use"' not in line:
            continue
        try:
            msg = (json.loads(line).get("message") or {}).get("content")
        except ValueError:
            continue
        if not isinstance(msg, list):
            continue
        for c in msg:
            if isinstance(c, dict) and c.get("type") == "tool_use":
                out.append(_pretty(str(c.get("name", "")), c.get("input") or {}))
    return out[-MAX_STEPS:]


ASKING_TOOLS = ("AskUserQuestion", "ExitPlanMode")
# Правка файла выполняется мгновенно: если результата нет дольше этого, Claude Code ждёт разрешения. Для Bash так
# сказать нельзя — команда может просто идти долго.
EDIT_TOOLS = ("Edit", "Write", "NotebookEdit")
PERMISSION_AFTER = 15.0


def _stamp(line_obj: dict) -> float:
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(line_obj.get("timestamp", "")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def asking(session_id: str) -> str:
    """Название вопроса, на который сессия ждёт ответа, или "".

    Сессия, которая молча стоит с вопросом, в списке горела «работает»: вызов AskUserQuestion без
    tool_result после него — это не работа, а ожидание человека."""
    hits = list((HOME / ".claude" / "projects").glob(f"*/{session_id}.jsonl"))
    if not hits:
        return ""
    pending: dict[str, tuple[str, float]] = {}
    for line in _tail(max(hits, key=lambda p: p.stat().st_mtime)):
        if '"tool_use' not in line:
            continue
        try:
            obj = json.loads(line)
            content = (obj.get("message") or {}).get("content")
        except ValueError:
            continue
        for c in content if isinstance(content, list) else []:
            if not isinstance(c, dict):
                continue
            if c.get("type") == "tool_use":
                pending[str(c.get("id", ""))] = (str(c.get("name", "")), _stamp(obj))
            elif c.get("type") == "tool_result":
                pending.pop(str(c.get("tool_use_id", "")), None)
    now = time.time()
    return next((n for n, at in reversed(pending.values())
                 if n in ASKING_TOOLS or (n in EDIT_TOOLS and at and now - at > PERMISSION_AFTER)), "")


# Почему сессия встала, по-человечески. Claude Code пишет обрыв в стенограмму сам (`isApiErrorMessage`), а
# `claude agents` показывает такую сессию просто «idle» — неотличимо от закончившей работу.
FAILED = {
    "rate_limit": "упёрлась в лимит",
    "authentication_failed": "не вошла — нужен вход",
    "server_error": "оборвалась на ошибке сервера",
    "invalid_request": "запрос отклонён",
}


def failed(session_id: str) -> str:
    """Почему сессия остановилась на ошибке API, или "" — если не на ней.

    Считается только последняя запись разговора: ошибка, после которой человек уже написал дальше,
    — история, а не нынешнее состояние."""
    hits = list((HOME / ".claude" / "projects").glob(f"*/{session_id}.jsonl"))
    if not hits:
        return ""
    for line in reversed(_tail(max(hits, key=lambda p: p.stat().st_mtime))):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if obj.get("type") not in ("user", "assistant"):
            continue
        if not obj.get("isApiErrorMessage"):
            return ""
        why = FAILED.get(str(obj.get("error") or ""), "остановилась на ошибке")
        content = (obj.get("message") or {}).get("content")
        text = str((content[0] or {}).get("text", "")) if isinstance(content, list) and content else str(content or "")
        # «resets 2:30am» — единственное в тексте, что человеку нужно: когда можно продолжить.
        when = text.split("resets", 1)[1].split("(")[0].strip() if "resets" in text else ""
        return f"{why} · до {when}" if when else why
    return ""


def _parent(pid: int) -> int:
    try:
        # Имя процесса в скобках может содержать пробелы и скобки — поля считаем после последней «)».
        return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def window_of(pid: int, windows: list[dict]) -> str:
    """Окно, в котором идёт сессия: идём от процесса `claude` вверх по родителям до того, у кого есть окно.

    Окно принадлежит терминалу, а не `claude`: между ними оболочка, а то и две. Сессия в tmux или
    запущенная фоном окна не имеет — тогда "" и честное «окна нет», а не чужое окно."""
    owners = {int(w["pid"]): str(w["id"]) for w in windows if w.get("pid")}
    for _ in range(16):
        if pid <= 1:
            return ""
        if pid in owners:
            return owners[pid]
        pid = _parent(pid)
    return ""


def tmux_of(pid: int) -> tuple[str, str]:
    """(сокет, сессия) tmux, в которой идёт `claude`, или ("", "").

    Фоновые сессии (`claude-session@V1`) живут каждая на своём сокете `-L claude-V1` без окна.
    Щелчок по такой работе раньше упирался в «окна нет» и молча ничего не делал — а подключиться
    к ней можно всегда. Сокеты перебираем все: имя сервиса по процессу не угадать."""
    root = Path(os.environ.get("TMUX_TMPDIR") or "/tmp") / f"tmux-{os.getuid()}"
    chain = {pid}
    for _ in range(4):
        pid = _parent(pid)
        chain.add(pid)
    try:
        socks = sorted(p.name for p in root.iterdir())
    except OSError:
        return "", ""
    for sock in socks:
        try:
            out = subprocess.run(["tmux", "-L", sock, "list-panes", "-a", "-F", "#{pane_pid} #{session_name}"],
                                 capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        for line in out.splitlines():
            ppid, _, name = line.partition(" ")
            if ppid.isdigit() and int(ppid) in chain:
                return sock, name
    return "", ""


def model_of(session_id: str) -> str:
    """opus | sonnet | haiku | "" — по последнему ответу ассистента в хвосте стенограммы."""
    hits = list((HOME / ".claude" / "projects").glob(f"*/{session_id}.jsonl"))
    if not hits:
        return ""
    for line in reversed(_tail(max(hits, key=lambda p: p.stat().st_mtime))):
        if '"model"' not in line:
            continue
        try:
            name = str((json.loads(line).get("message") or {}).get("model", "")).lower()
        except ValueError:
            continue
        for fam in ("opus", "sonnet", "haiku", "fable"):
            if fam in name:
                return fam
    return ""


def live(claude: str = "claude") -> list[dict]:
    """Все сессии Claude Code на этой машине и чем каждая занята.

    Своя сессия мозга тоже здесь: она такая же сессия, и прятать её значило бы врать о том, что
    происходит на машине.
    """
    try:
        # Без --all: нас занимает то, что работает сейчас. Законченные сессии остаются в
        # стенограммах и в `justday claude result`, а в живом списке им место ровно до тех пор,
        # пока они живы, — иначе через неделю там будут сотни строк из позапрошлого вторника.
        from . import workers

        agents = workers.agents(include_done=False, claude=claude, timeout=15)
    except (OSError, subprocess.SubprocessError, ValueError):
        return []

    now = time.time()
    out = []
    for a in agents:
        sid = str(a.get("sessionId") or "")
        if not sid:
            continue
        steps = steps_of(sid)
        waits = asking(sid)
        broke = "" if waits else failed(sid)
        started = float(a.get("startedAt") or 0) / 1000
        out.append({
            "id": sid,
            "short": sid[:8],
            "name": a.get("name") or "",
            "cwd": str(a.get("cwd") or ""),
            "where": os.path.basename(str(a.get("cwd") or "")) or "/",
            "status": a.get("status") or "",
            "busy": a.get("status") == "busy" and not waits and not broke,
            "waiting": bool(waits),
            "failed": broke,
            "pid": a.get("pid"),
            "model": model_of(sid),
            "minutes": round((now - started) / 60, 1) if started else 0,
            "now": steps[-1] if steps else None,
            "steps": steps,
        })
    # Ждущие человека первыми, за ними вставшие на ошибке, потом занятые: про них и спрашивают.
    out.sort(key=lambda s: (not s["waiting"], not s["failed"], not s["busy"], -s["minutes"]))
    return out


LIMITS_FILE = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "justday" / "claude-limits.json"


def limits(now: float | None = None) -> str:
    """Сколько лимита подписки потрачено — то, что последней видела статусная строка (`statusline.py`).

    Окно, чей сброс уже прошёл, не показываем: «5 ч — 97%» со вчерашнего вечера пугало бы зря,
    а свежих чисел до первого ответа модели просто нет."""
    now = time.time() if now is None else now
    try:
        got = json.loads(LIMITS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    parts = []
    for key, name in (("five_hour", "5 ч"), ("seven_day", "неделя")):
        w = got.get(key) if isinstance(got, dict) else None
        if not isinstance(w, dict) or float(w.get("resets_at") or 0) <= now:
            continue
        part = f"{name} — {round(float(w.get('used') or 0))}%"
        if key == "five_hour":
            part += time.strftime(" (сброс в %H:%M)", time.localtime(float(w["resets_at"])))
        parts.append(part)
    return "Лимит Claude: " + " · ".join(parts) if parts else ""
