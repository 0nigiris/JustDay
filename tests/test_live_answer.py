"""Ответ ждали целиком, хотя модель пишет быстрее, чем человек читает (29 дек.): теперь текст идёт на
островок по словам, а пояснение перед инструментом («сейчас открою…») туда не попадает."""
from justday import brain, events


def _b():
    b = brain.Brain.__new__(brain.Brain)
    b.chat, b.persist, b.cancelled = False, True, False
    b._live, b._live_at, b._live_shown = "", 0.0, False
    return b


def _say(b, text):
    b._stream({"type": "content_block_start", "content_block": {"type": "text"}})
    for w in text.split(" "):
        b._live_at = 0.0  # без ожидания между словами
        b._stream({"type": "content_block_delta", "delta": {"type": "text_delta", "text": w + " "}})


def test_answer_reaches_island_word_by_word_but_narration_does_not(monkeypatch):
    got = []
    monkeypatch.setattr(events, "live", lambda kind, **d: got.append((kind, d.get("text", ""))))
    b = _b()
    _say(b, "Сейчас открою.")
    b._stream({"type": "content_block_start", "content_block": {"type": "tool_use"}})
    assert got == []                                  # короткое пояснение не показали
    _say(b, "Вот что нашлось: три письма от банка, одно от школы и счёт за свет, срок оплаты завтра.")
    assert got and got[0][0] == "live" and len(got) > 1    # пошло кусками, а не одним в конце
    assert got[-1][1].endswith("завтра.")
    b._stream({"type": "content_block_start", "content_block": {"type": "tool_use"}})
    assert got[-1][0] == "live_drop"                  # длинное, но всё-таки пояснение — убрали
