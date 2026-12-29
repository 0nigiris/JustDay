"""JustDay's own player: YouTube (yt-dlp) → a file on disk → mpv, shown live on the Dynamic Island.

Music: the song is found on YouTube, its audio is downloaded to ~/Music/JustDay/YouTube (the next time it plays
from disk, even offline) and plays in a background mpv — a systemd user unit (`justday-player`), so music keeps
playing when the daemon restarts. The daemon talks to it over mpv's JSON IPC socket.
Video: on the YouTube page in the browser, in a separate mpv window (streamed), or inside the island
(downloaded ≤720p, played by the island itself).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from . import config, desktop, palette
from .aio import spawn
from .desktop import detached

log = logging.getLogger("justday.media")

SOCK = config.RUNTIME_DIR / "justday-player.sock"
VIDEO_SOCK = config.RUNTIME_DIR / "justday-video.sock"
UNIT = "justday-player"
# На Windows у mpv вместо unix-сокета именованный канал, а службы systemd нет: mpv живёт отсоединённым процессом.
PIPE = r"\\.\pipe\justday-player"
INDEX = config.STATE_DIR / "media.json"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", config.HOME / ".cache")) / "justday"
THUMBS = CACHE / "thumbs"
VIDEO_CACHE = CACHE / "video"
VIDEO_CACHE_BYTES = 3 * 1024 ** 3  # island videos are a cache: the oldest go past 3 GB

WHERE = ("island", "window", "browser")

# ───────────── recognising a request without the brain ─────────────
_NAME = re.compile(r"^[\s,.!?]*(джарвис|jarvis|justday|джастдей)[\s,.!?]*", re.I)
_PLAY = re.compile(
    r"^(?:включи|поставь|вруби|запусти|сыграй|проиграй|play|put on)\s+(?:мне\s+|me\s+)?"
    r"(?:песню|песенку|трек|музыку|song|track|music)\s+(?:(?:от|группы|исполнителя|by)\s+)?(?P<q>.+)$", re.I)
_VIDEO = re.compile(
    r"^(?:включи|поставь|покажи|запусти|открой|play|show|put on)\s+(?:мне\s+|me\s+)?"
    r"(?:(?:рандомн\w+|случайн\w+|какое-нибудь|какой-нибудь|любое|random|any)\s+)?"
    r"(?:видео|видос\w*|ролик|клип|video|clip)\s+"
    r"(?:(?:про|о|об|с|по|от|у|about|of|with|from|by)\s+)?(?P<q>.+)$", re.I)
# "рандомное видео от Марка Робера": the daemon picks one itself instead of the model scripting a choice
_RANDOM = re.compile(r"\b(рандомн\w+|случайн\w+|какое-нибудь|какой-нибудь|любое|наугад|random|any)\b", re.I)
# "моё видео", "которое я записал", "последнее" — a local file: that is the brain's job
_LOCAL = re.compile(r"\b(мо[йеёиюя]\w*|котор\w+|последн\w+|вчерашн\w+|записал\w*|скачанн\w+|папк\w+|диск\w*|файл\w*|"
                    r"компьютер\w*|рабоч\w+ стол\w*|my|which|last|recorded|downloaded|folder|file)\b", re.I)


# «включи мою музыку» — what is already on disk: the one request that works with no network at all
_LIBRARY = re.compile(r"^(?:включи|поставь|вруби|запусти|сыграй|play|put on)\s+"
                      r"(?:мне\s+|me\s+)?(?:мою|мой|моё|мои|свою|свой|нашу|любимую|любимое|my|our|some)?\s*"
                      r"(?:музыку|песни|плейлист|фонотеку|что-нибудь|что нибудь|поток|волну|"
                      r"music|songs|playlist|something|anything)$", re.I)


# «включи видео про кота в островке» — место названо прямо в просьбе, спрашивать нечего.
# Только явные обороты: «тут», «здесь» и «плеер» сами по себе слишком часто часть названия.
_WHERE_ASKED: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("browser", re.compile(r"\b(?:в|во|на)\s+(?:браузер\w*|ютуб\w*|youtube|хром\w*|firefox|сайте)\b"
                           r"|\bin\s+(?:the\s+)?browser\b|\bon\s+youtube\b", re.I)),
    ("window", re.compile(r"\b(?:в|во)\s+(?:отдельн\w+\s+)?(?:окне|окошке|плеере)\b|\bотдельным окном\b"
                          r"|\bво весь экран\b|\bin\s+(?:a|its own)\s+window\b|\bfullscreen\b", re.I)),
    # «на острове» — это про географию («выживание на острове»), а не про остров сверху экрана
    ("island", re.compile(r"\bостровк\w+\b|\bв\s+остров\w*\b|\bin\s+the\s+island\b", re.I)),
)


def where_asked(text: str) -> tuple[str, str]:
    """("island" | "window" | "browser" | "", фраза без слов о месте) — где человек попросил включить."""
    for where, rx in _WHERE_ASKED:
        if rx.search(text):
            rest = re.sub(r"\s+", " ", rx.sub(" ", text)).strip(" ,.«»\"'")
            return where, rest
    return "", text.strip()


# ───────────── музыка так, как он говорит ─────────────
# Он не обязан знать, какие слова мы считаем командой: «врубай», «музончик давай», «Пошлая Молли»
# — всё это музыка. Цена ошибки несимметрична: не узнать — лишние секунды и лимит, а принять
# «включи свет» за музыку — громкий промах («я просил свет, а он врубил музыку»). Поэтому
# исключения проверяются раньше всего остального.
_V_ANY = (r"включи|включай|врубай|врубани|вруби|врубите|запусти|запускай|запили|давай|дай|поставь|поставьте|"
          r"играй|сыграй|проиграй|замути|зафигачь|заведи|play|put on")
_V_SURE = r"поставь|поставьте|играй|сыграй|проиграй|запили|замути|зафигачь|заведи|play|put on"
_V_BARE = r"включи|включай|врубай|врубани|вруби|врубите|запусти|запускай|давай|запили|играй|погнали|поехали"
_NOUN = (r"(?:музык\w*|музон\w*|музл\w*|музычк\w*|песн\w*|песен\w*|трек\w*|плейлист\w*|фонотек\w*|"
         r"что нибудь|че нибудь|чё нибудь|что то|music|songs?|tracks?|playlist|something|anything)")
_ADJ = r"(?:мою |мои |свою |свои |нашу |любимую |любимое |какую нибудь |какое нибудь |любую |просто |немного |чуть чуть |хорошую |норм |нормальную |нормальной )"
# «включи музыку, любую», «включи что-нибудь послушать», «музыку включи» — просьба без выбора.
# Беда 21 дек.: «просто включи любую музыку», «что угодно, вообще похрен», «то, что мне нравится» уходили мозгу,
# и он ставил «хиты 2026». Все они значат одно: его музыку.
_PFIG = r"(?: вообще)?(?: похрен| пофиг| все равно)?(?: какую| какое| что)?"
_ANY_TAIL = (r"(?:любую|любое|любой|какую нибудь|какое нибудь|что угодно|на выбор|на твой вкус|послушать|"
             r"нормальн\w*|что нибудь нормальное|(?:то )?что (?:я )?(?:люблю|нравится)|под настроение|"
             r"(?:вообще )?(?:похрен|пофиг|все равно)(?: какую| какое| что)?)" + _PFIG)
_FILLER = re.compile(r"\b(пожалуйста|плиз|пж|ка|ну|мне|нам|щас|сейчас|быстро|быстренько|тогда|уже|тут|please)\b")
_NOT_MUSIC = re.compile(
    r"\b(свет\w*|ламп\w*|люстр\w*|подсветк\w*|телевизор\w*|телик\w*|тв|будильник\w*|таймер\w*|секундомер\w*|"
    r"напомин\w*|зарядк\w*|кондиционер\w*|вентилятор\w*|обогрев\w*|чайник\w*|плит\w*|духовк\w*|компьютер\w*|"
    r"экран\w*|монитор\w*|интернет\w*|вайфай|wifi|блютуз\w*|bluetooth|звук\w*|голос\w*|громкост\w*|яркост\w*|"
    r"погромч\w*|потиш\w*|громч\w*|тише|фильм\w*|сериал\w*|видео|ролик\w*|клип\w*|стрим\w*|игру|игры|игре|режим\w*|тишин\w*|паузу|повтор\w*|"
    r"заметк\w*|встреч\w*|календар\w*|температур\w*|градус\w*)\b"
    rf"|^(?:{_V_ANY})\s+(?:на|в|во|для|у|с|за|по|к)\s")
# Это вопрос или другая просьба, а не название песни.
_ASKING = re.compile(r"^(что|как|кто|где|когда|почему|зачем|сколько|какой|какая|какое|какие|покажи|расскажи|найди|"
                     r"открой|закрой|скажи|напиши|сделай|отправь|позвони|удали|перейди|прочитай|посмотри)\b")


def _say(text: str) -> str:
    t = _NAME.sub("", text.strip()).lower().replace("ё", "е")
    t = re.sub(r"[^\w\s]|_", " ", t)
    return re.sub(r"\s+", " ", _FILLER.sub(" ", t)).strip()


def _words(s: str) -> set[str]:
    return {w for w in re.sub(r"[^\w\s]", " ", s.lower().replace("ё", "е")).split() if len(w) > 1}


def _sure_local(query: str) -> bool:
    """Скачанный трек, про который сказано почти дословно — название или исполнитель, а не случайное слово.

    `find_local` засчитывает любое вхождение («да» лежит внутри «дарвин»), для включения без
    команды этого мало: проверяем ещё, что сказанные слова покрывают название или исполнителя.
    """
    if len(query) < 4:
        return False
    hit = find_local(query, limit=1)
    if not hit or hit[0]["score"] < 0.95:
        return False
    say = _words(query)
    say |= {"".join(_TR.get(c, c) for c in w) for w in say}
    for field in (hit[0].get("title", ""), hit[0].get("artist", "")):
        have = _words(field)
        have_tr = {"".join(_TR.get(c, c) for c in w) for w in have}
        for variant in (have, have_tr):
            if variant and len(variant & say) / len(variant) >= 0.6:
                return True
    return False


def _is_app(q: str) -> bool:
    """«Включи дискорд» — это программа, а не трек: мгновенный путь программ срабатывает следом."""
    from . import fastpath
    try:
        return fastpath._app(q) is not None or q in fastpath.SITES
    except Exception:
        return False


def _looks_like_name(raw_rest: str) -> bool:
    """Названием-исполнителем «поставь Пошлая Молли» выглядит то, что Whisper написал с большой буквы,
    латиницей или через тире; «поставь чай» — нет. Без этого любое «поставь …» уходило бы в поиск."""
    return bool(re.search(r"[a-z]", raw_rest, re.I) or re.search(r"[—–]", raw_rest)
                or any(w[:1].isupper() for w in raw_rest.split()))


def live_music(text: str) -> tuple[str, str] | None:
    """("library", "") | ("music", запрос) | None — музыка ли это, как говорят люди.

    Что принимается: «врубай», «включи», «музончик давай», «можно музычку», «поставь Nirvana»,
    «Кино — Группа крови», название скачанного трека без единого слова-команды.
    Что нет: «включи свет», «поставь будильник на семь», «поставь на зарядку», «включи телевизор».
    """
    raw = _NAME.sub("", text.strip()).strip().rstrip(".!?…")
    # «Теперь запускай Absolute Zero» — продолжение разговора; с «теперь» впереди фраза не
    # узнавалась и уходила к мозгу на три секунды. Снимаем только в начале: в названии оно нужно.
    t = re.sub(r"^(?:а |и )?(?:теперь|потом|затем|следом|просто|блин|короче|да) (?=\S+ )", "", _say(text))
    # «Бля, ну не буквально. Просто включи любую музыку» — просьба в последней фразе, перед ней досада.
    last = re.split(r"[.!?]+\s*", text.strip().rstrip(".!?…"))[-1]
    if last != text.strip().rstrip(".!?…") and len(last.split()) >= 2:
        got = live_music(last)
        if got and got[0] == "library":
            return got
    if not t or len(t) > 120 or _NOT_MUSIC.search(t) or _ASKING.match(t):
        return None
    if re.fullmatch(_V_BARE, t) or re.fullmatch(rf"(?:{_V_ANY}) {_ANY_TAIL}", t):
        return "library", ""
    # «можно музычку», «хочу послушать музыку», «музыку давай», «какую-нибудь песню»
    u = re.sub(r"^(?:а |можно |хочу |хотим |хочется |я хочу |неплохо бы )+(?:послушать )?", "", t)
    u = re.sub(r"( давай| плиз)+$", "", u)
    if re.fullmatch(rf"(?:(?:{_V_ANY}) )?{_ADJ}{{0,2}}{_NOUN}(?: (?:{_V_ANY}))?(?: {_ANY_TAIL})?", u):
        return "library", ""
    m = re.match(rf"^(?:{_V_ANY}) {_ADJ}{{0,2}}{_NOUN} (?:(?:от|группы|исполнителя|by) )?(?P<q>.+)$", t)
    if m:
        q = m.group("q").strip()
        return ("music", q) if not _LOCAL.search(q) else None
    verb = re.match(rf"^(?P<v>{_V_ANY}) (?P<q>.+)$", t)
    if verb and not _LOCAL.search(verb.group("q")):
        q, sure = verb.group("q"), re.fullmatch(_V_SURE, verb.group("v"))
        if len(q.split()) > 6 or _is_app(q):
            return None
        raw_rest = raw.split(None, 1)[1] if len(raw.split()) > 1 else ""
        if _sure_local(q) or (sure and _looks_like_name(raw_rest)):
            return "music", q
        return None
    if not verb and len(t.split()) <= 6 and not _is_app(t) and _sure_local(t):
        return "music", t
    return None


# «включи музыку, которую ты мне включал», «верни то, что играло» (6 окт: мозг истории не видел, полез в
# память и поставил Back in Black). Нужны оба слова: повелительное и прошедшее — «что ты включал?» не просьба.
_PLAY_NOW = re.compile(rf"\b(?:{_V_ANY}|верни|вернуть)\b")
_PLAYED = re.compile(r"\b(?:включал\w*|играл\w*|слушал\w*|ставил\w*)\b")


def parse(text: str) -> tuple[str, str] | None:
    """("music" | "video" | "video_random" | "library" | "last", query) for "включи песню …", else None."""
    t = _NAME.sub("", text.strip()).strip().rstrip(".!?…")
    s = _say(t)
    if _PLAY_NOW.search(s) and _PLAYED.search(s) and not _NOT_MUSIC.search(s) and len(s.split()) <= 14:
        return "last", ""
    if _LIBRARY.match(t) and library():
        return "library", ""
    if got := live_music(t):
        if got[0] != "library" or library():
            return got
        # Скачанного нет: «включи что-нибудь» не должно уходить к мозгу на полминуты.
        # Голое «включи» без музыки в тексте — не повод искать на ютубе (тест test_music_speech).
        return None if re.fullmatch(_V_BARE, _say(t)) else ("music", "музыка подборка")
    for kind, rx in (("music", _PLAY), ("video", _VIDEO)):
        m = rx.match(t)
        if m:
            q = _RANDOM.sub(" ", m.group("q")).strip(" ,.«»\"'")
            q = re.sub(r"\s+", " ", q)
            # «включи видео в островке» — сказано только место, искать нечего: это работа модели
            if kind == "video" and not where_asked(q)[1]:
                return None
            if q and len(q) <= 120 and not _LOCAL.search(q):
                if kind == "video" and _RANDOM.search(t):
                    return "video_random", q
                return kind, q
    return None


_CONTROLS = [
    (re.compile(r"^(поставь на паузу|пауза|на паузу|стоп|стопани|хватит|тормозни|замолчи( музыка| музыку)?|останови (музыку|песню|трек)|pause( the music)?)$"), "pause"),
    (re.compile(r"^(продолжи|продолжай|играй|сними с паузы|плей|включи|включай|вруби|врубай|запусти|давай|погнали|поехали|"
                 r"включи музыку|верни музыку|resume|play|unpause)( музыку| музыка| музон| музычку)?$"), "resume"),
    (re.compile(r"^(следующ\w+|некст|дальше|скипни|скип|пропусти|переключи|другую|next|skip)( трек| песн\w+| track| song)?$"), "next"),
    (re.compile(r"^(предыдущ\w+|назад|previous)( трек| песн\w+| track| song)?$"), "prev"),
    (re.compile(r"^(выключай|вырубай|туши|(выключи|вырубай|выруби|убери|туши|stop|turn off) (музыку|музон|музычку|песню|плеер|the music|music))$"), "stop"),
    (re.compile(r"^(заново|сначала|с начала|replay|restart)( трек| песню| track| song)?$"), "restart"),
    (re.compile(r"^((выключи|убери|отключи|сними) (с )?повтор\w*|без повтора|не повторяй|repeat off|stop repeating)$"), "repeat_off"),
    (re.compile(r"^(повторяй|повтор|зацикли) (все|всё|плейлист|альбом|очередь|список)|repeat all$"), "repeat_all"),
    (re.compile(r"^((поставь |включи )?(на )?повтор\w*|повторяй|зацикли)( (эту|этот|это|песню|трек))*$|^repeat( this| one)?( song| track)?$"), "repeat_one"),
    (re.compile(r"^(выключи перемешивание|по порядку|не перемешивай|shuffle off)$"), "shuffle_off"),
    # звук как в grab: «сделай slowed», «добавь басов», «ускорь», «верни обычный звук»
    (re.compile(r"^(сделай |включи |давай )?(slowed|слоуд|слоуэд|замедли|замедленн\w*|помедленнее)( версию| звук| песню| трек)?$"), "sound_slowed"),
    (re.compile(r"^(сделай |включи |добавь |давай )?(больше )?(бас\w*|bass)( побольше)?$"), "sound_bass"),
    (re.compile(r"^(сделай |включи |давай )?(sped up|спид ап|ускорь|ускоренн\w*|побыстрее)( версию| звук| песню| трек)?$"), "sound_fast"),
    (re.compile(r"^(верни|сделай|включи) (обычный|нормальный) звук$|^(убери|выключи|сними) (эффект\w*|slowed|слоуд|бас\w*)$"), "sound_off"),
    (re.compile(r"^(включи |поставь |давай )?(радио|микс|похож\w*)( от| по| на основе| как)? (эт\w+|тако\w+)( песн\w+| трек\w*| музык\w*)?$"), "radio"),
    (re.compile(r"^(включи |поставь )?(похож\w+|такое же|такую же)( музык\w*| песн\w+)?$|^(start )?radio( from this| like this)?$"), "radio"),
    (re.compile(r"^(мне )?(нравится|люблю|лайк)( эт\w+)?( песн\w+| трек)?$|^(i )?like (this|it)( song| track)?$"), "like"),
    (re.compile(r"^(мне )?не нравится( эт\w+)?( песн\w+| трек)?$|^(больше )?не (ставь|включай) (эту|это|её|ее)( песню)?$|^dislike( this)?$"), "dislike"),
    (re.compile(r"^(перемешай|перемешать|включи перемешивание|в случайном порядке|вперемешку|shuffle( on)?)( все| всё| песни| плейлист| очередь)?$"), "shuffle_on"),
]


# «верни видео в островок» — из отдельного окна обратно на остров; «продолжи ролик» — тот, что закрыли
_POPIN = re.compile(r"^(?:верни|вернуть|перенеси|перекинь|убери)\s*(?:видео|ролик|его)?\s*(?:обратно\s*)?"
                    r"(?:в|на)\s+остров\w*$|^(?:bring|move)\s+(?:the\s+)?(?:video|it)\s+back(?:\s+to\s+the\s+island)?$", re.I)
_RESUME_VIDEO = re.compile(r"^(?:продолжи|включи|верни|доиграй)\s*(?:смотреть\s*)?(?:ролик|видео)"
                           r"(?:\s*(?:обратно|дальше|снова))?$|^(?:resume|continue)\s+(?:the\s+)?video$", re.I)


def video_word(text: str) -> str:
    """"popin" (окно → островок), "resume" (продолжить закрытый ролик) или "" — это не про то."""
    t = re.sub(r"[^\w\s]", " ", _NAME.sub("", text.lower().replace("ё", "е")))
    t = re.sub(r"\b(пожалуйста|please|давай|ка|ну|мне)\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if _POPIN.match(t):
        return "popin"
    if _RESUME_VIDEO.match(t):
        return "resume"
    return ""


def control_word(text: str) -> str | None:
    t = re.sub(r"[^\w\s]", " ", _NAME.sub("", text.lower().replace("ё", "е")))
    # Одно слово «давай» — само команда, а не вода: «давай» над поставленной на паузу музыкой.
    t = re.sub(r"\s+", " ", re.sub(r"\b(пожалуйста|please|давай|ка|ну)\b", " ", t)).strip() or t.strip()
    return next((act for rx, act in _CONTROLS if rx.match(t)), None)


# ───────────── YouTube ─────────────
def _ytdlp(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    if not shutil.which("yt-dlp"):
        raise RuntimeError("yt-dlp is not installed")
    return subprocess.run(["yt-dlp", "--no-warnings", "--ignore-config", *args],
                          capture_output=True, text=True, timeout=timeout)


def is_url(q: str) -> bool:
    return bool(re.match(r"^https?://", q.strip()))


def url_start(url: str) -> float:
    """Секунда из ссылки: `t=346`, `t=346s`, `t=5m46s`, `start=346`.

    Беда 14 дек.: «включи это в островке с этим таймкодом» по ссылке с `?t=346` — таймкод нигде не читался,
    и ролик начинался бы с нуля."""
    m = re.search(r"[?&#](?:t|start)=((?:\d+h)?(?:\d+m)?\d+s?)(?:&|$)", url)
    if not m:
        return 0.0
    h, mi, se = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(\d+)s?", m.group(1)).groups()
    return float(int(h or 0) * 3600 + int(mi or 0) * 60 + int(se))


def parse_youtube(url: str) -> dict | None:
    """{video, list, kind} ссылки на YouTube; kind: track | playlist | mix | track_in_playlist | track_in_mix.

    Микс (`list=RD…` или `start_radio`) у YouTube бесконечный, а ссылка из него несёт и песню, и
    список — человек обычно хотел одну песню, поэтому разница видна вызывающему (Р2-33)."""
    from urllib.parse import parse_qs, urlparse

    u = urlparse(url.strip())
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host not in ("youtube.com", "music.youtube.com", "youtu.be"):
        return None
    q = parse_qs(u.query)
    video = (u.path.strip("/") or "") if host == "youtu.be" else q.get("v", [""])[0]
    if host != "youtu.be" and u.path.startswith(("/shorts/", "/live/", "/embed/")):
        video = u.path.split("/")[2] if u.path.count("/") >= 2 else ""
    video = video.split("/")[0]
    lst = q.get("list", [""])[0]
    mix = lst.startswith("RD") or q.get("start_radio", [""])[0] == "1"
    if not video and not lst:
        return None
    if not lst:
        kind = "track"
    elif not video:
        kind = "mix" if mix else "playlist"
    else:
        kind = "track_in_mix" if mix else "track_in_playlist"
    return {"video": video, "list": lst, "kind": kind}


def _entry(e: dict) -> dict:
    vid = e.get("id") or ""
    return {"id": vid, "title": e.get("title") or "", "channel": e.get("channel") or e.get("uploader") or "",
            "duration": int(e.get("duration") or 0), "views": int(e.get("view_count") or 0),
            "live": e.get("live_status") in ("is_live", "is_upcoming") or e.get("duration") is None,
            "url": e.get("webpage_url") or e.get("url") or f"https://www.youtube.com/watch?v={vid}",
            "thumb_url": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg" if vid else ""}


def search(query: str, n: int = 8) -> list[dict]:
    """Поиск YouTube через yt-dlp. Бывает, что на точную фразу он молча отдаёт ноль результатов («mili peach
    pit and cyanide» — 0, а «mili peach pit» и та же фраза с «official» — по восемь): так он и «не находил» трек
    (Р-56). Пустой ответ — повод переспросить чуть иначе, а не сдаться."""
    for q in (query, f"{query} official", f"{query} audio"):
        r = _ytdlp("--flat-playlist", "-J", f"ytsearch{n}:{q}", timeout=30)
        if r.returncode:
            raise RuntimeError((r.stderr.strip().splitlines() or ["YouTube search failed"])[-1])
        found = [_entry(e) for e in json.loads(r.stdout).get("entries") or [] if e.get("id")]
        if found:
            return found
    return []


def can_play() -> bool:
    """Свой плеер возможен: есть mpv и yt-dlp. На Windows они приходят частью «music» (winparts), до неё —
    музыка открывается в браузере."""
    return bool(shutil.which("mpv") and shutil.which("yt-dlp"))


def open_in_browser(query: str) -> str:
    """«Включи песню X» без своего плеера (Windows, 28 нояб.): первое видео YouTube — в браузере.

    Без нейросети и без yt-dlp: id берём прямо из страницы поиска. Не нашли или нет сети — открываем
    саму страницу поиска, человек выберет сам. Возвращает открытую ссылку."""
    import urllib.parse
    import urllib.request
    import webbrowser

    url = query if is_url(query) else "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
    if not is_url(query):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "ru,en"})
            page = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", "replace")
            if m := re.search(r'"videoId":"([\w-]{11})"', page):
                url = f"https://www.youtube.com/watch?v={m.group(1)}"
        except OSError as e:
            log.info("поиск YouTube: %s", type(e).__name__)
    webbrowser.open(url)
    return url


def info(url: str) -> dict:
    r = _ytdlp("-J", "--no-playlist", "--skip-download", url, timeout=40)
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["cannot open the link"])[-1])
    return _entry(json.loads(r.stdout))


_JUNK = re.compile(r"\b(cover|кавер|live|концерт|karaoke|караоке|remix|ремикс|slowed|sped ?up|nightcore|8d|reaction|реакция|"
                   r"tutorial|урок|разбор|how to play|drum|guitar|piano|минус|instrumental|1 hour|10 hours|час)\b", re.I)


def pick_song(entries: list[dict], query: str) -> list[dict]:
    """Best song versions first: the original audio beats covers, live versions, hour-long loops and reactions."""
    wanted = set(_JUNK.findall(query.lower()))

    def score(i_e):
        i, e = i_e
        s = -i * 0.6  # YouTube's own relevance matters most
        title = (e["title"] + " " + e["channel"]).lower()
        if e["live"] or not 45 <= e["duration"] <= 900:
            s -= 6
        junk = {j.lower() for j in _JUNK.findall(title)} - wanted
        s -= 3 * len(junk)
        if e["channel"].endswith(" - Topic") or re.search(r"\((official )?audio\)|official audio|аудио", title):
            s += 2
        if re.search(r"official (music )?video|music video|клип|\bmv\b", title) and "клип" not in query.lower():
            s -= 1  # music videos often open with a skit
        if e["views"]:
            s += min(3.0, len(str(e["views"])) / 3)
        return s

    return [e for _, e in sorted(enumerate(entries), key=score, reverse=True)]


def split_title(title: str, channel: str, artist: str = "", track: str = "") -> tuple[str, str]:
    """("Believer", "Imagine Dragons") from "Imagine Dragons - Believer (Official Music Video)"."""
    if artist and track:
        return track, artist.split(",")[0].strip()
    t = re.sub(r"\s*[\(\[【][^\)\]】]*(official|video|audio|lyric|lyrics|клип|visualizer|hd|4k|mv|премьера|текст)[^\)\]】]*[\)\]】]",
               "", title, flags=re.I)
    t = re.sub(r"\s*\|.*$", "", t).strip() or title
    ch = re.sub(r"\s*-\s*Topic$|VEVO$|\s*Official$", "", channel, flags=re.I).strip()
    m = re.match(r"^(.+?)\s+[-–—]\s+(.+)$", t)
    if m:
        left, right = m.group(1).strip(), m.group(2).strip(" \"'«»")
        norm = lambda x: re.sub(r"\W+", "", x.lower())  # noqa: E731
        if ch and norm(right).startswith(norm(ch)) and not norm(left).startswith(norm(ch)):
            # "In The End - Linkin Park", "Foreword - Linkin Park (Meteora)" on Linkin Park's channel
            return left.strip(" \"'«»"), ch
        return right, left
    return t, ch


def _load_index() -> dict:
    try:
        return json.loads(INDEX.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_index(idx: dict) -> None:
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    tmp = INDEX.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(INDEX)


TRACKS_STATE = config.STATE_DIR / "player_tracks.json"


def _remember_tracks(source: str, tracks: dict) -> None:
    """The player outlives the daemon (it is its own service): what each file in its playlist is must
    outlive it too."""
    try:
        TRACKS_STATE.parent.mkdir(parents=True, exist_ok=True)
        TRACKS_STATE.write_text(json.dumps({"source": source, "tracks": tracks}, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        log.warning("cannot save the playlist notes: %s", e)


def _recall_tracks() -> dict:
    try:
        got = json.loads(TRACKS_STATE.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def thumb_color(path: str) -> str:
    """The main colour of the cover, as the island shows it: like Apple Music, the bars take it on.

    Only the centred square counts — that is the part the island shows, and a YouTube thumbnail is a
    16:9 frame with the square artwork between two black bars, which used to drag every colour towards
    black. Within it the most vivid pixel wins; a sleeve with nothing vivid gives its average colour, so a
    grey drawing stays grey instead of being turned into a colour it never had."""
    try:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf",
                              "crop='min(iw,ih)':'min(iw,ih)',scale=8:8:flags=area", "-f", "rawvideo",
                              "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    px = [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw) - 2, 3)]
    if not px:
        return ""
    best, best_s = None, -1.0
    for r, g, b in px:
        mx, mn = max(r, g, b) / 255, min(r, g, b) / 255
        # chroma, not HSL saturation: near black, saturation is noise (#030000 is «100 % red»)
        s = (mx - mn) * (1 - abs((mx + mn) / 2 - 0.55) * 1.2)
        if s > best_s:
            best, best_s = (r, g, b), s
    if best and best_s > 0.12:
        return "#{:02x}{:02x}{:02x}".format(*best)
    lit = [c for c in px if max(c) > 16] or px   # black bars left inside the square are not the artwork
    avg = tuple(round(sum(c[k] for c in lit) / len(lit)) for k in range(3))
    return "#{:02x}{:02x}{:02x}".format(*avg)


_covers: dict[str, str] = {}


def cover_color(track: dict) -> str:
    """The colour of a track's artwork, worked out once per picture for as long as the daemon runs."""
    thumb = track.get("thumb") or ""
    if not thumb or not os.path.exists(thumb):
        return track.get("color", "")
    if thumb not in _covers:
        _covers[thumb] = thumb_color(thumb) or track.get("color", "")
    return _covers[thumb]


