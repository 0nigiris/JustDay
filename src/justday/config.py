"""Configuration: built-in defaults overlaid with ~/.config/justday/config.toml."""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

HOME = Path.home()
WINDOWS = os.name == "nt"
if WINDOWS:
    # Папок XDG и /run/user на Windows нет: настройки в профиле (Roaming), остальное — в Local.
    _roam = Path(os.environ.get("APPDATA", HOME / "AppData/Roaming"))
    _local = Path(os.environ.get("LOCALAPPDATA", HOME / "AppData/Local"))
    CONFIG_DIR, DATA_DIR, STATE_DIR = _roam / "JustDay", _local / "JustDay", _local / "JustDay/state"
    RUNTIME_DIR = STATE_DIR
else:
    CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "justday"
    DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share")) / "justday"
    STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")) / "justday"
    RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
# Профили: несколько человек под одним пользователем системы, у каждого свои настройки, память, вкус и
# плейлисты. Основной профиль — это прежние папки, поэтому его данные никуда не переезжают; остальные
# лежат рядом, в justday-profiles/ИМЯ. Программа, модели и голоса — общие (SHARED_*): качать их на
# каждого человека заново незачем. Какой профиль включён, записано в файле вне всех этих папок —
# так его переживает и удаление программы.
SHARED_CONFIG, SHARED_DATA, SHARED_STATE = CONFIG_DIR, DATA_DIR, STATE_DIR
PROFILE_FILE = CONFIG_DIR.parent / "justday-profile"
MAIN_PROFILE = "основной"


def profile_name(name: str) -> str:
    """Имя, годное в имя папки; «основной», «main» и пустое — основной профиль ("")."""
    name = re.sub(r"[^\w-]", "", (name or "").strip())
    return "" if name.lower() in ("", "main", MAIN_PROFILE) else name


def profile_dirs(name: str) -> tuple[Path, Path, Path]:
    """(config, data, state) профиля."""
    if not profile_name(name):
        return SHARED_CONFIG, SHARED_DATA, SHARED_STATE
    return tuple(d.parent / f"{d.name}-profiles" / profile_name(name) for d in (SHARED_CONFIG, SHARED_DATA, SHARED_STATE))


def _active_profile() -> str:
    if "JUSTDAY_PROFILE" in os.environ:
        return profile_name(os.environ["JUSTDAY_PROFILE"])
    try:
        return profile_name(PROFILE_FILE.read_text())
    except OSError:
        return ""


PROFILE = _active_profile()
CONFIG_DIR, DATA_DIR, STATE_DIR = profile_dirs(PROFILE)
SOCKET_PATH = RUNTIME_DIR / "justday.sock"
# На Windows у asyncio нет unix-сокета: демон слушает TCP только на 127.0.0.1 (docs/WINDOWS.md), а чтобы
# им не командовал любой процесс машины, первой строкой клиент шлёт токен из файла в профиле человека.
CONTROL_PORT = int(os.environ.get("JUSTDAY_PORT", "47615"))
TOKEN_FILE = CONFIG_DIR / "control.token"
CONFIG_FILE = CONFIG_DIR / "config.toml"
MODELS_DIR = SHARED_DATA / "models"  # wake word, voice activity, Silero TTS: downloaded once, kept across reinstalls
EVENTS_FILE = STATE_DIR / "events.jsonl"
# Разговор со своей локальной нейросетью (29 дек.): видит его только она сама. Сюда Claude Code
# пишет её историю, а облачный Джарвис, другие сессии Claude Code и OpenCode сюда не ходят —
# запреты в brain/settings.json, ~/.claude/settings.json и opencode.json.
PRIVATE_DIR = DATA_DIR / "private"
STATE_FILE = STATE_DIR / "state.json"
# The repository this package was installed from (editable install) — holds persona + plugin.
REPO_DIR = Path(__file__).resolve().parents[2]
if getattr(sys, "frozen", False):  # JustDay.exe: island/, data/, plugin/ лежат рядом с пакетом внутри сборки
    REPO_DIR = Path(sys._MEIPASS)

SECRETS_FILE = CONFIG_DIR / "secrets.env"
# Windows: mpv, yt-dlp и ffmpeg, скачанные частью «music» (winparts). В PATH — чтобы shutil.which и сам mpv
# (он зовёт yt-dlp для ссылок YouTube) находили их так же, как на Linux.
TOOLS_DIR = SHARED_DATA / "tools"
if WINDOWS:
    # ~/.local/bin: туда ставит claude.exe родной установщик Claude Code, а в PATH себя не вписывает.
    os.environ["PATH"] = os.pathsep.join([str(TOOLS_DIR), os.environ.get("PATH", ""), str(HOME / ".local/bin")])


def secret(name: str) -> str:
    """An API key: the environment, then the desktop keyring, then the legacy ~/.config/justday/secrets.env.

    Keys are never written to config.toml, never logged and never handed to the model. The keyring is the
    home of every key (AGENTS.md); the file is only read so an install made before that rule keeps working."""
    got = os.environ.get(name, "")
    if got:
        return got.strip()
    got = _keyring_get(name)
    if got:
        return got
    try:
        for line in SECRETS_FILE.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name:
                return value.strip().strip("'\"")
    except OSError:
        pass
    return _mcp_secret(name)


def secrets(name: str) -> list[str]:
    """Ключ и его запасные: NAME, NAME_2, NAME_3… Свой кончился (лимит ElevenLabs) — берут следующий, например
    ключ друга. Пустые пропускаются, повторы тоже."""
    out: list[str] = []
    for n in [name] + [f"{name}_{i}" for i in range(2, 6)]:
        v = secret(n)
        if v and v not in out:
            out.append(v)
    return out


_KEYRING_CACHE: dict[str, str] = {}
# Связка не ответила за таймаут — значит, её нет (чистая система, сессия без gnome-keyring/kwallet).
# Без этой отметки каждый из полутора десятков ключей ждал свои 5 секунд, и страница настроек
# висела на «Загружаю настройки…» больше минуты.
KEYRING_DEAD = [False]


def _keyring_name(name: str) -> str:
    """ELEVENLABS_API_KEY → elevenlabs: the keyring names keys the way `justday secret` does."""
    return re.sub(r"_API_KEY$", "", name).lower()


def _keyring_get(name: str) -> str:
    """One `secret-tool` call per key per process: a hung keyring must not stall the event loop on every
    sentence (Р-32), and an empty answer is not remembered, so a key stored later is found."""
    if name in _KEYRING_CACHE:
        return _KEYRING_CACHE[name]
    if KEYRING_DEAD[0]:
        return ""
    if WINDOWS:  # «Диспетчер учётных данных»; без этого ключ голоса сохранялся, но не находился
        from . import providers

        return providers.secret_get(_keyring_name(name))
    try:
        r = subprocess.run(["secret-tool", "lookup", "service", "justday", "key", _keyring_name(name)],
                           capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired:
        KEYRING_DEAD[0] = True
        return ""
    except (OSError, subprocess.SubprocessError):
        return ""
    got = r.stdout.strip() if r.returncode == 0 else ""
    if got:
        _KEYRING_CACHE[name] = got
    return got


def _mcp_secret(name: str) -> str:
    """A key an MCP server in ~/.claude.json already holds — no reason to ask for the same key twice."""
    import json as jsonlib

    try:
        servers = jsonlib.loads((HOME / ".claude.json").read_text(encoding="utf-8")).get("mcpServers") or {}
    except (OSError, ValueError):
        return ""
    for server in servers.values():
        got = ((server or {}).get("env") or {}).get(name)
        if got:
            return str(got).strip()
    return ""


def _replace(tmp, path) -> None:
    """os.replace, но Windows не даёт подменить файл, пока его кто-то читает: ждём читателя до секунды."""
    for _ in range(20 if WINDOWS else 1):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, path)


def write_config(text: str) -> None:
    """Записать config.toml подменой, сохранив его права. Запись поверх на миг оставляла файл пустым, и
    читавший в этот миг островок видел настройки по умолчанию."""
    mode = CONFIG_FILE.stat().st_mode & 0o777 if CONFIG_FILE.exists() else 0o644
    real = CONFIG_FILE.resolve()  # у кого-то это ссылка в dotfiles: подменять надо сам файл, а не ссылку
    write_private(real, text)
    real.chmod(mode)


