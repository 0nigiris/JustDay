"""AppImage пишет в .desktop «Icon=имя», а значок в систему не ставит: док рисовал шестерёнку (4 дек.)."""

import stat
from pathlib import Path

from justday import config, desktop

FAKE = """#!/bin/sh
# Как настоящий образ: .DirIcon — ссылка, сам файл достаётся отдельным вызовом.
[ "$1" = --appimage-extract ] || exit 1
mkdir -p squashfs-root/usr
case "$2" in
  .DirIcon) ln -s app.png squashfs-root/.DirIcon ;;
  app.png) ln -s usr/icon.png squashfs-root/app.png ;;
  usr/icon.png) printf '\\211PNG fake' > squashfs-root/usr/icon.png ;;
esac
"""


def test_appimage_without_installed_icon_gets_its_own(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STATE_DIR", tmp_path / "state")
    img = tmp_path / "Some App.AppImage"
    img.write_text(FAKE)
    img.chmod(img.stat().st_mode | stat.S_IEXEC)
    got = desktop.appimage_icon(f'"{img}" %u')
    assert got.endswith(".png")
    assert Path(got).read_bytes().startswith(b"\x89PNG")
    # Второй раз — из запаса, образ не трогаем.
    img.chmod(0o600)
    assert desktop.appimage_icon(f'"{img}" %u') == got
