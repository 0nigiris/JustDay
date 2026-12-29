"""The reasoning core: one long-lived Claude Code session driven through the Claude Agent SDK.

Claude Code already provides the agent loop, tools (shell, files, web), MCP, skills, memory,
permissions (auto-mode classifier), sessions and compaction. This module only:
  * starts/resumes that session with JustDay's persona, plugin and settings,
  * streams its output to the voice layer (text → speech, tool calls → log/notifications),
  * routes permission prompts to the user (voice/notification approval),
  * supports interrupting a turn.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from . import chats, config, dispatch, events, kde, providers
from . import persona as persona_mod
from .i18n import lang, t

# Персона написана для KDE: на Windows мозг тянулся бы к wpctl, qdbus и kwin, которых там нет.
WINDOWS_NOTE = """

## Windows
Это Windows, не Linux: wpctl, playerctl, qdbus, kwin, systemctl и notify-send здесь нет. Окна,
громкость, программы, поиск, уведомления — через `justday …` (это JustDay.exe, команды те же);
остальное — PowerShell. Окна: `justday windows list|focus|minimize|close ЗАПРОС`.
Экран и руки: `justday screenshot` (активное окно; `--all` — все мониторы) даёт JPEG и пересчёт в
координаты экрана, потом `justday click X Y`, `justday keys ctrl+s`, `justday type "текст"`.
Открыть программу, файл или сайт — `justday launch ИМЯ` или `start "" "ПУТЬ_ИЛИ_ССЫЛКА"`.
Настройки системы — PowerShell (Set-ItemProperty, Get-NetAdapter, …) или `start ms-settings:РАЗДЕЛ`.
"""

log = logging.getLogger("justday.brain")

# Два разных места, их нельзя путать. BRAIN_DIR — данные человека: рабочая папка мозга, его профиль
# CLAUDE.md и ключ памяти Claude Code (~/.claude/projects/-home-…-justday-brain). Запусти мозг из
# папки пакета — и Джарвис проснётся без профиля и без памяти о человеке. BRAIN_PKG_DIR — то, что
# едет с программой: PERSONA, характеры, роли, settings.json.
BRAIN_DIR = config.DATA_DIR / "brain"
BRAIN_PKG_DIR = Path(__file__).parent / "brain"
QUERY_TIMEOUT_S = 30    # отправка реплики — запись в трубу процесса; дольше значит, что процесс уже не читает
CHANGED = "[Твой характер только что сменили."
STALL_POLL_S = 5        # как часто ход проверяет, жив ли поток


# What a model writes when it means "nothing to say": never read aloud (the daemon plays the "done" chime instead).
SILENCE = re.compile(
    r"^[\s\W]*(no (further )?(response|reply|answer)( is)?( requested| needed| required| necessary)?|"
    r"nothing (else )?to (say|add|report)|silen(ce|t)|end of turn|done|ok(ay)?|"
    r"ответ не (нужен|требуется)|без ответа|молча|нечего (сказать|добавить)|готово|ок)[\s\W]*$", re.I)


def describe_tool(name: str, inp: dict) -> str:
    """One-line human description of a tool call (for logs, notifications, approval prompts)."""
    if name == "Bash":
        return f"команда: {inp.get('command', '')}"  # approvals need the command exactly as it will run
    if name in ("Edit", "Write", "Read", "NotebookEdit"):
        return f"{name} {inp.get('file_path', '')}"
    if name.startswith("mcp__"):
        _, server, tool = name.split("__", 2)
        detail = inp.get("url") or inp.get("text") or inp.get("query") or inp.get("app") or ""
        return f"{server}: {tool} {str(detail)[:120]}".strip()
    if name in ("WebSearch", "WebFetch"):
        return f"{name} {inp.get('query') or inp.get('url', '')}"
    return name


# a whole script pasted into one Bash call: say what it is, not what it says
BASH_KINDS = ((re.compile(r"^\s*(python3?|uv run|uvx)\b.*-c\b", re.I), "Считаю в Python"),
              (re.compile(r"^\s*(python3?|uv run)\s+\S+\.py", re.I), "Запускаю скрипт"),
              (re.compile(r"^\s*(curl|wget|http)\b", re.I), "Запрашиваю из сети"),
              (re.compile(r"^\s*(yt-dlp|ffmpeg|ffprobe)\b", re.I), "Работаю с медиа"),
              (re.compile(r"^\s*git\b", re.I), "Гит"),
              (re.compile(r"^\s*(rg|grep|fd|find|plocate)\b", re.I), "Ищу в файлах"),
              (re.compile(r"^\s*(ls|cat|head|tail|sed|awk)\b", re.I), "Смотрю файлы"))


def one_line(text: str, limit: int = 90) -> str:
    """Anything shown on the island is one line: newlines collapse, long tails are cut."""
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


def _readable(text: str) -> bool:
    """Подпись на языке человека. Модель описывает команды сама и сбивается на английский:
    на русском островке стояло «Look at why Spectacle was excluded and the journal's tail»."""
    return bool(text) and (lang() != "ru" or bool(re.search("[а-яё]", text, re.I)))


