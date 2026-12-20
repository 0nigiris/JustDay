"""Настройки мозга, которые прямо влияют на счёт.

Проверяем не «что передали в SDK», а то, из-за чего был перерасход: схемы
инструментов, загружаемые целиком, и разговор, растущий без потолка.
"""

from __future__ import annotations

from justday import brain


class TestСхемыИнструментов:
    def test_по_умолчанию_по_требованию(self) -> None:
        assert brain._tool_search_env("on") == {"ENABLE_TOOL_SEARCH": "1"}

    def test_auto_оставляет_решение_claude_code(self) -> None:
        assert brain._tool_search_env("auto") == {"ENABLE_TOOL_SEARCH": "auto"}

    def test_off_ничего_не_ставит(self) -> None:
        """Переменной быть не должно вовсе: пустая строка означала бы другое."""
        assert brain._tool_search_env("off") == {}


class TestПотолокРазговора:
    def test_ноль_значит_не_вмешиваться(self) -> None:
        assert brain._window_env(0) == {}

    def test_значение_уходит_как_есть(self) -> None:
        assert brain._window_env(200_000) == {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "200000"}


class TestМолчание:
    """«Ответ не нужен» модель пишет словами — читать это вслух не надо."""

    def test_заглушки_узнаются(self) -> None:
        for текст in ("ok", "Готово.", "нечего добавить", "No response needed",
                      "молча", "ответ не нужен"):
            assert brain.SILENCE.match(текст), текст

    def test_настоящий_ответ_не_глушится(self) -> None:
        for текст in ("Готово, музыка играет.", "ок, но есть нюанс", "Сделал 40%."):
            assert not brain.SILENCE.match(текст), текст


class TestЧеловечныеПодписи:
    def test_команда_показывается_целиком_если_короткая(self) -> None:
        assert brain.humanize_tool("Bash", {"command": "ls -la"}) == "ls -la"

    def test_длинный_скрипт_называется_по_смыслу(self) -> None:
        команда = "python3 -c 'import sys\\n" + "print(1)\\n" * 20 + "'"
        assert brain.humanize_tool("Bash", {"command": команда}) == "Считаю в Python"

    def test_описание_важнее_команды(self) -> None:
        got = brain.humanize_tool("Bash", {"command": "rm -rf /tmp/x", "description": "Убираю мусор"})
        assert got == "Убираю мусор"

    def test_английская_подпись_не_попадает_на_русский_островок(self, monkeypatch) -> None:
        """20 дек. на карточке стояло «Look at why Spectacle was excluded and the journal's tail»."""
        monkeypatch.setattr(brain, "lang", lambda: "ru")
        команда = {"command": "cd /home/x; git show 96633e3", "description": "Look at why Spectacle was excluded"}
        assert brain.humanize_tool("Bash", команда) == "Гит"
        assert brain.humanize_tool("Bash", {"command": "foo", "description": "Run foo"}) == "Выполняю команду"
        assert "Find" not in brain.humanize_tool("Task", {"description": "Find the bug"})
        monkeypatch.setattr(brain, "lang", lambda: "en")
        assert brain.humanize_tool("Bash", команда) == "Look at why Spectacle was excluded"

    def test_одобрение_видит_команду_как_есть(self) -> None:
        """В запросе разрешения нельзя подменять команду красивым названием."""
        команда = "sudo dnf remove firefox"
        assert команда in brain.describe_tool("Bash", {"command": команда})

    def test_длинная_строка_обрезается_одной_строкой(self) -> None:
        got = brain.one_line("а\nб\nв" + "г" * 200)
        assert "\n" not in got and got.endswith("…") and len(got) <= 90


class TestДумаетБесконечно:
    """7 октября: голос жил в одном разговоре весь день, история дорастала до окна, и Claude Code
    перед ответом молча сжимал её по 40 секунд — «говорю, а он думает бесконечно и не отвечает»."""

    @staticmethod
    def _мозг(**brain_cfg):
        async def _nop(*a, **k):
            return None
        cfg = {"brain": {"context_window": 80_000, "fresh_after_minutes": 20, **brain_cfg}}
        return brain.Brain(cfg, _nop, _nop, _nop)

    def test_разросшаяся_история_начинается_заново(self) -> None:
        м = self._мозг()
        м._last_active, м._context = brain.time.monotonic(), 70_000
        assert м.stale()

    def test_после_паузы_заново(self) -> None:
        м = self._мозг()
        м._last_active, м._context = brain.time.monotonic() - 21 * 60, 5_000
        assert м.stale()

    def test_живой_короткий_разговор_продолжается(self) -> None:
        """Иначе «а теперь потише» после «включи музыку» потеряло бы, о чём речь."""
        м = self._мозг()
        м._last_active, м._context = brain.time.monotonic() - 60, 20_000
        assert not м.stale()

    def test_первый_ход_и_выключенный_порог(self) -> None:
        assert not self._мозг().stale()
        м = self._мозг(fresh_after_minutes=0)
        м._last_active, м._context = 1.0, 79_000
        assert not м.stale()