def music_dir() -> Path:
    from .studio import out_dir
    d = out_dir("music") / "YouTube"
    d.mkdir(parents=True, exist_ok=True)
    return d


DOWNLOAD_RETRY_PAUSE = 5


def _progress_lines(proc: subprocess.Popen, progress: Callable[[float], None] | None) -> list[str]:
    out: list[str] = []
    for line in proc.stdout:  # type: ignore[union-attr]
        line = line.rstrip("\n")
        m = re.match(r"^JDPROG (\d+) (\d+|NA)$", line)
        if m:
            if progress and m.group(2) != "NA" and int(m.group(2)):
                progress(min(1.0, int(m.group(1)) / int(m.group(2))))
            continue
        out.append(line)
    return out


def _download(entry: dict, kind: str, progress: Callable[[float], None] | None = None) -> dict:
    """yt-dlp → file. Returns the track: id, title, artist, duration, file, thumb, color, url, kind."""
    idx = _load_index()
    key = f"{kind}:{entry['id']}"
    old = idx.get(key)
    if old and Path(old.get("file", "")).exists():
        if not Path(old.get("thumb") or "").exists():  # the cover was lost or never saved: fetch it again
            old["thumb"] = fetch_thumb(entry)
            old["color"] = thumb_color(old["thumb"]) if old["thumb"] else ""
        idx[key] = old
        _save_index(idx)
        return old
    THUMBS.mkdir(parents=True, exist_ok=True)
    if kind == "music":
        folder = music_dir()
        title, artist = split_title(entry["title"], entry["channel"])
        name = re.sub(r'[/\\:*?"<>|\x00-\x1f]+', " ", f"{artist} - {title}" if artist else title).strip()[:120]
        fmt = ["-f", "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio", "-o", str(folder / f"{name} [%(id)s].%(ext)s")]
    else:
        VIDEO_CACHE.mkdir(parents=True, exist_ok=True)
        _prune_video_cache()
        fmt = ["-f", "bv*[height<=720][vcodec^=avc1]+ba[ext=m4a]/b[height<=720][ext=mp4]/bv*[height<=720]+ba/b",
               "--merge-output-format", "mp4", "-o", str(VIDEO_CACHE / "%(id)s.%(ext)s")]
    cmd = ["yt-dlp", "--no-warnings", "--ignore-config", "--no-playlist", "--newline", "-N", "8",  # 8 fragments at once
           "--write-thumbnail", "--convert-thumbnails", "jpg", "-o", f"thumbnail:{THUMBS}/%(id)s.%(ext)s", *fmt,
           "--progress-template", "download:JDPROG %(progress.downloaded_bytes)s %(progress.total_bytes,progress.total_bytes_estimate)s",
           "--print", "after_move:JDINFO %(.{id,title,channel,uploader,artist,track,duration,filepath,webpage_url})j",
           entry["url"]]
    # YouTube иногда отвечает 403 на сами куски видео — у человека так терялись песни из медиатеки
    # (13 окт, дважды за минуту), а та же ссылка через минуту качалась. Ссылки на куски выдаются заново
    # при каждом запуске yt-dlp, поэтому одна повторная попытка с паузой и без параллельных кусков
    # спасает почти всегда; другие ошибки повторять незачем.
    for attempt in range(2):
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            lines = _progress_lines(proc, progress)
            err = proc.stderr.read()  # type: ignore[union-attr]
            proc.wait(timeout=600)
        except BaseException:
            proc.kill()
            raise
        if not (proc.returncode and "403" in err and attempt == 0):
            break
        time.sleep(DOWNLOAD_RETRY_PAUSE)
        cmd[cmd.index("-N") + 1] = "1"
    got = next((json.loads(line[7:]) for line in lines if line.startswith("JDINFO ")), None)
    if proc.returncode or not got or not Path(got.get("filepath") or "").exists():
        raise RuntimeError((err.strip().splitlines() or ["download failed"])[-1][:300])
    title, artist = split_title(got.get("title") or entry["title"], got.get("channel") or got.get("uploader") or "",
                                got.get("artist") or "", got.get("track") or "")
    thumb = THUMBS / f"{got['id']}.jpg"
    if kind == "music":
        thumb.with_suffix(".art").unlink(missing_ok=True)  # yt-dlp только что снова положил кадр из клипа
        album_art(thumb, title, artist)
    track = {"id": got["id"], "kind": kind, "title": title, "artist": artist, "duration": int(got.get("duration") or 0),
             "file": got["filepath"], "thumb": str(thumb) if thumb.exists() else "",
             "url": got.get("webpage_url") or entry["url"], "played": (old or {}).get("played", 0)}
    track["color"] = thumb_color(track["thumb"]) if track["thumb"] else ""
    idx[key] = track
    _save_index(idx)
    return track


