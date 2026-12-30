"""История разговоров: найти длинную задачу, не показав чужих писем и паролей."""
from __future__ import annotations

from justday import events, history


def _ev(kind, ts, **kw):
    return {"kind": kind, "ts": f"2026-10-03T10:{ts}:00", **kw}


def test_the_long_task_he_said_can_be_found_but_mail_read_aloud_and_passwords_cannot(monkeypatch) -> None:
    """«Наговорил длинную задачу и не нашёл её нигде». Находится по слову; письмо и пароль — нет."""
    log = [
        _ev("heard", "01", text="сделай очередь задач в окне оболочки"),
        _ev("say", "02", text="Сделаю очередь."),
        _ev("heard", "03", text="что в почте?"),
        _ev("tool", "04", name="Bash", desc="justday mail inbox", input="{}"),
        _ev("say", "05", text="Письмо от банка: ваш код 4411."),
        _ev("heard", "06", text="мой пароль sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789"),
    ]
    monkeypatch.setattr(events, "read", lambda day="": log)
    got = history.items()
    texts = [g["text"] for g in got]
    assert texts[0] == "что в почте?" and "Письмо от банка" not in " ".join(texts)
    assert not any("sk-ant" in t for t in texts)
    assert [g["text"] for g in history.items("очередь ОКНЕ")] == ["сделай очередь задач в окне оболочки"]


def test_what_he_wrote_from_the_phone_is_known_at_home_and_back(monkeypatch) -> None:
    """«Один Джарвис везде»: голос и Telegram были двумя разговорами — написал с телефона, а дома
    Джарвис не знал, о чём речь. Свежий хвост другого места подкладывается к ходу, один раз."""
    import datetime as dt
    import time

    from justday import chats

    now = dt.datetime.now().replace(microsecond=0)
    log = [
        {"kind": "heard", "ts": now.isoformat(), "text": "купи хлеб вечером"},
        {"kind": "say", "ts": now.isoformat(), "text": "Запомню и напомню вечером."},
        {"kind": "heard", "ts": now.isoformat(), "text": "это из телеграма", "source": "telegram"},
    ]
    monkeypatch.setattr(events, "read", lambda day="": log)
    cid = chats.create(title="Telegram")
    events.save_state(chat_telegram=cid)
    chats.append(cid, "user", "напомни дома про отчёт")
    monkeypatch.setattr(history, "_seen", {})

    home = history.elsewhere("voice")
    assert "напомни дома про отчёт" in home
    assert history.elsewhere("voice") == ""          # уже подложено — второй раз не платим

    phone = history.elsewhere("telegram")
    assert "купи хлеб вечером" in phone and "напомню вечером" in phone
    assert "это из телеграма" not in phone           # своё место себе не пересказываем
    old = time.time() - 5 * 3600
    monkeypatch.setattr(history, "_seen", {})
    monkeypatch.setattr(chats, "messages", lambda c: [{"role": "user", "text": "давнее", "ts": old}])
    assert history.elsewhere("voice") == ""          # вчерашнее не тащим
