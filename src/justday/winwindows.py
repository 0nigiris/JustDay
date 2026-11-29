"""Окна на Windows: список, фокус, сворачивание и закрытие через user32, без powershell.

На Linux то же делает скрипт KWin (desktop.windows). Здесь отдаются те же поля и понимаются те же
действия, поэтому «закрой дискорд», «сверни браузер», док и сцены работают без своих веток.
Powershell не берём: каждый его запуск из отсоединённого демона мигал окном консоли и стоил
полсекунды, а окна спрашивают часто (док, «я ушёл»).
"""
import ctypes
from ctypes import wintypes

from . import config
from .desktop import win_icon

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
dwmapi = ctypes.windll.dwmapi
shell32 = ctypes.windll.shell32

WM_CLOSE = 0x0010
SW_MINIMIZE, SW_RESTORE = 6, 9
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x80, 0x40000
DWMWA_CLOAKED = 14
VK_MENU, KEYEVENTF_KEYUP = 0x12, 2


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.MonitorFromWindow.restype = wintypes.HANDLE
kernel32.OpenProcess.restype = wintypes.HANDLE


def _exe(pid: int) -> str:
    """Полный путь к exe процесса: имя для сопоставления, путь — для значка в доке."""
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION: хватает и для чужих
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value
    finally:
        kernel32.CloseHandle(h)


def _is_app_window(hwnd) -> bool:
    """То, что видно на панели задач: видимое, своё (не диалог чужого окна), не служебное, не спрятанное.

    Спрятанные (cloaked) — это открытые «на всякий случай» окна программ из Store и окна с других
    рабочих столов: видимыми они считаются, а на экране их нет."""
    if not user32.IsWindowVisible(hwnd) or not user32.GetWindowTextLengthW(hwnd):
        return False
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    if ex & WS_EX_TOOLWINDOW or (user32.GetWindow(hwnd, GW_OWNER) and not ex & WS_EX_APPWINDOW):
        return False
    cloaked = wintypes.DWORD()
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return not cloaked.value


def _info(hwnd, active) -> dict:
    title = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
    user32.GetWindowTextW(hwnd, title, len(title))
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    mi = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
    m = mi.rcMonitor
    minimized = bool(user32.IsIconic(hwnd))
    full = not minimized and (r.left, r.top, r.right, r.bottom) == (m.left, m.top, m.right, m.bottom)
    # ponytail: программы из Store все называются ApplicationFrameHost; настоящее имя — через
    # дочернее окно CoreWindow, если «закрой калькулятор» понадобится.
    exe = _exe(pid.value)
    return {"id": str(int(hwnd)), "app": exe.rsplit("\\", 1)[-1].removesuffix(".exe").removesuffix(".EXE"),
            "icon": win_icon(exe), "title": title.value, "pid": pid.value,
            "active": int(hwnd) == int(active or 0), "minimized": minimized, "full": full,
            "x": r.left, "y": r.top, "w": r.right - r.left, "h": r.bottom - r.top}


def _focus(hwnd) -> None:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    # Windows отдаёт фокус только тому, кто сам последним получил ввод. Демон в фоне его не получал,
    # и без отпущенного Alt окно лишь мигало на панели задач вместо того, чтобы выйти вперёд.
    # Внутри Alt — ничья клавиша 0xE8: голый Alt открывал у окна строку меню, и она съедала первую
    # букву набранного следом текста («ривет» вместо «Привет»).
    if user32.GetForegroundWindow() == hwnd:
        return
    user32.keybd_event(VK_MENU, 0, 0, 0)
    for flag in (0, KEYEVENTF_KEYUP):
        user32.keybd_event(0xE8, 0, flag, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    user32.SetForegroundWindow(hwnd)


def windows(action: str = "list", query: str = "", wid: str = "") -> list[dict]:
    """Те же действия, что у KWin-скрипта: list, active, focus, wake, minimize, close, close_app, close_active."""
    found = []
    cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(
        lambda h, _: found.append(h) or True)
    user32.EnumWindows(cb, 0)  # сверху вниз по стопке: первым идёт то, что ближе к человеку
    active = user32.GetForegroundWindow()
    q = query.lower()
    out = []
    for hwnd in found:
        if not _is_app_window(hwnd):
            continue
        w = _info(hwnd, active)
        if wid and w["id"] != wid:
            continue
        if action in ("active", "close_active") and not w["active"]:
            continue
        hay = (w["app"] if action == "close_app" else f"{w['app']} {w['title']}").lower()
        if q and q not in hay and q != w["id"]:  # поиск переходит к окну по его номеру (launcher.run)
            continue
        if action == "wake" and not w["minimized"]:
            continue
        if action in ("close", "close_app", "close_active"):
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)  # как крестик: программа может спросить «сохранить?»
        elif action in ("focus", "wake"):
            _focus(hwnd)
        elif action == "minimize":
            user32.ShowWindow(hwnd, SW_MINIMIZE)
        out.append(w)
        if action in ("focus", "wake"):
            break
    return out


