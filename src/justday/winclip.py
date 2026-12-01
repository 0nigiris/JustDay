"""Буфер обмена на Windows через user32: ни wl-paste, ни xclip там нет, и история буфера не собиралась вовсе.

Без powershell: каждый его запуск стоит полсекунды, а в буфер надо заглядывать раз в секунду."""
import ctypes
import struct
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)  # своя копия: argtypes общей windll правят все подряд
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.argtypes = kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalSize.restype = ctypes.c_size_t

CF_DIB, CF_UNICODETEXT = 8, 13
MAX_BYTES = 64 << 20  # несжатый снимок 4K — 33 МБ; больше в историю всё равно не берём

sequence = user32.GetClipboardSequenceNumber  # растёт при каждом копировании; дешевле, чем читать содержимое


class _Open:
    """Буфер один на всю машину: пока его держит другая программа, открыть нельзя. Ждём недолго."""

    def __enter__(self):
        for _ in range(10):
            if user32.OpenClipboard(None):
                return self
            time.sleep(0.02)
        raise OSError("буфер обмена занят другой программой")

    def __exit__(self, *_):
        user32.CloseClipboard()


def _bytes(fmt: int) -> bytes:
    h = user32.GetClipboardData(fmt) if user32.IsClipboardFormatAvailable(fmt) else None
    size = kernel32.GlobalSize(h) if h else 0
    if not size or size > MAX_BYTES:
        return b""
    ptr = kernel32.GlobalLock(h)
    if not ptr:
        return b""
    try:
        return ctypes.string_at(ptr, size)
    finally:
        kernel32.GlobalUnlock(h)


def _fmt(name: str) -> int:
    return user32.RegisterClipboardFormatW(name)


def secret() -> bool:
    """Менеджеры паролей помечают копирование: «в историю не класть». Договорённость самой Windows (Win+V)."""
    if any(user32.IsClipboardFormatAvailable(_fmt(n)) for n in
           ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")):
        return True
    with _Open():
        flag = _bytes(_fmt("CanIncludeInClipboardHistory"))
    return bool(flag) and not any(flag[:4])


def text() -> str | None:
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    with _Open():
        raw = _bytes(CF_UNICODETEXT)
    return raw.decode("utf-16-le", errors="replace").split("\0", 1)[0]


def image() -> bytes:
    """Картинка из буфера как PNG; b"" — картинки нет. «Ножницы» кладут готовый PNG, остальные — только DIB."""
    png = _fmt("PNG")
    if not (user32.IsClipboardFormatAvailable(png) or user32.IsClipboardFormatAvailable(CF_DIB)):
        return b""
    with _Open():
        if got := _bytes(png):
            return got
        dib = _bytes(CF_DIB)
    return _dib_to_png(dib)


def _dib_to_png(dib: bytes) -> bytes:
    if len(dib) < 40:
        return b""
    from PySide6.QtCore import QBuffer
    from PySide6.QtGui import QImage

    # DIB — это BMP без 14 байт заголовка; смещение точек зависит от палитры и масок цвета.
    head, bits, comp, used = (*struct.unpack_from("<I", dib, 0), *struct.unpack_from("<H", dib, 14),
                              *struct.unpack_from("<I", dib, 16), *struct.unpack_from("<I", dib, 32))
    palette = (used or (1 << bits if bits <= 8 else 0)) * 4
    masks = 12 if comp == 3 and head == 40 else 0
    bmp = b"BM" + struct.pack("<IHHI", 14 + len(dib), 0, 0, 14 + head + masks + palette) + dib
    img = QImage.fromData(bmp, "BMP")
    if img.isNull():
        return b""
    out = QBuffer()
    out.open(QBuffer.OpenModeFlag.WriteOnly)
    img.save(out, "PNG")
    return bytes(out.data())


def _put(items: dict[int, bytes]) -> bool:
    with _Open():
        user32.EmptyClipboard()
        ok = True
        for fmt, data in items.items():
            h = kernel32.GlobalAlloc(0x2, len(data))  # GMEM_MOVEABLE: иначе буфер его не примет
            ctypes.memmove(kernel32.GlobalLock(h), data, len(data))
            kernel32.GlobalUnlock(h)
            if not user32.SetClipboardData(fmt, h):  # принял — память теперь его
                kernel32.GlobalFree(h)
                ok = False
        return ok


def put_text(body: str) -> bool:
    return _put({CF_UNICODETEXT: (body + "\0").encode("utf-16-le")})


def put_image(path: str) -> bool:
    from PySide6.QtCore import QBuffer
    from PySide6.QtGui import QImage

    img = QImage(path)
    if img.isNull():
        return False
    bmp = QBuffer()
    bmp.open(QBuffer.OpenModeFlag.WriteOnly)
    img.convertToFormat(QImage.Format.Format_RGB32).save(bmp, "BMP")
    with open(path, "rb") as f:
        png = f.read()
    return _put({_fmt("PNG"): png, CF_DIB: bytes(bmp.data())[14:]})  # Paint и Word понимают только DIB
