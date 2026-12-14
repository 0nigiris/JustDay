"""Характеры «по приколу»: кошечка, барыга и прочие — и мат, который не матерился."""
from __future__ import annotations

from justday import chitchat, config, persona


def _cfg(tmp_path, monkeypatch, text: str = ""):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_FILE", path)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(persona, "USER_DIR", tmp_path / "characters")


def test_swearing_on_max_asks_for_real_words_not_euphemisms():
    """На максимуме мата он всё равно говорил «блин»: модель надо прямо просить о настоящих словах."""
    text = persona.character({"user": {"language": "ru"},
                              "persona": {"character": "friend", "swearing": True, "swearing_level": 100}})
    assert "блять" in text and "эвфемизм" in text
    clean = persona.character({"user": {"language": "ru"}, "persona": {"character": "friend", "swearing": False}})
    assert "блять" not in clean


def test_neko_turns_the_island_pink_and_jarvis_gives_it_back(tmp_path, monkeypatch):
    """Кошечка красит островок и сажает кота; вернувшись к дворецкому, он ждёт свой островок обратно."""
    _cfg(tmp_path, monkeypatch, '[island]\naccent_custom = "#0060df"\nbuddy = false\nmascot = ""\n')
    persona.pick("neko")
    c = config.load()
    assert (c["persona"]["character"], c["island"]["accent_custom"], c["island"]["mascot"]) == ("neko", "#ff6fae", "cat")
    assert c["user"]["address_as"] == "сэмпай"
    persona.pick("baryga")   # из одного наряженного в другой — свой вид не перезаписывается чужим
    assert config.load()["persona"]["swearing"] is True
    persona.pick("jarvis")
    c = config.load()
    assert (c["island"]["accent_custom"], c["island"]["mascot"], c["island"]["buddy"]) == ("#0060df", "", False)
    assert c["user"]["address_as"] == "сэр"


def test_own_character_is_just_two_files(tmp_path, monkeypatch):
    """Свой характер — папка с .md и .toml, без строчки кода."""
    _cfg(tmp_path, monkeypatch)
    (tmp_path / "characters").mkdir()
    (tmp_path / "characters" / "kapri.md").write_text("Ты — Капри.", encoding="utf-8")
    (tmp_path / "characters" / "kapri.toml").write_text('title = "Капри"\n[canned]\ngreet = ["Йоу."]\n', encoding="utf-8")
    assert "kapri" in persona.presets()
    assert persona.character({"user": {"language": "ru"}, "persona": {"character": "kapri"}}).startswith("Ты — Капри.")
    assert chitchat.reply("greet", "привет", {"persona": {"character": "kapri"}}) == "Йоу."