def humanize_tool(name: str, inp: dict) -> str:
    """What the user sees in the Dynamic Island while a tool runs (describe_tool stays exact for approvals)."""
    from urllib.parse import urlparse

    tool = name.rsplit("__", 1)[-1]
    if name == "Bash":
        command = re.sub(r"^\s*cd\s+[^;&\n]+(;|&&|\n)\s*", "", str(inp.get("command", "")))  # «cd …;» дела не называет
        about = str(inp.get("description") or "")
        if _readable(about):
            return one_line(about)
        for rx, label in BASH_KINDS:  # a multi-line script is unreadable on one line: name it instead
            if rx.search(command) and (about or "\n" in command or len(command) > 90):
                return t(label)
        if about:
            return t("Выполняю команду")
        return one_line(command)
    if tool == "look":
        return t("Смотрю на экран") + (f": {inp['window']}" if inp.get("window") else "")
    if tool == "act":
        steps = inp.get("steps") or []
        typed = next((s[5:] for s in steps if s.startswith("type ")), "")
        if typed:
            return t("Печатаю «{text}»", text=typed[:60])
        ops = {s.split(" ", 1)[0] for s in steps}
        return t("Перетаскиваю" if "drag" in ops else "Нажимаю в окне" if ops & {"click", "double", "right"}
                 else "Нажимаю клавиши" if "key" in ops else "Действую в окне")
    if name.startswith("mcp__claude-in-chrome"):
        url = inp.get("url") or ""
        return t("Браузер: {what}", what=(urlparse(url).netloc or url) if url else tool.replace("_", " "))
    if name.startswith("mcp__plugin_justday_kwin"):
        return t({"list_windows": "Смотрю, какие окна открыты", "focus_window": "Переключаю окно",
                  "find_ui_elements": "Ищу кнопку", "accessibility_tree": "Изучаю окно"}.get(tool, "Управляю рабочим столом"))
    if name == "WebSearch":
        return t("Ищу в интернете: {q}", q=inp.get("query", ""))
    if name == "WebFetch":
        return t("Читаю {what}", what=urlparse(inp.get("url", "")).netloc)
    if name in ("Read", "Edit", "Write"):
        verb = {"Read": "Читаю {what}", "Edit": "Правлю {what}", "Write": "Пишу {what}"}[name]
        return t(verb, what=Path(inp.get("file_path", "")).name)
    if name in ("Grep", "Glob"):
        return t("Ищу в файлах")
    if name == "Skill":
        return t("Навык: {name}", name=inp.get("skill") or inp.get("name", ""))
    if name in ("Agent", "Task"):
        about = str(inp.get("description") or "")
        return t("Думаю глубже: {what}", what=about if _readable(about) else t("субагент"))
    return describe_tool(name, inp)


def _tool_search_env(mode: str) -> dict[str, str]:
    """on — схемы всегда по требованию, auto — на усмотрение Claude Code, off — все сразу."""
    if mode == "off":
        return {}
    return {"ENABLE_TOOL_SEARCH": "auto" if mode == "auto" else "1"}


def _window_env(window: int) -> dict[str, str]:
    """Потолок разговора: за 200 тысяч токенов начинается вдвое более дорогой тариф, а дойдя
    до потолка, Claude Code сжимает историю сам и разговор продолжается с короткого пересказа."""
    return {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(int(window))} if window else {}


LIVE_MIN = 60          # знаков, после которых текст уже не похож на «сейчас открою…»
LIVE_EVERY_S = 0.12    # чаще островку не нужно: глаз не успевает, а перерисовка стоит

class BrainError(RuntimeError):
    """Ход кончился ошибкой (лимит, отказ API). Раньше её текст возвращался как ответ и читался
    вслух — «You've hit your session limit», — а запасной поставщик не включался ни разу за месяц
    журнала: исключения не было, и роутеру не на что было реагировать (Р-6)."""