def write_private(path, text: str) -> None:
    """Записать файл так, чтобы он ни на миг не был читаем другим: временный файл создаётся сразу с 0600 и
    подменяет настоящий. Прежнее «записать, потом chmod» оставляло окно, в котором чужой процесс мог прочесть
    ключи; а `write_text` поверх существующего файла сохраняет его прежние, возможно открытые, права."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        _replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def set_secret(name: str, value: str) -> None:
    """Put a key into the desktop keyring (or drop it when value is empty), and out of secrets.env."""
    _KEYRING_CACHE.pop(name, None)
    base = ["service", "justday", "key", _keyring_name(name)]
    if WINDOWS:
        from . import providers

        providers.secret_set(_keyring_name(name), value)
        return _drop_from_file(name)
    try:
        if value:
            subprocess.run(["secret-tool", "store", "--label", f"JustDay: {_keyring_name(name)}", *base],
                           input=value, text=True, check=True, timeout=10)
            KEYRING_DEAD[0] = False
        else:
            subprocess.run(["secret-tool", "clear", *base], check=False, timeout=10)
    except (OSError, subprocess.SubprocessError):
        # Школьный или чужой компьютер: связки ключей нет (нет secret-tool или сеанс без неё), а ставили без
        # sudo. Ключ тогда лежит в secrets.env с правами 0600 — хуже связки, но лучше, чем без ключа.
        return _put_in_file(name, value)
    _drop_from_file(name)


def _put_in_file(name: str, value: str) -> None:
    try:
        lines = SECRETS_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    lines = [ln for ln in lines if ln.partition("=")[0].strip() != name]
    if value:
        lines.append(f"{name}={value}")
    SECRETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    write_private(SECRETS_FILE, "".join(ln + "\n" for ln in lines))


def list_secrets() -> dict[str, str]:
    """Все ключи, что есть у человека: имя в связке (или в secrets.env) → значение. Нужно только для переноса
    на другой компьютер (`suitcase`); наружу значения не уходят нигде, кроме зашифрованного файла."""
    out: dict[str, str] = {}
    try:
        r = subprocess.run(["secret-tool", "search", "--all", "service", "justday"],
                           capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        r = None
    if r and r.returncode == 0:
        value = ""
        for line in r.stdout.splitlines():
            if line.startswith("secret = "):
                value = line[9:]
            elif line.startswith("attribute.key = ") and value:
                out[line[16:].strip()] = value
                value = ""
    try:
        for line in SECRETS_FILE.read_text(encoding="utf-8").splitlines():
            key, _, val = line.partition("=")
            if key.strip() and val.strip():
                out.setdefault(_keyring_name(key.strip()), val.strip().strip("'\""))
    except OSError:
        pass
    return out


def _drop_from_file(name: str) -> None:
    try:
        lines = SECRETS_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    keep = [ln for ln in lines if ln.partition("=")[0].strip() != name]
    if keep != lines:
        write_private(SECRETS_FILE, "".join(ln + "\n" for ln in keep))


def migrate_secrets_file() -> list[str]:
    """Move every key from the legacy secrets.env into the keyring and empty the file (it is kept, not
    deleted). Returns the names moved; values never leave this function."""
    try:
        lines = SECRETS_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    moved = []
    for line in lines:
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value:
            set_secret(key, value)  # also removes the line from the file
            moved.append(key)
    return moved


DEFAULTS: dict = {
    # assistant_name: how the assistant calls itself and what you call it (also a hint for speech recognition)
    "user": {"name": "", "address_as": "сэр", "assistant_name": "Джарвис", "assistant_aliases": ["JustDay"],
             "language": "ru",
             # false ставит установщик на свежей установке: тогда остров сам открывает знакомство (WelcomeView).
             # На Windows установщика нет — там false с самого начала, а «Готово» в знакомстве пишет true.
             "onboarded": not WINDOWS},  # ru | en — assistant replies, voice lines and the island
    "audio": {
        # П21: перебить ответ, сказав имя («Джарвис, стоп…»). «Hey Jarvis» перебивает и так. Выключено:
        # из колонок он слышит себя, и без эхоподавления обрывался сам (13 окт) — это для наушников.
        "barge_in": False,
        # Substring of a PipeWire source node name; empty = system default source.
        # Что скрыто в микшере (имя программы в нижнем регистре; «__mic» — строка микрофона). Лишние строки
        # человек убирает сам крестиком, вернуть можно из «Скрыто» внизу микшера.
        "mixer_hidden": [],
        "microphone": True,  # false = keyboard only: no mic, no wake word, speech recognition never loads
        "input": "",
        "output": "",
        # How loud JustDay itself is — its voice and its signals, 0–100% of the system volume.
        # The system volume stays where the user left it; this is the assistant's own knob.
        "volume": 100,
        "earcons": True,
        # Срок, после которого ждём ближайшей паузы и заканчиваем. Не жёсткий: оборвать человека
        # по секундомеру посреди слова хуже, чем дослушать лишние пять секунд.
        "max_utterance_seconds": 90,
        # Пауза, после которой просьба считается законченной. Для короткой команды — первая,
        # для долгой речи (дольше long_speech_seconds) — вторая: человек, надиктовывающий беду,
        # думает вслух и молчит по секунде, а обрыв на полуслове отправлял огрызок в работу.
        "silence_seconds": 1.5,
        "silence_long_seconds": 3.0,
        "long_speech_seconds": 3.0,
        # Через сколько тишины начинать распознавать, не дожидаясь конца просьбы (0 — выключить): текст готов
        # к моменту, когда пауза дорастёт до silence_seconds. Только для коротких просьб.
        "speculate_after_seconds": 0.45,
        # Быстрый ответ: модель Smart Turn (turn.py) слушает хвост записи и, если мысль закончена, не ждёт всей паузы.
        # Не закончена («поставь таймер на…») — ждёт обычную паузу. Нет файла модели — работает как раньше.
        "smart_turn": True,
        "smart_turn_after_seconds": 0.5,
        "no_speech_timeout_seconds": 7,
        # After JustDay asks a question, listen again automatically for this long (0 = off).
        "followup_seconds": 6,
        # two presses of the talk key within this time = cancel everything (0 = off)
        "double_tap_seconds": 0.35,
    },
    # who the assistant is: jarvis (a butler), friend (casual, «ты»), calm (no act), custom (persona.custom);
    # swearing and live_speech (pauses, «ну», slips) go with any of them
    "persona": {"character": "jarvis", "swearing": False, "swearing_level": 40, "live_speech": False, "custom": "",
                "own_look": {}, "own_voice": {}},
    "stt": {
        # На Windows — small на процессоре: CUDA-библиотек в JustDay.exe нет, а большая модель на
        # процессоре слушала бы имя по нескольку секунд. ponytail: друзьям с NVIDIA — докачка cuBLAS.
        "model": "small" if WINDOWS else "large-v3-turbo",
        "device": "cpu" if WINDOWS else "cuda",
        # Столько же для распознавания речи (~1,1 ГБ видеопамяти). Возврат около трёх секунд и
        # прячется за нажатием «говорить»: модель поднимается, пока фразу ещё договаривают.
        "idle_unload_minutes": 15,
        "compute_type": "int8_float16",
        "language": "ru",
        "beam_size": 5,  # 1 = быстрее, но хуже на именах и редких словах
        "initial_prompt": "Джарвис, Филин, JustDay, Claude Code, YouTube, Discord, Steam, Proton, GitHub, KDE, Helium, VS Code.",
    },
    "tts": {
        "engine": "silero",  # qwen (neural, justday-voice service) | chatterbox | elevenlabs | fish | silero | espeak | none
        # Chatterbox уступает Silero, когда видеокарта загружена на столько процентов (или идёт игра)
        "gpu_busy_percent": 50,
        "voice": "jarvis",  # neural voice id: the built-in jarvis, or one you designed/cloned
        "neural_quality": "fast",  # fast (0.6B, ~2.5 GB VRAM) | best (1.7B, ~4.5 GB VRAM)
        "silero_model_url": "https://models.silero.ai/models/tts/ru/v5_5_ru.pt",
        "speaker": "eugene",
        "sample_rate": 48000,
        # Голос характера: высота (1.0 — как есть), его темп поверх speed и «robot» — металл в голосе.
        # Ставит выбор характера ([voice] в его TOML), прежнее возвращается вместе с прежним характером.
        "pitch": 1.0,
        "pace": 1.0,
        "effect": "",
        "speed": 1.15,  # 1.0 = as the model speaks; 1.1–1.3 sounds like a person in a hurry
        # Манера речи словами — нейроголос понимает её сам («спокойно, деловито»).
        # Темп из speed превращается в такую же просьбу, вместо растяжения готовой речи.
        "style": "",
        "latin": "auto",  # auto = spell English the Russian way only for voices that cannot read it (silero, espeak)
        "numbers": True,  # say figures as words: «7:05» → «семь ноль пять», «3,5 ГБ» → «три с половиной гигабайта»
        # ElevenLabs (engine = "elevenlabs"): the key lives in the desktop keyring (`justday secret set elevenlabs`), never here.
        "eleven_voice": "JBFqnCBsd6RMkjVDRZzb",  # `justday voice eleven` lists the voices on your account
        # Fish Audio (engine = "fish"): ключ в связке ключей под именем fish. fish_voice — id голоса с
        # fish.audio (страница голоса, «Copy ID»); пусто — голос сервера по умолчанию.
        "fish_voice": "",
        "fish_model": "",
        "eleven_model": "eleven_flash_v2_5",  # flash = fastest; eleven_multilingual_v2 = richer, slower
        # Нейроголос отказал (не влез в видеопамять) — столько минут к нему не стучаться. Иначе
        # каждая фраза начинается с ожидания отказа, и человек слышит это как «голос лагает».
        "retry_minutes": 10,
        "previous_engine": "",  # remembered when voice replies are switched off
        "muted": False,  # answers are shown on the island but not spoken («отключи голос»)
        # Сколько минут молчания держать нейроголос в видеопамяти (~2,5 ГБ у 0.6B, ~4,5 ГБ у 1.7B).
        # 0 — держать всегда. Возврат стоит около десяти секунд, и он прячется за раздумьем ассистента.
        "idle_unload_minutes": 15,
        # А через сколько минут голосовой службе выйти совсем: отпущенная модель возвращает
        # видеопамять, но ~2 ГБ обычной держит torch, и отдать их можно только выходом. Служба
        # поднята через гнездо systemd, поэтому следующая просьба разбудит её сама. 0 — не выходить.
        "quit_after_minutes": 40,
        "mute_in_games": True,  # and it falls silent by itself while a game is running: the GPU is the game's
    },
    # names = also wake on the assistant's names («Джарвис», «JustDay»), read by Whisper on the start of each phrase
    # wake_names: which names wake it (empty = the assistant name only)
    # threshold_while_playing: пока из колонок идёт звук, микрофон слышит и его —
    # «Джарвис», сказанный в ролике, будил ассистента наравне с хозяином.
    # Тишина по расписанию: список {name, days, from, to} — см. focus.py. Пусто = всегда можно говорить.
    "focus": {"schedule": []},
    # Цикл ассистента — его круг дел без человека (cycle.py). Свои [[cycle.steps]] в config.toml заменяют
    # этот список целиком. Подтверждений цикл не спрашивает: необратимого сюда не класть.
    # Сколько строк указателя памяти — уже «разрослась» (они читаются в каждом разговоре). 0 — молчать.
    "memory": {"warn_lines": 40, "duplicates_check_hours": 24, "duplicates_threshold": 0.85},
    "cycle": {"enabled": True, "steps": [
        {"name": "Обновить JustDay", "run": "justday update", "at": "05:00", "away": True, "on": True},
        {"name": "Проверить части", "run": "justday doctor --quick", "at": "05:30", "away": True, "on": True},
        {"name": "Расшифровать присланные видео", "run": "justday transcript --queue", "every_hours": 3,
         "away": True, "on": True},
        # не трогает модель и подписку: только переносит строки указателя между двумя файлами
        # выключен: пишет ему в Telegram, пока он сам не включил (Настройки → Цикл)
        {"name": "Утренняя сводка в Telegram", "run": "justday briefing --send", "at": "09:00", "away": False,
         "on": False},
        {"name": "Свести память", "run": "justday memory tidy", "at": "05:15", "away": True, "on": True},
    ]},
    # name_candidate: имя в речи ищет Whisper, но только в отрывке, где openWakeWord хоть раз дал этот балл;
    # иначе он гонялся на всякую речь в комнате и не отпускал видеопамять (Р-30). 0 = на любую речь.
    # Если «Джарвис» перестал будить — смотри в журнале «name heard … (openWakeWord N)» и опусти планку.
    "wakeword": {"enabled": False, "names": True, "wake_names": [], "model": "hey_jarvis",
                 "threshold": 0.5, "threshold_while_playing": 0.7, "name_candidate": 0.05},
    "brain": {
        # claude | ollama | openrouter | deepseek | custom — see `justday model list`
        "provider": "claude",
        "base_url": "",  # only for provider = "custom"
        "context_tokens": 0,  # model context window for non-Claude providers (0 = provider default)
        "model": "haiku",
        # Модель под задачу. Лёгкая справляется с девятью просьбами из десяти — «открой дискорд»,
        # «сделай тише», «какая погода», — и держать на них сильную значит остаться без лимитов к
        # обеду. Решает не список слов, а местная модель на той же видеокарте: она стоит ноль и
        # отвечает за полсекунды. Повышение происходит до работы, понижение — после неё, чтобы
        # человек не ждал смены модели ради того, что и так будет быстрым.
        "auto_model": True,
        "light_model": "haiku",
        # Кто решает, кем отвечать. «never» — ход сразу идёт на лёгкой модели, без судьи: он
        # съедал секунду и шесть гигабайт карты ради ответа «light» в 99% случаев. Если задача
        # не по силам, лёгкая сама отвечает «НУЖНА: sonnet», и демон повторяет вопрос выше.
        # «always» — как было: местный судья перед каждым ходом.
        "ask_judge": "never",
        "strong_model": "sonnet",
        # Четвёртая ступень — за настоящую работу, а не за задачу на один присест: спроектировать
        # или написать с нуля, переписать проект, разобраться в большом чужом коде. Пусто — такой
        # работы не бывает, обходимся сильной.
        "huge_model": "opus",
        # Усилие тоже выбирается под задачу, а не настройкой: «который час» от высокого усилия не
        # становится точнее, а разбор чужой ошибки без него кончается правдоподобной догадкой.
        # false — держать то, что стоит в `effort`.
        "auto_effort": True,
        # Сколько минут тишины держать сильную модель после того, как её позвали: следующая реплика
        # той же работы не должна снова начинаться с лёгкой.
        "stay_up_minutes": 10,
        # Рабочий режим (10 нояб.: «роутер, настроенный именно под работу»): хайку не берётся вовсе,
        # всё минимум на сонете, большая работа сразу на опусе. Включается голосом.
        "work_mode": False,
        # Куда идти, когда у Claude кончился лимит. По порядку, пропуская тех, у кого нет ключа.
        # Лимит кончается предсказуемо, раз в несколько часов, и всё это время бесплатные модели
        # прекрасно откроют дискорд и ответят на вопрос — сидеть в скудном местном режиме незачем.
        # Пустой список — никуда не переходить, честно сказать и ждать.
        "fallbacks": ["openrouter", "ollama"],
        "fallback_models": {},   # поставщик → модель, если не хочется первой из предложенных
        # Наверху роутера — тот, кем хочется думать всегда. Уйдя вниз, мы туда и возвращаемся.
        "home_provider": "claude",
        # Через сколько часов начать проверять, вернулся ли лимит. 0 — не возвращаться самому.
        "fallback_back_after_hours": 5,
        # Как часто после этого спрашивать верхнего: «ты уже отвечаешь?» Один крошечный вопрос, не
        # разговор. Угадывать, когда лимит вернётся, нечем — Claude этого не говорит, — а проверка
        # стоит одного слова и возвращает нас наверх в тот же час, а не через сутки.
        "fallback_check_minutes": 15,
        # Совсем мелкие просьбы — «который час», «громче», «как дела» — не стоят даже лёгкой
        # облачной модели. Если здесь стоит имя местной модели (например qwen3:0.6b), такие
        # просьбы уходят ей: она на вашей видеокарте, стоит ноль и отвечает мгновенно. Пусто —
        # не использовать. Сейчас она говорит ответы на «привет», «как дела», «ты тут» (chitchat.py);
        # как отдельная ступень роутера берётся только при `ask_judge = "always"`. Инструменты ей почти не даются, поэтому и берётся она только на то,
        # где делать ничего не надо.
        "tiny_model": "qwen3:0.6b",
        "tiny_provider": "ollama",
        # Своя нейросеть для «запусти локальную нейросеть» (имя из `ollama list`); пусто — первая установленная.
        "local_model": "",
        "effort": "low",
        "permission_mode": "auto",
        "chrome": True,
        # Схемы инструментов в контексте: on — подгружаются по мере надобности (стартовый контекст
        # втрое меньше, а значит и счёт), auto — решает Claude Code, off — все схемы сразу.
        "tool_search": "on",
        # Потолок разговора в токенах: дойдя до него, Claude Code сжимает историю и продолжает.
        # 80 000, а не 200 000: голосовой разговор идёт с паузами, кэш промпта за 5 минут стынет, и
        # каждый ход после паузы заново платит запись всей истории — медиана 124 тыс. токенов на ход,
        # среднее 237 тыс. (Р-25). Голосу хватает свежего; 0 = как решит Claude Code.
        "context_window": 80000,
        # Resume the previous conversation if it was active within this many hours.
        "resume_within_hours": 12,
        # Голос жил в одном разговоре с утра до ночи: история дорастала до context_window, и
        # Claude Code перед ответом молча сжимал её по 40 секунд — «думает бесконечно и не
        # отвечает» (7 октября). Поэтому после паузы или при разросшейся истории начинаем заново:
        # голосу нужно последнее, долгое хранит память, а не разговор. 0 = не начинать заново.
        "fresh_after_minutes": 20,
        "chat_keep_days": 7,          # большая задача в отдельном чате живёт неделю после последнего слова; 0 — вечно
        "claude_cli": "claude",
    },
    "workers": {
        "model": "",  # empty = user's Claude Code default
        "permission_mode": "auto",
        "poll_seconds": 15,
        "auto_review": True,
    },
    # Сценарии: «я сел работать» — несколько привычных действий одной фразой, без модели.
    # [[scenes]] name / phrases / open / close / run / music / silent / say — см. config.example.toml.
    "scenes": [],
    # Планы и заметки пишутся в хранилище Obsidian: vault "" = найти открытое самому.
    # diary_hour: во сколько сама записывается страница дня (0 = не записывать).
    "notes": {"vault": "", "plans": "Планы.md", "diary": "Дневник", "diary_hour": 23},
    # face: что показывать на экране — auto (по сеансу: остров на Wayland, полоска на X11),
    # island или panel. Решается при каждом входе, а не один раз при установке.
    "ui": {
        # Раз во сколько дней напоминать перезагрузиться. Машина, не выключавшаяся месяцами, копит
        # обновления ядра и утёкшую память драйверов — это не катастрофа, но однажды становится ею,
        # и всегда не вовремя. Напоминаем, а не перезагружаем: за компьютером может идти работа,
        # которой ассистент не видит. 0 — не напоминать.
        "reboot_reminder_days": 7,"notifications": True, "face": "auto",
        # В окне настроек прятать тонкую подстройку (пружины, черты, отступы): их слишком много.
        "settings_simple": True},
    # «Я ушёл» closes the open applications and remembers them; «я вернулся» opens them again.
    # keep: what is never closed (a substring of the window class or the application name).
    # История буфера обмена для панели на островке. Пароли в неё не попадают: то, что программа
    # пометила как секрет, и то, что похоже на ключ, не запоминается вовсе — см. clipboard.py.
    # history = false выключает её целиком, и наблюдатель за буфером даже не запускается.
    "clipboard": {"history": True},
    "session": {
        "keep": ["kitty"],
        # Режим сервера: машина выключена для человека и работает для ассистента. Ввод мы не
        # отключаем нарочно (`server.py`): машина без мыши и клавиатуры, до которой почему-то не
        # дотянуться с телефона, — кирпич. `hours` — через сколько сторож сам вернёт её человеку:
        # забытый режим это машина, которая не спит неделю.
        # own_desktop — ассистенту свой рабочий стол: экраны погашены, но стол под ними его, с
        # окнами, разложенными как он их оставил, и работа перекопала бы его к утру. Это его
        # «свой монитор, а не мои», только без виртуальных выходов, которые на NVIDIA ненадёжны.
        "server_mode": {"screens_off": True, "mute": True, "pause_players": True, "hours": 10,
                        "own_desktop": True, "desktop_name": "JustDay",
                        # Подсветка железа (память, плата, клавиатура, мышь) через OpenRGB.
                        # Тёмный экран при полыхающей радугой клавиатуре — это не «компьютер
                        # выключен»: комната всё равно светится, ночью сильнее монитора.
                        "leds_off": True,
                        # Замок: подошедший к машине человек видит запрос пароля, а не чужую
                        # работу. Цена честная — пока сеанс заперт, ассистент не водит мышью по
                        # чужим окнам; всё остальное (код, проверки, коммиты, сеть) идёт как шло.
                        "lock": True},
    },
    "updates": {"check": True, "interval_hours": 6, "channel": ""},   # пусто — та ветка, на которой стоит копия; stable — релизы; main — бета
    # personal voice profile (Settings → Голос и звук → «Настроить под мой голос»)
    "voiceprint": {"mode": "off", "profile": "*"},  # profile — чей голос слушать; «*» — любой записанный (он выбрал так 9 ноя)  # off | wake (only wake word / follow-ups must be you) | always
    # Dynamic Island look & feel (applied live)
    "island": {
        "animations": "spring",  # spring (Apple-like bounce) | smooth | off
        "accent": "blue",  # основной цвет: blue | indigo | purple | pink | graphite | цвет темы (JD.accents)
        "theme": "",  # тема: "" | moss | cocoa | concrete | ice | lavender | winter (JD.themeSurfaces)
        # Свои виджеты: строки «имя:путь к файлу». Виджет «custom:имя» в peek показывает первую строку файла.
        "custom": [],
        "accent_custom": "",  # свой цвет «#rrggbb»; главнее accent
        "font": "",           # свой шрифт; пусто — Inter
        "orbs": True,       # старый тумблер; теперь главное orb_style
        "orb_style": "",    # dots | ring | имя своего ~/.config/justday/orbs/ИМЯ.qml; пусто — по orbs
        "ui_sounds": True,  # тихие звуки интерфейса (island/sounds, собирает scripts/ui_sounds.py)
        "hover_reveal": True,  # hover the top edge to show the island
        # Нужная скорость рывка к краю (точек в секунду), чтобы спрятанный островок раскрылся.
        # Медленное наведение его не зовёт; 0 — раскрывать любым наведением.
        "reveal_flick": 1200,
        "ui_scale": 100,   # размер всего, в процентах; вступает в силу при перезапуске острова
        "show_weather": True,
        "weather_peek": True,      # погода в полоске при наведении на верхний край
        "weather_expanded": True,  # …и в раскрытом островке
        "events_peek": True,
        "events_expanded": True,
        "show_events": True,  # last answer / new mail / Claude status in the hover view
        # Что играет — показывать или нет, и где именно. Полоска (peek) и раскрытая карточка
        # нужны не всем одинаково: один хочет видеть трек всегда, другому он мешает в свёрнутом
        # виде и нужен только в раскрытом. Раньше выбора не было вовсе, а источником был жёстко
        # вписанный Spotify — у всех, кто слушает не его, полоска пустовала.
        #
        # prefer — кого показывать первым, если играет несколько сразу (куски имени MPRIS или
        # desktop entry, в нижнем регистре). ignore — кого не показывать никогда: браузер,
        # играющий рекламу в соседней вкладке, сюда и просится.
        "player_peek": True,       # трек в свёрнутой полоске
        "player_expanded": True,   # карточка плеера в раскрытом островке
        "player_prefer": ["spotify"],
        "player_ignore": [],
        # Островок сам показывает уведомления, забирая место сервера на шине, если оно свободно.
        # Уведомления на фридесктопе показывает тот, кто занял это место первым, и оно одно на всю
        # систему: убрав панель плазмы, мы оставили его пустым, и его занимал чужой демон. false —
        # не занимать (тогда показывать их будет кто-то другой, со своим видом).
        # Пока ассистент работает, островок показывает только значок; строка и подробности — по
        # нажатию. Работа идёт почти всегда, и полоса в шестьсот точек с текстом, которого никто не
        # просил, висела бы почти всегда. false — показывать строку сразу, как было раньше.
        # Вид верхней полосы: island — капсула под краем, bar — сплошная полоса во всю ширину,
        # notch — вырез, прижатый к краю и скруглённый только снизу. Капсула посреди верхнего края
        # перекрывает вкладки браузера, и это не вкусовщина, а причина иметь выбор.
        # bar сидит вплотную к краю и красится той же заливкой, что и меню из неё.
        # bar_autohide — уезжает, пока не подвести курсор; иначе висит всегда.
        # Полноэкранное окно прячет полосу само, отдельно от bar_autohide.
        # Что стоит в полоске и в каком порядке: assistant, cat, clock, date, player, event, timer, muted,
        # focus, weather, cpu, ram. Виджет, которого нет в списке, не рисуется; тот, что не к месту (нет трека, нет
        # таймера), скрывается сам.
        "peek": ["assistant", "cat", "clock", "date", "player", "event", "timer", "muted", "focus", "weather"],
        "style": "island",
        "bar_autohide": False,
        "bar_height": 44,  # толщина сплошной полосы в точках; карточка растёт вниз от неё
        "above": True,    # держать верхнюю полосу над обычными окнами
        "cat": False,     # бегущая кошка на верхней полосе, отдельно от dock.cat
        "cat_place": "clock",  # где она на сплошной полосе: clock — у часов, tray — среди значков трея
        "work_quiet": True,
        "notification_server": True,
        "menu_sound": True,    # какие блоки показывать в главном меню
        "menu_event": True,
        "menu_model": True,
        "menu_recent": True,
        "menu_ask": True,
        "menu_player": True,
        "menu_top_chat": True,      # верхние кнопки меню: прячутся в правке
        "menu_top_tools": True,
        "menu_top_settings": True,
        "menu_order": ["ask", "player", "t_mic", "t_voice", "t_sounds", "t_notifs", "t_coffee", "t_wifi", "t_bt",
                       "t_server", "sound", "event", "model", "lists",
                       "w_clock", "w_weather", "w_load", "w_note", "a_shot", "a_emoji", "a_clip", "a_mixer",
                       "a_load", "a_files", "a_kde", "a_update"],   # порядок виджетов пульта
        "menu_sizes": [],          # размеры виджетов пульта: «id:2x1»; пусто — у каждого свой по умолчанию
        "menu_tools": [],          # порядок кружков полки Alt+Space; «|» — место подписи; пусто — свой
        "menu_tools_off": [],      # спрятанные кружки полки
        "menu_layout": "grid",     # программы в меню: "grid" плитками или "list" строками
        "menu_t_server": False,    # плитка «Режим сервера» гасит экраны: по умолчанию спрятана
        # виджеты из галереи правки пульта: по умолчанию не на пульте, их добавляют сами
        "menu_w_clock": False,
        "menu_w_weather": False,
        "menu_w_load": False,
        "menu_w_note": False,
        "menu_a_shot": False,
        "menu_a_emoji": False,
        "menu_a_clip": False,
        "menu_a_mixer": False,
        "menu_a_load": False,
        "menu_a_files": False,
        "menu_a_kde": False,
        "menu_a_update": False,
        "menu_note_text": "",      # текст виджета «Заметка»
        "show_notifications": True,  # mirror desktop notifications on the island (they never leave the computer)
        # Where toast/shade notifications appear (Telegram-style), independent of the island pill:
        # screen: "" = same monitor as the island; "primary" | "secondary" | output name (HDMI-A-1, DP-2…)
        # position: top-left | top-center | top-right | bottom-left | bottom-center | bottom-right
        # (empty position = follow island.position)
        "notification_screen": "secondary",
        # "island" — на месте самого островка, на пару секунд. На Windows так по умолчанию: угла
        # экрана, как у Telegram, там нет, а островок есть всегда.
        "notification_position": "island" if WINDOWS else "top-right",
        # Transient system HUD (volume / layout / brightness) — Noctalia-style OSD.
        # Separate from Telegram-style app toasts (notification_*). Empty position = near island.
        "show_osd": True,
        "osd_screen": "island",  # primary | secondary | island | output name
        "osd_position": "top-center",  # top|bottom + -left|-center|-right; empty = follow island
        "city": "",  # weather location; empty = no weather requests at all
        "screen": "",  # monitor name (e.g. DP-2); empty = the one at the top-left
        # Где висит сам остров и где открывается меню приложений:
        # top-left | top-center | top-right | bottom-left | bottom-center | bottom-right
        "position": "top-center",
        # dock = меню вырастает из значка в доке (и садится к нему), иначе — угол экрана
        "menu_position": "dock",
        # How much room to leave above the island: a panel along the top edge stays reachable
        "top_margin": 8,
        # Размер меню приложений. Он не считается по содержимому нарочно: тогда карточка меняла
        # высоту на каждом разделе, и лента разделов уезжала из-под курсора. Меняется углом самой
        # карточки, сюда записывается сам.
        # Существо в островке вместо кольца. Пока выключено: нарисованный кодом зверь сделан, но
        # до уровня остального островка не дотягивает, и ставить недоделанное по умолчанию нельзя.
        # Включается одним переключателем, когда захочется посмотреть.
        "buddy": False,
        # Скин маскота: имя папки из ~/.local/share/justday/mascots или из data/mascots. Пусто —
        # рисуем своего, кодом. Список: `justday mascots`.
        "mascot": "",
        "mascot_size": 100,     # насколько крупно показывать зверя, в процентах
        # card — карточка, которую тянут за угол; launchpad — во весь экран: крупная сетка и плитки управления.
        "menu_style": "card",
        "start_style": "menu",  # что открывает кнопка «Пуск» и Meta: menu | search
        "menu_width": 760,
        "menu_height": 500,
        "spotlight_width": 720,   # Alt+Пробел: ширина и предел высоты, тянутся углом
        "spotlight_height": 760,
        "video_width": 640,  # the island video frame, in points — dragged by its corner, remembered here
        "video_volume": 1.0,  # how loud that frame is, 0–1 (the wheel over it)
        # Как Qt крутит анимации. basic (его Qt выбирает сам) — таймером, шестьдесят шагов в
        # секунду при любой развёртке: движение идёт ступеньками. threaded — по развёртке, плавнее
        # на глаз, но оболочка рисуется в два-три раза чаще, и на занятой видеокарте это заметно
        # сильнее, чем ступеньки. Поэтому по умолчанию решает Qt, а выбор — за человеком.
        "render_loop": "auto",
        # Материал дока, лотка и меню: frosted (размытие), glass (размытие прозрачнее, с бликом),
        # solid (без размытия). Размытие — самый дорогой эффект композитора: он пересчитывает
        # многопроходное размытие каждый раз, когда под ним что-то меняется. На занятой видеокарте
        # solid даёт больше, чем всё остальное вместе.
        "material": "frosted",
        # Уведомления и так приходят на остров. Плазма при этом показывает свою всплывашку — одно и
        # то же дважды, вторым разом в чужом оформлении. false выключает её «не беспокоить»-ом:
        # история остаётся, программы как звали Notify, так и зовут, остров всё слышит.
        "system_popups": False,
    },
    # Док: полоса программ у края экрана. Закреплённое и открытое, увеличение под курсором,
    # значок меню в начале. position: bottom | top; reserve — exclusiveZone-магнит (по умолч. выкл.).
    "dock": {
        "enabled": True,
        "position": "bottom",
        "icon_size": 44,
        "spacing": 20,          # расстояние между значками, в точках
        "magnify": True,
        # На сколько процентов значок вырастает под курсором и насколько широкой волной это идёт
        # по соседям (в процентах от ячейки). Стиль движения: spring — с отскоком, как у макоси,
        # smooth — плавно и без отскока, instant — волна просто следует за курсором.
        # На сколько процентов вырастает ближний к курсору значок и какой ширины волна идёт по
        # соседям (в процентах от ячейки). 80% — это ×1,8, как у макоси.
        "magnify_scale": 80,
        "magnify_spread": 200,
        "animation": "spring",
        # Пружина: жёсткость (быстрее доезжает до размера) и затухание (меньше — сильнее отскок).
        # Затухание 1 — без отскока вовсе, это и есть стиль «плавно».
        "spring": 180,
        "damping": 0.8,
        "autohide": False,
        "hide_taskbar": False,  # Windows: спрятать панель задач, пока работает док (island/host.py)
        # exclusiveZone / strut (магнит): развёрнутые окна останавливаются над доком.
        # По умолчанию выкл.: окна могут наезжать на полосу дока, а hide_on_fullscreen тогда
        # прячет док по геометрии (перекрытие нижней/верхней полосы или полный экран). Позвать
        # обратно — наведением на край, как у островка/лотка. true = Plasma-панель + чёрная
        # полоса под обоями как цена магнита.
        "reserve": False,
        "show_running": True,   # открытые окна незакреплённых программ
        # Кнопка в доке, которая показывает и прячет полосу лотка. Для тех, кому полоса сбоку не
        # нужна постоянно: значки чужих программ лежат за одной кнопкой и не занимают край экрана.
        # По умолчанию выключена — это добавка, а не то, что надо всем.
        "tray_button": False,
        "show_trash": True,
        # Подписи: off — нет совсем, hover — под курсором, always — имя под каждым значком.
        # true и false тоже понимаются: это прежние «под курсором» и «нет».
        "labels": "hover",
        # Чем отмечено открытое: dot (точка), line (чёрточка), bar (полоса), glow (свечение за
        # значком), none (ничем).
        "indicator": "dot",
        # Прятать док, когда окно наезжает на его полосу или уходит в полный экран — даже без
        # autohide. Позвать обратно наведением на край (как островок/лоток).
        "hide_on_fullscreen": True,
        # Как прячущийся док зовут обратно. Зона у края широкая, но входа в неё мало: док выезжает
        # на взмах — на быстрое движение к краю. Так широкая зона не мешает: мимо ходят медленно, к
        # доку — быстро. Медленный путь остался один: упереться в самый край экрана.
        # На каких экранах быть доку: primary — только там, где живёт островок; all — на каждом.
        # Главным всё равно остаётся один: он рассказывает островку, где лежит карточка и откуда
        # растить меню, и будь таких рассказов два, они бы спорили.
        "screens": "primary",
        "reveal_zone": 28,      # высота зоны вызова в точках
        "reveal_flick": 1400,   # нужная скорость в точках в секунду; 0 — звать любым наведением
        # Заголовки открытых окон под подписью. Картинок-предпросмотров тут нет и быть не может:
        # снимать чужие окна на KWin умеет только композитор, обычным клиентам он этого не даёт.
        "preview": True,
        # Порядок значков — перетаскиванием. Порог у захвата свой, поэтому обычное нажатие
        # остаётся нажатием; false — если док трогают случайно и порядок «уезжает» сам.
        "reorder": True,
        # Как значок идёт за рукой: free — вплотную, rubber — «на резинке», отстаёт и тянется до отрыва.
        "drag_style": "free",
        # «Колесо»: под непрерывным увеличением появляются защёлки, как у переключателя. Выбор
        # меняется не на середине между значками, а при заходе в соседа достаточно глубоко, —
        # поэтому он не дрожит, когда рука стоит на границе. Переход даёт короткий щелчок.
        "wheel": False,
        "detent": 90,           # сила щелчка в процентах; 0 — защёлки без толчка
        # Значок, из которого достаётся меню: grid = своя сетка точек, apple = «start-here» из темы
        # значков (в макосных темах это яблоко), или прямо имя значка из темы. По умолчанию своя:
        # яблоко — чужой товарный знак, и показывать его всем, у кого макосная тема, нельзя (Р3-8).
        "launcher": "grid",
        "cat": True,            # бегущая кошка: чем сильнее занят процессор, тем быстрее бежит
        "cat_sleep_below": 0,   # ниже этого процента кошка ложится спать (0 — не спит никогда)
        "clock": False,         # часы в доке (сверху они уже есть)
        # Состав полосы, слева направо. Слова: launcher (значок меню), pinned (закреплённое),
        # running (открытое, но не закреплённое), trash, cat, clock, sep (черта), space (промежуток).
        # Порядок в списке и есть порядок на экране: «часы слева» — это не новая настройка, а другой
        # порядок слов. Пустой список — тот, что ниже.
        "layout": ["launcher", "sep", "pinned", "running", "sep", "trash", "sep", "cat", "clock"],
        "separator_room": 0,      # место под черту в точках; 0 — как получится из расстояния
        "separator_width": 1,     # толщина самой черты
        "separator_height": 62,   # её высота, в процентах от значка
        "separator_opacity": 16,  # насколько она заметна, в процентах
        # Палитра поверх значков дока: original | light | clear | tinted | mono
        "icon_style": "original", "icon_tint": "#7AC8FF",
        # Классы окон, которые получают отдельную ячейку в доке на каждое окно (а не на приложение).
        # По умолчанию — пусто, можно добавить через настройки: justday config set dock.separate_instances '["octium"]'
        "separate_instances": [],
    },
    # Трей: чужие значки (те, что кладут в системный лоток) отдельной полосой у бокового края.
    # position: left | right; align: center | start | end.
    # hidden — идентификаторы значков, которых в полосе быть не должно. Мост xwayland кладёт в
    # лоток служебное окно, которое человеку не нужно никогда.
    "tray": {"enabled": True, "position": "left", "align": "center", "icon_size": 26, "reserve": False,
             "order": [],  # id значков в том порядке, как их поставил человек
             "autohide": False, "hidden": ["xwayland video bridge"],
             # Увеличение под курсором — то же, что у дока, только повёрнутое на бок. Полоса лотка
             # такая же сплошная поверхность, и отвечать на курсор должна так же: два разных
             # поведения у двух соседних полос — верный способ получить оболочку, которая ведёт
             # себя по настроению. Лоток растёт скромнее дока: значки там чужие и мельче.
             # Пружина и затухание общие с доком — это не вкус полосы, а нрав всей оболочки.
             "magnify": True, "magnify_scale": 60, "magnify_spread": 160,
             # Раскладка клавиатуры первой ячейкой полосы: две буквы, нажатие переключает.
             "layout": True,
             "files": True,          # кольцо копирования и переноса файлов
             # Наведение обводит значок рамкой, а не подкладывает под него пузырь: пузырь больше
             # значка и читается как второй, сломанный значок под первым. false — не рисовать и
             # рамку: остаются одни значки.
             "hover_frame": True,
             # Палитра значков: original | auto | light | clear | tinted | mono
             "icon_style": "original", "icon_tint": "#7AC8FF"},
    # Accessibility bus on: Qt/GTK apps expose their buttons, so `look` can mark them for exact clicks.
    # coffee — «кофе»: экран не гаснет, машина не спит (server.coffee); переживает перезагрузку.
    "desktop": {"accessibility": True, "coffee": False},
    # Настоящий звонок (`src/justday/telnyx.py`). Ключ живёт только в связке ключей под именем
    # telnyx — здесь его нет и быть не должно: конфиг уезжает в репозиторий, связка нет.
    # from — купленный номер, app_id — приложение Call Control из портала. Пусто — звонков нет.
    "phone": {"telnyx": {"from": "", "app_id": "", "voice": "Azure.ru-RU-DmitryNeural", "language": "ru-RU",
                         "public_key": ""}},   # публичный ключ вебхуков (не секрет): подпись событий звонка
    # Оболочка в терминале (`justday terminal`): один терминал, роутер движков.
    #
    # Порядок — это и есть приоритет: «сначала Клод, потом ChatGPT, потом что осталось». Ступень
    # пишется как «движок:модель»; делится по первому двоеточию, потому что в имени местной модели
    # двоеточие тоже есть. Ступени, куда нечем войти, пропускаются — иначе каждая задача начиналась
    # бы с провала: поставщик без ключа отвечает ошибкой, а ошибку роутер понимает как лимит.
    "terminal": {
        # Один роутер на весь проект: плагин OpenCode берёт ступени отсюда (`shell.ensure`).
        # Бесплатные модели OpenCode (`opencode/*-free`) здесь нарочно нет: их логи не наши, и команды
        # с правами им отдавать нельзя (Р-60). NVIDIA NIM — бесплатные кредиты аккаунта, стоит выше
        # платной openrouter: когда подписка кончилась, работа должна идти даром, а не на его кредитах.
        # Замерено 3 октября (`opencode run`, короткий вопрос): nemotron-3-ultra-550b — 29 с.
        "ladder": ["claude:opus", "claude:sonnet", "opencode:openai/gpt-6-luna",
                   "opencode:nvidia/nvidia/nemotron-3-ultra-550b-a55b",
                   "opencode:cloudflare/@cf/openai/gpt-oss-120b",
                   "opencode:openrouter/qwen/qwen3-coder", "opencode:ollama/qwen3.5:9b"],
        # Номер аккаунта Cloudflare для Workers AI (не секрет, он виден в адресе панели); ключ — в связке.
        "cloudflare_account": "",
        "effort": "",          # low | medium | high; пусто — как решит сам Claude Code
        # Сколько ждать первого слова от ступени. Ступень с просроченным входом не отказывает —
        # она висит молча и бесконечно, и работа висит вместе с ней. Дальше первого слова ждём
        # сколько надо: думать десять минут над настоящей задачей нормально.
        "first_word_seconds": 90,
        # Выбирать модель и усилие по самой задаче: «который час» не стоит ни высокого усилия, ни
        # самой сильной модели, а переписать половину проекта стоит и того и другого. Решает та же
        # местная модель-судья, что и у голосового Джарвиса (`dispatch`).
        "auto": True,
        # Кем брать задачу на ступени Claude Code — под саму задачу, а не настройкой. Снизу вверх:
        # ответить словом, сделать одно дело, написать и починить код, спроектировать большое.
        # Решает та же местная модель-судья, что и у голосового Джарвиса (`dispatch`), а если она
        # ошиблась в сторону лёгкой — лёгкая передаёт задачу выше сама (`terminal.hand_up`).
        "models": {"tiny": "haiku", "light": "haiku", "strong": "sonnet", "big": "opus"},
        "hand_up": True,           # разрешить лёгкой модели сказать «это серьёзнее меня»
        # Пока мы внизу, раз в столько минут у верхнего спрашивают одним словом: «уже отвечаешь?»
        # Спрашивают между задачами, а не посреди: забрать работу у того, кто её делает, значит
        # её потерять.
        "probe_minutes": 15,
        # Сколько раз ночью подтолкнуть, если ход кончился вопросом к человеку. Половина таких
        # вопросов — «какой из двух путей», и выбрать можно самому. Бесконечно толкать нельзя:
        # если без человека правда нельзя, он должен найти это утром словами.
        "night_nudges": 2,
        # Сжатие по своей воле. Разговор упирается в стену «кончился контекст» всегда посреди
        # дела: ход прерывается там, где его застало. Поэтому место считаем сами и просим сжать
        # **между задачами**, когда свободного осталось меньше `compact_at` от окна.
        "compact_at": 0.2,
        "context_window": 200000,   # сколько токенов держит разговор; 0 — не считать место вовсе
        # Уходя на ночь из окна (`/night`), заодно включать режим сервера: он сказал это прямо —
        # «включить и лечь спать». Экран гаснет, музыка встаёт на паузу, машина не засыпает.
        "night_server": True,
        # Claudex-петля: после задачи, которая что-то изменила в репозитории, Codex (ChatGPT, read-only,
        # без сети) читает изменения и пишет замечания, Claude исправляет обоснованные. Не больше двух
        # кругов: третий — это две нейросети, спорящие о вкусе. Codex нет или он не вошёл — шаг молча
        # пропускается. false — не ревьюить вовсе.
        "review": True,
        "review_rounds": 2,
        "review_timeout": 300,      # секунд на один круг ревью
    },
    # Наблюдатель (`observer.py`): Джарвис пишет первым, но только о встрече, до которой осталось не больше
    # lead_minutes, и один раз. Канал — уведомление, Telegram (бесплатно) и голос, если он за компьютером.
    # Звонка нет: он стоит денег. Нужен подключённый календарь (`justday calendar setup`).
    # Шкала инициативы (П22): 0 — сам не заговаривает; 1 — раз в три часа, 2 — раз в час, 3 — раз в 20 минут.
    # Только когда он за компьютером, не в игре и давно молчит; встречи — отдельно, в observer.
    "initiative": {"level": 0},
    "observer": {"enabled": True, "lead_minutes": 20, "telegram": True,
                 # «Успеете ли»: если он отдал боту живую геопозицию, срок напоминания растёт на дорогу. Адрес
                 # встречи уходит в Nominatim, две точки — в OSRM (оба OpenStreetMap, без аккаунтов); false — не ходить.
                 "travel": True},
    # Присмотр (`guardian.py`): игра в фокусе дольше after_minutes → один вопрос в день про дело.
    # Он сам попросил (25 окт); выключить: `justday config set watch.enabled false`.
    "watch": {"enabled": True, "apps": ["roblox"], "after_minutes": 10,
              "question": "Уже давно в игре. Домашка сделана? Скинь фото, если да.",
              # Имена окон focus.schedule, в которые игра закрывается сразу (его п.24): ["Работа"].
              "close_during": []},
    # Local model for private data (mail). Ollama listens on localhost only.
    "local_llm": {"url": "http://127.0.0.1:11434", "model": "qwen3.5:9b", "num_ctx": 16384,
                  "keep_alive": "10m",
                  # Судья («лёгкая это задача или сильная») отвечает одним словом, и держать
                  # ради него на карте шесть гигабайт нельзя: нейронному голосу тогда некуда
                  # грузиться. Пусто — тот же model; маленькая модель здесь лучше (например
                  # `ollama pull qwen3:0.6b`).
                  "judge_model": "", "judge_keep_alive": "20s"},
    "mail": {
        "address": "",
        "imap_host": "imap.gmail.com",
        "smtp_host": "smtp.gmail.com",
        # Gmail search syntax: Primary = what a person wrote; the rest is only counted
        "query": "category:primary is:unread newer_than:7d",
        "other_query": "is:unread newer_than:7d -category:primary",
        "max_letters": 8,
        "announce": False,  # по умолчанию тихо: say "новое письмо от …" when important mail arrives
        "poll_seconds": 180,
    },
    # Local creative studio (justday studio): ComfyUI is found automatically; empty = auto
    "studio": {"comfy_dir": "", "python": "", "url": "", "rmbg_dir": "", "free_after": True},
    # Own player: music from YouTube is downloaded to ~/Music/JustDay/YouTube and plays in a background mpv.
    # video_where: ask | island | window | browser — where "включи видео …" plays
    # duck: the music gets quieter while the assistant listens or speaks
    # color: theme = the island takes the colour the music is about (a character's theme, a game's palette),
    # asked of the model once per track and kept in ~/.local/state/justday/colors.json; cover = the old way,
    # the brightest pixel of the artwork. color_web: let that question use web search for tracks the model
    # does not know. Track titles (never the audio) leave the machine for this, like any other request.
    # video_where_strict: keep the chosen place even when the request names another one
    # ("включи в островке" is honoured by default, whatever video_where says)
    # never: words that must not be in a track's title ("lofi") — such results are dropped, not played
    "media": {"video_where": "ask", "video_where_strict": False, "volume": 70, "duck": True, "show_player": True,
              "color": "theme", "color_web": True, "normalize": False, "never": [],
              "mouse_buttons": False},
    # Spoken name → desktop id, checked first by the instant path (e.g. "дискорд" = "org.equicord.equibop").
    "apps": {"aliases": {}},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    # Копия, а не сами DEFAULTS: без config.toml выбор модели, громкость и язык голоса правили
    # умолчания всего процесса, а reload_settings сравнивал объект сам с собой и не видел ничего (Р-18).
    # Копия нужна, только когда файла нет: иначе её тут же заменяет результат слияния (оно копирует само), а
    # лишний deepcopy стоил около 0,8 мс из 1,3 — и load() зовут на каждую команду, не раз.
    cfg = copy.deepcopy(DEFAULTS) if not CONFIG_FILE.exists() else {}
    if CONFIG_FILE.exists():
        try:
            with CONFIG_FILE.open("rb") as f:
                cfg = _merge(DEFAULTS, tomllib.load(f))
        except tomllib.TOMLDecodeError as e:
            # Settings UI writing `[island] # comment` used to miss the header and append a
            # second `[island]` — tomllib then refuses the file and Settings never opens.
            if "twice" in str(e).lower() and heal_duplicate_tables():
                with CONFIG_FILE.open("rb") as f:
                    cfg = _merge(DEFAULTS, tomllib.load(f))
            else:
                # Одна опечатка при ручной правке — и демон не поднимался вовсе: JustDay просто мёртв, а
                # человек не знает почему. Испорченный файл откладываем рядом (из него можно вернуть
                # настройки) и живём на умолчаниях.
                broken = CONFIG_FILE.with_name(CONFIG_FILE.name + ".broken")
                os.replace(CONFIG_FILE, broken)
                logging.getLogger("justday").warning("config.toml не читается (%s) — отложен в %s", e, broken)
                cfg = copy.deepcopy(DEFAULTS)
    return cfg


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k} = {_toml_value(x)}" for k, x in v.items()) + "}"
    return json.dumps(str(v), ensure_ascii=False)


def _section_header_index(lines: list[str], section: str) -> int | None:
    """Index of `[section]` — trailing comments allowed (`[island]  # …`).

    Must not match a longer table name: `[island.extra]` is not `[island]`.
    """
    head = f"[{section}]"
    for i, raw in enumerate(lines):
        s = raw.strip()
        if s == head:
            return i
        if not s.startswith(head):
            continue
        rest = s[len(head):]
        if not rest or rest.lstrip().startswith("#"):
            return i
    return None


def _header_name(line: str) -> str | None:
    m = re.match(r"^\[([A-Za-z0-9_.-]+)\]\s*(#.*)?$", line.strip())
    return m.group(1) if m else None


def heal_duplicate_tables() -> bool:
    """Merge later duplicate `[table]` blocks into the first (last key wins). Returns True if rewritten."""
    if not CONFIG_FILE.exists():
        return False
    lines = CONFIG_FILE.read_text(encoding="utf-8").splitlines()
    by: dict[str, list[int]] = {}
    for i, raw in enumerate(lines):
        name = _header_name(raw)
        if name:
            by.setdefault(name, []).append(i)
    dupes = {n: idxs for n, idxs in by.items() if len(idxs) > 1}
    if not dupes:
        return False

    # Rebuild: keep first occurrence of each table; fold keys from later ones over it.
    out: list[str] = []
    i = 0
    seen: set[str] = set()
    pending_keys: dict[str, dict[str, str]] = {n: {} for n in dupes}  # name -> key -> full line
    # First pass: collect key overrides from duplicate blocks (later wins)
    for name, idxs in dupes.items():
        for start in idxs[1:]:
            end = next((j for j in range(start + 1, len(lines)) if _header_name(lines[j])), len(lines))
            for j in range(start + 1, end):
                m = re.match(r"\s*([A-Za-z0-9_]+)\s*=", lines[j])
                if m and not lines[j].lstrip().startswith("#"):
                    pending_keys[name][m.group(1)] = lines[j]

    while i < len(lines):
        name = _header_name(lines[i])
        if name and name in dupes and name in seen:
            # skip this duplicate block entirely
            i = next((j for j in range(i + 1, len(lines)) if _header_name(lines[j])), len(lines))
            continue
        if name and name in dupes:
            seen.add(name)
            start = i
            end = next((j for j in range(start + 1, len(lines)) if _header_name(lines[j])), len(lines))
            block = lines[start:end]
            # apply overrides into the first block
            overrides = pending_keys.get(name) or {}
            present: set[str] = set()
            new_block = [block[0]]
            for raw in block[1:]:
                m = re.match(r"\s*([A-Za-z0-9_]+)\s*=", raw)
                if m and m.group(1) in overrides:
                    new_block.append(overrides[m.group(1)])
                    present.add(m.group(1))
                else:
                    new_block.append(raw)
                    if m:
                        present.add(m.group(1))
            for key, raw in overrides.items():
                if key not in present:
                    new_block.insert(1, raw)
            out.extend(new_block)
            i = end
            continue
        out.append(lines[i])
        i += 1

    write_config("\n".join(out) + "\n")
    return True


def set_value(section: str, key: str, value) -> None:
    """Set one key in config.toml, keeping the user's comments and layout."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_FILE.exists():
        heal_duplicate_tables()
    lines = CONFIG_FILE.read_text(encoding="utf-8").splitlines() if CONFIG_FILE.exists() else []
    line = f"{key} = {_toml_value(value)}"
    header = f"[{section}]"
    start = _section_header_index(lines, section)
    if start is None:
        lines += ["", header, line]
    else:
        end = next((i for i in range(start + 1, len(lines)) if _header_name(lines[i])), len(lines))
        for i in range(start + 1, end):
            if re.match(rf"\s*{re.escape(key)}\s*=", lines[i]):
                lines[i] = line
                break
        else:
            lines.insert(start + 1, line)
    write_config("\n".join(lines) + "\n")


