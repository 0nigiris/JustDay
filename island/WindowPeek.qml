// Живая картинка одного окна — тем же путём, что у панели задач Plasma: KWin отдаёт поток именно этого
// окна, поэтому видно и то, что лежит под другими. На диск ничего не пишется.
//
// KWin даёт поток только программам, которым это разрешено ярлыком (`X-KDE-Wayland-Interfaces`). Не разрешено —
// node остаётся нулём, и док показывает то, что умел раньше. Файл грузится через Loader: модулей KDE на чужом
// рабочем столе нет, и из-за превью не должен пропасть весь док.
import QtQuick
import org.kde.pipewire as PipeWire
import org.kde.taskmanager as TaskManager

Item {
    id: peek
    property alias uuid: request.uuid
    readonly property bool granted: request.nodeId > 0
    readonly property bool ready: granted && stream.ready

    TaskManager.ScreencastingRequest { id: request }
    PipeWire.PipeWireSourceItem {
        id: stream
        anchors.fill: parent
        nodeId: request.nodeId
    }
}
