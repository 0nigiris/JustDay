"""Ползунки звука как в grab: что угодно из островка не должно ломать музыку."""
import shutil
import subprocess

import pytest

from justday import media


def test_wild_slider_values_stay_in_range():
    """Ползунок, сдвинутый за край, или мусор вместо числа превращали бы звук в хрип или роняли mpv."""
    fx = media.fx_clean({"speed": 9, "bass": "много", "louder": -5, "eq": [99, "x", -99]})
    assert fx["speed"] == 1.5 and fx["bass"] == 0 and fx["louder"] == 0
    assert fx["eq"][:3] == [12.0, 0.0, -12.0]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="нет ffmpeg")
def test_every_slider_at_max_is_a_chain_mpv_accepts():
    """Цепочка с ошибкой молча выключила бы звук: mpv отбрасывает фильтр и играет тишину."""
    chain = media.fx_chain({"reverb": 1, "bass": 15, "louder": 10, "lofi": 1, "hifi": 1, "eq": [12, -12, 3, 4, -5]})
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=440:d=0.2",
                        "-ac", "2", "-af", chain, "-f", "null", "-"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_own_preset_survives_and_builtins_stay(monkeypatch, tmp_path):
    """Свой пресет должен пережить перезапуск, а «slowed» и остальные — не пропасть."""
    monkeypatch.setattr(media, "PRESETS_FILE", tmp_path / "p.json")
    media.save_preset("машина", {"bass": 12, "louder": 4})
    got = media.presets()
    assert got["машина"]["bass"] == 12 and {"off", "slowed", "bass", "fast"} <= set(got)
    media.save_preset("машина", None)
    assert "машина" not in media.presets()
