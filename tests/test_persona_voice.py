"""Режимы «по приколу» (нэко, барыга…) включались только мышью в настройках, голосом — никак (14 дек.)."""
from justday import persona


def test_character_switches_by_voice():
    assert persona.asked("Стань нэко") == "neko"
    assert persona.asked("включи режим барыги") == "baryga"
    assert persona.asked("будь пиратом") == "pirate"
    assert persona.asked("верни Джарвиса") == "jarvis"
    assert persona.asked("режим друга") == "friend"


def test_everyday_phrases_do_not_change_character():
    for text in ("будь другом, открой браузер", "включи режим конференции", "верни громкость",
                 "стань на паузу", "режим не беспокоить"):
        assert persona.asked(text) is None, text
