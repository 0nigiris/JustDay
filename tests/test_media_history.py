"""История «что я слушал» показывала 50 песен радио-микса, скачанных фоном за две минуты (14 дек.)."""
import json

from justday import media


def test_downloaded_is_not_played_until_it_plays(tmp_path, monkeypatch):
    song = tmp_path / "a.m4a"
    song.write_bytes(b"x")
    monkeypatch.setattr(media, "INDEX", tmp_path / "media.json")
    media.INDEX.write_text(json.dumps({
        "music:a": {"id": "a", "kind": "music", "title": "Скачалась и играла", "file": str(song), "played": 0},
        "music:b": {"id": "b", "kind": "music", "title": "Только скачалась", "file": str(song), "played": 0},
    }))
    assert media.mark_played({"id": "a", "kind": "music"})
    assert media.library()[0]["title"] == "Скачалась и играла"
    assert media.library()[1]["played"] == 0
    assert not media.mark_played({"id": "нет такой", "kind": "music"})  # поток, загрузка ещё идёт
