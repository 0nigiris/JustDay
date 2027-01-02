"""Распорядок дня: он предупредил, что непредсказуем, — план должен гнуться, а не рваться."""
import datetime as dt

from justday import day

PLAN = """
[сб]
30|life|Подъём и завтрак
60|jp|Японский
60|draw|Рисование
!12:00-13:00|sport|Кикбоксинг
60|money|Ролики
120|proj|Проекты
=16:00|sleep|Сон
"""


def _ts(s: str) -> float:
    return dt.datetime.fromisoformat(s).timestamp()


def _setup(tmp_path, monkeypatch):
    f = tmp_path / "распорядок.txt"
    f.write_text(PLAN, encoding="utf-8")
    monkeypatch.setattr(day, "FILE", f)
    return tmp_path / "day.json"


def test_mum_asked_for_an_errand_and_the_day_shifted_not_broke(tmp_path, monkeypatch):
    """Мама попросила сходить в магазин: дела после вставки уехали, тренировка осталась на месте,
    а то, что до отбоя уже не влезло, выпало по важности (проекты раньше японского) — и это видно."""
    st = _setup(tmp_path, monkeypatch)
    day.act("woke", now=_ts("2027-01-09 09:00"), path=st)
    day.act("done", now=_ts("2027-01-09 09:30"), path=st)
    got = day.act("add", "магазин", 60, now=_ts("2027-01-09 09:30"), path=st)
    rows = [got["now"], *got["next"]]
    assert [r["what"] for r in rows][:3] == ["Японский", "Кикбоксинг", "Рисование"]  # не влезло до тренировки — после неё
    assert rows[0]["at"] == "10:30"                     # сдвинулось на час, а не сорвалось
    kb = next(r for r in rows if r["what"] == "Кикбоксинг")
    assert (kb["at"], kb["end"]) == ("12:00", "13:00")  # твёрдое время не двигается
    assert "Проекты" in got["dropped"]
    assert "Японский" not in got["dropped"]


def test_done_gives_xp_to_the_skill(tmp_path, monkeypatch):
    """Прокачка: сделанное дело идёт в опыт навыка, а общий уровень растёт от навыков."""
    st = _setup(tmp_path, monkeypatch)
    day.act("woke", now=_ts("2027-01-09 09:00"), path=st)
    day.act("done", "японский", now=_ts("2027-01-09 10:00"), path=st)
    jp = next(s for s in day.act("hero", path=st)["skills"] if s["skill"] == "Японский")
    assert jp["hours"] == 1.0
    assert day.level(5 * 60)[0] == 2


def test_looking_at_the_plan_at_night_does_not_start_his_day(tmp_path, monkeypatch):
    """Джарвис заглянул в план в 6 утра, пока он спал: день не должен начаться с 6 утра."""
    st = _setup(tmp_path, monkeypatch)
    day.act(now=_ts("2027-01-09 06:00"), path=st)
    assert not day.load(st)["wake"]
    assert day.tick(now=_ts("2027-01-09 06:01"), path=st) == []


def test_skipped_training_frees_its_time(tmp_path, monkeypatch):
    """Каникулы, в зал не пошёл: японский стоял в очереди до конца тренировки, которой нет."""
    st = _setup(tmp_path, monkeypatch)
    day.act("woke", now=_ts("2027-01-09 11:00"), path=st)
    got = day.act("skip", "кикбоксинг", now=_ts("2027-01-09 11:00"), path=st)
    assert [r["at"] for r in [got["now"], *got["next"]]][:3] == ["11:00", "11:30", "12:30"]


def test_every_skill_in_plan_says_what_to_do():
    """«Немецкий, 45 минут» ничего не говорил: что открыть и что делать, было непонятно. У каждого
    навыка есть шаги, а ссылки в подсказках — настоящие адреса."""
    for kind, name in [("jp", "Японский: азбука"), ("de", "Немецкий"), ("en", "Английский: говорить вслух"),
                       ("draw", "Рисование"), ("sport", "Силовая: верх"), ("money", "Нейросетевые ролики"),
                       ("read", "Чтение"), ("proj", "Дело дня")]:
        g = day.guide(name, kind)
        assert g and g["steps"], name
        assert all(link["u"].startswith("https://") and link["t"] for link in g.get("links", [])), name
    assert day.guide("Обед", "life") is None


def test_his_own_guides_win(tmp_path, monkeypatch):
    """Своя подсказка в ~/.config/justday/подсказки.toml должна перебивать нашу, иначе её не поправить."""
    mine = tmp_path / "подсказки.toml"
    mine.write_text('[[guide]]\nmatch = ["Немецкий"]\nwhat = "моё"\nsteps = ["шаг"]\n', encoding="utf-8")
    monkeypatch.setattr(day, "MY_GUIDES", mine)
    assert day.guide("Немецкий", "de")["what"] == "моё"
