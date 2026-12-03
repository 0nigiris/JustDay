"""«Я ушёл» и `justday session list` падали с AttributeError: 30 сент. session.py переписали под кнопки
питания и потеряли функции, которые демон и CLI продолжали звать (3 дек., нашлось в ВМ с Windows)."""
from justday import config, desktop, session


def test_away_and_back_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(session, "FILE", tmp_path / "session.json")
    monkeypatch.setattr(config, "load", lambda: {"session": {"keep": ["kitty"]}})
    open_now = [{"app": "firefox", "title": "x"}, {"app": "kitty", "title": "y"}, {"app": "JustDay", "title": "остров"}]
    closed, launched = [], []
    monkeypatch.setattr(desktop, "find_apps", lambda q, n: [{"id": q + ".desktop", "name": q.title()}])

    def windows(action="list", query="", wid=""):
        if action == "close":
            closed.append(query)
            open_now[:] = [w for w in open_now if w["app"] != query]
            return [{}]
        return list(open_now)
    monkeypatch.setattr(desktop, "windows", windows)
    monkeypatch.setattr(desktop, "launch_app_id", lambda i: launched.append(i))
    monkeypatch.setattr(session.time, "sleep", lambda s: None)

    assert session.saved() == {}
    got = session.close()
    assert closed == ["firefox"]          # kitty держит настройка, а островок нельзя закрывать никогда
    assert got["closed"] == ["Firefox"]
    assert [a["app"] for a in session.saved()["apps"]] == ["firefox", "kitty"]
    assert session.restore()["started"] == ["Firefox"]
    assert launched == ["firefox.desktop"]
