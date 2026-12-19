"""JustDay neural voice service (Qwen3-TTS via faster-qwen3-tts, CUDA graphs, streaming).

Runs in its own virtualenv (CUDA PyTorch) and serves the daemon over a user-only Unix socket:
  request  : one JSON line
     {"cmd": "say", "text": "...", "voice": "butler", "instruct": "говори быстрее"} → PCM frames
     {"cmd": "voices"}                                           → JSON line
     {"cmd": "design", "name": "...", "description": "...", "sample": "..."}  → JSON line (creates a voice)
     {"cmd": "clone", "name": "...", "audio": "/path.wav", "text": "transcript"} → JSON line
     {"cmd": "silero", "text": "...", "speaker": "eugene", "rate": 48000, "model": "/path/v5_5_ru.pt"}
                                                                 → PCM frame(s) at `rate`, on the CPU (Р-35)
  PCM frame: 4-byte little-endian length + int16 mono samples at 24 kHz; a zero length ends the stream.

A voice is a folder <voices>/<id>/ with ref.wav (10–20 s of speech), ref.txt (its transcript) and voice.json.
"""
from __future__ import annotations

import gc
import json
import os
import re
import shutil
import socket
import struct
import sys
import threading
import time
from pathlib import Path


def _engine() -> str:
    try:
        import tomllib

        cfg = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "justday" / "config.toml"
        return tomllib.loads(cfg.read_text(encoding="utf-8")).get("tts", {}).get("engine", "silero")
    except (OSError, ValueError):
        return "silero"


def _light_python() -> Path | None:
    """Питон ассистента с torch без CUDA: Silero считает на процессоре и видеокарты не касается."""
    venv = Path(__file__).resolve().parent.parent / ".venv"
    return venv / "bin/python" if any(venv.glob("lib/python3*/site-packages/torch")) else None


def _full_python() -> Path | None:
    """Окружение Qwen (шесть гигабайт). Его может и не быть: Silero обходится без него."""
    py = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "justday/voice/.venv/bin/python"
    return py if py.exists() else None


def _pick(engine: str, light: Path | None, full: Path | None, request: bool) -> Path | None:
    """Каким питоном говорить. Полный — только когда Qwen выбран или его прямо сейчас попросили."""
    return full or light if request or engine == "qwen" or not light else light


# Голос Silero сидел в одном процессе с Qwen и держал CUDA-сборку torch: 1,3 ГБ памяти при 145 МБ
# модели. С обычным torch — вдвое меньше. Пересаживаемся через exec: PID тот же, гнездо systemd
# остаётся. Понадобится Qwen — handle() тем же путём возьмёт полный питон.
if __name__ == "__main__" and "JUSTDAY_VOICE_LIGHT" not in os.environ:
    _light = _light_python()
    _py = _pick(_engine(), _light, _full_python(), "JUSTDAY_VOICE_REQUEST" in os.environ)
    if _py:
        os.execve(_py, [str(_py), __file__], {**os.environ, "JUSTDAY_VOICE_LIGHT": "1" if _py == _light else "0"})
LIGHT = os.environ.get("JUSTDAY_VOICE_LIGHT") == "1"

import numpy as np  # noqa: E402
import torch  # noqa: E402

DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "justday"
VOICES = DATA / "voices"
BUILTIN = Path(__file__).resolve().parent / "voices"
SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "justday-voice.sock"
def _quality() -> str:
    try:
        import tomllib

        cfg = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "justday" / "config.toml"
        return tomllib.loads(cfg.read_text(encoding="utf-8")).get("tts", {}).get("neural_quality", "fast")
    except (OSError, ValueError):
        return "fast"


# fast: 0.6B (~2.5 GB VRAM) · best: 1.7B (~4.5 GB VRAM, cleaner timbre); both stream faster than real time on an RTX 3060
BASE_MODEL = os.environ.get("JUSTDAY_VOICE_MODEL") or ("Qwen/Qwen3-TTS-12Hz-1.7B-Base" if _quality() == "best"
                                                        else "Qwen/Qwen3-TTS-12Hz-0.6B-Base")
