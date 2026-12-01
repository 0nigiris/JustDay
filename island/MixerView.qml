// Микшер: громкость всего, что звучит, в одном месте.
//
// Зачем он, если громкость программы уже есть в доке. В доке она под рукой ровно у той программы,
// на значок которой нажали, — и это правильный путь, когда мешает один конкретный Discord. Но
// «убавь всё, кроме игры» из дока не делается: надо обойти значки по одному, а половина звучащего
// в доке и не стоит — у браузерной вкладки нет своего значка вовсе. Микшер показывает всё сразу:
// выход, микрофон и каждый ручей, который сейчас играет.
//
// Что здесь наше, а что системы. Наше — только вид: ползунки, имена, порядок. Сама громкость живёт
// в PipeWire, на каждом узле своя, и мы её не храним и не пересчитываем — читаем и пишем. Поэтому
// то же самое, сделанное из pavucontrol или из плазмы, видно здесь сразу, и наоборот.
import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Services.Pipewire

Item {
    id: mx

    // Кто есть кто, решаем по media.class, а не по «это же поток»: у PipeWire поток бывает и
    // играющим, и пишущим, и это ровно противоположные вещи.
    //
    // И два рода ручьёв сюда не попадают. Монитор (stream.monitor) — не звук, а подглядывание за
    // ним: так рисуют полоску уровня в самой плазме, и их бывает сразу три штуки. Ползунок у
    // такого ручья не делает ничего, и место он занимает как настоящий. Второй — наш собственный
    // pw-record: это ассистент слушает своё имя, и предлагать человеку убавить громкость
    // собственных ушей ассистента незачем.
    function kindOf(node) {
        if (!node || !node.audio || !node.isStream) return ""
        const p = node.properties || ({})
        if (String(p["stream.monitor"]) === "true") return ""
        if ((p["application.name"] || "") === "pw-record") return ""
        // venmic (демонстрация экрана в Discord/Equibop) повторяет звук других программ своими
        // ручьями «venmic-loopback-playback-…»: громкость у оригинала, копия только путает.
        if (/^venmic-loopback/.test(node.name || "")) return ""
        const cls = p["media.class"] || ""
        if (cls === "Stream/Output/Audio") return "play"
        if (cls === "Stream/Input/Audio") return "rec"
        return ""
    }
    readonly property var streams: Pipewire.nodes.values.filter(n => mx.kindOf(n) === "play")
    readonly property var inputs: Pipewire.nodes.values.filter(n => mx.kindOf(n) === "rec")
    readonly property var sink: Pipewire.defaultAudioSink
    readonly property var source: Pipewire.defaultAudioSource

    // ───────────── что скрыто ─────────────
    // Лишние строки человек убирает крестиком: десять программ с неживыми ручьями (браузер, Steam,
    // уведомления) превращали микшер в простыню, а нужны были две. Список лежит в конфиге, а не в
    // оболочке, чтобы пережить перезапуск.
    readonly property var hidden: ((JD.settings.audio || ({})).mixer_hidden || [])
    property bool showHidden: false
    function keyOf(node) {
        const p = (node && node.properties) || ({})
        return String(p["application.name"] || (node && node.name) || "").toLowerCase()
    }
    function isHidden(key) { return !!key && hidden.indexOf(key) >= 0 }
    function setHidden(key, on) {
        if (!key) return
        const rest = hidden.filter(k => k !== key)
        JD.setConfig("audio.mixer_hidden", on ? rest.concat([key]) : rest)
    }
    readonly property var shownStreams: streams.filter(n => !isHidden(keyOf(n)))
    readonly property var shownInputs: inputs.filter(n => !isHidden(keyOf(n)))

    // Подписываемся на все узлы, а не на отобранные. Иначе выходит круг: отобрать ручьи можно
    // только по их свойствам, свойства приходят по подписке, а подписываемся мы на отобранное —
    // и половина ручьёв не появляется никогда. Панель живёт, только пока её смотрят, так что
    // подписка на всё стоит ровно столько, сколько на неё смотрят.
    PwObjectTracker { objects: Pipewire.nodes.values }

    function nameOf(node) {
        if (!node) return ""
        const p = node.properties || ({})
        // Браузер называет все потоки одинаково («Chromium»): без названия вкладки не понять, где что (Р2-48).
        // Electron-программы (Equibop — это Discord) представляются «Chromium» с ручьём «Playback»:
        // настоящее имя тогда только в имени процесса.
        const bin = p["application.process.binary"] || ""
        if (isBrowser(p) && /^playback$/i.test(p["media.name"] || "") && bin && !isBrowser({ "application.name": bin }))
            return /equibop|vesktop|discord/i.test(bin) ? "Discord" : bin.charAt(0).toUpperCase() + bin.slice(1)
        if (isBrowser(p) && p["media.name"]) return p["media.name"] + " — " + p["application.name"]
        // gpu-screen-recorder называет свои ручьи «gsr-default_output/_input». Прятать их нельзя:
        // человек должен видеть, что звук и микрофон пишутся, — но назвать по-человечески.
        if (/^gsr-/.test(node.name || "")) return "Запись экрана"
        return p["application.name"] || p["media.name"] || node.description || node.name || ""
    }
    readonly property var outputs: Pipewire.nodes.values.filter(n => n.isSink && !n.isStream && n.audio)
    // Имя устройства так, как его назвал бы человек. ALSA отдаёт «GA106 High Definition Audio
    // Controller Digital Stereo (HDMI) [27G2G3]» — это имя чипа видеокарты, а звук идёт в монитор;
    // в микшере такие строки читались как отладка, а не как продукт (ревизия 8 нояб.).
    function deviceName(node, fallback) {
        if (!node) return fallback
        const p = node.properties || ({})
        const desc = node.description || p["node.description"] || ""
        const nick = node.nickname || p["node.nick"] || ""
        const ff = p["device.form-factor"] || ""
        if (/hdmi|displayport/i.test(desc + " " + (node.name || "")))
            return "Монитор" + (nick && !/hdmi/i.test(nick) ? " " + nick : "")
        if (ff === "internal") return node.isSink ? "Выход компьютера" : "Вход компьютера"
        // Гнездо наушников на USB-микрофоне (Q2U): ALSA зовёт выход именем микрофона.
        if (node.isSink && /\bmic/i.test(desc)) return "Наушники (" + desc.split(/\s+/)[0] + ")"
        const plain = desc.replace(/\s+(Analog|Digital|Pro|Multichannel)(\s+(Stereo|Mono|Surround[\s\d.]*))?(\s+Input|\s+Output)?$/i, "")
        const name = plain || nick || node.name || fallback
        return ff === "headphones" || ff === "headset" ? "Наушники " + name : name
    }
    function isBrowser(p) { return /chrom|firefox|brave|vivaldi|opera|edge/i.test(p["application.name"] || "") }
    function noteOf(node) {
        if (!node) return ""
        const p = node.properties || ({})
        const what = p["media.name"] || ""
        const who = p["application.name"] || ""
        const note = what && what !== who && !isBrowser(p) ? what : (p["application.process.binary"] || "")
        // «waywallen.renderer.wescene.playback» — внутренний идентификатор потока, человеку он ничего
        // не говорит и делает микшер похожим на отладочную панель.
        if (/^[\w-]+([._][\w-]+){2,}$/.test(note)) return ""
        // «Audio Stream», «Playback» — имя по умолчанию из библиотеки, а не подпись.
        return /^(audio stream|playback|output|audio)$/i.test(note) || note === nameOf(node) ? "" : note
    }
    // Значок берём только тот, который программа назвала сама. Имя двоичного файла в роли имени
    // значка выглядит правдоподобно и врёт: в теме находится что-нибудь похожее по названию, и в
    // микшере появляется розовый квадрат неизвестно от чего. Лучше честный громкоговоритель.
    function iconOf(node) {
        const p = (node && node.properties) || ({})
        return p["application.icon_name"] || ""
    }

    // ───────────── одна строка микшера ─────────────
    //
    // Ползунок отдаёт значение сразу, без пружин: звук правят на слух, и задержка между рукой и
    // громкостью тут недопустима — руку ведут по тому, что слышно.
    component Lane: Rectangle {
        id: lane
        property var node: null
        property string title: ""
        property string note: ""
        property string glyph: ""           // значок программы из темы, если программа его назвала
        property string own: "volume-2"     // наш штриховой — на случай, если не назвала
        property bool strong: false        // выход и микрофон — крупнее прочих
        property color tint: JD.accentBlue
        property string hideKey: ""        // непусто — у строки есть крестик «убрать из микшера»

        readonly property real value: node && node.audio ? node.audio.volume : 0
        readonly property bool silent: !!node && !!node.audio && node.audio.muted

        Layout.fillWidth: true
        implicitHeight: strong ? 66 : 54
        radius: 14
        color: laneHover.hovered ? JD.fill1 : Qt.rgba(1, 1, 1, 0.04)
        Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
        HoverHandler { id: laneHover }

        // Дорожка — от нуля до полутора: усиление видно на самой дорожке, а не торчит за её краем
        // (на Windows усиления нет: там потолок — сто).
        readonly property real ceiling: Qt.platform.os === "windows" ? 1 : 1.5
        function setVolume(v) {
            if (lane.node && lane.node.audio) lane.node.audio.volume = Math.max(0, Math.min(ceiling, v))
        }
        // С пальца: у ста процентов залипает, чтобы в усиление не проскочить случайно
        function setFromX(x) {
            const v = x / track.width * ceiling
            setVolume(Math.abs(v - 1) < 0.05 ? 1 : v)
        }

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 14
            anchors.rightMargin: 14
            spacing: 12

            // Значок глушения он же и значок источника: две кнопки на одно и то же — лишняя.
            Rectangle {
                Layout.alignment: Qt.AlignVCenter
                implicitWidth: lane.strong ? 38 : 32
                implicitHeight: implicitWidth
                radius: width / 2
                color: lane.silent ? Qt.rgba(1, 0.27, 0.23, 0.22) : JD.fill1
                Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                Icon {
                    anchors.centerIn: parent
                    name: lane.silent ? "volume-x" : (lane.glyph || lane.own)
                    fallback: lane.own
                    implicitSize: lane.strong ? 19 : 16
                    tint: lane.silent ? JD.accentRed : JD.text1
                    theme: !lane.silent && !!lane.glyph
                }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                TapHandler {
                    gesturePolicy: TapHandler.ReleaseWithinBounds
                    onTapped: if (lane.node && lane.node.audio) lane.node.audio.muted = !lane.silent
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignVCenter
                spacing: lane.note ? 3 : 0

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Label1 {
                        Layout.fillWidth: true
                        font.pixelSize: lane.strong ? 14 : 13
                        color: lane.silent ? JD.text3 : JD.text1
                        text: lane.title
                    }
                    Label2 {
                        font.pixelSize: 12
                        font.features: ({ "tnum": 1 })
                        visible: !!lane.node   // микрофона нет — нет и громкости: «0%» и ползунок звали двигать пустоту
                        color: lane.silent ? JD.text3 : JD.text2
                        text: Math.round(lane.value * 100) + "%"
                    }
                    Rectangle {
                        visible: !!lane.hideKey && laneHover.hovered
                        implicitWidth: 20; implicitHeight: 20; radius: 10
                        color: hideHover.hovered ? JD.fill2 : "transparent"
                        Icon { anchors.centerIn: parent; name: "x"; implicitSize: 12; tint: JD.text2 }
                        HoverHandler { id: hideHover; cursorShape: Qt.PointingHandCursor }
                        TapHandler { gesturePolicy: TapHandler.ReleaseWithinBounds; onTapped: mx.setHidden(lane.hideKey, true) }
                    }
                }

                Label2 {
                    Layout.fillWidth: true
                    visible: !!lane.note && !!text
                    font.pixelSize: 11
                    color: JD.text3
                    text: JD.flat(lane.note)
                }

                // Дорожка во всю ширину строки: целиться в неё надо не глядя.
                Rectangle {
                    id: track
                    visible: !!lane.node
                    Layout.fillWidth: true
                    Layout.preferredHeight: lane.strong ? 7 : 5
                    radius: height / 2
                    color: Qt.rgba(1, 1, 1, 0.16)

                    Rectangle {
                        height: parent.height
                        radius: parent.radius
                        width: parent.width * Math.max(0, Math.min(1, lane.value)) / lane.ceiling
                        color: lane.silent ? JD.text3 : lane.tint
                        Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                    }
                    // Громче ста процентов — другим цветом: это уже усиление, и звучит оно
                    // соответственно. Молча дорисовывать полоску дальше было бы нечестно.
                    Rectangle {
                        height: parent.height
                        radius: parent.radius
                        visible: lane.value > 1
                        x: parent.width / lane.ceiling - radius * 2
                        width: parent.width * (Math.min(lane.ceiling, lane.value) - 1) / lane.ceiling + radius * 2
                        color: JD.accentOrange
                    }
                    // метка «сто процентов»: где кончается громкость и начинается усиление
                    Rectangle {
                        visible: lane.ceiling > 1
                        width: 2; height: parent.height + 6; radius: 1
                        anchors.verticalCenter: parent.verticalCenter
                        x: parent.width / lane.ceiling - 1
                        color: Qt.rgba(1, 1, 1, 0.35)
                    }
                    Rectangle {
                        width: lane.strong ? 15 : 13
                        height: width
                        radius: width / 2
                        color: "#ffffff"
                        y: (parent.height - height) / 2
                        x: Math.max(0, Math.min(parent.width - width,
                                    parent.width * Math.max(0, lane.value) / lane.ceiling - width / 2))
                    }

                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    DragHandler {
                        target: null
                        xAxis.enabled: true
                        yAxis.enabled: false
                        onCentroidChanged: if (active) lane.setFromX(centroid.position.x)
                    }
                    // Один обработчик на оба жеста: второй рядом забирал нажатие себе, и щелчок по
                    // дорожке не делал ничего. Двойной — ровно сто: вернуться к «как было» после усиления.
                    TapHandler {
                        margin: 8
                        gesturePolicy: TapHandler.ReleaseWithinBounds
                        onSingleTapped: e => lane.setFromX(e.position.x)
                        onDoubleTapped: lane.setVolume(1.0)
                    }
                    // Колесом — по пять процентов: точность руки на узкой дорожке кончается
                    // примерно там же.
                    WheelHandler {
                        onWheel: event => {
                            lane.setVolume(lane.value + (event.angleDelta.y > 0 ? 0.05 : -0.05))
                            event.accepted = true
                        }
                    }
                }
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 10

        // ───────────── выход и микрофон ─────────────
        Lane {
            node: mx.sink
            strong: true
            own: "volume-2"
            tint: JD.accentBlue
            title: mx.sink ? mx.deviceName(mx.sink, "Выход") : "Выхода нет"
            note: "Общая громкость — всё сразу"
        }
        // Куда звук идёт: наушники/колонки одним щелчком (он жаловался, что наушники пропали из настроек)
        Flow {
            Layout.fillWidth: true
            spacing: 6
            visible: mx.outputs.length > 1
            Repeater {
                model: mx.outputs
                delegate: Rectangle {
                    required property var modelData
                    // На Windows узел сам знает, он ли сейчас главный: QML не даёт объекту-заглушке свойство «id».
                    readonly property bool on: modelData.on !== undefined ? modelData.on : mx.sink && modelData.id === mx.sink.id
                    readonly property string label: mx.deviceName(modelData, "Выход")
                    height: 26; width: chipText.implicitWidth + 20; radius: 13
                    color: on ? JD.accentBlue : Qt.rgba(1, 1, 1, 0.1)
                    Label2 { id: chipText; anchors.centerIn: parent; font.pixelSize: 12
                             color: parent.on ? "#ffffff" : JD.text2
                             text: parent.label }
                    TapHandler { onTapped: Quickshell.execDetached(["wpctl", "set-default", String(modelData.id)]) }
                }
            }
        }
        Lane {
            visible: !mx.isHidden("__mic")
            hideKey: "__mic"
            node: mx.source
            strong: true
            own: "mic"
            // Цвет говорит, что это: громкость — основной цвет везде, микрофон — оранжевый, как точка
            // «вас слышат» у Apple. Раньше приложения были фиолетовыми, микрофон бирюзовым, и он не
            // понимал, чем нижние полосы отличаются от верхней (13 окт) — ничем, кроме имени.
            tint: JD.accentOrange
            title: mx.source ? mx.deviceName(mx.source, "Микрофон") : "Микрофона нет"
            note: mx.source ? "Что слышат остальные" : "Подключите микрофон — он появится здесь сам"
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 1
            color: Qt.rgba(1, 1, 1, 0.08)
        }

        // ───────────── кто сейчас звучит ─────────────
        //
        // Пусто — так и сказано словами. Пустой список без объяснения читается как поломка: не
        // видно, то ли ничего не играет, то ли микшер не нашёл звук вовсе.
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            Column {
                anchors.centerIn: parent
                spacing: 8
                visible: mx.shownStreams.length === 0 && mx.shownInputs.length === 0
                Icon {
                    anchors.horizontalCenter: parent.horizontalCenter
                    name: "volume-x"
                    implicitSize: 26
                    tint: JD.text3
                }
                Label2 {
                    anchors.horizontalCenter: parent.horizontalCenter
                    color: JD.text3
                    text: "Сейчас никто не звучит"
                }
            }

            Flickable {
                anchors.fill: parent
                contentHeight: rows.implicitHeight
                clip: true
                interactive: contentHeight > height
                boundsBehavior: Flickable.StopAtBounds

                ColumnLayout {
                    id: rows
                    width: parent.width
                    spacing: 8

                    Repeater {
                        model: mx.shownStreams
                        delegate: Lane {
                            required property var modelData
                            hideKey: mx.keyOf(modelData)
                            node: modelData
                            title: mx.nameOf(modelData)
                            note: mx.noteOf(modelData)
                            glyph: mx.iconOf(modelData)
                            tint: JD.accentBlue
                        }
                    }
                    Repeater {
                        model: mx.shownInputs
                        delegate: Lane {
                            required property var modelData
                            hideKey: mx.keyOf(modelData)
                            node: modelData
                            title: mx.nameOf(modelData)
                            note: "слушает микрофон"
                            own: "mic"
                            tint: JD.accentOrange
                        }
                    }
                }
            }
        }

        // ───────────── скрытое ─────────────
        // Строка видна, только если что-то скрыто: у человека, который ничего не убирал, её нет вовсе.
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 6
            visible: mx.hidden.length > 0
            Label2 {
                color: JD.text2
                text: (mx.showHidden ? "Скрыто — нажмите, чтобы вернуть" : "Скрыто: " + mx.hidden.length + " · показать")
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                TapHandler { gesturePolicy: TapHandler.ReleaseWithinBounds; onTapped: mx.showHidden = !mx.showHidden }
            }
            Flow {
                Layout.fillWidth: true
                spacing: 6
                visible: mx.showHidden
                Repeater {
                    model: mx.hidden
                    delegate: Rectangle {
                        required property string modelData
                        height: 26; width: hiddenText.implicitWidth + 20; radius: 13
                        color: Qt.rgba(1, 1, 1, 0.1)
                        Label2 { id: hiddenText; anchors.centerIn: parent; font.pixelSize: 12; color: JD.text2
                                 text: modelData === "__mic" ? "Микрофон" : modelData }
                        TapHandler { onTapped: mx.setHidden(modelData, false) }
                    }
                }
            }
        }
    }
}
