"""Оболочка: чёрное окно OpenCode с нашим рулём.

Своего окна мы не писали. OpenCode уже такой, какой нужен, и умеет говорить с десятком
поставщиков; наше здесь — роутер: кто отвечает, когда меняется и что делать, когда у него
кончился лимит. Роутер живёт плагином (`shell/opencode/justday-ladder.js`), а эта команда его
ставит на место и запускает окно.

Ключи. В настройках OpenCode им не место: это обычный файл, который читается кем угодно и уезжает
в чужие руки вместе с резервной копией. Поэтому ключи лежат в связке ключей рабочего стола, а
сюда попадают переменными окружения — только дочернему процессу и только на время его жизни.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from . import config, providers

# Поставщик → как его ключ называется у нас в связке и как его ждёт OpenCode.
#
# anthropic здесь тоже есть, но только как ключ API. Войти в оболочку подпиской Claude нельзя:
# с февраля 2026 Anthropic разрешает такой вход только своим Claude Code и claude.ai, а с апреля
# закрывает его и технически. Подписка остаётся там, где она разрешена, — в самом Claude Code,
# которым и думает сам Джарвис.
# opencode/openai: вход через OAuth (ChatGPT Go), не через API-ключ. Проверка reachable
# смотрит auth.json (logged_in) и наличие opencode CLI.
KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openrouter": "OPENROUTER_API_KEY",
        "groq": "GROQ_API_KEY", "nvidia": "NVIDIA_API_KEY", "cloudflare": "CLOUDFLARE_API_KEY",
        "openai": "OPENAI_API_KEY", "opencode": "OPENCODE_API_KEY"}
AUTH = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "opencode" / "auth.json"
LOCAL = {"ollama", "lmstudio", "llamacpp", "local"}
CONF_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "opencode"
PLUGIN = CONF_DIR / "plugin" / "justday-ladder.js"
LADDER = CONF_DIR / "justday-ladder.json"
SETTINGS = CONF_DIR / "opencode.json"
RULES = CONF_DIR / "ПРАВИЛА.md"
CLAUDE_HOME = Path.home() / ".claude"

# Роутер оболочки один на весь проект: `terminal.ladder` в config.toml. Сюда его переносит `ensure()`;
# своего перечня моделей у плагина больше нет (раньше их было четыре — в конфиге, здесь, в умолчаниях
# плагина и в json рядом, — и они расходились: см. Р-60 ревизии). Эта ступень — только на случай, когда
# в конфиге нет ни одной ступени оболочки: местная модель, которой не нужен ни вход, ни интернет.
DEFAULT_LADDER = {
    "ladder": ["ollama/qwen3.5:9b"],
    "tiny": "",
    "probeMinutes": 15,
    "tinyMaxChars": 80,
    "quiet": False,
}

# Переименованные модели. Поставщик на прошлогоднее имя не отвечает «такой больше нет» — он
# отвечает ошибкой, а роутер считает любую ошибку кончившимся лимитом и спускается на ступень
# ниже. Один устаревший верх — и думает кто угодно, кроме того, кем просили.
RENAMED = {
    "anthropic/claude-opus-4-5": "anthropic/claude-opus-5-5",
    "anthropic/claude-opus-4-1": "anthropic/claude-opus-5-5",
    "anthropic/claude-sonnet-4-5": "anthropic/claude-sonnet-5-5",
    "anthropic/claude-3-5-haiku": "anthropic/claude-haiku-4-5",
}


def config_rungs() -> list[str]:
    """Ступени оболочки из `terminal.ladder`: «opencode:openai/gpt-6-luna» → «openai/gpt-6-luna»."""
    rows = (config.load().get("terminal") or {}).get("ladder") or []
    return [str(r).partition(":")[2].strip() for r in rows if str(r).strip().lower().startswith("opencode:")]


def fresh(rungs: list[str]) -> list[str]:
    """Заменить переименованные модели нынешними, порядок и всё остальное не трогая."""
    out, seen = [], set()
    for rung in rungs:
        name = RENAMED.get(rung, rung)
        if name not in seen:        # после замены две ступени могут совпасть
            seen.add(name)
            out.append(name)
    return out


def source() -> Path:
    return config.REPO_DIR / "shell" / "opencode" / "justday-ladder.js"


def mcp_from_claude() -> dict:
    """Серверы MCP, настроенные в Claude Code, в том виде, который понимает оболочка.

    Переносить их руками значит однажды забыть: инструмент есть в одной оболочке и нет в другой,
    и работа в запасной оказывается хуже не из-за модели, а из-за того, что ей нечем работать.
    """
    out: dict[str, dict] = {}
    for f in (Path.home() / ".claude.json", CLAUDE_HOME / "settings.json"):
        try:
            got = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for name, srv in (got.get("mcpServers") or {}).items():
            if not isinstance(srv, dict):
                continue
            kind = str(srv.get("type") or ("local" if srv.get("command") else "remote"))
            if srv.get("url") and kind in ("http", "sse", "remote"):
                out[name] = {"type": "remote", "url": str(srv["url"]), "enabled": True}
                if srv.get("headers"):
                    out[name]["headers"] = srv["headers"]
            elif srv.get("command"):
                out[name] = {"type": "local", "enabled": True,
                             "command": [str(srv["command"]), *[str(a) for a in (srv.get("args") or [])]]}
                if srv.get("env"):
                    out[name]["environment"] = srv["env"]
    return out


def skill_paths() -> list[str]:
    """Где лежат умения: свои и те, что пришли с плагинами Claude Code.

    Пути берутся из списка установленных плагинов, а не записываются раз и навсегда: у плагина
    своя версия в пути, и обновление плагина молча оставило бы оболочку без его умений.
    """
    out = []
    own = CLAUDE_HOME / "skills"
    if own.is_dir():
        out.append(str(own))
    try:
        inst = json.loads((CLAUDE_HOME / "plugins" / "installed_plugins.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        inst = {}
    for entries in (inst.get("plugins") or {}).values():
        for e in entries if isinstance(entries, list) else []:
            got = Path(str(e.get("installPath") or "")) / "skills"
            if got.is_dir():
                out.append(str(got))
    return sorted(set(out))


def ensure() -> None:
    """Положить плагин на место, завести настройку и перенести инструменты из Claude Code."""
    PLUGIN.parent.mkdir(parents=True, exist_ok=True)
    src = source()
    if src.exists() and (not PLUGIN.exists() or PLUGIN.resolve() != src):
        PLUGIN.unlink(missing_ok=True)
        PLUGIN.symlink_to(src)
    try:
        got = json.loads(LADDER.read_text(encoding="utf-8")) if LADDER.exists() else {}
    except ValueError:
        got = {}
    if not isinstance(got, dict):
        got = {}
    want = {**DEFAULT_LADDER, **got}
    rungs = config_rungs() or want["ladder"]
    want["ladder"] = fresh([str(r) for r in rungs])
    want["tiny"] = RENAMED.get(str(want.get("tiny") or ""), want.get("tiny"))
    # Бесплатные модели самого OpenCode сюда нельзя (Р-60), а живут они недолго: «маленькой» стояла
    # fledge-alpha-free, её убрали, и каждый короткий вопрос в оболочке падал «Model not found».
    if str(want["tiny"] or "").startswith("opencode/"):
        want["tiny"] = ""
    # Таблицу «какому поставщику какой ключ» плагин берёт отсюда, а не держит свою: своя уже однажды
    # не знала про nvidia, и ступень, на которую ключ есть, считалась мёртвой.
    want["keys"], want["local"] = dict(KEYS), sorted(LOCAL)
    if want != got:
        LADDER.write_text(json.dumps(want, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    try:
        conf = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
    except ValueError:
        return          # человек правил файл руками и сломал его — чинить за него не наше дело
    conf.setdefault("$schema", "https://opencode.ai/config.json")
    # Инструменты: те же MCP и те же умения, что в Claude Code.
    mcp = dict(conf.get("mcp") or {})
    mcp.update(mcp_from_claude())
    if mcp:
        conf["mcp"] = mcp
    paths = skill_paths()
    if paths:
        skills = dict(conf.get("skills") or {})
        skills["paths"] = sorted(set([*skills.get("paths", []), *paths]))
        conf["skills"] = skills
    # Сжимать разговор, не дожидаясь, пока он упрётся в стену. Длинная сессия без сжатия
    # кончается тем, что модель помнит начало и не помнит, что делала десять минут назад.
    # NVIDIA NIM: сильные модели даром, пока хватает кредитов аккаунта. Ступень ниже подписок и
    # выше местной модели — когда лимит Клода кончился, работа продолжается, а не встаёт. Ключ
    # сюда не пишется: {env:…} подставит оболочка из связки ключей (`shell.env`).
    prov = dict(conf.get("provider") or {})
    prov.setdefault("nvidia", {
        "npm": "@ai-sdk/openai-compatible",
        "name": "NVIDIA NIM (бесплатные кредиты)",
        "options": {"baseURL": "https://integrate.api.nvidia.com/v1",
                    "apiKey": "{env:NVIDIA_API_KEY}"},
    })
    # Cloudflare Workers AI: 10 000 «нейронов» в день даром. Формат Anthropic у них есть, но этим
    # моделям он не отдаётся (400 «Anthropic Messages API is not supported»), поэтому сюда, в OpenCode,
    # а не в мозг голосового Джарвиса. Номер аккаунта — в адресе, его подставит `env()` из настроек.
    prov.setdefault("cloudflare", {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Cloudflare Workers AI (10k нейронов в день даром)",
        "options": {"baseURL": "https://api.cloudflare.com/client/v4/accounts/{env:CLOUDFLARE_ACCOUNT_ID}/ai/v1",
                    "apiKey": "{env:CLOUDFLARE_API_KEY}"},
        "models": {"@cf/openai/gpt-oss-120b": {"name": "GPT-OSS 120B"},
                   "@cf/qwen/qwen3.8-27b": {"name": "Qwen 3.8 27B"},
                   "@cf/google/gemma-4-26b-a4b-it": {"name": "Gemma 4 26B"}},
    })
    conf["provider"] = prov
    conf.setdefault("compaction", {"auto": True, "tail_turns": 15})
    # Правила: общие для всех сессий и правила самого проекта.
    want = [str(RULES), "AGENTS.md"]
    conf["instructions"] = sorted(set([*(conf.get("instructions") or []), *want]))
    # Историю своей локальной нейросети видит только она (29 дек.). Запрет ставится последним:
    # у OpenCode побеждает последнее совпавшее правило.
    perm = conf.get("permission")
    perm = dict(perm) if isinstance(perm, dict) else ({"*": perm} if perm else {})
    for tool in ("read", "edit", "glob", "grep", "list", "bash"):
        rule = perm.get(tool)
        rule = dict(rule) if isinstance(rule, dict) else ({"*": rule} if rule else {})
        rule.pop(PRIVATE_GLOB, None)
        perm[tool] = {**rule, PRIVATE_GLOB: "deny"}
    conf["permission"] = perm
    # 0600: сюда копируются env и заголовки MCP-серверов, а в них бывают токены.
    config.write_private(SETTINGS, json.dumps(conf, ensure_ascii=False, indent=2) + "\n")
    lock_private()


# Своя папка истории локальной нейросети (`config.PRIVATE_DIR`) и её двойники в профилях.
PRIVATE_GLOB = "*justday*private*"
CLAUDE_DENY = ["Read(~/.local/share/justday/private/**)", "Edit(~/.local/share/justday/private/**)",
               "Read(~/.local/share/justday-profiles/*/private/**)", "Edit(~/.local/share/justday-profiles/*/private/**)",
               "Bash(*justday*private*)"]


def lock_private() -> None:
    """Любая сессия Claude Code этого человека, даже не знающая про JustDay, не читает историю локальной."""
    f = CLAUDE_HOME / "settings.json"
    try:
        conf = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except ValueError:
        return          # сломанный руками файл не чиним
    deny = conf.setdefault("permissions", {}).setdefault("deny", [])
    if all(d in deny for d in CLAUDE_DENY):
        return
    deny += [d for d in CLAUDE_DENY if d not in deny]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(conf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def logged_in() -> set[str]:
    """Поставщики, в которые оболочка уже вошла своими средствами (`opencode auth login`)."""
    try:
        got = json.loads(AUTH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(k) for k in got} if isinstance(got, dict) else set()


def can_enter(provider: str) -> bool:
    """Есть ли чем войти к поставщику: вход оболочки, ключ в окружении или в связке, либо он местный.

    Одно решение на `terminal.reachable` и на строку про роутер при запуске: две проверки одного
    вопроса уже расходились."""
    if not provider or provider in LOCAL or provider in logged_in():
        return True
    # opencode: вход через OAuth (ChatGPT Go). Если opencode CLI установлен и в auth.json есть хоть
    # один провайдер — считаем, что войти можно (opencode сам управляет токенами).
    if provider in ("opencode", "openai"):
        return bool(shutil.which("opencode") or (Path.home() / ".opencode" / "bin" / "opencode").exists()) and bool(logged_in())
    name = KEYS.get(provider)
    # Ключ лежит и в окружении (его кладёт `justday shell`), и в связке (она всегда). Смотреть одно
    # окружение значило бы объявить мёртвой ступень, ключ к которой у человека есть.
    return bool(name and (os.environ.get(name) or providers.secret_get(provider)))


def rungs(keys: set[str] | None = None) -> dict:
    """Какие ступени роутера живые, а какие пропускаются, потому что в них нечем войти.

    Нужно для одной строки при запуске. Без неё человек видит только, что отвечает не тот, кого он
    поставил наверх, — и ищет беду в роутере, хотя беда в том, что входа нет.
    """
    try:
        got = json.loads(LADDER.read_text(encoding="utf-8"))
        all_rungs = [str(r) for r in (got.get("ladder") or [])]
    except (OSError, ValueError, AttributeError):
        all_rungs = list(DEFAULT_LADDER["ladder"])
    have = set(logged_in()) | (keys if keys is not None else {n for n in KEYS if providers.secret_get(n)})
    live = [r for r in all_rungs if r.split("/", 1)[0] in LOCAL or r.split("/", 1)[0] in have]
    return {"live": live or all_rungs, "skipped": [] if not live else [r for r in all_rungs if r not in live]}


def env() -> dict[str, str]:
    """Окружение для окна: ключи из связки, и ни одного из них на диске.

    Заодно метка `JUSTDAY_SHELL`: по ней модель внутри узнаёт, что она запущена оболочкой, а не
    разговаривает с человеком напрямую. Что из этого следует — написано в `AGENTS.md`.
    """
    out = dict(os.environ)
    out["JUSTDAY_SHELL"] = "opencode"
    account = str((config.load().get("terminal") or {}).get("cloudflare_account") or "")
    if account:
        out["CLOUDFLARE_ACCOUNT_ID"] = account
    for name, var in KEYS.items():
        got = providers.secret_get(name)
        if got:
            out[var] = got
    return out


def report(out) -> None:
    """Одна строка про роутер перед запуском окна: кто отвечает и кого пропустили."""
    have = {n for n, var in KEYS.items() if out.get(var)}
    step = rungs(have)
    print("Роутер: " + " → ".join(step["live"]))
    if step["skipped"]:
        print("Пропускаю (нечем войти): " + ", ".join(step["skipped"]))
        if any(r.startswith("anthropic/") for r in step["skipped"]):
            print("  Подписка Claude в чужих оболочках запрещена с февраля 2026 — только Claude Code\n"
                  "  и claude.ai. Для anthropic здесь нужен ключ API: justday secret set anthropic.")


def claude_answers(timeout: float = 45.0) -> bool:
    """Отвечает ли Claude Code прямо сейчас — один крошечный вопрос его же программой.

    Спрашиваем официальным `claude`: подписка разрешена только в нём, и ответ на этот вопрос
    решает, за какую оболочку человеку садиться.
    """
    from . import fallback

    cfg = config.load()
    return fallback.probe(cfg, str(cfg["brain"].get("home_provider") or "claude"), timeout=timeout)


def work(args: list[str] | None = None, *, force: str = "") -> int:
    """Сесть за работу: Claude Code, пока он отвечает, и оболочка, когда у него кончился лимит.

    Зачем это одной командой. Одной оболочкой на всё обойтись нельзя: подписка Claude работает
    только в Claude Code, а когда она кончилась, работать всё равно надо. Выбирать руками значит
    каждый раз сначала наткнуться на отказ. Поэтому выбирает команда, а человек просто садится.
    """
    cli = shutil.which("claude")
    # Без Claude Code проба тоже молчит, и человек читал «кончился лимит» там, где программы просто нет.
    if force != "shell" and not cli:
        print("Claude Code не установлен — открываю оболочку.")
    elif force != "shell" and (force == "claude" or claude_answers()):
        print("Claude отвечает — работаем в Claude Code.")
        os.execve(cli, [cli, *(args or [])], dict(os.environ))
        return 0
    else:
        print("У Claude кончился лимит (или он не отвечает) — открываю оболочку.\n"
              "Прочитай ПЕРЕДАЧА.md: там что делалось до тебя и что дальше.")
    return run(args)


def run(args: list[str] | None = None) -> int:
    ensure()
    cli = shutil.which("opencode") or str(Path.home() / ".local" / "bin" / "opencode")
    if not Path(cli).exists():
        print("OpenCode не установлен: npm install -g opencode-ai")
        return 1
    out = env()
    report(out)
    os.execve(cli, [cli, *(args or [])], out)
    return 0        # сюда не возвращаются
