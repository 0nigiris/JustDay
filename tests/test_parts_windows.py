import pytest

from justday import config, modules, winparts


def test_studio_refusal_reaches_the_card(monkeypatch, tmp_path):
    """Карточка «Студия» на Windows без NVIDIA писала «поставится в фоне», хотя отказ уже был в журнале."""
    monkeypatch.setattr(config, "WINDOWS", True)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(modules, "_win_parts", {})

    def refuse(say):
        raise RuntimeError("студии нужна видеокарта NVIDIA")

    monkeypatch.setitem(winparts.INSTALL, "studio", refuse)
    import threading

    done, seen = threading.Event(), []

    def changed():
        seen.append(dict(modules._win_parts["studio"]))
        if "error" in seen[-1]:
            done.set()

    assert modules.parts_in_background(["studio"], changed)["ok"]
    assert done.wait(5)
    assert seen == [{"running": True}, {"error": "студии нужна видеокарта NVIDIA"}]
    assert modules.parts_state()["studio"] == seen[-1]


def test_config_is_never_half_written(monkeypatch, tmp_path):
    """Настройка писалась поверх файла: читавший в этот миг видел пустой конфиг. Ссылка в dotfiles остаётся ссылкой."""
    real, link = tmp_path / "real.toml", tmp_path / "config.toml"
    real.write_text("[user]\nname = \"a\"\n", encoding="utf-8")
    real.chmod(0o640)
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("ссылки недоступны")
    monkeypatch.setattr(config, "CONFIG_FILE", link)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    inode = real.stat().st_ino
    config.set_value("user", "name", "b")
    assert link.is_symlink() and 'name = "b"' in real.read_text(encoding="utf-8")
    assert real.stat().st_ino != inode  # подменён целиком, а не переписан
    if not config.WINDOWS:
        assert real.stat().st_mode & 0o777 == 0o640


def test_studio_not_offered_without_nvidia(monkeypatch):
    """Знакомство на Windows без NVIDIA предлагало «Студию на видеокарте» — 25 ГБ, которые всё равно не встанут."""
    from justday import parts

    monkeypatch.setattr(config, "WINDOWS", True)
    monkeypatch.setattr(modules, "_win_parts", {})
    monkeypatch.setattr(parts, "have", lambda n: False)
    monkeypatch.setattr(parts, "gpu", lambda: False)
    assert modules.parts_state()["studio"] == {"nogpu": True}
    monkeypatch.setattr(parts, "gpu", lambda: True)
    assert modules.parts_state()["studio"] == {"done": False}
