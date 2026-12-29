"""«Настроить приложение» в доке: своя копия ярлыка поверх системной."""
from justday import desktop


def _setup(monkeypatch, tmp_path):
    sysdir = tmp_path / "usr/share/applications"
    sysdir.mkdir(parents=True)
    (sysdir / "foo.desktop").write_text("[Desktop Entry]\nName=Foo\nName[ru]=Фу\nIcon=foo\nExec=foo %U\nType=Application\n"
                                        "\n[Desktop Action new]\nName=New\nExec=foo --new\n", encoding="utf-8")
    monkeypatch.setattr(desktop, "HOME", tmp_path / "home")
    monkeypatch.setattr(desktop, "_app_dirs", lambda: [tmp_path / "home/.local/share/applications", sysdir])
    return sysdir


def test_new_name_wins_over_russian_and_reset_brings_it_back(monkeypatch, tmp_path):
    """Переименовал программу — а в русской системе осталось старое имя: Name[ru] перебивал новое Name.
    «Вернуть как было» должно вернуть системный ярлык и убрать автозапуск, который поставили мы."""
    sysdir = _setup(monkeypatch, tmp_path)
    assert desktop.set_app_config("foo.desktop", "Бар", "", "foo --flag %U", True)["ok"]
    got = desktop.app_config("foo.desktop")
    assert (got["name"], got["exec"], got["icon"], got["autostart"], got["edited"]) == ("Бар", "foo --flag %U", "foo", True, True)
    mine = (tmp_path / "home/.local/share/applications/foo.desktop").read_text(encoding="utf-8")
    assert "Name[ru]" not in mine and "[Desktop Action new]" in mine
    assert desktop.reset_app_config("foo.desktop")["ok"]
    got = desktop.app_config("foo.desktop")
    assert (got["name"], got["autostart"]) == ("Foo", False)
    assert (sysdir / "foo.desktop").is_file()


def test_his_own_shortcut_is_never_deleted_by_reset(monkeypatch, tmp_path):
    """Его собственный ярлык в ~/.local/share/applications правится, но «вернуть как было» его не удаляет."""
    _setup(monkeypatch, tmp_path)
    own = tmp_path / "home/.local/share/applications"
    own.mkdir(parents=True)
    (own / "mine.desktop").write_text("[Desktop Entry]\nName=Mine\nExec=mine\n", encoding="utf-8")
    assert desktop.set_app_config("mine.desktop", "Моё", "", "mine -x", False)["ok"]
    assert not desktop.reset_app_config("mine.desktop")["ok"]
    assert (own / "mine.desktop").is_file()
    assert not desktop.set_app_config("../etc.desktop", "x", "", "x", False)["ok"]
