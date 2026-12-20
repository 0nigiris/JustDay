"""Хозяин островка без Quickshell: PySide6 + тот же QML.

Quickshell есть только на Linux/Wayland, а островок хотят и на Windows. Переписывать 77 файлов
QML под другой хозяин — месяц работы и два расходящихся островка. Вместо этого здесь
регистрируются типы с теми же именами и модулями (`Quickshell`, `Quickshell.Io`,
`Quickshell.Wayland`, `Quickshell.Services.*`): что требует системы (процессы, сокет, файлы,
экраны) — на Python, остальное — заглушки на QML в `qs/`. QML островка при этом не меняется.

Запуск: `python island/host.py` (на Linux — для проверки; там островок по-прежнему держит qs).
"""
from __future__ import annotations

import codecs
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote

# Собранный JustDay.exe — это и островок, и Джарвис, и команды: `JustDay.exe daemon`, `JustDay.exe status`.
# Другу не надо ставить Python и pip: всё, что кнопки островка зовут как `justday …`, идёт сюда же.
if getattr(sys, "frozen", False) and len(sys.argv) > 1 and (
        not sys.argv[1].startswith("-") or sys.argv[1] in ("-h", "--help")):
    # Exe собран оконным (--windowed), и у него sys.stdout = None: `JustDay.exe status` молчал бы,
    # а островок не получил бы ответа команды. Берём то, что дал родитель: трубу, файл или консоль.
    for _fd, _name in ((1, "stdout"), (2, "stderr")):
        if getattr(sys, _name) is None:
            try:
                os.fstat(_fd)
                setattr(sys, _name, open(_fd, "w", encoding="utf-8", errors="replace", closefd=False))  # noqa: SIM115 — живёт до выхода
            except OSError:
                import ctypes

                if ctypes.windll.kernel32.AttachConsole(-1):  # запущен из cmd/PowerShell
                    setattr(sys, _name, open("CONOUT$", "w", encoding="utf-8", errors="replace"))  # noqa: SIM115
    for _s in (sys.stdout, sys.stderr):  # консоль Windows в cp1252 падала на «✘» и «✔» проверок
        if _s is not None and hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    from justday.cli import main as _cli

    try:
        _cli(sys.argv[1:])
        _code = 0
    except SystemExit as _e:
        _code = _e.code if isinstance(_e.code, int) else (0 if _e.code is None else 1)
    except BaseException:
        import traceback

        traceback.print_exc()
        _code = 1
    # os._exit, а не sys.exit: после ошибки потоки Whisper и COM держали процесс живым, и
    # `JustDay.exe test stt` висел шесть часов вместо того, чтобы сказать «не вышло».
    import logging

    logging.shutdown()
    for _s in (sys.stdout, sys.stderr):
        if _s is not None:
            _s.flush()
    os._exit(_code)

from PySide6.QtCore import Property, QFileSystemWatcher, QLocale, QLockFile, QObject, QProcess, QProcessEnvironment, QRect, QSaveFile, Qt, QTimer, QUrl, Signal, Slot, qInstallMessageHandler
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QPainter, QPixmap, QRasterWindow, QRegion
from PySide6.QtNetwork import QLocalSocket, QTcpSocket
from PySide6.QtQml import QJSValue, QmlAttached, QmlElement, QmlSingleton, QQmlApplicationEngine, qmlRegisterSingletonType, qmlRegisterType
from PySide6.QtQuick import QQuickImageProvider, QQuickWindow
from shiboken6 import isValid

HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if getattr(sys, "_MEIPASS", None):
    HERE = HERE / "island"
QS = HERE / "qs"
ROOT = HERE  # папка, из которой грузится QML (см. _stage)


def _utf8():
    """Расшифровщик потока: русская буква, разрезанная границей пакета, ждёт своей второй половины."""
    return codecs.getincrementaldecoder("utf-8")("replace").decode


def _list(v) -> list:
    if isinstance(v, QJSValue):
        v = v.toVariant()
    return [str(x) for x in (v or [])]


# ───────────── Quickshell ─────────────
QML_IMPORT_NAME = "Quickshell"
QML_IMPORT_MAJOR_VERSION = 1


class Screen(QObject):
    """Экран в виде Quickshell: x/y/width/height, а настоящий QScreen — для окна.

    Размеры — рабочей области, без панели задач: иначе док вставал поверх неё. Когда панель
    спрятана (настройка «Панель задач»), рабочая область — весь экран, и док садится на край."""

    def __init__(self, s, parent=None):
        super().__init__(parent)
        self._s = s
        s.availableGeometryChanged.connect(self.changed)

    changed = Signal()
    name = Property(str, lambda self: self._s.name(), notify=changed)
    x = Property(int, lambda self: self._s.availableGeometry().x(), notify=changed)
    y = Property(int, lambda self: self._s.availableGeometry().y(), notify=changed)
    width = Property(int, lambda self: self._s.availableGeometry().width(), notify=changed)
    height = Property(int, lambda self: self._s.availableGeometry().height(), notify=changed)
    qscreen = Property(QObject, lambda self: self._s, constant=True)


