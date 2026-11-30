"""Minimal client for the local model (Ollama on 127.0.0.1). Used for private data that must not reach the cloud."""
from __future__ import annotations

import json
import urllib.request

from . import config, sysload

# 30 ноября в тесной памяти (свободно 1 ГБ, подкачка пуста) мы велели Ollama грузить модель на 5,3 ГБ,
# и компьютер встал намертво до кнопки питания. Своё удобство дешевле его перезагрузки.
MIN_FREE_MB = 2500


class NoMemory(RuntimeError):
    """Модель не загружена, а места под неё в оперативной памяти нет."""


def _check_memory(url: str, model: str) -> None:
    mem = sysload.memory()
    if not mem["total"] or mem["avail"] >= MIN_FREE_MB:  # total 0 — не Linux: там файла подкачки хватает
        return
    try:
        with urllib.request.urlopen(url + "/api/ps", timeout=2) as r:
            if any(m["name"].removesuffix(":latest") == model.removesuffix(":latest") for m in json.load(r)["models"]):
                return  # уже в памяти: ответ ничего не добавит
    except (OSError, ValueError, KeyError):
        pass
    raise NoMemory(f"мало памяти для местной модели: свободно {mem['avail']} МБ")


def chat(system: str, user: str, *, json_mode: bool = False, max_tokens: int = 400, timeout: float = 120,
         model: str = "", keep_alive: str = "") -> str:
    """Спросить местную модель. `model`/`keep_alive` — для тех, кому нужна другая или на недолго.

    Зачем `keep_alive` снаружи. Карта одна, и девятимиллиардная модель занимает на ней шесть
    гигабайт. Если она висит там десять минут после одного вопроса в одно слово, нейронному голосу
    грузиться уже некуда — и Джарвис умолкает (так и было: CUDA out of memory на загрузке голоса).
    Поэтому короткие вопросы просят отпускать память сразу.
    """
    cfg = config.load()["local_llm"]
    body = {
        "model": model or cfg["model"],
        "stream": False,
        "think": False,
        "keep_alive": keep_alive or cfg.get("keep_alive", "30m"),
        "options": {"num_ctx": cfg.get("num_ctx", 16384), "num_predict": max_tokens, "temperature": 0.3},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    if json_mode:
        body["format"] = "json"
    url = cfg["url"].rstrip("/")
    _check_memory(url, body["model"])
    req = urllib.request.Request(url + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)["message"]["content"].strip()


def available() -> bool:
    cfg = config.load()["local_llm"]
    try:
        with urllib.request.urlopen(cfg["url"].rstrip("/") + "/api/tags", timeout=2) as r:
            names = {m["name"] for m in json.load(r)["models"]}
        return cfg["model"] in names or f"{cfg['model']}:latest" in names
    except Exception:
        return False