def _index_key(idx: dict, track: dict) -> str | None:
    return next((k for k, r in idx.items() if (track.get("id") and k == f"{track.get('kind') or 'music'}:{track['id']}")
                 or (track.get("file") and r.get("file") == track["file"])), None)


def mark_played(track: dict) -> bool:
    """«Играло» — когда трек действительно заиграл, а не когда скачался.

    Беда 14 дек.: радио-микс скачал фоном 50 песен за две минуты, и история («включи то, что я слушал»)
    показала их все как прослушанные в 19:09–19:11. False — записи ещё нет (поток, загрузка не кончилась).
    Счётчик plays — половина вкуса (вторая — skips): без него «включи что угодно» не знало, что он любит."""
    idx = _load_index()
    key = _index_key(idx, track)
    if not key:
        return False
    idx[key]["played"] = time.time()
    idx[key]["plays"] = idx[key].get("plays", 0) + 1
    _save_index(idx)
    return True


def mark_skipped(track: dict) -> None:
    """Пропустил в первые полминуты — не понравилось. Беда 21 дек.: «включи любую музыку» поставило
    «хиты 2026» про кукол LOL, потому что плеер не знал ни одной песни, которую он выключил."""
    idx = _load_index()
    key = _index_key(idx, track)
    if key:
        idx[key]["skips"] = idx[key].get("skips", 0) + 1
        _save_index(idx)


