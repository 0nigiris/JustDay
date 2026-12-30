"""Одно нажатие кнопки Джарвиса обрывалось на первой паузе, и он уходил отвечать на полфразы.
Теперь по нажатию слушает до второго нажатия, а по слову «Джарвис» — как прежде, до паузы."""
import asyncio
import typing

from justday import hearing
from justday.hearing import HearingMixin


class Rec:
    made: typing.ClassVar[list] = []

    def __init__(self, mic, silence_s, *a):
        self.silence_s, self.max_s, self.speculated = silence_s, 90, None
        Rec.made.append(self)

    async def record(self, *a):
        return None


class Fake(HearingMixin):
    def __init__(self, activation):
        self._activation, self._wake_strict_until = activation, 0
        self.brain = type("B", (), {"busy": False})()
        self.mic = type("M", (), {"start": lambda s: None, "subscribe": lambda s, f: None, "unsubscribe": lambda s, f: None})()
        self.recorder = Rec(None, 1.5)
        self.cfg = {"audio": {"followup_seconds": 6}}

    def publish(self, **k):
        pass

    async def earcon(self, *a):
        pass


def test_button_tap_waits_for_second_tap_but_wake_word_stops_on_pause(monkeypatch) -> None:
    monkeypatch.setattr(hearing.audio, "UtteranceRecorder", Rec)
    Rec.made = []
    asyncio.run(Fake("button")._listen_body(False))
    assert Rec.made[-1].silence_s >= 90
    Rec.made = []
    asyncio.run(Fake("wake")._listen_body(False))
    assert len(Rec.made) == 1  # только свой обычный recorder: пауза в 1,5 с по-прежнему конец фразы


def test_button_works_again_while_jarvis_is_still_answering(monkeypatch) -> None:
    """После ответа нажатие на кнопку молча ничего не делало: прослушивание ждало, пока Джарвис
    договорит, и он говорил длинную фразу в пустоту. Помогало только двойное нажатие-отмена."""
    import numpy as np

    class Heard(Rec):
        async def record(self, *a):
            return np.ones(hearing.audio.RATE, dtype=np.int16)

    monkeypatch.setattr(hearing.audio, "UtteranceRecorder", Heard)
    monkeypatch.setattr(hearing.fastpath, "unfinished", lambda t: False)

    async def go():
        f = Fake("button")
        f.cfg = {"audio": {"followup_seconds": 6}, "voiceprint": {"mode": "off"}}
        f._cancel_gen, f._names = 0, []
        f.stt = type("S", (), {"transcribe": lambda s, pcm: "длинная просьба"})()
        answering = asyncio.Event()

        async def handle_utterance(text):
            answering.set()
            await asyncio.sleep(30)  # Джарвис думает и говорит
        f.handle_utterance = handle_utterance
        f.mic_on = lambda: True
        f._listen_task = None
        assert f.listen()
        await asyncio.wait_for(answering.wait(), 5)
        await asyncio.sleep(0)
        assert f.listen(), "кнопка снова должна слушать, пока он ещё отвечает"

    asyncio.run(go())
