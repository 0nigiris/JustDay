"""Бесплатные облачные модели по ключу: мозг Джарвиса там, где нет Claude Code.

Главный мозг — Claude Code (brain.py). Но у друга на Windows его нет, а подписки тем более, и без
мозга Джарвис умел только «открой» и «громче». Здесь — прямой разговор с бесплатными моделями
(Gemini, Groq, OpenRouter, GigaChat) через их OpenAI-совместимый адрес: ключ бесплатный, берётся за минуту.

Имена моделей у бесплатных поставщиков меняются каждые пару месяцев (Groq снял Llama 3.3 в августе
2026). Поэтому модель не вписана намертво: спрашиваем у поставщика список и берём первую подходящую
по предпочтениям; что не ответило — пропускаем и идём к следующему поставщику.
"""
from __future__ import annotations

import json
import logging
import ssl
import time
import urllib.error
import urllib.request
import uuid
from functools import lru_cache
from pathlib import Path

from . import providers

log = logging.getLogger("justday.freellm")

# Порядок — порядок попыток. `secret` — имя ключа в связке, `keys` — где его взять.
FREE: list[dict] = [
    {"id": "gemini", "name": "Google Gemini", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
     "keys": "https://aistudio.google.com/apikey", "prefer": ["gemini-flash-latest", "flash"],
     "note": "лучше всех понимает русский; вход аккаунтом Google"},
    {"id": "groq", "name": "Groq", "base": "https://api.groq.com/openai/v1",
     "keys": "https://console.groq.com/keys", "prefer": ["gpt-oss-120b", "llama-4", "llama", "qwen"],
     "note": "самый быстрый ответ — хорош для голоса"},
    {"id": "openrouter", "name": "OpenRouter", "base": "https://openrouter.ai/api/v1",
     "keys": "https://openrouter.ai/keys", "prefer": ["openrouter/free", ":free"],
     "note": "много бесплатных моделей, 50 запросов в день"},
    # В России первые три закрыты или открываются через раз, а денег на платные у друга нет (20.12).
    {"id": "gigachat", "name": "GigaChat", "base": "https://api.giga.chat/v1",
     "keys": "https://developers.sber.ru/studio", "prefer": ["Ultra", "Max", "Pro", "GigaChat"],
     "note": "работает в России без VPN; вход по Сбер ID"},
]
_model: dict[str, str] = {}
_spent: set[str] = set()   # модели, у которых кончились бесплатные токены: у GigaChat запас у каждой свой
_giga: dict[str, tuple[str, float]] = {}   # ключ → (пропуск, до какого времени годен)


@lru_cache(maxsize=1)
def _giga_tls() -> ssl.SSLContext:
    """Сертификат Сбера выдан Минцифры, и обычная Windows ему не верит. Корень лежит рядом и действует только
    для адресов GigaChat: ставить его в систему — значит доверять ему на всех сайтах, а проверку не выключаем."""
    return ssl.create_default_context(cafile=str(Path(__file__).parent / "brain/russian_trusted_root_ca.pem"))


def _giga_token(key: str) -> str:
    """Ключ GigaChat меняется на пропуск на полчаса; берём новый за минуту до конца."""
    token, until = _giga.get(key, ("", 0.0))
    if time.time() < until - 60:
        return token
    req = urllib.request.Request("https://ngw.devices.sberbank.ru:9443/api/v2/oauth", data=b"scope=GIGACHAT_API_PERS",
                                 headers={"Authorization": f"Basic {key}", "RqUID": str(uuid.uuid4()),
                                          "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20, context=_giga_tls()) as r:
        got = json.load(r)
    _giga[key] = (got["access_token"], got["expires_at"] / 1000)
    return got["access_token"]


def ready() -> list[dict]:
    """Поставщики, на которых лежит ключ."""
    return [p for p in FREE if providers.secret_get(p["id"])]


def _call(url: str, key: str, body: dict | None = None, timeout: float = 60) -> dict:
    tls = {}
    if url.startswith("https://api.giga.chat/"):
        key, tls = _giga_token(key), {"context": _giga_tls()}
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout, **tls) as r:
        return json.load(r)


def pick(p: dict, key: str) -> str:
    """Первая модель поставщика, подходящая под предпочтения; запоминается до перезапуска."""
    if p["id"] not in _model:
        names = [m["id"].removeprefix("models/") for m in _call(p["base"] + "/models", key, timeout=15)["data"]]
        names = [n for n in names if n not in _spent] or names
        _model[p["id"]] = next((n for want in p["prefer"] for n in names if want in n), names[0])
    return _model[p["id"]]


def chat(messages: list[dict], *, json_mode: bool = False, max_tokens: int = 700, only: str = "") -> str:
    """Ответ первой живой бесплатной модели (или только `only`). Нет ключей или все молчат — RuntimeError."""
    errors = []
    queue = [p for p in ready() if only in ("", p["id"])]
    for p in queue:
        key = providers.secret_get(p["id"])
        try:
            body = {"model": pick(p, key), "messages": messages, "max_tokens": max_tokens, "temperature": 0.5}
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            return _call(p["base"] + "/chat/completions", key, body)["choices"][0]["message"]["content"].strip()
        except Exception as e:  # лимит, снятая модель, сеть — к следующему поставщику
            model, code = _model.pop(p["id"], ""), getattr(e, "code", 0)
            if code == 402 and model and model not in _spent:   # у этой модели токены кончились, у соседней ещё есть
                _spent.add(model)
                queue.append(p)
            errors.append(f"{p['name']} не принял ключ" if code in (400, 401, 403) else f"{p['id']}: {type(e).__name__}")
            log.info("бесплатная модель %s не ответила: %s", p["id"], e)
    raise RuntimeError("; ".join(errors) or "нет ни одного ключа")


def transcribe(pcm16, rate: int = 16000, language: str = "ru") -> str:
    """Речь в текст бесплатным Whisper у Groq: на Windows нет faster-whisper (полгигабайта в exe)."""
    import io
    import wave

    key = providers.secret_get("groq")
    if not key:
        raise RuntimeError("нет ключа Groq: распознаёт речь только он")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm16.tobytes())
    edge = uuid.uuid4().hex
    parts = [f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
             for k, v in (("model", "whisper-large-v3-turbo"), ("language", language or "ru"), ("response_format", "json"))]
    parts.append(f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
                 f"Content-Type: audio/wav\r\n\r\n".encode() + buf.getvalue() + f"\r\n--{edge}--\r\n".encode())
    req = urllib.request.Request("https://api.groq.com/openai/v1/audio/transcriptions", data=b"".join(parts),
                                 headers={"Authorization": f"Bearer {key}",
                                          "Content-Type": f"multipart/form-data; boundary={edge}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r).get("text", "").strip()