def mark_liked(track: dict, like: int) -> None:
    """Сердечко в плеере: 1 — нравится, -1 — не нравится, 0 — снять. Сказанное прямо весит больше счёта."""
    idx = _load_index()
    key = _index_key(idx, track)
    if key:
        idx[key]["like"] = like
        _save_index(idx)


def keep(title: str, artist: str = "") -> dict:
    """«Нравится» песне чужого плеера (Spotify, браузер): скачать её к себе с отметкой. Иначе вкус знал бы
    только то, что играло в нашем плеере, а слушает он и там."""
    got = find(f"{artist} {title}".strip(), "music", 1)
    if not got:
        raise RuntimeError("not found")
    track = download_audio(got[0])
    mark_liked(track, 1)
    return track


def _liking(rec: dict) -> float:
    """Насколько нравится: доигранные плюс, быстрые пропуски вдвое минус. Старые записи без plays — одна игра.
    «Не нравится» выкидывает песню из «что угодно» насовсем, «нравится» — как пять доигрываний."""
    if rec.get("like") == -1:
        return -100
    plays = rec.get("plays", 1 if rec.get("played") else 0)
    return plays - 2 * rec.get("skips", 0) + (5 if rec.get("like") == 1 else 0)


def taste(n: int = 12) -> dict:
    """Его вкус по фонотеке: любимые исполнители и песни, и кого он выключает. Для «включи что угодно»."""
    from collections import Counter

    recs = library()
    liked = sorted((r for r in recs if _liking(r) > 0), key=lambda r: (-_liking(r), -r.get("played", 0)))
    artists = Counter()
    for r in liked:
        artists[r.get("artist") or r.get("channel") or "?"] += _liking(r)
    disliked = [f"{r.get('artist', '')} — {r['title']}".strip(" —") for r in recs if _liking(r) < 0]
    return {"artists": [a for a, _ in artists.most_common(n)],
            "songs": [f"{r.get('artist', '')} — {r['title']}".strip(" —") for r in liked[:n]],
            "skipped": disliked[:n], "liked_count": len(liked)}


def radio_url(track: dict) -> str | None:
    """Бесконечный микс YouTube от этой песни (`list=RD<id>`) — то же радио, что у YouTube Music.
    Песня с диска без ссылки ищется по названию: иначе радио от своих файлов не включалось бы вовсе."""
    vid = (parse_youtube(track.get("url", "")) or {}).get("video") if is_url(track.get("url", "")) else None
    if not vid and track.get("title"):
        got = find(f"{track.get('artist', '')} {track['title']}".strip(), "music", 1)
        vid = got[0].get("id") if got else None
    return f"https://www.youtube.com/watch?v={vid}&list=RD{vid}" if vid else None


def favourites() -> list[dict]:
    """То, что ему нравится, — для «включи что угодно / мою музыку». Пропущенные не попадают вовсе;
    если вкуса ещё нет (новая установка), вся фонотека."""
    recs = library()
    liked = [r for r in recs if _liking(r) > 0]
    return liked if len(liked) >= 5 else [r for r in recs if _liking(r) >= 0]


def cached_track(entry: dict, kind: str = "music") -> dict | None:
    """The already downloaded track for this video, if the file is still there."""
    if entry.get("want") and not entry.get("id"):  # песня из чужого плейлиста: может, она уже скачана
        near = find_local(entry["want"], kind, limit=1)
        return near[0] if near and near[0]["score"] >= 0.95 and Path(near[0].get("file", "")).exists() else None
    got = _load_index().get(f"{kind}:{entry['id']}")
    return got if got and Path(got.get("file", "")).exists() else None


def album_art(path: str | Path, title: str, artist: str) -> None:
    """Replaces the YouTube frame at `path` with the real square album art (iTunes search, no key).

    Беда 22 окт.: «Kanaria — BRAIN» показывалась обрезкой кадра из клипа — лицо с белым фоном вместо
    обложки. Ищем студийную обложку по исполнителю и названию; берём её, только если совпало и то и
    другое, иначе остаётся кадр. Наружу уходят лишь название и исполнитель песни."""
    import urllib.parse
    import urllib.request

    path = Path(path)
    if not path.name:  # обложка не скачалась: у пустого пути with_suffix бросает ValueError, и песня не играла
        return
    mark = path.with_suffix(".art")
    if not path.exists() or mark.exists() or not title:
        return
    mark.touch()  # одна попытка на песню: не нашлось сейчас — не найдётся и через минуту
    q = urllib.parse.urlencode({"term": f"{artist} {title}".strip(), "media": "music", "entity": "song", "limit": 5})
    try:
        with urllib.request.urlopen(f"https://itunes.apple.com/search?{q}", timeout=6) as r:
            hits = json.loads(r.read()).get("results", [])
        norm = lambda x: re.sub(r"\W+", "", x.lower())  # noqa: E731
        hit = next((h for h in hits if norm(title) in norm(h.get("trackName", ""))
                    and (not artist or norm(artist) in norm(h.get("artistName", "")))), None)
        if not hit or not hit.get("artworkUrl100"):
            return
        with urllib.request.urlopen(hit["artworkUrl100"].replace("100x100", "600x600"), timeout=8) as r:
            data = r.read()
        if len(data) > 2000:
            path.write_bytes(data)
    except (OSError, ValueError):
        return


def fetch_thumb(entry: dict) -> str:
    """The YouTube preview as a local jpg (~30 kB): the island has a cover before the song is downloaded."""
    vid = entry.get("id") or ""
    if not vid or not entry.get("thumb_url"):
        return ""
    THUMBS.mkdir(parents=True, exist_ok=True)
    path = THUMBS / f"{vid}.jpg"
    if path.exists():
        return str(path)
    try:
        import urllib.request

        with urllib.request.urlopen(entry["thumb_url"], timeout=8) as r, open(path, "wb") as f:
            f.write(r.read())
    except (OSError, ValueError):
        return ""
    return str(path)


def audio_url(url: str) -> str:
    """Прямая ссылка на звук ролика: одна быстрая просьба к yt-dlp, без скачивания."""
    r = _ytdlp("-f", "bestaudio[ext=m4a]/bestaudio", "--no-playlist", "-g", url, timeout=25)
    got = (r.stdout or "").strip().splitlines()
    if r.returncode or not got:
        raise RuntimeError((r.stderr.strip().splitlines() or ["cannot open the stream"])[-1][:300])
    return got[0]


def stream_track(entry: dict) -> dict:
    """A track mpv can play straight away: one yt-dlp call for the audio URL, no download and no wait.

    The link is short-lived (a few hours) — enough to listen now, while _download fills the library."""
    resolve(entry)  # из чужого плейлиста: сначала найти, какое видео это вообще
    url = audio_url(entry["url"])
    title, artist = split_title(entry["title"], entry["channel"])
    thumb = fetch_thumb(entry)
    album_art(thumb, title, artist)
    return {"id": entry["id"], "kind": "music", "title": title, "artist": artist,
            "duration": int(entry.get("duration") or 0), "file": url, "thumb": thumb,
            "color": thumb_color(thumb) if thumb else "", "url": entry["url"], "streaming": True}


def download_audio(entry: dict, progress=None) -> dict:
    return _download(entry, "music", progress)