class _APPBARDATA(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uCallbackMessage", wintypes.UINT),
                ("uEdge", wintypes.UINT), ("rc", wintypes.RECT), ("lParam", wintypes.LPARAM)]


def _taskbar_was():
    return config.STATE_DIR / "taskbar-was"


def taskbar(hide: bool) -> None:
    """Спрятать или вернуть панель задач. Обратимо: автоскрытие плюс само окно панели, реестр не трогаем.

    Прежнее автоскрытие человека лежит в файле, а не в памяти: островок, упавший или снятый
    `taskkill /F` при удалении, иначе оставлял человека без панели задач насовсем. Пока файл есть,
    панель спрятана нами, и следующий запуск или удаление (`justday taskbar show`) её вернёт."""
    shell32.SHAppBarMessage.restype = ctypes.c_size_t
    abd = _APPBARDATA(cbSize=ctypes.sizeof(_APPBARDATA))
    mark = _taskbar_was()
    if hide:
        if not mark.exists():
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text(str(int(shell32.SHAppBarMessage(4, ctypes.byref(abd)))))  # ABM_GETSTATE
        abd.lParam = 1  # ABS_AUTOHIDE
    else:
        if not mark.exists():
            return  # не мы прятали — не нам и возвращать
        abd.lParam = int(mark.read_text() or 0)
    shell32.SHAppBarMessage(10, ctypes.byref(abd))  # ABM_SETSTATE
    taskbar_windows(hide)
    if not hide:
        mark.unlink(missing_ok=True)


def taskbar_windows(hide: bool) -> None:
    for cls in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):  # главная и панели на других мониторах
        h = user32.FindWindowW(cls, None)
        while h:
            if bool(user32.IsWindowVisible(h)) == hide:
                user32.ShowWindow(h, 0 if hide else 5)  # SW_HIDE / SW_SHOW
            h = user32.FindWindowExW(None, h, cls, None)


# ───────────── руки и глаза: щелчок, клавиши, снимок ─────────────
# Координаты везде в настоящих пикселях: без этого на экране с масштабом 125 % окна и снимок
# считались бы в «логических» точках, а SetCursorPos — в своих, и щелчок уходил бы мимо кнопки.
try:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2; если уже задано — молча нет
except AttributeError:  # Windows 8.1 и старше
    pass
gdi32 = ctypes.windll.gdi32
for _f in ("GetDC", "CreateCompatibleDC", "CreateCompatibleBitmap", "SelectObject"):
    getattr(user32 if _f == "GetDC" else gdi32, _f).restype = wintypes.HANDLE  # 64 бита: иначе ручка обрежется
gdi32.CreateCompatibleDC.argtypes = [wintypes.HANDLE]
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
gdi32.BitBlt.argtypes = [wintypes.HANDLE, *[ctypes.c_int] * 4, wintypes.HANDLE, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
gdi32.GetDIBits.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                            ctypes.c_void_p, wintypes.UINT]
gdi32.DeleteObject.argtypes = gdi32.DeleteDC.argtypes = [wintypes.HANDLE]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HANDLE]

MOUSE = {1: (0x2, 0x4), 2: (0x20, 0x40), 3: (0x8, 0x10)}  # кнопка → (нажата, отпущена) для mouse_event
VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "super": 0x5B, "meta": 0x5B,
      "return": 0x0D, "enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B, "space": 0x20, "backspace": 0x08,
      "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "page_up": 0x21, "pagedown": 0x22, "page_down": 0x22,
      "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D, "print": 0x2C,
      **{f"f{i}": 0x6F + i for i in range(1, 13)}}


def click(x: int, y: int, button: int = 1, double: bool = False) -> dict:
    if button not in MOUSE:
        return {"ok": False, "error": "кнопка 1, 2 или 3"}
    user32.SetCursorPos(int(x), int(y))
    down, up = MOUSE[button]
    for _ in range(2 if double else 1):
        user32.mouse_event(down, 0, 0, 0, 0)
        user32.mouse_event(up, 0, 0, 0, 0)
    return {"ok": True, "x": int(x), "y": int(y), "button": button, "double": double, "how": "user32"}


