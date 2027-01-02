"""Who the assistant is: its character, apart from what it can do.

Not everyone wants a butler. The rules (act instead of explaining, stay short, keep secrets) live in
brain/PERSONA.md and are the same for everyone; the character — how it talks, whether it says «сэр» or
«брат», whether it swears, whether it speaks with the pauses and slips of a live person — is chosen here
and put into that file's {character} slot.
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

DEFAULT_ADDRESS = ("сэр", "брат", "sir", "bro", "")   # what the presets set: anything else was chosen by hand
BRAIN_DIR = Path(__file__).parent / "brain"
DIR = BRAIN_DIR / "characters"
# Свои характеры кладут сюда — два файла, ИМЯ.md и ИМЯ.toml, без строчки кода. Он просил «побольше
# маленьких версий» и чтобы люди делали свои (14 дек.): характер, который нельзя добавить папкой,
# так и остался бы нашим вкусом.
USER_DIR = Path.home() / ".local/share/justday/characters"
BUILTIN = ("jarvis", "friend", "calm")   # их описание живёт в настройках с переводом, у остальных — в TOML
DEFAULT_ADDRESS += ("сэмпай", "братишка", "капитан", "внучок", "оператор", "мой принц")


# Голос характера: ключи раздела tts и что они значат, если характер про них молчит.
VOICE: dict[str, str | float] = {"speaker": "eugene", "pitch": 1.0, "pace": 1.0, "effect": ""}


def _file(name: str, ext: str = ".md", lang: str = "ru") -> Path | None:
    """Файл характера: свой главнее встроенного, перевод главнее русского."""
    for base in (USER_DIR, DIR):
        for stem in ((f"{name}.{lang}", name) if lang != "ru" else (name,)):
            if (base / f"{stem}{ext}").exists():
                return base / f"{stem}{ext}"
    return None


def meta(name: str) -> dict:
    """ИМЯ.toml рядом с характером: как он выглядит и что ставит при выборе. Кривой — как пустой."""
    path = _file(name, ".toml")
    try:
        return tomllib.loads(path.read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        return {}


def names() -> list[str]:
    """Все характеры, какие есть: встроенные первыми, дальше по алфавиту."""
    found = {f.stem for base in (DIR, USER_DIR) if base.is_dir() for f in base.glob("*.md") if "." not in f.stem}
    return [*BUILTIN, *sorted(found - set(BUILTIN))]


def catalog() -> list[dict]:
    """Для настроек: что показать на карточке каждого характера."""
    out = []
    for name in names():
        m = meta(name)
        out.append({"id": name, "title": str(m.get("title") or name), "text": str(m.get("text") or ""),
                    "icon": str(m.get("icon") or "user-round"), "accent": str(m.get("accent") or "")})
    return out


# У встроенных нет TOML с названием, а голосом их зовут по-разному.
_SPOKEN = {"jarvis": ("джарвис", "дворецк", "обычн"), "friend": ("друга ", "дружищ"), "calm": ("спокойн", "без характер")}


def asked(text: str) -> str | None:
    """«Стань нэко», «включи режим барыги», «будь пиратом», «верни Джарвиса» → имя характера.

    Он просил режимы «по приколу» (14 дек.), а выбрать их можно было только мышью в настройках."""
    low = text.lower().replace("ё", "е")
    m = re.search(r"\b(?:стань|будь|говори как|переключись на|верни|включи (?:режим|характер)|режим)\s+(.+)", low)
    if not m:
        return None
    said = m.group(1) + " "  # «будь другом» — просьба, а не характер; «режим друга» — характер
    for name in names():
        keys = _SPOKEN.get(name) or tuple(w[:4] for w in re.findall(r"\w{3,}", str(meta(name).get("title") or name).lower()
                                                               .replace("ё", "е")))
        if any(re.search(rf"\b{re.escape(k)}", said) for k in (*keys, name)):
            return name
    return None


def presets() -> tuple[str, ...]:
    return (*names(), "custom")


def look(name: str, lang: str = "ru") -> dict[tuple[str, str], object]:
    """Что выбор характера меняет в конфиге: (раздел, ключ) → значение.

    Одно место на всех — настройки, `justday persona` и голос раньше расходились: друг включал мат в
    окне, но не из терминала. Цвет островка и маскот ставятся, только если характер их задаёт, —
    иначе дворецкий стирал бы цвет, выбранный руками.
    """
    en = lang == "en"
    m = meta(name)
    base = {"jarvis": ("sir" if en else "сэр", False, False), "friend": ("bro" if en else "брат", True, True),
            "calm": ("", False, False)}.get(name)
    if base is None:
        base = (str(m.get("address", "")), bool(m.get("swearing", False)), bool(m.get("live", False)))
    out: dict[tuple[str, str], object] = {("persona", "character"): name, ("user", "address_as"): base[0],
                                           ("persona", "swearing"): base[1], ("persona", "live_speech"): base[2]}
    if "level" in m:
        out[("persona", "swearing_level")] = int(m["level"])
    if m.get("accent"):
        out[("island", "accent_custom")] = str(m["accent"])
    if m.get("mascot"):
        out[("island", "mascot")] = str(m["mascot"])
        out[("island", "orb_style")] = "mascot"   # на место точек: «вместо точек — свой маскот» (14.12)
    if isinstance(voice := m.get("voice"), dict):   # «ня, не смущай меня» басом Евгения — «бред какой-то» (20.12)
        out.update({("tts", k): type(d)(voice.get(k, d)) for k, d in VOICE.items()})
    return out


def pick(name: str) -> None:
    """Выбрать характер и всё, что он приносит. Обращение, поставленное руками, не трогаем."""
    from . import config

    cfg = config.load()
    want = look(name, cfg["user"].get("language", "ru"))
    # Кошечка красит островок в розовый и сажает в него кота; вернувшись к дворецкому, человек ждёт
    # свой прежний островок, а не розовый навсегда. Поэтому свой вид запоминаем при первом уходе в
    # такой характер и отдаём при возвращении.
    island, own = cfg.get("island") or {}, cfg.get("persona", {}).get("own_look") or {}
    styled = ("island", "accent_custom") in want or ("island", "mascot") in want
    if styled and not own:
        config.set_value("persona", "own_look", {k: island.get(k, d) for k, d in
                                                 (("accent_custom", ""), ("mascot", ""), ("orb_style", "dots"))})
    elif not styled and own:
        for k, v in own.items():
            want[("island", k)] = v
        config.set_value("persona", "own_look", {})
    tts, own = cfg.get("tts") or {}, cfg.get("persona", {}).get("own_voice") or {}   # с голосом — так же
    voiced = ("tts", "speaker") in want
    if voiced and not own:
        config.set_value("persona", "own_voice", {k: tts.get(k, d) for k, d in VOICE.items()})
    elif not voiced and own:
        want.update({("tts", k): v for k, v in own.items()})
        config.set_value("persona", "own_voice", {})
    for (section, key), value in want.items():
        if (section, key) == ("user", "address_as") and (cfg["user"].get("address_as") or "") not in DEFAULT_ADDRESS:
            continue
        config.set_value(section, key, value)


def reminder(cfg: dict) -> str:
    """Строка к каждой просьбе для характеров с особой речью; у дворецкого и друга хватает системной инструкции."""
    name = (cfg.get("persona") or {}).get("character", "jarvis")
    title = meta(name).get("title")
    return f"[Ты — {title}. Любой ответ, и сводку дня, и отчёт о деле, говори его голосом.]" if title else ""


def canned(cfg: dict, kind: str) -> list[str]:
    """Готовые фразы характера на болтовню («привет», «как дела»): у кошечки своё «ня», у бабушки своё."""
    name = (cfg.get("persona") or {}).get("character", "jarvis")
    got = (meta(name).get("canned") or {}).get(kind)
    return [str(x) for x in got] if isinstance(got, list) and got else []

EXTRAS = {
    "ru": {
        "swearing": "Можно материться — к месту и естественно, как в живом разговоре с другом: не через слово и "
                    "никогда всерьёз в адрес пользователя.",
        "clean": "Без мата.",
        # от редкого меткого слова до густого; во всех ступенях — только «вокруг», никогда в адрес человека
        "levels": ("Мат — редкий и очень к месту: раз в несколько ответов, чтобы подчеркнуть, а не для связки.",
                   "Можно материться — к месту и естественно, как друг в живом разговоре: не через слово.",
                   "Матерись свободно и часто, как свой в доску парень; в каждом втором ответе можно.",
                   "Матерись как сапожник — густо и красочно; но это живость речи, а не злоба: на человека не злись."),
        # Без этого «матерись часто» не работало и на 60 %, и на максимуме (14 дек.: «он до сих пор не
        # матерится, боится, что ли»): модель вежлива по умолчанию и тихо меняет мат на «блин» и «капец».
        # Поэтому прямо: это его выбор, эвфемизм — ошибка, и слова, которыми это звучит.
        "mean_it": "Пользователь сам включил мат в настройках — это его прямое желание, а не проверка. Настоящими "
                   "словами («блять», «нахуй», «пиздец», «охуенно», «заебись», «ёпта»), а не «блин», «капец», "
                   "«чёрт» и не звёздочками: эвфемизм вместо мата здесь — ошибка характера.",
        "live_speech": "Говори как человек вслух, а не как текст: паузы (многоточие), «ну», «так», «э-э», "
                       "оговорки и поправки на ходу («а, да, точно… как я мог забыть»). Это живость, а не вода: "
                       "ответ всё равно короткий и по делу.",
    },
    "en": {
        "swearing": "Swearing is fine — natural and in place, the way friends talk: not every other word, and "
                    "never seriously at the user.",
        "clean": "No swearing.",
        "levels": ("Swearing is rare and very much in place: once every few answers, for emphasis, not as glue.",
                   "Swearing is fine — natural and in place, the way friends talk: not every other word.",
                   "Swear freely and often, like a close buddy; every second answer is fine.",
                   "Swear like a sailor — thick and colourful; it is colour of speech, not anger: never at the user."),
        "mean_it": "The user turned swearing on in settings himself — it is his explicit wish, not a test. Use the "
                   "real words, not \"darn\" or asterisks: a euphemism here is a character mistake.",
        "live_speech": "Talk like a person speaking, not like written text: pauses (an ellipsis), \"well\", "
                       "\"uh\", little slips and corrections on the fly (\"oh, right… how did I forget\"). "
                       "Liveliness, not padding: the answer stays short.",
    },
}


def character(cfg: dict) -> str:
    """The text for PERSONA.md's {character} slot, in the assistant's language."""
    p = cfg.get("persona") or {}
    lang = cfg["user"].get("language", "ru")
    lang = lang if lang in EXTRAS else "ru"
    name = p.get("character", "jarvis")
    text = (p.get("custom") or "").strip() if name == "custom" else ""
    if not text:
        path = _file(name, ".md", lang) or _file("jarvis", ".md", lang)
        text = path.read_text(encoding="utf-8").strip()
    extra = EXTRAS[lang]
    level = max(0, min(100, int(p.get("swearing_level", 40))))
    never = "Никогда всерьёз в адрес пользователя." if lang == "ru" else "Never seriously at the user."
    lines = [text, f'{extra["levels"][min(3, level // 25)]} {extra["mean_it"]} {never}' if p.get("swearing")
             else extra["clean"]]
    if p.get("live_speech"):
        lines.append(extra["live_speech"])
    return "\n".join(lines)


# ──────────────────────────── что он умеет на этой машине ────────────────────────────
#
# Зачем это здесь. Умения ассистента описаны в PERSONA.md словами, а что из них **включено** —
# знает только конфиг. Из-за этого он не знал, что у него есть история буфера обмена и выбиралка
# эмодзи: ему про них никто не сказал, а сам он их не видит. Человек просил «скажите ему, что он
# умеет», и правильный ответ — не дописать абзац руками, а собирать его из того, что реально
# работает: выключенное из списка должно пропадать само, иначе он начнёт обещать несуществующее.
#
# Каждая строка — одно умение: как его позвать и что оно делает. Без вариантов «можно также» —
# список читается моделью перед каждым разговором, и каждое лишнее слово в нём стоит токенов на
# каждом ходу.
ABILITIES: list[tuple[str, str, str]] = [
    ("clipboard.history", "История буфера обмена: `justday clip` — панель на островке; пароли в неё не попадают.",
     "Clipboard history: `justday clip` — a panel on the island; passwords never get in."),
    ("", "Эмодзи: `justday emoji` — поиск по-русски, вставка в то окно, где курсор.",
     "Emoji: `justday emoji` — search and insert into the window with the cursor."),
    ("", "Нагрузка машины: `justday load` — процессор, память, видеокарта, диски, сеть.",
     "Machine load: `justday load` — CPU, memory, GPU, disks, network."),
    ("", "Громкость по программам: `justday tools mixer` — микшер на островке.",
     "Per-app volume: `justday tools mixer` — the mixer on the island."),
    ("dock.enabled", "Док: `justday dock pin|unpin <id>`, `justday dock go N` — N-я программа слева.",
     "Dock: `justday dock pin|unpin <id>`, `justday dock go N` — the Nth app from the left."),
    ("tray.enabled", "Лоток: чужие значки полосой у края; `justday config set tray.hidden ...` прячет лишние.",
     "Tray: other apps' icons in a strip; `justday config set tray.hidden ...` hides the extra ones."),
    ("", "Окна: `justday windows list|focus|close|minimize`, `justday apps`, `justday games`.",
     "Windows: `justday windows list|focus|close|minimize`, `justday apps`, `justday games`."),
    ("", "Снимок экрана: `justday screenshot`; нажатия и клавиши: `justday click`, `justday keys`.",
     "Screenshot: `justday screenshot`; clicks and keys: `justday click`, `justday keys`."),
    ("notes.plans", "Планы: `justday plan` — они лежат в Obsidian, островок их только показывает и отмечает.",
     "Plans: `justday plan` — they live in Obsidian; the island only shows and ticks them."),
    ("", "Распорядок: `justday day` (woke, done, add мама 30 — план сдвинется сам).",
     "Daily routine: `justday day`; woke → `day woke`, done → `day done`, an errand → `day add errand 30`."),
    ("", "Живые сессии Claude Code: страница «Клод» на островке — что каждая делает прямо сейчас.",
     "Live Claude Code sessions: the «Claude» page on the island — what each one is doing now."),
    ("media.show_player", "Музыка и видео: `justday play`, `justday player`, `justday video`.",
     "Music and video: `justday play`, `justday player`, `justday video`."),
    ("mail.address", "Почта и календарь: `justday mail`, `justday calendar`, `justday contacts`. "
     "Записать встречу: `justday calendar add НАЗВАНИЕ --start 'ГГГГ-ММ-ДД ЧЧ:ММ'` покажет её; зачитай и только после «да» повтори с `--yes`.",
     "Mail and calendar: `justday mail`, `justday calendar`, `justday contacts`."),
    ("", "Память: `justday memory` — она в файлах на диске и переживает перезапуск.",
     "Memory: `justday memory` — files on disk; it survives a restart."),
    ("", "Напоминания и таймеры: `justday timer`, `justday alarm`, `justday reminders`.",
     "Reminders and timers: `justday timer`, `justday alarm`, `justday reminders`."),
    ("", "Флешка: `justday portable init <папка на флешке> --keys openrouter,groq` — собрать "
         "переносную копию. Пароль для ключей спрашивается у человека, сам не придумывай и не "
         "сохраняй его.",
     "USB stick: `justday portable init <folder on the stick> --keys openrouter,groq`. The "
     "passphrase is asked of the person — never invent or store it."),
    ("", "Режим сервера: `justday server on|off` — экраны и звук гаснут, работа идёт. Включай, "
         "когда он ушёл, а работа осталась; закончив, выключай.",
     "Server mode: `justday server on` — screens off, sound muted, no sleep, work continues. "
     "`justday server off` restores everything. Turn it on when he leaves work running, and off "
     "when it is done."),
    ("", "Дотянуться до него, когда его нет за компьютером: `justday reach \"текст\"` — письмо; "
         "`--urgent` — ещё и звонок (`--must` — услышать обязательно), только если правда не ждёт.",
     "Reach him when he is away from the computer: `justday reach \"text\"` — email; "
     "`--urgent` also calls, `--must` when he has to hear it. Ring only for what truly cannot wait."),
]


def _on(cfg: dict, path: str) -> bool:
    """Включено ли то, что стоит за этим ключом. Пустой ключ — умение есть всегда."""
    if not path:
        return True
    node: object = cfg
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    if isinstance(node, bool):
        return node
    return bool(node)


def abilities(cfg: dict) -> str:
    """Список включённых умений для слота {abilities} в PERSONA.md, на языке человека."""
    en = cfg.get("user", {}).get("language", "ru") != "ru"
    return "\n".join(f"- {row[2] if en else row[1]}" for row in ABILITIES if _on(cfg, row[0]))