def stream_video(url: str, start: float = 0) -> tuple[str, subprocess.Popen]:
    """Ролик для островка без ожидания: ffmpeg склеивает видео и звук прямо из YouTube и отдаёт живой поток
    на 127.0.0.1, островок начинает играть через пару секунд.

    Беда 14 дек.: полуторачасовое интервью с 5:46 островок сначала качал целиком, минуты без конца и без
    процента, — человек так и не посмотрел. YouTube отдаёт видео и звук порознь, а плеер островка берёт
    один адрес и растущий HLS-плейлист не перечитывает; живой поток он играет.
    ponytail: поток без перемотки (Qt не перематывает живое), перемотка — перезапуском с новой секунды."""
    import socket

    r = _ytdlp("-f", "bv*[height<=720][vcodec^=avc1]+ba[ext=m4a]/b[height<=720][ext=mp4]/bv*[height<=720]+ba/b",
               "--no-playlist", "-g", url, timeout=40)
    urls = (r.stdout or "").split()
    if r.returncode or not urls:
        raise RuntimeError((r.stderr.strip().splitlines() or ["cannot open the stream"])[-1][:300])
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error"]
    for u in urls[:2]:
        cmd += ["-ss", str(int(start)), "-i", u]
    cmd += ["-map", "0:v:0?", "-map", f"{len(urls[:2]) - 1}:a:0?", "-c", "copy",
            "-f", "mpegts", "-listen", "1", f"http://127.0.0.1:{port}/v.ts"]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Островок, пришедший раньше, чем ffmpeg начнёт слушать, получил бы отказ. Пробное подключение
    # нельзя: -listen 1 отдаёт поток одному клиенту, и им стала бы проверка. Смотрим таблицу сокетов.
    listen = f"0100007F:{port:04X} 00000000:0000 0A"
    for _ in range(300):
        if listen in Path("/proc/net/tcp").read_text():
            break
        if proc.poll() is not None:
            raise RuntimeError("ffmpeg could not open the stream")
        time.sleep(0.1)
    return f"http://127.0.0.1:{port}/v.ts", proc


def download_video(entry: dict, progress=None) -> dict:
    return _download(entry, "video", progress)


def _prune_video_cache() -> None:
    files = sorted((p for p in VIDEO_CACHE.glob("*") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    total = 0
    for p in files:
        total += p.stat().st_size
        if total > VIDEO_CACHE_BYTES:
            p.unlink(missing_ok=True)


_TR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
               ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u",
                "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def library(kind: str = "music") -> list[dict]:
    """Everything already downloaded — the half of the player that never needs the network.

    Newest first by the last time it played, so «включи что-нибудь» starts from what is actually listened to."""
    out = [rec for key, rec in _load_index().items()
           if key.startswith(f"{kind}:") and Path(rec.get("file", "")).exists()]
    return sorted(out, key=lambda r: -r.get("played", 0))


PLAYLISTS = config.STATE_DIR / "playlists.json"


def playlists() -> dict[str, list[str]]:
    """Его плейлисты: имя → файлы по порядку. Файлы, а не ключи индекса: так песня из чужого
    плейлиста, скачанная позже под другим ключом, всё равно узнаётся."""
    try:
        return json.loads(PLAYLISTS.read_text())
    except (OSError, ValueError):
        return {}


def _own(name: str, lists: dict) -> str:
    """Имя как оно записано: «ночь», «Ночь» и «НОЧЬ» — один плейлист."""
    key = name.strip().lower().replace("ё", "е")
    return next((n for n in lists if n.lower().replace("ё", "е") == key), name.strip())


def playlist_add(name: str, file: str) -> tuple[str, int]:
    """(имя, сколько стало песен). Повторно та же песня не добавляется."""
    lists = playlists()
    name = _own(name, lists)
    songs = lists.setdefault(name, [])
    if file not in songs:
        songs.append(file)
    PLAYLISTS.parent.mkdir(parents=True, exist_ok=True)
    PLAYLISTS.write_text(json.dumps(lists, ensure_ascii=False, indent=1))
    return name, len(songs)


def playlist_remove(name: str, file: str) -> bool:
    lists = playlists()
    songs = lists.get(_own(name, lists), [])
    if file not in songs:
        return False
    songs.remove(file)
    PLAYLISTS.write_text(json.dumps(lists, ensure_ascii=False, indent=1))
    return True


def playlist_tracks(name: str) -> tuple[str, list[dict]]:
    """(имя, песни по порядку). Удалённые с диска пропускаются молча."""
    lists = playlists()
    name = _own(name, lists)
    by_file = {r["file"]: r for r in library()}
    return name, [by_file[f] for f in lists.get(name, []) if f in by_file]


_PL_ADD = re.compile(r"^(?:добавь|закинь|кинь|сохрани|занеси)(?: это| эту| этот| ее| его)?(?: песню| трек)? в(?: мой)? плейлист (.+)$")
_PL_DEL = re.compile(r"^(?:убери|удали|выкинь)(?: это| эту| этот| ее| его)?(?: песню| трек)? из(?: моего)? плейлиста (.+)$")
_PL_PLAY = re.compile(r"^(?:включи|поставь|запусти|играй)(?: мой)? плейлист (.+)$")


def playlist_word(text: str) -> tuple[str, str] | None:
    """«добавь в плейлист Ночь» → ("playlist_add", "ночь"); «включи плейлист ночь» — только если такой
    плейлист у него есть: иначе это просьба найти чужой плейлист на ютубе, и её решает обычный путь."""
    t = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", _NAME.sub("", text.lower().replace("ё", "е")))).strip()
    t = re.sub(r"^(?:пожалуйста|давай|ну) ", "", t)
    for rx, act in ((_PL_ADD, "playlist_add"), (_PL_DEL, "playlist_remove")):
        if m := rx.match(t):
            return act, m[1]
    if (m := re.match(r"^(?:включи |поставь )?(?:радио|микс) (?:по|от|из) плейлист\w* (.+)$", t)) and playlist_tracks(m[1])[1]:
        return "radio", m[1]
    if (m := _PL_PLAY.match(t)) and playlist_tracks(m[1])[1]:
        return "playlist", m[1]
    return None


def _abc(name: str) -> tuple[bool, str]:
    """Ключ сортировки: названия со знака или цифры («(Remix)», «2 Phut Hon») уходят в конец, как в Apple Music,
    а не лежат первыми, заслоняя алфавит."""
    n = name.strip().lower()
    return (not n[:1].isalpha(), n)


def library_view(sort: str = "recent") -> list[dict]:
    """Медиатека для страницы в плеере: только то, что нужно строке списка (Р2-32)."""
    rows = []
    for rec in library():
        f = Path(rec["file"])
        try:
            st = f.stat()
        except OSError:
            continue
        rows.append({"file": str(f), "title": rec.get("title") or f.stem, "artist": rec.get("artist", ""),
                     "duration": rec.get("duration", 0), "thumb": rec.get("thumb", ""), "size": st.st_size,
                     "added": max(st.st_mtime, rec.get("played", 0)), "downloaded": st.st_mtime})
    # «Недавние» — что играл или скачал последним; «Добавлено» — только когда файл появился: песню,
    # скачанную в августе и игранную вчера, он ищет в двух разных местах (п.6 плана 13 октября).
    key = {"title": lambda r: _abc(r["title"]), "artist": lambda r: _abc(r["artist"] or "я"),
           "downloaded": lambda r: -r["downloaded"],
           # длина неизвестна (0) — в конец, а не первой строкой
           "duration": lambda r: (not r["duration"], r["duration"])}.get(sort)
    return sorted(rows, key=key) if key else sorted(rows, key=lambda r: -r["added"])


def trash_track(path: str) -> bool:
    """В корзину, а не `rm`: «верни» должно работать. Только файлы из папки музыки — путь приходит от острова."""
    p = Path(path).expanduser().resolve()
    if not p.is_file() or music_dir().resolve() not in p.parents:
        return False
    ok = subprocess.run(["gio", "trash", str(p)], capture_output=True, timeout=20).returncode == 0
    if ok:
        _TRASHED.append(str(p))
    return ok


_TRASHED: list[str] = []  # что удалили отсюда, в порядке удаления: «верни» достаёт с конца


def untrash_last() -> str | None:
    """Вернуть последний удалённый трек из корзины на прежнее место; None — возвращать нечего."""
    while _TRASHED:
        orig = _TRASHED.pop()
        out = subprocess.run(["gio", "list", "-a", "trash::orig-path,standard::name", "trash:///"],
                             capture_output=True, text=True, timeout=20).stdout
        for line in out.splitlines():
            name, _, rest = line.partition("\t")
            if f"trash::orig-path={orig}" in rest and subprocess.run(
                    ["gio", "move", f"trash:///{name}", orig], capture_output=True, timeout=20).returncode == 0:
                return Path(orig).stem
    return None


def find_local(query: str, kind: str = "music", limit: int = 5) -> list[dict]:
    """Downloaded tracks matching a spoken name, best first, each with a `score`.

    Whisper writes English titles the Russian way («блэк ин блэк»), so the query is also compared
    in transliteration — that is what makes the offline library usable by voice at all."""
    import difflib

    clean = lambda s: re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s.lower().replace("ё", "е"))).strip()  # noqa: E731
    q = clean(query)
    variants = {q, "".join(_TR.get(c, c) for c in q)}

    def close(needle: str, hay: str) -> float:
        """How well the name sits inside the title — a title carries a chapter number and a channel too."""
        if not needle or not hay:
            return 0.0
        if needle in hay:
            return 0.95
        best = difflib.SequenceMatcher(None, needle, hay).ratio()
        step = max(1, len(needle) // 3)
        for i in range(0, max(1, len(hay) - len(needle) + 1), step):  # the name may be anywhere in the title
            best = max(best, difflib.SequenceMatcher(None, needle, hay[i:i + len(needle)]).ratio())
        return best

    scored = []
    for rec in library(kind):
        title, artist = clean(rec.get("title", "")), clean(rec.get("artist", ""))
        best = max(close(v, h) for v in variants if v for h in (title, f"{artist} {title}".strip()))
        scored.append((best, rec))
    scored.sort(key=lambda x: -x[0])
    return [{**rec, "score": round(s, 2)} for s, rec in scored[:limit] if s > 0.45]


def local_track(path: str) -> dict:
    p = Path(path).expanduser()
    title, artist = split_title(p.stem, "")
    for t in _load_index().values():
        if t.get("file") == str(p):
            return t
    return {"id": "", "kind": "music", "title": title, "artist": artist, "duration": 0, "file": str(p),
            "thumb": "", "color": "", "url": ""}


def _title_opt(track: dict) -> str:
    """Название песни для mpv: он отдаёт его звуковой системе, и микшер подписывает им поток JustDay.
    Без этого у песни из YouTube подписью шёл хвост адреса googlevideo («mp4&rqh=1&gir=yes&clen=…»).
    Длина в %n% — в байтах: так mpv не режет название на запятой, разделителе опций."""
    name = " — ".join(x for x in (track.get("artist"), track.get("title")) if x)
    return f"force-media-title=%{len(name.encode())}%{name}" if name else ""


def track_for(path: str) -> dict:
    return local_track(path)


def find(query: str, kind: str = "music", count: int = 1) -> list[dict]:
    """Search results to download: the best `count` distinct songs (music) or the top video."""
    if is_url(query):
        return [info(query)]
    if kind == "music":
        ranked = pick_song(search(query, max(8, count * 3)), query)
        out, seen = [], set()
        for e in ranked:
            t, _a = split_title(e["title"], e["channel"])
            key = re.sub(r"\W+", "", t.lower())
            if key in seen or (count > 1 and (e["live"] or not 45 <= e["duration"] <= 900)):
                continue
            seen.add(key)
            out.append(e)
            if len(out) >= count:
                break
        return out or ranked[:1]
    got = [e for e in search(query, max(5, count * 2)) if not e["live"]]
    return (got or search(query, 1))[:max(1, count)]


def search_playlists(query: str, n: int = 6) -> list[dict]:
    """YouTube playlists (albums, "best of", mixes) for a query."""
    import urllib.parse
    url = "https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": query, "sp": "EgIQAw=="})
    r = _ytdlp("--flat-playlist", "-J", "--playlist-end", str(n), url, timeout=30)
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["YouTube search failed"])[-1])
    return [{"title": e.get("title") or "", "channel": e.get("channel") or e.get("uploader") or "",
             "url": e.get("url") or f"https://www.youtube.com/playlist?list={e['id']}"}
            for e in json.loads(r.stdout).get("entries") or [] if e.get("id")]


