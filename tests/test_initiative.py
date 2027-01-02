import datetime as dt

from justday import initiative


def test_initiative_silent_by_default_and_at_night():
    """Шкала на нуле молчит, ночью тоже; раз в три часа — не через час."""
    day = dt.datetime(2026, 11, 12, 14, 0)
    assert not initiative.due(0, 10_000, day)
    assert not initiative.due(3, 10_000, dt.datetime(2026, 11, 12, 2, 0))
    assert not initiative.due(1, 60, day)
    assert initiative.due(1, 181, day)
    assert initiative.due(3, 21, day)


def test_same_finding_not_repeated_within_a_day(monkeypatch):
    """Инициатива три дня болтала «Добрый день! 😊» — теперь говорит про компьютер, и одно и то же
    не чаще раза в сутки; когда всё в порядке — молчит."""
    state = {}
    monkeypatch.setattr(initiative.events, "load_state", lambda: dict(state))
    monkeypatch.setattr(initiative.events, "save_state", lambda **kw: state.update(kw))
    monkeypatch.setattr(initiative, "findings", lambda: [("trash", "В корзине 5 ГБ. Очистить её?")])
    assert "корзине" in initiative.remark(now=1000)
    assert initiative.remark(now=2000) == ""
    assert "корзине" in initiative.remark(now=1000 + initiative.REPEAT)
    monkeypatch.setattr(initiative, "findings", lambda: [])
    assert initiative.remark(now=10**9) == ""
