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


def test_текст_в_такт_приходил_и_без_сети_во_второй_раз(tmp_path, monkeypatch):
    """Песню слушают по сто раз, а сеть бывает не всегда: текст, найденный однажды, должен лежать на
    диске. А когда сети нет совсем, пустота не запоминается — иначе текст не появился бы никогда."""
    from justday import media
    monkeypatch.setattr(media, "LYRICS", tmp_path / "lyrics")
    calls = []

    def net(url, timeout=20):
        calls.append(url)
        return '{"syncedLyrics": "[00:19.16] When you were here before\\n[01:02.5] \\n"}', url
    monkeypatch.setattr(media, "_get", net)
    want = [[19.16, "When you were here before"], [62.5, ""]]
    assert media.lyrics("Radiohead", "Creep") == want
    assert media.lyrics("Radiohead", "Creep") == want and len(calls) == 1

    def offline(url, timeout=20):
        raise OSError("нет сети")
    monkeypatch.setattr(media, "_get", offline)
    assert media.lyrics("Machine Girl", "Ghost") == []
    assert len(list((tmp_path / "lyrics").glob("*.json"))) == 1  # только Creep, пустота не записана


def test_свой_плейлист_не_путался_с_чужим_на_ютубе(tmp_path, monkeypatch):
    """«Включи плейлист Ночь» — его собственный, если такой есть; иначе это просьба найти плейлист на
    ютубе, и быстрый путь не должен её перехватывать. «ночь» и «Ночь» — один плейлист."""
    from justday import media
    monkeypatch.setattr(media, "PLAYLISTS", tmp_path / "playlists.json")
    song = tmp_path / "a.opus"
    song.write_bytes(b"x")
    monkeypatch.setattr(media, "library", lambda kind="music": [{"file": str(song), "title": "A"}])
    assert media.playlist_word("Джарвис, добавь эту песню в плейлист Ночь") == ("playlist_add", "ночь")
    assert media.playlist_word("включи плейлист ночь") is None  # ещё нет такого — это ютуб
    assert media.playlist_add("Ночь", str(song)) == ("Ночь", 1)
    assert media.playlist_add("ночь", str(song)) == ("Ночь", 1)  # та же песня второй раз не ложится
    assert media.playlist_word("включи плейлист ночь") == ("playlist", "ночь")
    assert media.playlist_tracks("НОЧЬ") == ("Ночь", [{"file": str(song), "title": "A"}])
    assert media.playlist_word("убери из плейлиста ночь") == ("playlist_remove", "ночь")
    assert media.playlist_remove("ночь", str(song)) and media.playlist_tracks("Ночь")[1] == []