# Плейлисты чужих сервисов. Он хотел (18 дек.) «закинуть свой плейлист — неважно откуда, Tidal, YouTube,
# Spotify — и пользоваться как обычным плеером». Ключи и входы этих сервисов не нужны: список песен у всех
# четырёх отдаётся открытой страницей (встраиваемый плеер, публичный API Deezer). Звук берём не у них —
# каждую песню ищем на YouTube (официальная загрузка «… - Topic» в лучшем качестве, иначе что есть).
# ponytail: страницы встраивания — не API, разметка может смениться; тогда чинить здесь.
FOREIGN = re.compile(r"https?://(?:open\.spotify\.com|(?:www\.|link\.)?deezer\.(?:com|page\.link)|"
                     r"music\.apple\.com|(?:listen\.|www\.)?tidal\.com)/", re.I)


def _get(url: str, timeout: float = 20) -> tuple[str, str]:
    """(текст, конечный адрес после переадресаций) — короткие ссылки Deezer ведут через редирект."""
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace"), r.geturl()


LYRICS = CACHE / "lyrics"


def lyrics(artist: str, title: str, duration: float = 0) -> list[list]:
    """[[секунда, строка], …] — текст в такт, как в grab. Берётся из LRCLIB (бесплатно, без ключа) и
    лежит на диске: песню слушают по сто раз, а сеть в поезде есть не всегда. Пустой список тоже
    запоминается — иначе каждое включение инструментала снова стучалось бы в сеть."""
    import hashlib
    import urllib.parse
    if not title:
        return []
    f = LYRICS / (hashlib.sha1(f"{artist}\n{title}".lower().encode()).hexdigest()[:20] + ".json")
    try:
        return json.loads(f.read_text())
    except (OSError, ValueError):
        pass
    q = {"track_name": title, "artist_name": artist} | ({"duration": int(duration)} if duration else {})
    found = ""
    try:
        found = json.loads(_get("https://lrclib.net/api/get?" + urllib.parse.urlencode(q), timeout=8)[0]).get("syncedLyrics") or ""
    except Exception:  # 404 — нет точного совпадения: ищем шире, по словам
        try:
            hits = json.loads(_get("https://lrclib.net/api/search?" + urllib.parse.urlencode({"q": f"{artist} {title}"}), timeout=8)[0])
            found = next((h["syncedLyrics"] for h in hits if h.get("syncedLyrics")), "")
        except Exception:
            return []  # сети нет — не запоминаем пустоту, попробуем в следующий раз
    lines = [[int(m[1]) * 60 + float(m[2]), m[3].strip()]
             for m in re.finditer(r"^\[(\d+):(\d+(?:\.\d+)?)\](.*)$", found, re.M)]
    LYRICS.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(lines, ensure_ascii=False))
    return lines


def _wanted(title: str, artist: str, seconds: float) -> dict:
    return {"id": "", "title": title, "channel": artist, "duration": int(seconds), "views": 0, "live": False,
            "url": "", "thumb_url": "", "want": f"{artist} - {title}" if artist else title}


def foreign_playlist(url: str, limit: int = 100) -> tuple[str, list[dict]]:
    """(name, песни) по ссылке Spotify / Deezer / Apple Music / Tidal. У песни нет видео — есть `want`,
    по нему `resolve` найдёт звук, когда до неё дойдёт очередь (искать сотню сразу — минута тишины)."""
    import html as _html
    if "deezer" in url:
        _txt, url = _get(url) if "link." in url or "page.link" in url else ("", url)
        m = re.search(r"/(playlist|album)/(\d+)", url)
        if not m:
            raise RuntimeError("это не плейлист и не альбом Deezer")
        d = json.loads(_get(f"https://api.deezer.com/{m.group(1)}/{m.group(2)}")[0])
        if d.get("error"):
            raise RuntimeError(d["error"].get("message", "Deezer не отдал список"))
        page, songs = d.get("tracks") or {}, []
        while True:
            songs += [_wanted(t["title"], t["artist"]["name"], t.get("duration", 0)) for t in page.get("data", [])]
            if len(songs) >= limit or not page.get("next"):
                break
            page = json.loads(_get(page["next"])[0])
        return d.get("title") or "Deezer", songs[:limit]
    if "spotify" in url:
        m = re.search(r"/(playlist|album|track)/(\w+)", url)
        if not m:
            raise RuntimeError("это не плейлист Spotify")
        s = _get(f"https://open.spotify.com/embed/{m.group(1)}/{m.group(2)}")[0]
        e = json.loads(re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', s, re.S).group(1))
        e = e["props"]["pageProps"]["state"]["data"]["entity"]
        # ponytail: встраиваемая страница отдаёт только первые 50 песен; больше — только через вход в Spotify
        tracks = e.get("trackList") or [{"title": e.get("name") or e.get("title"), "subtitle": ", ".join(
            a.get("name", "") for a in e.get("artists", [])), "duration": e.get("duration", 0)}]
        return e.get("name") or e.get("title") or "Spotify", [
            _wanted(t["title"], t.get("subtitle", "").split(",")[0].strip(), t.get("duration", 0) / 1000)
            for t in tracks[:limit]]
    if "apple" in url:
        s = _get(url)[0]
        d = json.loads(re.search(r'<script[^>]*id="serialized-server-data"[^>]*>(.*?)</script>', s, re.S).group(1))
        songs, seen = [], set()

        def walk(o):
            if isinstance(o, dict):
                if o.get("artistName") and o.get("title") and o.get("duration") and o.get("id") not in seen:
                    seen.add(o.get("id"))
                    songs.append(_wanted(o["title"], o["artistName"], o["duration"] / 1000))
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(d)
        name = re.search(r'<meta property="og:title" content="([^"]*)"', s)
        return re.sub(r" on Apple Music$", "", _html.unescape(name.group(1))) if name else "Apple Music", songs[:limit]
    m = re.search(r"/(playlist|album)s?/([\w-]+)", url)
    if not m:
        raise RuntimeError("это не плейлист и не альбом Tidal")
    s = _get(f"https://embed.tidal.com/{m.group(1)}s/{m.group(2)}")[0]
    q = r'"((?:[^"\\]|\\.)*)"'  # строка JSON, кавычки внутри экранированы
    info = {i: (json.loads(f'"{t}"'), json.loads(f'"{a}"').split(",")[0].strip()) for i, _al, a, t in re.findall(
        rf'"(\d+)":\{{"album":{q},"artist":{q},"artwork":\[[^\]]*\],"title":{q}', s)}
    order = list(dict.fromkeys(re.findall(r'product-id="(\d+)" product-type="track"', s))) or list(info)
    name = re.search(r'og:title" content="([^"]*)', _get(url)[0])  # у встраиваемой страницы имя — «TIDAL Embed Player»
    return (_html.unescape(name.group(1)) if name else "Tidal"), [
        _wanted(*info[i], 0) for i in order if i in info][:limit]


def resolve(entry: dict) -> dict:
    """Песня из чужого плейлиста → видео YouTube с её звуком; без `want` вернёт как есть.

    Лучшее качество, какое есть бесплатно, — официальная загрузка «Артист - Topic» (её pick_song и так
    ставит выше), а сверх того сверяем длину: кавер и концертная запись короче или длиннее оригинала.
    Ничего похожего — играет первое найденное: тишина хуже неточной версии."""
    if not entry.get("want") or entry.get("id"):
        return entry
    found = search(entry["want"], 8)
    if not found:
        raise RuntimeError(f"не нашёл «{entry['want']}»")
    ranked = pick_song(found, entry["want"])
    if entry["duration"]:
        ranked.sort(key=lambda e: abs(e["duration"] - entry["duration"]) > 8)  # стабильно: порядок pick_song внутри
    entry.update({k: v for k, v in ranked[0].items() if k not in ("title", "channel")})
    return entry


def playlist(query: str, limit: int = 100) -> tuple[str, list[dict]]:
    """(name, songs) of a playlist: a link, or the best playlist found for an album / artist / mood.
    Official uploads (the artist's own channel or «… - Topic») win over fan compilations."""
    if FOREIGN.match(query.strip()):
        return foreign_playlist(query.strip(), limit)
    if is_url(query):
        url = query
    else:
        found = search_playlists(query)
        if not found:
            raise RuntimeError("no playlist found")
        words = {w for w in re.findall(r"\w+", query.lower()) if len(w) > 2}
        official = lambda p: any(w in p["channel"].lower() for w in words) or p["channel"].endswith(" - Topic")  # noqa: E731
        url = next((p for p in found if official(p)), found[0])["url"]
    r = _ytdlp("--flat-playlist", "-J", "--playlist-end", str(limit), url, timeout=60)
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["cannot open the playlist"])[-1])
    d = json.loads(r.stdout)
    songs = [_entry(e) for e in d.get("entries") or [] if e.get("id") and e.get("title") not in ("[Deleted video]", "[Private video]")]
    if not songs:
        raise RuntimeError("the playlist is empty")
    return d.get("title") or query, songs


# ───────────── video outside the island ─────────────
def open_browser(url: str, start: float = 0) -> None:
    if start > 3 and "youtube.com/watch" in url:
        url += f"&t={int(start)}s"
    desktop.open_external(url)


