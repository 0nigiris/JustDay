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


def test_own_folder_gathers_scattered_apps_at_the_top(monkeypatch, tmp_path) -> None:
    """Anycraft, Effectcraft и Filmcraft лежали в разных разделах меню, и он не мог их найти."""
    apps = [{"id": "any.desktop", "name": "Anycraft", "icon": "", "categories": "Graphics;"},
            {"id": "film.desktop", "name": "Filmcraft", "icon": "", "categories": "AudioVideo;"},
            {"id": "x.desktop", "name": "Другое", "icon": "", "categories": ""}]
    monkeypatch.setattr(launcher.desktop, "list_apps", lambda: apps)
    monkeypatch.setattr(launcher.desktop, "list_games", lambda: [])
    monkeypatch.setattr(launcher, "favourites", lambda: [])
    monkeypatch.setattr(launcher, "recents", lambda: [])
    monkeypatch.setattr(launcher, "FOLDERS_FILE", tmp_path / "folders.json")
    monkeypatch.setattr(launcher.config, "STATE_DIR", tmp_path)
    launcher.folder("Artcraft", "app", "any.desktop")
    launcher.folder("Artcraft", "app", "film.desktop")

    got = launcher.catalog()
    assert [g["id"] for g in got["groups"]][:3] == ["fav", "my:Artcraft", "all"]
    inside = [a["name"] for a in got["apps"] if "Artcraft" in a.get("folders", [])]
    assert inside == ["Anycraft", "Filmcraft"]

    # Вынул последнюю — каталог исчез, пустой папки в ленте нет.
    launcher.folder("Artcraft", "app", "any.desktop")
    launcher.folder("Artcraft", "app", "film.desktop")
    assert not any(g["id"].startswith("my:") for g in launcher.catalog()["groups"])
