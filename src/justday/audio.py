"""Microphone capture and playback through PipeWire's own CLI tools (pw-record / pw-play).

Using the PipeWire tools avoids PortAudio device-name guessing and lets us target a
specific source node (e.g. a USB mic) even when the system default is a virtual mic.
"""
from __future__ import annotations

import asyncio
import logging
import subprocess
import threading
import time

import numpy as np

from . import config

log = logging.getLogger("justday.audio")

RATE = 16000
FRAME = 1280  # 80 ms — the frame size openWakeWord expects


def find_node(substring: str, kind: str = "sources") -> str | None:
    """Resolve a substring (e.g. 'Samson') to a full PipeWire node name."""
    if not substring or config.WINDOWS:  # pactl там нет, а смена микрофона роняла перечитывание настроек
        return None
    out = subprocess.run(["pactl", "list", "short", kind], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) > 1 and substring.lower() in parts[1].lower() and not parts[1].endswith(".monitor"):
            return parts[1]
    return None


class Microphone:
    """Continuous 16 kHz mono int16 stream. Frames are delivered to subscribers from a reader thread."""

    RESTART_DELAY = 2.0   # первая пауза перед перезапуском pw-record; дальше удваивается до 30 с

    def __init__(self, source_substring: str = "", speakers: bool = False):
        self.source = find_node(source_substring) if source_substring and not config.WINDOWS else None
        self.speakers = speakers  # слушать то, что играет в динамиках (режим конференции), а не микрофон
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._subscribers: list = []
        self._lock = threading.Lock()
        self.seq = 0  # number of the frame being delivered (read it inside a subscriber)
        self._deaths = 0  # сколько раз подряд pw-record умер быстро: от этого пауза перед новым

    def _start_windows(self) -> None:
        """pw-record на Windows нет: тот же поток кадров по 80 мс через PortAudio (sounddevice)."""
        import sounddevice as sd

        def cb(data, frames, when, status) -> None:
            frame = np.frombuffer(bytes(data), dtype=np.int16)
            self.seq += 1
            with self._lock:
                subs = list(self._subscribers)
            for sub in subs:
                try:
                    sub(frame)
                except Exception:
                    log.exception("mic subscriber failed")

        self._proc = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME, callback=cb)
        self._proc.start()

    def start(self) -> None:
        if config.WINDOWS:
            if self._proc is None:
                self._start_windows()
            return
        if self._proc and self._proc.poll() is None:
            return
        cmd = ["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--raw"]
        if self.source:
            cmd += ["--target", self.source]
        if self.speakers:
            cmd += ["-P", "{ stream.capture.sink=true }"]
        cmd.append("-")
        log.info("mic start: %s", " ".join(cmd))
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._thread = threading.Thread(target=self._reader, daemon=True, name="mic")
        self._thread.start()

    def stop(self) -> None:
        if self._proc:
            if config.WINDOWS:
                self._proc.close()
            else:
                self._proc.terminate()
            self._proc = None

    def _reader(self) -> None:
        proc = self._proc
        started = time.monotonic()
        nbytes = FRAME * 2
        while proc and proc.poll() is None:
            data = proc.stdout.read(nbytes)
            if not data or len(data) < nbytes:
                break
            frame = np.frombuffer(data, dtype=np.int16)
            self.seq += 1
            with self._lock:
                subs = list(self._subscribers)
            for cb in subs:
                try:
                    cb(frame)
                except Exception:  # a broken subscriber must not kill the mic
                    log.exception("mic subscriber failed")
        log.warning("mic reader ended")
        # pw-record умирает сам — перезапуск PipeWire, выдернутая гарнитура, — и раньше микрофон на этом
        # кончался до нажатия кнопки: слово пробуждения молчало часами (327 «mic reader ended» в
        # журнале, Р-16). Если нас не останавливали, поднимаемся снова; падает раз за разом — реже.
        if proc is None or self._proc is not proc:
            return
        self._deaths = 0 if time.monotonic() - started > 30 else self._deaths + 1
        time.sleep(min(30.0, self.RESTART_DELAY * 2 ** max(0, self._deaths - 1)))
        if self._proc is proc:
            self._proc = None
            self.start()

    def subscribe(self, cb) -> None:
        with self._lock:
            self._subscribers.append(cb)

    def unsubscribe(self, cb) -> None:
        with self._lock:
            if cb in self._subscribers:
                self._subscribers.remove(cb)


