"""Джарвис дозванивается по его правилам: приложение → через 5 минут приложение → сотовый."""

import threading
import time

from justday import ring


def _phone(answer_with=None, after=0.05):
    """Телефон: опрашивает и, если велено, отвечает на звонок."""
    stop = threading.Event()

    def run():
        while not stop.is_set():
            got = ring.poll()["ring"]
            if got and answer_with:
                time.sleep(after)
                ring.reply(got["id"], answer_with)
            time.sleep(0.02)

    threading.Thread(target=run, daemon=True).start()
    return stop


def _call(must=False):
    calls = []
    got = ring.call_him("тест", must, ring_s=0.3, retry_s=0.05,
                        cellular=lambda t: calls.append(t) or {"ok": True, "answered": True})
    return got, calls


def test_answered_in_app_no_cellular_charge():
    """Ответил в приложении — сотовый (платный) не звонит."""
    stop = _phone("answered")
    got, calls = _call()
    stop.set()
    assert got["how"] == "app" and not calls


def test_missed_twice_then_cellular():
    """Не ответил дважды — только тогда сотовый, его порядок 31.12."""
    stop = _phone()
    got, calls = _call()
    stop.set()
    assert got["how"] == "cellular" and calls == ["тест"]
    assert got["tries"][:2] == ["приложение: missed", "приложение: missed"]


def test_must_hear_goes_cellular_after_first_miss():
    """«Должен услышать» — после первого неотвеченного сразу сотовый, без 5 минут ожидания."""
    stop = _phone()
    got, calls = _call(must=True)
    stop.set()
    assert got["tries"] == ["приложение: missed", "сотовый: ответил"] and calls


def test_declined_stops_everything():
    """Сбросил — значит решил сам: сотовым не добиваем."""
    stop = _phone("declined")
    got, calls = _call(must=True)
    stop.set()
    assert got["how"] == "declined" and not calls


def test_phone_offline_calls_cellular_at_once(monkeypatch):
    """Приложение давно не на связи (нет Tailscale) — не ждём впустую, сразу сотовый."""
    monkeypatch.setattr(ring, "_seen", 0.0)
    got, calls = _call()
    assert got["tries"][0] == "приложение не на связи" and calls
