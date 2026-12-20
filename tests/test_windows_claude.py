"""20 дек.: «почему Claude там не предложил?» — знакомство на Windows знало только бесплатные ключи."""
import asyncio
import types

from justday import commands, config, daemon, manage


def test_one_button_installs_claude_and_signs_in():
    """Без Claude Code кнопка отвечала «на Windows этого пока нет»."""
    line = commands.CommandsMixin._claude_console(None)
    assert line.index("claude.ai/install.ps1") < line.index("auth login")
    assert "ExecutionPolicy" not in line
    assert "install.ps1" not in commands.CommandsMixin._claude_console(r"C:\x y\claude.exe")


def test_claude_without_sign_in_left_him_without_a_brain(monkeypatch):
    """Claude Code поставлен, вход брошен на полпути: отвечать должна бесплатная модель."""
    monkeypatch.setattr(config, "WINDOWS", True)
    monkeypatch.setattr(daemon.shutil, "which", lambda _: "claude.exe")
    d = types.SimpleNamespace(cfg={"brain": {"claude_cli": "claude", "provider": "claude"}}, _claude_ready=False)
    signed = False
    monkeypatch.setattr(manage, "claude_signed_in", lambda: signed)
    ask = lambda: asyncio.run(daemon.Daemon._no_claude(d))  # noqa: E731
    assert ask()
    signed = True
    assert not ask()
