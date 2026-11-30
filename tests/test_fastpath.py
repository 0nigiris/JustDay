"""Мгновенный путь: что выполняется без модели, а что обязано до неё дойти.

Цена ошибки здесь несимметричная. Пропустить сложную просьбу в мгновенный путь
значит сделать не то, что просили; отдать простую модели — всего лишь потратить
секунду и немного денег. Поэтому проверок «этого делать не должен» больше.
"""

from __future__ import annotations

import pytest

from justday import fastpath


class TestНовыйРазговор:
    def test_понимает_разные_формулировки(self) -> None:
        for фраза in ("начни заново", "начнём с нуля", "сбрось контекст",
                      "новый разговор", "новая тема", "забудь разговор",
                      "start over", "new chat"):
            assert fastpath.wants_fresh_session(фраза), фраза

    def test_не_срабатывает_на_похожем(self) -> None:
        for фраза in ("заново", "переделай заново", "начни заново делать домашку",
                      "забудь про хлеб", "новая тема для видео про котов"):
            assert not fastpath.wants_fresh_session(фраза), фраза


class TestГолос:
    def test_молчи_и_говори(self) -> None:
        assert fastpath.voice_switch("молчи") is False
        assert fastpath.voice_switch("выключи голос") is False
        assert fastpath.voice_switch("говори") is True
        assert fastpath.voice_switch("включи голос") is True

    def test_остальное_не_про_голос(self) -> None:
        assert fastpath.voice_switch("включи музыку") is None
        assert fastpath.voice_switch("выключи свет") is None


class TestФилин:
    """На «включи филина» и «включи сторожа» играла музыка про сов (30 нояб.)."""

    def test_его_слова(self) -> None:
        for фраза in ("Включи филина.", "Джарвис, включай Филина.", "Включи сторожа.", "Включи о сторожах.",
                      "Нет, Филина типа сторожа, ну короче ты понял.", "посторожи", "Я ухожу, посторожи.",
                      "Короче, братишка, включи, пожалуйста, сторожа. А, Филина, Филина, включи Филина."):
            assert fastpath.owl_switch(фраза) is True, фраза
        for фраза in ("выключи филина", "Сними сторожа, пожалуйста", "не включай филина"):
            assert fastpath.owl_switch(фраза) is False, фраза

    def test_песни_и_вопросы_не_трогает(self) -> None:
        for фраза in ("включи песню про сторожа", "включи фильм ночной сторож", "филин включён?", "что такое филин",
                      "включи музыку", "не сторожи", "не выключай сторожа"):
            assert fastpath.owl_switch(фраза) is None, фраза


class TestУходИВозвращение:
    def test_фразы_про_уход(self) -> None:
        assert fastpath.session_switch("я ушёл") == "close"
        assert fastpath.session_switch("закрой все программы") == "close"
        assert fastpath.session_switch("я вернулся") == "restore"

    def test_обычная_просьба_не_закрывает_всё(self) -> None:
        assert fastpath.session_switch("закрой дискорд") is None
        assert fastpath.session_switch("я ушёл в магазин, купи хлеб") is None


class TestОчисткаФразы:
    def test_вежливость_и_обращения_выбрасываются(self) -> None:
        assert fastpath._clean("Джарвис, пожалуйста, открой дискорд") == "открой дискорд"

    def test_ё_и_знаки_не_мешают(self) -> None:
        assert fastpath._clean("Молчи!!!") == "молчи"


class TestЧтоНеДолжноИдтиМимоМодели:
    @pytest.mark.parametrize("фраза", [
        "открой мой проект на гитхабе",
        "включи ту музыку, что вчера",
        "закрой все вкладки в браузере",
        "открой файл с отчётом",
        "запусти то, что я просил утром",
    ])
    def test_сложное_уходит_модели(self, фраза: str) -> None:
        """`_app` отказывается угадывать, когда в просьбе есть контекст."""
        assert fastpath.try_handle(фраза) is None

    def test_слишком_длинная_фраза_не_мгновенная(self) -> None:
        assert fastpath.try_handle("открой " + "очень " * 20 + "длинное") is None


def test_громкость_130_говорила_130_а_ставила_100(monkeypatch) -> None:
    """Общий звук выше ста не поднимается нарочно, но ответ называл несбывшееся число."""
    ran = []
    monkeypatch.setattr(fastpath, "_run", lambda *cmd: ran.append(cmd) or True)
    assert fastpath.try_handle("громкость 130") == "громкость 100%"
    assert ran[-1][-1] == "100%"