def onnx_model(name: str) -> str:
    """Path to an openwakeword model, fetched on first use.

    The pip package ships without its model files, and its own resources folder lives inside the
    virtualenv — where a reinstall wipes it. They belong with the user's data instead:
    ~/.local/share/justday/models, downloaded once and kept."""
    from openwakeword.utils import download_models

    path = config.MODELS_DIR / name
    if not path.exists():
        config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
        log.info("first run: downloading %s", name)
        download_models(model_names=["hey_jarvis"], target_directory=str(config.MODELS_DIR))
        for spare in config.MODELS_DIR.glob("*.tflite"):  # we always run the ONNX ones
            spare.unlink()
    return str(path)


class LoudnessVAD:
    """Конец фразы по громкости — для Windows без части «речь» (нет openwakeword и onnxruntime).

    Речь — это кадр на 12 дБ громче тишины комнаты; тишину узнаём сами, медленно подтягивая её
    к самым тихим кадрам. ponytail: громкий фон (вентилятор, музыка) примет за речь; тогда — Silero
    VAD в onnxruntime, как на Linux."""

    def __init__(self):
        self.reset_states()

    def reset_states(self) -> None:
        self.floor = -50.0

    def predict(self, frame: np.ndarray, frame_size: int = 640) -> float:
        rms = float(np.sqrt((frame.astype(np.float32) ** 2).mean())) / 32768.0
        db = 20 * np.log10(rms + 1e-9)
        self.floor = min(db, self.floor + 0.05)  # вниз сразу, вверх — по 0,05 дБ за кадр
        return 1.0 if db > self.floor + 12 else 0.0


def voice_activity_model():
    """Silero VAD: what tells the recorder that the phrase is over."""
    try:
        from openwakeword.vad import VAD
    except ImportError:
        return LoudnessVAD()

    return VAD(model_path=onnx_model("silero_vad.onnx"))