@QmlElement
@QmlSingleton
class Quickshell(QObject):
    screensChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._screens: list[Screen] = []
        app = QGuiApplication.instance()
        app.screenAdded.connect(self._rescan)
        app.screenRemoved.connect(self._rescan)
        self._rescan()

    def _rescan(self, *_):
        self._screens = [Screen(s, self) for s in QGuiApplication.screens()]
        self.screensChanged.emit()

    screens = Property("QVariantList", lambda self: list(self._screens), notify=screensChanged)
    # На Windows путь «C:/…» QML принял бы за адрес со схемой «c:», поэтому там отдаётся file:///.
    shellDir = Property(str, lambda self: ROOT.as_uri() if sys.platform == "win32" else str(ROOT), constant=True)

    @Slot(str, result=str)
    def env(self, name: str) -> str:
        return os.environ.get(name, "")

    @Slot("QVariant")
    def execDetached(self, cmd) -> None:
        if isinstance(cmd, QJSValue):
            cmd = cmd.toVariant()
        if isinstance(cmd, dict):
            cmd = cmd.get("command", [])
        cmd = [str(x) for x in cmd]
        if sys.platform == "win32" and cmd and _on_windows(cmd):
            return
        if cmd and _which(cmd[0]):
            QProcess.startDetached(_which(cmd[0]), cmd[1:])

    @Slot(result="QVariantList")
    def systemVolume(self) -> list:
        """[громкость 0..1, заглушено] динамиков Windows; [] — узнать нельзя (не Windows, нет pycaw)."""
        try:
            from justday import winaudio

            ep = winaudio._endpoint()
            return [float(ep.GetMasterVolumeLevelScalar()), bool(ep.GetMute())]
        except Exception:
            return []

    @Slot(result="QVariantList")
    def audioOutputs(self) -> list:
        """[{id, name, on}] — динамики и наушники Windows для выбора в Микшере; [] — узнать нельзя."""
        try:
            from justday import winaudio

            return winaudio.outputs()
        except Exception:
            return []

    @Slot(result="QVariantList")
    def audioSessions(self) -> list:
        """Программы, которые сейчас держат звук, — строки Микшера; [] — узнать нельзя."""
        try:
            from justday import winaudio

            return winaudio.sessions()
        except Exception:
            return []

    @Slot(int, float, bool)
    def setAudioSession(self, pid: int, level: float, muted: bool) -> None:
        try:
            from justday import winaudio

            winaudio.set_session(pid, level, muted)
        except Exception:
            pass

    @Slot(float, bool)
    def setSystemVolume(self, level: float, muted: bool) -> None:
        # Ползунок «Система» в меню двигал заглушку Pipewire.qml, и звук на Windows не менялся (28 нояб.).
        try:
            from justday import winaudio

            ep = winaudio._endpoint()
            ep.SetMasterVolumeLevelScalar(max(0.0, min(1.0, level)), None)
            ep.SetMute(int(muted), None)
        except Exception:
            pass

    @Slot(bool)
    def taskbar(self, hide: bool) -> None:
        """Панель задач Windows: спрятать вместо неё док или вернуть как было (настройка dock.hide_taskbar)."""
        _taskbar(hide)

    @Slot(str, result=str)
    @Slot(str, bool, result=str)
    def iconPath(self, name: str, check: bool = False) -> str:
        return f"image://icon/{name}" if name else ""

    @Slot(QObject, list)
    def setMask(self, win, rects) -> None:
        """Щелчки мимо островка проходят к окнам под ним: окно отвечает только в этих прямоугольниках."""
        r = QRegion()
        for x, y, w, h in rects:
            r = r.united(QRect(int(x), int(y), max(1, int(w)), max(1, int(h))))
        win.setMask(r if not r.isEmpty() else QRegion(0, 0, 1, 1))


# ───────────── Quickshell.Io ─────────────
QML_IMPORT_NAME = "Quickshell.Io"


@QmlElement
class StdioCollector(QObject):
    streamFinished = Signal()
    textChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""

    text = Property(str, lambda self: self._text, notify=textChanged)

    def feed(self, data: str) -> None:
        self._text += data

    def reset(self) -> None:
        self._text = ""

    def finish(self) -> None:
        self.textChanged.emit()
        self.streamFinished.emit()


@QmlElement
class SplitParser(QObject):
    read = Signal(str, arguments=["data"])

    def __init__(self, parent=None):
        super().__init__(parent)
        self._buf = ""
        self._marker = "\n"

    splitMarker = Property(str, lambda self: self._marker, lambda self, v: setattr(self, "_marker", v or "\n"))

    def feed(self, data: str) -> None:
        self._buf += data
        *parts, self._buf = self._buf.split(self._marker)
        for p in parts:
            self.read.emit(p)

    def reset(self) -> None:
        self._buf = ""

    def finish(self) -> None:
        if self._buf:
            self.read.emit(self._buf)
            self._buf = ""


