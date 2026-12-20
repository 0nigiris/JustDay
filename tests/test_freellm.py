"""Джарвис без Claude Code (Windows у друга) должен думать бесплатной моделью, а не двумя регулярками."""
from justday import desktop, freellm, offline


def test_free_model_answers_and_remembers(monkeypatch):
    """Ответ в ```json``` и с памятью: «а погромче» без прошлой реплики не понять."""
    seen = []

    def chat(messages, **_):
        seen.append(messages)
        return '```json\n{"action": "volume", "query": "+", "answer": "Громче."}\n```'

    monkeypatch.setattr(freellm, "ready", lambda: [{"id": "groq"}])
    monkeypatch.setattr(freellm, "chat", chat)
    monkeypatch.setattr(desktop, "list_apps", lambda: [])
    offline._history.clear()
    got = offline.decide("сделай громче")
    assert got["action"] == "volume" and got["query"] == "+" and got["cloud"]
    offline.decide("ещё")
    assert any(m["content"] == "сделай громче" for m in seen[1])


def test_free_model_can_close_and_search(monkeypatch):
    """«Закрой браузер» и «какая погода» у друга без Claude получали только слова: действий таких не было."""
    monkeypatch.setattr(freellm, "ready", lambda: [{"id": "groq"}])
    monkeypatch.setattr(desktop, "list_apps", lambda: [])
    for action in ("close", "search"):
        monkeypatch.setattr(freellm, "chat", lambda m, a=action, **_: f'{{"action": "{a}", "query": "x"}}')
        assert offline.decide("…")["action"] == action


def test_free_model_silent_falls_back(monkeypatch):
    """Все бесплатные молчат (лимит, сеть) — не падать, а уйти к местной модели и регуляркам."""
    def dead(*a, **k):
        raise RuntimeError("groq: HTTPError")

    monkeypatch.setattr(freellm, "ready", lambda: [{"id": "groq"}])
    monkeypatch.setattr(freellm, "chat", dead)
    monkeypatch.setattr(desktop, "list_apps", lambda: [])
    assert not offline.decide("открой блокнот").get("cloud")


def test_windows_vad_hears_end_of_phrase():
    """Без Silero VAD на Windows запись не кончалась бы никогда: тишина после речи должна быть тишиной."""
    import numpy as np

    from justday.audio import LoudnessVAD

    vad, rng = LoudnessVAD(), np.random.default_rng(0)
    room = lambda: (rng.normal(0, 30, 1280)).astype(np.int16)  # noqa: E731
    voice = lambda: (rng.normal(0, 3000, 1280)).astype(np.int16)  # noqa: E731
    for _ in range(20):
        vad.predict(room())
    assert vad.predict(voice()) == 1.0
    assert vad.predict(room()) == 0.0


def test_speech_goes_to_groq_whisper(monkeypatch):
    """Распознавание на Windows — бесплатный Whisper у Groq: в запросе должен быть сам звук и язык."""
    import io
    import json

    import numpy as np

    from justday import providers

    sent = {}

    def urlopen(req, timeout):
        sent["url"], sent["body"] = req.full_url, req.data
        return io.BytesIO(json.dumps({"text": "открой блокнот"}).encode())

    monkeypatch.setattr(providers, "secret_get", lambda name: "k" if name == "groq" else "")
    monkeypatch.setattr(freellm.urllib.request, "urlopen", urlopen)
    assert freellm.transcribe(np.zeros(16000, dtype=np.int16)) == "открой блокнот"
    assert sent["url"].endswith("/audio/transcriptions") and b"RIFF" in sent["body"] and b"\r\nru\r\n" in sent["body"]


class _Http:
    """Поддельные Сбер и Groq: помнит, кого и чем спрашивали."""

    def __init__(self, monkeypatch, spent=(), keys=("gigachat",)):
        import io
        import json
        import time
        import urllib.error

        self.asked = []

        def urlopen(req, timeout, context=None):
            url = req.full_url
            self.asked.append((url, req.get_header("Authorization"), context))
            if "oauth" in url:
                got = {"access_token": "пропуск", "expires_at": (time.time() + 1800) * 1000}
            elif url.endswith("/models"):
                got = {"data": [{"id": "Embeddings"}, {"id": "GigaChat-2"}, {"id": "GigaChat-2-Max"}]}
            else:
                model = json.loads(req.data)["model"]
                if model in spent:
                    raise urllib.error.HTTPError(url, 402, "Payment Required", {}, None)
                got = {"choices": [{"message": {"content": model}}]}
            return io.BytesIO(json.dumps(got).encode())

        for state in (freellm._model, freellm._giga, freellm._spent):
            state.clear()
        monkeypatch.setattr(freellm.providers, "secret_get", lambda name: "ключ" if name in keys else "")
        monkeypatch.setattr(freellm.urllib.request, "urlopen", urlopen)


def test_gigachat_works_where_the_rest_are_blocked(monkeypatch):
    """Друг в России: OpenRouter закрыт, платить нечем. Ключ меняется на пропуск один раз, а не на каждую просьбу."""
    http = _Http(monkeypatch)
    ask = [{"role": "user", "content": "привет"}]
    assert freellm.chat(ask) == freellm.chat(ask) == "GigaChat-2-Max"
    assert [a for u, a, _ in http.asked if "oauth" in u] == ["Basic ключ"]
    assert all(a == "Bearer пропуск" for u, a, _ in http.asked if "oauth" not in u)


def test_gigachat_certificate_is_trusted_only_there(monkeypatch):
    """Корень Минцифры нужен Сберу; верить ему на чужих сайтах нельзя, и выключать проверку тоже."""
    import ssl

    http = _Http(monkeypatch, keys=("gigachat", "groq"))
    freellm.chat([{"role": "user", "content": "привет"}], only="groq")
    freellm.chat([{"role": "user", "content": "привет"}], only="gigachat")
    for url, _, ctx in http.asked:
        ours = "giga.chat" in url or "sberbank.ru" in url
        assert (ctx is not None) == ours, url
        assert not ours or (ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname)


def test_spent_gigachat_model_gives_way_to_the_next(monkeypatch):
    """Бесплатный запас у каждой модели свой: кончился у Max — должна отвечать простая, а не тишина."""
    _Http(monkeypatch, spent=("GigaChat-2-Max",))
    assert freellm.chat([{"role": "user", "content": "привет"}]) == "GigaChat-2"
