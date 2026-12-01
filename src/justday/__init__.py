import sys


def _hide_consoles(subprocess) -> None:
    """На Windows демон живёт без консоли (DETACHED_PROCESS, host.py), и каждый консольный ребёнок —
    powershell, where, ffmpeg — открывал своё чёрное окно поверх островка (27 нояб.: «никаких лишних
    окон»). Вызовов subprocess полсотни в разных файлах, asyncio идёт через тот же Popen, поэтому
    прятать здесь, один раз, а не в каждом вызове. Кто сам просит консоль или отсоединение — тому не мешаем.

    Здесь же и кодировка: программы Windows пишут в cp866, наши — в UTF-8, и одна чужая буква роняла
    чтение целиком (1 дек.: шаг цикла падал на None вместо текста). Читаем UTF-8, нечитаемое — «�»."""
    init = subprocess.Popen.__init__
    own = subprocess.CREATE_NEW_CONSOLE | subprocess.DETACHED_PROCESS

    def quiet(self, *args, creationflags=0, **kw):
        if not creationflags & own:
            creationflags |= subprocess.CREATE_NO_WINDOW
        if kw.get("text") or kw.get("universal_newlines") or kw.get("encoding") or kw.get("errors"):
            kw["encoding"] = kw.get("encoding") or "utf-8"
            kw["errors"] = kw.get("errors") or "replace"
        init(self, *args, creationflags=creationflags, **kw)

    subprocess.Popen.__init__ = quiet


def _trust_roots() -> None:
    """Windows подгружает корневые сертификаты по одному, когда их спросит браузер, а Python видит только
    уже подгруженные. На чистой системе (1 дек.) не открывались ни OpenRouter, ни GitHub, ни обложки:
    верный ключ выглядел негодным. Набор certifi добавляется к системному, а не вместо него."""
    import os

    try:
        import certifi
    except ImportError:
        return
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())


if sys.platform == "win32":
    import subprocess

    _hide_consoles(subprocess)
    _trust_roots()
