"""Режим конференции (п. 37): на созвоне кнопка вызова отвечает на вопрос собеседника, а не слушает его."""
import asyncio
import collections

import numpy as np

from justday import audio
from justday.daemon import Daemon
from justday.hearing import HearingMixin


class Fake(HearingMixin):
    def __init__(self):
        self.cfg = {"audio": {"double_tap_seconds": 0}}
        self.state, self.said, self.turns, self.listened = "idle", [], [], False
        self._last_toggle, self._holding, self._listen_cancel = 0.0, False, None
        self._conf_mic = object()  # режим включён
        self._conf_buf = collections.deque([np.ones(audio.RATE * 3, dtype=np.int16)])
        self.stt = type("S", (), {"transcribe": lambda _s, pcm: "что такое оперативная память"})()

    def stop_speaking(self):
        pass

    def listen(self, followup=False, prefill=None):
        self.listened = True

    async def say(self, text):
        self.said.append(text)

    async def run_turn(self, text, source="voice"):
        self.turns.append((text, source))


def test_button_on_call_answers_the_call_not_his_mic():
    """Он на созвоне жмёт кнопку: Джарвис берёт вопрос из динамиков, микрофон не включается."""
    f = Fake()

    async def go():
        assert await f.toggle() == "conference"
        await f._conf_task

    asyncio.run(go())
    assert not f.listened
    [(text, source)] = f.turns
    assert source == "conference" and "оперативная память" in text


def test_answer_on_call_is_not_shown_on_shared_screen():
    """Экран показывают собеседникам: ответ и распознанное не должны всплыть на островке."""
    d = Daemon.__new__(Daemon)
    d._conf_mic, d._loop, sent = object(), None, []
    d.publish = lambda **m: sent.append(m)
    for kind in ("heard", "say", "draft", "tool"):
        d._on_event(kind, {"text": "секрет"})
    assert sent == []
