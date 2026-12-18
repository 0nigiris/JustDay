"""Плейлист из Spotify / Deezer / Apple Music / Tidal не включался вовсе (18 дек.: «закинуть свой плейлист
— неважно откуда — и пользоваться как обычным плеером»)."""
from justday import launcher, media


def test_playlist_link_from_any_service_shows_play_in_spotlight():
    """Вставленная в поиск ссылка Spotify раньше искалась как имя программы и не находила ничего."""
    for url in ("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=1",
                "https://www.deezer.com/en/playlist/3155776842",
                "https://music.apple.com/us/album/x/1065973699",
                "https://tidal.com/browse/playlist/1b087082-ab54-4e7d-a0d3-b1cf1cf18ebc"):
        got = launcher.items(url)
        assert got[0]["kind"] == "link", url


def test_song_from_playlist_plays_the_original_not_a_cover(monkeypatch):
    """Поиск «Артист - Песня» первым часто отдаёт кавер или концерт: берём ту, что по длине как оригинал."""
    hits = [{"id": "live", "title": "One More Time (Live)", "channel": "fan", "duration": 400, "views": 9_000_000,
             "live": False, "url": "u1", "thumb_url": ""},
            {"id": "orig", "title": "One More Time", "channel": "Daft Punk", "duration": 321, "views": 100,
             "live": False, "url": "u2", "thumb_url": ""}]
    monkeypatch.setattr(media, "search", lambda q, n=8: hits)
    e = media.resolve(media._wanted("One More Time", "Daft Punk", 320))
    assert e["id"] == "orig"
    assert e["title"] == "One More Time" and e["channel"] == "Daft Punk"  # подпись — из плейлиста, не с ютуба


def test_tidal_list_keeps_playlist_order(monkeypatch):
    page = ('"2":{"album":"A","artist":"Второй, feat. X","artwork":[],"title":"Б \\"цитата\\""},'
            '"1":{"album":"A","artist":"Первый","artwork":[],"title":"А"}'
            '<list-item product-id="1" product-type="track"><list-item product-id="2" product-type="track">')
    monkeypatch.setattr(media, "_get", lambda url, timeout=20: (
        page if "embed" in url else '<meta property="og:title" content="Мой плейлист">', url))
    name, songs = media.foreign_playlist("https://tidal.com/browse/playlist/abc-1")
    assert name == "Мой плейлист"
    assert [s["want"] for s in songs] == ["Первый - А", 'Второй - Б "цитата"']
