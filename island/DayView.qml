// День: весь распорядок на сегодня и что именно делать в каждом деле.
//
// Зачем на компьютере, а не только в телефоне. Почти весь день он сидит за компьютером, а план
// жил только в приложении: в островке было восемь вкладок, и ни в одной — его дня.
//
// Почему справа подсказка, а не заметка под строкой. «Немецкий, 45 минут» в 16:00 ничего не
// говорит: что открыть, что делать, когда хватит. Щелчок по делу показывает шаги по минутам и
// ссылки, которые открываются сразу в браузере (day.guide, src/justday/guides.toml).
pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

Item {
    id: dv

    readonly property var d: JD.dayPlan
    readonly property var rows: d && d.now ? [d.now].concat(d.next || []) : []
    property int pick: 0
    readonly property var cur: rows.length ? rows[Math.min(pick, rows.length - 1)] : null
    readonly property var colors: ({ school: "#8e8e93", sport: "#ff6b4a", jp: "#ff5c8a", en: "#5aa9ff",
        de: "#ffd24a", draw: "#c58bff", money: "#3ddc84", proj: "#4fd1c5", home: "#ffa94d",
        read: "#e0b07a", rest: "#5f6470", life: "#6b6f7a", sleep: "#3a3d46" })

    // Раз в минуту: «сейчас» сдвигается само, и вчерашняя картинка врала бы.
    Timer {
        interval: 60000; repeat: true; triggeredOnStart: true
        running: dv.visible
        onTriggered: JD.dayRefresh()
    }

    // Пусто — объяснить словами: пустая страница читается как поломка.
    Column {
        anchors.centerIn: parent
        visible: !dv.rows.length
        spacing: 8
        Icon { anchors.horizontalCenter: parent.horizontalCenter; name: "calendar-clock"; implicitSize: 26; tint: JD.text3 }
        Label2 {
            anchors.horizontalCenter: parent.horizontalCenter
            color: JD.text3
            text: dv.d && dv.d.error ? dv.d.error : JD.tr("На сегодня дел не осталось")
        }
    }

    RowLayout {
        anchors.fill: parent
        visible: dv.rows.length > 0
        spacing: 14

        // ───────────── весь день ─────────────
        ColumnLayout {
            // Вложенный ColumnLayout по умолчанию тянется вширь и съедал подсказку справа.
            Layout.fillWidth: false
            Layout.preferredWidth: Math.min(340, dv.width * 0.42)
            Layout.maximumWidth: Math.min(340, dv.width * 0.42)
            Layout.fillHeight: true
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                SectionLabel { Layout.fillWidth: true; text: JD.tr("СЕГОДНЯ") }
                Label2 { color: JD.text3; font.pixelSize: 12; text: JD.tr("сон в ") + (dv.d ? dv.d.bed : "") }
            }

            Flickable {
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentHeight: list.implicitHeight
                clip: true
                interactive: contentHeight > height
                boundsBehavior: Flickable.StopAtBounds

                ColumnLayout {
                    id: list
                    width: parent.width
                    spacing: 4

                    Repeater {
                        model: dv.rows
                        delegate: Rectangle {
                            id: row
                            required property var modelData
                            required property int index
                            readonly property bool sel: row.index === dv.pick
                            Layout.fillWidth: true
                            implicitHeight: 40
                            radius: 12
                            color: sel ? JD.fill2 : (rowHover.hovered ? JD.fill1 : "transparent")
                            Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }

                            RowLayout {
                                anchors { fill: parent; leftMargin: 12; rightMargin: 12 }
                                spacing: 10
                                Rectangle {
                                    implicitWidth: 8; implicitHeight: 8; radius: 4
                                    color: dv.colors[row.modelData.kind] || "#6b6f7a"
                                }
                                Label2 {
                                    Layout.preferredWidth: 42
                                    color: JD.text3
                                    font.features: { "tnum": 1 }
                                    text: row.modelData.at
                                }
                                Label1 {
                                    Layout.fillWidth: true
                                    elide: Text.ElideRight
                                    font.weight: row.index === 0 ? Font.DemiBold : Font.Normal
                                    text: row.modelData.what
                                }
                                Icon {
                                    visible: !!row.modelData.guide
                                    name: "chevron-right"; implicitSize: 13; tint: JD.text3
                                }
                            }
                            HoverHandler { id: rowHover; cursorShape: Qt.PointingHandCursor }
                            TapHandler {
                                gesturePolicy: TapHandler.ReleaseWithinBounds
                                onTapped: dv.pick = row.index
                            }
                        }
                    }
                }
            }

            // Отметки — только для того, что идёт сейчас: «сделал» про будущее дело сдвинуло бы
            // весь день, а человек просто хотел посмотреть.
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                PillButton {
                    Layout.fillWidth: true
                    label: JD.tr("Сделал")
                    tint: JD.accentBlue
                    onClicked: { JD.dayAct("done"); dv.pick = 0 }
                }
                PillButton {
                    label: JD.tr("Пропустить")
                    onClicked: { JD.dayAct("skip"); dv.pick = 0 }
                }
            }
        }

        Rectangle { Layout.fillHeight: true; implicitWidth: 1; color: Qt.rgba(1, 1, 1, 0.08) }

        // ───────────── что делать ─────────────
        Flickable {
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentHeight: detail.implicitHeight
            clip: true
            interactive: contentHeight > height
            boundsBehavior: Flickable.StopAtBounds

            ColumnLayout {
                id: detail
                width: parent.width
                spacing: 10
                readonly property var g: dv.cur && dv.cur.guide ? dv.cur.guide : null

                Label2 {
                    color: JD.text3
                    font.features: { "tnum": 1 }
                    text: dv.cur ? dv.cur.at + "–" + dv.cur.end : ""
                }
                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    font.family: JD.fontFamily
                    font.pixelSize: 20
                    font.weight: Font.Bold
                    color: JD.text1
                    text: dv.cur ? dv.cur.what : ""
                }
                Label1 {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    color: JD.text2
                    text: detail.g ? detail.g.what || "" : (dv.cur && dv.cur.note ? dv.cur.note : JD.tr("Здесь всё и так понятно."))
                }

                SectionLabel { visible: !!(detail.g && detail.g.steps); Layout.topMargin: 6; text: JD.tr("ПО ШАГАМ") }
                Repeater {
                    model: detail.g && detail.g.steps ? detail.g.steps : []
                    delegate: RowLayout {
                        id: step
                        required property var modelData
                        required property int index
                        Layout.fillWidth: true
                        spacing: 10
                        Rectangle {
                            Layout.alignment: Qt.AlignTop
                            implicitWidth: 22; implicitHeight: 22; radius: 11
                            color: JD.fill2
                            Label2 { anchors.centerIn: parent; font.pixelSize: 12; font.weight: Font.DemiBold; text: step.index + 1 }
                        }
                        Label1 { Layout.fillWidth: true; wrapMode: Text.Wrap; font.weight: Font.Normal; text: step.modelData }
                    }
                }

                SectionLabel { visible: !!(detail.g && detail.g.tips); Layout.topMargin: 6; text: JD.tr("СОВЕТЫ") }
                Repeater {
                    model: detail.g && detail.g.tips ? detail.g.tips : []
                    delegate: Label2 {
                        id: tip
                        required property var modelData
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: JD.text2
                        text: "•  " + tip.modelData
                    }
                }

                SectionLabel { visible: !!(detail.g && detail.g.links); Layout.topMargin: 6; text: JD.tr("ССЫЛКИ") }
                Flow {
                    Layout.fillWidth: true
                    spacing: 8
                    Repeater {
                        model: detail.g && detail.g.links ? detail.g.links : []
                        delegate: PillButton {
                            id: link
                            required property var modelData
                            label: link.modelData.t + "  ↗"
                            onClicked: Qt.openUrlExternally(link.modelData.u)
                        }
                    }
                }
            }
        }
    }
}
