"""Необязательные части окружения: что установлено, чего нет и как доставить.

Распознавание речи и нейросетевой голос весят гигабайты, и нужны они не всем: без микрофона
ассистенту нечего слушать, без наушников незачем говорить вслух, а без видеокарты NVIDIA
полтора гигабайта библиотек CUDA скачиваются впустую. Поэтому установщик спрашивает, что
ставить, а этот модуль знает, что в итоге лежит в окружении, и умеет доставить остальное.

    justday parts                 # что есть, чего нет, сколько это весит
    justday parts add speech      # доставить распознавание речи
    justday parts remove cuda     # освободить место
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import config


@dataclass(frozen=True)
class Part:
    name: str
    module: str          # по нему и проверяем: установлено ли на самом деле
    size: str
    what: str            # что появляется вместе с ней
    without: str         # как живётся без неё
    script: str = ""     # не пакет Python, а своя установка скриптом из scripts/ (студия, локальная модель)


PARTS: dict[str, Part] = {
    "speech": Part(
        "speech", "faster_whisper", "~550 МБ",
        "распознавание речи: говорить с ассистентом голосом, имя «Джарвис», диктовка, субтитры",
        "остаётся текстом — горячая клавиша и поле ввода",
    ),
    "voice": Part(
        "voice", "torch", "~750 МБ",
        "нейросетевой голос Silero — тот, которым ассистент отвечает по умолчанию",
        "говорит голос Windows" if config.WINDOWS else "говорит espeak-ng: разборчиво, но по-роботски",
    ),
    "shell": Part(
        "shell", "textual", "~10 МБ",
        "окно своей оболочки: `justday terminal` с роутером движков, строкой состояния и вводом",
        "оболочка работает строкой: `justday terminal \"задача\"`",
    ),
    "cuda": Part(
        "cuda", "nvidia.cublas", "~2.2 ГБ",
        "распознавание речи на видеокарте NVIDIA — в несколько раз быстрее",
        "речь распознаётся на процессоре",
    ),
    # П6: студия и локальная модель — не в ядре и не галочкой установщика, а кнопкой, когда захотелось.
    "studio": Part(
        "studio", "", "~25 ГБ",
        "студия на видеокарте: картинки и увеличение, дальше правка, видео, музыка и 3D по мере надобности",
        "монтаж, субтитры и озвучка работают и так",
        script="setup-studio.sh",
    ),
    "local_llm": Part(
        "local_llm", "", "~8 ГБ",
        "своя модель на видеокарте (Ollama · Qwen 3.5 9B): почта и мелкие задачи не уходят в облако",
        "всё думает облачная модель",
        script="setup-local-llm.sh",
    ),
}
if config.WINDOWS:  # на Linux mpv и yt-dlp ставит дистрибутив; в JustDay.exe их нет (winparts)
    PARTS["music"] = Part("music", "", "~80 МБ", "свой плеер: музыка в островке, ползунок громкости, медиатека",
                          "песни открываются на YouTube в браузере", script="winparts")
    # Эти ставит uv и скрипты bash; в JustDay.exe кнопка «Поставить» у них молча ничего не делала.
    for _n in ("voice", "shell", "cuda", "local_llm"):
        del PARTS[_n]


def have(name: str) -> bool:
    """Установлена ли часть. Проверка по модулю, а не по записи в настройках: только это и правда."""
    part = PARTS.get(name)
    if part is None:
        return False
    if name == "music":
        from . import winparts
        return winparts.have_music()
    if name == "studio":
        from . import studio
        return studio.settings()["comfy"] is not None
    if name == "local_llm":
        return bool(shutil.which("ollama")) or (config.SHARED_DATA / "ollama/bin/ollama").exists()
    try:
        return importlib.util.find_spec(part.module) is not None
    except (ImportError, ValueError):
        return False


def installed() -> list[str]:
    return [name for name in PARTS if have(name)]


def gpu() -> bool:
    return bool(shutil.which("nvidia-smi"))


def suggested() -> list[str]:
    """Что имеет смысл поставить на этой машине: речь и голос, а CUDA — только с видеокартой NVIDIA."""
    # На Windows части короче: совет «justday parts add voice» вёл там в никуда.
    return [n for n in ["speech", "voice"] + (["cuda"] if gpu() else []) if n in PARTS]


def missing_note(name: str) -> str:
    """Одна строка для ответа пользователю, когда часть понадобилась, а её нет."""
    part = PARTS[name]
    return f"{part.what.split(':')[0]} не установлено ({part.size}). Доставить: justday parts add {name}"


def sync(add: tuple[str, ...] = (), drop: tuple[str, ...] = (), dry: bool = False, show: bool = False) -> tuple[bool, str]:
    """Пересобрать окружение с нужным набором частей. Возвращает (получилось, вывод или команда).

    show=True отдаёт вывод прямо в терминал: uv рисует свою шкалу, и видно, что скачивание идёт."""
    want = set(installed()) | set(add)
    want -= set(drop)
    unknown = (set(add) | set(drop)) - set(PARTS)
    if unknown:
        return False, f"неизвестная часть: {', '.join(sorted(unknown))}"
    uv = shutil.which("uv") or str(Path.home() / ".local/bin/uv")
    cmd = [uv, "sync", "--python", "3.12"]
    for name in PARTS:                       # порядок как в PARTS: предсказуемая команда в логах
        if name in want and not PARTS[name].script:
            cmd += ["--extra", name]
    if dry:
        return True, " ".join(cmd)
    if show:
        return subprocess.run(cmd, cwd=config.REPO_DIR).returncode == 0, ""
    p = subprocess.run(cmd, cwd=config.REPO_DIR, capture_output=True, text=True)
    return p.returncode == 0, (p.stderr or p.stdout).strip()[-800:]


@dataclass(frozen=True)
class Leftover:
    what: str
    paths: tuple[Path, ...]
    back: str            # как вернуть
    unit: str = ""       # служба, которой без этих файлов не жить

    @property
    def size(self) -> int:
        return sum(f.lstat().st_blocks * 512 for p in self.paths for f in (p, *p.rglob("*")) if not f.is_dir())


def leftovers(cfg: dict) -> list[Leftover]:
    """Тяжёлое от голосов, которыми он больше не говорит.

    Голос сменили — окружение прежнего оставалось навсегда: у него так лежало 20 ГБ при Silero.
    Модели Whisper не трогаем: кэш Hugging Face общий, их мог скачать и другой редактор."""
    engine = cfg["tts"]["engine"]
    hub = Path(os.environ.get("HF_HOME") or Path.home() / ".cache/huggingface") / "hub"
    found = []
    if engine != "chatterbox":
        found.append(Leftover("голос Chatterbox", (config.SHARED_DATA / "chatterbox", *hub.glob("models--ResembleAI--chatterbox*")),
                              "scripts/setup-chatterbox.sh", "justday-chatterbox"))
    if engine != "qwen":
        found.append(Leftover("голос Qwen", (config.SHARED_DATA / "voice/.venv", *hub.glob("models--Qwen--Qwen3-TTS*")),
                              "scripts/setup-voice.sh"))
    found = [Leftover(x.what, tuple(p for p in x.paths if p.is_dir()), x.back, x.unit) for x in found]
    return [x for x in found if x.paths]


def clean(items: list[Leftover]) -> None:
    for x in items:
        if x.unit:
            subprocess.run(["systemctl", "--user", "disable", "--now", f"{x.unit}.socket", f"{x.unit}.service"],
                           capture_output=True)
            for kind in ("socket", "service"):
                (Path.home() / f".config/systemd/user/{x.unit}.{kind}").unlink(missing_ok=True)
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
        for p in x.paths:
            shutil.rmtree(p)