def open_window(target: str, start: float = 0, title: str = "", fullscreen: bool = False) -> None:
    """A separate mpv window: YouTube links are streamed (no waiting), files play from disk."""
    VIDEO_SOCK.unlink(missing_ok=True)
    cmd = ["mpv", "--force-window=immediate", "--keep-open=no", "--wayland-app-id=justday-video",
           f"--input-ipc-server={VIDEO_SOCK}", "--ytdl-format=bv*[height<=1080]+ba/b"]
    if start > 1:
        cmd.append(f"--start={int(start)}")
    if title:
        cmd.append(f"--force-media-title={title}")
    if fullscreen:
        cmd.append("--fs")
    subprocess.Popen(detached([*cmd, "--", target]), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def window_state() -> dict | None:
    """Что показывает отдельное окно с видео: название, пауза, место. None — окна нет.

    Телефону это нужно затем же, зачем острову: кнопки плеера должны управлять тем,
    что человек сейчас смотрит, а не только музыкой.
    """
    import socket

    if not VIDEO_SOCK.exists():
        return None
    want = (("media-title", "title"), ("pause", "paused"), ("time-pos", "pos"), ("duration", "duration"),
            ("path", "path"))
    got: dict = {}
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(1)
            sock.connect(str(VIDEO_SOCK))
            for i, (prop, _) in enumerate(want, 1):
                sock.sendall((json.dumps({"command": ["get_property", prop], "request_id": i}) + "\n").encode())
            answers: dict[int, object] = {}
            fh = sock.makefile("r", encoding="utf-8")
            while len(answers) < len(want):
                line = fh.readline()
                if not line:
                    break
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                if "request_id" in reply:  # события mpv идут в том же потоке, но без request_id
                    answers[int(reply["request_id"])] = reply.get("data")
    except OSError:
        return None
    for i, (_, name) in enumerate(want, 1):
        got[name] = answers.get(i)
    if not got.get("title"):
        return None
    return {"title": str(got["title"]), "paused": bool(got.get("paused")),
            "pos": round(float(got.get("pos") or 0), 1), "duration": round(float(got.get("duration") or 0), 1),
            "path": str(got.get("path") or "")}   # файл или ссылка: по ней ролик возвращается в островок


def window_close() -> bool:
    """Закрыть окно с видео (ролик переезжает в островок)."""
    ok = window_command("quit")
    for _ in range(20):
        if not VIDEO_SOCK.exists():
            break
        time.sleep(0.05)
    return ok


def window_command(*args) -> bool:
    """Pause / resume the video window, if one is open."""
    import socket
    if not VIDEO_SOCK.exists():
        return False
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(1)
            s.connect(str(VIDEO_SOCK))
            s.sendall((json.dumps({"command": list(args)}) + "\n").encode())
        return True
    except OSError:
        return False


# ───────────── the music player (mpv over JSON IPC) ─────────────
# Ползунки звука как в grab: скорость, отзвук, бас, громче, lo-fi, hi-fi и пять полос эквалайзера.
# Готовые режимы — те же ползунки, поэтому «slowed, только баса побольше» делается одним движением.
FX = {"speed": 1.0, "reverb": 0.0, "bass": 0.0, "louder": 0.0, "lofi": 0.0, "hifi": 0.0,
      "eq": [0.0, 0.0, 0.0, 0.0, 0.0]}
EQ_HZ = (60, 250, 1000, 4000, 12000)
SOUNDS = {"off": {}, "slowed": {"speed": 0.85, "reverb": 0.5}, "bass": {"bass": 9.0}, "fast": {"speed": 1.2}}
PRESETS_FILE = config.DATA_DIR / "sound-presets.json"


def fx_clean(fx: dict | None) -> dict:
    """Ползунки в своих пределах: из островка и из голоса приходит что угодно."""
    out = {**FX, "eq": list(FX["eq"])}
    lim = {"speed": (0.5, 1.5), "reverb": (0, 1), "bass": (0, 15), "louder": (0, 10), "lofi": (0, 1), "hifi": (0, 1)}
    for k, (lo, hi) in lim.items():
        try:
            out[k] = min(hi, max(lo, float((fx or {}).get(k, out[k]))))
        except (TypeError, ValueError):
            pass
    eq = (fx or {}).get("eq")
    if isinstance(eq, list):
        for i, g in enumerate(eq[:5]):
            try:
                out["eq"][i] = min(12.0, max(-12.0, float(g)))
            except (TypeError, ValueError):
                pass
    return out


def fx_chain(fx: dict) -> str:
    """Ползунки → фильтры ffmpeg для mpv. Пустая строка — звук как есть."""
    f, parts = fx_clean(fx), []
    parts += [f"equalizer=f={hz}:t=o:w=1.2:g={g:g}" for hz, g in zip(EQ_HZ, f["eq"]) if g]
    if f["bass"]:
        parts.append(f"bass=g={f['bass']:g}:f=90")
    if f["lofi"]:       # приглушённый верх и узкая полоса — как с кассеты
        parts.append(f"lowpass=f={round(16000 - f['lofi'] * 12500)},highpass=f={round(20 + f['lofi'] * 180)}")
    if f["hifi"]:       # больше воздуха сверху и шире стерео
        parts.append(f"treble=g={f['hifi'] * 6:g}:f=8000,extrastereo=m={1 + f['hifi'] * 0.6:g}")
    if f["reverb"]:
        r = f["reverb"]
        parts.append(f"aecho=0.8:{0.4 + r * 0.4:.2f}:{round(40 + r * 60)}|{round(90 + r * 100)}:{r * 0.5:.2f}|{r * 0.3:.2f}")
    if f["louder"]:
        parts.append(f"volume={f['louder']:g}dB")
    if parts:           # бас и «громче» иначе хрипят на пиках
        parts.append("alimiter=limit=0.95")
    return ",".join(parts)


def presets() -> dict:
    """Свои пресеты человека поверх готовых."""
    try:
        own = json.loads(PRESETS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        own = {}
    return {**{k: fx_clean(v) for k, v in SOUNDS.items()}, **{k: fx_clean(v) for k, v in own.items() if isinstance(v, dict)}}


def save_preset(name: str, fx: dict | None) -> None:
    try:
        own = json.loads(PRESETS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        own = {}
    if fx is None:
        own.pop(name, None)
    else:
        own[name] = fx_clean(fx)
    PRESETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    PRESETS_FILE.write_text(json.dumps(own, ensure_ascii=False, indent=1), encoding="utf-8")


class MusicPlayer:
    """Background mpv. `on_change(state | None)` is called on the event loop whenever the island should update."""

    PROPS = ("pause", "time-pos", "duration", "playlist", "playlist-pos", "idle-active", "volume", "loop-file", "loop-playlist")

    def __init__(self, on_change: Callable[[dict | None], None], volume: int = 70) -> None:
        self.on_change = on_change
        self.volume = volume  # the user's level; ducking lowers mpv below it for a while
        self._ducked = False
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._req = 0
        self._waiting: dict[int, asyncio.Future] = {}
        self._props: dict = {}
        self._tracks: dict[str, dict] = {}
        self._last_pub: tuple = ()
        self._marked = ""  # трек, который уже записан в историю как игравший
        self._task: asyncio.Task | None = None
        self.loading: dict | None = None  # {"title", "progress"} while a song downloads
        self.shuffle = False
        self.sound, self.fx = "off", fx_clean({})
        self._order: dict[str, int] = {}
        self._seq = 0
        self.source = ""  # what is playing as a whole: a playlist / album / artist name

    # connection
    @property
    def alive(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def attach(self) -> bool:
        """Reconnect to an mpv that outlived a daemon restart (music keeps playing)."""
        if config.WINDOWS or SOCK.exists():  # канал Windows не проверить exists(): stat занял бы его
            try:
                await self._connect()
                return True
            except OSError:
                pass
        return False

    async def ensure(self) -> None:
        if self.alive:
            return
        if await self.attach():
            return
        if config.WINDOWS and not can_play():  # кнопка «Включить» или ползунок раньше первой песни голосом
            from . import modules
            await asyncio.to_thread(modules.parts_in_background, ["music"])
            raise RuntimeError("ставлю свой плеер, это минута-две")
        if not config.WINDOWS:
            # Оба запуска — в потоке: до десяти секунд ожидания в цикле событий — это замёрзший демон (Р-33).
            await asyncio.to_thread(subprocess.run, ["systemctl", "--user", "stop", UNIT], capture_output=True, timeout=10)
            SOCK.unlink(missing_ok=True)
        self.sound, self.fx = "off", fx_clean({})  # новый mpv начинает без slowed/баса, и кнопка не должна врать
        args = ["mpv", "--idle=yes", "--no-video", "--no-terminal", "--audio-display=no",
                f"--input-ipc-server={PIPE if config.WINDOWS else SOCK}",
                "--audio-client-name=JustDay", f"--volume={self.volume}", "--volume-max=200", "--gapless-audio=weak",
                "--keep-open=no", "--prefetch-playlist=yes"]
        if config.load().get("media", {}).get("normalize"):  # тихие треки поднимаются без хрипа (Р2-48)
            args.append("--af=dynaudnorm=f=250:g=15")
        if os.environ.get("JUSTDAY_MPV_AO"):  # tests: JUSTDAY_MPV_AO=null plays silently
            args.append(f"--ao={os.environ['JUSTDAY_MPV_AO']}")
        if config.WINDOWS:  # отсоединённый: музыка переживает перезапуск демона, как служба на Linux
            subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            r = await asyncio.to_thread(
                subprocess.run, ["systemd-run", "--user", f"--unit={UNIT}", "--collect", "--quiet",
                                 "-p", "Description=JustDay music player", "--", *args],
                capture_output=True, text=True, timeout=10)
            if r.returncode:  # no systemd user session: a plain child process
                subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(50):
            await asyncio.sleep(0.1)
            if config.WINDOWS or SOCK.exists():
                try:
                    await self._connect()
                    return
                except OSError:
                    pass
        raise RuntimeError("mpv did not start")

    async def _connect(self) -> None:
        if config.WINDOWS:
            loop = asyncio.get_running_loop()
            reader = asyncio.StreamReader(limit=1 << 22, loop=loop)
            tr, proto = await loop.create_pipe_connection(lambda: asyncio.StreamReaderProtocol(reader, loop=loop), PIPE)
            self._reader, self._writer = reader, asyncio.StreamWriter(tr, proto, reader, loop)
        else:
            self._reader, self._writer = await asyncio.open_unix_connection(str(SOCK), limit=1 << 22)
        self._task = asyncio.create_task(self._read())
        for i, p in enumerate(self.PROPS, 1):
            await self._send(["observe_property", i, p], wait=False)
        vol = await self.command("get_property", "volume")
        if isinstance(vol, (int, float)) and not self._ducked:
            self.volume = round(vol)
        known = _recall_tracks()                                        # after a daemon restart
        self.source = self.source or known.get("source", "")
        saved = known.get("tracks") or {}
        for f in await self.command("get_property", "playlist") or []:
            # a streamed song lives under a long yt-dlp URL: without the note taken when it started, its
            # title on the island would be that URL
            self._tracks.setdefault(f["filename"], saved.get(f["filename"]) or track_for(f["filename"]))

    async def _read(self) -> None:
        try:
            while self._reader:
                line = await self._reader.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if "request_id" in msg and msg.get("request_id") in self._waiting:
                    fut = self._waiting.pop(msg["request_id"])
                    if not fut.done():
                        fut.set_result(msg)
                elif msg.get("event") == "end-file" and msg.get("reason") == "error":
                    spawn(self._revive(msg.get("playlist_entry_id")))
                elif msg.get("event") == "property-change":
                    self._props[msg["name"]] = msg.get("data")
                    self._changed()
        except (OSError, asyncio.CancelledError):
            pass
        finally:
            self._writer = None
            self._props = {}
            self._changed(force=True)

    async def _send(self, cmd: list, wait: bool = True):
        if not self.alive:
            raise RuntimeError("player is not running")
        self._req += 1
        rid = self._req
        fut = asyncio.get_running_loop().create_future()
        if wait:
            self._waiting[rid] = fut
        self._writer.write((json.dumps({"command": cmd, "request_id": rid}) + "\n").encode())
        await self._writer.drain()
        if not wait:
            return None
        try:
            msg = await asyncio.wait_for(fut, 5)
        finally:
            self._waiting.pop(rid, None)
        return msg

    async def command(self, *cmd):
        try:
            msg = await self._send(list(cmd))
        except (TimeoutError, RuntimeError, OSError):
            return None
        return msg.get("data") if msg and msg.get("error") == "success" else None

    async def _revive(self, entry_id) -> None:
        """Песня из потока не открылась — играть её с диска или по свежей ссылке, а не перескакивать.

        Беда 21 дек.: «назад» на песню, начатую из потока, на долю секунды включал её и сразу уходил на
        следующую. Ссылка googlevideo живёт недолго и второй раз не открывается, а mpv на ошибке молча
        берёт следующий элемент очереди. К этому времени песня обычно уже скачана в фонотеку."""
        playlist = await self.command("get_property", "playlist") or []
        i = next((n for n, f in enumerate(playlist) if f.get("id") == entry_id), -1)
        t = self._tracks.get(playlist[i]["filename"]) if i >= 0 else None
        if not t or not t.get("streaming") or not t.get("url") or time.monotonic() - t.get("revived", -60) < 60:
            return  # не поток или уже чинили только что: второй круг значит, что не поможет и это
        try:
            local = await asyncio.to_thread(cached_track, t)
            new = {**local, "revived": time.monotonic()} if local else \
                {**t, "file": await asyncio.to_thread(audio_url, t["url"]), "revived": time.monotonic()}
        except Exception as e:
            log.warning("песня из потока не открылась и не восстановилась: %s", e)
            return
        self._tracks[new["file"]] = new
        self._order[new["file"]] = self._order.get(playlist[i]["filename"], 1 << 30)
        await self.command("loadfile", new["file"], "insert-at", i, _title_opt(new))
        await self.command("playlist-remove", i + 1)
        await self.command("playlist-play-index", i)
        _remember_tracks(self.source, self._tracks)

    # state
    def state(self) -> dict | None:
        p = self._props
        playlist = p.get("playlist") or []
        pos = p.get("playlist-pos")
        ended = not self.alive or not playlist or (p.get("idle-active") and (pos is None or pos < 0))
        if ended and not self.loading:
            return None
        cur = playlist[pos]["filename"] if isinstance(pos, int) and 0 <= pos < len(playlist) else ""
        t = self._tracks.get(cur) or (track_for(cur) if cur else {})
        nxt = playlist[pos + 1]["filename"] if isinstance(pos, int) and 0 <= pos < len(playlist) - 1 else ""
        start = pos if isinstance(pos, int) and pos >= 0 else 0
        queue = [{"i": i, "title": (self._tracks.get(f["filename"]) or track_for(f["filename"])).get("title", ""),
                  "artist": (self._tracks.get(f["filename"]) or {}).get("artist", ""),
                  "thumb": (self._tracks.get(f["filename"]) or {}).get("thumb", ""),
                  "cover": cover_color(self._tracks.get(f["filename"]) or {})}
                 for i, f in enumerate(playlist[max(0, start - 2):start + 40], max(0, start - 2))]
        return {"repeat": self.repeat, "shuffle": self.shuffle, "sound": self.sound, "fx": self.fx, "like": t.get("like", 0),
                "presets": sorted(presets()),
                "source": self.source, "queue": queue,"title": t.get("title") or (self.loading or {}).get("title", ""), "artist": t.get("artist", ""),
                "thumb": t.get("thumb", ""), "file": cur, "url": t.get("url", ""),
                # what the music is about, when that is known; otherwise the brightest pixel of the cover
                "color": palette.color(t.get("title", ""), t.get("artist", "")) or cover_color(t),
                "cover": cover_color(t),   # the artwork's own colour, which the question takes into account
                "pos": round(float(p.get("time-pos") or 0), 1), "duration": round(float(p.get("duration") or t.get("duration") or 0), 1),
                "paused": bool(p.get("pause")) or not cur, "index": pos if isinstance(pos, int) else -1, "count": len(playlist),
                "next": (self._tracks.get(nxt) or track_for(nxt)).get("title", "") if nxt else "",
                "volume": self.volume, "loading": self.loading}

    def remember(self) -> None:
        """Write down what is in the playlist, so a restart of the daemon knows the titles again."""
        _remember_tracks(self.source, self._tracks)

    def refresh(self) -> None:
        """Republish the state although nothing in mpv moved — a track's colour has just been learned."""
        self._changed(force=True)

    def _changed(self, force: bool = False) -> None:
        s = self.state()
        key = None if s is None else (s["file"], s["paused"], int(s["pos"]), s["duration"], s["count"], s["index"],
                                      s["volume"], json.dumps(s["loading"]), s["repeat"], s["shuffle"], s["source"])
        if force or key != self._last_pub:
            self._last_pub = key
            self.on_change(s)
        if s and s["file"] and not s["paused"] and s["file"] != self._marked:
            t = self._tracks.get(s["file"]) or track_for(s["file"])
            if mark_played(t) or not t.get("id"):  # без id и без записи — не песня фонотеки, не ждём её
                self._marked = s["file"]

    @property
    def repeat(self) -> str:
        """off | all | one"""
        lf, lp = self._props.get("loop-file"), self._props.get("loop-playlist")
        on = lambda v: v not in (None, False, "no", 0)  # noqa: E731
        return "one" if on(lf) else "all" if on(lp) else "off"

    @property
    def active(self) -> bool:
        s = self.state()
        return bool(s and s["file"])

    @property
    def playing(self) -> bool:
        s = self.state()
        return bool(s and s["file"] and not s["paused"])

    # control
    async def load(self, tracks: list[dict], mode: str = "replace") -> None:
        """mode: replace (play now) | append (after the queue) | next (right after the current song)."""
        import random
        await self.ensure()
        if mode == "replace":
            self.shuffle = False
            self._order.clear()
        for i, t in enumerate(tracks):
            self._tracks[t["file"]] = t
            self._seq += 1
            self._order.setdefault(t["file"], self._seq)  # the order songs were added: "shuffle off" returns to it
            flag = {"replace": "replace" if i == 0 else "append", "append": "append-play", "next": "insert-next"}[mode]
            if mode == "next" and i:
                flag = "append"
            if flag in ("append", "append-play") and self.shuffle:  # shuffled: new songs land somewhere after this one
                pos = await self.command("get_property", "playlist-pos")
                count = await self.command("get_property", "playlist-count") or 0
                if isinstance(pos, int) and 0 <= pos < count - 1:
                    await self.command("loadfile", t["file"], "insert-at", random.randint(pos + 1, count), _title_opt(t))
                    continue
            await self.command("loadfile", t["file"], flag, -1, _title_opt(t))
        _remember_tracks(self.source, self._tracks)
        if mode == "replace":
            await self.command("set_property", "pause", False)

    async def toggle(self) -> None:
        await self.command("cycle", "pause")

    async def pause(self) -> None:
        await self.command("set_property", "pause", True)

    async def resume(self) -> None:
        await self.command("set_property", "pause", False)

    async def set_like(self, like: int) -> None:
        """Нравится / не нравится — песне, что играет. «Не нравится» сразу переключает дальше."""
        cur = (self.state() or {}).get("file") or ""
        if not cur:
            return
        t = self._tracks.get(cur) or track_for(cur)
        await asyncio.to_thread(mark_liked, t, like)
        self._tracks[cur] = {**t, "like": like}
        if like == -1:
            await self.next()
        self._changed(force=True)

    async def next(self) -> None:
        s = self.state()
        if s and s["file"] and s["duration"] > 60 and s["pos"] < 30:  # выключил в первые полминуты — «не нравится»
            mark_skipped(self._tracks.get(s["file"]) or track_for(s["file"]))
        await self.command("playlist-next", "force")

    async def prev(self) -> None:
        if float(self._props.get("time-pos") or 0) > 5 or (self._props.get("playlist-pos") or 0) <= 0:
            await self.command("seek", 0, "absolute")
        else:
            await self.command("playlist-prev", "force")

    async def jump(self, index: int) -> None:
        await self.command("playlist-play-index", int(index))
        await self.resume()

    async def set_repeat(self, mode: str) -> None:
        """off | all | one | cycle (off → all → one → off, like a phone)"""
        if mode == "cycle":
            mode = {"off": "all", "all": "one", "one": "off"}[self.repeat]
        await self.command("set_property", "loop-file", "inf" if mode == "one" else "no")
        await self.command("set_property", "loop-playlist", "inf" if mode == "all" else "no")

    async def _reorder(self, target: list[str]) -> None:
        live = [f["filename"] for f in await self.command("get_property", "playlist") or []]
        for i, name in enumerate(target):
            j = live.index(name) if name in live else -1
            if j > i:
                await self.command("playlist-move", j, i)
                live.insert(i, live.pop(j))

    async def set_shuffle(self, on: bool | None = None) -> None:
        """Like a phone: the song that plays stays and goes first, the rest is shuffled after it;
        switching it off puts everything back in the order it was added."""
        import random
        on = (not self.shuffle) if on is None else on
        files = [f["filename"] for f in await self.command("get_property", "playlist") or []]
        pos = await self.command("get_property", "playlist-pos")
        if on != self.shuffle and files:
            cur = files[pos] if isinstance(pos, int) and 0 <= pos < len(files) else None
            if on:
                rest = [f for f in files if f != cur]
                random.shuffle(rest)
                target = ([cur] if cur else []) + rest
            else:
                target = sorted(files, key=lambda f: self._order.get(f, 1 << 30))
            await self._reorder(target)
        self.shuffle = on
        self._changed(force=True)

    async def set_sound(self, mode: str, fx: dict | None = None) -> None:
        """Как в grab: slowed на ночь (медленнее, ниже и с отзвуком), bass для машины, sped up для зала,
        или свои ползунки (`fx`). Скорость без коррекции высоты — так звучат настоящие slowed/sped up."""
        fx = fx_clean(presets().get(mode) if fx is None else fx)
        chain = fx_chain(fx)
        await self.command("set_property", "audio-pitch-correction", fx["speed"] == 1.0)
        await self.command("set_property", "speed", fx["speed"])
        await self.command("af", "remove", "@fx")
        if chain:
            await self.command("af", "add", f"@fx:lavfi=[{chain}]")
        self.sound, self.fx = mode, fx
        self._changed(force=True)

    async def seek(self, seconds: float) -> None:
        await self.command("seek", max(0.0, seconds), "absolute")

    async def stop(self) -> None:
        await self.command("stop")
        self._tracks.clear()
        _remember_tracks("", {})
        self.source = ""
        self.shuffle = False
        self.loading = None
        self._changed(force=True)

    async def set_volume(self, value: int) -> None:
        self.volume = max(0, min(200, int(value)))
        if not self._ducked:
            await self.command("set_property", "volume", self.volume)
        self._changed()

    async def duck(self, on: bool) -> None:
        """Quieter while the assistant listens or talks (like a phone lowers music for the navigator)."""
        if on == self._ducked or not self.alive:
            return
        self._ducked = on
        await self.command("set_property", "volume", round(self.volume * 0.25) if on else self.volume)

    def set_loading(self, loading: dict | None) -> None:
        self.loading = loading
        self._changed(force=True)
