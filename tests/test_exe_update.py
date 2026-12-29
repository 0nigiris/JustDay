"""У друга на Windows нет git-копии: «есть обновление» не появлялось никогда, и exe старел навсегда."""
import io
import json

from justday import manage


def test_windows_sees_a_newer_release(monkeypatch):
    rel = {"tag_name": "v0.10.0", "name": "JustDay 0.10.0",
           "assets": [{"name": "JustDay-Setup-0.10.0.exe", "browser_download_url": "https://x/s.exe"}]}
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: io.BytesIO(json.dumps(rel).encode()))
    monkeypatch.setattr(manage, "app_version", lambda: "0.9.0")
    st = manage.exe_update_status()
    assert st["behind"] == 1 and st["url"] == "https://x/s.exe"
    monkeypatch.setattr(manage, "app_version", lambda: "0.10.0")
    assert manage.exe_update_status()["behind"] == 0


def test_beta_user_gets_the_release_of_the_same_version_and_stable_user_skips_betas():
    """Бета и релиз одной версии считались равными: сидящий на бете не получил бы релиз (29 дек.)."""
    v = manage._ver
    assert v("v0.11.0") > v("0.11.0-beta.3") > v("0.11.0-beta.1") > v("0.10.1")
    assert v("0.11.0b2") == v("0.11.0-beta.2")
    assert v("v0.10.0") == v("0.10.0")


def test_beta_install_is_not_moved_to_stable_on_update(monkeypatch, tmp_path):
    """Поставленный с --beta стоит на main, а обновление по умолчанию тянуло его на stable от 5 октября."""
    import subprocess

    def git(*a, cwd):
        subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)

    origin, copy = tmp_path / "origin", tmp_path / "copy"
    origin.mkdir()
    git("init", "-q", "-b", "main", cwd=origin)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "a", cwd=origin)
    git("branch", "stable", cwd=origin)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "b", cwd=origin)
    git("clone", "-q", "-b", "main", str(origin), str(copy), cwd=tmp_path)
    git("fetch", "-q", "origin", "stable:refs/remotes/origin/stable", cwd=copy)
    monkeypatch.setattr(manage.config, "REPO_DIR", copy)
    monkeypatch.setattr(manage.config, "WINDOWS", False)
    monkeypatch.setattr(manage.config, "load", lambda: {"updates": {"channel": ""}})
    st = manage.update_status(fetch=False)
    assert st["branch"] == "main" and st["behind"] == 0
    monkeypatch.setattr(manage.config, "load", lambda: {"updates": {"channel": "stable"}})
    assert manage.update_status(fetch=False)["branch"] == "stable"   # выбранный явно канал по-прежнему главный


def test_windows_on_stable_never_asks_for_prereleases(monkeypatch):
    """Беты выходят pre-release; exe на stable спрашивает только releases/latest, где их нет."""
    asked = []

    def fake(req, **k):
        asked.append(req.full_url)
        return io.BytesIO(json.dumps([{"tag_name": "v0.11.0-beta.1", "assets": []}] if "per_page" in req.full_url
                                     else {"tag_name": "v0.10.0", "assets": []}).encode())
    monkeypatch.setattr("urllib.request.urlopen", fake)
    monkeypatch.setattr(manage, "app_version", lambda: "0.10.0")
    monkeypatch.setattr(manage.config, "load", lambda: {"updates": {"channel": ""}})
    manage.exe_update_status()
    monkeypatch.setattr(manage.config, "load", lambda: {"updates": {"channel": "main"}})
    assert manage.exe_update_status()["changes"] == ["v0.11.0-beta.1"]
    assert asked[0].endswith("/releases/latest") and "per_page" in asked[1]


def test_rollback_works_after_the_first_jump_from_old_stable(monkeypatch, tmp_path):
    """Со stable от 5 октября обновляет ещё старый код, а он не писал точку отката: --back отвечал «обновления не было»."""
    import subprocess

    from justday import cli

    def git(*a, cwd):
        return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    origin, copy, state = tmp_path / "origin", tmp_path / "copy", tmp_path / "state"
    origin.mkdir()
    state.mkdir()
    git("init", "-q", "-b", "stable", cwd=origin)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "октябрь", cwd=origin)
    old = git("rev-parse", "HEAD", cwd=origin)
    git("clone", "-q", "--depth", "1", "-b", "stable", f"file://{origin}", str(copy), cwd=tmp_path)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "декабрь", cwd=origin)
    git("pull", "-q", "--ff-only", cwd=copy)                  # так обновляет старый `justday update`
    monkeypatch.setattr(cli.config, "REPO_DIR", copy)
    monkeypatch.setattr(cli.config, "STATE_DIR", state)
    ran, real = [], subprocess.run
    monkeypatch.setattr(cli.subprocess, "run", lambda c, **k: ran.append(c) or subprocess.CompletedProcess(c, 0, "", "")
                        if str(c[0]).endswith("install.sh") else real(c, **k))
    try:
        cli.main(["update", "--back"])
    except SystemExit as e:
        assert e.code == 0, e.code
    assert git("rev-parse", "HEAD", cwd=copy) == old and ran


def test_version_bump_does_not_leave_user_copy_dirty():
    """uv.lock с прошлой версией переписывался при установке, и `justday update` видел «ваши изменения»."""
    import tomllib
    from pathlib import Path

    from packaging.version import Version

    root = Path(__file__).resolve().parents[1]
    want = Version(tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"])
    lock = tomllib.loads((root / "uv.lock").read_text())
    assert [Version(p["version"]) for p in lock["package"] if p["name"] == "justday"] == [want], "uv lock после смены версии"
