import pytest

from justday import localllm


def test_model_is_not_loaded_into_full_memory(monkeypatch):
    """Свободен был 1 ГБ, JustDay велел грузить модель на 5 ГБ, и компьютер завис до кнопки питания."""
    asked = []

    def urlopen(req, timeout=0):
        asked.append(req if isinstance(req, str) else req.full_url)
        raise OSError

    monkeypatch.setattr(localllm.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(localllm.sysload, "memory", lambda: {"total": 15730, "avail": 1011})
    with pytest.raises(localllm.NoMemory):
        localllm.chat("s", "u")
    assert not any(u.endswith("/api/chat") for u in asked)
    monkeypatch.setattr(localllm.sysload, "memory", lambda: {"total": 15730, "avail": 8000})
    with pytest.raises(OSError):
        localllm.chat("s", "u")
    assert asked[-1].endswith("/api/chat")
