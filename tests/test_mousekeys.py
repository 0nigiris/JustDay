"""Одна кнопка мыши значит три разных вещи: нельзя, чтобы зажатие заодно меняло громкость,
а пауза двумя кнопками — ещё и переключала трек."""
from justday import mousekeys as mk


class Clock:
    def __init__(self):
        self.now, self.jobs = 0.0, []

    def later(self, s, fn):
        job = [self.now + s, fn, True]
        self.jobs.append(job)
        return type("H", (), {"cancel": lambda _: job.__setitem__(2, False)})()

    def go(self, s):
        end = self.now + s
        while due := sorted((j for j in self.jobs if j[2] and j[0] <= end + 1e-9), key=lambda j: j[0]):
            job = due[0]
            job[2] = False
            self.now = job[0]
            job[1]()
        self.now = end


def play(*steps):
    """+F нажать переднюю, -F отпустить, +B/-B заднюю, число — подождать."""
    clock, got = Clock(), []
    g = mk.Gestures(clock.later, lambda a, n: got.append((a, n)))
    for s in steps:
        if isinstance(s, str):
            (g.press if s[0] == "+" else g.release)(mk.FORWARD if s[1] == "F" else mk.BACK)
        else:
            clock.go(s)
    return got


def test_one_click_is_five_percent():
    assert play("+F", .08, "-F", 1) == [("volume", 5)]
    assert play("+B", .08, "-B", 1) == [("volume", -5)]


def test_clicks_change_volume_at_once_and_never_skip_track():
    """Двойное нажатие листало трек, и поэтому каждый шаг громкости ждал 0,3 с второго нажатия."""
    assert play("+F", .08, "-F", .1, "+F", .08, "-F", .05) == [("volume", 5), ("volume", 5)]


def test_holding_skips_one_track_and_leaves_volume_alone():
    assert play("+F", 1.0, "-F", 2) == [("next", 0)]
    assert play("+B", 3.0, "-B", 1) == [("prev", 0)]


def test_both_at_once_is_only_pause():
    assert play("+F", .03, "+B", 1, "-F", .05, "-B", 1) == [("toggle", 0)]
    # после паузы кнопки снова работают как обычно
    assert play("+B", .03, "+F", .1, "-B", "-F", 1, "+F", .05, "-F", 1) == [("toggle", 0), ("volume", 5)]


def test_quick_down_then_up_keeps_both():
    assert play("+F", .05, "-F", .1, "+B", .05, "-B", 1) == [("volume", 5), ("volume", -5)]


def test_own_kde_rebind_is_not_touched(monkeypatch):
    calls = []

    def run(cmd, **_):
        calls.append(cmd)
        return type("R", (), {"stdout": "Key,F19\n" if "ExtraButton1" in cmd else "\n"})()

    monkeypatch.setattr(mk.shutil, "which", lambda n: n)
    monkeypatch.setattr(mk.subprocess, "run", run)
    mk._rebind(True)
    wrote = [c for c in calls if c[0] == "kwriteconfig6"]
    assert len(wrote) == 1 and "ExtraButton2" in wrote[0] and wrote[0][-1] == "Disabled"
