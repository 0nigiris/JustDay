from types import SimpleNamespace

import pytest

from justday import desktop


@pytest.mark.parametrize("works", [True, False])
def test_the_daemon_put_plain_blur_over_the_glass(monkeypatch, works):
    """Стекло KWin включено, а демон при запуске грузил поверх него обычное размытие. А вот когда
    glass собран под прежний KWin и не грузится, без обычного размытия панели оставались без фона."""
    loaded, wrote = {"blur"}, {}

    def run(cmd, **k):
        if cmd[0] == "kreadconfig6":
            return SimpleNamespace(stdout="true\n")
        wrote[cmd[-2]] = cmd[-1]

    def kwin(path, method, *a):
        verb = method.rsplit(".", 1)[1]
        if verb == "listOfEffects":
            return "blur\nglass"
        if verb == "loadEffect" and (works or a[0] != "glass"):
            loaded.add(a[0])
        if verb == "unloadEffect":
            loaded.discard(a[0])
        return "\n".join(sorted(loaded)) if verb == "loadedEffects" else "true"

    monkeypatch.setattr("shutil.which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(desktop, "backend", lambda: "kwin")
    monkeypatch.setattr(desktop, "qdbus_bin", lambda: "qdbus")
    monkeypatch.setattr(desktop, "_kwin", kwin)
    monkeypatch.setattr(desktop.subprocess, "run", run)
    want = "glass" if works else "blur"
    assert desktop.ensure_blur_effect()["effect"] == want
    assert loaded == {want}
    assert wrote["blurEnabled"] == ("false" if works else "true")