DESIGN_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
RATE = 24000

lock = threading.Lock()
model = None
silero_lock = threading.Lock()
silero = None               # Silero на процессоре; раньше жил в демоне и держал там сотни мегабайт torch (Р-35)
last_use = time.time()      # когда голосом пользовались в последний раз
busy = 0                    # сколько просьб выполняется прямо сейчас
_from_socket = (os.environ.get("LISTEN_PID") == str(os.getpid())
                and int(os.environ.get("LISTEN_FDS") or 0) >= 1)


def _setting(name: str, fallback: float) -> float:
    try:
        import tomllib

        cfg = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "justday" / "config.toml"
        return max(0.0, float(tomllib.loads(cfg.read_text(encoding="utf-8")).get("tts", {}).get(name, fallback)))
    except (OSError, ValueError, TypeError):
        return fallback


def _idle_minutes() -> float:
    """Через сколько минут молчания отпустить видеопамять. 0 — держать всегда."""
    return _setting("idle_unload_minutes", 15.0)


def _quit_minutes() -> float:
    """Через сколько минут выйти совсем. 0 — не выходить.

    Отпущенная модель возвращает видеопамять, но обычную память держит torch: с ним процесс весит
    около двух гигабайт и пустой. Отдать их можно только выходом — и это не потеря, потому что
    служба поднята через гнездо systemd: следующая просьба разбудит её сама.
    """
    if not _from_socket:
        return 0.0
    minutes = _setting("quit_after_minutes", 40.0)
    return min(minutes, 5.0) if LIGHT else minutes   # Silero поднимается за три секунды: держать его незачем


def log(*a) -> None:
    print(time.strftime("%H:%M:%S"), *a, file=sys.stderr, flush=True)


def voice_dirs() -> dict[str, Path]:
    out = {}
    for root in (BUILTIN, VOICES):  # user voices override built-in ones with the same id
        if root.is_dir():
            for d in sorted(root.iterdir()):
                if (d / "ref.wav").exists() and (d / "ref.txt").exists():
                    out[d.name] = d
    return out


def voice_list() -> list[dict]:
    items = []
    for vid, d in voice_dirs().items():
        meta = json.loads((d / "voice.json").read_text(encoding="utf-8")) if (d / "voice.json").exists() else {}
        items.append({"id": vid, "name": meta.get("name", vid), "description": meta.get("description", ""),
                      "kind": meta.get("kind", ""), "builtin": d.parent == BUILTIN})
    return items


def _free_ollama() -> int:
    """Попросить Ollama отпустить всё, что она держит на карте. Возвращает, сколько моделей отпущено.

    Карта одна на слух, судью, голос и рабочий стол. Судья (до шести гигабайт) отпускается сам
    через двадцать секунд, но голос просят загрузиться как раз в эти секунды — и он падал с
    «CUDA out of memory», а Джарвис молчал. Ждать таймера незачем: просим отпустить сразу.
    """
    import urllib.request

    base = os.environ.get("JUSTDAY_OLLAMA_URL", "http://127.0.0.1:11434")
    try:
        with urllib.request.urlopen(base + "/api/ps", timeout=2) as r:
            names = [m["name"] for m in json.load(r).get("models", [])]
        for name in names:
            req = urllib.request.Request(base + "/api/generate", method="POST",
                                         data=json.dumps({"model": name, "keep_alive": 0}).encode())
            urllib.request.urlopen(req, timeout=5).close()
        return len(names)
    except (OSError, ValueError, KeyError):  # Ollama не запущена — значит, и не держит
        return 0