class UtteranceRecorder:
    """Record one utterance: wait for speech, stop after trailing silence (Silero VAD).

    Модель пауз грузится при первой записи, а не в конструкторе: в наборе без распознавания речи
    её в окружении нет вовсе, и демон должен запускаться — он просто никогда не начнёт запись."""

    def __init__(self, mic: Microphone, silence_s: float, no_speech_timeout_s: float, max_s: float,
                 silence_long_s: float = 2.2, long_after_s: float = 5.0, speculate_after_s: float = 0.0):
        self.mic = mic
        self._vad = None
        self.silence_s = silence_s
        self.no_speech_timeout_s = no_speech_timeout_s
        self.max_s = max_s
        # Терпение к паузам растёт вместе с тем, как долго человек говорит. Короткая команда
        # («открой дискорд») должна обрываться быстро, иначе ассистент кажется тугим. Но когда
        # человек надиктовывает беду на полминуты, он думает вслух и молчит по секунде с лишним —
        # и одна такая пауза обрывала его на полуслове, а огрызок уходил в работу как готовая
        # просьба. Поэтому после long_after_s речи порог паузы становится silence_long_s.
        self.silence_long_s = max(silence_s, silence_long_s)
        self.long_after_s = long_after_s
        # Пауза, после которой начинаем распознавать, не дожидаясь конца просьбы (0 — не начинать). Распознавание
        # занимает ~0,5 с, а конца ждать целую секунду тишины: если запустить его на середине ожидания, к
        # решению «он закончил» текст уже готов. Если человек заговорил снова — готовое выбрасывается.
        self.speculate_after_s = speculate_after_s
        self.speculated: np.ndarray | None = None  # запись, отданная на раннее распознавание и ещё годная
        # Через сколько тишины спросить Smart Turn (turn.py), закончена ли мысль; 0 — не спрашивать, ждать обычную паузу.
        self.smart_after_s = 0.0

    def patience(self, spoken_s: float) -> float:
        """Сколько тишины считать концом просьбы, если человек говорит уже spoken_s секунд."""
        if spoken_s >= self.max_s:
            # Заговорился дольше отведённого. Рубить по секундомеру нельзя: именно так его и
            # обрывало — ровно на сороковой секунде, посреди слова, и половина просьбы уходила
            # в работу как целая. Поэтому после срока ждём ближайшей паузы, а не её конца.
            return 0.5
        return self.silence_long_s if spoken_s >= self.long_after_s else self.silence_s

    @property
    def hard_max_s(self) -> float:
        """Предел, на котором запись обрывается чем бы человек ни был занят.

        Нужен не против человека, а против микрофона: включённый телевизор или зависшая гарнитура
        «говорят» без паузы сколько угодно, и без потолка запись не кончится никогда."""
        return min(300.0, self.max_s * 3)

    @property
    def vad(self):
        if self._vad is None:
            self._vad = voice_activity_model()
        return self._vad

    async def record(self, cancel: asyncio.Event, prefill=None, speculate=None) -> np.ndarray | None:
        """`prefill()` → (mic seq, frame) pairs already heard (speech in progress, e.g. after the assistant's name).

        `speculate(pcm)` зовут, когда пауза дошла до `speculate_after_s`, а конец ещё не решён: пока что записанное
        отдаётся на распознавание. Годится результат, только если к концу записи `self.speculated` не сброшен —
        то есть человек после этого не заговорил. Короткая просьба только: после `long_after_s` речи пауза
        в середине фразы обычна, и распознавать на каждой — выбрасывать почти всё."""
        self.speculated = None
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        cb = lambda f: loop.call_soon_threadsafe(q.put_nowait, (self.mic.seq, f))  # noqa: E731
        if self._vad is None:  # загрузка ONNX (и скачивание, если файла нет) — не в цикле событий (Р-33)
            await asyncio.to_thread(lambda: self.vad)
        self.vad.reset_states()
        frames: list[np.ndarray] = []
        pre_roll: list[np.ndarray] = []
        speech = False
        silence = 0.0
        asked = False  # Smart Turn спрашиваем один раз за каждую паузу, а не на каждом кадре
        started = time.monotonic()
        held: list[np.ndarray] = []
        self.mic.subscribe(cb)
        try:
            if prefill is not None:
                # frames are delivered one at a time to every subscriber in order, so everything before the first
                # frame we got has already reached the prefill source: no gap and no overlap
                try:
                    first = await asyncio.wait_for(q.get(), timeout=2)
                finally:
                    got, prefill = prefill(), None  # always collect it: the source keeps buffering until asked
                frames = [f for s, f in got if s < first[0]]
                speech = True
                held.append(first[1])
            while not cancel.is_set():
                try:
                    frame = held.pop() if held else (await asyncio.wait_for(q.get(), timeout=0.5))[1]
                except TimeoutError:
                    if time.monotonic() - started > self.no_speech_timeout_s and not speech:
                        return None
                    continue
                p = float(self.vad.predict(frame, frame_size=640))
                if not speech:
                    pre_roll = ([*pre_roll, frame])[-4:]  # keep ~320 ms before onset
                    if p > 0.5:
                        speech = True
                        frames.extend(pre_roll)
                    elif time.monotonic() - started > self.no_speech_timeout_s:
                        return None
                    continue
                frames.append(frame)
                silence = silence + FRAME / RATE if p < 0.3 else 0.0
                spoken = len(frames) * FRAME / RATE
                if silence == 0.0:
                    self.speculated = None  # заговорил снова: раннее распознавание неполное
                    asked = False
                elif self.smart_after_s > 0 and not asked and silence >= self.smart_after_s and spoken - silence >= 0.4:
                    asked = True
                    from . import turn
                    p_end = await asyncio.to_thread(turn.complete, np.concatenate(frames))
                    if p_end is not None and p_end > 0.5:
                        break
                elif (speculate and self.speculated is None and silence >= self.speculate_after_s > 0
                      and spoken - silence < self.long_after_s and spoken - silence >= 0.4):
                    self.speculated = np.concatenate(frames)
                    speculate(self.speculated)
                if silence >= self.patience(spoken - silence) or spoken >= self.hard_max_s:
                    break
            if not frames:
                return None
            # cancel = "stop listening now": still return what we have
            return np.concatenate(frames)
        finally:
            self.mic.unsubscribe(cb)


