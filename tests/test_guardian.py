"""Игра в фокусе часами, а Джарвис молчит или, наоборот, твердит раз в минуту."""
import asyncio
import time

from justday import guardian

CFG = {"watch": {"apps": ["roblox"], "after_minutes": 10}, "user": {"address_as": "сэр"}}
GAME = [{"app": "RobloxPlayer", "title": "Roblox", "active": True, "minimized": False}]


def run(windows, now, path, said):
    async def deliver(t):
        said.append(t)
    return asyncio.run(guardian.tick(windows, deliver, CFG, now, path))


def test_speaks_once_a_day_after_the_wait(tmp_path):
    p, said, t0 = tmp_path / "g.json", [], time.time()
    run(GAME, t0, p, said)
    run(GAME, t0 + 300, p, said)
    assert said == []                      # пять минут — ещё рано
    run(GAME, t0 + 700, p, said)
    run(GAME, t0 + 800, p, said)
    assert len(said) == 1 and said[0].startswith("Сэр, ")


def test_leaving_the_game_resets_the_wait(tmp_path):
    p, said, t0 = tmp_path / "g.json", [], time.time()
    run(GAME, t0, p, said)
    run([], t0 + 500, p, said)             # свернул игру
    run(GAME, t0 + 700, p, said)           # вернулся: отсчёт заново
    assert said == []


def test_done_keeps_him_quiet_for_the_day(tmp_path):
    """Фото принято, а через минуту Джарвис снова спрашивает про домашку."""
    p, said, t0 = tmp_path / "g.json", [], time.time()
    guardian.done(CFG, t0, p)
    run(GAME, t0 + 1, p, said)
    run(GAME, t0 + 900, p, said)
    assert said == []


def test_game_in_work_hours_closes_at_once_and_says_why(tmp_path):
    """Он попросил: игра в рабочее время — закрыть и сказать, а не спрашивать через десять минут."""
    import asyncio
    import datetime as dt

    from justday import guardian

    said, closed = [], []

    async def deliver(t):
        said.append(t)

    async def close(wid):
        closed.append(wid)

    cfg = {"watch": {"apps": ["roblox"], "close_during": ["Работа"]},
           "focus": {"schedule": [{"name": "Работа", "from": "09:00", "to": "18:00"}]}}
    win = [{"id": "w1", "app": "sober", "title": "Roblox", "active": True}]
    noon = dt.datetime(2026, 12, 28, 12, 0).timestamp()
    asyncio.run(guardian.tick(win, deliver, cfg, now=noon, path=tmp_path / "g.json", close=close))
    assert closed == ["w1"] and "до 18:00" in said[0]

    said.clear()
    closed.clear()
    evening = dt.datetime(2026, 12, 28, 20, 0).timestamp()
    asyncio.run(guardian.tick(win, deliver, cfg, now=evening, path=tmp_path / "g.json", close=close))
    assert closed == [] and said == []