def load_base(tries: int = 3):
    global model
    if model is None:
        from faster_qwen3_tts import FasterQwen3TTS

        t = time.time()
        for attempt in range(1, tries + 1):
            try:
                model = FasterQwen3TTS.from_pretrained(BASE_MODEL)
                model.warmup(prefill_len=120)
                break
            except torch.cuda.OutOfMemoryError as e:
                model = None
                gc.collect()
                torch.cuda.empty_cache()
                freed = _free_ollama()
                log(f"не хватило видеопамяти на голос (попытка {attempt} из {tries}), "
                    f"Ollama отпустила моделей: {freed}")
                if attempt == tries:
                    raise RuntimeError("Не хватило видеопамяти на нейронный голос: её занимают другие "
                                       "модели. Закрой игру или тяжёлую программу и повтори.") from e
                time.sleep(2 * attempt)
        log(f"model {BASE_MODEL} ready in {time.time() - t:.1f}s")
    return model


def _trim_heap() -> None:
    """Вернуть системе то, что уже свободно внутри процесса.

    Питон отдал память своему распределителю, а тот держит страницы за собой — в `ps` ничего не
    меняется, и «отпустили» выглядит неправдой. malloc_trim возвращает их ядру.
    """
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def unload() -> bool:
    """Отпустить модель и видеопамять. Возвращает True, если было что отпускать."""
    global model
    if model is None:
        return False
    model = None
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    _trim_heap()
    return True


def watchdog() -> None:
    """Голос молчал долго — видеопамять пусть достанется игре или монтажу.

    Три с лишним гигабайта видеопамяти за право ответить без задержки — сделка, которая имеет смысл
    в разговоре и не имеет никакого, когда за машиной не разговаривают. Возврат стоит секунд
    десять, поэтому его прячут: демон просит `warm`, как только слышит речь или получает просьбу, и
    модель поднимается, пока ассистент ещё думает над ответом.
    """
    while True:
        time.sleep(20)
        idle = time.time() - last_use
        minutes, quit_after = _idle_minutes(), _quit_minutes()
        if 0 < quit_after * 60 <= idle and model is None and busy == 0:
            log(f"молчим {quit_after:g} мин — выходим, гнездо разбудит")
            os._exit(0)
        if minutes <= 0 or model is None or idle < minutes * 60:
            continue
        # Не вырываем модель из-под говорящего: замок держит say().
        if lock.acquire(blocking=False):
            try:
                if time.time() - last_use >= minutes * 60 and unload():
                    log(f"молчим {minutes:g} мин — видеопамять отпущена")
            finally:
                lock.release()


def warm() -> None:
    """Поднять модель заранее, ничего не говоря."""
    with lock:
        load_base()


def to_pcm16(chunk: np.ndarray) -> bytes:
    return (np.clip(chunk, -1.0, 1.0) * 32767).astype("<i2").tobytes()


def say(conn: socket.socket, text: str, voice: str, instruct: str = "") -> None:
    """`instruct` — манера речи словами («говори быстрее», «спокойно, деловито»).

    Модель умеет менять темп сама, и это звучит чисто. Растягивание уже готовой
    речи — то, что давало металлический призвук, — здесь больше не нужно."""
    global last_use
    last_use = time.time()
    voices = voice_dirs()
    d = voices.get(voice) or next(iter(voices.values()))
    ref_text = (d / "ref.txt").read_text(encoding="utf-8").strip()
    with lock:
        m = load_base()
        for chunk, sr, _timing in m.generate_voice_clone_streaming(
                text=text, language="Russian" if re.search(r"[а-яё]", text, re.I) else "Auto",
                ref_audio=str(d / "ref.wav"), ref_text=ref_text, chunk_size=12,  # ~1 s chunks: fewer seams
                instruct=instruct or None):
            if sr != RATE:
                chunk = np.interp(np.linspace(0, len(chunk), int(len(chunk) * RATE / sr), endpoint=False),
                                  np.arange(len(chunk)), chunk)
            data = to_pcm16(chunk)
            conn.sendall(struct.pack("<I", len(data)) + data)
    last_use = time.time()
    conn.sendall(struct.pack("<I", 0))


