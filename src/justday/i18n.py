"""User-facing phrases of the backend (spoken lines, island details, notifications) in the chosen language.

Source strings are Russian; `t("…", name=value)` returns the translation for `[user] language = "en"` and fills
`{placeholders}`. Messages meant only for the brain stay Russian — the model understands any language.
"""
from __future__ import annotations

from . import config

EN = {
    # daemon
    "Клод взялся за задачу": "Claude took on the task",
    "Почта недоступна": "Mail unavailable",
    "Ошибка мозга": "Brain error",
    "Вход в Claude истёк. Открываю окно входа: войди, и я снова отвечу.": "Your Claude sign-in expired. Opening the sign-in window: sign in and I'll answer again.",
    "Голос не узнан": "Voice not recognized",
    "Не получилось открыть календарь.": "Couldn't open the calendar.",
    "Слишком тихо — говорите ближе к микрофону": "Too quiet — speak closer to the microphone",
    "Почта · локально": "Mail · local",
    "Локальная модель для почты не отвечает.": "The local mail model is not responding.",
    "Отменено": "Cancelled",
    "картинка": "picture", "видео": "video", "звук": "audio", "озвучка": "voice-over", "3D-модель": "3D model",
    "субтитры": "subtitles",
    "Не получилось связаться с мозгом. Подробности в логе.": "Couldn't reach the brain. Details are in the log.",
    "Нужно подтверждение. Разрешить?": "Confirmation needed. Allow?",
    "Нужно подтверждение: {what}. Разрешить?": "Confirmation needed: {what}. Allow?",
    "{to}: «{text}». Отправить?": "{to}: “{text}”. Send it?",
    "{a} или {b}?": "{a} or {b}?",
    "В фонотеке нет, ищу на ютубе.": "Not in your library, searching YouTube.",
    "Разрешить": "Allow",
    "Отклонить": "Deny",
    "JustDay просит подтверждение": "JustDay needs confirmation",
    "Сказать, о чём?": "Shall I tell you what it's about?",
    # tool labels on the island
    "Смотрю на экран": "Looking at the screen",
    "Печатаю «{text}»": "Typing “{text}”",
    "Перетаскиваю": "Dragging",
    "Нажимаю в окне": "Clicking in the window",
    "Нажимаю клавиши": "Pressing keys",
    "Действую в окне": "Working in the window",
    "Браузер: {what}": "Browser: {what}",
    "Смотрю, какие окна открыты": "Checking open windows",
    "Переключаю окно": "Switching windows",
    "Ищу кнопку": "Looking for a button",
    "Изучаю окно": "Inspecting the window",
    "Управляю рабочим столом": "Controlling the desktop",
    "Ищу в интернете: {q}": "Searching the web: {q}",
    "Читаю {what}": "Reading {what}",
    "Правлю {what}": "Editing {what}",
    "Пишу {what}": "Writing {what}",
    "Ищу в файлах": "Searching files",
    "Выполняю команду": "Running a command",
    "Гит": "Git",
    "Смотрю файлы": "Reading files",
    "Запускаю скрипт": "Running a script",
    "Считаю в Python": "Computing in Python",
    "Запрашиваю из сети": "Fetching from the web",
    "Работаю с медиа": "Working with media",
    "Навык: {name}": "Skill: {name}",
    "Думаю глубже: {what}": "Thinking harder: {what}",
    "субагент": "subagent",
    # weather
    "Ясно": "Clear", "Малооблачно": "Mostly clear", "Переменная облачность": "Partly cloudy", "Пасмурно": "Overcast",
    "Туман": "Fog", "Морось": "Drizzle", "Дождь": "Rain", "Ливень": "Showers", "Снег": "Snow", "Снегопад": "Heavy snow",
    "Гроза": "Thunderstorm",
    # calendar
    "{when} в календаре ничего нет.": "Nothing in the calendar {when}.",
    "весь день — {title}": "all day — {title}",
    "в {time} — {title}": "at {time} — {title}",
    " И ещё {n}.": " And {n} more.",
    "{when} {n} {word}: ": "{when}: {n} {word}: ",
    "сегодня": "today", "завтра": "tomorrow", "на этой неделе": "this week",
    "событие": "event", "события": "events", "событий": "events",
    "Без названия": "Untitled",
    # morning briefing
    "{city}: {temp}°, {text}, днём до {max}°.": "{city}: {temp}°, {text}, up to {max}° during the day.",
    "В {time} — {title}.": "At {time} — {title}.", "Дальше сегодня ещё {n}.": "{n} more later today.",
    "В календаре на сегодня пусто.": "Nothing in the calendar today.",
    "Важных писем: {n}.": "Important mail: {n}.",
    "Со вчера висит: {what}.": "Left from yesterday: {what}.",
    "Со вчера висит {n}, первое — {what}.": "{n} left from yesterday, first — {what}.",
    "сделано": "done", "Не расслышал.": "Didn't catch that.",
    # leaving and coming back
    "Нечего возвращать — я ничего не закрывал.": "Nothing to bring back — I closed nothing.",
    "Вернул: {what}.": "Back: {what}.", "Всё уже открыто.": "Everything is already open.",
    "Нечего закрывать.": "Nothing to close.", "Закрыть: {what}": "Close: {what}",
    "Верну по «я вернулся»": "Brought back by “I'm back”",
    "Закрыл: {what}. Скажите «я вернулся» — открою заново.": "Closed: {what}. Say “I'm back” and I'll open them again.",
    "Не закрылись: {what}.": "Would not close: {what}.",
    # instant commands
    "пауза": "paused", "воспроизведение": "playing", "следующий трек": "next track", "предыдущий трек": "previous track",
    "громкость +10%": "volume +10%", "громкость −10%": "volume −10%", "звук выключен": "muted", "звук включён": "unmuted",
    "Филин не установлен.": "Filin is not installed.",
    "С Филином не получилось, проверьте в настройках.": "Filin did not switch, please check the settings.",
    "Филин включён. Через пятнадцать секунд первое касание запрёт экран и снимет лицо.":
        "Filin is on. In fifteen seconds the first touch locks the screen and takes a photo.",
    "Филин снят.": "Filin is off.",
    "Готово, теперь я — {who}.": "Done, I am {who} now.",
    "голос выключен": "voice off — answers stay on the island", "голос включён": "voice on",
    "экран заблокирован": "screen locked", "громкость {n}%": "volume {n}%", "открыл {what}": "opened {what}",
    "запустил {what}": "launched {what}", "закрыл {what}": "closed {what}", "свернул {what}": "minimized {what}",
    "переключил на {what}": "switched to {what}",
    # player
    "цвет обновлён": "colour updated", "цвет из обложки": "colour from the cover",
    "цвет выбирается сам": "colour chosen automatically", "выбрано вручную": "chosen by hand",
    "играет {what}": "playing {what}", "музыка продолжается": "music resumed", "музыка выключена": "music stopped",
    "Нечего вернуть": "Nothing to bring back",
    "сначала": "from the start", "перемотал": "skipped to the spot", "видео закрыто": "video closed",
    "Не нашёл «{q}»": "Couldn't find “{q}”", "Не вижу открытого «{q}»": "I don't see “{q}” open", "ищу «{q}»": "searching for “{q}”", "Не получилось включить: {e}": "Couldn't play it: {e}",
    "открыл «{q}» на ютубе": "opened “{q}” on YouTube",
    "Братан, мозга у меня нет: ни одна нейросеть не подключена. Подключи бесплатную в настройках, это минута. А пока могу открыть программу, включить песню или поменять громкость.":
        "Buddy, I have no brain: no AI is connected. Connect a free one in Settings, it takes a minute. Meanwhile I can open an app, play a song or change the volume.",
    "Ищу видео: {q}": "Looking for a video: {q}", "Где включить видео?": "Where should the video play?",
    "В острове": "In the island", "прямо здесь, поверх окон": "right here, above the windows",
    "В окне": "In a window", "отдельный плеер, есть весь экран": "a separate player, can go fullscreen",
    "в браузере, с комментариями": "in the browser, with comments",
    "Где включить: в острове, в окне или на ютубе?": "Where should I play it: in the island, in a window or on YouTube?",
    "переключил": "switched", "повтор выключен": "repeat off", "повтор всего": "repeat all", "повтор песни": "repeat one",
    "вперемешку": "shuffle on", "по порядку": "shuffle off", "обычный звук": "normal sound", "больше баса": "more bass",
    "Бас": "Bass", "Громче": "Louder", "Имя пресета": "Preset name", "Обычный": "Normal", "Отзвук": "Reverb",
    "Скорость": "Speed", "звук настроен": "sound set", "пресет сохранён": "preset saved", "пресет удалён": "preset removed", "запомнил, что нравится": "noted, you like it",
    "больше не поставлю": "won't play it again", "снял отметку": "mark removed",
    "не от чего включить радио": "nothing to start a radio from", "Не сохранилась: {what}": "Couldn't save: {what}",
    "сохраняю в фонотеку": "saving to your library",
    "радио: {what}": "radio: {what}", "радио от «{what}»": "radio from “{what}”",
    "в плейлисте «{name}»: {n}": "in playlist «{name}»: {n}", "убрал из плейлиста": "removed from the playlist",
    "видео в острове": "video in the island", "видео в окне": "video in a window", "видео на YouTube": "video on YouTube",
    # mail
    "Отправил.": "Sent.",
    "Хорошо, не отправляю.": "Okay, not sending.",
    "Сначала скажите «проверь почту».": "Say “check my mail” first.",
    "На какое письмо ответить?": "Which email should I reply to?",
    "Не нашёл адрес для «{who}». Скажите адрес или имя, как в переписке.": "I couldn't find an address for “{who}”. Tell me the address or the name as in your mail.",
    "получателя": "the recipient",
    "Почта не настроена: {e}.": "Mail is not set up: {e}.",
    "Не получилось связаться с почтой.": "Couldn't reach the mail server.",
    " Ещё {n} в рекламе и соцсетях, их не читал.": " {n} more in promotions and social, not read.",
    "Новых важных писем нет.": "No new important emails.",
    "Кому: {to}. Текст: «{body}». Отправить?": "To: {to}. Text: “{body}”. Send it?",
    "Новое письмо от {who}.": "New email from {who}.",
    "{n} новых письма: {who}.": "{n} new emails: {who}.",
    "Войдите в модель: Настройки → Модель": "Sign in to a model: Settings → Model",
    "Вставьте бесплатный ключ в островке — без него Джарвису нечем думать": "Paste a free key in the island: without it Jarvis has nothing to think with",
    "У этой сессии нет окна и она не в tmux — открыть нечего": "This session has no window and is not in tmux: nothing to open",
}


def lang() -> str:
    return config.load()["user"].get("language", "ru")


def t(_source: str, **kw) -> str:
    out = EN.get(_source, _source) if lang() == "en" else _source
    return out.format(**kw) if kw else out


def reply_language_hint() -> str:
    """Appended to local-model prompts so letters and summaries come out in the user's language."""
    return "\nОтвечай на английском языке (answer in English)." if lang() == "en" else ""
