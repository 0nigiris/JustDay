// Знакомство с тем, как всем пользоваться: идёт сразу после первого приветствия и открывается снова
// из «Общих». 30 дек. он просил «простой ненавязчивый туториал, который всё объясняет чётко»:
// приветствие спрашивало имя и модель, а что нажимать дальше, оставалось одной строкой на последнем
// шаге. Здесь по одной вещи на карточку, клавиши — те, что стоят у человека сейчас, и пропустить
// можно в любой момент.
pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

Item {
    id: tr
    property int step: 0
    readonly property bool win: Qt.platform.os === "windows"
    readonly property var hk: JD.hotkeys || ({})
    function key(id, dflt) { return hk[id] || dflt }
    readonly property var steps: [
        { icon: "panel-top", title: JD.tr("Островок"),
          text: JD.tr("Наведите — покажет подробности того, что идёт сейчас: музыку, таймер, ответ. Нажмите — откроется главное меню."),
          keys: [] },
        { icon: "mic", title: JD.tr("Сказать или написать"),
          text: win ? JD.tr("Кнопка микрофона в меню слушает голос, строка сверху — для текста.")
                    : JD.tr("Первое сочетание — сказать голосом, второе — написать. Передумали — третье отменяет всё, что он делает."),
          keys: win ? [key("type", "Alt+Space")] : [key("talk", "Meta+J"), key("type", "Meta+K"), key("cancel", "Meta+Shift+J")] },
        { icon: "shield", title: JD.tr("Он спросит, прежде чем"),
          text: JD.tr("Отправить, удалить, оплатить — только после вашего «да». Иногда он сам задаёт вопрос с вариантами: щёлкните, напишите свой или ответьте голосом."),
          keys: win ? [] : [key("yes", "Meta+Y"), key("no", "Meta+N")] },
        { icon: "search", title: JD.tr("Поиск"),
          text: JD.tr("Программы, файлы, настройки, расчёты — одна строка. Начните печатать сразу."),
          keys: win ? [] : [key("apps", "Alt+Space")], skip: win },
        { icon: "clipboard", title: JD.tr("Буфер и эмодзи"),
          text: JD.tr("Всё скопированное за день, и эмодзи с поиском. Выбранное вставится туда, где был курсор."),
          keys: [key("clip", "Meta+V"), key("emoji", "Meta+.")], skip: win },
        { icon: "app-window", title: JD.tr("Док"),
          text: JD.tr("Программы по порядку открываются цифрами. Правый щелчок по значку — закрепить, переименовать, сменить значок."),
          keys: [JD.tr("Meta+1…9"), key("pin", "Meta+P")], skip: !JD.dockOn },
        { icon: "settings", title: JD.tr("Всё остальное"),
          text: JD.tr("Почта, голос, вид островка — в настройках, шестерёнка в меню. Там же, в «Общих», это знакомство можно пройти снова."),
          keys: [] },
    ].filter(s => !s.skip)
    readonly property var cur: steps[Math.min(step, steps.length - 1)]

    function done() { JD.closeTools() }
    function next() { if (step >= steps.length - 1) done(); else step++ }
    // Страница живёт всё время, пока жив островок: повторное знакомство из настроек начинается с начала.
    onVisibleChanged: if (visible) { step = 0; forceActiveFocus() }
    Keys.onRightPressed: next()
    Keys.onReturnPressed: next()
    Keys.onLeftPressed: if (step > 0) step--
    Keys.onEscapePressed: done()

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 12
        spacing: 18

        Item { Layout.fillHeight: true }
        Rectangle {
            Layout.alignment: Qt.AlignHCenter
            implicitWidth: 72; implicitHeight: 72; radius: 22
            color: Qt.rgba(JD.accentBlue.r, JD.accentBlue.g, JD.accentBlue.b, 0.16)
            Icon { anchors.centerIn: parent; name: tr.cur.icon; implicitSize: 32; tint: JD.accentBlue }
        }
        Text {
            Layout.alignment: Qt.AlignHCenter
            text: tr.cur.title
            font.family: JD.fontFamily; font.pixelSize: 26; font.weight: Font.DemiBold; color: JD.text1
        }
        Text {
            Layout.alignment: Qt.AlignHCenter
            Layout.maximumWidth: 520
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap; lineHeight: 1.25
            text: tr.cur.text
            font.family: JD.fontFamily; font.pixelSize: 15; color: JD.text2
        }
        Row {
            Layout.alignment: Qt.AlignHCenter
            spacing: 8
            visible: tr.cur.keys.length > 0
            Repeater {
                model: tr.cur.keys
                Rectangle {
                    required property string modelData
                    width: kt.implicitWidth + 20; height: 30; radius: 8
                    color: JD.fill1
                    border.width: 1; border.color: JD.fill2
                    Text { id: kt; anchors.centerIn: parent; text: parent.modelData; color: JD.text1
                           font.family: JD.fontFamily; font.pixelSize: 13; font.weight: Font.DemiBold }
                }
            }
        }
        Item { Layout.fillHeight: true }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Row {
                spacing: 6
                Repeater {
                    model: tr.steps.length
                    Rectangle {
                        required property int index
                        width: index === tr.step ? 20 : 7; height: 7; radius: 3.5
                        color: index === tr.step ? JD.accentBlue : JD.fill2
                        Behavior on width { enabled: JD.animOn; NumberAnimation { duration: JD.dur(260); easing.type: Easing.OutCubic } }
                    }
                }
            }
            Item { Layout.fillWidth: true }
            Label2 { text: JD.tr("Пропустить"); visible: tr.step < tr.steps.length - 1
                     HoverHandler { cursorShape: Qt.PointingHandCursor }
                     TapHandler { onTapped: tr.done() } }
            Rectangle {
                implicitWidth: 120; implicitHeight: 40; radius: 20
                color: JD.accentBlue
                Text { anchors.centerIn: parent; text: tr.step >= tr.steps.length - 1 ? JD.tr("Понятно") : JD.tr("Дальше")
                       color: "white"; font.family: JD.fontFamily; font.pixelSize: 14; font.weight: Font.DemiBold }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: tr.next() }
            }
        }
    }
}