@QmlElement
class Process(QObject):
    runningChanged = Signal()
    commandChanged = Signal()
    started = Signal()
    exited = Signal(int, int, arguments=["exitCode", "exitStatus"])

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cmd: list[str] = []
        self._cwd = ""
        self._env: dict = {}
        self._out = self._err = None
        self._p: QProcess | None = None
        self._want = False

    def _get_cmd(self):
        return self._cmd

    def _set_cmd(self, v):
        self._cmd = _list(v)
        self.commandChanged.emit()

    command = Property(list, _get_cmd, _set_cmd, notify=commandChanged)
    workingDirectory = Property(str, lambda self: self._cwd, lambda self, v: setattr(self, "_cwd", v))
    environment = Property("QVariant", lambda self: self._env,
                           lambda self, v: setattr(self, "_env", v.toVariant() if isinstance(v, QJSValue) else (v or {})))
    stdout = Property(QObject, lambda self: self._out, lambda self, v: setattr(self, "_out", v))
    stderr = Property(QObject, lambda self: self._err, lambda self, v: setattr(self, "_err", v))

    def _is_running(self) -> bool:
        return self._p is not None

    def _set_running(self, on: bool) -> None:
        # Запуск — на следующем витке цикла, а не сразу. `running: true` в QML присваивается раньше, чем
        # `command` из createObject(…, {command}), и процесс стартовал с пустой командой: окно настроек
        # на Windows вечно писало «settings-data: не отвечает». Quickshell тоже ждёт конца создания.
        self._want = on
        if on and self._p is None:
            QTimer.singleShot(0, self._start_wanted)
        elif not on and self._p is not None:
            self._p.kill()

    def _start_wanted(self) -> None:
        if self._want and self._p is None:
            self._start()

    running = Property(bool, _is_running, _set_running, notify=runningChanged)

    @Slot("QVariant")
    def exec(self, cmd) -> None:
        if self._p is not None:
            self._p.kill()
            self._p.waitForFinished(1000)
        self._set_cmd(cmd)
        self._start()

    @Slot(str)
    def write(self, data: str) -> None:
        if self._p:
            self._p.write(data.encode())

    @Slot()
    @Slot(int)
    def signal(self, _sig: int = 15) -> None:
        if self._p:
            self._p.terminate()

    def _start(self) -> None:
        if sys.platform == "win32" and self._cmd[:1] == ["python3"] and len(self._cmd) > 1:
            # Листы сетей и Bluetooth и значки полосы спрашивают linux-скрипты; на Windows ответ тот же
            # JSON даёт `justday radios` (winradios.py) — иначе вместо меню открывались Параметры.
            script = self._cmd[1].rsplit("/", 1)[-1]
            if script in ("radios.py", "links.py"):
                self._cmd = ["justday", "radios", *(["links"] if script == "links.py" else self._cmd[2:])]
        if not self._cmd or not _which(self._cmd[0]):
            # Команды из Linux (nmcli, pactl…) на Windows нет: тихо «завершилась с ошибкой».
            # Потоки тоже закрываем: кто ждёт и выход, и конец вывода, иначе ждал бы вечно.
            for s in (self._out, self._err):
                if s is not None:
                    s.reset()
                    s.finish()
            self.exited.emit(127, 0)
            return
        p = QProcess(self)
        if self._cwd:
            p.setWorkingDirectory(self._cwd)
        if self._env:
            e = QProcessEnvironment.systemEnvironment()
            for k, v in self._env.items():
                e.insert(str(k), str(v)) if v is not None else e.remove(str(k))
            p.setProcessEnvironment(e)
        for s in (self._out, self._err):
            if s is not None:
                s.reset()
        out, err = _utf8(), _utf8()
        self._dec = out  # остаток вывода дочитывает _done тем же расшифровщиком
        p.readyReadStandardOutput.connect(lambda: self._out and self._out.feed(out(bytes(p.readAllStandardOutput()))))
        p.readyReadStandardError.connect(lambda: self._err and self._err.feed(err(bytes(p.readAllStandardError()))))
        # Лямбда, а не self._done: у объекта, созданного из QML через createObject, PySide молча терял
        # подключение к методу — процесс кончался, а onExited не приходил, и настройки «не отвечали».
        p.finished.connect(lambda code, status: self._done(code, status))
        self._p = p
        p.start(_which(self._cmd[0]), self._cmd[1:])
        self.runningChanged.emit()
        self.started.emit()

    def _done(self, code: int, status) -> None:
        p, self._p = self._p, None
        if p:
            if self._out is not None:
                self._out.feed(self._dec(bytes(p.readAllStandardOutput())))
            p.deleteLater()
        for s in (self._out, self._err):
            if s is not None:
                s.finish()
        self.runningChanged.emit()
        self.exited.emit(code, int(status.value) if hasattr(status, "value") else int(status))


@QmlElement
class FileView(QObject):
    pathChanged = Signal()
    loaded = Signal()
    loadFailed = Signal(int, arguments=["error"])
    fileChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path = ""
        self._text: str | None = None
        self._watch = False
        self._w: QFileSystemWatcher | None = None

    def _set_path(self, v: str) -> None:
        v = QUrl(v).toLocalFile() if v.startswith("file:") else v
        if v == self._path:
            return
        self._path, self._text = v, None
        self._rewatch()
        self.pathChanged.emit()
        if v:
            self.reload()

    path = Property(str, lambda self: self._path, _set_path, notify=pathChanged)
    blockLoading = Property(bool, lambda self: True, lambda self, v: None)
    blockWrites = Property(bool, lambda self: True, lambda self, v: None)
    atomicWrites = Property(bool, lambda self: True, lambda self, v: None)
    printErrors = Property(bool, lambda self: False, lambda self, v: None)
    preload = Property(bool, lambda self: True, lambda self, v: None)

    def _set_watch(self, on: bool) -> None:
        self._watch = bool(on)
        self._rewatch()

    watchChanges = Property(bool, lambda self: self._watch, _set_watch)

    def _rewatch(self) -> None:
        if self._w:
            self._w.deleteLater()
            self._w = None
        if self._watch and self._path and os.path.exists(self._path):
            self._w = QFileSystemWatcher([self._path], self)
            self._w.fileChanged.connect(lambda _p: (self._rewatch(), self.fileChanged.emit()))

    @Slot(result=str)
    def text(self) -> str:
        if self._text is None:
            self.reload()
        return self._text or ""

    @Slot()
    def reload(self) -> None:
        try:
            self._text = Path(self._path).read_text(encoding="utf-8", errors="replace")
            self.loaded.emit()
        except OSError:
            self._text = ""
            self.loadFailed.emit(1)

    @Slot(str)
    def setText(self, s: str) -> None:
        f = QSaveFile(self._path)
        if f.open(QSaveFile.WriteOnly):
            f.write(s.encode())
            f.commit()
            self._text = s


