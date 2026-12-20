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
    _cfg(tmp_path, monkeypatch, '[island]\naccent_custom = "#0060df"\norb_style = "dots"\nmascot = ""\n')
    persona.pick("neko")
    c = config.load()
    assert (c["persona"]["character"], c["island"]["accent_custom"], c["island"]["mascot"]) == ("neko", "#ff6fae", "cat")
    assert c["island"]["orb_style"] == "mascot"
    assert c["user"]["address_as"] == "сэмпай"
    persona.pick("baryga")   # из одного наряженного в другой — свой вид не перезаписывается чужим
    assert config.load()["persona"]["swearing"] is True
    persona.pick("jarvis")
    c = config.load()
    assert (c["island"]["accent_custom"], c["island"]["mascot"], c["island"]["orb_style"]) == ("#0060df", "", "dots")
    assert c["user"]["address_as"] == "сэр"


def test_neko_does_not_speak_in_a_male_voice_and_his_own_comes_back(tmp_path, monkeypatch):
    """«Ня, не смущай меня» говорил мужской голос Силеро. А вернувшись к другу, он ждёт тот голос, что выбрал сам."""
    _cfg(tmp_path, monkeypatch, '[tts]\nspeaker = "xenia"\n')
    persona.pick("neko")
    got = config.load()["tts"]
    assert got["speaker"] == "baya" and got["pitch"] > 1
    persona.pick("robot")
    got = config.load()["tts"]
    assert (got["speaker"], got["pitch"], got["effect"]) == ("eugene", 1.0, "robot")
    persona.pick("friend")
    got = config.load()["tts"]
    assert (got["speaker"], got["pitch"], got["pace"], got["effect"]) == ("xenia", 1.0, 1.0, "")


def test_pitch_changes_the_voice_and_not_the_length():
    """Голос выше — это не «ускоренная плёнка»: фраза должна звучать столько же."""
    import numpy as np

    from justday.tts import in_character

    rate = 48000
    tone = (8000 * np.sin(2 * np.pi * 200 * np.arange(rate * 2) / rate)).astype(np.int16)
    out = in_character(tone, rate, 1.0, 1.25)
    peak = np.argmax(np.abs(np.fft.rfft(out))) * rate / out.size
    assert abs(peak - 250) < 5
    assert abs(out.size / tone.size - 1) < 0.1


def test_own_character_is_just_two_files(tmp_path, monkeypatch):
    """Свой характер — папка с .md и .toml, без строчки кода."""
    _cfg(tmp_path, monkeypatch)
    (tmp_path / "characters").mkdir()
    (tmp_path / "characters" / "kapri.md").write_text("Ты — Капри.", encoding="utf-8")
    (tmp_path / "characters" / "kapri.toml").write_text('title = "Капри"\n[canned]\ngreet = ["Йоу."]\n', encoding="utf-8")
    assert "kapri" in persona.presets()
    assert persona.character({"user": {"language": "ru"}, "persona": {"character": "kapri"}}).startswith("Ты — Капри.")
    assert chitchat.reply("greet", "привет", {"persona": {"character": "kapri"}}) == "Йоу."


def test_own_mascot_is_a_folder_with_pictures(tmp_path):
    """Свой маскот (Капри вместо кота) — папка с картинками, без единой строчки кода.

    Кадр на состояние, которого нет на диске, не должен появиться: островок показал бы пустое место
    вместо зверя. Без кадров скин остаётся нарисованным кодом, как кот.
    """
    from justday import mascot

    skin = tmp_path / "capri"
    skin.mkdir()
    (skin / "idle.webp").write_bytes(b"x")
    (skin / "talk.gif").write_bytes(b"x")
    (skin / "skin.toml").write_text(
        'name = "Капри"\nimage = "idle.webp"\n[frames]\ntalking = "talk.gif"\nthinking = "нет.gif"\nwhatever = "talk.gif"\n'
    )
    got = mascot.read(skin)
    assert set(got["frames"]) == {"idle", "talking"}
    assert got["frames"]["talking"].endswith("talk.gif")
    assert mascot.read(mascot.DIRS[1] / "cat")["frames"] == {}
