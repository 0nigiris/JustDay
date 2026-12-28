"""Меню просит каталог при каждом открытии, и сетка пересобиралась (160 значков в главном потоке) даже когда ничего не
изменилось — курсор ждал её. Остров теперь сравнивает каталог текстом и пересобирает только при отличии; это работает,
лишь пока демон отдаёт два подряд одинаковых каталога (без меток времени и случайного порядка)."""
import json

from justday import launcher


def test_two_catalogs_in_a_row_are_identical_so_the_grid_is_not_rebuilt(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(launcher, "favourites", lambda: ["app:a.desktop"])
    monkeypatch.setattr(launcher, "recents", lambda: ["app:b.desktop", "app:a.desktop"])
    first = json.dumps(launcher.catalog(), sort_keys=False)
    second = json.dumps(launcher.catalog(), sort_keys=False)
    assert first == second


def test_first_favourite_does_not_hide_recent_apps(monkeypatch) -> None:
    """Первое закреплённое вытесняло из «Избранного» все недавние, и он закрепил половину программ."""
    apps = [{"id": f"{x}.desktop", "name": x, "icon": "", "categories": ""} for x in "abc"]
    monkeypatch.setattr(launcher.desktop, "list_apps", lambda: apps)
    monkeypatch.setattr(launcher.desktop, "list_games", lambda: [])
    monkeypatch.setattr(launcher, "favourites", lambda: ["app:a.desktop"])
    monkeypatch.setattr(launcher, "recents", lambda: ["app:b.desktop", "app:a.desktop", "app:c.desktop"])
    assert launcher.catalog()["pinned"] == ["app:a.desktop", "app:b.desktop", "app:c.desktop"]
