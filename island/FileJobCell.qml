// Копирование и перенос файлов одним значком: кольцо с процентами, в конце — галочка.
//
// Задач может идти несколько сразу, а место в лотке одно: кольцо показывает общий ход, подсказка
// перечисляет каждую. Отменить отсюда нельзя — сигнал отмены программа слушает только от плазмы
// (filejobs.py), поэтому кнопки, которая ничего не сделает, здесь нет.
import QtQuick
import QtQuick.Shapes

Item {
    id: fj
    property real size: 24
    readonly property var jobs: JD.fileJobs
    readonly property var running: jobs.filter(j => j.state === "run" || j.state === "paused")
    readonly property bool failed: jobs.some(j => j.state === "error")
    readonly property bool paused: running.length > 0 && running.every(j => j.state === "paused")
    readonly property bool known: running.length === 0 || running.some(j => j.known)
    readonly property real part: {
        if (!running.length) return 1
        // По байтам, а не средним по задачам: фильм на 98% и записка на 0% — это почти готово.
        const sized = running.filter(j => j.total > 0)
        if (sized.length === running.length)
            return sized.reduce((s, j) => s + j.done, 0) / sized.reduce((s, j) => s + j.total, 0)
        return running.reduce((s, j) => s + j.percent, 0) / running.length / 100
    }
    readonly property color tint: failed ? JD.accentRed : !running.length ? JD.accentGreen
                                : paused ? JD.accentOrange : JD.accentBlue
    readonly property string hint: jobs.length === 1 ? fj.about(jobs[0]) : jobs.map(j => fj.brief(j)).join("\n")

    function bytes(n) {
        const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"]
        let i = 0
        while (n >= 1000 && i < units.length - 1) { n /= 1000; i++ }
        return (n < 10 && i > 1 ? n.toFixed(1).replace(".", JD.lang === "ru" ? "," : ".") : Math.round(n)) + " " + JD.tr(units[i])
    }
    function span(s) {
        if (s < 60) return Math.max(1, Math.round(s)) + " " + JD.tr("с")
        if (s < 3600) return Math.round(s / 60) + " " + JD.tr("мин")
        return Math.floor(s / 3600) + " " + JD.tr("ч") + " " + Math.round(s % 3600 / 60) + " " + JD.tr("мин")
    }
    function how(j) {
        return j.state === "done" ? JD.tr("готово") : j.state === "error" ? JD.tr("не получилось")
             : j.state === "paused" ? JD.tr("пауза") : j.known ? j.percent + "%" : JD.tr("идёт")
    }
    function brief(j) { return (j.what || j.title || JD.tr("Файлы")) + " · " + how(j) }
    function about(j) {
        const lines = [(j.title || JD.tr("Файлы")) + " · " + how(j)]
        const way = [j.what, j.to].filter(s => !!s).join(" → ")
        if (way) lines.push(way)
        if (j.state === "error" && j.error) lines.push(j.error)
        else if (j.state === "run") {
            const more = []
            if (j.total > 0) more.push(bytes(j.done) + " " + JD.tr("из") + " " + bytes(j.total))
            if (j.speed > 0) more.push(bytes(j.speed) + "/" + JD.tr("с"))
            if (j.left > 0) more.push(JD.tr("осталось") + " " + span(j.left))
            if (more.length) lines.push(more.join(" · "))
        }
        return lines.join("\n")
    }

    implicitWidth: size
    implicitHeight: size

    Shape {
        id: ring
        anchors.fill: parent
        preferredRendererType: Shape.CurveRenderer
        readonly property real r: fj.size / 2 - 1.5
        ShapePath {
            strokeColor: Qt.rgba(1, 1, 1, 0.18)
            strokeWidth: 2.5
            fillColor: "transparent"
            PathAngleArc { centerX: fj.size / 2; centerY: fj.size / 2; radiusX: ring.r; radiusY: ring.r; startAngle: 0; sweepAngle: 360 }
        }
        ShapePath {
            strokeColor: fj.tint
            strokeWidth: 2.5
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            PathAngleArc {
                centerX: fj.size / 2; centerY: fj.size / 2; radiusX: ring.r; radiusY: ring.r
                startAngle: -90
                sweepAngle: fj.known ? Math.max(3, 360 * Math.min(1, fj.part)) : 80
                Behavior on sweepAngle { enabled: JD.animOn && fj.visible; NumberAnimation { duration: JD.durBase; easing.type: JD.easeOut } }
            }
        }
        // Размер неизвестен — кольцо бежит по кругу. Кончилось — встаёт ровно.
        RotationAnimation on rotation {
            running: fj.visible && JD.animOn && !fj.known
            loops: Animation.Infinite
            from: 0; to: 360
            duration: 1100
            onRunningChanged: if (!running) ring.rotation = 0
        }
    }
    Icon {
        anchors.centerIn: parent
        visible: !fj.running.length
        name: fj.failed ? "x" : "check"
        implicitSize: Math.round(fj.size * 0.55)
        tint: fj.tint
    }
    Icon {
        anchors.centerIn: parent
        visible: fj.running.length > 0 && !fj.known
        name: "copy"
        implicitSize: Math.round(fj.size * 0.46)
    }
    Text {
        anchors.centerIn: parent
        visible: fj.running.length > 0 && fj.known
        text: Math.floor(fj.part * 100)
        color: JD.text1
        font.family: JD.fontFamily
        font.pixelSize: Math.round(fj.size * 0.4)
        font.weight: Font.DemiBold
        font.features: ({ tnum: 1 })
    }
}
