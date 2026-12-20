"""На Windows половина кнопок островка молчала (19 нояб., у друга): они звали xdg-open, wl-copy,
nmcli — программ, которых там нет, а execDetached без программы тихо ничего не делал."""
import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")


def _host():
    spec = importlib.util.spec_from_file_location("jd_host", Path(__file__).parent.parent / "island" / "host.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_linux_buttons_do_something_on_windows(monkeypatch):
    host = _host()
    opened = []
    threads = []
    monkeypatch.setattr(os, "startfile", lambda t: (opened.append(t), threads.append(threading.current_thread())), raising=False)
    assert host._on_windows(["xdg-open", "https://example.org"])
    assert host._on_windows(["xdg-open", "trash:///"])
    started = []
    monkeypatch.setattr(host.QProcess, "startDetached", lambda prog, args: started.append(args), raising=False)
    # Файл настроек — в Блокнот: .toml на чистой Windows показывал «Чем открыть?» (1 дек.).
    assert host._on_windows(["xdg-open", r"C:\x\config.toml"])
    assert started.pop() == [r"C:\x\config.toml"]
    # Плитка Wi‑Fi выключает радио сама, а не открывает Параметры (30 нояб.: «меню внутри островка»).
    assert host._on_windows(["nmcli", "radio", "wifi", "off"])
    assert host._on_windows(["bluetoothctl", "power", "on"])
    assert started == [["radios", "wifi-power", "off"], ["radios", "bt-power", "on"]]
    assert host._on_windows(["spectacle", "-r"])
    for _ in range(100):
        if len(opened) == 3:
            break
        time.sleep(0.02)
    # Не в главном потоке: ShellExecute там крутит чужой цикл сообщений, и островок падал в рекурсию (1 дек.).
    assert threading.main_thread() not in threads
    assert sorted(opened) == ["https://example.org", "ms-screenclip:", "shell:RecycleBinFolder"]
    # Неизвестная программа — не наша забота: пусть ищется как обычно.
    assert not host._on_windows(["notepad.exe"])
    assert sys.modules  # модуль загрузился без падения


@pytest.mark.skipif(sys.platform != "win32", reason="Core Audio есть только на Windows")
def test_sound_output_is_chosen_inside_the_island():
    """Наушники и колонки выбирались только в Параметрах Windows (30 нояб.). Здесь — что нужные вызовы pycaw есть."""
    from pycaw.constants import ERole
    from pycaw.pycaw import AudioUtilities

    assert ERole.eCommunications and AudioUtilities.SetDefaultDevice and AudioUtilities.GetAllDevices


def test_mixer_gets_the_list_of_outputs():
    """Список выходов доходит до Микшера и не пересобирается, пока не изменился."""
    host = _host()
    from PySide6.QtCore import QObject, QUrl, Slot
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine, qmlRegisterSingletonInstance

    class Fake(QObject):
        @Slot(result="QVariantList")
        def systemVolume(self):
            return [0.4, False]

        @Slot(result="QVariantList")
        def audioOutputs(self):
            return [{"id": "a", "name": "Колонки", "on": False}, {"id": "b", "name": "Наушники", "on": True}]

        @Slot(result="QVariantList")
        def audioSessions(self):
            return self.apps

        @Slot(int, float, bool)
        def setAudioSession(self, pid, level, muted):
            self.sent.append((pid, round(level, 2), muted))

        @Slot(float, bool)
        def setSystemVolume(self, level, muted):
            pass

    QGuiApplication.instance() or QGuiApplication([])
    assert host
    fake = Fake()
    fake.apps, fake.sent = [{"pid": 7, "name": "Discord", "binary": "Discord", "volume": 0.5, "muted": False}], []
    qmlRegisterSingletonInstance(QObject, "Fake.Host", 1, 0, "Quickshell", fake)
    src = (Path(__file__).parent.parent / "island" / "qs" / "Pipewire.qml").read_text(encoding="utf-8")
    eng = QQmlEngine()
    c = QQmlComponent(eng)
    c.setData(src.replace("pragma Singleton", "").replace("import Quickshell", "import Fake.Host").encode(), QUrl())
    pw = c.create()
    assert pw, c.errorString()
    pw.pullOutputs()
    nodes = pw.property("nodes").toVariant()["values"]
    assert [(n["description"], n["on"]) for n in nodes] == [("Колонки", False), ("Наушники", True)]
    assert pw.property("defaultAudioSink").property("description") == "Наушники"
    # Программы со звуком: в Микшере на Windows их не было совсем (1 дек.).
    pw.pullApps()
    app = pw.property("nodes").toVariant()["values"][2]
    assert app.property("name") == "Discord" and app.property("audio").property("volume") == 0.5
    assert fake.sent == []              # прочитанное у Windows обратно не отправляем
    app.property("audio").setProperty("volume", 1.4)
    assert fake.sent[-1] == (7, 1.0, False)
    fake.apps = []
    pw.pullApps()
    assert len(pw.property("nodes").toVariant()["values"]) == 2


def test_settings_window_gets_its_answer(tmp_path):
    """Окно настроек на Windows писало «settings-data: не отвечает» (28 нояб., у подруги): процесс,
    созданный createObject, стартовал раньше, чем получал команду, а конец процесса не доходил до QML."""
    host = _host()
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine

    qml = tmp_path / "t.qml"
    qml.write_text("""import QtQuick
import Quickshell.Io
Item {
    property string got: ""
    Component { id: pc
        Process { id: p; running: true
            stdout: StdioCollector { id: so }
            onExited: (c) => got = c + ":" + so.text.trim() } }
    Component.onCompleted: pc.createObject(this, { command: [@EXE@, "-c", "print('ok')"] })
}""".replace("@EXE@", json.dumps(sys.executable)), encoding="utf-8")
    app = QGuiApplication.instance() or QGuiApplication([])
    host._register_qml()
    eng = QQmlApplicationEngine()
    eng.load(QUrl.fromLocalFile(str(qml)))
    root = eng.rootObjects()[0]
    QTimer.singleShot(15000, app.quit)
    root.gotChanged.connect(app.quit)
    app.exec()
    assert root.property("got") == "0:ok"


def test_dock_and_tray_windows_load_on_windows():
    """Подложка стекла спросила у окна свойство, которое есть только у Quickshell: на Windows замена
    PanelWindow его не знала, и островок не загрузился бы целиком."""
    import subprocess

    island = Path(__file__).parent.parent / "island"
    code = f"""
import os, sys
sys.path.insert(0, {str(island)!r})
import host
from PySide6.QtCore import QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtWidgets import QApplication
app = QApplication([])
host._register_qml()
e = QQmlEngine()
e.addImportPath({str(island)!r})
bad = []
for n in ("DockWindows", "TrayWindows"):
    c = QQmlComponent(e, QUrl.fromLocalFile({str(island)!r} + "/" + n + ".qml"))
    bad += [x.toString() for x in c.errors()]
print("ОШИБКИ", bad, flush=True)
os._exit(1 if bad else 0)
"""
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, encoding="utf-8", errors="replace", timeout=120,
                       env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stdout + r.stderr


def test_commands_from_the_island_reach_jarvis_over_tcp(tmp_path, monkeypatch):
    """Ни одна кнопка на Windows не доходила до Джарвиса (1 дек., в ВМ): имя из знакомства не сохранялось,
    карточек ключей не было. Сокет команды живёт через createObject, и подписка на «соединён» терялась;
    заодно русские буквы, разрезанные границей пакета, превращались в «�»."""
    import subprocess
    import textwrap

    script = textwrap.dedent('''
        import os, sys, importlib.util
        spec = importlib.util.spec_from_file_location("jd_host", sys.argv[1]); h = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(h)
        from PySide6.QtCore import QTimer, QUrl
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtNetwork import QHostAddress, QTcpServer
        from PySide6.QtQml import QQmlComponent, QQmlEngine
        app = QGuiApplication([])
        srv = QTcpServer(); srv.listen(QHostAddress.SpecialAddress.LocalHost, 0)
        conns = []
        def come():
            c = srv.nextPendingConnection(); conns.append(c)
            def got():
                data = bytes(c.readAll()).decode()
                if "ping" not in data: return
                word = "ответ\\n".encode()
                c.write(word[:3]); c.flush()
                QTimer.singleShot(200, lambda: (c.write(word[3:]), c.flush()))
            c.readyRead.connect(got)
        srv.newConnection.connect(come)
        eng = QQmlEngine(); comp = QQmlComponent(eng)
        comp.setData(b"""
            import QtQuick
            import Quickshell.Io
            QtObject {
                id: r
                property string got: ""
                property Component c: Component { Socket {
                    property string payload
                    path: "tcp:PORT"
                    parser: SplitParser { onRead: line => { r.got = line; destroy() } }
                    onConnectedChanged: if (connected) { write(payload + "\\\\n"); flush() }
                    Component.onCompleted: connected = true
                } }
                property Timer t: Timer { interval: 50; running: true; onTriggered: { r.c.createObject(r, { payload: "ping" }); gc() } }
            }""".replace(b"PORT", str(srv.serverPort()).encode()), QUrl("file:///x.qml"))
        o = comp.create()
        assert o, comp.errorString()
        def check():
            if o.property("got"): print(o.property("got")); sys.stdout.flush(); os._exit(0)
        w = QTimer(); w.timeout.connect(check); w.start(50)
        QTimer.singleShot(5000, lambda: os._exit(3))
        app.exec()
    ''')
    f = tmp_path / "t.py"
    f.write_text(script, encoding="utf-8")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8", JUSTDAY_TOKEN_FILE=str(tmp_path / "no"))
    r = subprocess.run([sys.executable, str(f), str(Path(__file__).parent.parent / "island" / "host.py")],
                       env=env, capture_output=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0 and r.stdout.strip() == "ответ", r.stdout + r.stderr


def test_windows_paths_became_addresses_of_a_machine_named_c():
    """«file://» + «C:\\…» — картинки, видео и снимки из буфера на Windows не открывались."""
    from PySide6.QtCore import QCoreApplication, QUrl
    from PySide6.QtQml import QJSEngine

    app = QCoreApplication.instance() or QCoreApplication([])
    src = (Path(__file__).parent.parent / "island/JD.qml").read_text(encoding="utf-8")
    eng = QJSEngine(app)
    eng.evaluate(src[src.index("    function fileUrl("):src.index("    function plainPaths(")])
    for path, url in {r"C:\Users\я b.png": "file:///C:/Users/я b.png", "/a#?%.png": "file:///a%23%3F%25.png",
                      r"\\nas\s\a.png": "file://nas/s/a.png", "https://a/b": "https://a/b", "": ""}.items():
        got = eng.evaluate(f"fileUrl({json.dumps(path)})").toString()
        assert QUrl(got) == QUrl(url), (path, got)
        if url.startswith("file:"):
            assert eng.evaluate(f"localPath({json.dumps(got)})").toString() == path.replace("\\", "/")


def test_the_screen_was_empty_while_the_island_loaded(monkeypatch):
    """20 дек.: установщик закрылся, и три минуты на медленном диске не было ничего."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    host = _host()
    app = host.QGuiApplication.instance() or host.QGuiApplication([])
    splash = host._Splash()
    assert app and splash.isVisible()
    assert splash.flags() & host.Qt.WindowType.WindowTransparentForInput
    splash.close()
    assert not splash.isVisible()
