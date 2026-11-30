"""На Windows половина кнопок островка молчала (19 нояб., у друга): они звали xdg-open, wl-copy,
nmcli — программ, которых там нет, а execDetached без программы тихо ничего не делал."""
import importlib.util
import json
import os
import sys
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
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    assert host._on_windows(["xdg-open", "https://example.org"])
    assert host._on_windows(["xdg-open", "trash:///"])
    started = []
    monkeypatch.setattr(host.QProcess, "startDetached", lambda prog, args: started.append(args), raising=False)
    # Плитка Wi‑Fi выключает радио сама, а не открывает Параметры (30 нояб.: «меню внутри островка»).
    assert host._on_windows(["nmcli", "radio", "wifi", "off"])
    assert host._on_windows(["bluetoothctl", "power", "on"])
    assert started == [["radios", "wifi-power", "off"], ["radios", "bt-power", "on"]]
    assert host._on_windows(["spectacle", "-r"])
    assert opened == ["https://example.org", "shell:RecycleBinFolder", "ms-screenclip:"]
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

        @Slot(float, bool)
        def setSystemVolume(self, level, muted):
            pass

    QGuiApplication.instance() or QGuiApplication([])
    assert host
    fake = Fake()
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