def load_silero(path: str):
    global silero
    with silero_lock:
        if silero is None:
            torch.set_num_threads(4)
            silero = torch.package.PackageImporter(path).load_pickle("tts_models", "model")
            log("silero ready")
    return silero


def say_silero(conn: socket.socket, text: str, speaker: str, rate: int, path: str) -> None:
    """Одна фраза Silero целиком (она и так готова за 0,1–0,5 с): демон сам растягивает под темп."""
    global last_use
    last_use = time.time()
    m = load_silero(path)
    with silero_lock:
        wave = m.apply_tts(text=text, speaker=speaker, sample_rate=rate, put_accent=True, put_yo=True)
    data = to_pcm16(wave.numpy())
    conn.sendall(struct.pack("<I", len(data)) + data + struct.pack("<I", 0))
    last_use = time.time()


def save_voice(name: str, wav: np.ndarray, sr: int, text: str, meta: dict) -> dict:
    vid = re.sub(r"[^a-z0-9а-яё_-]+", "-", name.lower()).strip("-") or f"voice-{int(time.time())}"
    d = VOICES / vid
    d.mkdir(parents=True, exist_ok=True)
    import soundfile as sf

    sf.write(d / "ref.wav", wav, sr)
    (d / "ref.txt").write_text(text, encoding="utf-8")
    (d / "voice.json").write_text(json.dumps({"name": name, **meta}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "id": vid}


def design(name: str, description: str, sample: str) -> dict:
    """Create a voice from a text description (loads the 1.7B VoiceDesign model temporarily)."""
    from qwen_tts import Qwen3TTSModel

    with lock:
        t = time.time()
        dm = Qwen3TTSModel.from_pretrained(DESIGN_MODEL, device_map="cuda:0", dtype=torch.bfloat16, attn_implementation="sdpa")
        wavs, sr = dm.generate_voice_design(text=sample, language="Russian", instruct=description)
        del dm
        gc.collect()
        torch.cuda.empty_cache()
        log(f"designed voice {name!r} in {time.time() - t:.1f}s")
    return save_voice(name, wavs[0], sr, sample, {"description": description, "kind": "описание"})


def clone(name: str, audio: str, text: str) -> dict:
    import soundfile as sf

    wav, sr = sf.read(audio, dtype="float32")
    if wav.ndim > 1:
        wav = wav.mean(axis=1)
    seconds = len(wav) / sr
    if not 3 <= seconds <= 30:
        return {"ok": False, "error": f"нужна запись от 3 до 30 секунд (сейчас {seconds:.1f} с)"}
    return save_voice(name, wav, sr, text, {"description": "клон из записи", "kind": "запись"})


def _needs_full(req: dict) -> bool:
    cmd = req.get("cmd")
    return cmd in ("say", "design", "clone") or (cmd == "warm" and req.get("engine") != "silero")


def to_full(conn: socket.socket, req: dict) -> None:
    """Просят то, чего лёгкий питон не умеет: становимся полным, просьбу и соединение берём с собой."""
    full = _full_python()
    if full is None:
        raise RuntimeError("голос Qwen не установлен: scripts/setup-voice.sh")
    os.set_inheritable(conn.fileno(), True)
    env = {k: v for k, v in os.environ.items() if k != "JUSTDAY_VOICE_LIGHT"}
    log("нужен Qwen — переходим на полный torch")
    os.execve(full, [full, __file__], {**env, "JUSTDAY_VOICE_REQUEST": json.dumps(req), "JUSTDAY_VOICE_FD": str(conn.fileno())})


def handle(conn: socket.socket, req: dict | None = None) -> None:
    global busy
    busy += 1
    with conn:
        f = conn.makefile("rb")
        try:
            if req is None:
                req = json.loads(f.readline() or b"{}")
            cmd = req.get("cmd")
            if LIGHT and _needs_full(req):
                try:
                    to_full(conn, req)
                except RuntimeError as e:
                    if cmd != "say":   # а «say» ждёт кадры PCM, не строку: ему — просто закрытое соединение
                        raise
                    log(str(e))
                    busy -= 1
                    return
            if cmd == "say":
                try:
                    say(conn, req["text"], req.get("voice", ""), str(req.get("instruct") or ""))
                except Exception as e:
                    # Ответ-строка здесь вреден: клиент ждёт кадры PCM и принял бы её начало за
                    # длину (миллиард байт). Закрытое соединение он понимает как «голос недоступен»
                    # и говорит запасным — Джарвис не молчит.
                    log("say failed:", str(e))
                finally:
                    busy -= 1
                return
            if cmd == "silero":
                try:
                    say_silero(conn, req["text"], req.get("speaker", "eugene"), int(req.get("rate") or 48000),
                               req["model"])
                except Exception as e:  # закрытое соединение клиент понимает как «службы нет» и говорит сам
                    log("silero failed:", str(e))
                finally:
                    busy -= 1
                return
            if cmd == "voices":
                resp = {"ok": True, "voices": voice_list()}
            elif cmd == "design":
                resp = design(req["name"], req["description"], req.get("sample") or
                              "Добрый вечер. Я ваш ассистент. Все системы работают штатно, чем могу помочь?")
            elif cmd == "clone":
                resp = clone(req["name"], req["audio"], req["text"])
            elif cmd == "delete":
                d = VOICES / req["id"]
                ok = d.is_dir() and d.parent == VOICES
                if ok:
                    shutil.rmtree(d)
                resp = {"ok": ok}
            elif cmd == "warm" and req.get("engine") == "silero":
                if silero is None:
                    threading.Thread(target=load_silero, args=(req["model"],), daemon=True).start()
                resp = {"ok": True, "loaded": silero is not None}
            elif cmd == "warm":   # поднять модель заранее, пока ассистент думает над ответом
                if model is None:
                    threading.Thread(target=warm, daemon=True).start()
                resp = {"ok": True, "loaded": model is not None}
            elif cmd == "sleep":  # отпустить видеопамять сейчас (началась игра, попросили руками)
                with lock:
                    resp = {"ok": True, "freed": unload()}
            elif cmd == "ping":
                resp = {"ok": True, "loaded": model is not None, "idle": round((time.time() - last_use) / 60, 1),
                        "idle_unload_minutes": _idle_minutes()}
            else:
                resp = {"ok": False, "error": f"unknown command {cmd}"}
        except Exception as e:
            log("request failed:", repr(e))
            resp = {"ok": False, "error": str(e)}
        try:
            conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode())
        except OSError:
            pass
        finally:
            busy -= 1


