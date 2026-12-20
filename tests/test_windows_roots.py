"""1 дек.: на чистой Windows не открывались OpenRouter, GitHub и обложки, а песня без обложки не играла."""
import os

import pytest

import justday
from justday import media


def test_certificates_do_not_depend_on_what_windows_happened_to_load(monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", "")  # чтобы после теста вернулось как было
    monkeypatch.delenv("SSL_CERT_FILE")
    pytest.importorskip("certifi")  # едет только в установщике Windows, у голых исходников его нет
    justday._trust_roots()
    assert os.path.getsize(os.environ["SSL_CERT_FILE"]) > 100_000


def test_song_without_cover_still_plays():
    media.album_art("", "Carefree", "Kevin MacLeod")
