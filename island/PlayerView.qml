// Вынесено из shell.qml (Р-80).
import QtQuick
import QtQuick.Layouts
import QtQuick.Effects
import Quickshell.Widgets

// the big player: cover, title, progress, shuffle · prev · play · next · repeat, the queue
View {
    id: pl
    readonly property var p: JD.player || ({})
    property color tint: JD.artTint(p.color)
    Behavior on tint { enabled: JD.animOn; ColorAnimation { duration: JD.durSlow; easing.type: JD.easeOut } }
    property real now: Date.now()
    property bool queueOpen: false
    property bool fxOpen: false
    // Ползунок звука сдвинут: шлём все ползунки разом, демон сам держит их в пределах
    function setFx(key, v, band) {
        const fx = Object.assign({ eq: [0, 0, 0, 0, 0] }, pl.p.fx || {})
        if (key === "eq") { fx.eq = fx.eq.slice(); fx.eq[band] = v } else fx[key] = v
        JD.media("fx", fx); pl.optimistic({ fx: fx, sound: "custom" })
    }
    property int volumeWas: 0      // where the mute button came from
    Timer { interval: 250; repeat: true; running: pl.visible && !pl.p.paused; onTriggered: pl.now = Date.now() }
    readonly property real pos: { pl.now; return JD.playerPos(Date.now()) }
    // текст в такт: какая строка сейчас (с запасом 0,3 с — глаз опаздывает за ухом)
    readonly property bool hasLyrics: JD.lyricsFor === (p.title || "") && JD.lyrics.length > 0
    readonly property int lyricAt: {
        if (!hasLyrics) return -1
        let i = -1
        for (let k = 0; k < JD.lyrics.length && JD.lyrics[k][0] <= pos + 0.3; k++) i = k
        return i
    }
    onPChanged: if (p.title && JD.lyricsFor !== p.title && visible) JD.send({ cmd: "lyrics" })
    onVisibleChanged: if (visible && p.title && JD.lyricsFor !== p.title) JD.send({ cmd: "lyrics" })
    // повтор отрезка A–B. ponytail: проверяется раз в 250 мс и только пока карточка плеера открыта
    property real loopA: -1
    property real loopB: -1
    readonly property string trackKey: (p.title || "") + "|" + (p.index || 0)
    onTrackKeyChanged: { loopA = -1; loopB = -1 }
    // Ручку нельзя протащить за соседнюю: между A и B остаётся хотя бы секунда.
    function moveMark(which, sec) {
        const dur = p.duration || 0
        if (which === "A") loopA = Math.max(0, Math.min(sec, loopB - 1))
        else loopB = Math.min(dur, Math.max(sec, loopA + 1))
    }
    onPosChanged: if (loopA >= 0 && loopB > loopA && pos >= loopB && !p.paused) {
        JD.media("seek", loopA); optimistic({ pos: loopA })
    }
    readonly property var upcoming: (p.queue || []).filter(q => q.i >= (p.index || 0))
    implicitWidth: 540
    implicitHeight: plCol.implicitHeight + 36
    onShownChanged: if (!shown) queueOpen = false
    function optimistic(change) { JD.player = Object.assign({}, JD.player, change); JD.playerAt = Date.now() }
    // the cover's colour glows through from the top
    // Скругление то же, что у острова (30): подложка была прямоугольной, и её верхние углы торчали
    // из-под дуги карточки (Р-46). `clip` у острова обрезает по прямоугольнику, а не по дуге.
    // Под карточкой — сама обложка, сильно размытая (п.46, как у Apple Music): плеер окрашен песней,
    // а не одним средним цветом. Без обложки остаётся прежнее свечение цветом трека.
    ClippingRectangle {
        anchors.fill: parent
        radius: 30
        color: "transparent"
        Image {
            id: backdrop
            anchors.centerIn: parent
            width: parent.width * 1.3; height: width
            source: pl.p.thumb ? JD.fileUrl(pl.p.thumb) : ""
            sourceSize.width: 96          // размытию хватает крошечной картинки, а память и время — не тратим
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            visible: false
        }
        MultiEffect {
            anchors.fill: backdrop
            source: backdrop
            visible: backdrop.status === Image.Ready && JD.playerPage !== "library"
            blurEnabled: true; blur: 1.0; blurMax: 64
            saturation: 0.25
            opacity: 0.55
        }
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                GradientStop { position: 0; color: Qt.rgba(pl.tint.r, pl.tint.g, pl.tint.b, 0.22) }
                GradientStop { position: 0.55; color: Qt.rgba(0, 0, 0, 0.35) }
                GradientStop { position: 1; color: Qt.rgba(0, 0, 0, 0.6) }
            }
        }
    }
    // колесо над плеером — громкость, как над любым плеером
    WheelHandler {
        onWheel: e => {
            const v = Math.max(0, Math.min(100, (pl.p.volume || 0) + (e.angleDelta.y > 0 ? 5 : -5)))
            JD.media("volume", v); pl.optimistic({ volume: v })
        }
    }
    ColumnLayout {
        id: plCol
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 18 }
        spacing: 10
        // Главное меню — вторая страница той же карточки: значок-сетка никто не находил (Р2-30).
        // «Сейчас играет» и «Медиатека» — два вида одного плеера, а «Островок» — выход из него. Третьим
        // сегментом он выглядел как ещё один вид, и нажатие «выкидывало» из выбора (13 окт, п.5).
        Row {
            Layout.alignment: Qt.AlignHCenter
            spacing: 8
            Rectangle {
                width: pageRow.implicitWidth + 4; height: 28
                radius: 14; color: Qt.rgba(1, 1, 1, 0.08)
                Row {
                    id: pageRow
                    anchors.centerIn: parent; spacing: 2
                    Repeater {
                        model: [{ l: JD.tr("Сейчас играет"), cur: JD.playerPage === "now", page: "now" },
                                { l: JD.tr("Медиатека"), cur: JD.playerPage === "library", page: "library" }]
                               .filter(t => t.page !== "now" || JD.musicOn)  // в тишине «сейчас» пусто и закрывало плеер
                        Rectangle {
                            required property var modelData
                            width: pageText.implicitWidth + 24; height: 24; radius: 12
                            color: modelData.cur ? Qt.rgba(1, 1, 1, 0.18) : "transparent"
                            Text { id: pageText; anchors.centerIn: parent; text: modelData.l; font.pixelSize: 12
                                   color: modelData.cur ? "#ffffff" : Qt.rgba(1, 1, 1, 0.7) }
                            TapHandler { enabled: !modelData.cur; onTapped: {
                                JD.playerPage = modelData.page; if (modelData.page === "library") JD.libRefresh()
                            } }
                            HoverHandler { cursorShape: modelData.cur ? Qt.ArrowCursor : Qt.PointingHandCursor }
                        }
                    }
                }
            }
            Rectangle {
                width: islandText.implicitWidth + 24; height: 28; radius: 14
                color: islandHover.hovered ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(1, 1, 1, 0.08)
                Text { id: islandText; anchors.centerIn: parent; text: JD.tr("Островок"); font.pixelSize: 12
                       color: Qt.rgba(1, 1, 1, 0.7) }
                TapHandler { onTapped: { JD.playerOpen = false; JD.expanded = true } }
                HoverHandler { id: islandHover; cursorShape: Qt.PointingHandCursor }
            }
        }
        MusicLibrary {
            visible: JD.playerPage === "library"
            Layout.fillWidth: true
            tint: pl.tint
        }
        ColumnLayout {
            id: nowPage
            visible: JD.playerPage !== "library"
            Layout.fillWidth: true
            spacing: 10
        // the cover, large: a tap on the small one opens it, a tap on it puts it back
        Item {
            Layout.fillWidth: true
            // plCol's width, not its own: a hidden item in a layout has none, and would never grow back
            Layout.preferredHeight: JD.artOpen ? plCol.width : 0
            visible: Layout.preferredHeight > 1
            clip: true
            Behavior on Layout.preferredHeight { enabled: JD.animOn; NumberAnimation { duration: JD.dur(JD.slideMs); easing.type: JD.easeOut } }
            Art {
                width: plCol.width; height: plCol.width
                size: plCol.width
                tint: pl.tint; src: pl.p.thumb || ""
                opacity: JD.artOpen ? 1 : 0
                scale: JD.artOpen ? 1 : 0.92
                Behavior on opacity { enabled: JD.animOn; NumberAnimation { duration: JD.dur(240); easing.type: JD.easeOut } }
                Behavior on scale { enabled: JD.animOn; NumberAnimation { duration: JD.dur(JD.slideMs); easing.type: JD.easeOut } }
            }
            HoverHandler { cursorShape: Qt.PointingHandCursor }
            TapHandler { onTapped: JD.artOpen = false }
        }
        RowLayout {
            spacing: 14
            Art {
                size: 124; tint: pl.tint; src: pl.p.thumb || ""
                visible: !JD.artOpen
                // тень от обложки: она лежит над размытым фоном, а не впечатана в него
                layer.enabled: true
                layer.effect: MultiEffect { shadowEnabled: true; shadowBlur: 0.8; shadowOpacity: 0.55; shadowVerticalOffset: 6 }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: JD.artOpen = true }
            }
            ColumnLayout {
                spacing: 2
                Layout.fillWidth: true
                Label2 {
                    visible: !!pl.p.source
                    text: (pl.p.source || "").toUpperCase()
                    color: pl.tint; font.pixelSize: 10; font.weight: Font.DemiBold; font.letterSpacing: 0.6
                    Layout.fillWidth: true
                }
                Label1 { text: pl.p.title || ""; TextSwap on text {} font.pixelSize: 20; font.weight: Font.DemiBold; wrapMode: Text.Wrap; maximumLineCount: 2; Layout.fillWidth: true }
                Label2 { text: pl.p.artist || ""; TextSwap on text {} font.pixelSize: 14; Layout.fillWidth: true }
                Spectrum {
                    visible: !JD.artOpen
                    Layout.fillWidth: true
                    Layout.preferredHeight: 30
                    Layout.topMargin: 8
                    tint: Qt.lighter(pl.tint, 1.25)
                    playing: !pl.p.paused
                }
            }
            IconButton { icon: "house"; size: 26; Layout.alignment: Qt.AlignTop; onClicked: { JD.playerOpen = false; JD.expanded = true } }   // П13: в меню
            IconButton { icon: "go-up"; size: 26; Layout.alignment: Qt.AlignTop; Layout.rightMargin: -5; onClicked: JD.playerOpen = false }
        }
        // строка, которая звучит, и следующая — тише; пустая строка в тексте (проигрыш) показывает «♪»
        ColumnLayout {
            visible: pl.hasLyrics && pl.lyricAt >= 0
            Layout.fillWidth: true
            Layout.topMargin: 6
            spacing: 2
            Label1 {
                text: pl.lyricAt >= 0 ? (JD.lyrics[pl.lyricAt][1] || "♪") : ""
                TextSwap on text {}
                font.pixelSize: 17; font.weight: Font.DemiBold
                wrapMode: Text.Wrap; maximumLineCount: 2; Layout.fillWidth: true
            }
            Label2 {
                text: pl.lyricAt >= 0 && pl.lyricAt + 1 < JD.lyrics.length ? JD.lyrics[pl.lyricAt + 1][1] : ""
                TextSwap on text {}
                font.pixelSize: 13; opacity: 0.6
                elide: Text.ElideRight; Layout.fillWidth: true
            }
        }
        JSlider {
            Layout.fillWidth: true
            Layout.topMargin: 4
            tint: pl.tint
            value: pl.p.duration > 0 ? pl.pos / pl.p.duration : 0
            markA: pl.loopB > pl.loopA && pl.p.duration > 0 ? pl.loopA / pl.p.duration : -1
            markB: pl.loopB > pl.loopA && pl.p.duration > 0 ? pl.loopB / pl.p.duration : -1
            onMarkMoved: (which, frac) => pl.moveMark(which, frac * (pl.p.duration || 0))
            onMarkCleared: { pl.loopA = -1; pl.loopB = -1 }
            onMoved: frac => { const to = frac * (pl.p.duration || 0); JD.media("seek", to); pl.optimistic({ pos: to }) }
        }
        RowLayout {
            Layout.topMargin: -8
            Label2 { text: JD.fmtTime(pl.pos); color: JD.text3; font.pixelSize: 11; font.features: { "tnum": 1 } }
            Item { Layout.fillWidth: true }
            Label2 { text: "−" + JD.fmtTime((pl.p.duration || 0) - pl.pos); color: JD.text3; font.pixelSize: 11; font.features: { "tnum": 1 } }
        }
        RowLayout {
            spacing: 10
            Item { Layout.fillWidth: true }
            // нравится: сердечко весит как пять доигрываний; ещё раз — снять. «Не нравится» — голосом
            ModeButton {
                icon: "love"; on: pl.p.like === 1; tint: pl.tint
                Accessible.name: JD.tr("Нравится")
                onClicked: { const v = pl.p.like === 1 ? 0 : 1; JD.media(v ? "like" : "unlike"); pl.optimistic({ like: v }) }
            }
            ModeButton {
                icon: "media-playlist-shuffle"; on: !!pl.p.shuffle; tint: pl.tint
                onClicked: { JD.media("shuffle", pl.p.shuffle ? "off" : "on"); pl.optimistic({ shuffle: !pl.p.shuffle }) }
            }
            Item { implicitWidth: 6 }
            IconButton { icon: "media-skip-backward"; size: 40; onClicked: JD.media("prev") }
            Pressable {
                implicitWidth: 56; implicitHeight: 56; radius: 28
                color: hovered ? Qt.lighter(pl.tint, 1.15) : pl.tint
                PlayGlyph { anchors.centerIn: parent; paused: !!pl.p.paused; size: 20; tint: "black" }
                onClicked: { JD.media("toggle"); pl.optimistic({ pos: pl.pos, paused: !pl.p.paused }) }
            }
            IconButton { icon: "media-skip-forward"; size: 40; onClicked: JD.media("next") }
            Item { implicitWidth: 6 }
            ModeButton {
                icon: pl.p.repeat === "one" ? "media-repeat-single" : "media-playlist-repeat"
                on: !!pl.p.repeat && pl.p.repeat !== "off"
                tint: pl.tint
                onClicked: {
                    const next = ({ off: "all", all: "one", one: "off" })[pl.p.repeat || "off"]
                    JD.media("repeat", next); pl.optimistic({ repeat: next })
                }
            }
            // звук как в grab: открывает пресеты и ползунки; буква — какой режим сейчас
            ModeButton {
                icon: "audio-speakers-symbolic"; tint: pl.tint
                on: pl.fxOpen || (!!pl.p.sound && pl.p.sound !== "off")
                badge: ({ slowed: "S", bass: "B", fast: "F", off: "" })[pl.p.sound || "off"] ?? (pl.p.sound || "").slice(0, 1).toUpperCase()
                Accessible.name: JD.tr("Звук: ") + (pl.p.sound || "off")
                onClicked: pl.fxOpen = !pl.fxOpen
            }
            // повтор отрезка: включил — на ползунке появились ручки A и B, тяни их
            ModeButton {
                icon: "brackets"; on: pl.loopB > pl.loopA; tint: pl.tint
                onClicked: {
                    if (pl.loopB > pl.loopA) { pl.loopA = -1; pl.loopB = -1; return }
                    const dur = pl.p.duration || 0
                    if (dur < 3) return
                    pl.loopA = Math.min(pl.pos, dur - 2); pl.loopB = Math.min(dur, pl.loopA + Math.max(5, dur * 0.1))
                }
            }
            Item { Layout.fillWidth: true }
        }
        // how loud the music is — mpv's own volume, not the system's
        RowLayout {
            Layout.topMargin: 2
            Layout.leftMargin: 4
            Layout.rightMargin: 4
            spacing: 10
            Icon {
                name: (pl.p.volume || 0) === 0 ? "audio-volume-muted" : "audio-volume-high"
                implicitSize: 15; tint: JD.text3
                TapHandler { onTapped: { const was = pl.p.volume || 0
                                         JD.media("volume", was > 0 ? 0 : (pl.volumeWas || 70))
                                         pl.optimistic({ volume: was > 0 ? 0 : (pl.volumeWas || 70) }); pl.volumeWas = was } }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
            }
            JSlider {
                Layout.fillWidth: true
                live: true
                thickness: 3
                tint: Qt.rgba(pl.tint.r, pl.tint.g, pl.tint.b, 0.75)
                value: (pl.p.volume || 0) / 100
                onMoved: frac => { const v = Math.round(frac * 100); JD.media("volume", v); pl.optimistic({ volume: v }) }
            }
            Label2 {
                text: Math.round(pl.p.volume || 0) + "%"
                color: JD.text3; font.pixelSize: 11; font.features: { "tnum": 1 }
                Layout.minimumWidth: 34; horizontalAlignment: Text.AlignRight
            }
        }
        // звук как в grab: готовые и свои пресеты, ползунки, «сохранить как»
        ColumnLayout {
            visible: pl.fxOpen
            Layout.fillWidth: true
            Layout.leftMargin: 4
            Layout.rightMargin: 4
            spacing: 8
            Flow {
                Layout.fillWidth: true
                spacing: 6
                Repeater {
                    model: pl.p.presets || ["off", "slowed", "bass", "fast"]
                    Chip {
                        required property string modelData
                        label: ({ off: JD.tr("Обычный"), slowed: "Slowed", bass: JD.tr("Бас"), fast: "Sped up" })[modelData] || modelData
                        tint: pl.p.sound === modelData ? Qt.rgba(pl.tint.r, pl.tint.g, pl.tint.b, 0.35) : JD.fill1
                        onClicked: { JD.media("sound", modelData); pl.optimistic({ sound: modelData }) }
                    }
                }
            }
            GridLayout {
                Layout.fillWidth: true
                columns: 4
                columnSpacing: 10
                rowSpacing: 4
                Repeater {
                    model: [
                        { k: "speed", n: JD.tr("Скорость"), from: 0.5, to: 1.5, def: 1 },
                        { k: "reverb", n: JD.tr("Отзвук"), from: 0, to: 1, def: 0 },
                        { k: "bass", n: JD.tr("Бас"), from: 0, to: 15, def: 0 },
                        { k: "louder", n: JD.tr("Громче"), from: 0, to: 10, def: 0 },
                        { k: "lofi", n: "Lo-fi", from: 0, to: 1, def: 0 },
                        { k: "hifi", n: "Hi-fi", from: 0, to: 1, def: 0 },
                        { k: "eq", b: 0, n: "60 Гц", from: -12, to: 12, def: 0 },
                        { k: "eq", b: 1, n: "250 Гц", from: -12, to: 12, def: 0 },
                        { k: "eq", b: 2, n: "1 кГц", from: -12, to: 12, def: 0 },
                        { k: "eq", b: 3, n: "4 кГц", from: -12, to: 12, def: 0 },
                        { k: "eq", b: 4, n: "12 кГц", from: -12, to: 12, def: 0 }
                    ]
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        Layout.columnSpan: 2
                        spacing: 8
                        Label2 { text: modelData.n; color: JD.text3; font.pixelSize: 11; Layout.preferredWidth: 58 }
                        JSlider {
                            Layout.fillWidth: true
                            thickness: 3
                            tint: Qt.rgba(pl.tint.r, pl.tint.g, pl.tint.b, 0.75)
                            from: modelData.from; to: modelData.to
                            value: { const fx = pl.p.fx || {}
                                     return modelData.k === "eq" ? ((fx.eq || [])[modelData.b] ?? 0) : (fx[modelData.k] ?? modelData.def) }
                            Accessible.name: modelData.n
                            onMoved: v => pl.setFx(modelData.k, Math.round(v * 100) / 100, modelData.b)
                        }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 30; radius: 15; color: JD.fill1
                    TextInput {
                        id: fxName
                        anchors { fill: parent; leftMargin: 12; rightMargin: 12 }
                        verticalAlignment: TextInput.AlignVCenter
                        color: JD.text1; font.family: JD.fontFamily; font.pixelSize: 12
                        maximumLength: 24; clip: true
                        Accessible.name: JD.tr("Имя пресета")
                        onAccepted: saveFx.clicked()
                        Label2 { visible: !fxName.text; anchors.verticalCenter: parent.verticalCenter
                                 text: JD.tr("Имя пресета"); color: JD.text3; font.pixelSize: 12 }
                    }
                }
                Chip {
                    id: saveFx
                    label: JD.tr("Сохранить")
                    onClicked: { if (!fxName.text.trim()) return
                                 JD.media("fx_save", fxName.text.trim()); fxName.text = "" }
                }
                Chip {
                    visible: !["off", "slowed", "bass", "fast", "custom"].includes(pl.p.sound || "off")
                    label: JD.tr("Удалить")
                    onClicked: { JD.media("fx_forget", pl.p.sound); JD.media("sound", "off") }
                }
            }
        }
        // queue · folder · stop
        RowLayout {
            spacing: 8
            Rectangle {
                implicitWidth: qRow.implicitWidth + 22; implicitHeight: 30; radius: 15
                color: pl.queueOpen ? JD.fill2 : (qHover.hovered ? JD.fill2 : JD.fill1)
                RowLayout {
                    id: qRow
                    anchors.centerIn: parent
                    spacing: 6
                    Icon { name: "view-media-playlist"; implicitSize: 15 }
                    Label2 {
                        text: pl.upcoming.length > 1 ? JD.tr("Далее: ") + pl.upcoming[1].title + (pl.p.count - pl.p.index - 1 > 1 ? "  +" + (pl.p.count - pl.p.index - 2) : "")
                                                     : JD.tr("Очередь пуста")
                        color: JD.text2; Layout.maximumWidth: 300
                    }
                    Icon { name: pl.queueOpen ? "go-up" : "go-down"; implicitSize: 12; visible: (pl.p.count || 0) > 1 }
                }
                HoverHandler { id: qHover; cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: if ((pl.p.count || 0) > 1) pl.queueOpen = !pl.queueOpen }
            }
            Item { Layout.fillWidth: true }
            IconButton { icon: "media-playback-stop"; size: 30; onClicked: { JD.media("stop"); JD.playerOpen = false } }
        }
        // the queue: tap a song to play it
        ListView {
            id: qList
            visible: pl.queueOpen
            Layout.fillWidth: true
            implicitHeight: Math.min(6, count) * 44
            clip: true
            spacing: 2
            model: pl.queueOpen ? (pl.p.queue || []) : []
            boundsBehavior: Flickable.StopAtBounds
            onVisibleChanged: if (visible) positionViewAtIndex(Math.max(0, (pl.p.queue || []).findIndex(q => q.i === pl.p.index)), ListView.Beginning)
            delegate: Rectangle {
                required property var modelData
                readonly property bool current: modelData.i === pl.p.index
                width: qList.width
                height: 42
                radius: 10
                color: current ? Qt.rgba(pl.tint.r, pl.tint.g, pl.tint.b, 0.16) : (rowHover.hovered ? JD.fill1 : "transparent")
                opacity: modelData.i < pl.p.index ? 0.45 : 1
                RowLayout {
                    anchors { fill: parent; leftMargin: 8; rightMargin: 12 }
                    spacing: 10
                    Art { size: 30; tint: pl.tint; src: modelData.thumb || "" }
                    ColumnLayout {
                        spacing: 0
                        Layout.fillWidth: true
                        Label1 { text: modelData.title; font.weight: current ? Font.DemiBold : Font.Normal; color: current ? pl.tint : JD.text1; Layout.fillWidth: true }
                        Label2 { text: modelData.artist || ""; visible: !!modelData.artist; font.pixelSize: 11; Layout.fillWidth: true }
                    }
                    EqBars { visible: current; tint: pl.tint; playing: !pl.p.paused }
                }
                HoverHandler { id: rowHover; cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: JD.media("jump", modelData.i) }
            }
        }
        }
    }
}
