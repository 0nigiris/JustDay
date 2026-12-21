

def test_команда_в_фигурных_скобках_ломала_проверку_разрешения():
    """18–20 дек. три команды Джарвиса упали с «list index out of range» ещё до вопроса человеку:
    `{ …; }` и `x=$(…)` оставляли пустую команду. Теперь разбираются, а опасное внутри по-прежнему видно."""
    from justday import providers
    for cmd in ["{ echo a; echo b; } | cat", "{\necho x; ls; }", "set -u; b=$(du -sh ~/.cache | cut -f1)\necho $b", "x=$(a)"]:
        providers.risky("Bash", {"command": cmd}, [])
        providers.all_allowed("Bash", {"command": cmd}, ["Bash(echo:*)"])
    assert providers.all_allowed("Bash", {"command": "{ echo a; ls; }"}, ["Bash(echo:*)", "Bash(ls:*)"])
    assert not providers.all_allowed("Bash", {"command": "{ echo a; rm -rf ~; }"}, ["Bash(echo:*)"])