# pw-play читает трубу в темпе звука, так что дольше длины звука плюс запас он ждать не должен.
# Когда PipeWire замирал (после сна, пропала колонка), pw-play висел вечно, `playing` не гас,
# и ход стоял в wait_speech_done до перезапуска.
PLAY_SLACK_S = 15


def _hung(proc: asyncio.subprocess.Process) -> None:
    log.warning("pw-play завис, обрываю")
    if proc.returncode is None:
        proc.kill()


class Player:
    """Plays int16 mono PCM through pw-play; stop() cuts playback immediately.

    `volume` is JustDay's own level (0–100): it sets the volume of our stream, so the assistant can be
    made quieter without touching the system volume — and without touching what other apps play."""

    def __init__(self, sink_substring: str = "", volume: int = 100):
        self.sink = find_node(sink_substring, "sinks") if sink_substring and not config.WINDOWS else None
        self.volume = volume
        self._proc: asyncio.subprocess.Process | None = None

    def _cmd(self, rate: int) -> list[str]:
        cmd = ["pw-play", "--rate", str(rate), "--channels", "1", "--format", "s16", "--raw",
               "--volume", f"{max(0, min(100, int(self.volume))) / 100:.3f}"]
        if self.sink:
            cmd += ["--target", self.sink]
        return [*cmd, "-"]

    async def _play_windows(self, pcm: np.ndarray, rate: int) -> None:
        """pw-play на Windows нет; winsound есть в самом Python. Громкость Джарвиса — масштабом звука,
        системную не трогаем, как и на Linux.
        ponytail: фраза целиком, без потока — для облачных голосов речь начнётся на полсекунды позже."""
        import io
        import wave
        import winsound

        pcm = (pcm.astype(np.float32) * max(0, min(100, int(self.volume))) / 100).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm.tobytes())
        self._proc = True  # type: ignore[assignment]  # для `playing`
        try:
            await asyncio.to_thread(winsound.PlaySound, buf.getvalue(), winsound.SND_MEMORY)
        finally:
            self._proc = None

    async def play(self, pcm: np.ndarray, rate: int) -> None:
        if config.WINDOWS:
            return await self._play_windows(pcm, rate)
        cmd = self._cmd(rate)
        self._proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        proc = self._proc
        try:
            proc.stdin.write(pcm.astype(np.int16).tobytes())
            await asyncio.wait_for(proc.stdin.drain(), len(pcm) / rate + PLAY_SLACK_S)
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), PLAY_SLACK_S)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except TimeoutError:
            _hung(proc)
        finally:
            self._proc = None

    async def play_stream(self, chunks, rate: int) -> None:
        """Play PCM chunks as they are generated (neural voice: speech starts before synthesis ends)."""
        if config.WINDOWS:
            data = b"".join([c async for c in chunks])
            return await self._play_windows(np.frombuffer(data, dtype=np.int16), rate)
        cmd = self._cmd(rate)
        self._proc = proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        try:
            async for data in chunks:
                if proc.returncode is not None:  # stop() killed the player
                    break
                proc.stdin.write(data)
                await asyncio.wait_for(proc.stdin.drain(), len(data) / (2 * rate) + PLAY_SLACK_S)
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), PLAY_SLACK_S)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except TimeoutError:
            _hung(proc)
        finally:
            self._proc = None

    def stop(self) -> None:
        if config.WINDOWS:
            import winsound

            winsound.PlaySound(None, 0)  # обрывает и ту фразу, что играет в другом потоке
            return
        if self._proc and self._proc.returncode is None:
            self._proc.kill()

    @property
    def playing(self) -> bool:
        return self._proc is not None


