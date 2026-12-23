"""21 дек.: «просто включи любую музыку» → мозг поставил «хиты 2026» про куклу ЛОЛ. Плеер не знал его вкуса."""
import json

from justday import media


def test_любая_музыка_не_уходила_мозгу_за_хитами():
    for s in ("БЛЯТЬ НУ НЕ БУКВАЛЬНО. ПРОСТО ВКЛЮЧИ ЛЮБУЮ МУЗЫКУ", "включи что угодно, вообще похрен",
              "включи то, что мне нравится", "включи что-нибудь нормальное", "включи музыку под настроение"):
        assert media.live_music(s) == ("library", ""), s
    assert media.live_music("включи свет") is None
    assert media.live_music("поставь Nirvana") == ("music", "nirvana")


def test_выключенную_песню_про_куклу_больше_не_ставили(tmp_path, monkeypatch):
    song = tmp_path / "a.m4a"
    song.write_bytes(b"x")
    monkeypatch.setattr(media, "INDEX", tmp_path / "media.json")
    media.INDEX.write_text(json.dumps({f"music:{i}": {"id": str(i), "kind": "music", "title": f"t{i}", "artist": "Sewerslvt",
                                                      "file": str(song), "played": 1} for i in range(6)}
                                      | {"music:lol": {"id": "lol", "kind": "music", "title": "Кукла ЛОЛ",
                                                       "file": str(song), "played": 0}}))
    lol = {"id": "lol", "kind": "music"}
    media.mark_played(lol)
    media.mark_skipped(lol)
    assert "Кукла ЛОЛ" not in [r["title"] for r in media.favourites()]
    t = media.taste()
    assert t["artists"][0] == "Sewerslvt" and "Кукла ЛОЛ" in t["skipped"]


def test_slowed_и_бас_голосом_не_уходили_мозгу():
    """Как в grab: «сделай slowed» на ночь, «больше баса» в машине. Без быстрого пути мозг искал бы
    на ютубе песню «slowed» и ставил чужой трек вместо того, что уже играет."""
    from justday import media
    said = {"сделай slowed": "sound_slowed", "замедли песню": "sound_slowed", "больше баса": "sound_bass",
            "добавь басов": "sound_bass", "ускорь": "sound_fast", "верни обычный звук": "sound_off",
            "следующая": "next"}
    for text, act in said.items():
        assert media.control_word(text) == act, text
    assert set(media.SOUNDS) == {"off", "slowed", "bass", "fast"}