class Brain:
    def __init__(
        self,
        cfg: dict,
        on_text: Callable[[str], Awaitable[None]],
        approver: Callable[[str, str, bool], Awaitable[bool]],
        asker: Callable[[list[dict]], Awaitable[dict | None]],
        persist: bool = True,
        chat: bool = False,
        resume_id: str | None = None,
    ):
        self.cfg = cfg
        self.persist = persist          # False: a side session — never resumed, never remembered as «the» session
        self.chat = chat                # окно чата (Р2-42): разметка можно, голоса нет никогда
        self.resume_id = resume_id      # сессия этого чата, записанная в его файле
        self.request = ""               # what the current turn is about, for a side session to be told
        self.tool_label = ""            # the tool it is running now, in words
        self._tool_since: float | None = None
        self.on_text = on_text
        self.approver = approver
        self.asker = asker
        self.client: ClaudeSDKClient | None = None
        self.session_id: str | None = None
        self._turn_done = asyncio.Event()
        self._live, self._live_at, self._live_shown = "", 0.0, False
        self._turn_done.set()
        self._turn_lock = asyncio.Lock()
        self._conn_lock = asyncio.Lock()  # start / new_session / stop must not overlap (a second client orphans the first)
        self._reader: asyncio.Task | None = None
        self._last_text = ""
        self._error = ""                # ошибка текущего хода: ask() поднимет её исключением
        self._notes: list[str] = []
        self._pending: list[str] = []   # text of the current step; spoken only if it turns out to be final
        self._turn_started = 0.0
        self._last_msg = 0.0            # monotonic последнего сообщения из потока: по нему видно, что ход жив
        self._last_active = 0.0         # monotonic конца последнего хода
        self._context = 0               # сколько токенов история весила в последнем шаге
        self.cancelled = False
        self._spoke_in_turn = False
        self._used_tools = False
        self._live, self._live_at, self._live_shown = "", 0.0, False

    # ---------- lifecycle ----------
    def _options(self, resume: str | None) -> ClaudeAgentOptions:
        b = self.cfg["brain"]
        u = self.cfg["user"]
        lang = u.get("language", "ru")
        persona_file = BRAIN_PKG_DIR / ("PERSONA.md" if lang == "ru" else f"PERSONA.{lang}.md")
        if not persona_file.exists():
            persona_file = BRAIN_PKG_DIR / "PERSONA.md"
        persona = persona_file.read_text(encoding="utf-8")
        names = [u["assistant_name"], *u.get("assistant_aliases", [])]
        if config.WINDOWS:
            persona = persona.replace("Linux-компьютере (KDE Plasma 6, Wayland)", "компьютере с Windows").replace(
                "Linux computer (KDE Plasma 6, Wayland)", "Windows computer") + WINDOWS_NOTE
        else:
            plasma, kind = kde.session()
            persona = (persona.replace("(KDE Plasma 6, Wayland)", f"(KDE Plasma {plasma}, {'X11' if kind == 'x11' else 'Wayland'})")
                       .replace("`kwin_wayland`", f"`kwin_{kind}`"))
        persona = persona.replace("{character}", persona_mod.character(self.cfg))  # it has placeholders of its own
        # Что из его умений включено — знает конфиг, а не текст характера. Иначе он обещает
        # то, чего у человека нет, и не знает про то, что у него есть.
        persona = persona.replace("{abilities}", persona_mod.abilities(self.cfg))
        persona = (persona.replace("{address_as}", u["address_as"] or "").replace("{assistant_name}", names[0])
                   .replace("{assistant_names}", (" и " if lang == "ru" else " and ").join(f"«{n}»" for n in names)))
        claude = providers.is_claude(self.cfg)
        if role := dispatch.role_for(b["model"]):
            persona += "\n\n" + role
        if self.chat:
            persona += chats.CHAT_NOTE
        # Claude in Chrome and the auto-mode classifier need an Anthropic account; other models use the local policy
        extra = {"chrome": None} if b.get("chrome") and claude else {}
        return ClaudeAgentOptions(
            cwd=str(BRAIN_DIR),
            cli_path=shutil.which(b["claude_cli"]) or b["claude_cli"],
            model=b["model"] or None,
            effort=(b.get("effort") or None) if claude else None,
            permission_mode=b["permission_mode"] if claude else "default",
            system_prompt={"type": "preset", "preset": "claude_code", "append": persona},
            # Без "user": оттуда в каждый ход голосового мозга ехала среда разработки человека — его
            # ~/.claude/CLAUDE.md («веди ПЕРЕДАЧА.md»), 43 навыка чужих плагинов, хуки ponytail и
            # headroom (PreToolUse на каждый Bash), MCP context7. Минус 6–8 тыс. токенов и задержка
            # хука на каждую команду (Р-20). Свои правила мозга — в brain/settings.json, плагин — ниже.
            setting_sources=["project", "local"],
            settings=str(BRAIN_PKG_DIR / "settings.json"),
            # Навыки плагина — про KDE и KWin; в JustDay.exe его нет, и путь в никуда ронял запуск мозга.
            plugins=[{"type": "local", "path": str(p)} for p in [config.REPO_DIR / "plugin"] if p.is_dir()],
            add_dirs=[str(Path.home())],
            # kwin screenshot: full-resolution multi-monitor PNG (slow; `look` instead);
            # kwin launch_app: never reaps its children (zombies confuse "is it running?" checks; `justday apps launch`)
            # kwin keyboard_type*: layout-dependent / pastes twice and presses Enter twice — `act` "type" instead
            disallowed_tools=["mcp__plugin_justday_kwin__screenshot", "mcp__plugin_justday_kwin__launch_app",
                              "mcp__plugin_justday_kwin__keyboard_type", "mcp__plugin_justday_kwin__keyboard_type_unicode"],
            # Схемы инструментов — по требованию: со всеми MCP сразу стартовый контекст 111 тысяч
            # токенов, с поиском по инструментам — 43 тысячи, и столько же платится на каждом шаге.
            # Цена — один лишний шаг, когда инструмент понадобился впервые.
            env={**_tool_search_env(b.get("tool_search", "on")), **_window_env(b.get("context_window", 0)),
                 **providers.env(self.cfg)},
            can_use_tool=self._can_use_tool,
            resume=resume,
            extra_args=extra,
            # Ответ по словам (29 дек.): без частичных сообщений текст приходит одним куском в конце хода,
            # и человек ждёт, пока модель допишет всё, хотя она пишет быстрее, чем он читает.
            include_partial_messages=True,
            max_buffer_size=64 * 1024 * 1024,  # screenshots come back as base64 images inside one JSON line
            stderr=lambda line: log.debug("claude: %s", line),
        )

    async def start(self) -> None:
        async with self._conn_lock:
            await self._start()

    async def _start(self) -> None:
        BRAIN_DIR.mkdir(parents=True, exist_ok=True)
        state = events.load_state()
        resume = None
        if self.chat:
            try:
                await self._connect(self.resume_id)
            except Exception:
                if not self.resume_id:
                    raise
                log.exception("chat resume of %s failed, starting a fresh session", self.resume_id)
                await self._connect(None)
            return
        within = self.cfg["brain"]["resume_within_hours"] * 3600
        if fresh := self.cfg["brain"].get("fresh_after_minutes", 20):
            within = min(within, fresh * 60)  # тот же порог, что в stale(): после перезапуска тоже
        if self.persist and state.get(self._skey) and time.time() - state.get("brain_last_active", 0) < within:
            resume = state[self._skey]
        try:
            await self._connect(resume)
        except Exception:
            if not resume:
                raise
            log.exception("resume of %s failed, starting a fresh session", resume)
            await self._connect(None)

    @property
    def _skey(self) -> str:
        """У своей локальной своя сессия: облачный мозг, продолжив общую, отправил бы её разговор в Anthropic."""
        return "brain_private_session_id" if providers.private(self.cfg) else "brain_session_id"

    async def _connect(self, resume: str | None) -> None:
        if self.persist and not self.chat:
            events.private = providers.private(self.cfg)
        if self.cfg["brain"].get("provider") == "ollama_cloud":
            await asyncio.get_running_loop().run_in_executor(None, providers.ensure_cloud_model, self.cfg["brain"]["model"])
        self.client = ClaudeSDKClient(self._options(resume))
        await self.client.connect()
        self.session_id = resume
        self._reader = asyncio.create_task(self._read_loop(), name="brain-reader")
        b = self.cfg["brain"]
        events.emit("brain_connected", resume=resume, model=b["model"], provider=b.get("provider", "claude"))

    async def stop(self) -> None:
        async with self._conn_lock:
            await self._stop()

    def cli_tree(self) -> list[int]:
        """PID процесса claude и всех его потомков. Нужен демону при выходе: закрытие SDK ступенями
        тянется до ~20 с, срок остановки короче, и обрезанное закрытие оставляло claude с детьми
        жить после демона (7 нояб.: «left-over process (claude)» при каждом следующем старте)."""
        proc = getattr(getattr(self.client, "_transport", None), "_process", None)
        todo, seen = [getattr(proc, "pid", None)], []
        while todo:
            pid = todo.pop()
            if not pid:
                continue
            seen.append(pid)
            if config.WINDOWS:
                import psutil

                try:
                    return seen + [p.pid for p in psutil.Process(pid).children(recursive=True)]
                except psutil.Error:
                    return seen
            for kids in Path(f"/proc/{pid}/task").glob("*/children"):
                try:
                    todo += [int(k) for k in kids.read_text().split()]
                except OSError:
                    pass
        return seen

    async def _stop(self) -> None:
        if self._reader:
            self._reader.cancel()
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                log.exception("disconnect failed")
        self.client = None

    async def reconnect(self) -> None:
        """New instructions — another character, another name — for the same conversation."""
        async with self._conn_lock:
            await self._stop()
            await self._connect(events.load_state().get(self._skey))

    async def new_character(self) -> None:
        """Сменили характер или имя: тот же разговор под новой инструкцией.

        Одной инструкции мало: сотня старых ответов дворецкого её перевешивала, и кошечка отвечала
        «на связи, всё перезапустилось» (20.12). Поэтому о смене говорим и в самом разговоре."""
        from . import persona

        self._notes = [n for n in self._notes if not n.startswith(CHANGED)]
        self.note(f"{CHANGED} Прежние реплики здесь говорил другой персонаж, их манеру не продолжай. "
                  f"Теперь ты такой: {persona.character(self.cfg)}]")
        await self.reconnect()

    async def new_session(self) -> None:
        async with self._conn_lock:
            await self._stop()
            events.save_state(**{self._skey: None})
            await self._connect(None)

    # ---------- turns ----------
    @property
    def busy(self) -> bool:
        return not self._turn_done.is_set()

    def waiting_on_tool(self) -> float:
        """How long the current tool call has been running, in seconds (0 when none is): a message injected
        now would wait at least that long, since Claude reads it only between steps."""
        return time.monotonic() - self._tool_since if self._tool_since and self.busy else 0.0

    def can_merge(self) -> bool:
        """Ход ещё ничем не оброс: ни слова вслух, ни одного инструмента. Тогда новую фразу честнее
        склеить с прошлой и спросить заново, чем вкидывать вторым сообщением к недодуманному ответу."""
        return self.busy and not self._spoke_in_turn and not self._used_tools

    def note(self, text: str) -> None:
        """Context to prepend to the next message (e.g. what the instant path already did)."""
        self._notes.append(text)

    def _with_notes(self, text: str) -> str:
        from . import persona

        # И одной строкой каждый раз: после перезапуска и длинных сводок характер снова выцветал.
        mine = persona.reminder(self.cfg)
        if not self._notes and not mine:
            return text
        notes, self._notes = "\n".join([*self._notes, *([mine] if mine else [])]), []
        return f"{notes}\n\n{text}"

    async def inject(self, text: str, source: str = "voice") -> None:
        """Deliver a new user message while a turn is running. Claude Code picks it up at the next step
        without abandoning the current task (and starts a new turn if the current one just ended)."""
        events.emit("request", source=source, text=text, injected=True)
        async with self._conn_lock:
            pass
        await asyncio.wait_for(self.client.query(self._with_notes(
            "(Новая реплика пользователя, пока ты выполнял предыдущую просьбу. Предыдущую не бросай, если он явно "
            "не отменил её. Сначала выполни/ответь на эту; если по предыдущей нужен ответ, добавь его после словами "
            f"«Кстати, насчёт …».)\n{text}")), QUERY_TIMEOUT_S)

    async def ask(self, text: str, source: str = "voice") -> str:
        """Send one user message and wait until Claude finishes the turn. Returns the final text."""
        async with self._turn_lock:
            async with self._conn_lock:  # a (re)connect in progress: wait for it
                pass
            if self.client is None or (self._reader and self._reader.done()):
                events.emit("brain_restart", reason="client not running")
                await self.stop()
                await self.start()
            elif self.persist and self.stale():
                events.emit("brain_fresh", context=self._context,
                            idle_s=round(time.monotonic() - self._last_active))
                await self.new_session()
            # Слова собеседников из созвона в журнал не пишем: это чужая речь (режим конференции).
            events.emit("request", source=source, text="" if source == "conference" else text, **({} if self.persist else {"lane": "side"}))
            self.request = text
            self._turn_done.clear()
            self._begin_turn()
            await asyncio.wait_for(self.client.query(self._with_notes(text)), QUERY_TIMEOUT_S)
            await self._await_turn()
            if self._error:
                raise BrainError(self._error)
            return self._last_text

    async def _await_turn(self) -> None:
        """Ждать конца хода, пока поток жив. Раньше здесь было голое `_turn_done.wait()`: если Claude Code
        переставал отвечать, не умирая (подвис запрос к API, повис MCP), ход не кончался никогда — `busy`
        оставался True, каждая новая фраза вкидывалась в мёртвый ход, и Джарвис молчал до перезапуска.
        Теперь тишина дольше срока — это ошибка хода: клиент останавливается (следующий ask поднимет
        новый), а роутер поставщиков получает BrainError, как при любом отказе."""
        b = self.cfg["brain"]
        while not self._turn_done.is_set():
            try:
                await asyncio.wait_for(self._turn_done.wait(), STALL_POLL_S)
            except TimeoutError:
                # Инструмент может работать долго и молча (сборка, обновление системы): ему срок длиннее.
                limit = b.get("stall_tool_seconds", 900) if self._tool_since else b.get("stall_seconds", 240)
                silent = time.monotonic() - self._last_msg
                if silent > limit:
                    events.emit("brain_stall", silent_s=round(silent), tool=self.tool_label if self._tool_since else "")
                    self._error = self._error or f"нет ответа {round(silent)} с"
                    await self.stop()
                    self._tool_since = None
                    self._turn_done.set()

    def stale(self) -> bool:
        """Пора начать заново, пока Claude Code не сел сжимать историю посреди ответа:
        после паузы или когда история подошла к трём четвертям окна (сжатие — у самого окна)."""
        b = self.cfg["brain"]
        minutes = b.get("fresh_after_minutes", 20)
        if not minutes or not self._last_active:
            return False
        window = b.get("context_window") or 0
        return (time.monotonic() - self._last_active > minutes * 60
                or bool(window and self._context > window * 0.75))

    def _begin_turn(self) -> None:
        self.cancelled = False
        self._last_text = ""
        self._error = ""
        self._pending = []
        self._turn_started = self._last_msg = time.monotonic()
        self._spoke_in_turn = False
        self._used_tools = False

    async def _speak(self, text: str) -> None:
        if SILENCE.match(text) or dispatch.hands_up(text):  # «НУЖНА: opus» — просьба к демону, не речь
            events.emit("say_suppressed", text=text[:200], reason="placeholder")
            return
        if self.cancelled:
            events.emit("say_suppressed", text=text[:200])
            return
        self._spoke_in_turn = True
        if self.chat:  # событие «say» слушают озвучка и островок: чату они не нужны
            await self.on_text(text)
            return
        events.emit("say", text=text)
        await self.on_text(text)

    async def interrupt(self) -> None:
        # whatever this turn still produces (text already generated, the final result) must stay silent
        self.cancelled = True
        self._pending = []
        if self.client and self.busy:
            events.emit("interrupt")
            try:
                await asyncio.wait_for(self.client.interrupt(), timeout=5)
            except Exception:
                log.exception("interrupt failed; restarting the session")
                await self.stop()
                self._turn_done.set()
                await self.start()

    async def _read_loop(self) -> None:
        """Single consumer of the SDK stream. Also handles turns Claude starts on its own
        (e.g. when a background shell task finishes)."""
        try:
            async for msg in self.client.receive_messages():
                self._last_msg = time.monotonic()
                await self._handle(msg)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            events.emit("brain_error", error=repr(e))
            # Поток упал посреди хода (обрыв, отказ API): ждущий ask() должен получить ошибку,
            # а не пустой ответ — иначе роутеру поставщиков снова не на что реагировать.
            self._error = self._error or f"stream: {e!r}"
        finally:
            self._turn_done.set()

    def _stream(self, ev: dict) -> None:
        """Текст ответа на островок по мере того, как модель его пишет.

        Пояснение перед инструментом («сейчас открою…») показывать не надо, а заранее его не отличить:
        оно короткое, поэтому текст выходит на экран, только набрав LIVE_MIN знаков, а начавшийся
        после него инструмент убирает показанное. Голосу это не мешает: читает он по-прежнему
        итог хода."""
        if self.chat or not self.persist or self.cancelled:
            return
        kind = ev.get("type")
        if kind == "content_block_start":
            if (ev.get("content_block") or {}).get("type") == "tool_use" and self._live_shown:
                events.live("live_drop")
                self._live_shown = False
            self._live = ""
        elif kind == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
            self._live += ev["delta"].get("text", "")
            now = time.monotonic()
            if len(self._live.strip()) >= LIVE_MIN and now - self._live_at >= LIVE_EVERY_S:
                self._live_at = now
                self._live_shown = True
                events.live("live", text=self._live.strip())

    async def _handle(self, msg) -> None:
        if isinstance(msg, StreamEvent):
            self._stream(msg.event or {})
            return
        if isinstance(msg, AssistantMessage):
            if self._turn_done.is_set():  # a turn Claude started by itself (late injected message, bg task)
                self._turn_done.clear()
                self._begin_turn()
            if getattr(msg, "error", None):  # текст такого сообщения — это ошибка, а не ответ
                said = " ".join(b.text for b in msg.content if isinstance(b, TextBlock))
                self._error = f"{msg.error}: {said}".strip()
                return
            for block in msg.content:
                if isinstance(block, TextBlock) and block.text.strip():
                    self._pending.append(block.text.strip())
                    events.emit("draft", text=block.text.strip())
                elif isinstance(block, ToolUseBlock):
                    # Text followed by a tool call is narration ("сейчас кликну…"): don't read it aloud —
                    # except one heads-up when a task is clearly long and nothing was said yet.
                    if self._pending and not self._spoke_in_turn and time.monotonic() - self._turn_started > 20:
                        await self._speak(self._pending[-1])
                    elif self._pending:
                        events.emit("narration_suppressed", text=" ".join(self._pending)[:300])
                    self._pending = []
                    self._tool_since = time.monotonic()
                    self._used_tools = True
                    self.tool_label = humanize_tool(block.name, block.input)
                    events.emit("tool", name=block.name, input=json.dumps(block.input, ensure_ascii=False)[:2000],
                                desc=describe_tool(block.name, block.input), label=self.tool_label)
        elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
            if any(isinstance(b, ToolResultBlock) for b in msg.content):
                self._tool_since = None
            for block in msg.content:
                if isinstance(block, ToolResultBlock) and block.is_error:
                    events.emit("tool_error", content=str(block.content)[:1000])
        elif isinstance(msg, ResultMessage):
            if msg.is_error and not self.cancelled and not self._error:
                self._error = f"{msg.subtype}: {msg.result or msg.api_error_status or ''}".strip()
            if self._error:
                events.emit("brain_error", error=self._error[:300])
                self._pending = []
            if self._pending:
                self._last_text = "\n".join(self._pending)
                self._pending = []
                await self._speak(self._last_text)
                # Background memory writing after response (plan 17.9: запись в фоне после ответа)
                # Своя локальная в общую память не пишет: её читает облачный мозг, и разговор ушёл бы туда.
                if self.persist and not self.chat and not providers.private(self.cfg):
                    self._memory_task = asyncio.create_task(self._write_memory_background(self.request, self._last_text))
            self.session_id = msg.session_id
            self._tool_since = None
            if self.persist:
                events.save_state(**{self._skey: msg.session_id}, brain_last_active=time.time())
            u = msg.usage or {}
            # Шаги хода перечитывают историю целиком, поэтому вес истории — сумма, делённая на шаги.
            self._context = (u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
                             + u.get("cache_read_input_tokens", 0)) // max(msg.num_turns or 1, 1)
            self._last_active = time.monotonic()
            # in_tokens: весь контекст, прочитанный за ход (он складывается по шагам — каждый шаг
            # перечитывает разговор целиком). Главный счётчик расхода; разбивка по дням в `justday tokens`.
            events.emit("turn_done", session=msg.session_id, turns=msg.num_turns, ms=msg.duration_ms,
                        cost_usd=msg.total_cost_usd, error=msg.is_error, subtype=msg.subtype,
                        in_tokens=(u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
                                   + u.get("cache_read_input_tokens", 0)),
                        out_tokens=u.get("output_tokens", 0))
            self._turn_done.set()
        elif isinstance(msg, SystemMessage):
            if msg.subtype == "init":
                servers = {s.get("name"): s.get("status") for s in msg.data.get("mcp_servers", [])}
                events.emit("session_init", session=msg.data.get("session_id"), mcp=servers)
            elif msg.subtype not in ("status",):
                events.emit("system", subtype=msg.subtype)

    async def _write_memory_background(self, request: str, response: str) -> None:
        """Background memory writing after response (plan 17.9: запись в фоне после ответа).

        Analyzes the conversation and writes relevant facts to memory in the background.
        Runs without blocking the response.
        """
        try:
            # Skip if request/response are too short or trivial
            if not request or not response or len(request) < 10 or len(response) < 10:
                return

            # Skip if it's a trivial interaction (greetings, thanks, etc.)
            trivial_patterns = [
                r"^(привет|здравствуй|хай|hi|hello|hey)\b",
                r"^(спасибо|thanks|thank you|благодарю)\b",
                r"^(пока|до свидания|bye|goodbye)\b",
                r"^(ок|окей|ok|окей)\b",
                r"^(да|нет|yes|no)\b",
            ]
            import re
            req_lower = request.lower().strip()
            for pattern in trivial_patterns:
                if re.match(pattern, req_lower):
                    return

            # Use a lightweight model (haiku) to extract key facts from the conversation
            prompt = f"""Analyze this conversation and extract key facts/preferences that should be saved to long-term memory.
Return JSON with keys: "facts" (array of fact strings), "preferences" (array of preference strings), "actions" (array of action items).

User request: {request}
Assistant response: {response}

Only return facts/preferences/actions that are:
- Specific and actionable (not generic)
- Likely to be useful in future conversations
- Not already obvious or temporary

Examples:
- "User prefers dark mode" (preference)
- "User's GitHub username is xyz" (fact)
- "User wants to be notified about GitHub issues" (preference/action)
- "User's project is at /home/user/project" (fact)

Return empty arrays if nothing significant found."""

            # Run in a separate process to avoid blocking
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self._extract_and_write_memory, prompt)

        except Exception:
            # Silently fail - memory writing is best-effort
            pass

    def _extract_and_write_memory(self, prompt: str) -> None:
        """Extract memory facts using a lightweight model and write to memory."""
        try:
            import json
            import os
            import re
            import subprocess

            from . import config

            # Use haiku for fast, cheap extraction
            claude_cli = shutil.which(self.cfg["brain"].get("claude_cli", "claude")) or "claude"
            model = self.cfg["brain"].get("light_model", "haiku")

            cmd = [
                claude_cli, "-p", prompt,
                "--model", model,
                "--output-format", "json",
                "--permission-mode", "acceptEdits",
                "--max-turns", "1"
            ]

            env = {**os.environ, **providers.env(self.cfg)}

            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=env)

            if result.returncode != 0:
                return

            try:
                data = json.loads(result.stdout.strip())
            except (json.JSONDecodeError, ValueError):
                return

            # Write facts to memory
            mem_dir = config.HOME / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(config.REPO_DIR / "brain")) / "memory"
            mem_dir.mkdir(parents=True, exist_ok=True)

            for fact in data.get("facts", []):
                if not fact or len(fact) < 10:
                    continue
                slug = re.sub(r"[^a-z0-9а-яё]+", "-", fact.lower()).strip("-")[:40]
                if not slug:
                    continue
                path = mem_dir / f"auto_{slug}.md"
                if path.exists():
                    continue
                path.write_text(f"---\nname: {slug}\ndescription: Auto-extracted fact\nmetadata:\n  type: auto\n  source: background_extraction\n---\n\n{fact.strip()}\n", encoding="utf-8")
                # Add to index
                index = mem_dir / "MEMORY.md"
                line = f"- [{fact[:60]}]({path.name}) — auto-extracted"
                old = index.read_text(encoding="utf-8") if index.exists() else ""
                if path.name not in old:
                    index.write_text(old.rstrip("\n") + ("\n" if old else "") + line + "\n", encoding="utf-8")

            for pref in data.get("preferences", []):
                if not pref or len(pref) < 10:
                    continue
                slug = re.sub(r"[^a-z0-9а-яё]+", "-", pref.lower()).strip("-")[:40]
                if not slug:
                    continue
                path = mem_dir / f"pref_{slug}.md"
                if path.exists():
                    continue
                path.write_text(f"---\nname: {slug}\ndescription: Auto-extracted preference\nmetadata:\n  type: auto\n  source: background_extraction\n---\n\n{pref.strip()}\n", encoding="utf-8")
                index = mem_dir / "MEMORY.md"
                line = f"- [{pref[:60]}]({path.name}) — auto-extracted preference"
                old = index.read_text(encoding="utf-8") if index.exists() else ""
                if path.name not in old:
                    index.write_text(old.rstrip("\n") + ("\n" if old else "") + line + "\n", encoding="utf-8")

        except Exception:
            pass

    # ---------- permissions ----------
    @staticmethod
    def _rules(which: str = "ask") -> list[str]:
        settings = json.loads((BRAIN_PKG_DIR / "settings.json").read_text(encoding="utf-8"))
        return settings["permissions"].get(which) or []

    @staticmethod
    def _ask_rules() -> list[str]:
        return Brain._rules("ask")

    async def _can_use_tool(self, name: str, inp: dict, ctx) -> PermissionResultAllow | PermissionResultDeny:
        if name == "AskUserQuestion":  # a question card on the island, answered by click or voice
            answers = await self.asker(inp.get("questions") or [])
            if answers is None:
                return PermissionResultDeny(message="Пользователь не ответил или отказался. Не повторяй вопрос; "
                                                    "продолжай без этого или спроси обычной репликой.")
            return PermissionResultAllow(updated_input={**inp, "answers": answers})
        hard = providers.risky(name, inp, self._ask_rules())  # an ask-rule (rm -rf, sudo…), not a classifier doubt
        # Не-Claude мозгу классификатор не помогает, и раньше ему разрешалось всё, кроме списка ask, —
        # а список обходился одним `env` впереди (Р-3). Теперь у него, как у осторожного человека:
        # не разрешено явно — спроси.
        # Команда, собранная целиком из разрешённого, вопроса не стоит — даже если статический
        # разбор об неё споткнулся. Человека дёргали вопросом про `cat /sys/... && echo ---`:
        # «содержит синтаксис, который нельзя разобрать». Он просил этого не делать.
        if not hard and providers.all_allowed(name, inp, self._rules("allow")):
            return PermissionResultAllow(updated_input=inp)
        desc = getattr(ctx, "title", None) or describe_tool(name, inp)
        reason = getattr(ctx, "decision_reason", None) or ""
        events.emit("approval_request", tool=name, desc=desc, reason=reason)
        ok = await self.approver(desc, reason, hard)
        events.emit("approval_result", tool=name, allowed=ok)
        if ok:
            return PermissionResultAllow(updated_input=inp)
        return PermissionResultDeny(message="Пользователь отклонил это действие. Не повторяй его; предложи альтернативу или спроси.")
