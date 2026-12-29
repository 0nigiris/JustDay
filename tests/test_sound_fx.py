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


def test_disliked_song_never_comes_back_in_anything(monkeypatch, tmp_path):
    """«Не нравится» должно значить «больше не ставь»: раньше песню, которую он доигрывал часто, а потом
    разлюбил, «включи что угодно» продолжало ставить — пропусков не хватало перебить счёт игр."""
    monkeypatch.setattr(media, "INDEX", tmp_path / "media.json")
    idx = {}
    for i in range(6):
        f = tmp_path / f"{i}.m4a"
        f.write_bytes(b"x")
        idx[f"music:{i}"] = {"id": str(i), "kind": "music", "title": f"song{i}", "file": str(f), "plays": 10}
    media._save_index(idx)
    media.mark_liked({"id": "0", "kind": "music"}, -1)
    assert "song0" not in [r["title"] for r in media.favourites()]
    assert any("song0" in s for s in media.taste()["skipped"])
    media.mark_liked({"id": "0", "kind": "music"}, 0)
    assert "song0" in [r["title"] for r in media.favourites()]


def test_radio_from_his_own_file_finds_the_song_first(monkeypatch):
    """Радио от песни с диска (без ссылки YouTube) не включалось: микс строится от id ролика, а у файла его нет."""
    monkeypatch.setattr(media, "find", lambda q, kind, n: [{"id": "abc123"}] if "Kanaria BRAIN" in q else [])
    assert media.radio_url({"title": "BRAIN", "artist": "Kanaria", "file": "/x.m4a"}).endswith("v=abc123&list=RDabc123")
    assert media.radio_url({"url": "https://www.youtube.com/watch?v=zzz", "title": "x"}).endswith("list=RDzzz")
    assert media.control_word("радио от этой песни") == "radio"
    assert media.control_word("похоже на правду") is None


def test_my_flow_plays_his_favourites():
    """«Включи мой поток» уходило искать на YouTube песню «поток» вместо его любимого вперемешку."""
    assert media.parse("включи мой поток") == ("library", "")


def test_foreign_player_gets_lyrics_of_its_own_song(monkeypatch):
    """Текст в островке был только у нашего плеера: под Spotify или браузером брался текст песни,
    что когда-то играла у нас, или ничего."""
    import asyncio

    from justday.commands import CommandsMixin

    asked = []
    monkeypatch.setattr(media, "lyrics", lambda a, ti, d: asked.append((a, ti)) or [[0.0, "la"]])

    class Fake(CommandsMixin):
        class music:
            @staticmethod
            def state():
                return {"title": "наша", "artist": "мы"}

    r = asyncio.run(Fake()._cmd_lyrics({"title": "Absolute Zero", "artist": "natori"}, None))
    assert asked == [("natori", "Absolute Zero")] and r["lyrics_for"] == "Absolute Zero"
    r = asyncio.run(Fake()._cmd_lyrics({}, None))
    assert r["lyrics_for"] == "наша"