def set_cycle_steps(steps: list[dict]) -> None:
    """Replace the cycle's array-of-tables while retaining the rest of config.toml."""
    if not isinstance(steps, list) or any(not isinstance(step, dict) for step in steps):
        raise ValueError("шаги цикла должны быть списком таблиц")

    def value(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return str(v)
        if isinstance(v, str):
            return json.dumps(v, ensure_ascii=False)
        if isinstance(v, (list, tuple)):
            return "[" + ", ".join(value(x) for x in v) + "]"
        if isinstance(v, dict):
            return "{ " + ", ".join(f"{json.dumps(str(k))} = {value(x)}" for k, x in v.items()) + " }"
        raise ValueError(f"неподдерживаемое значение цикла: {type(v).__name__}")

    def array_delta(line):
        depth = 0
        quote = None
        escaped = False
        for char in line:
            if quote:
                if escaped:
                    escaped = False
                elif char == "\\" and quote == '"':
                    escaped = True
                elif char == quote:
                    quote = None
            elif char in {'"', "'"}:
                quote = char
            elif char == "#":
                break
            elif char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
        return depth

    # A compact array of inline tables is equivalent to [[cycle.steps]], and updating one
    # assignment avoids losing neighbouring settings or comments in the user's config.
    assignment = "steps = [" + ", ".join(value(step) for step in steps) + "]"
    lines = CONFIG_FILE.read_text(encoding="utf-8").splitlines() if CONFIG_FILE.exists() else []
    kept: list[str] = []
    step_comments: list[str] = []
    i = 0
    while i < len(lines):
        raw = lines[i]
        header = re.match(r"^\s*\[\[([^]]+)\]\]\s*(?:#.*)?$", raw)
        if header and header.group(1) == "cycle.steps":
            i += 1
            while i < len(lines) and not re.match(r"^\s*\[{1,2}[A-Za-z0-9_.-]+\]{1,2}\s*(?:#.*)?$", lines[i]):
                if lines[i].lstrip().startswith("#"):
                    step_comments.append(lines[i])
                i += 1
            continue
        kept.append(raw)
        i += 1

    lines = kept
    start = _section_header_index(lines, "cycle")
    if start is None:
        lines.extend(["", "[cycle]", *step_comments, assignment])
    else:
        end = next((i for i in range(start + 1, len(lines)) if _header_name(lines[i])), len(lines))
        body = lines[start + 1:end]
        existing = next((i for i, line in enumerate(body) if re.match(r"\s*steps\s*=", line)), None)
        if existing is not None:
            depth = array_delta(body[existing])
            finish = existing + 1
            while depth > 0 and finish < len(body):
                depth += array_delta(body[finish])
                finish += 1
            del body[existing + 1:finish]
            body[existing] = assignment
        else:
            body.extend([*step_comments, assignment])
        lines[start + 1:end] = body

    text = "\n".join(lines) + "\n"
    # Check the completed file before replacing the user's config.
    tomllib.loads(text)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    mode = CONFIG_FILE.stat().st_mode & 0o777 if CONFIG_FILE.exists() else 0o600
    fd, tmp_name = tempfile.mkstemp(prefix=".config.toml.", suffix=".tmp", dir=CONFIG_DIR)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp_name, CONFIG_FILE)
    finally:
        Path(tmp_name).unlink(missing_ok=True)