def timestretch(pcm: np.ndarray, speed: float, rate: int) -> np.ndarray:
    """Speak faster (or slower) without moving the pitch — WSOLA: overlapping frames, aligned before they are added.

    A voice model has one tempo of its own; this is what turns it into the tempo the user asked for."""
    if speed <= 0 or abs(speed - 1.0) < 0.02 or pcm.size < rate // 10:
        return pcm
    x = pcm.astype(np.float32)
    frame = max(256, int(rate * 0.048) // 2 * 2)   # ~48 ms: long enough for the pitch, short enough for speech
    hop_out = frame // 2
    hop_in = max(1, round(hop_out * speed))
    search = int(rate * 0.006)                     # ±6 ms to find where the next frame continues the last one
    win = np.hanning(frame).astype(np.float32)
    out = np.zeros(int(x.size / speed) + 2 * frame, np.float32)
    norm = np.zeros_like(out)
    tail = frame - hop_out
    ref = None
    pos_in = pos_out = 0
    while pos_in + frame + search < x.size and pos_out + frame < out.size:
        best = pos_in
        if ref is not None and search:
            lo = max(0, pos_in - search)
            hi = min(x.size - frame, pos_in + search)
            if hi > lo:
                corr = np.correlate(x[lo:hi + tail], ref, mode="valid")
                best = lo + int(np.argmax(corr))
        seg = x[best:best + frame]
        if seg.size < frame:
            break
        out[pos_out:pos_out + frame] += seg * win
        norm[pos_out:pos_out + frame] += win
        ref = x[best + hop_out:best + hop_out + tail]
        pos_out += hop_out
        pos_in += hop_in
    end = pos_out + frame
    np.divide(out[:end], np.maximum(norm[:end], 1e-3), out=out[:end])
    return np.clip(out[:end], -32768, 32767).astype(np.int16)


class Stretcher:
    """timestretch over a stream: keeps the samples a chunk ends with, so chunks join without a click."""

    def __init__(self, speed: float, rate: int) -> None:
        self.speed, self.rate = speed, rate
        self._rest = np.zeros(0, dtype=np.int16)

    @property
    def passthrough(self) -> bool:
        return abs(self.speed - 1.0) < 0.02

    def feed(self, pcm: np.ndarray) -> np.ndarray:
        if self.passthrough:
            return pcm
        buf = np.concatenate([self._rest, pcm]) if self._rest.size else pcm
        keep = int(self.rate * 0.06)               # one frame plus the search window
        if buf.size <= keep * 2:
            self._rest = buf
            return np.zeros(0, dtype=np.int16)
        self._rest = buf[-keep:]
        return timestretch(buf[:-keep], self.speed, self.rate)

    def drain(self) -> np.ndarray:
        rest, self._rest = self._rest, np.zeros(0, dtype=np.int16)
        return rest if self.passthrough else timestretch(rest, self.speed, self.rate)


def _warm(hz: float, sec: float, rate: int, decay: float) -> np.ndarray:
    """Тёплая нота: основа и две гармоники, мягкая атака. Чистый синус в 880–1300 Гц, как был здесь
    раньше, колол слух; ноты держатся ниже 600 Гц, как и звуки острова (scripts/ui_sounds.py)."""
    t = np.arange(int(rate * sec)) / rate
    env = np.minimum(1, t / 0.012) * np.exp(-t / decay)
    y = np.sin(2 * np.pi * hz * t) + 0.4 * np.sin(4 * np.pi * hz * t) * np.exp(-t / (decay * 0.5)) \
        + 0.12 * np.sin(6 * np.pi * hz * t) * np.exp(-t / (decay * 0.3))
    return y * env


def earcon(kind: str, rate: int = 48000) -> np.ndarray:
    """Short synthesized UI tones: 'listen' (rising), 'done' (falling), 'error' (low), 'alarm' (a chime)."""
    if kind == "alarm":  # a timer or an alarm going off: bell-like notes, softly rung twice
        out = []
        for hz in (587, 440, 587, 440):
            out.append(0.4 * _warm(hz, 0.3, rate, 0.12))
            out.append(np.zeros(int(rate * 0.06)))
        return (np.concatenate(out) * 32767).astype(np.int16)
    notes = {"listen": [392, 523], "done": [523, 392], "error": [233, 175]}[kind]
    out = [0.3 * _warm(hz, 0.16, rate, 0.06) for hz in notes]
    return (np.concatenate(out) * 32767).astype(np.int16)
