"""Интервью в островке с таймкода: качалось целиком минутами и начиналось бы с нуля (14 дек.)."""
import asyncio
from types import SimpleNamespace

from justday import media
from justday.video_lane import VideoMixin


def test_timecode_is_read_from_the_link():
    assert media.url_start("https://youtu.be/bNVOUSkxAjk?t=346") == 346
    assert media.url_start("https://www.youtube.com/watch?v=x&t=5m46s") == 346
    assert media.url_start("https://www.youtube.com/watch?v=x&t=1h0m2s&list=RDx") == 3602
    assert media.url_start("https://www.youtube.com/watch?v=x&list=RDx&start_radio=1") == 0


class _Fake(VideoMixin):
    def __init__(self):
        self.cfg = {"media": {"video_where": "island"}}
        self.music = SimpleNamespace(playing=False)
        self.island_video = None
        self.sent = []

    def publish(self, **kw):
        self.sent.append(kw)


def test_long_video_plays_at_once_from_the_timecode(monkeypatch):
    url = "https://youtu.be/bNVOUSkxAjk?t=346"
    monkeypatch.setattr(media, "find", lambda q, kind, n: [{"id": "b", "title": "Интервью", "channel": "", "url": url,
                                                            "duration": 5918, "thumb_url": ""}])
    monkeypatch.setattr(media, "download_video", lambda *a: (_ for _ in ()).throw(AssertionError("качал целиком")))
    asked = []
    proc = SimpleNamespace(poll=lambda: None, kill=lambda: None)
    monkeypatch.setattr(media, "stream_video", lambda u, start: asked.append(start) or ("http://127.0.0.1:1/v.ts", proc))
    d = _Fake()
    r = asyncio.run(d.play_video(url, where="island"))
    assert r["ok"] and asked == [346]
    v = d.island_video
    assert v["file"].startswith("http://127.0.0.1") and v["start"] == 0
    assert d.video_pos(10) == 356  # закрыл через 10 секунд — помнится 5:56, а не 0:10
