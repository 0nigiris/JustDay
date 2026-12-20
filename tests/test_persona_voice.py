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


def test_cat_does_not_go_on_talking_like_a_butler(monkeypatch):
    """Сменил Джарвиса на кошечку, спросил сводку дня — а ответил дворецкий: старый разговор перевесил инструкцию."""
    import asyncio
    import copy

    from justday import brain, briefing, config, persona

    async def nop(*a, **k):
        return None

    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["persona"]["character"] = "neko"
    b = brain.Brain(cfg, nop, nop, nop)
    monkeypatch.setattr(b, "reconnect", nop)
    asyncio.run(b.new_character())
    asyncio.run(b.new_character())
    first = b._with_notes("что сегодня?")
    assert first.count(brain.CHANGED) == 1 and "ня" in first and first.endswith("что сегодня?")
    later = b._with_notes("а завтра?")
    assert brain.CHANGED not in later and "Нэко" in later
    monkeypatch.setattr(briefing, "lang", lambda: "ru")
    assert briefing._hello(cfg) in persona.canned(cfg, "greet")
    cfg["persona"]["character"] = "jarvis"
    assert b._with_notes("что сегодня?") == "что сегодня?"
