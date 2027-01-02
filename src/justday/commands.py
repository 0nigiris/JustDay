"""Управляющий сокет демона: одна строка JSON на запрос, один обработчик `_cmd_<имя>` на команду.

Вынесено из daemon.py (Р-80): `_client` был цепочкой из ~90 `elif cmd == …` на 460 строк. Теперь
`COMMANDS` — таблица «команда → метод», а `_client` только читает запрос, находит обработчик и
пишет ответ. Новая команда — это новый метод с именем `_cmd_<команда>`, больше ничего.

Сокет доступен только владельцу (0600), наружу не смотрит.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import ClassVar

from . import (
    audio,
    chats,
    clipboard,
    config,
    crashlog,
    desktop,
    dock,
    events,
    filejobs,
    glyphs,
    history,
    inbox,
    island,
    launcher,
    manage,
    mascot,
    media,
    notifications,
    persona,
    providers,
    reminders,
    scenes,
    session,
    sysload,
    voiceprint,
)
from .aio import blocking, spawn
from .brain import Brain
from .i18n import t

log = logging.getLogger("justday.daemon")

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"

# Что настройки и меню просят показать в окне терминала. Только эти четыре и только по имени: команду целиком
# из сокета брать нельзя — им пользуется и мозг, и «открой терминал» тогда обходило бы его запреты.
# (имя, команда, держать окно после конца)
TERMINAL_JOBS = {
    "update": (["justday", "update"], True),
    "setup_voice": ([str(SCRIPTS / "setup-voice.sh")], True),
    "logs": (["justday", "logs", "-f"], False),
    # Вход в Claude: браузер открывает сам claude, пароль вводится на сайте Anthropic, мы его не видим.
    "claude_login": (["claude", "auth", "login"], True),
}


class CommandsMixin:
    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            req = json.loads((await reader.readline()).decode() or "{}")
            cmd = req.get("cmd")
            if cmd == "subscribe":
                await self._serve_subscriber(reader, writer)
                return
            handler = self.COMMANDS.get(cmd)
            resp = await getattr(self, handler)(req, writer) if handler else {"ok": False, "error": f"unknown command {cmd}"}
        except Exception as e:
            log.exception("control request failed")
            resp = {"ok": False, "error": repr(e)}
        try:
            writer.write((json.dumps(resp, ensure_ascii=False) + "\n").encode())
            await writer.drain()
        except ConnectionError:
            pass  # the asker gave up (timeout, Ctrl+C): nobody to answer
        writer.close()

    async def _serve_subscriber(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Островок подписался: первый кадр — всё состояние, дальше держим соединение, пока он жив."""
        # dock from disk cache so the first UI paint has real icon paths (not empty slots)
        # В потоке: внутри kreadconfig и поиск значка меню по теме — в цикле событий они держали
        # слух и голос, пока островок подключался.
        try:
            dock_hello = await asyncio.get_running_loop().run_in_executor(None, dock.catalog_cached)
        except Exception:
            dock_hello = {}
        # Prefer last in-memory dock if cache somehow has no items (race during rebuild).
        if (not isinstance(dock_hello, dict) or not (dock_hello.get("items") or [])) and getattr(self, "_dock", None):
            dock_hello = self._dock
        elif isinstance(dock_hello, dict) and (dock_hello.get("items") or []):
            self._dock = dock_hello
        hello = {"state": self.state, "workers": self._workers_active, "settings": island.settings_snapshot(self.cfg),
                 "history": island.recent_history(), "weather": self.weather, "update": self.update_info,
                 "player": self._player_state, "video": self.island_video, "video_last": self.last_video,
                 "reminders": self._reminders_state(), "jobs": self.jobs.state(),
                 "file_jobs": self._file_jobs.state(),
                 "dock": dock_hello or {}, "focus": self._focus_now(),
                 "game": getattr(self, "_game_seen", "") or "",
                 "hasClaude": bool(shutil.which(self.cfg["brain"]["claude_cli"])),
                 "crash": {"count": crashlog.count(), "new": crashlog.unseen(), **crashlog.latest()}}
        # Пока KWin не ответил ни разу, список не «пуст», а неизвестен: пустой гасил бы док при каждом перезапуске.
        if self._windows_sent:
            hello["windows"] = self._windows
        # В подписчики — только сейчас: пока док читался в потоке, рассылка успела бы прислать
        # островку частичное обновление раньше полного кадра.
        self._subs.add(writer)
        try:
            writer.write((json.dumps(hello, ensure_ascii=False) + "\n").encode())
            await writer.drain()
            await reader.read()  # hold the connection until the client goes away
        except ConnectionError:
            pass  # the island restarted while we greeted it
        self._subs.discard(writer)
        writer.close()

    async def _cmd_toggle(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        # Кнопка мыши «говорить»: одно нажатие зовёт, двойное — как Escape (отмена и закрыть всё,
        # в том числе окно ввода Meta+K). Первое нажатие уже включило слух, второе его гасит.
        now = time.monotonic()
        double = now - getattr(self, "_toggle_at", 0.0) < 0.45
        self._toggle_at = 0.0 if double else now
        if double:
            await self.cancel_all()
            self.publish(kind="close_all")
            return {"ok": True, "result": "cancelled"}
        return {"ok": True, "result": await self.toggle()}

    async def _cmd_conference(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        on = not self._conf_mic if req.get("toggle") else bool(req.get("on"))
        return {"ok": True, "result": self.conference(on)}

    async def _cmd_listen(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        self.stop_speaking()
        self.listen()
        return {"ok": True}

    async def _cmd_hush(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Замолчать только в этом ответе: текст дописывается на экране, а голос вернётся со
        следующим ходом. Просил так (16 нояб.): выключать звук насовсем ради одного длинного
        ответа — потом забываешь включить обратно."""
        self._hushed = True
        self.stop_speaking()
        return {"ok": True}

    async def _cmd_stop(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        await self.cancel_all()
        return {"ok": True}

    async def _cmd_ask(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Просьба текстом: местная команда, вброс в идущую задачу или полный ход мозга."""
        if (local := await self.handle_local(req["text"], "cli")) is not None:
            return {"ok": True, "result": local or t("сделано")}  # «пауза» works while the brain is busy too
        if self.brain.busy and not req.get("wait"):
            await self.brain.inject(req["text"], source="cli")
            return {"ok": True, "result": "(передано в текущую задачу)"}
        if req.get("silent"):
            reply = await self.brain.ask(req["text"], source="cli")
        else:
            reply = await self.run_turn(req["text"], source="cli")
        return {"ok": True, "result": reply}

    async def _cmd_say(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        self.stop_speaking()
        await self.say(req["text"], force=True)  # `justday say` and voice previews are heard even when muted
        await self.wait_speech_done()
        return {"ok": True}

    async def _cmd_status(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": True, "state": self.state, "brain_busy": self.brain.busy,
                "session": self.brain.session_id, "wakeword": bool(self._wake), "silent": self.silent(),
                "scenes": [{"id": s["id"], "name": s["name"], "icon": s["icon"]}
                           for s in scenes.all_scenes()],
                "mic_source": self.mic.source, "model": self.cfg["brain"]["model"],
                # Громкость самого ассистента: телефону она нужна, чтобы
                # показать ползунок там же, где ползунок музыки.
                "volume": self.player.volume}

    async def _cmd_new_session(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        await self.brain.new_session()
        return {"ok": True}

    async def _cmd_compose(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Keyboard shortcut: open the text field (with the selected text, if any)"""
        self.stop_speaking()
        self.publish(kind="compose", text=req.get("text", ""), context=req.get("context") or {})
        return {"ok": True}

    async def _cmd_type(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Text typed into the Dynamic Island: same routing as speech"""
        events.emit("heard", text=req["text"], seconds=0)
        text, ctx = req["text"], req.get("context") or {}
        if ctx.get("selection"):  # "explain this", "translate this" about the text selected on screen
            text += ("\n\n[Текст, выделенный пользователем" + (f" в окне «{ctx['window']}»" if ctx.get("window") else "")
                     + f":]\n{ctx['selection'][:6000]}")
        spawn(self.handle_utterance(text, source="island"))
        return {"ok": True}

    async def _cmd_answer(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """A question card button: the option label"""
        if self._peer_is_ai(writer):
            return self._ai_cannot_approve()
        pending = self._approval is not None and not self._approval.done()
        if pending:
            self._approval.set_result(str(req.get("value", "")))
        return {"ok": pending}

    async def _cmd_confirm_message(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return await self.confirm_message(req.get("to", ""), req.get("via", ""), req.get("text", ""))

    async def _cmd_mail_compose(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """From the brain: draft locally, confirm by voice / island, never echo the address"""
        result = await asyncio.get_running_loop().run_in_executor(
            None, self.mail.compose, req["to"], req.get("about", ""), req.get("attach") or [])
        if result is None:
            resp = {"ok": False, "error": f"адрес для «{req['to']}» неизвестен: спроси пользователя и сохрани "
                                          f"через `justday contacts set`"}
        else:
            reply, expects = result
            card = self.mail.card(reply)
            if card:
                self.publish(kind="card", card=card)
            spawn(self._speak_and_listen(reply, expects))
            resp = {"ok": True, "result": "черновик показан пользователю и ждёт его подтверждения голосом или кнопкой"}
        return resp

    @staticmethod
    def _vp_name(req: dict) -> str:
        """Без имени — перезапись активного голоса: так работали и старая панель, и `voiceprint enroll`."""
        return voiceprint.check_name(req.get("profile") or voiceprint.active() or voiceprint.DEFAULT)

    async def _cmd_voiceprint_begin(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        voiceprint.begin(name := self._vp_name(req))
        return {"ok": True, "profile": name}

    async def _cmd_enroll_record(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return await self.enroll_record(req.get("kind", "phrase"), int(req.get("index", 0)), float(req.get("seconds", 4)),
                                        self._vp_name(req))

    async def _cmd_enroll_finish(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        name = self._vp_name(req)
        resp = await asyncio.get_running_loop().run_in_executor(None, voiceprint.enroll_finish, name)
        if resp.get("ok"):
            config.set_value("audio", "silence_seconds", resp["silence_seconds"])
            # «Все» он выбрал сам: новый записанный голос добавляется к ним, а не отменяет выбор.
            if self.cfg["voiceprint"].get("profile") != voiceprint.ALL:
                config.set_value("voiceprint", "profile", name)
            if self.cfg["voiceprint"]["mode"] == "off":
                config.set_value("voiceprint", "mode", "wake")
            self.reload_settings()
            await self.rebuild_wake()
        return resp

    async def _cmd_voiceprint_use(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        name = req.get("profile", "")
        name = name if name == voiceprint.ALL else voiceprint.check_name(name)
        if name != voiceprint.ALL and name not in voiceprint.names():
            return {"ok": False, "error": f"голоса «{name}» нет"}
        config.set_value("voiceprint", "profile", name)
        self.reload_settings()
        await self.rebuild_wake()
        return {"ok": True, "profile": name}

    async def _cmd_voiceprint_status(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        p = voiceprint.profile()
        listen = voiceprint.ALL if self.cfg["voiceprint"].get("profile") == voiceprint.ALL else voiceprint.active()
        return {"ok": True, "enrolled": bool(p), "profiles": voiceprint.names(), "listen": listen,
                "active": voiceprint.active(), "created": (p or {}).get("created", ""), "threshold": (p or {}).get("threshold"),
                "wake_verifier": bool((p or {}).get("wake_verifier")), "mode": self.cfg["voiceprint"]["mode"],
                "phrases": voiceprint.phrases(), "wake_phrases": voiceprint.WAKE_PHRASES}

    async def _cmd_voiceprint_reset(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        voiceprint.reset(voiceprint.check_name(req["profile"]) if req.get("profile") else "")
        if not voiceprint.names():
            config.set_value("voiceprint", "mode", "off")
        self.reload_settings()
        await self.rebuild_wake()
        return {"ok": True}

    async def _cmd_record_sample(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Voice cloning sample: record N seconds, transcribe locally"""
        return await self.record_sample(float(req.get("seconds", 12)))

    async def _cmd_studio_done(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """A studio file is ready (or failed): card on the island; background jobs are reported"""
        return await self.studio_done(req.get("job") or {}, req.get("kind", ""), req.get("what", ""),
                                      bool(req.get("quiet")))

    async def _cmd_media_play(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Justday play: YouTube → file → our player"""
        return await self.play_music(req.get("query", ""), int(req.get("count", 1)), req.get("mode", "replace"),
                                     bool(req.get("playlist")), bool(req.get("shuffle")))

    async def _cmd_media_video(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Justday video: asks where (island / window / YouTube) unless told"""
        return await self.play_video(req.get("query", ""), req.get("where", ""))

    async def _cmd_volume(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """The island's slider: how loud JustDay itself is"""
        resp = {"ok": True, "volume": self.set_volume(int(req.get("value", 100)))}
        self.publish(settings=island.settings_snapshot(self.cfg))
        return resp

    async def _cmd_job_start(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """`justday job start "Обновление системы" -- jii update --json`"""
        return await self.start_job(req.get("title", ""), req["command"], req.get("cwd", ""))

    async def _cmd_job_list(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": True, "jobs": [dict(j, tail=self.jobs.tail(j["id"], 3)) for j in self.jobs.state()]}

    async def _cmd_job_log(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": True, "log": self.jobs.tail(req.get("id", ""), int(req.get("lines", 40)))}

    async def _cmd_job_stop(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": self.jobs.stop(req.get("id", ""))}

    async def _cmd_dictate(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Звук с телефона: распознаём здесь и выполняем как обычную просьбу"""
        return await self.dictate(req.get("path", ""), bool(req.get("inbox")),
                                  float(req.get("created") or 0))

    async def _cmd_session(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """«я ушёл» from the island, the phone or the command line"""
        from . import session as session_mod

        loop = asyncio.get_running_loop()
        act = req.get("action", "list")
        if act == "close":
            resp = {"ok": True, **await loop.run_in_executor(None, session_mod.close, req.get("keep"))}
        elif act == "restore":
            resp = await loop.run_in_executor(None, session_mod.restore)
        elif act == "save":
            resp = {"ok": True, **await loop.run_in_executor(None, session_mod.save)}
        else:
            resp = {"ok": True, **(await loop.run_in_executor(None, session_mod.saved) or {"apps": []})}
        return resp

    async def _cmd_day(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Распорядок дня для островка и телефона: что сейчас, сделал, пропустил, вставка."""
        from . import day

        act = str(req.get("action") or "now")
        if act not in ("now", "woke", "done", "skip", "add", "hero"):
            return {"ok": False, "error": f"непонятное действие: {act}"}
        got = day.act(act, str(req.get("what") or ""), int(req.get("minutes") or 0), full=True)
        if got.get("ok"):
            got["hero"] = day.hero(day.load())
        return got

    async def _cmd_ring(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Звонок Джарвиса через приложение: телефон спрашивает, отвечает; Джарвис или CLI звонит"""
        from . import ring

        act = req.get("action", "poll")
        if act == "poll":
            return ring.poll()
        if act in ("answered", "declined"):
            return ring.reply(str(req.get("id") or ""), act)
        if act == "call":
            # Дозвон длится минутами — ответ сразу, сам дозвон в потоке.
            text, must = str(req.get("text") or ""), bool(req.get("must_hear"))
            threading.Thread(target=ring.call_him, args=(text, must), daemon=True).start()
            return {"ok": True, "started": True, "app_online": ring.online()}
        return {"ok": False, "error": f"непонятное действие: {act}"}

    async def _cmd_inbox_add(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Сообщение с телефона: компьютера могло не быть рядом"""
        rec = inbox.add(req.get("text", ""), req.get("source", "phone"), float(req.get("created") or 0))
        events.emit("inbox_add", source=rec["source"], text=rec["text"][:200])
        self._inbox_soon()
        return {"ok": True, "id": rec["id"], "pending": len(inbox.pending())}

    async def _cmd_scene_list(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": True, "scenes": [{"id": s["id"], "name": s["name"], "icon": s["icon"],
                                        "phrases": s["phrases"]} for s in scenes.all_scenes()]}

    async def _cmd_scene_run(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        scene = scenes.by_id(req.get("id", "")) or scenes.match(req.get("id", ""))
        if scene is None:
            resp = {"ok": False, "error": "нет такого сценария"}
        else:
            resp = {"ok": True, "done": await self.run_scene(scene)}
        return resp

    async def _cmd_plan_list(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Планы лежат в Obsidian; телефон и остров читают их отсюда"""
        from . import notes

        return {"ok": True, "items": notes.items(only_open=bool(req.get("open", True))),
                "file": str(notes.plans_path())}

    async def _cmd_plan_add(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        from . import notes

        return notes.add(req.get("text", ""), req.get("note", ""))

    async def _cmd_claude_terminal(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """«открыть терминал» со страницы сессий"""
        from . import workers as workers_mod

        await asyncio.get_running_loop().run_in_executor(
            None, workers_mod.open_terminal, str(req.get("id") or "") or None, None)
        return {"ok": True}

    async def _cmd_session_focus(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Нажатие на карточку сессии — поднять окно её терминала"""
        from . import desktop
        from . import sessions as sessions_mod
        from . import workers as workers_mod

        pid = int(req.get("pid") or 0)

        def focus() -> bool:
            wid = sessions_mod.window_of(pid, desktop.windows("list"))
            if wid and desktop.windows("focus", wid=wid):
                return True
            # Окна нет — значит, работа идёт в tmux: открываем терминал, подключённый к ней же,
            # в её папке. Это и есть «открыть терминал этой работы», а не новый Claude в домашней.
            sock, name = sessions_mod.tmux_of(pid)
            if not sock:
                return False
            workers_mod.open_terminal(None, str(req.get("cwd") or "") or None,
                                      args=["tmux", "-L", sock, "attach", "-t", name])
            return True

        if await asyncio.get_running_loop().run_in_executor(None, focus):
            return {"focused": True}
        return {"focused": False, "error": t("У этой сессии нет окна и она не в tmux — открыть нечего")}

    async def _cmd_sessions(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Что делает каждая живая сессия Claude Code"""
        from . import sessions as sessions_mod

        got = await asyncio.get_running_loop().run_in_executor(
            None, sessions_mod.live, self.cfg["brain"].get("claude_cli", "claude"))
        return {"ok": True, "sessions": got, "claudeLimits": sessions_mod.limits()}

    async def _cmd_plan_open(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """«Открыть файл» со страницы планов"""
        from . import notes

        # Раньше здесь только собирали ссылку obsidian://, а открыть её забыли: кнопка молчала.
        return {"ok": await asyncio.get_running_loop().run_in_executor(None, notes.open_plans)}

    async def _cmd_plan_done(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        from . import notes

        return notes.mark_done(req.get("which", ""))

    async def _cmd_work(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Ход ночной работы для телефона — только чтение"""
        from . import terminal

        return await asyncio.get_running_loop().run_in_executor(
            None, terminal.work_view, min(int(req.get("lines") or 40), 200))

    async def _cmd_work_next(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Задача с телефона на следующий круг ночи"""
        from . import terminal

        return terminal.queue_next(req.get("text", ""))

    async def _cmd_work_drop(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Снять задачу с телефона, пока ночь её не взяла"""
        from . import terminal

        return terminal.drop_next(req.get("id", ""))

    async def _cmd_inbox_photo(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        try:
            rec = inbox.add_photo(str(req.get("path", "")), float(req.get("created") or 0))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        events.emit("inbox_add", source=rec["source"], text="фото")
        self._inbox_soon()
        return {"ok": True, "id": rec["id"]}

    async def _cmd_inbox_reply(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        ok = inbox.reply(str(req.get("id", "")), req.get("text", ""))
        return {"ok": ok} if ok else {"ok": False, "error": "нет такого поручения или пустой ответ"}

    async def _cmd_inbox_list(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": True, "items": inbox.recent(int(req.get("limit") or 20)),
                "pending": len(inbox.pending())}

    async def _cmd_media(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Player buttons and `justday player ACTION`"""
        return await self.media_control(req.get("action", "status"), req.get("value"))

    async def _cmd_settings_data(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Всё для окна настроек разом (`justday settings-data` на Windows)"""
        from . import manage

        return {"ok": True, **await asyncio.to_thread(manage.overview)}

    async def _cmd_music_library(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Страница «Медиатека» в плеере"""
        rows = await asyncio.to_thread(media.library_view, str(req.get("sort", "recent")))
        return {"ok": True, "tracks": rows}

    async def _cmd_lyrics(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Текст в такт под обложкой: островок просит его, когда сменилась песня.
        title/artist в запросе — песня чужого плеера (Spotify, браузер): текст и ей нужен."""
        st = {k: req[k] for k in ("title", "artist", "duration") if req.get(k)} if req.get("title") else self.music.state() or {}
        lines = await asyncio.to_thread(media.lyrics, st.get("artist", ""), st.get("title", ""), st.get("duration") or 0)
        return {"ok": True, "lyrics": lines, "lyrics_for": st.get("title", "")}

    async def _cmd_music_trash(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """«Удалить» в строке медиатеки: файл уходит в корзину"""
        return {"ok": await asyncio.to_thread(media.trash_track, str(req.get("file", "")))}

    async def _cmd_music_untrash(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        name = await asyncio.to_thread(media.untrash_last)
        return {"ok": bool(name), "name": name}

    # ---------- чат (Р2-42): ответы пишутся в файл и в окно, в динамик не идут никогда ----------
    async def _cmd_chat_open(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        self.publish(kind="chat_open")
        return {"ok": True}

    async def _cmd_chat_list(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        await asyncio.to_thread(chats.sweep, self.cfg["brain"].get("chat_keep_days", 7))
        return {"ok": True, "chats": await asyncio.to_thread(chats.listing, str(req.get("query", "")))}

    async def _cmd_chat_pin(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Закрепить (pinned=true) или открепить задачу: закреплённая не уходит в архив по сроку."""
        cid = str(req.get("id", ""))
        if not await asyncio.to_thread(chats.exists, cid):
            return {"ok": False, "error": "no chat"}
        await asyncio.to_thread(chats.set_meta, cid, pinned=bool(req.get("pinned", True)))
        return {"ok": True}

    async def _cmd_chat_new(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": True, "id": await asyncio.to_thread(chats.create)}

    async def _cmd_chat_get(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        cid = str(req.get("id", ""))
        self._chat_last = cid
        return {"ok": True, "messages": await asyncio.to_thread(chats.messages, cid),
                "model": await asyncio.to_thread(lambda: chats.meta(cid).get("model", ""))}

    async def _cmd_chat_model(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Модель для одного чата («» — как у голоса). Живой мозг чата закрываем: новый поднимется уже с ней."""
        cid, model = str(req.get("id", "")), str(req.get("model", ""))
        if model not in chats.MODELS:
            return {"ok": False, "error": "model"}
        await asyncio.to_thread(chats.set_meta, cid, model=model)
        if brain := self._chat_brains.pop(cid, None):
            await brain.stop()
        return {"ok": True}

    async def _cmd_chat_delete(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        cid = str(req.get("id", ""))
        if brain := self._chat_brains.pop(cid, None):
            await brain.stop()
        return {"ok": await asyncio.to_thread(chats.delete, cid)}

    async def _cmd_chat_send(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Сообщение в чат. Ответ придёт позже строкой подписки {kind: chat}: ход долгий, держать сокет незачем."""
        cid, text = str(req.get("id", "")), str(req.get("text", "")).strip()
        if not text:
            return {"ok": False, "error": "empty"}
        self.chat_say(cid, "user", text)
        spawn(self._chat_turn(cid, text))
        return {"ok": True}

    async def _cmd_chat_image(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Ctrl+V в окне чата: если в буфере картинка — её путь, окно вставит его в сообщение."""
        path = await asyncio.to_thread(chats.paste_image)
        return {"ok": bool(path), "chat_image": path}

    async def _cmd_chat_dictate(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Голосовой ввод в окне чата (Р2-42): одна фраза с микрофона → текст в поле ввода.

        Без мозга и без озвучки: сказанное ложится в поле, человек поправит и отправит сам. Пустить
        его сразу в мозг значило бы отправлять то, что Whisper расслышал криво. `stop` — второе
        нажатие на кнопку: дописать сейчас, не дожидаясь паузы."""
        if req.get("stop"):
            if self._dictating and self._listen_cancel:
                self._listen_cancel.set()
            return {"ok": True}
        if not self.mic_on():
            return {"ok": False, "dictated": "", "error": t("Микрофон выключен")}
        if self._dictating or self.state in ("listening", "transcribing"):
            return {"ok": False, "dictated": "", "error": t("Микрофон занят")}
        self._dictating = True
        self.stop_speaking()
        self.mic.start()
        self._listen_cancel = asyncio.Event()
        self._discard_recording = False
        self.state = "listening"
        try:
            await self.earcon("listen")
            pcm = await self.recorder.record(self._listen_cancel)
            if self._discard_recording or pcm is None or len(pcm) < audio.RATE * 0.3:
                return {"ok": False, "dictated": "", "error": t("Не расслышал.")}
            self.state = "transcribing"
            text = (await blocking(self.stt.transcribe, pcm)).strip()
            events.emit("chat_dictated", chars=len(text))   # сам текст — только в окно, не в журнал
            return {"ok": bool(text), "dictated": text}
        finally:
            self._dictating = False
            self._last_mic_use = time.monotonic()
            self.state = "thinking" if self.brain.busy else "idle"

    def chat_say(self, cid: str, role: str, text: str) -> None:
        """Запись в чат и в окно. Отсюда же пишут телефон, Telegram и `tell_chat`: общий путь, без озвучки."""
        row = chats.append(cid, role, text)
        self.publish(kind="chat", chat=cid, message=row)

    def chat_note(self, text: str) -> str:
        """«Запиши в чат» голосом: в чат, открытый последним, а если его нет — в постоянный чат «Джарвис».
        Записывается как его собственное сообщение, без ответа мозга: он просил записать, а не спросить."""
        cid = self._chat_last if self._chat_last and chats.exists(self._chat_last) else ""
        if not cid:
            cid = events.load_state().get("chat_voice") or ""
            if not cid or not chats.exists(cid):
                cid = chats.create(title="Джарвис")
                events.save_state(chat_voice=cid)
        self.chat_say(cid, "user", text)
        return cid

    async def chat_ask(self, source: str, text: str) -> str:
        """Телефон и Telegram пишут сюда, а не в голос: у каждого источника свой постоянный чат."""
        key = f"chat_{source}"
        cid = events.load_state().get(key)
        if not cid or not chats.exists(cid):
            cid = chats.create(title={"phone": "Телефон", "telegram": "Telegram"}.get(source, source))
            events.save_state(**{key: cid})
        self.chat_say(cid, "user", text)
        return await self._chat_turn(cid, text, await blocking(history.elsewhere, source, timeout=5))

    async def _chat_turn(self, cid: str, text: str, note: str = "") -> str:
        brain = self._chat_brains.get(cid)
        if brain is None:
            async def on_text(reply: str, cid: str = cid) -> None:
                self.chat_say(cid, "assistant", reply)
            brain = Brain(chats.cfg_with_model(self.cfg, chats.meta(cid).get("model", "")), on_text=on_text, approver=self._approve, asker=self._answer_questions,
                          persist=False, chat=True, resume_id=chats.meta(cid).get("session"))
            self._chat_brains[cid] = brain
        self.publish(kind="chat_busy", chat=cid, busy=True)
        reply = ""
        try:
            if note:
                brain.note(note)
            reply = await brain.ask(text, source="chat")
            if brain.session_id:
                chats.set_meta(cid, session=brain.session_id)
        except Exception as e:
            events.emit("turn_failed", error=repr(e), lane="chat")
            reply = t("Не получилось связаться с мозгом. Подробности в логе.")
            self.chat_say(cid, "assistant", reply)
        finally:
            self.publish(kind="chat_busy", chat=cid, busy=False)
        # процесс мозга на каждый открытый чат тяжёл: закрываем, когда в чате тихо
        loop = asyncio.get_running_loop()
        if old := self._chat_closers.pop(cid, None):
            old.cancel()
        self._chat_closers[cid] = loop.call_later(600, lambda: spawn(self._chat_close(cid)))
        return reply

    async def _chat_close(self, cid: str) -> None:
        brain = self._chat_brains.get(cid)
        if brain and not brain.busy:
            self._chat_brains.pop(cid, None)
            await brain.stop()

    async def _cmd_reminder_set(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """`justday timer 10m` and the island's own buttons"""
        at = float(req.get("at") or 0) or time.time() + float(req.get("seconds") or 0)
        rec = reminders.add(req.get("kind", "timer"), at, req.get("label", ""), req.get("repeat", ""))
        self._reschedule()
        return {"ok": True, "reminder": rec}

    async def _cmd_reminder_cancel(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        gone = reminders.cancel(req.get("which", ""))
        self._reschedule()
        return {"ok": True, "cancelled": len(gone)}

    async def _cmd_reminders(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": True, "reminders": self._reminders_state(), "said": self._reminders_line()}

    async def _cmd_alarm_dismiss(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """The button on the island while it rings"""
        self.dismiss_alarm(req.get("id", ""))
        return {"ok": True}

    async def _cmd_notification_open(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """A tap on a notification: its app comes forward"""
        return {"ok": True, "result": await asyncio.get_running_loop().run_in_executor(
            None, notifications.open_notification_app, req.get("app", ""), req.get("desktop", ""))}

    async def _cmd_video_state(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """The island reports its video (playing / position / closed)"""
        if req.get("closed"):
            self.remember_video(self.video_pos(req.get("pos")))
            self._stop_stream()
            self.island_video = None
            self.publish(video=None, video_last=self.last_video)
        elif self.island_video:
            self.island_video.update(playing=bool(req.get("playing")), pos=float(req.get("pos") or 0))
        return {"ok": True}

    async def _cmd_video_resume(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Продолжить закрытый ролик с той же секунды"""
        return await self.resume_video()

    async def _cmd_video_popin(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Окно mpv → обратно в островок, с того же места"""
        return await self.video_popin()

    async def _cmd_video_drop(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Файл или ссылку бросили на остров"""
        return await self.play_dropped(req.get("target", ""))

    async def _cmd_video_popout(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Island video → its own window, from the same second"""
        v = self.island_video or {}
        pos = self.video_pos(req.get("pos"))
        if v.get("file"):
            # Живой поток отдаётся одному клиенту — его держит островок; окну своя ссылка на ролик.
            media.open_window(v["url"] if v.get("live") else v["file"], pos, v.get("title", ""), bool(req.get("fullscreen")))
        self.remember_video(pos, in_window=True)
        self._stop_stream()
        self.island_video = None
        self.publish(video=None, video_last=self.last_video)
        return {"ok": True}

    async def _cmd_emoji(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Сетка и поиск; ассистент ищет в том же наборе"""
        found = glyphs.search(req.get("query", ""), int(req.get("limit") or 400),
                              req.get("group", ""))
        # Ключ «emoji», а не «items»: ответы приходят островку тем же путём, что и всё
        # остальное, и общее имя столкнулось бы со списком входящих.
        return {"ok": True, "emoji": found, "groups": glyphs.load()["groups"]}

    async def _cmd_emoji_use(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Выбрали символ: в буфер и в то окно, где курсор"""
        def _use() -> dict:
            return glyphs.use(req.get("char", ""), paste=req.get("paste", True), ready=self._focus_back,
                              app=self._last_active_app())
        return await asyncio.get_running_loop().run_in_executor(None, _use)

    async def _cmd_apps(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Лаунчер: программы, игры, открытые окна"""
        found = await asyncio.get_running_loop().run_in_executor(
            None, lambda: launcher.items(req.get("query", ""), int(req.get("limit") or 40)))
        return {"ok": True, "apps": found}

    async def _cmd_app_config(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """«Настроить приложение» в доке: get | set | reset своего ярлыка"""
        did = str(req.get("id", ""))
        did = did if did.endswith(".desktop") else f"{did}.desktop"
        op = req.get("op", "get")
        if op == "set":
            r = await asyncio.to_thread(desktop.set_app_config, did, str(req.get("name", "")), str(req.get("icon", "")),
                                        str(req.get("exec", "")), bool(req.get("autostart")))
        elif op == "reset":
            r = await asyncio.to_thread(desktop.reset_app_config, did)
        else:
            r = {"ok": True}
        return {**r, "app_config": await asyncio.to_thread(desktop.app_config, did)}

    async def _cmd_apps_run(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        if req.get("kind") == "link":  # играет долго и сам спрашивает про микс: ответ островку не ждём
            spawn(self.play_music(str(req.get("id", ""))))
            return {"ok": True, "kind": "link"}
        drop = [str(f) for f in (req.get("files") or [])]
        return await asyncio.get_running_loop().run_in_executor(
            None, lambda: launcher.run(req.get("kind", "app"), str(req.get("id", "")), drop))

    async def _cmd_layout(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Островок спрашивает при подключении: публикуем только смены"""
        got = await asyncio.get_running_loop().run_in_executor(None, desktop.layout_now)
        if got:
            self._layout = got
        return {"ok": True, "layout": got}

    async def _cmd_layout_next(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Нажали на раскладку в полосе лотка"""
        await asyncio.get_running_loop().run_in_executor(None, desktop.layout_switch)
        await asyncio.sleep(0.08)   # плазме нужен миг: спрошенная сразу раскладка ещё прежняя
        got = await asyncio.get_running_loop().run_in_executor(None, desktop.layout_now)
        if got:
            self._layout = got
            self.publish(layout=got)
        return {"ok": True, "layout": got}

    async def _cmd_notify_watch(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Островок сам стал сервером — подслушивать больше незачем"""
        want = bool(req.get("on", True))
        if want != self._notify_watch:
            self._notify_watch = want
            if not want and self._notify_proc and self._notify_proc.returncode is None:
                self._notify_proc.kill()
            log.info("уведомления: %s", "слушаем шину" if want else "их показывает островок")
        return {"ok": True, "watch": self._notify_watch}

    async def _cmd_trash_put(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Бросили файлы на корзину"""
        paths = [str(f) for f in (req.get("files") or []) if str(f).strip()]
        got = await asyncio.get_running_loop().run_in_executor(None, dock.trash_put, paths)
        self._trash_full = bool(got.get("trash_full"))
        self.publish(trash_full=self._trash_full)
        return got

    async def _cmd_models(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Что сейчас держит память и сколько"""
        loop = asyncio.get_running_loop()
        free = bool(req.get("free"))
        if free:
            freed_stt = await loop.run_in_executor(None, self.stt.unload)
            await loop.run_in_executor(None, self.tts.nudge, "sleep")
        else:
            freed_stt = False
        voice = await loop.run_in_executor(None, self._voice_ping)
        return {"ok": True, "freed": free, "stt": {
            "loaded": self.stt._model is not None, "freed": freed_stt,
            "idle_minutes": round((time.monotonic() - self.stt.last_use) / 60, 1),
            "unload_after": self.cfg["stt"].get("idle_unload_minutes", 15),
        }, "tts": voice, "memory": sysload.memory(), "gpu": sysload.gpu()}

    async def _cmd_apps_catalog(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Меню приложений: разделы, значки, закреплённое — одним куском"""
        got = await asyncio.get_running_loop().run_in_executor(None, launcher.catalog)
        return {"ok": True, "catalog": got | {"user": session.user(), "session": session.actions()}}

    async def _cmd_apps_pin(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return launcher.pin(str(req.get("kind", "app")), str(req.get("id", "")), req.get("on"))

    async def _cmd_apps_unsuggest(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return launcher.unsuggest(str(req.get("kind", "app")), str(req.get("id", "")))

    async def _cmd_apps_folder(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return launcher.folder(str(req.get("name", "")), str(req.get("kind", "app")), str(req.get("id", "")), req.get("on"))

    async def _cmd_dock(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Что закреплено в доке и чем ловить открытые окна"""
        got = await asyncio.get_running_loop().run_in_executor(None, dock.catalog)
        if isinstance(got, dict) and (got.get("items") or []):
            self._dock = got
        return {"ok": True, "dock": got, **({"windows": self._windows} if self._windows_sent else {})}

    async def _cmd_window_do(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Поднять, свернуть или закрыть окно по его номеру"""
        what, wid = str(req.get("action", "focus")), str(req.get("id", ""))
        if what not in ("focus", "minimize", "close"):
            resp = {"ok": False, "error": f"нет такого действия: {what}"}
        else:
            await asyncio.get_running_loop().run_in_executor(None, desktop.windows, what, "", wid)
            resp = {"ok": True}
        return resp

    async def _cmd_window_thumb(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """JPEG preview of one window for dock hover cards"""
        wid = str(req.get("id", ""))
        try:
            got = await asyncio.get_running_loop().run_in_executor(
                None, desktop.window_thumb, wid)
            if not isinstance(got, dict):
                got = {"ok": False, "error": "bad thumb result"}
        except Exception as e:
            log.warning("window_thumb failed: %s", e)
            got = {"ok": False, "error": str(e)[:200]}
        return {"cmd": "window_thumb", "id": wid, **got}

    async def _cmd_dock_icons(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Screen rects of dock icons → genie minimize target"""
        icons = req.get("icons") or {}
        if not isinstance(icons, dict):
            resp = {"ok": False, "error": "icons must be an object"}
        else:
            replace = req.get("replace", True)
            # reconfigure=True only when the island needs a fresh genie map now
            # (minimize); default None = debounced, avoids Plasma thrash.
            recon = req.get("reconfigure")
            got = await asyncio.get_running_loop().run_in_executor(
                None, lambda: desktop.publish_dock_icons(
                    icons, replace=bool(replace),
                    reconfigure=None if recon is None else bool(recon)))
            resp = got
        return resp

    async def _cmd_dock_pin(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        # Пустой id — программа активного окна (горячая клавиша Meta+P).
        ident = str(req.get("id", ""))
        kind = str(req.get("kind", "app"))
        on = req.get("on")
        loop = asyncio.get_running_loop()
        if ident:
            got = await loop.run_in_executor(None, dock.pin, kind, ident, on)
        else:
            got = await loop.run_in_executor(None, dock.pin_focused, on)
        if got.get("ok"):
            # pin/unpin returns catalog fields; keep last good dock
            if isinstance(got, dict) and got.get("items"):
                self._dock = got
            self.publish(dock=got)
        return got

    async def _cmd_tray_hide(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Убрать значок из полосы лотка или вернуть его"""
        aliases = req.get("aliases") or []
        if not isinstance(aliases, list):
            aliases = []
        got = await asyncio.get_running_loop().run_in_executor(
            None, lambda: dock.hide_tray(str(req.get("id", "")), req.get("on"),
                                         [str(a) for a in aliases]))
        if got.get("ok"):
            self._adopt(config.load())
            self.publish(settings=island.settings_snapshot(self.cfg))
        return got

    async def _cmd_mascots(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Какие маскоты есть и какой выбран"""
        got = await asyncio.get_running_loop().run_in_executor(None, mascot.catalog)
        return {"ok": True, "mascots": got}

    async def _cmd_characters(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Какие характеры есть: встроенные и свои из ~/.local/share/justday/characters"""
        got = await asyncio.get_running_loop().run_in_executor(None, persona.catalog)
        return {"ok": True, "characters": got}

    async def _cmd_persona_pick(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Выбрать характер со всем, что он приносит: обращение, мат, цвет островка, маскот"""
        if self._peer_is_ai(writer):
            return {"ok": False, "error": "характер меняет только человек"}
        name = str(req.get("id", ""))
        if name not in persona.presets():
            return {"ok": False, "error": f"нет характера {name!r}"}
        await asyncio.get_running_loop().run_in_executor(None, persona.pick, name)
        return {"ok": True, "restart_needed": self.reload_settings()}

    async def _cmd_folder_list(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Что внутри закреплённой папки"""
        got = await asyncio.get_running_loop().run_in_executor(
            None, dock.folder_items, str(req.get("path", "")))
        return got

    async def _cmd_folder_open(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Открыть файл или папку из стопки"""
        path = str(req.get("path", "")).strip()
        if path:
            await asyncio.get_running_loop().run_in_executor(
                None, desktop.open_external, path)
        return {"ok": bool(path)}

    async def _cmd_file_job_open(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Нажали на кольцо копирования: открыть папку, куда едут файлы"""
        dest = next((j["dest"] for j in self._file_jobs.state() if j["id"] == req.get("id")), "")
        folder = await asyncio.get_running_loop().run_in_executor(None, filejobs.folder_of, dest)
        if folder:
            await asyncio.get_running_loop().run_in_executor(None, desktop.open_external, folder)
        return {"ok": bool(folder)}

    async def _cmd_trash_empty(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Очистить корзину: подтверждение спрашивает тот, кто просит"""
        got = await asyncio.get_running_loop().run_in_executor(None, dock.trash_empty)
        self._trash_full = bool(got.get("trash_full"))
        self.publish(trash_full=self._trash_full)
        return got

    async def _cmd_dock_arrange(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Новый порядок после перетаскивания"""
        keys = [str(k) for k in (req.get("keys") or [])]
        got = await asyncio.get_running_loop().run_in_executor(None, dock.arrange, keys)
        if isinstance(got, dict) and (got.get("items") or []):
            self._dock = got
        self.publish(dock=got)
        return {"ok": True, "dock": got}

    async def _cmd_session_do(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Выход, перезагрузка, выключение — опасное только с подтверждением"""
        return session.run(str(req.get("what", "")), confirm=bool(req.get("confirm")))

    async def _cmd_menu(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Открыть «Пуск» — меню или поиск, как выбрано в настройках (клавиша Windows, `justday menu`)"""
        self.publish(menu="toggle" if req.get("toggle") else bool(req.get("open", True)))
        return {"ok": True}

    async def _cmd_edit(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Режим правки в островке: значки дрожат и переставляются (`justday edit`)"""
        if req.get("pult"):   # правка пульта, а не островка: без неё до неё не дотянуться без мыши
            self.publish(menuEdit=True)
        else:
            self.publish(edit="toggle" if req.get("toggle") else bool(req.get("on", True)))
        return {"ok": True}

    async def _cmd_clip_list(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": True, "clip": clipboard.items(int(req.get("limit") or 60),
                                                    req.get("query", "")),
                "paused": clipboard.paused(), "skipped": clipboard.skipped()["count"]}

    async def _cmd_history(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Что сказано и что ответили, с поиском — страница истории"""
        from . import history

        return {"ok": True, "talk": history.items(req.get("query", ""), int(req.get("limit") or 80))}

    async def _cmd_clip_use(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return await asyncio.get_running_loop().run_in_executor(
            None, lambda: clipboard.put_back(str(req.get("which", "")), paste=req.get("paste", True),
                                             ready=self._focus_back, app=self._last_active_app()))

    async def _cmd_clip_forget(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": clipboard.forget(str(req.get("which", "")))}

    async def _cmd_clip_wipe(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": True, "forgotten": clipboard.wipe()}

    async def _cmd_clip_pause(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"ok": True, "paused": clipboard.pause(bool(req.get("on", True)))}

    async def _cmd_clip_pin(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        on = req.get("on")
        return {"cmd": "clip_pin", **clipboard.pin(str(req.get("which", "")),
                                                   None if on is None else bool(on))}

    async def _cmd_clip_edit(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"cmd": "clip_edit", **clipboard.edit(str(req.get("which", "")),
                                                     str(req.get("text", "")))}

    async def _cmd_clip_text(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return {"cmd": "clip_text", **clipboard.text_of(str(req.get("which", "")))}

    async def _cmd_voice_mute(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Кнопка «молчи» на островке — то же, что `justday voice mute`"""
        # «on» здесь значит «пусть говорит», как его и посылает островок. Раньше тут стояло
        # отрицание, и кнопка работала наоборот: человек нажимал «говорить», голос
        # выключался, кнопка возвращалась в «молчит» — и так сколько ни нажимай.
        await self.set_voice(bool(req.get("on", True)))
        return {"ok": True, "muted": bool(self.cfg["tts"].get("muted"))}

    async def _cmd_panel(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Открыть на островке нужную панель (горячая клавиша, `justday emoji`)"""
        which = str(req.get("which", ""))
        if which not in ("day", "emoji", "clip", "mixer", "plans", "claude", "load", "widgets", "apps", ""):
            resp = {"ok": False, "error": f"нет такой панели: {which}"}
        elif which == "apps":     # Alt+Space → Spotlight-поиск, не полное меню
            self.publish(menu="search")
            resp = {"ok": True, "panel": "search"}
        else:
            self.publish(panel=which)
            resp = {"ok": True, "panel": which}
        return resp

    async def _cmd_load(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Нагрузка машины одним взглядом"""
        return {"ok": True, "load": await self.load_snapshot(), }

    async def _cmd_load_watch(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Островок открыл монитор: присылать раз в секунду"""
        self.load_watchers = max(0, self.load_watchers + (1 if req.get("on", True) else -1))
        if self.load_watchers > 0:
            self._load_wake.set()
        return {"ok": True, "watching": self.load_watchers > 0}

    async def _cmd_reload_settings(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """After `justday config set`: hot-apply what can be"""
        config._KEYRING_CACHE.clear()
        providers._SECRETS.clear()
        return {"ok": True, "restart_needed": self.reload_settings()}

    async def _cmd_approve(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        if self._peer_is_ai(writer):
            return self._ai_cannot_approve()
        return self._settle_approval("approve")

    async def _cmd_deny(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        return self._settle_approval("deny")

    @staticmethod
    def _ai_cannot_approve() -> dict:
        return {"ok": False, "error": "подтверждает только человек: кнопкой, голосом или в Telegram"}

    def _settle_approval(self, cmd: str) -> dict:
        pending = self._approval is not None and not self._approval.done()
        if pending:
            self._approval.set_result((cmd == "approve" and (self._ask_choices or ["allow"])[0]) or "deny")
        return {"ok": pending, "error": None if pending else "nothing awaits approval"}

    async def _cmd_sessions_watch(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Страницу сессий открыли (on) или закрыли: присылать список, пока смотрят."""
        if req.get("on", True):
            self._sessions_until = time.monotonic() + 45      # QML подтверждает раз в 30 с
            self._sessions_wake.set()
        else:
            self._sessions_until = 0.0
        return {"ok": True}

    async def _cmd_config_set(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Одна настройка из окна острова — то же, что `justday config set`, без запуска процесса."""
        # Мозг не должен менять настройки сам: через них снимается его же защита (права, поставщики).
        if self._peer_is_ai(writer):
            return {"ok": False, "error": "настройки меняет только человек: окном острова или командой в терминале"}
        loop = asyncio.get_running_loop()
        try:
            value = await loop.run_in_executor(None, manage.set_setting, str(req.get("key", "")), str(req.get("value", "")))
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "value": value, "restart_needed": self.reload_settings()}

    async def _cmd_autostart(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Автозапуск из знакомства в островке: на Windows установщик больше не спрашивает это сам."""
        from . import manage

        state = req.get("state") if req.get("state") in ("on", "off") else None
        r = await asyncio.get_running_loop().run_in_executor(None, manage.autostart, state)
        return {"ok": True, "autostart": r["enabled"]}

    async def _cmd_free_key(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Бесплатный ключ из первого знакомства в островке: прямо в связку, мимо файлов и командной строки.

        Список поставщиков нужен и для ответа без ключа: островок рисует по нему карточки со ссылками."""
        from . import freellm

        if not req.get("id"):
            got = {"ok": True, "free": [{**p, "has": bool(providers.secret_get(p["id"]))} for p in freellm.FREE]}
            if config.WINDOWS:  # карточка Claude в знакомстве: вошёл человек подпиской или ещё нет
                from . import manage

                got["claude_in"] = bool(await asyncio.get_running_loop().run_in_executor(None, manage.claude_signed_in))
            return got
        if self._peer_is_ai(writer):
            return {"ok": False, "error": "ключи кладёт только человек"}
        pid, key = str(req["id"]), str(req.get("key", "")).strip()
        if pid not in {p["id"] for p in freellm.FREE} or not key:
            return {"ok": False, "error": "нет такого поставщика или пустой ключ"}
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, providers.secret_set, pid, key)
        try:
            # Только новым: раньше отвечал прежний поставщик, и негодный ключ показывался как рабочий.
            await loop.run_in_executor(None, lambda: freellm.chat(
                [{"role": "user", "content": "Скажи одно слово: работаю"}], only=pid))
        except RuntimeError as e:
            return {"ok": False, "free_saved": pid, "error": str(e)}
        return {"ok": True, "free_saved": pid, "error": ""}

    async def _cmd_wake_check(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Кнопка «Проверить» у имени: 4 секунды слушаем и говорим, что услышали и то ли это имя."""
        if not self.cfg["wakeword"]["enabled"] or not self.cfg["audio"].get("microphone", True):
            return {"ok": False, "error": "включи слово пробуждения и микрофон"}
        spawn(self._wake_check())
        return {"ok": True}

    async def _wake_check(self) -> None:
        import numpy as np

        from . import namespot
        frames: list = []
        cb = lambda f: frames.append(np.array(f, copy=True))  # noqa: E731
        self.mic.subscribe(cb)
        await asyncio.sleep(4)
        self.mic.unsubscribe(cb)
        text = ""
        if frames:
            text = (await blocking(self.stt.transcribe_head, np.concatenate(frames)))[0]
        variants = self._spotter.variants if self._spotter else namespot.spellings(self._wake_names(self.cfg))
        self.publish(kind="wake_check", heard=text, matched=bool(text) and namespot.split_name(text, variants)[0])

    async def _cmd_ladders(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        from . import ladders
        return {"ok": True, "cards": await asyncio.to_thread(ladders.cards, self.cfg)}

    async def _cmd_modules(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        from . import modules

        return {"ok": True, "modules": await asyncio.get_running_loop().run_in_executor(None, modules.listing)}

    async def _cmd_module_restart(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        from . import modules

        if self._peer_is_ai(writer):
            return {"ok": False, "error": "модули перезапускает человек: кнопкой в настройках"}
        mid = str(req.get("id", ""))
        # Демон перезапускает сам себя: ответ уходит раньше, чем systemd его остановит.
        # То же с островом: перезапуск гасит окно, из которого пришла просьба.
        if mid in ("daemon", "ui"):
            asyncio.get_running_loop().call_later(0.5, modules.restart, mid)
            return {"ok": True, "how": "restart"}
        return await asyncio.get_running_loop().run_in_executor(None, modules.restart, mid)

    async def _cmd_update_run(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        from . import modules

        if self._peer_is_ai(writer):
            return {"ok": False, "error": "обновляет человек: кнопкой"}
        res = await asyncio.get_running_loop().run_in_executor(None, modules.update_in_background, bool(req.get("back")))
        # Банер жил до следующей проверки через несколько часов: нажал «Обновить», окно закрылось, открыл —
        # снова «Обновите». Перепроверяем сразу (без сети: ветка уже подтянута) и после конца работы.
        asyncio.get_running_loop().create_task(self._recheck_update())
        return res

    async def _recheck_update(self) -> None:
        from . import manage

        loop = asyncio.get_running_loop()
        for wait in (2, 40, 120):
            await asyncio.sleep(wait)
            try:
                st = await loop.run_in_executor(None, manage.update_status, False)
            except Exception:
                continue
            self.update_info = st if st.get("ok") and st.get("behind") else None
            self.publish(update=self.update_info)
            if not self.update_info:
                return

    async def _cmd_parts_install(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Этап 2 установки из острова: доставить части в фоне. Качает гигабайты: решает человек, а не ИИ —
        знакомство начинает сама, остановить можно там же (parts_stop)."""
        from . import modules

        if self._peer_is_ai(writer):
            return {"ok": False, "error": "ставит человек: кнопкой"}
        names = [str(n) for n in (req.get("names") or [])]
        loop = asyncio.get_running_loop()

        def changed() -> None:  # из потока докачки: карточка знакомства писала «качается» и после отказа
            loop.call_soon_threadsafe(lambda: self.publish(parts=modules.parts_state()))

        return await loop.run_in_executor(None, modules.parts_in_background, names, changed)

    async def _cmd_parts_state(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        from . import modules

        return {"ok": True, "parts": modules.parts_state()}

    async def _cmd_parts_stop(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Остановить докачку частей, начатую знакомством."""
        from . import modules

        return await asyncio.get_running_loop().run_in_executor(None, modules.parts_stop)

    async def _cmd_terminal_run(self, req: dict, writer: asyncio.StreamWriter) -> dict:
        """Показать одно из заранее известных действий в окне терминала (обновление, журнал, голос)."""
        if self._peer_is_ai(writer):
            return {"ok": False, "error": "терминал открывает только человек: кнопкой в настройках"}
        return self._open_terminal(str(req.get("what", "")))

    def _open_terminal(self, what: str) -> dict:
        job = TERMINAL_JOBS.get(what)
        if not job:
            return {"ok": False, "error": f"нет такого действия: {what}"}
        if config.WINDOWS:
            return self._terminal_run_windows(what)
        argv = desktop.terminal_command(*job)
        if not argv:
            return {"ok": False, "error": "не нашёл терминал: kitty, konsole, alacritty, foot, wezterm или xterm"}
        subprocess.Popen(desktop.detached(argv), start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}

    @staticmethod
    def _claude_console(exe: str | None) -> str:
        """Строка для cmd: войти в Claude, а если Claude Code ещё нет — сначала поставить его.

        Команда установки — официальная (code.claude.com/docs/en/setup), без прав администратора. Строкой,
        а не списком: cmd снимает только внешние кавычки, а subprocess экранировал бы внутренние через \\"."""
        login = f'"{exe or config.HOME / ".local/bin/claude.exe"}" auth login'
        setup = '' if exe else 'powershell -NoProfile -Command "irm https://claude.ai/install.ps1 | iex" && '
        return f'cmd /k "{setup}{login}"'

    @staticmethod
    def _terminal_run_windows(what: str) -> dict:
        """На Windows терминала Linux нет, и кнопки «Журнал» и «Войти» молча ничего не делали."""
        if what == "logs":
            os.startfile(config.STATE_DIR / "daemon.log")  # type: ignore[attr-defined]
            return {"ok": True}
        if what != "claude_login":
            return {"ok": False, "error": "на Windows этого пока нет"}
        # Своя консоль нужна: claude просит вернуть туда код, если браузер его не передал сам.
        subprocess.Popen(CommandsMixin._claude_console(shutil.which("claude")),
                         creationflags=subprocess.CREATE_NEW_CONSOLE)  # type: ignore[attr-defined]
        return {"ok": True}

    # «команда» → имя метода. Собирается из имён `_cmd_*` выше, чтобы список не приходилось вести руками.
    COMMANDS: ClassVar[dict[str, str]] = {k[5:]: k for k in list(locals()) if k.startswith("_cmd_")}