def keys(combo: str) -> dict:
    """«ctrl+s», «alt+Tab», «Return» — те же имена, что у xdotool, чтобы мозгу не учить второй словарь."""
    codes = []
    for k in combo.lower().split("+"):
        if k in VK:
            codes.append(VK[k])
        elif len(k) == 1:
            codes.append(user32.VkKeyScanW(ord(k)) & 0xFF)
        else:
            return {"ok": False, "error": f"не знаю клавишу {k}"}
    for c in codes:
        user32.keybd_event(c, 0, 0, 0)
    for c in reversed(codes):
        user32.keybd_event(c, 0, KEYEVENTF_KEYUP, 0)
    return {"ok": True, "keys": combo, "how": "user32"}


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):  # union урезан до клавиатуры, но размер — как у самого большого (мышь)
    _fields_ = [("type", wintypes.DWORD), ("ki", _KEYBDINPUT), ("_pad", ctypes.c_byte * 8)]


def type_text(text: str) -> dict:
    """Набрать текст как есть, любой раскладкой: буквы идут юникодом, а не клавишами, поэтому
    русский текст не превращается в «ghbdtn» на английской раскладке."""
    seq = []
    for unit in text.encode("utf-16-le").hex(" ", 2).split():  # суррогатные пары — двумя событиями, как ждёт Windows
        cu = int.from_bytes(bytes.fromhex(unit), "little")
        for up in (0, KEYEVENTF_KEYUP):
            seq.append(_INPUT(type=1, ki=_KEYBDINPUT(wScan=cu, dwFlags=0x4 | up)))  # KEYEVENTF_UNICODE
    arr = (_INPUT * len(seq))(*seq)
    sent = user32.SendInput(len(seq), arr, ctypes.sizeof(_INPUT))
    return {"ok": sent == len(seq), "typed": len(text), "how": "user32"}


class _BMI(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("rest", wintypes.DWORD * 5), ("colors", wintypes.DWORD * 3)]


def grab(x: int, y: int, w: int, h: int) -> bytes:
    """Кусок экрана как BGRA сверху вниз. GDI, а не Qt: Qt считает в логических точках."""
    screen = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, w, h)
    old = gdi32.SelectObject(mem, bmp)
    try:
        gdi32.BitBlt(mem, 0, 0, w, h, screen, x, y, 0x00CC0020 | 0x40000000)  # SRCCOPY | CAPTUREBLT (меню, подсказки)
        bmi = _BMI(biSize=40, biWidth=w, biHeight=-h, biPlanes=1, biBitCount=32)
        buf = ctypes.create_string_buffer(w * h * 4)
        if gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bmi), 0) != h:
            raise RuntimeError("экран не снялся")
        return buf.raw
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, screen)


def screenshot(all_screens: bool = False, full: bool = False) -> dict:
    """То же, что cli.screenshot на Linux: активное окно (или все мониторы) в JPEG и пересчёт в экран."""
    import time

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    win = [] if all_screens else windows("active")
    if win and win[0]["w"] > 0 and not win[0]["minimized"]:
        w = win[0]
        x, y, ww, wh, title, app = w["x"], w["y"], w["w"], w["h"], f"{w['app']}: {w['title']}", w["app"]
    else:  # весь виртуальный экран: все мониторы, левый может уходить в минус
        x, y, ww, wh = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        title, app = "all monitors", ""
    img = QImage(grab(x, y, ww, wh), ww, wh, ww * 4, QImage.Format.Format_RGB32)
    limit = 10000 if full else (1600 if win else 1800)
    scale = min(1.0, limit / ww)
    if scale < 1:
        img = img.scaledToWidth(int(ww * scale), Qt.TransformationMode.SmoothTransformation)
    out = config.STATE_DIR / "screen"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.jpg"):  # хранить один, а не копить снимки чужого экрана
        old.unlink(missing_ok=True)
    jpg = out / f"screen-{int(time.time() * 1000)}.jpg"
    if not img.save(str(jpg), "JPG", 85):
        raise RuntimeError("снимок не сохранился")
    return {"path": str(jpg), "window": title, "app": app, "width": ww, "height": wh,
            "origin_x": x, "origin_y": y, "scale": round(scale, 4),
            "to_screen": "screen_x = origin_x + image_x / scale; screen_y = origin_y + image_y / scale"}
