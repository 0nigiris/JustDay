"""Разговор со своей локальной нейросетью не должен покидать её: ни в облако, ни в чужие сессии (29 дек.)."""
import asyncio
import json
import stat

from justday import brain, events, ladder, providers


def _cfg(provider):
    return {"brain": {"provider": provider, "model": "my-ai", "base_url": "", "context_tokens": 8192}}


def test_cloud_brain_does_not_continue_the_local_conversation():
    """Вернувшись на Claude, мозг продолжал ту же сессию — вся переписка с локальной уезжала в Anthropic."""
    b = brain.Brain.__new__(brain.Brain)
    b.cfg = _cfg("ollama")
    local = b._skey
    b.cfg = _cfg("claude")
    assert local != b._skey


def test_local_history_lives_in_a_closed_folder(monkeypatch, tmp_path):
    """История локальной лежала в ~/.claude/projects, где её видит любая сессия Claude Code."""
    monkeypatch.setattr(providers.config, "PRIVATE_DIR", tmp_path / "private")
    env = providers.env(_cfg("ollama"))
    d = tmp_path / "private"
    assert env["CLAUDE_CONFIG_DIR"].startswith(str(d)) and env["DISABLE_TELEMETRY"] == "1"
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert "CLAUDE_CONFIG_DIR" not in providers.env(_cfg("claude"))


def test_journal_keeps_no_words_while_local(monkeypatch, tmp_path):
    """Журнал событий читают облачный мозг и сводки: сказанное своей модели уходило бы через него."""
    monkeypatch.setattr(events.config, "EVENTS_FILE", tmp_path / "e.jsonl")
    monkeypatch.setattr(events.config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(events, "private", True)
    seen = []
    monkeypatch.setattr(events, "_listeners", [lambda k, d: seen.append(d)])
    events.emit("heard", text="секрет", model="my-ai")
    row = json.loads((tmp_path / "e.jsonl").read_text())
    assert "секрет" not in json.dumps(row, ensure_ascii=False) and row["model"] == "my-ai"
    assert seen[0]["text"] == "секрет"          # на экране слова видны


def test_limit_on_local_never_falls_to_the_cloud():
    """Ошибка локальной, похожая на лимит, отправила бы тот же запрос запасному облачному поставщику."""
    lad = type("L", (ladder.LadderMixin,), {})()
    lad.cfg = _cfg("ollama")
    assert asyncio.run(lad._fall_back("rate limit exceeded 429")) is False
