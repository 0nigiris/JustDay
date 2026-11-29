"""Плеер для Windows скачивается сам: у друга ползунок «Музыка» ничего не двигал (29 нояб.)."""
from justday import winparts

NAMES = ["ffmpeg-aarch64-git-x.7z", "ffmpeg-x86_64-git-x.7z", "ffmpeg-x86_64-v3-git-x.7z",
         "mpv-dev-x86_64-1-git-x.7z", "mpv-x86_64-v3-1-git-x.7z", "mpv-x86_64-1-git-x.7z", "mpv-i686-1-git-x.7z"]


def test_player_takes_plain_x64_builds_not_dev_or_v3(tmp_path, monkeypatch):
    """dev — это библиотека без mpv.exe, а v3 не запустится на старом процессоре друга."""
    monkeypatch.setattr(winparts, "TOOLS", tmp_path)
    got = []

    def asset(_api, pick):
        return next(n for n in NAMES if pick(n))

    def get(url, dest, say):
        got.append(url)
        dest.write_bytes(b"")
        return dest

    def untar(archive, into):
        (into / archive.name.replace(".7z", ".exe")).write_bytes(b"")

    monkeypatch.setattr(winparts, "_asset", asset)
    monkeypatch.setattr(winparts, "_get", get)
    monkeypatch.setattr(winparts, "_untar", untar)
    winparts.install_music(say=lambda _: None)
    assert got[1:] == ["ffmpeg-x86_64-git-x.7z", "mpv-x86_64-1-git-x.7z"]
    assert winparts.have_music()