def _token() -> str:
    """Токен демона; лежит там же, где его кладёт config.TOKEN_FILE."""
    path = os.environ.get("JUSTDAY_TOKEN_FILE") or str(
        Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "JustDay" / "control.token")
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


@QmlElement
class Socket(QObject):
    """Связь с демоном. Путь `tcp:ПОРТ` — TCP на 127.0.0.1 (Windows), иначе локальный сокет."""

    connectedChanged = Signal()
    pathChanged = Signal()
    error = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path = ""
        self._parser = None
        self._s = None
        self._up = False

    path = Property(str, lambda self: self._path, lambda self, v: (setattr(self, "_path", v), self.pathChanged.emit()),
                    notify=pathChanged)
    parser = Property(QObject, lambda self: self._parser, lambda self, v: setattr(self, "_parser", v))

    def _is_conn(self) -> bool:
        return self._up

    def _set_conn(self, on: bool) -> None:
        if on and self._s is None:
            self._open()
        elif not on and self._s is not None:
            self._s.abort()

    connected = Property(bool, _is_conn, _set_conn, notify=connectedChanged)

    def _open(self) -> None:
        tcp = self._path.startswith("tcp:")
        s = QTcpSocket(self) if tcp else QLocalSocket(self)
        self._s = s
        # Лямбды, а не методы: у объекта из createObject PySide теряет подключение к методу (см. Process).
        # По TCP связь приходит позже, и ни одна кнопка островка на Windows не доходила до Джарвиса.
        s.connected.connect(lambda: self._on_up())
        s.disconnected.connect(lambda: self._gone(s))
        # Демон, ответив, закрывает связь, и Qt зовёт это ошибкой: журнал на Windows был забит ложным
        # «команда не дошла». Ошибка — только когда связь так и не установилась.
        s.errorOccurred.connect(lambda *_: (None if self._up else self.error.emit(), self._gone(s)))
        dec = _utf8()
        s.readyRead.connect(lambda: self._parser and self._parser.feed(dec(bytes(s.readAll()))))
        # Подключаться после подписки на сигналы: локальный сокет соединяется прямо внутри вызова,
        # и сигнал «соединён» иначе пролетает мимо.
        if tcp:
            s.connectToHost("127.0.0.1", int(self._path[4:]))
        else:
            s.connectToServer(self._path)

    def _on_up(self) -> None:
        if isinstance(self._s, QTcpSocket):
            # Демон на TCP пускает только с токеном первой строкой (daemon._serve_tcp): порт на
            # 127.0.0.1 видят все процессы машины, а файл с токеном — только этот человек.
            self._s.write((_token() + "\n").encode())
        self._up = True
        self.connectedChanged.emit()

    def _gone(self, s) -> None:
        # Только про свою связь: Qt на один обрыв шлёт и «ошибку», и «разъединён», и второй сигнал старой связи
        # ронял уже открытую новую. А когда уходит само окно, гнездо умирает раньше нас.
        if self._s is not s:
            return
        self._up, self._s = False, None
        if isValid(s):
            s.deleteLater()
        if isValid(self):
            self.connectedChanged.emit()

    @Slot(str)
    def write(self, data: str) -> None:
        if self._s:
            self._s.write(data.encode())

    @Slot()
    def flush(self) -> None:
        if self._s:
            self._s.flush()


# ───────────── Quickshell.Wayland и BackgroundEffect ─────────────
_changed = Signal()


def _attached_prop(name, typ):
    return Property(typ, lambda self: self._v[name],
                    lambda self, v: (self._v.__setitem__(name, v), self.changed.emit()), notify=_changed)


def _take_keyboard(win) -> None:
    """Windows не отдаёт клавиатуру программе, с которой только что не работали: поиск, открытый вторым
    щелчком по ярлыку или фразой, рисовал курсор, а буквы уходили в прежнее окно (1 дек.)."""
    import ctypes

    user, kernel = ctypes.windll.user32, ctypes.windll.kernel32
    front = user.GetForegroundWindow()
    hwnd = ctypes.c_void_p(int(win.winId()))
    if not front or front == hwnd.value:
        return
    other, mine = user.GetWindowThreadProcessId(ctypes.c_void_p(front), None), kernel.GetCurrentThreadId()
    joined = other != mine and user.AttachThreadInput(mine, other, True)
    user.SetForegroundWindow(hwnd)
    if joined:
        user.AttachThreadInput(mine, other, False)


class LayerAttached(QObject):
    changed = _changed

    def __init__(self, parent=None):
        super().__init__(parent)
        self._v = {"layer": 3, "namespace": "", "keyboardFocus": 0, "blurRegion": None}

    layer = _attached_prop("layer", int)
    namespace = _attached_prop("namespace", str)

    def _set_focus(self, v):
        self._v["keyboardFocus"] = v
        self.changed.emit()
        # На Wayland клавиатуру отдаёт слой сам. На Windows окно-«инструмент» её не получает, пока по
        # нему не щёлкнут: поиск по Alt+Space открывался, а набранные буквы уходили в прежнее окно.
        if v and hasattr(self.parent(), "requestActivate"):
            self.parent().requestActivate()
            if sys.platform == "win32":
                _take_keyboard(self.parent())

    keyboardFocus = Property(int, lambda self: self._v["keyboardFocus"], _set_focus, notify=_changed)
    blurRegion = _attached_prop("blurRegion", QObject)


