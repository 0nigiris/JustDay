// Вынесено из shell.qml (Р-80).
import QtQuick

// Одна сетка на оба вида: значок слева, дело — главным текстом, модель и время — тихой серой
// подписью. Раньше раскрытая карточка оставляла шапку пустой, а само дело уезжало вниз мелким
// текстом, и громче всего на ней была фиолетовая плашка модели («Ты считаешь это красиво???»).
View {
    id: tv
    readonly property string line: JD.dstate === "transcribing" ? JD.tr("Распознаю…") : (JD.activity || JD.tr("Думаю…"))
    readonly property bool open: JD.detailOpen
    property int elapsed: 0
    Timer { interval: 1000; repeat: true; running: tv.shown; triggeredOnStart: true; onTriggered: tv.elapsed = Math.round((Date.now() - JD.busySince) / 1000) }
    readonly property string clock: elapsed < 3 ? ""
        : elapsed < 60 ? elapsed + JD.tr(" с")
        : Math.floor(elapsed / 60) + ":" + String(elapsed % 60).padStart(2, "0")
    // Про лёгкую модель не говорим: она работает всегда, и сообщать об этом значило бы шуметь.
    readonly property string model: JD.brainStrong ? JD.brainModel.charAt(0).toUpperCase() + JD.brainModel.slice(1) : ""
    readonly property string meta: [model, clock].filter(s => s).join(" · ")
    TextMetrics { id: tm; font.family: JD.fontFamily; text: tv.line; font.pixelSize: 13; font.weight: Font.DemiBold }
    // Место под подпись берётся с запасом на «0:00»: иначе островок дёргался бы каждую секунду.
    TextMetrics { id: mm; font.family: JD.fontFamily; text: (tv.model ? tv.model + " · " : "") + "00:00"; font.pixelSize: 12 }

    implicitWidth: open ? 420 : Math.min(600, Math.max(220, tm.width + mm.width + 112))
    implicitHeight: open ? body.y + body.implicitHeight + 14 : 40

    Item {
        id: mark
        x: 14
        y: tv.open ? 14 : 10
        width: 20; height: 20
        Orb {
            anchors.fill: parent; size: 20
            visible: JD.orbsOn && !JD.activityIcon
            orbState: JD.searchingNow ? "searching" : JD.workers > 0 ? "working" : "solving"
        }
        Ring { anchors.fill: parent; size: 20; visible: !JD.orbsOn && !JD.activityIcon }
        Icon { anchors.centerIn: parent; name: JD.activityIcon; implicitSize: 18; visible: !!JD.activityIcon }
    }
    Label1 {
        anchors { left: mark.right; leftMargin: 10; right: side.left; rightMargin: 12; verticalCenter: mark.verticalCenter }
        visible: !tv.open
        text: tv.line
        TextSwap on text {}
    }
    Label2 {
        id: side
        anchors { right: more.left; rightMargin: 10; verticalCenter: mark.verticalCenter }
        visible: !tv.open
        width: visible ? implicitWidth : 0
        text: tv.meta
        font.features: { "tnum": 1 }
    }
    Column {
        id: body
        visible: tv.open
        anchors { left: mark.right; leftMargin: 12; right: more.left; rightMargin: 12 }
        y: 14
        spacing: 4
        Label1 {
            width: parent.width
            text: tv.line
            font.pixelSize: 15
            wrapMode: Text.Wrap
            maximumLineCount: 6
        }
        Label2 {
            width: parent.width
            visible: text !== ""
            text: tv.meta
            font.features: { "tnum": 1 }
        }
    }
    IconButton {
        id: more
        anchors { right: parent.right; rightMargin: 10; verticalCenter: mark.verticalCenter }
        size: 24
        icon: tv.open ? "go-up" : "go-down"
        onClicked: JD.workMore()
    }
}
