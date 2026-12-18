pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io

// Спектр под названием песни в большом плеере (п.46: «визуализация, как у больших плееров»). Слышно
// то же, что играет в системе: cava слушает монитор вывода. Нет cava или пауза — полосы ложатся
// низкой неподвижной волной, а не пропадают: пустое место под названием выглядело как недогруженная карточка.
Item {
    id: sp
    property color tint: JD.accentPink
    property bool playing: true
    property var lv: []
    readonly property int bars: 24
    Process {
        command: ["cava", "-p", Quickshell.shellDir + "/cava-wide.conf"]
        running: sp.visible && sp.playing && JD.animOn
        onRunningChanged: if (!running) sp.lv = []
        stdout: SplitParser { onRead: line => sp.lv = line.split(";").slice(0, sp.bars).map(Number) }
    }
    Row {
        anchors.fill: parent
        spacing: 3
        Repeater {
            model: sp.bars
            // корень: тихие частоты (верх спектра) иначе лежат у дна, и спектр выглядел мёртвым
            Rectangle {
                required property int index
                readonly property real v: sp.lv.length === sp.bars ? Math.sqrt(sp.lv[index] / 100) : 0.1 + 0.07 * Math.sin(index * 0.6)
                width: (sp.width - (sp.bars - 1) * 3) / sp.bars
                height: Math.max(3, sp.height * v)
                anchors.bottom: parent.bottom
                radius: Math.min(width / 2, 2)
                // ниже — плотнее, выше — прозрачнее: верх полос читается как свечение, а не как график
                color: Qt.rgba(sp.tint.r, sp.tint.g, sp.tint.b, 0.45 + 0.5 * v)
                Behavior on height { enabled: JD.animOn; NumberAnimation { duration: JD.dur(60) } }
            }
        }
    }
}
