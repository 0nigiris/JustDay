"""«Включи музыку, любую» уходило к мозгу и думало полминуты: простая просьба без выбора
должна ловиться быстрым путём, а «погромче» и вопросы — нет."""

import pytest

from justday import media

ЛЮБАЯ = ["включи музыку", "включи музыку, любую", "включи что-нибудь", "любую музыку", "музыку включи",
         "включи любую музыку", "поставь какую-нибудь музыку", "включи музыку любую", "давай музыку",
         "включи что нибудь послушать", "включи музончик", "включи любую песню", "музыку давай любую",
         "поставь что-нибудь"]
НЕ_ОНА = ["включи музыку погромче", "какая музыка играет", "включи свет", "поставь будильник на семь",
          "включи телевизор", "сделай музыку потише"]


@pytest.mark.parametrize("фраза", ЛЮБАЯ)
def test_просьба_без_выбора_быстрый_путь(фраза):
    assert media.live_music(фраза) == ("library", "")


@pytest.mark.parametrize("фраза", НЕ_ОНА)
def test_остальное_не_музыка_без_выбора(фраза):
    assert media.live_music(фраза) != ("library", "")


def test_пустая_медиатека_не_уводит_к_мозгу(monkeypatch):
    monkeypatch.setattr(media, "library", lambda *a, **k: [])
    assert media.parse("включи музыку, любую")[0] == "music"


def test_микшер_подписывал_песню_из_youtube_хвостом_адреса(monkeypatch):
    """Поток JustDay в микшере был подписан «mp4&rqh=1&gir=yes&clen=…»: mpv отдаёт звуковой системе
    имя файла, а у потоковой песни это адрес googlevideo. Название должно уходить в mpv при загрузке,
    и запятая в нём не должна резать его как разделитель опций."""
    import asyncio
    sent = []
    p = media.MusicPlayer(lambda s: None)

    async def ensure():
        pass

    async def command(*cmd):
        sent.append(cmd)

    monkeypatch.setattr(p, "ensure", ensure)
    monkeypatch.setattr(p, "command", command)
    monkeypatch.setattr(media, "_remember_tracks", lambda *a: None)
    t = {"file": "https://rr1.googlevideo.com/videoplayback?mime=audio/mp4&rqh=1",
         "title": "Привет, мир", "artist": "Кто-то"}
    asyncio.run(p.load([t]))
    load = next(c for c in sent if c[0] == "loadfile")
    name = "Кто-то — Привет, мир"
    assert load[-1] == f"force-media-title=%{len(name.encode())}%{name}"


def test_play_song_without_own_player_opens_youtube(monkeypatch):
    """На Windows «включи песню X» молчал (28 нояб.): mpv и yt-dlp там нет, а других путей не было."""
    import webbrowser

    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)

    class Page:
        def read(self):
            return b'..."videoId":"7wtfhZwyrcc"...'

    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout: Page())
    assert media.open_in_browser("imagine dragons believer") == "https://www.youtube.com/watch?v=7wtfhZwyrcc"
    assert opened == ["https://www.youtube.com/watch?v=7wtfhZwyrcc"]


def test_назад_на_песню_из_потока_перескакивал_на_следующую(monkeypatch):
    """«Назад» на песню, начатую из потока, на долю секунды включал её и уходил дальше: старая ссылка
    googlevideo не открывалась, и mpv молча брал следующую. Должна заиграть она же — с диска, раз уже скачана."""
    import asyncio
    old = "https://rr6.googlevideo.com/videoplayback?expire=1"
    sent = []
    p = media.MusicPlayer(lambda s: None)
    p._tracks[old] = {"id": "3EkMfLJwXbU", "title": "abstract feelings", "file": old, "streaming": True,
                      "url": "https://www.youtube.com/watch?v=3EkMfLJwXbU"}

    async def command(*cmd):
        sent.append(cmd)
        if cmd == ("get_property", "playlist"):
            return [{"id": 5, "filename": old}, {"id": 6, "filename": "/музыка/вторая.m4a"}]

    monkeypatch.setattr(p, "command", command)
    monkeypatch.setattr(media, "_remember_tracks", lambda *a: None)
    monkeypatch.setattr(media, "cached_track", lambda t: {"id": t["id"], "file": "/музыка/abstract.m4a"})
    asyncio.run(p._revive(5))
    assert ("loadfile", "/музыка/abstract.m4a", "insert-at", 0, "") in sent
    assert ("playlist-remove", 1) in sent and sent[-1] == ("playlist-play-index", 0)
