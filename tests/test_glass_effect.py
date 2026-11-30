from justday import desktop


def test_the_daemon_put_plain_blur_over_the_glass(monkeypatch):
    """Стекло KWin включено, а демон при запуске грузил поверх него обычное размытие."""
    ran = []
    monkeypatch.setattr("shutil.which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(desktop, "backend", lambda: "kwin")
    monkeypatch.setattr(desktop, "qdbus_bin", lambda: "qdbus")
    monkeypatch.setattr(desktop, "_kwin", lambda path, method, *a: "blur\nglass" if method.endswith("listOfEffects") else "glass")
    monkeypatch.setattr(desktop.subprocess, "run", lambda *a, **k: ran.append(a))
    assert desktop.ensure_blur_effect() == {"ok": True, "effect": "glass"}
    assert ran == []
