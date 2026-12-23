"""Части для Windows, которые на Linux приходят пакетами системы: плеер и студия.

На Linux mpv, yt-dlp и ffmpeg ставит дистрибутив, а студию — scripts/setup-studio.sh. В JustDay.exe их
нет: у друга ползунок «Музыка» ничего не двигал, а «включи песню» открывала браузер (29 нояб.). Класть
их в установщик — плюс двести мегабайт тем, кому музыка не нужна, а yt-dlp устаревает за недели, и
вшитый перестал бы качать. Поэтому они скачиваются с официальных страниц GitHub в DATA_DIR/tools по
кнопке или при первой песне; config кладёт эту папку в PATH, и дальше всё как на Linux.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from urllib.request import Request, urlopen

from . import config

TOOLS = config.TOOLS_DIR
YTDLP = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
# Сборки со страницы mpv.io; там же ffmpeg на 26 МБ вместо 200 МБ полной сборки.
MPV_RELEASES = "https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/latest"
COMFY_RELEASES = "https://api.github.com/repos/Comfy-Org/ComfyUI/releases/latest"
STUDIO = config.SHARED_DATA / "studio"
MODELS = (("checkpoints", "flux1-schnell-fp8.safetensors",
           "https://huggingface.co/Comfy-Org/flux1-schnell/resolve/main/flux1-schnell-fp8.safetensors"),
          ("upscale_models", "4x-UltraSharp.pth", "https://huggingface.co/Kim2091/UltraSharp/resolve/main/4x-UltraSharp.pth"))


def have_music() -> bool:
    return all((TOOLS / f).exists() for f in ("mpv.exe", "yt-dlp.exe", "ffmpeg.exe"))


def _get(url: str, dest: Path, say=print) -> Path:
    """Скачать с докачкой: оборвавшийся на гигабайтах файл не начинается заново."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = Request(url, headers={"User-Agent": "JustDay", **({"Range": f"bytes={have}-"} if have else {})})
    with urlopen(req, timeout=60) as r:
        if have and r.status != 206:  # сервер не умеет докачку — начинаем сначала
            have = 0
        total = have + int(r.headers.get("Content-Length") or 0)
        say(f"{dest.name}: {total // 2**20} МБ")
        with open(part, "ab" if have else "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
    part.replace(dest)
    return dest


def _asset(api: str, pick) -> str:
    with urlopen(Request(api, headers={"User-Agent": "JustDay", "Accept": "application/vnd.github+json"}), timeout=30) as r:
        assets = json.load(r).get("assets") or []
    found = next((a["browser_download_url"] for a in assets if pick(a["name"])), "")
    if not found:
        raise RuntimeError(f"в последнем выпуске нет нужного файла ({api})")
    return found


def _untar(archive: Path, into: Path) -> None:
    """7z распаковывает tar.exe из Windows 10/11 (libarchive): своего 7-Zip у друга может не быть."""
    into.mkdir(parents=True, exist_ok=True)
    # Именно системный: в PATH может стоять tar из Git, а он 7z не читает.
    tar = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "tar.exe"
    subprocess.run([str(tar), "-xf", str(archive), "-C", str(into)], check=True, timeout=3600)


def install_music(say=print) -> None:
    TOOLS.mkdir(parents=True, exist_ok=True)
    if not (TOOLS / "yt-dlp.exe").exists():
        _get(YTDLP, TOOLS / "yt-dlp.exe", say)
    for prog in ("ffmpeg", "mpv"):
        if not (TOOLS / f"{prog}.exe").exists():
            url = _asset(MPV_RELEASES, lambda n, p=prog: n.startswith(f"{p}-x86_64-") and "-v3-" not in n and n.endswith(".7z"))
            a = _get(url, TOOLS / f"{prog}.7z", say)
            _untar(a, TOOLS)
            a.unlink()
    if not have_music():
        raise RuntimeError("плеер скачался не целиком")
    say("плеер готов")


def comfy_dir() -> Path:
    return STUDIO / "ComfyUI_windows_portable" / "ComfyUI"


def install_studio(say=print) -> None:
    """ComfyUI в переносной сборке: свой Python и torch внутри, ничего ставить в систему не надо."""
    if not (comfy_dir() / "main.py").exists():
        # Без NVIDIA студия на Windows думала бы минутами над картинкой: такую не предлагаем вовсе.
        if not shutil.which("nvidia-smi"):
            raise RuntimeError("студии нужна видеокарта NVIDIA")
        url = _asset(COMFY_RELEASES, lambda n: n == "ComfyUI_windows_portable_nvidia.7z")
        a = _get(url, STUDIO / "comfy.7z", say)
        _untar(a, STUDIO)
        a.unlink()
    for folder, name, url in MODELS:
        if not (comfy_dir() / "models" / folder / name).exists():
            _get(url, comfy_dir() / "models" / folder / name, say)
    config.set_value("studio", "comfy_dir", str(comfy_dir()))
    config.set_value("studio", "python", str(comfy_dir().parent / "python_embeded" / "python.exe"))
    say("студия готова")


INSTALL = {"music": install_music, "studio": install_studio}