def listener() -> socket.socket:
    """Гнездо от systemd, если служба поднята по обращению; своё — если запущена руками."""
    if _from_socket:
        return socket.socket(family=socket.AF_UNIX, type=socket.SOCK_STREAM, fileno=3)
    if SOCKET.exists():
        SOCKET.unlink()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(SOCKET))
    os.chmod(SOCKET, 0o600)
    srv.listen(8)
    return srv


def main() -> None:
    VOICES.mkdir(parents=True, exist_ok=True)
    srv = listener()
    # Разбуженную просьбой службу греть наперёд незачем: она и так сейчас будет говорить, а вот
    # поднятую вместе с сеансом — стоит, чтобы первый ответ за день не ждал.
    if not _from_socket:
        threading.Thread(target=load_base, daemon=True).start()
    threading.Thread(target=watchdog, daemon=True).start()   # и отпускает, когда долго молчим
    log(f"listening on {SOCKET}" + (" (от systemd)" if _from_socket else ""))
    if "JUSTDAY_VOICE_REQUEST" in os.environ:   # с этой просьбой нас и позвали из лёгкого питона
        threading.Thread(target=handle, daemon=True, args=(
            socket.socket(fileno=int(os.environ.pop("JUSTDAY_VOICE_FD"))),
            json.loads(os.environ.pop("JUSTDAY_VOICE_REQUEST")))).start()
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