QML_IMPORT_NAME = "Quickshell.Wayland"


@QmlElement
@QmlAttached(LayerAttached)
class WlrLayershell(QObject):
    @staticmethod
    def qmlAttachedProperties(cls, obj):
        return LayerAttached(obj)


QML_IMPORT_NAME = "Quickshell"


@QmlElement
@QmlAttached(LayerAttached)
class BackgroundEffect(QObject):
    @staticmethod
    def qmlAttachedProperties(cls, obj):
        return LayerAttached(obj)


def _register_qml() -> None:
    def t(uri, name, file=None):
        qmlRegisterType(QUrl.fromLocalFile(str(QS / f"{file or name}.qml")), uri, 1, 0, name)

    def single(uri, name):
        qmlRegisterSingletonType(QUrl.fromLocalFile(str(QS / f"{name}.qml")), uri, 1, 0, name)

    for n in ("ShellRoot", "Scope", "Singleton", "Variants", "Intersection", "PanelWindow", "FloatingWindow", "Region", "SystemClock", "QsMenuOpener"):
        t("Quickshell", n)
    t("Quickshell.Io", "IpcHandler")
    for n in ("WlrLayer", "WlrKeyboardFocus", "ExclusionMode", "IdleMonitor"):
        t("Quickshell.Wayland", n)
    t("Quickshell", "ExclusionMode")
    single("Quickshell.Wayland", "ToplevelManager")
    t("Quickshell.Widgets", "ClippingRectangle")
    t("Quickshell.Widgets", "IconImage")
    single("Quickshell.Services.Pipewire", "Pipewire")
    t("Quickshell.Services.Pipewire", "PwObjectTracker")
    single("Quickshell.Services.Mpris", "Mpris")
    single("Quickshell.Services.SystemTray", "SystemTray")
    t("Quickshell.Services.Notifications", "NotificationServer")


_TASKBAR = {"hidden": False, "timer": None}


def _taskbar(hide: bool) -> None:
    """Панель задач Windows: прячет и возвращает justday.winwindows.taskbar, здесь — только присмотр."""
    if sys.platform != "win32" or hide == _TASKBAR["hidden"]:
        return
    from justday import winwindows

    winwindows.taskbar(hide)
    _TASKBAR["hidden"] = hide
    if _TASKBAR["timer"] is None:
        # Проводник перезапустился или клавиша Win вытащила панель — прячем снова. Раз в 2 с хватает:
        # панель, мелькнувшая на миг, не беда, а опрос чаще — работа впустую.
        t = _TASKBAR["timer"] = QTimer()
        t.setInterval(2000)
        t.timeout.connect(lambda: _TASKBAR["hidden"] and winwindows.taskbar_windows(True))
        t.start()
        # JustDay закрыли — панель возвращается: без него у человека не осталось бы ни дока, ни панели.
        QGuiApplication.instance().aboutToQuit.connect(lambda: _taskbar(False))


class ThemeIcons(QQuickImageProvider):
    """`image://icon/имя` — значок из темы системы, как у Quickshell. На Windows темы нет: там значок
    рисует Проводник, и только в фоне. В главном потоке сотня значков Spotlight замораживала островок
    на полминуты: ни набрать, ни закрыть."""

    def __init__(self):
        if sys.platform == "win32":
            super().__init__(QQuickImageProvider.ImageType.Image, QQuickImageProvider.Flag.ForceAsynchronousImageLoading)
        else:
            super().__init__(QQuickImageProvider.ImageType.Pixmap)  # QIcon.fromTheme вне главного потока падает

    def requestImage(self, ident, size, requested):
        img = _win_icon(unquote(ident[4:]), max(requested.width(), requested.height(), 64)) if ident.startswith("win:") else None
        if img is None:
            img = QImage(1, 1, QImage.Format_ARGB32_Premultiplied)
            img.fill(0)
        return img

    def requestPixmap(self, ident, size, requested):
        n = max(requested.width(), requested.height(), 64)
        pm = QIcon.fromTheme(ident.split("?")[0]).pixmap(n, n)
        return pm if not pm.isNull() else QPixmap(1, 1)