def ensure_dirs() -> None:
    for d in (CONFIG_DIR, DATA_DIR, STATE_DIR):
        d.mkdir(parents=True, exist_ok=True)


def control_socket(timeout: float | None = 10):
    """Подключённый управляющий сокет демона: unix на Linux, 127.0.0.1 + токен на Windows.

    Одно место на всех клиентов, чтобы Windows не пришлось чинить в каждом из них. Ошибки
    подключения (FileNotFoundError, ConnectionRefusedError) летят вызывающему, как и раньше."""
    import socket

    if not WINDOWS:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(str(SOCKET_PATH))
        except BaseException:
            s.close()
            raise
        return s
    token = TOKEN_FILE.read_text().strip()  # нет файла — демон не запускался: FileNotFoundError
    s = socket.create_connection(("127.0.0.1", CONTROL_PORT), timeout=timeout)
    s.sendall((token + "\n").encode())
    return s


def lock(f, wait: bool = True) -> None:
    """Замок на открытый файл между процессами, держится до его закрытия. На Windows нет fcntl.

    Не дождались (wait=False, а замок чужой) — BlockingIOError, как у flock."""
    if WINDOWS:
        import msvcrt

        try:
            # ponytail: LK_LOCK ждёт ~10 с и сдаётся; для коротких записей состояния хватает.
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        except OSError as e:
            raise BlockingIOError(str(e)) from e
        return
    import fcntl

    fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