def _win_icon(target: str, n: int):
    """Значок, как его рисует Проводник: exe, ярлык или `shell:AppsFolder\\AppID` (программы из Store).

    IShellItemImageFactory — один вызов на всё; иначе пришлось бы отдельно доставать ресурс из exe,
    отдельно — картинку пакета Store. Вызов через таблицу методов COM: comtypes ради одного
    интерфейса не тащим."""
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                    ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]

    shell32, gdi32, ole32 = ctypes.windll.shell32, ctypes.windll.gdi32, ctypes.windll.ole32
    ole32.CoInitialize(None)  # поток картинок Qt — свой; второй вызов в том же потоке безвреден
    iid = GUID(0xBCC18B79, 0xBA16, 0x442F, (ctypes.c_ubyte * 8)(0x80, 0xC4, 0x8A, 0x59, 0xC3, 0x0C, 0x46, 0x3B))
    item = ctypes.c_void_p()
    if shell32.SHCreateItemFromParsingName(ctypes.c_wchar_p(target), None, ctypes.byref(iid), ctypes.byref(item)):
        return None
    vtbl = ctypes.cast(item, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    get_image = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, SIZE, ctypes.c_int,
                                   ctypes.POINTER(wintypes.HBITMAP))(vtbl[3])
    hbmp = wintypes.HBITMAP()
    try:
        if get_image(item, SIZE(n, n), 0x1 | 0x4, ctypes.byref(hbmp)) or not hbmp:  # BIGGERSIZEOK | ICONONLY
            return None
    finally:
        release(item)
    try:
        bm = (ctypes.c_long * 2)()  # BITMAP: bmType, bmWidth, bmHeight… — нужны только размеры
        raw = (ctypes.c_byte * 32)()
        gdi32.GetObjectW(hbmp, ctypes.sizeof(raw), raw)
        ctypes.memmove(bm, ctypes.addressof(raw) + 4, 8)
        w, h = bm[0], bm[1]
        hdr = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w, biHeight=-h,  # минус — сверху вниз
                               biPlanes=1, biBitCount=32)
        buf = ctypes.create_string_buffer(w * h * 4)
        dc = ctypes.windll.user32.GetDC(None)
        ok = gdi32.GetDIBits(dc, hbmp, 0, h, buf, ctypes.byref(hdr), 0)
        ctypes.windll.user32.ReleaseDC(None, dc)
        if not ok:
            return None
        # Проводник отдаёт BGRA с уже умноженной прозрачностью — это и есть ARGB32_Premultiplied на x86.
        return QImage(buf.raw, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
    finally:
        gdi32.DeleteObject(hbmp)


# Кнопки островка зовут линуксовые программы (xdg-open, wl-copy, nmcli…). На Windows их нет, и
# execDetached молча ничего не делал — «половина кнопок не работает» у друга (19 нояб.). Здесь
# каждое такое действие переведено на то, что есть в Windows: открыть, скопировать, перейти в Параметры.
_MS_SETTINGS = {"nmcli": "ms-settings:network-wifi", "bluetoothctl": "ms-settings:bluetooth",
                "wpctl": "ms-settings:sound", "systemsettings": "ms-settings:"}


def _shell_open(target: str) -> None:
    """Открыть средствами Windows, не в главном потоке.

    ShellExecute крутит внутри себя цикл сообщений: островок рисовался посреди своего же нажатия и падал
    в «Maximum call stack size exceeded», а восемь окон «Чем открыть?» повисали под карточкой (1 дек.).
    """
    # .toml и .md на чистой Windows открыть нечем — их читает Блокнот.
    if "://" not in target and target.lower().endswith((".toml", ".md", ".log", ".jsonl")):
        QProcess.startDetached("notepad.exe", [target])
        return

    def run() -> None:
        try:
            os.startfile(target)  # type: ignore[attr-defined]  # есть только на Windows
        except OSError as e:
            print(f"не открылось {target}: {e}", file=sys.stderr, flush=True)

    threading.Thread(target=run, daemon=True).start()


def _on_windows(cmd: list[str]) -> bool:
    """True — действие выполнено (или заведомо невыполнимо на Windows) и запускать cmd не надо."""
    prog, args = cmd[0], cmd[1:]
    script = args[1] if prog == "sh" and len(args) > 1 and args[0] == "-c" else ""
    if prog == "xdg-open":
        target = args[0] if args else ""
        if not target or target == os.environ.get("HOME", "~"):
            target = str(Path.home())
        elif target.startswith("trash:"):
            target = "shell:RecycleBinFolder"
        _shell_open(target)
    elif prog == "wl-copy":
        QGuiApplication.clipboard().setText(args[-1] if args else "")
    elif "wl-copy <" in script:                       # CardView: скопировать файл (картинку или текст)
        f = Path(args[-1])
        img = QPixmap(str(f))
        if not img.isNull():
            QGuiApplication.clipboard().setPixmap(img)
        else:
            QGuiApplication.clipboard().setText(f.read_text(errors="replace"))
    elif "FileManager1" in script:                    # JD.showInFolder
        QProcess.startDetached("explorer.exe", ["/select,", str(Path(args[3]))])
    elif "xdg-user-dir MUSIC" in script:
        _shell_open(str(Path.home() / "Music"))
    elif (prog == "nmcli" and args[:2] == ["radio", "wifi"]) or (prog == "bluetoothctl" and args[:1] == ["power"]):
        # Переключатель плитки: радио включается само, как в центре уведомлений, без Параметров.
        what = "wifi-power" if prog == "nmcli" else "bt-power"
        QProcess.startDetached(_which("justday") or "justday", ["radios", what, args[-1]])
    elif prog == "wpctl" and args[:1] == ["set-default"]:
        # Наушники или колонки — в Микшере островка, а не в Параметрах (30 нояб.).
        try:
            from justday import winaudio

            winaudio.set_output(args[1])
        except Exception:                             # устройство выдернули или Windows не дала — пусть выберет сам
            _shell_open("ms-settings:sound")
    elif "systemsettings" in script or prog in _MS_SETTINGS:
        page = "ms-settings:network-wifi" if "kcm_networkmanagement" in cmd else "ms-settings:bluetooth" if "kcm_bluetooth" in cmd else ""
        _shell_open(page or _MS_SETTINGS.get(prog, "ms-settings:"))
    elif prog == "pw-play":                           # JD.sfx: звуки интерфейса
        import winsound

        winsound.PlaySound(args[-1], winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    elif prog == "spectacle":
        _shell_open("ms-screenclip:")
    elif prog in ("sh", "systemctl", "python3", "notify-send", "kwriteconfig6", "qdbus6"):
        pass                                          # чисто линуксовое (полоса Plasma, службы systemd)
    else:
        return False
    return True


def _which(name: str) -> str | None:
    """Путь к программе, но никогда не к нам самим.

    Windows ищет программу сначала в текущей папке и не различает регистр: кнопки островка зовут
    `justday …`, а рядом лежит JustDay.exe — и каждая кнопка открывала ещё один островок (issue #6).
    """
    if getattr(sys, "frozen", False) and name == "justday":
        return sys.executable  # см. начало файла: команды живут в том же .exe
    path = shutil.which(name)
    # Только в собранном .exe: из репозитория sys.executable — это python, и python3 запускать можно.
    if path and getattr(sys, "frozen", False) and Path(path).resolve() == Path(sys.executable).resolve():
        return None
    return path


def _stage() -> Path:
    """Папка островка с qmldir.

    Quickshell сам находит `pragma Singleton` (JD.qml) в папке, чистому Qt для этого нужен qmldir.
    Класть его в живую папку островка нельзя: её на Linux держит Quickshell, и чужой qmldir может его
    сбить. В сборке для Windows qmldir кладётся при сборке; при запуске из репозитория — копия папки.
    """
    if (HERE / "qmldir").exists():
        return HERE
    dst = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "justday" / "island-stage"
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(HERE, dst, ignore=shutil.ignore_patterns("__pycache__"))
    (dst / "qmldir").write_text("singleton JD 1.0 JD.qml\n")
    return dst


class _Splash(QRasterWindow):
    """Капсула «JustDay запускается…» на месте островка, пока он грузится.

    20 дек., первый запуск на медленном диске: установщик закрылся, и почти три минуты на экране не было
    ничего. Человек решил бы, что программа не встала, и нажал бы ярлык ещё раз."""

    def __init__(self):
        super().__init__()
        self.setFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                      | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
        fmt = self.format()
        fmt.setAlphaBufferSize(8)
        self.setFormat(fmt)
        area = QGuiApplication.primaryScreen().geometry()
        self.setGeometry(area.x() + (area.width() - 230) // 2, area.y() + 8, 230, 36)
        self.show()
        for _ in range(3):  # дальше главный поток занят загрузкой QML: нарисоваться надо до неё
            QGuiApplication.processEvents()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(0, 0, self.width(), self.height(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#000000"))
        p.drawRoundedRect(0, 0, self.width(), self.height(), 18, 18)
        p.setPen(QColor("#ffffff"))
        font = p.font()
        font.setPixelSize(14)
        p.setFont(font)
        ru = QLocale.system().language() == QLocale.Language.Russian
        p.drawText(self.geometry().translated(-self.position()), Qt.AlignmentFlag.AlignCenter,
                   "JustDay запускается…" if ru else "JustDay is starting…")
        p.end()

    def leave_after_island(self):
        """Уйти с первым нарисованным кадром островка; через полминуты — в любом случае."""
        for w in QGuiApplication.allWindows():
            if isinstance(w, QQuickWindow) and w.isVisible():
                w.frameSwapped.connect(self.close)
        QTimer.singleShot(30_000, self.close)


_daemon = None


def _wake_jarvis() -> None:
    """Запустить демона, если он ещё не слушает: на Windows нет systemd, и поднимать его некому, кроме нас.

    Зовётся и по таймеру: упавший Джарвис раньше лежал до следующего запуска островка."""
    import socket
    import subprocess

    global _daemon
    if _daemon is not None and _daemon.poll() is None:
        return  # жив или ещё поднимается: первый запуск до открытого порта идёт больше минуты
    try:
        socket.create_connection(("127.0.0.1", int(os.environ.get("JUSTDAY_PORT", "47615"))), timeout=1).close()
        return
    except OSError:
        pass
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with open(_state() / "daemon.log", "ab") as log:  # окна у демона нет: журнал — единственное, что расскажет о беде
        _daemon = subprocess.Popen([sys.executable, "daemon"], creationflags=flags, close_fds=True,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log)


def _state() -> Path:
    d = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "JustDay" / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _log_to_file() -> None:
    """Журнал островка: у оконного exe нет stderr, и каждая ошибка QML на Windows пропадала молча."""
    path = _state() / "island.log"
    if path.exists() and path.stat().st_size > 1_000_000:
        path.replace(path.with_suffix(".old.log"))
    log = open(path, "a", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115 — живёт до выхода
    sys.stdout = sys.stderr = log
    print(time.strftime("── %Y-%m-%d %H:%M:%S островок запущен"), file=log)
    qInstallMessageHandler(lambda _t, _c, msg: print(time.strftime("%H:%M:%S"), msg, file=log))


def _already_running() -> bool:
    """Второй щелчок по ярлыку рисовал второй островок поверх первого. Теперь он открывает Spotlight у первого."""
    global _lock
    _lock = QLockFile(str(_state() / "island.lock"))
    _lock.setStaleLockTime(0)  # устаревший — только тот, чей процесс умер
    if _lock.tryLock(100):
        return False
    import subprocess

    subprocess.Popen([sys.executable, "tools", "apps"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=0x08000000)
    return True


def main() -> int:
    if sys.platform == "win32" and not os.environ.get("JUSTDAY_SHOT"):
        if getattr(sys, "frozen", False):
            _log_to_file()
        if _already_running():
            return 0
    if sys.platform == "win32":
        # На Windows нет unix-сокета: демон слушает TCP на 127.0.0.1 (docs/WINDOWS.md).
        os.environ.setdefault("JUSTDAY_SOCKET", "tcp:47615")
        # Системный стиль не даёт рисовать свои полосы прокрутки: вместо них ошибки в журнале и пустое место.
        os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
        # Лотка на Windows нет: значки чужих программ у часов Windows не отдаёт никому, кроме своей панели.
        os.environ.setdefault("JUSTDAY_NO_TRAY", "1")
        try:  # прошлый раз упали, не вернув панель задач; нужна она снова — островок спрячет её сам
            from justday import winwindows

            winwindows.taskbar(False)
        except Exception:
            pass
        if getattr(sys, "frozen", False) and not os.environ.get("JUSTDAY_SHOT"):
            # Конфига ещё нет — это первый щелчок по ярлыку: маскот выходит сразу, не дожидаясь демона.
            appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
            if not (appdata / "JustDay" / "config.toml").exists():
                os.environ.setdefault("JUSTDAY_FIRST_RUN", "1")
    app = QGuiApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    # Окно чата тёмное всегда; без этого у него была безликая иконка и белая шапка Windows.
    app.setWindowIcon(QIcon(str(Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "brand" / "justday.ico")))
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    splash = _Splash() if sys.platform == "win32" and not os.environ.get("JUSTDAY_SHOT") else None
    _register_qml()
    eng = QQmlApplicationEngine()
    global ROOT
    root = ROOT = _stage()
    eng.addImageProvider("icon", ThemeIcons())
    eng.load(QUrl.fromLocalFile(str(root / os.environ.get("JUSTDAY_ROOT_QML", "shell.qml"))))
    if splash:
        splash.leave_after_island()
    if not eng.rootObjects():
        return 1
    if shot := os.environ.get("JUSTDAY_SHOT"):
        _shoot(app, eng, shot)
    elif sys.platform == "win32":
        _win_hotkeys(eng)
        if getattr(sys, "frozen", False):
            # Демон — после островка и в своём потоке: раньше он стартовал первым, отбирал диск у окна, а
            # проверка порта держала пустой экран ещё секунду.
            threading.Thread(target=_wake_jarvis, daemon=True).start()
            watch = QTimer(app)
            watch.timeout.connect(lambda: _wake_jarvis())
            watch.start(5_000)
    return app.exec()


# Глобальные клавиши Windows: то, что на Linux держит KWin (manage.HOTKEYS). Выражение QML — как у
# тех же клавиш на Linux: Alt+Space — `justday tools apps`, Win+J — `justday toggle`.
WIN_HOTKEYS = {
    (0x1, 0x20): "JD.toggleSearch()",          # Alt+Space
    (0x8, 0x4A): 'JD.send({ cmd: "toggle" })',  # Win+J
}


class _Hotkeys(QObject):
    pressed = Signal(str)


def _win_hotkeys(eng) -> None:
    """Слушать клавиши в своём потоке: RegisterHotKey шлёт WM_HOTKEY в очередь того потока, что его
    зарегистрировал, а очередь главного потока принадлежит Qt."""
    import ctypes
    import threading
    from ctypes import wintypes

    from PySide6.QtQml import QQmlEngine, QQmlExpression

    r = eng.rootObjects()[0]
    hk = _Hotkeys()
    hk.pressed.connect(lambda expr: QQmlExpression(QQmlEngine.contextForObject(r), r, expr).evaluate())
    eng._hotkeys = hk  # иначе сборщик мусора унесёт объект вместе с подпиской

    def loop():
        user32 = ctypes.windll.user32
        exprs = list(WIN_HOTKEYS.values())
        for i, (mods, vk) in enumerate(WIN_HOTKEYS):
            if not user32.RegisterHotKey(None, i + 1, mods | 0x4000, vk):  # 0x4000: без автоповтора
                print(f"клавиша {exprs[i][:30]}… занята другой программой", file=sys.stderr)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and 0 < msg.wParam <= len(exprs):  # WM_HOTKEY
                hk.pressed.emit(exprs[msg.wParam - 1])

    threading.Thread(target=loop, daemon=True, name="hotkeys").start()


def _shoot(app, eng, path: str) -> None:
    """Проверка сборки: открыть пульт, снять самое большое окно и выйти.

    Так сборка на машине без человека показывает, как островок выглядит на самом деле, а не только
    что он не упал.
    """
    from PySide6.QtCore import QTimer
    from PySide6.QtQml import QQmlEngine, QQmlExpression

    r = eng.rootObjects()[0]
    # JUSTDAY_SHOT_DO — что открыть перед снимком (выражение QML): так снимаются и настройки, и знакомство.
    what = os.environ.get("JUSTDAY_SHOT_DO", "JD.expanded = true")
    QTimer.singleShot(1500, lambda: QQmlExpression(QQmlEngine.contextForObject(r), r, what).evaluate())

    def grab():
        wins = [w for w in app.topLevelWindows() if w.isVisible() and hasattr(w, "grabWindow")]
        if wins:
            max(wins, key=lambda w: w.width() * w.height()).grabWindow().save(path)
        app.exit(0 if wins else 2)

    QTimer.singleShot(5000, grab)


if __name__ == "__main__":
    sys.exit(main())
