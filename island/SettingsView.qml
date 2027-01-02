// JustDay Settings — lives inside the Dynamic Island (sidebar + animated pages), opened from the island menu,
// by clicking a tile, or `qs -p <repo>/island ipc call island settings`.
// Reads everything with `justday settings-data`, writes with `justday config set` and friends.
import QtQuick
import Qt.labs.folderlistmodel
import QtQuick.Layouts
import QtQuick.Controls.Basic
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import Quickshell.Services.SystemTray

Item {
    id: win

    // Полоса прокрутки, которая не вылезает из скруглённого угла. Обычная доходит до самого края
    // и рисует свою подложку во всю высоту — на окне со скруглёнными углами это выглядит так,
    // будто у угла отломили кусок и вставили прямую черту.
    component ThinBar: ScrollBar {
        id: bar
        policy: ScrollBar.AsNeeded
        topPadding: 14
        bottomPadding: 14
        rightPadding: 6
        implicitWidth: 12
        background: null
        contentItem: Rectangle {
            implicitWidth: 4
            radius: 2
            color: Qt.rgba(1, 1, 1, bar.pressed ? 0.34 : 0.16)
            Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
        }
    }
    // Шестнадцать пунктов боковой полосы и пять подписей при 640 не влезали: низ и шапка резались краем.
    implicitWidth: 1000
    implicitHeight: Math.max(640, Math.min(780, (Screen.height || 900) - 140))

    // ───────────── palette ─────────────
    readonly property color bg: "transparent"   // the island itself is the background
    readonly property color side: Qt.rgba(1, 1, 1, 0.035)
    readonly property color card: "#1c1c1e"
    readonly property color field: "#2c2c2e"
    readonly property color line: Qt.rgba(1, 1, 1, 0.08)
    readonly property color t1: "#f5f5f7"
    readonly property color t2: Qt.rgba(235 / 255, 235 / 255, 245 / 255, 0.6)
    readonly property color t3: Qt.rgba(235 / 255, 235 / 255, 245 / 255, 0.3)
    readonly property color blue: JD.accentBlue
    readonly property string font: JD.fontFamily
    readonly property string icons: Quickshell.shellDir + "/icons/"

    // ───────────── data ─────────────
    property var d: ({})
    property bool loading: true
    property string page: JD.settingsPage
    Connections { target: JD; function onSettingsPageChanged() { win.page = JD.settingsPage } }
    property bool restartNeeded: false
    property string toast: ""

    // Поиск по настройкам (9 нояб.: «нужно добавить поиск», а стекло он так и не нашёл). Индекс
    // собирается из этого же файла: каждая строка с подписью JD.tr("…") — настройка своей страницы.
    // Отдельный список устарел бы при первой новой настройке; файл не устаревает.
    property string query: ""
    property string seek: ""          // подпись строки, к которой прокрутить после перехода
    readonly property var pageKeys: ({ generalPage: "general", characterPage: "character", appearancePage: "appearance",
        panelTopPage: "panel-top", panelDockPage: "panel-dock", panelTrayPage: "panel-tray", dockPage: "dock",
        widgetsPage: "widgets", notificationsPage: "notifications", voicePage: "voice", mediaPage: "media",
        buttonsPage: "buttons", modelPage: "model", mailPage: "mail", peoplePage: "people", cyclePage: "cycle",
        memoryPage: "memory", privacyPage: "privacy", diagnosticsPage: "diagnostics", aboutPage: "about" })
    readonly property var pageNames: ({ general: "Общие", character: "Характер", appearance: "Панели › Остров и анимации",
        "panel-top": "Панели › Верхняя панель", "panel-dock": "Панели › Док", "panel-tray": "Панели › Трей", dock: "Панели",
        app: "Панели › Док › Приложение", widgets: "Виджеты", notifications: "Уведомления", voice: "Голос и звук", media: "Музыка и видео",
        buttons: "Кнопки", model: "Модель", mail: "Почта и календарь", people: "Люди", cycle: "Цикл ассистента",
        memory: "Память", privacy: "Приватность", diagnostics: "Диагностика", about: "О программе" })
    FileView { id: selfSrc; path: Quickshell.shellDir + "/SettingsView.qml"; blockLoading: true; watchChanges: false }
    readonly property var searchIndex: {
        const parts = String(selfSrc.text()).split(/\n    Component \{\n        id: (\w+)\n/)
        const out = [], seen = {}
        const re = /title:\s*JD\.tr\("((?:[^"\\]|\\.)*)"\)(?:[;\s]*subtitle:\s*JD\.tr\("((?:[^"\\]|\\.)*)"\))?/g
        for (let i = 1; i + 1 < parts.length; i += 2) {
            const page = pageKeys[parts[i]]
            if (!page) continue
            let m
            while ((m = re.exec(parts[i + 1])) !== null) {
                if (seen[page + m[1]]) continue
                seen[page + m[1]] = true
                out.push({ page, title: m[1], subtitle: m[2] || "" })
            }
        }
        return out
    }
    // Все слова запроса должны найтись — в подписи, пояснении или названии страницы, на любом языке.
    readonly property var found: {
        const words = query.toLowerCase().split(/\s+/).filter(w => w)
        if (!words.length) return []
        return searchIndex.filter(e => {
            const hay = [e.title, e.subtitle, pageNames[e.page] || "", JD.tr(e.title), JD.tr(e.subtitle)].join(" ").toLowerCase()
            return words.every(w => hay.indexOf(w) >= 0)
        }).sort((a, b) => (b.title.toLowerCase().indexOf(words[0]) >= 0) - (a.title.toLowerCase().indexOf(words[0]) >= 0)).slice(0, 40)
    }
    function openFound(e) {
        query = ""
        seek = e.title
        if (page === e.page) Qt.callLater(reveal)
        else page = e.page
    }
    // Докрутить до найденной строки и коротко подсветить её: иначе на длинной странице («Голос и звук»)
    // переход ничего не давал — нужное всё равно приходилось искать глазами.
    function reveal() {
        const root = pageLoader.item, want = seek
        seek = ""
        if (!root || !want) return
        const t = JD.tr(want)
        const hunt = it => {
            if (it.title === t && it.visible && it.height > 0) return it
            for (const c of it.children) { const r = hunt(c); if (r) return r }
            return null
        }
        const hit = hunt(root)
        if (!hit) return
        const at = hit.mapToItem(pageLoader, 0, 0)
        scroller.contentY = Math.max(0, Math.min(scroller.contentHeight - scroller.height, pageLoader.y + at.y - 90))
        flash.x = 32 + at.x; flash.y = pageLoader.y + at.y
        flash.width = hit.width; flash.height = hit.height
        flashAnim.restart()
    }

    readonly property bool onWin: Qt.platform.os === "windows"
    // Без Claude Code мозг на Windows — бесплатные модели (freellm), и половина страниц про подписку ни о чём.
    readonly property bool noClaude: onWin && !(d.about && d.about.claude)
    function get(path) {
        return path.split(".").reduce((o, k) => (o === undefined || o === null) ? undefined : o[k], d.config)
    }
    // Список полосы дока с включённой/выключенной частью: новая часть встаёт после ближайшей предыдущей по
    // обычному порядку, а черты, оставшиеся рядом или с краю, убираются.
    function dockLayoutWith(part, on) {
        const order = ["launcher", "pinned", "running", "trash", "cat", "clock"]
        let l = (get("dock.layout") || []).filter(x => x !== part)
        if (on) {
            let at = 0
            for (let i = order.indexOf(part) - 1; i >= 0; i--) {
                const j = l.indexOf(order[i])
                if (j >= 0) { at = j + 1; break }
            }
            l.splice(at, 0, part)
        }
        return l.filter((x, i) => x !== "sep" || (i > 0 && i < l.length - 1 && l[i - 1] !== "sep"))
    }
    // Двигает значок лотка и записывает порядок целиком: иначе новые значки перемешались бы с выбранными.
    function moveTray(index, step) {
        const names = SystemTray.items.values.filter(i => !!i && JD.trayShows(i))
            .map((i, n) => ({ k: JD.trayNames(i)[0], n, r: JD.trayRank(i) })).sort((a, b) => a.r - b.r || a.n - b.n).map(x => x.k)
        const to = index + step
        if (to < 0 || to >= names.length) return
        names.splice(to, 0, names.splice(index, 1)[0])
        set("tray.order", names)
    }
    function set(path, value) {
        const parts = path.split(".")
        let o = d.config
        for (let i = 0; i < parts.length - 1; i++) o = o[parts[i]]
        o[parts[parts.length - 1]] = value
        d = Object.assign({}, d)  // notify bindings
        JD.setConfig(path, value)
        if (/^(brain|stt|wakeword|local_llm)\./.test(path)) restartNeeded = true
    }
    function notify(text) { toast = text; toastTimer.restart() }

    // Что отдать тому, кто запустил команду: разобранный JSON, если команда его напечатала (даже с ненулевым
    // кодом — так отвечают `calendar setup` и подобные: {"ok": false, "error": …}); иначе — отказ с текстом из
    // stderr; иначе сырой текст. Раньше ответ отдавался, как только закрывался stdout, и процесс уничтожался,
    // не дождавшись кода выхода, — причина отказа из stderr терялась, и окно говорило «ответ не похож на
    // настройки» вместо настоящей беды.
    function runResult(code, out, err) {
        const text = String(out || "")
        try {
            const v = JSON.parse(text)
            if (v !== null && typeof v === "object") return v
        } catch (e) {}
        if (code !== 0) return { __failed: true, code: code, why: String(err || "").slice(0, 200) }
        return text
    }
    Component {
        id: procComponent
        Process {
            id: p
            property var callback: null
            property int code: -1
            property bool exited: false
            property bool outDone: false
            property bool errDone: false
            property bool settled: false
            running: true
            // Отвечаем, когда есть всё: код выхода и оба потока дочитаны.
            function settle() {
                if (!(exited && outDone && errDone) || settled) return
                settled = true
                win.inFlight--
                if (callback) callback(win.runResult(code, pout.text, perr.text))
                p.destroy()
            }
            stdout: StdioCollector { id: pout; onStreamFinished: { p.outDone = true; p.settle() } }
            stderr: StdioCollector { id: perr; onStreamFinished: { p.errDone = true; p.settle() } }
            onExited: (c) => { p.code = c; p.exited = true; p.settle() }
            // Не запустилась (нет программы, кончились дескрипторы) — Quickshell шлёт только running=false, без
            // exited и без конца потоков: ответ не приходил, объект с каналами не уничтожался. 20 дек. так
            // набралось 712 зависших запусков за секунду, остров упёрся в «Too many open files» и встал.
            onRunningChanged: if (!running) failCheck.start()
            property Timer failCheck: Timer {
                interval: 500
                onTriggered: if (!p.exited) { p.code = -1; p.exited = p.outDone = p.errDone = true; p.settle() }
            }
        }
    }
    // Сколько команд ещё не ответили. 20 дек. что-то за секунду запустило 712 штук и съело все дескрипторы —
    // причину не нашли, поэтому предел: лавина упирается в него и пишет в журнал, откуда шла, а остров живёт.
    property int inFlight: 0
    function run(args, callback, env) {
        if (inFlight >= 30) { console.warn("settings: слишком много команд сразу, пропускаю", JSON.stringify(args.slice(0, 3))); return }
        inFlight++
        procComponent.createObject(win, { command: ["justday"].concat(args), callback: callback || null, environment: env || {} })
    }
    property string loadError: ""
    function reload() {
        loadError = ""
        loading = true
        waitTooLong.restart()
        run(["settings-data"], v => {
            waitTooLong.stop()
            if (v && typeof v === "object" && !v.__failed && v.config) { d = v; loading = false; loadError = ""; return }  // опоздавший ответ тоже ответ: надпись об ошибке лежала поверх настроек
            // Ответ пришёл, но не тот: команда не нашлась, упала или вернула не настройки.
            loadError = v && v.why ? String(v.why)
                      : v && v.__failed ? JD.tr("команда вернула ошибку ") + v.code
                      : JD.tr("ответ не похож на настройки")
        })
    }
    // Не ответили вовремя — это уже не «думает», а «не отвечает». На Windows холодный старт программы дольше.
    Timer {
        id: waitTooLong
        interval: Qt.platform.os === "windows" ? 25000 : 6000
        onTriggered: if (win.loading && !win.loadError) win.loadError = JD.tr("не отвечает")
    }
    Component.onCompleted: reload()
    Timer { id: toastTimer; interval: 2600; onTriggered: win.toast = "" }
    Item {
        id: trayQuitter
        visible: false
        property var target: null
        property var queue: []
        property bool rooted: false
        property int seen: 0
        property int emptyTries: 0
        property var current: null
        QsMenuOpener { id: trayQuitOpener; menu: trayQuitter.current }
        function looksQuit(text) {
            const s = String(text || "").trim().toLowerCase()
            if (!s) return false
            if (s.indexOf("quit") === 0 || s.indexOf("exit") === 0) return true
            if (s.indexOf("выйти") === 0 || s.indexOf("выход") === 0 || s.indexOf("завершить") === 0) return true
            if (s === "close" || s === "закрыть") return true
            return false
        }
        function start(item) {
            target = item
            queue = []
            rooted = false
            seen = 0
            emptyTries = 0
            if (!item || !item.menu) {
                win.notify(JD.tr("У этого значка нет меню — закрыть нечем"))
                current = null
                return
            }
            current = item.menu
            pause.restart()
        }
        function fire(entry) {
            if (entry.sendTriggered) entry.sendTriggered()
            else entry.triggered()
            const name = (target && (target.title || target.id)) || ""
            win.notify(JD.tr("Закрываю ") + name)
            current = null
            queue = []
        }
        function fail() {
            win.notify(JD.tr("В меню нет пункта выхода"))
            current = null
            queue = []
        }
        function scan() {
            const raw = (!current || !trayQuitOpener.children) ? [] : trayQuitOpener.children.values
            if (!raw.length) {
                if (emptyTries < 4) { emptyTries++; pause.restart(); return }
                nextMenu()
                return
            }
            for (let i = 0; i < raw.length; i++) {
                const e = raw[i]
                if (!e || e.isSeparator || e.hasChildren || e.enabled === false) continue
                if (looksQuit(e.text)) { fire(e); return }
            }
            if (!rooted) {
                for (let i = 0; i < raw.length; i++) {
                    const e = raw[i]
                    if (e && e.hasChildren && e.enabled !== false) queue.push(e)
                }
                rooted = true
            }
            nextMenu()
        }
        function nextMenu() {
            if (!queue.length || seen >= 16) { fail(); return }
            current = queue.shift()
            seen++
            emptyTries = 0
            pause.restart()
        }
        Timer { id: pause; interval: 220; onTriggered: trayQuitter.scan() }
    }

    // ───────────── layout ─────────────
    RowLayout {
        anchors.fill: parent
        spacing: 0

        // sidebar
        Rectangle {
            Layout.fillHeight: true
            Layout.preferredWidth: 244
            color: win.side
            // Скругление карточки, а не квадратный угол, торчащий за ней (Р2-29). Радиус — как у карточки.
            topLeftRadius: 30
            bottomLeftRadius: 30
            // Шестнадцать пунктов и пять подписей выше окна 640: без прокрутки нижний («Приватность», «О
            // программе») резался краем. Нижний отступ равен радиусу карточки, иначе последний садится на угол.
            Flickable {
                id: sideScroll
                anchors.fill: parent
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                contentHeight: sideCol.implicitHeight + 18 + 30
                ScrollBar.vertical: ThinBar {}
            // Р3-28: подсветка выбранного раздела — одна пилюля, которая едет к нажатому пункту, а не
            // гаснет на старом и зажигается на новом. Так глаз видит, откуда и куда перешли.
            Rectangle {
                id: sidePill
                property Item at: null
                visible: !!at
                x: sideCol.x + (at ? at.x : 0)
                y: sideCol.y + (at ? at.y : 0)
                width: at ? at.width : 0
                height: at ? at.height : 0
                radius: 8
                color: Qt.rgba(1, 1, 1, 0.1)
                Behavior on y { enabled: JD.animOn; NumberAnimation { duration: JD.durBase; easing.type: JD.easeOut } }
            }
            ColumnLayout {
                id: sideCol
                x: 12
                y: 18
                width: parent.width - 24
                height: Math.max(implicitHeight, sideScroll.height - 18 - 30)
                spacing: 2
                RowLayout {
                    Layout.leftMargin: 8
                    Layout.bottomMargin: 14
                    spacing: 10
                    Rectangle {
                        implicitWidth: 34; implicitHeight: 34; radius: 10
                        color: JD.accentBlue
                        Glyph { anchors.centerIn: parent; name: "sparkles"; size: 18 }
                    }
                    ColumnLayout {
                        spacing: 0
                        Text { text: "JustDay"; color: win.t1; font.family: win.font; font.pixelSize: 16; font.weight: Font.Bold }
                        Text { text: JD.assistantName + " · " + (win.d.about ? win.d.about.version : ""); color: win.t2; font.family: win.font; font.pixelSize: 11 }
                    }
                }
                TextField {
                    id: searchField
                    Layout.fillWidth: true
                    Layout.bottomMargin: 8
                    implicitHeight: 32
                    text: win.query
                    onTextEdited: win.query = text
                    placeholderText: JD.tr("Поиск")
                    color: win.t1
                    placeholderTextColor: win.t3
                    selectionColor: win.blue
                    font.family: win.font
                    font.pixelSize: 13
                    leftPadding: 30
                    background: Rectangle {
                        radius: 8
                        color: win.field
                        border.width: searchField.activeFocus ? 2 : 0
                        border.color: win.blue
                        Glyph { anchors.left: parent.left; anchors.leftMargin: 9; anchors.verticalCenter: parent.verticalCenter; name: "search"; size: 14 }
                    }
                    Keys.onEscapePressed: win.query = ""
                    onAccepted: if (win.found.length) win.openFound(win.found[0])
                }
                Repeater {
                    model: [
                        // Шестнадцать строк подряд читаются как список дел, а не как настройки.
                        // Пять подписей разбивают их на то, что человек ищет: кто он, как выглядит,
                        // как звучит, с чем связан и что под капотом.
                        { group: JD.tr("Основное") },
                        { id: "general", title: JD.tr("Общие"), icon: "settings", tint: "#8e8e93" },
                        { id: "character", title: JD.tr("Характер"), icon: "user-round", tint: "#ff9f0a" },
                        { id: "model", title: JD.tr("Модель"), icon: "cpu", tint: "#bf5af2" },
                        { group: JD.tr("Вид") },
                        { id: "dock", title: JD.tr("Панели"), icon: "layout-grid", tint: "#5e5ce6" },
                        { id: "notifications", title: JD.tr("Уведомления и виджеты"), icon: "bell", tint: "#32ade6" },
                        { group: JD.tr("Звук") },
                        { id: "voice", title: JD.tr("Голос и звук"), icon: "audio-lines", tint: "#ff375f" },
                        { id: "media", title: JD.tr("Музыка и видео"), icon: "music", tint: "#fc3c44" },
                        { group: JD.tr("Связь") },
                        { id: "mail", title: JD.tr("Почта и календарь"), icon: "mail", tint: "#ff453a" },
                        { id: "people", title: JD.tr("Люди"), icon: "users", tint: "#30d158" },
                        { group: JD.tr("Система") },
                        { id: "buttons", title: JD.tr("Кнопки"), icon: "keyboard", tint: "#0a84ff" },
                        { id: "memory", title: JD.tr("Память"), icon: "brain", tint: "#64d2ff" },
                        { id: "cycle", title: JD.tr("Цикл ассистента"), icon: "refresh-cw", tint: "#30d158" },
                        { id: "privacy", title: JD.tr("Приватность"), icon: "shield", tint: "#ff9f0a" },
                        { id: "about", title: JD.tr("О программе"), icon: "info", tint: "#5e5ce6" }
                    ]
                    Rectangle {
                        required property var modelData
                        readonly property bool caption: !!modelData.group
                        Layout.fillWidth: true
                        Layout.topMargin: caption ? 10 : 0
                        implicitHeight: caption ? 20 : 34
                        radius: caption ? 0 : 8
                        readonly property bool selected: modelData.id === "dock"
                            ? (win.page === "dock" || win.page === "appearance" || String(win.page).indexOf("panel-") === 0)
                            : win.page === modelData.id
                        onSelectedChanged: if (selected) sidePill.at = this
                        Component.onCompleted: if (selected) sidePill.at = this
                        color: caption || selected ? "transparent"
                             : (navHover.hovered ? Qt.rgba(1, 1, 1, 0.05) : "transparent")
                        Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durBase; easing.type: JD.easeOut } }
                        Text {
                            visible: parent.caption
                            anchors { left: parent.left; leftMargin: 10; verticalCenter: parent.verticalCenter }
                            text: modelData.group || ""
                            color: win.t2; font.family: win.font; font.pixelSize: 10
                            font.weight: Font.DemiBold; font.capitalization: Font.AllUppercase
                            font.letterSpacing: 0.6
                        }
                        RowLayout {
                            visible: !parent.caption
                            anchors.fill: parent
                            anchors.leftMargin: 8
                            spacing: 10
                            Rectangle {
                                implicitWidth: 24; implicitHeight: 24; radius: 7
                                color: modelData.tint || "transparent"
                                Glyph { anchors.centerIn: parent; name: modelData.icon || ""; size: 14 }
                            }
                            Text { text: modelData.title || ""; color: win.t1; font.family: win.font; font.pixelSize: 13; Layout.fillWidth: true }
                        }
                        HoverHandler { id: navHover; enabled: !parent.caption; cursorShape: Qt.PointingHandCursor }
                        TapHandler { enabled: !parent.caption; onTapped: win.page = modelData.id }
                    }
                }
                Item { Layout.fillHeight: true }
                Btn {
                    visible: win.restartNeeded
                    Layout.fillWidth: true
                    text: JD.tr("Перезапустить JustDay")
                    primary: true
                    onClicked: { win.run(["restart"]); win.restartNeeded = false; win.notify(JD.tr("Перезапускаю… новый разговор начнётся с нуля")) }
                }
                Text {
                    visible: win.restartNeeded
                    Layout.fillWidth: true
                    text: JD.tr("Часть изменений применится после перезапуска")
                    wrapMode: Text.Wrap
                    color: win.t2; font.family: win.font; font.pixelSize: 11
                    horizontalAlignment: Text.AlignHCenter
                }
                // Насовсем, а не спрятать: остров, демон, голос и модель. Второе нажатие — потому что пропадёт и док.
                Btn {
                    id: quitBtn
                    property bool armed: false
                    Layout.fillWidth: true
                    text: armed ? JD.tr("Точно закрыть?") : JD.tr("Закрыть JustDay")
                    danger: armed
                    onClicked: { if (armed) win.run(["quit"]); armed = !armed }
                    Timer { interval: 4000; running: quitBtn.armed; onTriggered: quitBtn.armed = false }
                }
            }
            }
            // Список выше окна и листается, а жёсткий край резал шапку «JustDay» и нижние пункты пополам
            // (его красные пометки 13 окт). Ужимать строки нельзя — он же жаловался, что всё «прижатое».
            // Поэтому край затухает, как у страниц справа: видно, что дальше есть ещё, и ничего не режется.
            Rectangle {
                anchors { top: parent.top; left: parent.left; right: parent.right }
                height: 40
                topLeftRadius: 30
                visible: sideScroll.contentY > 2
                gradient: Gradient {
                    GradientStop { position: 0.0; color: Qt.tint(JD.ink, win.side) }
                    GradientStop { position: 1.0; color: "transparent" }
                }
            }
            Rectangle {
                anchors { bottom: parent.bottom; left: parent.left; right: parent.right }
                height: 48
                bottomLeftRadius: 30
                visible: sideScroll.contentY < sideScroll.contentHeight - sideScroll.height - 2
                gradient: Gradient {
                    GradientStop { position: 0.0; color: "transparent" }
                    GradientStop { position: 1.0; color: Qt.tint(JD.ink, win.side) }
                }
            }
        }

        // pages
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            Rectangle {  // content scrolls under the corner buttons: fade it out at the top
                z: 9
                anchors { top: parent.top; left: parent.left; right: parent.right }
                height: 64
                topRightRadius: 30
                gradient: Gradient {
                    GradientStop { position: 0.0; color: JD.ink }
                    GradientStop { position: 0.55; color: Qt.rgba(0, 0, 0, 0.85) }
                    GradientStop { position: 1.0; color: "transparent" }
                }
                visible: scroller.contentY > 4
            }
            RowLayout {
                z: 10
                anchors { top: parent.top; right: parent.right; topMargin: 18; rightMargin: 20 }
                spacing: 10
                // 30 px было мелко («какого хуя кнопки сверху такие маленькие»): попадать мышью неудобно.
                RoundIcon { side: 36; glyph: "house"; onClicked: { JD.settingsOpen = false; JD.expanded = true } }
                RoundIcon { side: 36; glyph: "x"; onClicked: JD.closeAll() }
            }

            Text {
                anchors.centerIn: parent
                visible: win.loading && !win.loadError
                text: JD.tr("Загружаю настройки…")
                color: win.t2; font.family: win.font; font.pixelSize: 14
            }

            // Не загрузилось — сказать, что именно, и дать нажать ещё раз. Пустое окно с
            // «загружаю» навсегда — это не ожидание, это тупик.
            Column {
                anchors.centerIn: parent
                visible: !!win.loadError
                spacing: 10
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: JD.tr("Настройки не открылись")
                    color: win.t1; font.family: win.font; font.pixelSize: 15; font.weight: Font.DemiBold
                }
                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: Math.min(460, win.width - 120)
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.Wrap
                    text: "justday settings-data: " + win.loadError
                    color: win.t2; font.family: win.font; font.pixelSize: 12
                }
                Btn {
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: JD.tr("Попробовать снова")
                    primary: true
                    onClicked: win.reload()
                }
            }

            // Найденное: строка — подпись, пояснение и где она лежит. Нажатие ведёт на страницу и к строке.
            Flickable {
                id: foundList
                z: 8
                anchors.fill: parent
                visible: !win.loading && win.query.trim() !== ""
                contentHeight: foundCol.implicitHeight + 90
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ThinBar {}
                ColumnLayout {
                    id: foundCol
                    x: 32; y: 26
                    width: Math.min(700, foundList.width - 64)
                    spacing: 6
                    PageTitle { title: JD.tr("Поиск"); subtitle: win.found.length ? "" : JD.tr("Ничего не нашлось. Попробуйте другое слово") }
                    Group {
                        visible: win.found.length > 0
                        Repeater {
                            model: win.found
                            NavRow {
                                required property var modelData
                                dest: modelData.page
                                title: JD.tr(modelData.title)
                                subtitle: JD.tr(win.pageNames[modelData.page] || "") + (modelData.subtitle ? " · " + JD.tr(modelData.subtitle) : "")
                                TapHandler { onTapped: win.openFound(modelData) }
                            }
                        }
                    }
                }
            }

            Flickable {
                id: scroller
                anchors.fill: parent
                visible: !win.loading && win.query.trim() === ""
                contentHeight: pageLoader.implicitHeight + 60
                bottomMargin: 30   // не меньше радиуса карточки: последний пункт не садится на скруглённый угол
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ThinBar {}

                // Колёсико настройки не листало — тянуть приходилось мышью за страницу. Событие
                // колеса до Flickable не доходило, поэтому берём его сами и двигаем содержимое,
                // с упором в края: дальше края листать некуда, и пружинить здесь незачем.
                WheelHandler {
                    acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                    onWheel: function (ev) {
                        const step = ev.pixelDelta.y !== 0 ? ev.pixelDelta.y : ev.angleDelta.y / 120 * 90
                        const far = Math.max(0, scroller.contentHeight - scroller.height)
                        scroller.contentY = Math.max(0, Math.min(far, scroller.contentY - step))
                    }
                }

                Loader {
                    id: pageLoader
                    x: 32
                    y: 26
                    width: Math.min(700, scroller.width - 64)
                    active: !win.loading
                    // «Виджеты» и «Уведомления» — об одном и том же крае экрана, а «Диагностика» без
                    // «О программе» это полстраницы. Старые имена оставлены: по ним сюда ведут
                    // ссылки с островка и из подсказок.
                    sourceComponent: ({ general: generalPage, character: characterPage, appearance: appearancePage,
                                        dock: dockPage, "panel-top": panelTopPage, "panel-dock": panelDockPage, "panel-tray": panelTrayPage,
                                        app: appPage, widgets: notifyPage, notifications: notifyPage,
                                        voice: voicePage, media: mediaPage, buttons: buttonsPage, model: modelPage,
                                        mail: mailPage, people: peoplePage, memory: memoryPage, cycle: cyclePage, privacy: privacyPage,
                                        diagnostics: systemPage, about: systemPage })[win.page]
                    onLoaded: {
                        scroller.contentY = 0
                        if (win.seek) Qt.callLater(win.reveal)
                        // Сплошная полоса уже везёт карточку вниз. Сдвиг страницы слева — второй проезд.
                        if (JD.islandStyle === "bar") {
                            pageIn.stop()
                            pageLoader.x = 32
                            pageLoader.opacity = 1
                        } else {
                            pageIn.restart()
                        }
                    }
                    ParallelAnimation {
                        id: pageIn
                        NumberAnimation { target: pageLoader; property: "opacity"; from: 0; to: 1; duration: JD.dur(180); easing.type: Easing.OutCubic }
                        NumberAnimation { target: pageLoader; property: "x"; from: 56; to: 32; duration: JD.dur(220); easing.type: Easing.OutCubic }
                    }
                }
                Rectangle {
                    id: flash
                    radius: 12
                    color: "transparent"
                    border.width: 2
                    border.color: win.blue
                    opacity: 0
                    SequentialAnimation {
                        id: flashAnim
                        NumberAnimation { target: flash; property: "opacity"; to: 1; duration: 150 }
                        PauseAnimation { duration: 900 }
                        NumberAnimation { target: flash; property: "opacity"; to: 0; duration: 500 }
                    }
                }
            }

            // toast
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.bottom: parent.bottom
                anchors.bottomMargin: win.toast ? 22 : 6
                visible: opacity > 0.01
                opacity: win.toast ? 1 : 0
                Behavior on anchors.bottomMargin { enabled: JD.animOn; NumberAnimation { duration: JD.durBase; easing.type: JD.easeOut } }
                Behavior on opacity { enabled: JD.animOn; NumberAnimation { duration: JD.durBase; easing.type: JD.easeOut } }
                implicitWidth: toastText.implicitWidth + 36
                implicitHeight: 38
                radius: 19
                color: "#3a3a3c"
                border.color: win.line
                Text { id: toastText; anchors.centerIn: parent; text: win.toast; color: win.t1; font.family: win.font; font.pixelSize: 13 }
            }
        }
    }

    // ═════════════════════ controls ═════════════════════
    component Glyph: Image {
        property string name: ""
        property real size: 16
        source: name ? win.icons + name + ".svg" : ""
        sourceSize: Qt.size(size * 2, size * 2)
        Layout.preferredWidth: size
        Layout.preferredHeight: size
        width: size
        height: size
        smooth: true
    }

    component BackBar: Item {
        Layout.fillWidth: true
        Layout.bottomMargin: 6
        implicitHeight: 28
        RowLayout {
            anchors.left: parent.left
            spacing: 4
            Glyph { name: "arrow-left"; size: 16 }
            Text { text: JD.tr("Панели"); color: win.blue; font.family: win.font; font.pixelSize: 14; font.weight: Font.DemiBold }
        }
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        TapHandler { onTapped: win.page = "dock" }
    }

    component NavRow: Item {
        id: navRow
        property string title: ""
        property string subtitle: ""
        property string dest: ""
        Layout.fillWidth: true
        implicitHeight: Math.max(46, navTexts.implicitHeight + 20)
        Rectangle {
            visible: navRow.y > 0
            anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 16 }
            height: 1
            color: win.line
        }
        Item {
            id: navChevron
            anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
            width: 16
            height: 16
            Glyph { anchors.centerIn: parent; name: "chevron-right"; size: 16 }
        }
        ColumnLayout {
            id: navTexts
            anchors { left: parent.left; leftMargin: 16; verticalCenter: parent.verticalCenter; right: navChevron.left; rightMargin: 12 }
            spacing: 2
            Text { text: navRow.title; color: win.t1; font.family: win.font; font.pixelSize: 13; Layout.fillWidth: true; elide: Text.ElideRight }
            Text { visible: navRow.subtitle !== ""; text: navRow.subtitle; color: win.t2; font.family: win.font; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
        }
        HoverHandler { cursorShape: Qt.PointingHandCursor }
        TapHandler { onTapped: win.page = navRow.dest }
    }

    component PageTitle: ColumnLayout {
        property string title: ""
        property string subtitle: ""
        Layout.fillWidth: true
        Layout.bottomMargin: 8
        spacing: 4
        Text { text: title; color: win.t1; font.family: win.font; font.pixelSize: 24; font.weight: Font.Bold }
        Text { visible: !!subtitle; text: subtitle; color: win.t2; font.family: win.font; font.pixelSize: 13; wrapMode: Text.Wrap; Layout.fillWidth: true }
    }

    component GroupTitle: Text {
        Layout.topMargin: 14
        Layout.leftMargin: 4
        color: win.t2
        font.family: win.font
        font.pixelSize: 12
        font.weight: Font.DemiBold
    }

    component CardForm: Rectangle {
        // Одна форма для всех карточек настроек (Р2-29). clip режет прямоугольником, а не по
        // скруглению: годится, пока строки сами ничего не заливают. Появится заливка строки при
        // наведении — её углы вылезут за радиус, тогда маскировать слоем (layer + MultiEffect).
        default property alias content: rows.data
        Layout.fillWidth: true
        implicitHeight: rows.implicitHeight
        color: win.card
        radius: 12
        clip: true
        ColumnLayout {
            id: rows
            anchors.left: parent.left
            anchors.right: parent.right
            spacing: 0
        }
    }

    component Group: CardForm {
    }

    component Row: Item {
        id: row
        property string title: ""
        property string subtitle: ""
        // Тонкая подстройка (пружины, черты, отступы): «в настройках слишком много ненужного». Прячется,
        // пока включено «Только главное» в Общих; строку, у которой свой visible, так не пометить.
        property bool fine: false
        visible: !fine || win.get("ui.settings_simple") === false
        default property alias control: slot.data
        Layout.fillWidth: true
        // Управление шире, чем оставляет место тексту, — уходит под текст. Иначе подпись сжималась до
        // одной буквы в ширину и шла столбиком на всю высоту страницы (шаги цикла: восемь кнопок справа).
        readonly property bool stacked: width > 0 && slot.width > width - 16 - 16 - 12 - 200
        // Строка 28 px (Р2-29) выглядела сжатой и прижатой: опять просторно, как у системных настроек.
        implicitHeight: stacked ? texts.implicitHeight + slot.height + 26
                                : Math.max(42, texts.implicitHeight + 18, slot.height + 14)
        Rectangle {  // separator above every row but the first
            visible: row.y > 0
            anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 16 }
            height: 1
            color: win.line
        }
        ColumnLayout {
            id: texts
            x: 16
            y: row.stacked ? 9 : Math.round((row.height - implicitHeight) / 2)
            width: row.stacked ? row.width - 32 : slot.x - 16 - 16
            spacing: 0
            Text { text: row.title; color: win.t1; font.family: win.font; font.pixelSize: 13; Layout.fillWidth: true; elide: Text.ElideRight }
            Text { visible: !!row.subtitle; text: row.subtitle; color: win.t2; font.family: win.font; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
        }
        Item {
            id: slot
            x: row.stacked ? 16 : row.width - 12 - width
            y: row.stacked ? texts.y + texts.implicitHeight + 8 : Math.round((row.height - height) / 2)
            width: childrenRect.width
            height: childrenRect.height
        }
    }

    component RoundIcon: Pressable {
        id: ri
        property string glyph: ""
        property real side: 30
        width: side; height: side; radius: side / 2
        color: hovered ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(1, 1, 1, 0.08)
        Glyph { anchors.centerIn: parent; name: ri.glyph; size: Math.round(ri.side / 2) }
    }

    component Toggle: Pressable {
        id: tg
        property bool checked: false
        signal toggled(bool value)
        implicitWidth: 44
        implicitHeight: 26
        width: implicitWidth
        height: implicitHeight
        radius: 13
        sound: ""
        color: checked ? "#30d158" : "#48484a"
        Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
        Rectangle {
            width: 22; height: 22; radius: 11
            y: 2
            x: tg.checked ? 20 : 2
            color: "white"
            Behavior on x { enabled: JD.animOn; NumberAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
        }
        onClicked: { JD.sfx(tg.checked ? "toggle_off" : "toggle_on"); tg.toggled(!tg.checked) }
    }

    component Btn: Pressable {
        id: b
        property string text: ""
        property bool primary: false
        property bool danger: false
        property bool busy: false
        property string glyph: ""
        pressEnabled: enabled && !busy
        implicitWidth: Math.max(80, btnRow.implicitWidth + 26)
        implicitHeight: 30
        width: implicitWidth
        height: implicitHeight
        radius: 8
        opacity: enabled ? 1 : 0.45
        color: primary ? (hovered ? "#409cff" : win.blue) : danger ? (hovered ? "#5a2a2a" : "#4a2323") : (hovered ? "#4a4a4c" : win.field)
        RowLayout {
            id: btnRow
            anchors.centerIn: parent
            spacing: 6
            BusyIndicator { visible: b.busy; running: b.busy; implicitWidth: 16; implicitHeight: 16 }
            Glyph { visible: !!b.glyph && !b.busy; name: b.glyph; size: 14 }
            Text { text: b.text; color: b.danger ? "#ff6961" : win.t1; font.family: win.font; font.pixelSize: 13; font.weight: Font.Medium }
        }
        onClicked: b.clicked()
    }

    // Маленькая квадратная кнопка со значком: Btn шире восьмидесяти точек, три стрелки в строку не влезали.
    component MiniBtn: Pressable {
        id: mb
        property string glyph: ""
        property string label: ""
        implicitWidth: 28; implicitHeight: 28
        width: 28; height: 28
        radius: 7
        opacity: enabled ? 1 : 0.35
        color: hovered ? "#4a4a4c" : win.field
        Accessible.name: label
        Glyph { anchors.centerIn: parent; name: mb.glyph; size: 14 }
    }

    component Field: TextField {
        id: f
        property string key: ""   // config path: saved on Enter / focus loss
        property var initial: key ? win.get(key) : ""
        implicitWidth: 260
        width: implicitWidth
        // Любая другая настройка перечитывает весь конфиг; простая привязка стирала недописанное.
        property bool dirty: false
        onTextEdited: dirty = true
        Binding on text { when: !f.dirty; restoreMode: Binding.RestoreNone
                          value: Array.isArray(f.initial) ? f.initial.join(", ") : (f.initial === undefined ? "" : String(f.initial)) }
        color: win.t1
        placeholderTextColor: win.t3
        selectionColor: win.blue
        font.family: win.font
        font.pixelSize: 13
        leftPadding: 10
        background: Rectangle { radius: 7; color: win.field; border.width: f.activeFocus ? 2 : 0; border.color: win.blue }
        function commit() {
            if (!key) return
            const old = win.get(key)
            const value = Array.isArray(old) ? text.split(",").map(s => s.trim()).filter(s => s) : text
            if (JSON.stringify(value) !== JSON.stringify(old)) { win.set(key, value); win.notify(JD.tr("Сохранено")) }
            dirty = false
        }
        onAccepted: commit()
        onActiveFocusChanged: if (!activeFocus) commit()
    }

    // Ключ сервиса: поле и «Сохранить». В связку ключей, мимо конфига и командной строки.
    component SecretField: RowLayout {
        id: sf
        property string secret: ""
        property bool has: false
        property bool restarts: false
        spacing: 8
        Field { id: sfText; echoMode: TextInput.Password; placeholderText: sf.has ? "••••••••" : JD.tr("вставьте ключ"); implicitWidth: 220 }
        Btn {
            text: JD.tr("Сохранить")
            primary: true
            enabled: !!sfText.text
            onClicked: win.run(["secret", "set", sf.secret, "--stdin"],
                               () => { sfText.text = ""; win.notify(JD.tr("Ключ сохранён")); if (sf.restarts) win.restartNeeded = true; win.reload() },
                               { JUSTDAY_SECRET: sfText.text })
        }
    }

    component Choice: ComboBox {
        id: cb
        property string key: ""
        property var options: []   // [{value, label}]
        implicitWidth: 260
        width: implicitWidth
        model: options
        textRole: "label"
        valueRole: "value"
        currentIndex: Math.max(0, options.findIndex(o => o.value === win.get(key)))
        onActivated: i => { if (key) { win.set(key, options[i].value); win.notify(JD.tr("Сохранено")) } }
        font.family: win.font
        font.pixelSize: 13
        contentItem: Text {
            leftPadding: 10
            rightPadding: 28
            text: cb.displayText
            color: win.t1
            font: cb.font
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
        }
        indicator: Glyph { name: "chevron-down"; size: 14; x: cb.width - width - 10; y: (cb.height - height) / 2; opacity: 0.7 }
        background: Rectangle { implicitHeight: 30; radius: 7; color: win.field }
        popup: Popup {
            y: cb.height + 4
            width: cb.width
            implicitHeight: Math.min(contentItem.implicitHeight + 8, 320)
            padding: 4
            contentItem: ListView {
                clip: true
                implicitHeight: contentHeight
                model: cb.popup.visible ? cb.delegateModel : null
                currentIndex: cb.highlightedIndex
            }
            background: Rectangle { radius: 10; color: "#2c2c2e"; border.color: win.line }
        }
        delegate: ItemDelegate {
            required property var modelData
            required property int index
            width: cb.width - 8
            contentItem: Text { text: modelData.label; color: win.t1; font.family: win.font; font.pixelSize: 13; elide: Text.ElideRight }
            background: Rectangle { radius: 6; color: highlighted ? win.blue : "transparent" }
            highlighted: cb.highlightedIndex === index
        }
    }

    component SSlider: RowLayout {
        id: ss
        property string key: ""
        property real from: 0
        property real to: 1
        property real step: 0.1
        property string unit: ""
        property int decimals: 1
        property real fallback: NaN
        spacing: 10
        JSlider {
            id: sl
            implicitWidth: 200
            from: ss.from; to: ss.to; stepSize: ss.step
            value: {
                const raw = win.get(ss.key)
                const n = Number(raw)
                if (raw === undefined || raw === null || raw === "" || !isFinite(n))
                    return isFinite(ss.fallback) ? ss.fallback : 0
                return n
            }
            thickness: 4
            knob: true
            tint: win.blue
            rail: "#48484a"
            onMoved: v => { win.set(ss.key, Number(v.toFixed(ss.decimals))); win.notify(JD.tr("Сохранено")) }
        }
        Text { text: sl.shown.toFixed(ss.decimals) + ss.unit; color: win.t2; font.family: win.font; font.pixelSize: 12; Layout.minimumWidth: 52 }
    }

    component Segmented: Rectangle {
        id: seg
        property var options: []    // [{value, label}]
        property var current
        // Много вариантов в одну строку вылезали за карточку и резались слева; длинные ряды переносятся.
        property real maxWidth: 520
        signal picked(var value)
        readonly property real natural: segFlow.contentW
        implicitWidth: Math.min(natural, maxWidth) + 4
        implicitHeight: segFlow.height + 4
        width: implicitWidth
        height: implicitHeight
        radius: 8
        color: win.field
        Flow {
            id: segFlow
            x: 2; y: 2
            width: seg.width - 4
            spacing: 2
            property real contentW: { let w = 0; for (let i = 0; i < children.length; i++) w += children[i].implicitWidth + 2; return w }
            Repeater {
                model: seg.options
                Rectangle {
                    required property var modelData
                    implicitWidth: segText.implicitWidth + 24
                    width: implicitWidth
                    height: 28
                    radius: 6
                    color: seg.current === modelData.value ? "#636366" : "transparent"
                    Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                    Text { id: segText; anchors.centerIn: parent; text: modelData.label; color: win.t1; font.family: win.font; font.pixelSize: 13 }
                    TapHandler { onTapped: seg.picked(modelData.value) }
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                }
            }
        }
    }

    component Note: Text {
        Layout.fillWidth: true
        Layout.leftMargin: 4
        Layout.topMargin: 4
        wrapMode: Text.Wrap
        color: win.t2
        font.family: win.font
        font.pixelSize: 12
        textFormat: Text.StyledText
        linkColor: "#409cff"
        onLinkActivated: link => JD.openExternal(link)
    }

    // a step-by-step guide that folds open; steps may contain links
    component Guide: Rectangle {
        id: gd
        property string title: ""
        property var steps: []
        property bool open: false
        Layout.fillWidth: true
        Layout.topMargin: 4
        implicitHeight: gcol.implicitHeight + 20
        radius: 12
        color: win.card
        ColumnLayout {
            id: gcol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10; leftMargin: 14; rightMargin: 14 }
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Glyph { name: "info"; size: 16 }
                Text { text: gd.title; color: win.t1; font.family: win.font; font.pixelSize: 13; font.weight: Font.DemiBold; Layout.fillWidth: true }
                Glyph { name: gd.open ? "chevron-up" : "chevron-down"; size: 16 }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
                TapHandler { onTapped: gd.open = !gd.open }
            }
            Repeater {
                model: gd.open ? gd.steps : []
                RowLayout {
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    spacing: 10
                    Rectangle {
                        Layout.alignment: Qt.AlignTop
                        implicitWidth: 20; implicitHeight: 20; radius: 10
                        color: Qt.rgba(10 / 255, 132 / 255, 1, 0.22)
                        Text { anchors.centerIn: parent; text: index + 1; color: "#409cff"; font.family: win.font; font.pixelSize: 11; font.weight: Font.Bold }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: modelData
                        wrapMode: Text.Wrap
                        color: win.t1
                        font.family: win.font
                        font.pixelSize: 12
                        lineHeight: 1.15
                        textFormat: Text.StyledText
                        linkColor: "#409cff"
                        onLinkActivated: link => JD.openExternal(link)
                        HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
                    }
                }
            }
        }
    }

    // ═════════════════════ pages ═════════════════════
    Component {
        id: generalPage
        ColumnLayout {
            spacing: 6
            PageTitle { title: JD.tr("Общие"); subtitle: JD.tr("Как с ним говорить, язык и запуск") }
            Group {
                Row {
                    title: JD.tr("Только главное")
                    subtitle: JD.tr("Оставляет самое нужное, тонкая подстройка прячется")
                    Toggle { checked: win.get("ui.settings_simple") !== false; onToggled: v => win.set("ui.settings_simple", v) }
                }
                Row {
                    title: JD.tr("Знакомство")
                    subtitle: JD.tr("Коротко: где что нажимать и какие клавиши")
                    Btn { text: JD.tr("Показать"); onClicked: JD.openTools("tour") }
                }
            }
            GroupTitle { text: JD.tr("КАК ОБЩАТЬСЯ") }
            Group {
                Row {
                    title: JD.tr("Просьбы")
                    subtitle: win.get("audio.microphone") === false
                        ? JD.tr("Только с клавиатуры: ") + ((win.d.hotkeys && win.d.hotkeys.type) || (win.onWin ? "Alt+Space" : "Meta+K")) + JD.tr(" открывает поле ввода. Микрофон не используется, распознавание речи не загружается")
                        : JD.tr("Голосом и текстом. Текст: ") + ((win.d.hotkeys && win.d.hotkeys.type) || (win.onWin ? "Alt+Space" : "Meta+K")) + JD.tr(" или клик по острову")
                    Segmented {
                        options: [{ value: true, label: JD.tr("Голос и текст") }, { value: false, label: JD.tr("Только текст") }]
                        current: win.get("audio.microphone") !== false
                        onPicked: v => { win.set("audio.microphone", v); win.notify(v ? JD.tr("Микрофон включён") : JD.tr("Только текст — микрофон выключен")) }
                    }
                }
                Row {
                    title: JD.tr("Отвечать голосом")
                    subtitle: win.get("tts.muted") === true || win.get("tts.engine") === "none"
                        ? JD.tr("Ответы только текстом на острове. Голосом: «говори»")
                        : JD.tr("Ответы звучат и показываются на острове. Замолчать: «молчи»")
                    Toggle {
                        checked: win.get("tts.muted") !== true && win.get("tts.engine") !== "none"
                        onToggled: v => {
                            win.set("tts.muted", !v)
                            if (v && win.get("tts.engine") === "none") win.set("tts.engine", win.get("tts.previous_engine") || "silero")
                        }
                    }
                }
                Row {
                    visible: !win.onWin
                    title: JD.tr("Спрашивать перед выключением")
                    subtitle: JD.tr("Этот компьютер — ещё и сервер: телефон им управляет и будит его. KDE покажет причину в окне выхода")
                    Toggle {
                        checked: win.d.guard && win.d.guard.on === true
                        onToggled: v => win.run(["guard", v ? "on" : "off"], () => win.reload())
                    }
                }
                Row {
                    visible: !!(win.d.filin && win.d.filin.available)
                    title: JD.tr("Филин")
                    subtitle: win.d.filin && win.d.filin.on
                        ? JD.tr("Не спит: первое касание запрёт экран и снимет лицо. Голосом: «я дома»")
                        : JD.tr("Уходите, оставив экран включённым? Первое касание через 15 с запрёт экран и снимет лицо. Голосом: «посторожи»")
                    Toggle {
                        checked: win.d.filin && win.d.filin.on === true
                        onToggled: v => win.run(["filin", v ? "on" : "off"], () => win.reload())
                    }
                }
                Row {
                    title: JD.tr("Молчать во время игры")
                    subtitle: JD.tr("Пока запущена игра, ответы приходят текстом: видеокарта достаётся игре")
                    Toggle {
                        checked: win.get("tts.mute_in_games") !== false
                        onToggled: v => win.set("tts.mute_in_games", v)
                    }
                }
            }
            GroupTitle { text: "LANGUAGE · ЯЗЫК" }
            Group {
                Row {
                    title: "Язык / Language"
                    subtitle: JD.tr("Ассистент, голос, остров и распознавание речи. Нужен перезапуск ассистента")
                    Segmented {
                        options: [{ value: "ru", label: "Русский" }, { value: "en", label: "English" }]
                        current: win.get("user.language") || "ru"
                        onPicked: v => {
                            win.set("user.language", v)
                            win.set("stt.language", v)
                            if (v === "en" && win.get("user.address_as") === "сэр") win.set("user.address_as", "sir")
                            if (v === "ru" && win.get("user.address_as") === "sir") win.set("user.address_as", "сэр")
                            win.restartNeeded = true
                        }
                    }
                }
            }
            GroupTitle { text: JD.tr("СИСТЕМА") }
            Group {
                Row {
                    title: JD.tr("Запускать вместе с системой")
                    Toggle { checked: win.d.autostart ? win.d.autostart.enabled : false
                             onToggled: v => { win.run(["autostart", v ? "on" : "off"], r => { win.d.autostart = r; win.d = Object.assign({}, win.d) }); win.notify(v ? JD.tr("Автозапуск включён") : JD.tr("Автозапуск выключен")) } }
                }
                Row {
                    title: JD.tr("Напоминать перезагрузиться")
                    subtitle: JD.tr("Машина без перезагрузки копит обновления и утёкшую память. 0 — не напоминать")
                    SSlider { key: "ui.reboot_reminder_days"; from: 0; to: 30; step: 1; decimals: 0; unit: JD.tr(" дней") }
                }
                Row {
                    title: JD.tr("Язык распознавания")
                    Choice { key: "stt.language"; options: [{ value: "ru", label: JD.tr("Русский") }, { value: "en", label: "English" }, { value: "", label: JD.tr("Автоопределение") }] }
                }
            }
        }
    }

    Component {
        id: characterPage
        ColumnLayout {
            id: cp
            spacing: 6
            readonly property string current: win.get("persona.character") || "jarvis"
            // Выбор целиком у демона (persona.pick): там же и `justday persona`, и характеры из папки
            // со своим обращением, матом, цветом островка и маскотом — два списка правил разошлись бы.
            function pick(v) {
                JD.send({ cmd: "persona_pick", id: v })
                win.notify(JD.tr("Характер сменится через пару секунд"))
            }
            Component.onCompleted: JD.send({ cmd: "characters" })
            PageTitle { title: JD.tr("Характер"); subtitle: JD.tr("Каким будет ассистент: как говорит, как к вам обращается, как его зовут") }
            GroupTitle { text: JD.tr("ОБРАЗ") }
            GridLayout {
                Layout.fillWidth: true
                columns: 2
                rowSpacing: 10
                columnSpacing: 10
                Repeater {
                    model: [
                        { id: "jarvis", title: JD.tr("Дворецкий"), text: JD.tr("На «вы», вежливо, с сухим британским юмором — как Джарвис"), icon: "sparkles" },
                        { id: "friend", title: JD.tr("Друг"), text: JD.tr("На «ты», по-свойски: подколет, поспорит, может и выругаться"), icon: "message-circle" },
                        { id: "calm", title: JD.tr("Спокойный"), text: JD.tr("Без образа: тепло, нейтрально и по делу"), icon: "user-round" }
                    ].concat((JD.characters || []).filter(c => !["jarvis", "friend", "calm"].includes(c.id)))
                     .concat([{ id: "custom", title: JD.tr("Свой"), text: JD.tr("Опишите характер своими словами"), icon: "wand-sparkles" }])
                    Rectangle {
                        required property var modelData
                        readonly property bool chosen: cp.current === modelData.id
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        implicitHeight: 76
                        radius: 12
                        color: chosen ? Qt.rgba(10 / 255, 132 / 255, 1, 0.16) : (presetHover.hovered ? "#262628" : win.card)
                        border.width: chosen ? 2 : 0
                        border.color: win.blue
                        Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                        RowLayout {
                            anchors { fill: parent; leftMargin: 14; rightMargin: 14 }
                            spacing: 12
                            Rectangle {
                                implicitWidth: 36; implicitHeight: 36; radius: 18
                                color: parent.parent.chosen ? win.blue : win.field
                                Image { anchors.centerIn: parent; source: Quickshell.shellDir + "/icons/" + modelData.icon + ".svg"; sourceSize: Qt.size(36, 36); width: 18; height: 18 }
                            }
                            ColumnLayout {
                                spacing: 2
                                Layout.fillWidth: true
                                Text { text: modelData.title; color: win.t1; font.family: win.font; font.pixelSize: 14; font.weight: Font.DemiBold }
                                Text { text: modelData.text; color: win.t2; font.family: win.font; font.pixelSize: 12; wrapMode: Text.Wrap; Layout.fillWidth: true }
                            }
                        }
                        HoverHandler { id: presetHover; cursorShape: Qt.PointingHandCursor }
                        TapHandler { onTapped: if (!parent.chosen) cp.pick(modelData.id) }
                    }
                }
            }
            Group {
                visible: cp.current === "custom"
                Item {
                    Layout.fillWidth: true
                    implicitHeight: 128
                    Rectangle {
                        anchors { fill: parent; margins: 12 }
                        radius: 7
                        color: win.field
                        TextArea {
                            id: customText
                            anchors.fill: parent
                            wrapMode: TextArea.Wrap
                            text: win.get("persona.custom") || ""
                            color: win.t1
                            placeholderText: JD.tr("Например: ты мой старый друг из универа, немного ворчливый, говоришь коротко, любишь чёрный юмор и называешь меня по имени")
                            placeholderTextColor: win.t3
                            font.family: win.font
                            font.pixelSize: 13
                            background: null
                        }
                    }
                }
                Row {
                    title: ""
                    Btn { text: JD.tr("Сохранить"); primary: true
                          onClicked: { win.set("persona.custom", customText.text.trim()); win.notify(JD.tr("Сохранено — характер сменится через пару секунд")) } }
                }
            }
            GroupTitle { text: JD.tr("КАК ГОВОРИТ") }
            Group {
                Row {
                    title: JD.tr("Мат")
                    subtitle: JD.tr("Может выругаться — к месту, как друг в живом разговоре")
                    Toggle { checked: !!win.get("persona.swearing"); onToggled: v => win.set("persona.swearing", v) }
                }
                Row {
                    visible: !!win.get("persona.swearing")
                    title: JD.tr("Сколько мата")
                    subtitle: JD.tr("От «редко и очень к месту» до «как сапожник». Это не злость: на вас он не ругается")
                    SSlider { key: "persona.swearing_level"; from: 0; to: 100; step: 5; decimals: 0; unit: "%" }
                }
                Row {
                    title: JD.tr("Живая речь")
                    subtitle: JD.tr("Паузы, «ну», «э-э», оговорки на ходу: «а, да, точно… как я мог забыть»")
                    Toggle { checked: !!win.get("persona.live_speech"); onToggled: v => win.set("persona.live_speech", v) }
                }
                Row {
                    // Присмотр за системой (initiative.py): без модели, лимит подписки не тратится.
                    title: JD.tr("Инициатива")
                    subtitle: [JD.tr("Не смотрит за компьютером"), JD.tr("Смотрит за компьютером раз в три часа"),
                               JD.tr("Смотрит за компьютером раз в час"), JD.tr("Смотрит за компьютером раз в 20 минут")][Math.max(0, Math.min(3, Number(win.get("initiative.level")) || 0))]
                              + JD.tr(": диск, мусор, обновления, драйвер, службы. Найдёт — спросит")
                    SSlider { key: "initiative.level"; from: 0; to: 3; step: 1; decimals: 0 }
                }
            }
            GroupTitle { text: JD.tr("ИМЯ") }
            Group {
                Row { title: JD.tr("Имя ассистента"); subtitle: JD.tr("Показывается на острове"); Field { key: "user.assistant_name" } }
                Row { title: JD.tr("Другие имена"); subtitle: JD.tr("Через запятую, на все он откликается"); Field { key: "user.assistant_aliases" } }
                Row { title: JD.tr("Как обращаться к вам"); subtitle: JD.tr("«сэр», «брат», ваше имя — или пусто"); Field { key: "user.address_as"; placeholderText: JD.tr("не обращаться") } }
                Row { title: JD.tr("Ваше имя"); subtitle: JD.tr("Для подписи в письмах"); Field { key: "user.name"; placeholderText: JD.tr("Имя") } }
            }
            Note {
                text: JD.tr("Меняется на ходу: разговор продолжается, но уже в новом характере. Правила при этом одни для всех: он так же делает, а не объясняет, отвечает коротко и спрашивает перед опасными действиями.")
            }
        }
    }

    Component {
        id: appearancePage
        ColumnLayout {
            spacing: 6
            BackBar {}
            PageTitle { title: JD.tr("Остров и анимации"); subtitle: JD.tr("Как выглядит и двигается островок") }
            Group {
                Row {
                    title: JD.tr("Анимации")
                    subtitle: win.get("island.animations") === "off" ? JD.tr("Мгновенные переходы") : win.get("island.animations") === "smooth" ? JD.tr("Плавно, без отскока") : JD.tr("Пружинные, с лёгким отскоком")
                    Segmented {
                        options: [{ value: "spring", label: JD.tr("Пружинные") }, { value: "smooth", label: JD.tr("Плавные") }, { value: "off", label: JD.tr("Выкл") }]
                        current: win.get("island.animations")
                        onPicked: v => win.set("island.animations", v)
                    }
                }
                Row {
                    title: JD.tr("Тема")
                    subtitle: JD.tr("Оттенок меню, дока и лотка и свой основной цвет. Новогодняя — со снегом в меню")
                    Flow {
                        spacing: 6
                        Layout.maximumWidth: 360
                        Repeater {
                            model: [{ v: "", l: "Обычная", a: "blue" }, { v: "moss", l: "Мох", a: "moss" }, { v: "cocoa", l: "Какао", a: "cocoa" },
                                    { v: "concrete", l: "Бетон", a: "concrete" }, { v: "ice", l: "Лёд", a: "ice" },
                                    { v: "lavender", l: "Лаванда", a: "lavender" }, { v: "winter", l: "Новый год", a: "winter" }]
                            Pressable {
                                id: themeChip
                                required property var modelData
                                readonly property bool on: (win.get("island.theme") || "") === modelData.v
                                implicitWidth: themeLabel.implicitWidth + 34
                                implicitHeight: 28
                                radius: 14
                                color: on ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(1, 1, 1, 0.06)
                                border.width: on ? 1.5 : 0
                                border.color: JD.accents[modelData.a]
                                Rectangle {
                                    x: 9
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 12; height: 12; radius: 6
                                    color: JD.accents[themeChip.modelData.a]
                                }
                                Text {
                                    id: themeLabel
                                    x: 26
                                    anchors.verticalCenter: parent.verticalCenter
                                    font.family: JD.fontFamily
                                    font.pixelSize: 12
                                    color: win.t1
                                    text: JD.tr(themeChip.modelData.l)
                                }
                                // Тема приносит свой основной цвет; выбрать другой можно строкой ниже.
                                onClicked: { win.set("island.theme", modelData.v); win.set("island.accent", modelData.a) }
                            }
                        }
                    }
                }
                Row {
                    title: JD.tr("Основной цвет")
                    subtitle: JD.tr("Кнопки, ползунки, выделение — везде, где был синий")
                    RowLayout {
                        spacing: 10
                        Repeater {
                            model: ["blue", "indigo", "purple", "pink", "graphite"]
                            Pressable {
                                required property string modelData
                                readonly property bool on: (win.get("island.accent") || "blue") === modelData
                                implicitWidth: 22; implicitHeight: 22; radius: 11
                                color: JD.accents[modelData]
                                border.width: on ? 2 : 0
                                border.color: win.t1
                                onClicked: win.set("island.accent", modelData)
                            }
                        }
                    }
                }
                Row {
                    title: JD.tr("Править островок")
                    subtitle: JD.tr("Двигать виджеты перетаскиванием, убирать и добавлять. То же — удержание на островке")
                    Btn { text: JD.tr("Править"); onClicked: { JD.closeAll(); JD.editMode = true } }
                }
                Row {
                    title: JD.tr("Свой цвет")
                    subtitle: JD.tr("Шесть цифр после #, например #0060df. Пусто — цвет из списка выше")
                    Field { key: "island.accent_custom"; placeholderText: "#0060df"; implicitWidth: 120 }
                }
                Row {
                    title: JD.tr("Шрифт")
                    subtitle: JD.tr("Название шрифта, который есть в системе. Пусто — Inter")
                    Field { key: "island.font"; placeholderText: "Inter"; implicitWidth: 180 }
                }
                Row {
                    title: JD.tr("Где висит остров")
                    subtitle: JD.tr("Пилюля горизонтальная, поэтому «слева» и «справа» — это край по горизонтали")
                    Choice {
                        key: "island.position"
                        options: [{ value: "top-left", label: JD.tr("Сверху слева") }, { value: "top-center", label: JD.tr("Сверху по центру") },
                                 { value: "top-right", label: JD.tr("Сверху справа") }, { value: "bottom-left", label: JD.tr("Снизу слева") },
                                 { value: "bottom-center", label: JD.tr("Снизу по центру") }, { value: "bottom-right", label: JD.tr("Снизу справа") }]
                    }
                }
                Row {
                    title: JD.tr("Вид полосы")
                    subtitle: JD.tr("Капсула плавает под краем, полоса занимает строку экрана, вырез прижат к краю")
                    Choice {
                        key: "island.style"
                        options: [{ value: "island", label: JD.tr("Островок") },
                                 { value: "bar", label: JD.tr("Сплошная полоса") },
                                 { value: "notch", label: JD.tr("Вырез") }]
                    }
                }
                Row {
                    title: JD.tr("Музыка важнее работы")
                    subtitle: JD.tr("Пока играет музыка, работа не забирает островок себе: обложка остаётся, а о работе говорит строка рядом")
                    Toggle { checked: win.get("island.work_quiet") !== false; onToggled: v => win.set("island.work_quiet", v) }
                }
                Row {
                    title: JD.tr("Маскот")
                    subtitle: win.onWin ? JD.tr("Живое существо слева в полосе") : JD.tr("Живое существо слева в полосе. Свои скины кладутся в ~/.local/share/justday/mascots")
                    Choice {
                        key: "island.mascot"
                        options: [{ value: "", label: JD.tr("Свой, нарисованный кодом") }].concat(
                            (JD.mascots.skins || []).map(s => ({ value: s.id, label: s.name })))
                    }
                }
                Row {
                    title: JD.tr("Размер маскота")
                    subtitle: JD.tr("У нарисованного тела своя плотность: кот с большой головой читается мельче шарика")
                    SSlider { key: "island.mascot_size"; from: 60; to: 260; step: 10; decimals: 0; unit: JD.tr("%") }
                }
                Row {
                    title: JD.tr("Значок состояния")
                    subtitle: win.onWin ? JD.tr("Слушаю, думаю, ищу") : JD.tr("Слушаю, думаю, ищу. Свой — файл QML в ~/.config/justday/orbs/")
                    Segmented {
                        options: [{ value: "dots", label: JD.tr("Точки") }, { value: "mascot", label: JD.tr("Маскот") }, { value: "ring", label: JD.tr("Шарик Джарвиса") }]
                                 .concat(Array.from({ length: ownOrbs.count }, (_, i) => ({ value: String(ownOrbs.get(i, "fileBaseName")), label: String(ownOrbs.get(i, "fileBaseName")) })))
                        current: JD.orbStyle
                        onPicked: v => win.set("island.orb_style", v)
                    }
                    FolderListModel {
                        id: ownOrbs
                        folder: JD.orbDir
                        nameFilters: ["*.qml"]
                        showDirs: false
                    }
                }
                Row { title: JD.tr("Звуки интерфейса"); subtitle: JD.tr("Тихие, из одной гаммы; в играх молчат"); Toggle { checked: win.get("island.ui_sounds") !== false; onToggled: v => win.set("island.ui_sounds", v) } }
                Row { title: JD.tr("Появляться при наведении"); subtitle: JD.tr("Подведите курсор к верхнему краю экрана по центру"); Toggle { checked: win.get("island.hover_reveal") !== false; onToggled: v => win.set("island.hover_reveal", v) } }
                Row {
                    title: JD.tr("Размер всего")
                    subtitle: win.onWin ? JD.tr("Остров и меню разом. Вступает в силу после перезапуска острова (кнопка ниже)") : JD.tr("Остров, док, лоток и меню разом. Вступает в силу после перезапуска острова (кнопка ниже или Meta+Ctrl+R)")
                    SSlider { key: "island.ui_scale"; from: 70; to: 170; step: 5; decimals: 0; unit: "%" }
                }
                Row {
                    title: JD.tr("Применить размер")
                    subtitle: JD.tr("Перезапустить остров сейчас")
                    Btn { text: JD.tr("Перезапустить"); onClicked: JD.send({ cmd: "module_restart", id: "ui" }) }
                }
                Row {
                    title: JD.tr("Вызывать взмахом")
                    subtitle: JD.tr("Спрятанный островок раскроется на быстрое движение к краю, а не на медленное наведение. 0 — любым наведением")
                    SSlider { key: "island.reveal_flick"; from: 0; to: 3000; step: 100; decimals: 0; unit: JD.tr(" тчк/с") }
                }
                Row {
                    fine: true
                    title: JD.tr("Отступ сверху")
                    subtitle: JD.tr("Если панель стоит у верхнего края — опустите остров под неё, и панель останется под курсором")
                    SSlider { key: "island.top_margin"; from: 0; to: 120; step: 2; decimals: 0; unit: JD.tr(" точек") }
                }
                Row {
                    title: JD.tr("Где открывается меню приложений")
                    subtitle: win.onWin ? "" : JD.tr("Клавиша Windows; по умолчанию — из того самого значка, на который нажали")
                    Choice {
                        key: "island.menu_position"
                        options: [{ value: "dock", label: win.onWin ? JD.tr("Как обычно") : JD.tr("Из значка в доке") },
                                 { value: "top-left", label: JD.tr("Сверху слева") }, { value: "top-center", label: JD.tr("Сверху по центру") },
                                 { value: "top-right", label: JD.tr("Сверху справа") }, { value: "bottom-left", label: JD.tr("Снизу слева") },
                                 { value: "bottom-center", label: JD.tr("Снизу по центру") }, { value: "bottom-right", label: JD.tr("Снизу справа") }]
                    }
                }
                Row {
                    visible: !win.onWin
                    title: JD.tr("Что открывает «Пуск» и Meta")
                    subtitle: JD.tr("Меню — программы по разделам и кнопки питания. Поиск — быстрая строка. Поиск всегда на Alt+Space")
                    Choice {
                        key: "island.start_style"
                        options: [{ value: "menu", label: JD.tr("Меню") }, { value: "search", label: JD.tr("Поиск") }]
                    }
                }
                Row {
                    title: JD.tr("Вид меню приложений")
                    subtitle: JD.tr("Карточка — компактная, размер тянется за угол. Во весь экран — крупные значки и плитки управления справа")
                    Choice {
                        key: "island.menu_style"
                        options: [{ value: "card", label: JD.tr("Карточка") }, { value: "launchpad", label: JD.tr("Во весь экран") }]
                    }
                }
                Row {
                    title: JD.tr("Монитор")
                    Choice {
                        key: "island.screen"
                        options: [{ value: "", label: JD.tr("Основной (слева сверху)") }].concat(Quickshell.screens.map(s => ({ value: s.name, label: s.name + " · " + s.width + "×" + s.height })))
                    }
                }
            }
            Note { visible: !win.onWin; text: JD.tr("Все изменения применяются сразу. Погода и события — в разделе «Виджеты». Видео на острове тянется за правый нижний уголок, размер запоминается. Плеер и видео не забирают экран: мимо них можно нажимать на панель и окна. Открыть меню клавишей: команда <tt>qs -p ~/JustDay/island ipc call island toggle</tt> в Системных настройках → Комбинации клавиш.") }
        }
    }

    Component {
        id: panelTopPage
        ColumnLayout {
            spacing: 6
            BackBar {}
            PageTitle { title: JD.tr("Верхняя панель"); subtitle: JD.tr("Островок у верхнего края экрана") }
            GroupTitle { text: JD.tr("Верхняя панель") }
            Group {
                Row { title: JD.tr("Поверх всех окон"); subtitle: JD.tr("Полоса остаётся над обычными окнами. Выключите — полноэкранные окна её закрывают"); Toggle { checked: win.get("island.above") !== false; onToggled: v => win.set("island.above", v) } }
                Row { title: JD.tr("Кошка на островке"); subtitle: win.onWin ? JD.tr("Бегущая кошка слева от времени") : JD.tr("Бегущая кошка слева от времени. Не зависит от кошки в доке"); Toggle { checked: win.get("island.cat") === true; onToggled: v => win.set("island.cat", v) } }
                Row {
                    title: JD.tr("Вид полосы")
                    subtitle: JD.tr("Островок — капсула. Сплошная полоса — строка на всю ширину, как меню-бар")
                    Choice {
                        key: "island.style"
                        options: [{ value: "island", label: JD.tr("Островок") },
                                 { value: "bar", label: JD.tr("Сплошная полоса") },
                                 { value: "notch", label: JD.tr("Вырез") }]
                    }
                }
                Row {
                    fine: true
                    title: JD.tr("Отступ сверху")
                    subtitle: JD.tr("На сколько опустить островок от края экрана. Вырез и сплошная полоса остаются прижатыми")
                    SSlider { key: "island.top_margin"; from: 0; to: 64; step: 1; decimals: 0; unit: JD.tr(" точек"); fallback: 8 }
                }
                Row {
                    visible: win.get("island.style") === "bar"
                    title: JD.tr("Высота полосы")
                    subtitle: JD.tr("Насколько высокая строка у верхнего края. Карточка растёт вниз от неё")
                    SSlider { key: "island.bar_height"; from: 28; to: 80; step: 2; decimals: 0; unit: JD.tr(" точек"); fallback: 44 }
                }
                Row {
                    visible: win.get("island.style") === "bar"
                    title: JD.tr("Сеть")
                    subtitle: JD.tr("Значок справа на полосе. Нажатие показывает Wi-Fi и VPN")
                    Toggle { checked: win.get("island.bar_net") !== false; onToggled: v => win.set("island.bar_net", v) }
                }
                Row {
                    visible: win.get("island.style") === "bar"
                    title: JD.tr("Bluetooth")
                    subtitle: JD.tr("Значок справа на полосе")
                    Toggle { checked: win.get("island.bar_bt") !== false; onToggled: v => win.set("island.bar_bt", v) }
                }
                Row {
                    visible: win.get("island.style") === "bar"
                    title: JD.tr("Трей на полосе")
                    subtitle: JD.tr("Значки программ справа. Выключите, если они не нужны")
                    Toggle { checked: win.get("island.bar_tray") !== false; onToggled: v => win.set("island.bar_tray", v) }
                }
                Row {
                    visible: win.get("island.style") === "bar" && win.get("island.bar_tray") !== false
                    title: JD.tr("Размер значков трея")
                    subtitle: JD.tr("Значки программ на правой стороне полосы")
                    SSlider { key: "island.bar_tray_size"; from: 14; to: 32; step: 1; decimals: 0; unit: JD.tr(" точек"); fallback: 22 }
                }
                Row {
                    visible: win.get("island.style") === "bar" && win.get("island.bar_tray") !== false
                    title: JD.tr("Значков трея на полосе")
                    subtitle: JD.tr("Остальные, скрытые и неактивные уходят под стрелку рядом с ними")
                    SSlider { key: "island.bar_tray_max"; from: 2; to: 16; step: 1; decimals: 0; unit: ""; fallback: 8 }
                }
                Row {
                    visible: win.get("island.style") === "bar"
                    title: JD.tr("Язык")
                    subtitle: JD.tr("Две буквы справа на полосе. Нажатие переключает раскладку и не открывает островок")
                    Toggle { checked: win.get("island.bar_lang") !== false; onToggled: v => win.set("island.bar_lang", v) }
                }
                Row {
                    visible: win.get("island.style") === "bar"
                    title: JD.tr("Прятать, пока не нужна")
                    subtitle: JD.tr("Выключено — полоса всегда видна у верхнего края. Включено — уезжает, пока не подвести курсор. Полноэкранное окно прячет её само")
                    Toggle { checked: win.get("island.bar_autohide") === true; onToggled: v => win.set("island.bar_autohide", v) }
                }
            }
        }
    }

    Component {
        id: panelDockPage
        ColumnLayout {
            spacing: 6
            BackBar {}
            PageTitle { title: JD.tr("Док"); subtitle: JD.tr("Полоса программ у края экрана") }
            GroupTitle { text: JD.tr("Док") }
            Group {
                Row { title: JD.tr("Док"); subtitle: JD.tr("Закреплённое, открытое и значок, из которого достаётся меню"); Toggle { checked: win.get("dock.enabled") !== false; onToggled: v => win.set("dock.enabled", v) } }
                Row {
                    title: JD.tr("У какого края")
                    subtitle: win.get("dock.position") === "top" && (JD.island.position || "top-center").startsWith("top")
                              ? JD.tr("Остров стоит у того же края — разведите их, иначе они встанут друг на друга")
                              : ""
                    Choice {
                        key: "dock.position"
                        options: [{ value: "bottom", label: JD.tr("Снизу") }, { value: "top", label: JD.tr("Сверху") }]
                    }
                }
                Row {
                    title: JD.tr("Размер значков")
                    SSlider { key: "dock.icon_size"; from: 28; to: 80; step: 2; decimals: 0; unit: JD.tr(" точек") }
                }
                Row {
                    title: JD.tr("Расстояние между значками")
                    SSlider { key: "dock.spacing"; from: 6; to: 48; step: 1; decimals: 0; unit: JD.tr(" точек") }
                }
                Row {
                    title: JD.tr("Как значок идёт за рукой")
                    subtitle: win.get("dock.drag_style") === "rubber" ? JD.tr("Отстаёт и тянется, как на резинке, пока не оторвётся из дока") : ""
                    Choice {
                        key: "dock.drag_style"
                        options: [{ value: "free", label: JD.tr("Вплотную") }, { value: "rubber", label: JD.tr("На резинке") }]
                    }
                }
                Row { title: JD.tr("Увеличивать под курсором"); subtitle: JD.tr("Ближний значок вырастает, соседи подхватывают волну и расступаются — полоса при этом расширяется. Кошка и часы не увеличиваются: цифру от этого труднее прочитать"); Toggle { checked: win.get("dock.magnify") !== false; onToggled: v => win.set("dock.magnify", v) } }
                Row {
                    fine: true
                    title: JD.tr("Как движется увеличение")
                    subtitle: win.get("dock.animation") === "instant" ? JD.tr("Без пружины: размеры меняются сразу")
                            : win.get("dock.animation") === "smooth" ? JD.tr("Пружина без отскока")
                            : JD.tr("Пружина с небольшим отскоком — как у макоси")
                    Segmented {
                        options: [{ value: "spring", label: JD.tr("Пружиной") }, { value: "smooth", label: JD.tr("Плавно") }, { value: "instant", label: JD.tr("Сразу") }]
                        current: win.get("dock.animation")
                        onPicked: v => win.set("dock.animation", v)
                    }
                }
                Row {
                    fine: true
                    title: JD.tr("Жёсткость пружины")
                    subtitle: JD.tr("Больше — быстрее доезжает до размера")
                    SSlider { key: "dock.spring"; from: 40; to: 500; step: 10; decimals: 0 }
                }
                Row {
                    fine: true
                    title: JD.tr("Затухание")
                    subtitle: JD.tr("Меньше — сильнее отскок. Единица — без отскока вовсе")
                    SSlider { key: "dock.damping"; from: 0.3; to: 1.0; step: 0.05; decimals: 2 }
                }
                Row {
                    title: JD.tr("Насколько вырастает")
                    SSlider { key: "dock.magnify_scale"; from: 0; to: 120; step: 5; decimals: 0; unit: JD.tr("%") }
                }
                Row {
                    fine: true
                    title: JD.tr("Ширина волны")
                    subtitle: JD.tr("Сколько соседей подхватывает увеличение")
                    SSlider { key: "dock.magnify_spread"; from: 80; to: 500; step: 20; decimals: 0; unit: JD.tr("%") }
                }
                Row {
                    title: JD.tr("Имена программ")
                    subtitle: JD.tr("«Всегда» пишет имя под каждым значком и делает полосу выше")
                    Choice {
                        key: "dock.labels"
                        options: [{ value: "hover", label: JD.tr("Под курсором") },
                                 { value: "always", label: JD.tr("Всегда") },
                                 { value: "off", label: JD.tr("Не показывать") }]
                    }
                }
                Row {
                    title: JD.tr("Чем отмечено открытое")
                    Choice {
                        key: "dock.indicator"
                        options: [{ value: "dot", label: JD.tr("Точка") }, { value: "line", label: JD.tr("Чёрточка") },
                                 { value: "bar", label: JD.tr("Полоса") }, { value: "glow", label: JD.tr("Свечение") },
                                 { value: "none", label: JD.tr("Ничем") }]
                    }
                }
                Row { title: JD.tr("Показывать открытые программы"); subtitle: JD.tr("Те, что не закреплены, — за отдельной чертой"); Toggle { checked: win.get("dock.show_running") !== false; onToggled: v => win.set("dock.show_running", v) } }
                Row {
                    fine: true
                    title: JD.tr("Зона вызова у края")
                    subtitle: JD.tr("Насколько высоко от края экрана док слышит курсор")
                    SSlider { key: "dock.reveal_zone"; from: 2; to: 120; step: 2; decimals: 0; unit: JD.tr(" точек") }
                }
                Row {
                    title: JD.tr("Вызывать взмахом")
                    subtitle: JD.tr("Док выедет на быстрое движение к краю, а не на медленное заползание. 0 — звать любым наведением")
                    SSlider { key: "dock.reveal_flick"; from: 0; to: 2500; step: 100; decimals: 0; unit: JD.tr(" тчк/с") }
                }
                Row {
                    title: JD.tr("На каких экранах")
                    subtitle: JD.tr("Главным остаётся тот, где живёт островок: из его значка растёт меню")
                    Choice {
                        key: "dock.screens"
                        options: [{ value: "primary", label: JD.tr("Только на главном") },
                                 { value: "all", label: JD.tr("На каждом") }]
                    }
                }
                Row { title: JD.tr("Прятаться под окнами"); subtitle: JD.tr("Окно, которое наезжает на островок дока, или полный экран — док уезжает; наведение на край возвращает"); Toggle { checked: win.get("dock.hide_on_fullscreen") !== false; onToggled: v => win.set("dock.hide_on_fullscreen", v) } }
                Row { title: JD.tr("Корзина"); Toggle { checked: win.get("dock.show_trash") !== false; onToggled: v => win.set("dock.show_trash", v) } }
                Row {
                    title: JD.tr("Колесо: защёлки под курсором")
                    subtitle: JD.tr("У полосы появляются дискретные положения. Выбор меняется не на середине между значками, а при заходе в соседа — поэтому не дрожит, когда рука на границе")
                    Toggle { checked: win.get("dock.wheel") === true; onToggled: v => win.set("dock.wheel", v) }
                }
                Row {
                    fine: true
                    title: JD.tr("Сила щелчка")
                    subtitle: JD.tr("Насколько заметен толчок при переходе на соседнюю защёлку")
                    SSlider { key: "dock.detent"; from: 0; to: 200; step: 10; decimals: 0; unit: JD.tr("%") }
                }
                Row { title: JD.tr("Порядок значков перетаскиванием"); subtitle: JD.tr("Потянуть закреплённый значок вдоль дока и отпустить на новом месте"); Toggle { checked: win.get("dock.reorder") !== false; onToggled: v => win.set("dock.reorder", v) } }
                Row { title: JD.tr("Окна программы при наведении"); subtitle: JD.tr("Миниатюры и заголовки открытых окон; щелчок по карточке поднимает это окно"); Toggle { checked: win.get("dock.preview") !== false; onToggled: v => win.set("dock.preview", v) } }
                // Состав — переключатели, а не слова через запятую. Порядок и черты в списке сохраняются.
                Repeater {
                    model: [{ k: "launcher", t: JD.tr("Меню приложений") }, { k: "pinned", t: JD.tr("Закреплённые программы") },
                            { k: "running", t: JD.tr("Открытые программы") }, { k: "trash", t: JD.tr("Корзина") },
                            { k: "cat", t: JD.tr("Лоток") }, { k: "clock", t: JD.tr("Часы") }]
                    Row {
                        id: partRow
                        required property var modelData
                        title: modelData.t
                        Toggle {
                            checked: (win.get("dock.layout") || []).indexOf(partRow.modelData.k) >= 0
                            onToggled: v => win.set("dock.layout", win.dockLayoutWith(partRow.modelData.k, v))
                        }
                    }
                }
                Row {
                    fine: true
                    title: JD.tr("Место под черту")
                    subtitle: JD.tr("Ноль — столько же, сколько между значками")
                    SSlider { key: "dock.separator_room"; from: 0; to: 80; step: 2; decimals: 0; unit: JD.tr(" точек") }
                }
                Row {
                    fine: true
                    title: JD.tr("Толщина черты")
                    SSlider { key: "dock.separator_width"; from: 1; to: 6; step: 1; decimals: 0; unit: JD.tr(" точек") }
                }
                Row {
                    fine: true
                    title: JD.tr("Высота черты")
                    SSlider { key: "dock.separator_height"; from: 10; to: 100; step: 5; decimals: 0; unit: JD.tr("%") }
                }
                Row {
                    fine: true
                    title: JD.tr("Заметность черты")
                    SSlider { key: "dock.separator_opacity"; from: 0; to: 60; step: 2; decimals: 0; unit: JD.tr("%") }
                }
                Row {
                    title: JD.tr("Значок меню")
                    subtitle: JD.tr("«Из темы» берёт start-here у набора значков — в макосных темах это яблоко")
                    Choice {
                        key: "dock.launcher"
                        options: [{ value: "apple", label: JD.tr("Из темы значков") }, { value: "grid", label: JD.tr("Сетка точек") }]
                    }
                }
                Row {
                    title: JD.tr("Бегущая кошка")
                    subtitle: JD.tr("Бежит тем быстрее, чем сильнее занят процессор: занятость видно боковым зрением")
                    Toggle { checked: win.get("dock.cat") !== false; onToggled: v => win.set("dock.cat", v) }
                }
                Row {
                    fine: true
                    title: JD.tr("Кошка засыпает ниже")
                    subtitle: JD.tr("Ноль — не спит никогда. Спящий кадр есть только у кадров виджета CatWalk")
                    SSlider { key: "dock.cat_sleep_below"; from: 0; to: 30; step: 1; decimals: 0; unit: JD.tr("%") }
                }
                Row {
                    title: JD.tr("Часы в доке")
                    subtitle: JD.tr("Выключены: время уже есть у верхнего края, и два одинаковых числа — это рябь")
                    Toggle { checked: win.get("dock.clock") === true; onToggled: v => win.set("dock.clock", v) }
                }
                Row { title: JD.tr("Прятать, пока не нужен"); subtitle: JD.tr("Уезжает за край и возвращается, когда подвести курсор"); Toggle { checked: win.get("dock.autohide") === true; onToggled: v => win.set("dock.autohide", v) } }
                Row {
                    visible: Qt.platform.os === "windows"
                    title: JD.tr("Спрятать панель задач Windows")
                    subtitle: JD.tr("Вместо неё — док. Значки у часов Windows тогда не видны; выключите — и панель вернётся")
                    Toggle { checked: win.get("dock.hide_taskbar") === true; onToggled: v => win.set("dock.hide_taskbar", v) }
                }
                Row {
                    title: JD.tr("Отнимать место у окон")
                    subtitle: JD.tr("Магнит exclusive zone: развёрнутые окна останавливаются над доком. Выкл. — окна могут наезжать на полосу, док сам прячется и зовётся с края")
                    Toggle { checked: win.get("dock.reserve") === true; onToggled: v => win.set("dock.reserve", v) }
                }
            }
            GroupTitle { text: JD.tr("Палитра значков") }
            Group {
                Note { text: JD.tr("По умолчанию — как есть (чёткие Steam/Discord). «Авто» в лотке высветляет только почти чёрные (Spotify). «Светлая / Clear» — матовое стекло (цвет сохраняется, не Ч/Б). «Tinted» — цветная заливка. «Моно» — серое.") }
                Row {
                    title: JD.tr("Стиль лотка")
                    subtitle: JD.tr("original · auto · light · clear · tinted · mono")
                    Choice {
                        key: "tray.icon_style"
                        options: [
                            { value: "original", label: JD.tr("Как есть") },
                            { value: "auto", label: JD.tr("Авто (чёрные)") },
                            { value: "light", label: JD.tr("Светлая (glass)") },
                            { value: "clear", label: JD.tr("Clear (glass)") },
                            { value: "tinted", label: JD.tr("Tinted") },
                            { value: "mono", label: JD.tr("Моно") }
                        ]
                    }
                }
                Row {
                    title: JD.tr("Цвет Tinted (лоток)")
                    subtitle: JD.tr("HEX, например #7AC8FF — только для режима Tinted")
                    Field { key: "tray.icon_tint"; implicitWidth: 160 }
                }
                Row {
                    title: JD.tr("Стиль дока")
                    subtitle: JD.tr("Та же палитра поверх значков программ в доке. По умолчанию — как есть")
                    Choice {
                        key: "dock.icon_style"
                        options: [
                            { value: "original", label: JD.tr("Как есть") },
                            { value: "light", label: JD.tr("Светлая (glass)") },
                            { value: "clear", label: JD.tr("Clear (glass)") },
                            { value: "tinted", label: JD.tr("Tinted") },
                            { value: "mono", label: JD.tr("Моно") }
                        ]
                    }
                }
                Row {
                    title: JD.tr("Цвет Tinted (док)")
                    subtitle: JD.tr("HEX для режима Tinted у дока")
                    Field { key: "dock.icon_tint"; implicitWidth: 160 }
                }
            }
        }
    }

    Component {
        id: panelTrayPage
        ColumnLayout {
            spacing: 6
            BackBar {}
            PageTitle { title: JD.tr("Трей"); subtitle: JD.tr("Системный лоток") }
            GroupTitle { text: JD.tr("Трей") }
            Group {
                Row { title: JD.tr("Полоса лотка"); subtitle: JD.tr("Значки, которые программы кладут в системный лоток"); Toggle { checked: win.get("tray.enabled") !== false; onToggled: v => win.set("tray.enabled", v) } }
                Row {
                    title: JD.tr("У какого края")
                    Choice {
                        key: "tray.position"
                        options: [{ value: "left", label: JD.tr("Слева") }, { value: "right", label: JD.tr("Справа") }]
                    }
                }
                Row {
                    title: JD.tr("Где по высоте")
                    Choice {
                        key: "tray.align"
                        options: [{ value: "center", label: JD.tr("По центру") }, { value: "start", label: JD.tr("Сверху") }, { value: "end", label: JD.tr("Снизу") }]
                    }
                }
                Row {
                    title: JD.tr("Порядок значков")
                    subtitle: JD.tr("Стрелки двигают значок выше или ниже в полосе")
                    Column {
                        spacing: 4
                        Repeater {
                            model: SystemTray.items.values.filter(i => !!i && JD.trayShows(i))
                                .map((i, n) => ({ i, n, r: JD.trayRank(i) })).sort((a, b) => a.r - b.r || a.n - b.n)
                            delegate: RowLayout {
                                required property var modelData
                                required property int index
                                spacing: 6
                                Text { text: JD.trayNames(modelData.i)[0] || "?"; color: win.t1; font.family: win.font; font.pixelSize: 13; Layout.preferredWidth: 150; elide: Text.ElideRight }
                                RoundIcon { glyph: "chevron-up"; onClicked: win.moveTray(index, -1) }
                                RoundIcon { glyph: "chevron-down"; onClicked: win.moveTray(index, 1) }
                            }
                        }
                    }
                }
                Row {
                    title: JD.tr("Размер значков")
                    SSlider { key: "tray.icon_size"; from: 16; to: 40; step: 2; decimals: 0; unit: JD.tr(" точек") }
                }
                Row {
                    title: JD.tr("Кнопка лотка в доке")
                    subtitle: JD.tr("Значки чужих программ за одной кнопкой: полоса появляется по нажатию и уходит по второму. Выключено по умолчанию")
                    Toggle { checked: win.get("dock.tray_button") === true; onToggled: v => win.set("dock.tray_button", v) }
                }
                Row {
                    fine: true
                    title: JD.tr("Рамка при наведении")
                    subtitle: JD.tr("Обводит значок, на который навели. Выключите — останутся одни значки, без рамки")
                    Toggle { checked: win.get("tray.hover_frame") !== false; onToggled: v => win.set("tray.hover_frame", v) }
                }
                Row {
                    title: JD.tr("Раскладка клавиатуры")
                    subtitle: JD.tr("Первой ячейкой полосы: две буквы, нажатие переключает")
                    Toggle { checked: win.get("tray.layout") !== false; onToggled: v => win.set("tray.layout", v) }
                }
                Row {
                    title: JD.tr("Копирование файлов")
                    subtitle: JD.tr("Кольцо с процентами, пока файлы копируются или переносятся. Нажатие открывает папку")
                    Toggle { checked: win.get("tray.files") !== false; onToggled: v => win.set("tray.files", v) }
                }
                Row {
                    title: JD.tr("На рабочем столе")
                    subtitle: JD.tr("Выключите, если сеть, Bluetooth и язык уже на сплошной полосе и лоток у края не нужен")
                    Toggle { checked: win.get("tray.on_desktop") !== false; onToggled: v => win.set("tray.on_desktop", v) }
                }
                Row {
                    title: JD.tr("Увеличение под курсором")
                    subtitle: JD.tr("То же, что у дока, только повёрнутое на бок")
                    Toggle { checked: win.get("tray.magnify") !== false; onToggled: v => win.set("tray.magnify", v) }
                }
                Row {
                    title: JD.tr("Насколько вырастает")
                    subtitle: JD.tr("Лоток растёт скромнее дока: значки там чужие и мельче")
                    SSlider { key: "tray.magnify_scale"; from: 0; to: 150; step: 5; decimals: 0; unit: JD.tr("%") }
                }
                Row {
                    fine: true
                    title: JD.tr("Ширина волны")
                    subtitle: JD.tr("Сколько соседей подхватывает увеличение")
                    SSlider { key: "tray.magnify_spread"; from: 80; to: 500; step: 20; decimals: 0; unit: JD.tr("%") }
                }
                Row { title: JD.tr("Прятать, пока не нужен"); subtitle: JD.tr("Уезжает за край и возвращается, когда подвести курсор"); Toggle { checked: win.get("tray.autohide") === true; onToggled: v => win.set("tray.autohide", v) } }
                Row {
                    title: JD.tr("Отнимать место у окон")
                    subtitle: JD.tr("Магнит exclusive zone только по контуру полосы, не на весь край экрана. Выкл. — окна могут наезжать")
                    Toggle { checked: win.get("tray.reserve") === true; onToggled: v => win.set("tray.reserve", v) }
                }
            }
            GroupTitle { text: JD.tr("Какие значки показывать") }
            Group {
                Repeater {
                    model: SystemTray.items.values.filter(i => !!i)
                    delegate: Row {
                        required property var modelData
                        readonly property string ident: modelData.id || modelData.title || ""
                        title: modelData.title || modelData.id || JD.tr("без имени")
                        subtitle: modelData.tooltipTitle && modelData.tooltipTitle !== title ? modelData.tooltipTitle : ""
                        RowLayout {
                            spacing: 8
                            Btn {
                                glyph: "log-out"
                                text: ""
                                danger: true
                                implicitWidth: 34
                                onClicked: trayQuitter.start(modelData)
                            }
                            Toggle {
                                checked: JD.trayShows(modelData)
                                onToggled: v => { JD.trayHideItem(modelData, !v); win.notify(JD.tr("Сохранено")) }
                            }
                        }
                    }
                }
                Row {
                    visible: SystemTray.items.values.length === 0
                    title: JD.tr("Лоток пуст")
                    subtitle: JD.tr("Ни одна запущенная программа не положила в него значок")
                }
            }
        }
    }

    Component {
        id: dockPage
        ColumnLayout {
            spacing: 6
            PageTitle { title: JD.tr("Панели"); subtitle: win.onWin ? JD.tr("Верхняя полоса и вид островка") : JD.tr("Верхняя полоса, док, лоток и вид островка") }
            // Материал здесь, а не внутри «Верхней панели»: он меняет меню, док и лоток сразу, и там его
            // не нашли (9 нояб.: «я не нашёл в настройках, как включить стекло»).
            Group {
                Row {
                    title: JD.tr("Материал панелей")
                    subtitle: win.onWin ? JD.tr("Островок и меню. Стекло прозрачнее, с бликом по кромке. Размытие нагружает видеокарту, сплошной — нет") : JD.tr("Меню, док и лоток. Стекло прозрачнее, с бликом по кромке. Размытие нагружает видеокарту, сплошной — нет")
                    Segmented {
                        current: win.get("island.material") || (win.get("island.blur") === false ? "solid" : "frosted")
                        options: [{ value: "frosted", label: JD.tr("Матовый") },
                                  { value: "glass", label: JD.tr("Стекло") },
                                  { value: "solid", label: JD.tr("Сплошной") }]
                        onPicked: v => win.set("island.material", v)
                    }
                }
            }
            Group {
                NavRow { title: JD.tr("Верхняя панель"); subtitle: JD.tr("Островок, полоса и кошка у верхнего края"); dest: "panel-top" }
                NavRow { visible: !win.onWin; title: JD.tr("Док"); subtitle: JD.tr("Полоса программ у края экрана"); dest: "panel-dock" }
                NavRow { visible: !win.onWin; title: JD.tr("Трей"); subtitle: JD.tr("Системный лоток и его значки"); dest: "panel-tray" }
                NavRow { title: JD.tr("Остров и анимации"); subtitle: JD.tr("Как выглядит и двигается островок"); dest: "appearance" }
            }
            Note { visible: !win.onWin; text: JD.tr("Громкость отдельной программы — правой кнопкой по её значку в доке, пока она что-то играет. Спрятать значок лотка можно и прямо из полосы: Ctrl и правая кнопка. Кнопка выхода в этом списке закрывает программу, даже если значок спрятан. Чтобы добавить программу в док, откройте её — она появится за чертой справа — и нажмите на её значок правой кнопкой: «Оставить в доке». Нажатие левой: не запущена — запустить, запущена — поднять, уже наверху — свернуть. Правая кнопка по значку в лотке открывает его собственное меню.") }
        }
    }

    // Уведомления и виджеты: и то и другое про верхний край экрана, и искать их человек идёт
    // в одно место. Страницы остались прежними — здесь они просто лежат одна под другой.
    Component {
        id: notifyPage
        ColumnLayout {
            spacing: 18
            Loader { Layout.fillWidth: true; sourceComponent: notificationsPage }
            Loader { Layout.fillWidth: true; sourceComponent: widgetsPage }
        }
    }

    Component {
        id: systemPage
        ColumnLayout {
            spacing: 18
            Loader { Layout.fillWidth: true; sourceComponent: aboutPage }
            Loader { Layout.fillWidth: true; sourceComponent: diagnosticsPage }
        }
    }

    Component {
        id: widgetsPage
        ColumnLayout {
            spacing: 6
            PageTitle { title: JD.tr("Что где показывать"); subtitle: JD.tr("Одна галочка — одно место. «Полоска» — то, что видно при наведении на верхний край; «Островок» — раскрытая карточка") }
            // Галочка на пересечении «что» × «где». Раньше каждое включалось своим выключателем и не везде:
            // трек можно было убрать из полоски, а погоду — только целиком. Пустая клетка значит «такого нет».
            Group {
                id: whereGroup
                // cells: {ключ: [прочитать, записать]}; «погода» и «события» хранят отдельно полоску и карточку,
                // а старый общий выключатель (show_weather/show_events) только включается обратно — иначе
                // человек, выключивший его раньше, не смог бы вернуть погоду ни одной галочкой.
                function legacy(master, v) { if (v && win.get(master) === false) win.set(master, true) }
                readonly property var cells: ({
                    "player.strip": [() => win.get("island.player_peek") !== false, v => win.set("island.player_peek", v)],
                    "player.card": [() => win.get("island.player_expanded") !== false, v => win.set("island.player_expanded", v)],
                    "weather.strip": [() => win.get("island.show_weather") !== false && win.get("island.weather_peek") !== false,
                                      v => { whereGroup.legacy("island.show_weather", v); win.set("island.weather_peek", v) }],
                    "weather.card": [() => win.get("island.show_weather") !== false && win.get("island.weather_expanded") !== false,
                                     v => { whereGroup.legacy("island.show_weather", v); win.set("island.weather_expanded", v) }],
                    "events.strip": [() => win.get("island.events_peek") !== false,
                                     v => { whereGroup.legacy("island.show_events", v); win.set("island.events_peek", v) }],
                    "events.card": [() => win.get("island.events_expanded") !== false, v => win.set("island.events_expanded", v)],
                    // Кошка на полосе одна: у часов или среди значков лотка — отсюда эти две клетки не независимы.
                    "cat.strip": [() => win.get("island.cat") === true && win.get("island.cat_place") !== "tray",
                                  v => { win.set("island.cat_place", "clock"); win.set("island.cat", v) }],
                    "cat.tray": [() => win.get("island.cat") === true && win.get("island.cat_place") === "tray",
                                 v => { win.set("island.cat_place", "tray"); win.set("island.cat", v) }],
                    "cat.dock": [() => win.get("dock.cat") !== false, v => win.set("dock.cat", v)],
                    "clock.dock": [() => win.get("dock.clock") === true, v => win.set("dock.clock", v)]
                })
                readonly property var places: [["strip", "Полоска"], ["card", "Островок"]].concat(win.onWin ? [] : [["dock", "Док"], ["tray", "Лоток"]])
                readonly property var things: [["player", "Плеер"], ["weather", "Погода"], ["events", "События"], ["cat", "Кошка"]].concat(win.onWin ? [] : [["clock", "Часы"]])
                readonly property int cols: places.length + 1
                GridLayout {
                    columns: whereGroup.cols
                    columnSpacing: 0
                    rowSpacing: 0
                    Layout.fillWidth: true
                    Layout.margins: 12
                    Item { Layout.preferredHeight: 34; Layout.fillWidth: true }
                    Repeater {
                        model: whereGroup.places
                        Text { text: JD.tr(modelData[1]); color: win.t2; font.family: win.font; font.pixelSize: 12; font.weight: Font.DemiBold
                               horizontalAlignment: Text.AlignHCenter; Layout.fillWidth: true; Layout.preferredWidth: 1 }
                    }
                    Repeater {
                        model: whereGroup.things.length * whereGroup.cols
                        Item {
                            id: cell
                            readonly property int r: Math.floor(index / whereGroup.cols)
                            readonly property int c: index % whereGroup.cols
                            readonly property var def: c === 0 ? null : whereGroup.cells[whereGroup.things[r][0] + "." + whereGroup.places[c - 1][0]]
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            Layout.preferredHeight: 38
                            Text {
                                visible: cell.c === 0
                                anchors { left: parent.left; verticalCenter: parent.verticalCenter }
                                text: JD.tr(whereGroup.things[cell.r][1]); color: win.t1; font.family: win.font; font.pixelSize: 13
                            }
                            Text { visible: cell.c > 0 && !cell.def; anchors.centerIn: parent; text: "—"; color: win.t2; opacity: 0.5; font.family: win.font; font.pixelSize: 13 }
                            Toggle {
                                visible: !!cell.def
                                anchors.centerIn: parent
                                checked: cell.def ? cell.def[0]() : false
                                onToggled: v => cell.def[1](v)
                            }
                        }
                    }
                }
            }
            Group {
                Row { title: JD.tr("Город"); subtitle: JD.tr("Пусто — погода не запрашивается"); Field { key: "island.city"; placeholderText: JD.tr("Москва") } }
                Row { title: JD.tr("Кого показывать первым"); subtitle: JD.tr("Через запятую. Если играет несколько сразу — покажем того, кто выше в списке"); Field { key: "island.player_prefer"; placeholderText: "spotify, youtube" } }
                Row { title: JD.tr("Кого не показывать"); subtitle: JD.tr("Через запятую. Сюда просится браузер, если он играет рекламу в соседней вкладке"); Field { key: "island.player_ignore"; placeholderText: "firefox, chromium" } }
            }
            Note { text: JD.tr("Погода и последние события появляются при наведении на верхний край. В меню острова (клик по нему) также есть плеер — он появляется, когда что-то играет. Тосты приложений и системный OSD — в разделе «Уведомления».") }
        }
    }

    Component {
        id: notificationsPage
        ColumnLayout {
            spacing: 6
            PageTitle { title: JD.tr("Уведомления"); subtitle: win.onWin ? JD.tr("Что и где показывает островок") : JD.tr("Тосты JustDay, всплывашки Plasma и системный OSD") }
            Group {
                // Переехало из «Общих»: это уведомление, и место ему среди уведомлений.
                Row { title: JD.tr("Сообщать о подтверждениях и ошибках"); subtitle: JD.tr("Системные уведомления самого JustDay: «сделано», «не вышло», «нужно ваше да»"); Toggle { checked: !!win.get("ui.notifications"); onToggled: v => win.set("ui.notifications", v) } }
                Row { title: JD.tr("В меню: громкость"); Toggle { checked: win.get("island.menu_sound") !== false; onToggled: v => win.set("island.menu_sound", v) } }
                Row { title: JD.tr("В меню: ближайшее событие"); Toggle { checked: win.get("island.menu_event") !== false; onToggled: v => win.set("island.menu_event", v) } }
                Row { title: JD.tr("В меню: выбор модели"); Toggle { checked: win.get("island.menu_model") !== false; onToggled: v => win.set("island.menu_model", v) } }
                Row { title: JD.tr("В меню: недавнее"); Toggle { checked: win.get("island.menu_recent") !== false; onToggled: v => win.set("island.menu_recent", v) } }
                Row { title: JD.tr("Уведомления на острове"); subtitle: win.onWin ? JD.tr("Показывать всплывашки JustDay. Никуда не отправляются") : JD.tr("Показывать всплывашки JustDay (Plasma при этом молчит, если включён режим «только остров»). Никуда не отправляются"); Toggle { checked: win.get("island.show_notifications") !== false; onToggled: v => win.set("island.show_notifications", v) } }
                Row {
                    visible: !win.onWin
                    title: JD.tr("Всплывашки Plasma")
                    subtitle: win.get("island.system_popups") ? JD.tr("Plasma и JustDay показывают одно и то же") : JD.tr("Только JustDay — Plasma в «не беспокоить», история в трее остаётся")
                    Toggle {
                        checked: !!win.get("island.system_popups")
                        onToggled: v => {
                            win.set("island.system_popups", v)
                            win.run(["popups", v ? "system" : "island"], () => {})
                        }
                    }
                }
                Row {
                    visible: JD.notifPlace !== "island"
                    title: JD.tr("Монитор уведомлений")
                    subtitle: JD.tr("Как в Telegram: на каком экране появляется всплывашка. «Второй» — не основной (слева сверху)")
                    Choice {
                        key: "island.notification_screen"
                        options: [
                            { value: "secondary", label: JD.tr("Второй монитор") },
                            { value: "primary", label: JD.tr("Основной монитор") },
                            { value: "island", label: JD.tr("Там же, где остров") }
                        ].concat(Quickshell.screens.map(s => ({ value: s.name, label: s.name + " · " + s.width + "×" + s.height })))
                    }
                }
                Row {
                    title: JD.tr("Где показывать уведомления")
                    subtitle: JD.tr("На месте островка — на пару секунд вместо него. Или в углу экрана, как у Telegram Desktop")
                    Choice {
                        key: "island.notification_position"
                        options: [{ value: "island", label: JD.tr("На месте островка") }, { value: "top-left", label: JD.tr("Сверху слева") }, { value: "top-center", label: JD.tr("Сверху по центру") },
                                 { value: "top-right", label: JD.tr("Сверху справа") }, { value: "bottom-left", label: JD.tr("Снизу слева") },
                                 { value: "bottom-center", label: JD.tr("Снизу по центру") }, { value: "bottom-right", label: JD.tr("Снизу справа") }]
                    }
                }
            }
            Group {
                Row {
                    title: JD.tr("Системный OSD")
                    subtitle: win.onWin ? JD.tr("Громкость и раскладка на острове") : JD.tr("Громкость, раскладка и яркость на острове; Plasma OSD при этом глушится (plasmarc)")
                    Toggle { checked: win.get("island.show_osd") !== false; onToggled: v => win.set("island.show_osd", v) }
                }
                Row {
                    fine: true
                    title: JD.tr("Монитор OSD")
                    subtitle: JD.tr("На каком экране показывать системный HUD. «У острова» — тот же монитор, что у пилюли")
                    Choice {
                        key: "island.osd_screen"
                        options: [
                            { value: "island", label: JD.tr("Там же, где остров") },
                            { value: "primary", label: JD.tr("Основной монитор") },
                            { value: "secondary", label: JD.tr("Второй монитор") }
                        ].concat(Quickshell.screens.map(s => ({ value: s.name, label: s.name + " · " + s.width + "×" + s.height })))
                    }
                }
                Row {
                    fine: true
                    title: JD.tr("Положение OSD")
                    subtitle: JD.tr("Угол или край — как у Noctalia; по умолчанию сверху по центру у острова")
                    Choice {
                        key: "island.osd_position"
                        options: [{ value: "top-left", label: JD.tr("Сверху слева") }, { value: "top-center", label: JD.tr("Сверху по центру") },
                                 { value: "top-right", label: JD.tr("Сверху справа") }, { value: "bottom-left", label: JD.tr("Снизу слева") },
                                 { value: "bottom-center", label: JD.tr("Снизу по центру") }, { value: "bottom-right", label: JD.tr("Снизу справа") }]
                    }
                }
            }
            Note { visible: !win.onWin; text: JD.tr("Всплывашки JustDay — на выбранном мониторе и углу. Установщик и `justday popups island` выключают всплывашки Plasma через «Не беспокоить» (история в трее сохраняется; вернуть: `justday popups system`). Системный OSD острова (island.show_osd) глушит OSD Plasma через plasmarc [OSD] Enabled и plasmaparc VolumeOsd — только остров, без дубля.") }
        }
    }

    Component {
        id: voicePage
        ColumnLayout {
            id: vp
            spacing: 6
            property string engine: win.get("tts.engine")
            property var neural: win.d.voices ? win.d.voices.neural : []
            property bool neuralOk: win.d.voices ? win.d.voices.neural_running : false
            property bool neuralInstalled: win.d.voices ? win.d.voices.neural_installed : false
            Timer { id: reloadLater; interval: 4000; onTriggered: win.reload() }
            property string sampleText: ""
            property var elevenList: []
            readonly property bool isWin: Qt.platform.os === "windows"
            property bool recording: false
            property bool designing: false

            PageTitle { title: JD.tr("Голос и звук"); subtitle: JD.tr("Каким голосом говорит ассистент и как он вас слушает") }
            Group {
                Row {
                    title: JD.tr("Движок голоса")
                    subtitle: vp.engine === "qwen" ? JD.tr("Нейросетевой: Qwen3-TTS на вашей видеокарте")
                            : vp.engine === "chatterbox" ? JD.tr("Chatterbox: живее Silero; когда видеокарта занята, говорит Silero")
                            : vp.engine === "elevenlabs" ? JD.tr("ElevenLabs: лучший голос, но текст ответов уходит на их серверы")
                            : vp.engine === "fish" ? JD.tr("Fish Audio: дешевле ElevenLabs, есть бесплатный лимит; текст ответов уходит на их серверы")
                            : vp.engine === "silero" && vp.isWin ? JD.tr("Голос, который стоит в Windows: сразу и без интернета")
                            : vp.engine === "silero" ? JD.tr("Silero: быстрый, звучит роботизированно") : JD.tr("Без голоса, только остров")
                    Segmented {
                        // На Windows нейроголосов на своей видеокарте нет, а «silero» там — голос самой Windows.
                        options: vp.isWin ? [{ value: "silero", label: "Windows" }, { value: "elevenlabs", label: "ElevenLabs" }, { value: "fish", label: "Fish" }, { value: "none", label: JD.tr("Выкл") }]
                               : [{ value: "qwen", label: JD.tr("Нейросетевой") }, { value: "chatterbox", label: "Chatterbox" },
                                  { value: "elevenlabs", label: "ElevenLabs" }, { value: "fish", label: "Fish" }, { value: "silero", label: "Silero" }, { value: "none", label: JD.tr("Выкл") }]
                        current: vp.engine
                        onPicked: v => { win.set("tts.engine", v); vp.engine = v }
                    }
                }
                Row {
                    visible: vp.isWin && vp.engine === "silero" && !!win.d.voices && win.d.voices.windows_voice === false
                    title: JD.tr("В Windows нет голоса на этом языке")
                    subtitle: JD.tr("Ассистент пока молчит: Параметры → Время и язык → Речь → Добавить голоса")
                    Btn { text: JD.tr("Открыть"); primary: true; onClicked: JD.openExternal("ms-settings:speech") }
                }
                Row {
                    title: JD.tr("Громкость голоса")
                    subtitle: JD.tr("Насколько громко говорит сам ассистент; системную громкость это не трогает")
                    SSlider { key: "audio.volume"; from: 0; to: 100; step: 5; decimals: 0; unit: "%" }
                }
                Row {
                    title: JD.tr("Скорость речи")
                    subtitle: JD.tr("Насколько быстро ассистент говорит; 1,0 — как модель произносит сама")
                    Segmented {
                        options: [{ value: 1.0, label: "1,0" }, { value: 1.15, label: "1,15" }, { value: 1.3, label: "1,3" }, { value: 1.5, label: "1,5" }]
                        current: win.get("tts.speed") || 1.0
                        onPicked: v => win.set("tts.speed", v)
                    }
                }
                Row {
                    title: JD.tr("Числа словами")
                    subtitle: JD.tr("«в 7:05» читается как «семь ноль пять», «3,5 ГБ» — как «три с половиной гигабайта»")
                    Toggle { checked: win.get("tts.numbers") !== false; onToggled: v => win.set("tts.numbers", v) }
                }
                Row {
                    visible: !win.onWin
                    title: JD.tr("Английские слова")
                    subtitle: JD.tr("Авто: нейроголос читает их по-английски, Silero — кириллицей, иначе он их проглатывает")
                    Segmented {
                        options: [{ value: "auto", label: JD.tr("Авто") }, { value: "keep", label: JD.tr("Как есть") }, { value: "translit", label: JD.tr("По-русски") }]
                        current: win.get("tts.latin") || "auto"
                        onPicked: v => win.set("tts.latin", v)
                    }
                }
                Row {
                    visible: vp.engine === "elevenlabs"
                    title: win.d.voices && win.d.voices.eleven_key ? JD.tr("Ключ ElevenLabs сохранён") : JD.tr("Нужен ключ ElevenLabs")
                    subtitle: (win.onWin ? JD.tr("Хранится в «Диспетчере учётных данных» Windows, не в файлах") : JD.tr("Хранится в связке ключей рабочего стола; в конфиг и в git не попадает"))
                    SecretField { secret: "elevenlabs"; has: !!(win.d.voices && win.d.voices.eleven_key) }
                }
                Row {
                    visible: vp.engine === "elevenlabs"
                    title: JD.tr("Голос ElevenLabs")
                    subtitle: JD.tr("Идентификатор голоса с вашего аккаунта")
                    RowLayout {
                        spacing: 8
                        Choice {
                            visible: vp.elevenList.length > 0
                            options: vp.elevenList.map(v => ({ value: v.id, label: v.name }))
                            key: "tts.eleven_voice"
                        }
                        Field { visible: vp.elevenList.length === 0; key: "tts.eleven_voice"; placeholderText: "JBFqnCBsd6RMkjVDRZzb" }
                    }
                }
                Row {
                    visible: vp.engine === "elevenlabs"
                    title: JD.tr("Какие голоса доступны")
                    subtitle: JD.tr("Список с вашего аккаунта, с идентификаторами")
                    Btn { text: JD.tr("Показать"); onClicked: win.run(["voice", "eleven"], r => { if (r && r.ok) vp.elevenList = r.voices; else win.notify(r && r.error || JD.tr("Не получилось")) }) }
                }
                Row {
                    visible: vp.engine === "fish"
                    title: win.d.voices && win.d.voices.fish_key ? JD.tr("Ключ Fish Audio сохранён") : JD.tr("Нужен ключ Fish Audio")
                    subtitle: (win.onWin ? JD.tr("fish.audio → API Keys. Ключ ляжет в «Диспетчер учётных данных» Windows") : JD.tr("fish.audio → API Keys. Ключ ляжет в связку ключей рабочего стола, в конфиг и в git не попадает"))
                    SecretField { secret: "fish"; has: !!(win.d.voices && win.d.voices.fish_key) }
                }
                Row {
                    visible: vp.engine === "fish"
                    title: JD.tr("Голос Fish Audio")
                    subtitle: JD.tr("ID голоса со страницы голоса на fish.audio; пусто — голос по умолчанию")
                    Field { key: "tts.fish_voice"; placeholderText: "model id" }
                }
                Row {
                    visible: vp.engine === "qwen" && !vp.neuralInstalled
                    title: JD.tr("Нейроголос не установлен")
                    subtitle: JD.tr("Загрузка ~4 ГБ, нужна видеокарта NVIDIA")
                    Btn { text: JD.tr("Установить"); primary: true; onClicked: JD.send({ cmd: "terminal_run", what: "setup_voice" }) }
                }
                Row {
                    visible: vp.engine === "qwen" && vp.neuralInstalled && !vp.neuralOk
                    title: JD.tr("Служба голоса остановлена")
                    subtitle: JD.tr("Пока она не запущена, ассистент говорит голосом Silero")
                    Btn { text: JD.tr("Запустить"); primary: true; onClicked: { Quickshell.execDetached(["systemctl", "--user", "start", "justday-voice.service"]); win.notify(JD.tr("Запускаю голос…")); reloadLater.restart() } }
                }
                Row {
                    visible: vp.engine === "qwen" && vp.neuralInstalled
                    title: JD.tr("Качество голоса")
                    subtitle: win.get("tts.neural_quality") === "best" ? JD.tr("Модель 1.7B: чище тембр, ~4,5 ГБ видеопамяти") : JD.tr("Модель 0.6B: быстрее, ~2,5 ГБ видеопамяти")
                    Segmented {
                        options: [{ value: "fast", label: JD.tr("Быстрее") }, { value: "best", label: JD.tr("Качественнее") }]
                        current: win.get("tts.neural_quality") || "fast"
                        onPicked: v => {
                            win.set("tts.neural_quality", v)
                            Quickshell.execDetached(["systemctl", "--user", "restart", "justday-voice.service"])
                            win.notify(v === "best" ? JD.tr("Загружаю большую модель голоса (до минуты)…") : JD.tr("Переключаю на быструю модель…"))
                        }
                    }
                }
                Row {
                    visible: vp.engine === "silero" && !vp.isWin
                    title: JD.tr("Голос Silero")
                    Choice { key: "tts.speaker"; options: (win.d.voices ? win.d.voices.silero : []).map(v => ({ value: v.id, label: v.name + " · " + v.kind })) }
                }
            }

            GroupTitle { visible: vp.engine === "qwen" && vp.neuralInstalled; text: JD.tr("ГОЛОСА") }
            Group {
                visible: vp.engine === "qwen" && vp.neuralInstalled
                Repeater {
                    model: vp.neural
                    Row {
                        required property var modelData
                        title: modelData.name + (win.get("tts.voice") === modelData.id ? "  ✓" : "")
                        subtitle: modelData.description
                        RowLayout {
                            spacing: 8
                            Btn { glyph: "play"; text: JD.tr("Прослушать"); onClicked: { win.set("tts.voice", modelData.id); win.run(["voice", "preview", JD.tr("Здравствуйте, сэр. Так звучит мой голос.")]) } }
                            Btn { text: JD.tr("Выбрать"); primary: win.get("tts.voice") !== modelData.id; enabled: win.get("tts.voice") !== modelData.id; onClicked: { win.set("tts.voice", modelData.id); win.notify(JD.tr("Голос: ") + modelData.name) } }
                            Btn { visible: !modelData.builtin; glyph: "trash"; text: ""; implicitWidth: 34; danger: true
                                  onClicked: win.run(["voice", "delete", modelData.id], () => win.reload()) }
                        }
                    }
                }
            }

            GroupTitle { visible: vp.engine === "qwen" && vp.neuralOk; text: JD.tr("НОВЫЙ ГОЛОС") }
            Group {
                visible: vp.engine === "qwen" && vp.neuralOk
                Row {
                    title: JD.tr("Создать по описанию")
                    subtitle: JD.tr("Опишите тембр, возраст, манеру. Первый раз загрузится модель 1.7B (~3,5 ГБ)")
                    Field { id: designName; key: ""; placeholderText: JD.tr("Название голоса"); implicitWidth: 200 }
                }
                Item {
                    Layout.fillWidth: true
                    implicitHeight: 96
                    Rectangle {
                        anchors { fill: parent; leftMargin: 16; rightMargin: 14; bottomMargin: 10 }
                        radius: 7
                        color: win.field
                        TextArea {
                            id: designText
                            anchors.fill: parent
                            wrapMode: TextArea.Wrap
                            color: win.t1
                            placeholderText: JD.tr("Например: спокойный низкий мужской голос, чёткая дикция, манера сдержанного британского дворецкого")
                            placeholderTextColor: win.t3
                            font.family: win.font
                            font.pixelSize: 13
                            background: null
                        }
                    }
                }
                Row {
                    title: ""
                    Btn {
                        text: vp.designing ? JD.tr("Создаю…") : JD.tr("Создать голос")
                        primary: true
                        busy: vp.designing
                        enabled: designName.text.trim() && designText.text.trim()
                        onClicked: {
                            vp.designing = true
                            win.run(["voice", "design", designName.text.trim(), designText.text.trim()], r => {
                                vp.designing = false
                                if (r.ok) { win.notify(JD.tr("Голос создан")); win.set("tts.voice", r.id); win.reload() }
                                else win.notify(JD.tr("Не получилось: ") + (r.error || ""))
                            })
                        }
                    }
                }
                Row {
                    title: JD.tr("Клонировать из записи")
                    subtitle: vp.sampleText ? JD.tr("Распознано: «") + vp.sampleText + "»" : JD.tr("Прочитайте вслух любой текст 12 секунд. Только свой голос или голос, на который есть разрешение")
                    RowLayout {
                        spacing: 8
                        Field { id: cloneName; placeholderText: JD.tr("Название"); implicitWidth: 140 }
                        Btn {
                            text: vp.recording ? JD.tr("Говорите…") : JD.tr("Записать")
                            glyph: "mic"
                            busy: vp.recording
                            onClicked: {
                                vp.recording = true
                                win.run(["voice", "record", "12"], r => { vp.recording = false; if (r.ok) { vp.sampleText = r.text; vp.samplePath = r.path } else win.notify(JD.tr("Не расслышал, попробуйте ещё раз")) })
                            }
                        }
                        Btn {
                            text: JD.tr("Сохранить")
                            primary: true
                            enabled: !!vp.sampleText && !!cloneName.text.trim()
                            onClicked: win.run(["voice", "clone", cloneName.text.trim(), vp.samplePath, vp.sampleText], r => {
                                if (r.ok) { win.notify(JD.tr("Голос сохранён")); win.set("tts.voice", r.id); vp.sampleText = ""; win.reload() }
                                else win.notify(JD.tr("Не получилось: ") + (r.error || ""))
                            })
                        }
                    }
                }
            }
            property string samplePath: ""

            // ───── personal voice profile ─────
            GroupTitle { text: JD.tr("ПОД МОЙ ГОЛОС") }
            Group {
                id: vpGroup
                property var st: null
                property int step: -1          // -1 = not enrolling
                property var steps: []
                property bool recording: false
                property string heard: ""
                property string result: ""
                property string name: ""       // какой голос пишем; пусто — активный (перезапись)
                // Ответ приходит и после ухода со страницы: группы уже нет, и запись в неё падала TypeError.
                function refresh() { win.run(["voiceprint", "status"], v => { if (vpGroup) vpGroup.st = v }) }
                // Запись идёт в черновик и подменяет профиль только на «Готово»: прежний голос не смешивается с новым.
                function start(n) {
                    name = n || (st && st.active) || ""
                    win.run(["voiceprint", "begin", name], r => { if (vpGroup && r.profile) vpGroup.name = r.profile })
                    steps = st.wake_phrases.map((p, i) => ({ kind: "wake", index: i, secs: 2.5, text: p }))
                              .concat(st.phrases.map((p, i) => ({ kind: "phrase", index: i, secs: 5, text: p })))
                    step = 0; heard = ""; result = ""
                }
                function record() {
                    const s = steps[step]
                    recording = true; heard = ""
                    win.run(["voiceprint", "record", s.kind, String(s.index), String(s.secs), name], r => {
                        recording = false
                        if (!r.ok) { heard = "✗ " + (r.error || JD.tr("не получилось")); return }
                        heard = r.text ? "✓ «" + r.text + "»" : JD.tr("✓ записано")
                        if (step < steps.length - 1) advance.restart()
                        else finish()
                    })
                }
                function finish() {
                    result = JD.tr("Обучаю…")
                    win.run(["voiceprint", "finish", name], r => {
                        step = -1
                        result = r.ok ? JD.tr("Готово: пауза конца фразы ") + r.silence_seconds + JD.tr(" с") + (r.wake_verifier ? JD.tr(", «Hey Jarvis» дообучено") : "") : JD.tr("Не получилось: ") + (r.error || "")
                        refresh(); win.reload()
                    })
                }
                Timer { id: advance; interval: 900; onTriggered: { vpGroup.step += 1; vpGroup.heard = "" } }
                Component.onCompleted: refresh()

                Row {
                    visible: vpGroup.step < 0
                    title: vpGroup.st && vpGroup.st.enrolled ? JD.tr("Голос «") + vpGroup.st.active + JD.tr("» настроен · ") + vpGroup.st.created : JD.tr("Настроить под мой голос")
                    subtitle: vpGroup.result || JD.tr("Прочитайте 11 коротких фраз (~1 минута). Ассистент запомнит тембр и темп вашей речи; «Hey Jarvis» начнёт лучше узнавать именно вас. Всё хранится только на компьютере")
                    RowLayout {
                        spacing: 8
                        Btn { text: vpGroup.st && vpGroup.st.enrolled ? JD.tr("Заново") : JD.tr("Начать"); primary: !(vpGroup.st && vpGroup.st.enrolled); enabled: !!vpGroup.st; onClicked: vpGroup.start() }
                        Btn { visible: !!(vpGroup.st && vpGroup.st.enrolled); glyph: "trash"; text: ""; implicitWidth: 34; danger: true
                              onClicked: win.run(["voiceprint", "reset", vpGroup.st.active], () => { vpGroup.result = JD.tr("Профиль голоса удалён"); vpGroup.refresh() }) }
                    }
                }
                Row {
                    visible: vpGroup.step < 0 && !!(vpGroup.st && vpGroup.st.enrolled)
                    title: JD.tr("Чей голос слушать")
                    subtitle: JD.tr("Можно записать несколько голосов: введите имя и нажмите «Добавить». «Все» — откликаться на любой из них")
                    RowLayout {
                        spacing: 8
                        Segmented {
                            readonly property var names: vpGroup.st && vpGroup.st.profiles || []
                            options: (names.length > 1 ? [{ value: "*", label: JD.tr("Все") }] : []).concat(names.map(n => ({ value: n, label: n })))
                            current: vpGroup.st ? (vpGroup.st.listen || vpGroup.st.active) : ""
                            onPicked: v => win.run(["voiceprint", "use", v], r => {
                                if (!vpGroup) return
                                if (!r.ok) win.notify(JD.tr("Не получилось: ") + (r.error || ""))
                                vpGroup.refresh()
                            })
                        }
                        Field { id: vpNew; implicitWidth: 140; placeholderText: JD.tr("Имя голоса") }
                        Btn { text: JD.tr("Добавить"); enabled: vpNew.text.trim() !== ""; onClicked: vpGroup.start(vpNew.text.trim()) }
                    }
                }
                // enrollment step
                Item {
                    visible: vpGroup.step >= 0
                    Layout.fillWidth: true
                    Layout.preferredWidth: vp.width
                    implicitHeight: 170
                    ColumnLayout {
                        anchors { fill: parent; margins: 16 }
                        spacing: 10
                        RowLayout {
                            Text { text: vpGroup.step >= 0 ? JD.tr("Шаг ") + (vpGroup.step + 1) + JD.tr(" из ") + vpGroup.steps.length : ""; color: win.t2; font.family: win.font; font.pixelSize: 12; Layout.fillWidth: true }
                            Btn { text: JD.tr("Отмена"); onClicked: { vpGroup.step = -1; vpGroup.result = "" } }
                        }
                        Rectangle {  // progress
                            Layout.fillWidth: true
                            implicitHeight: 4
                            radius: 2
                            color: "#3a3a3c"
                            Rectangle {
                                width: parent.width * (vpGroup.step + (vpGroup.heard.startsWith("✓") ? 1 : 0)) / Math.max(1, vpGroup.steps.length)
                                height: 4; radius: 2; color: win.blue
                                Behavior on width { enabled: JD.animOn; NumberAnimation { duration: JD.durBase; easing.type: JD.easeOut } }
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            text: vpGroup.step >= 0 ? "«" + vpGroup.steps[vpGroup.step].text + "»" : ""
                            color: win.t1; font.family: win.font; font.pixelSize: 22; font.weight: Font.DemiBold
                            wrapMode: Text.Wrap
                            horizontalAlignment: Text.AlignHCenter
                        }
                        RowLayout {
                            Layout.alignment: Qt.AlignHCenter
                            spacing: 12
                            Text { text: vpGroup.heard; color: vpGroup.heard.startsWith("✗") ? "#ff6961" : "#30d158"; font.family: win.font; font.pixelSize: 13 }
                            Btn { text: vpGroup.recording ? JD.tr("Говорите…") : JD.tr("Записать"); glyph: "mic"; primary: true; busy: vpGroup.recording; onClicked: vpGroup.record() }
                        }
                    }
                }
                Row {
                    title: JD.tr("Откликаться только на мой голос")
                    subtitle: JD.tr("Чужие голоса (видео, гости) игнорируются. «Слово и ответы» — только при «Hey Jarvis» и ответах без кнопки; кнопка всегда слушает любого")
                    Segmented {
                        enabled: !!(vpGroup.st && vpGroup.st.enrolled)
                        opacity: enabled ? 1 : 0.4
                        options: [{ value: "off", label: JD.tr("Нет") }, { value: "wake", label: JD.tr("Слово и ответы") }, { value: "always", label: JD.tr("Всегда") }]
                        current: win.get("voiceprint.mode") || "off"
                        onPicked: v => { win.set("voiceprint.mode", v); win.notify(JD.tr("Сохранено")) }
                    }
                }
            }

            GroupTitle { text: JD.tr("УСТРОЙСТВА") }
            Group {
                Row {
                    visible: win.onWin
                    title: JD.tr("Микрофон и вывод звука")
                    subtitle: JD.tr("Те, что выбраны в Windows")
                    Btn { text: JD.tr("Открыть"); onClicked: JD.openExternal("ms-settings:sound") }
                }
                Row {
                    visible: !win.onWin
                    title: JD.tr("Микрофон")
                    Choice {
                        key: "audio.input"
                        implicitWidth: 320
                        options: [{ value: "", label: JD.tr("Системный по умолчанию") }].concat((win.d.devices ? win.d.devices.sources : []).map(s => ({ value: s.name, label: s.description })))
                        currentIndex: Math.max(0, options.findIndex(o => o.value && win.get("audio.input") && o.value.indexOf(win.get("audio.input")) >= 0))
                    }
                }
                Row {
                    visible: !win.onWin
                    title: JD.tr("Вывод звука")
                    Choice {
                        key: "audio.output"
                        implicitWidth: 320
                        options: [{ value: "", label: JD.tr("Системный по умолчанию") }].concat((win.d.devices ? win.d.devices.sinks : []).map(s => ({ value: s.name, label: s.description })))
                        currentIndex: Math.max(0, options.findIndex(o => o.value && win.get("audio.output") && o.value.indexOf(win.get("audio.output")) >= 0))
                    }
                }
                Row { title: JD.tr("Звуковые сигналы"); subtitle: JD.tr("Короткий звук в начале прослушивания и после действия"); Toggle { checked: !!win.get("audio.earcons"); onToggled: v => win.set("audio.earcons", v) } }
            }

            GroupTitle { text: JD.tr("КАК СЛУШАЕТ") }
            Group {
                Row { title: JD.tr("Пауза в конце фразы"); subtitle: JD.tr("Сколько тишины считать концом просьбы"); SSlider { key: "audio.silence_seconds"; from: 0.5; to: 2.0; step: 0.1; unit: JD.tr(" с") } }
                Row { title: JD.tr("Быстрый ответ"); subtitle: JD.tr("Модель слышит, что фраза закончена, и не ждёт всю паузу; недоговорённое ждёт как раньше"); Toggle { checked: win.get("audio.smart_turn") !== false; onToggled: v => win.set("audio.smart_turn", v) } }
                Row { title: JD.tr("Ждать ответа на вопрос"); subtitle: JD.tr("Слушать без кнопки после вопроса ассистента (0 — выкл)"); SSlider { key: "audio.followup_seconds"; from: 0; to: 15; step: 1; decimals: 0; unit: JD.tr(" с") } }
                Row { title: JD.tr("Двойное нажатие = отмена"); subtitle: JD.tr("Максимальный промежуток между нажатиями (0 — выкл)"); SSlider { key: "audio.double_tap_seconds"; from: 0; to: 0.6; step: 0.05; decimals: 2; unit: JD.tr(" с") } }
                Row { title: JD.tr("Слово пробуждения"); subtitle: JD.tr("«Hey Jarvis» без кнопки. Микрофон слушает постоянно, звук не покидает компьютер"); Toggle { checked: !!win.get("wakeword.enabled"); onToggled: v => win.set("wakeword.enabled", v) } }
                Row { visible: !!win.get("wakeword.enabled"); title: JD.tr("По имени"); subtitle: JD.tr("«Джарвис, …» и «JustDay, …» — можно сразу с командой. Начало каждой фразы распознаётся локально"); Toggle { checked: win.get("wakeword.names") !== false; onToggled: v => win.set("wakeword.names", v) } }
                Row { visible: !!win.get("wakeword.enabled") && win.get("wakeword.names") !== false; title: JD.tr("Перебивать по имени"); subtitle: JD.tr("«Джарвис, стоп» посреди ответа — он замолкает и слушает. Для наушников: из колонок он может услышать сам себя"); Toggle { checked: !!win.get("audio.barge_in"); onToggled: v => win.set("audio.barge_in", v) } }
                Row { visible: !!win.get("wakeword.enabled"); title: JD.tr("Как меня звать"); subtitle: JD.tr("Одно или несколько имён через запятую. Пусто — по имени ассистента. Для своего имени чуть медленнее, чем «Hey Jarvis»"); Field { key: "wakeword.wake_names" } }
                Row { visible: !!win.get("wakeword.enabled"); title: JD.tr("Проверить"); subtitle: JD.tr("Нажми и скажи имя — покажу, что услышал"); Btn { text: JD.tr("Слушать 4 секунды"); onClicked: JD.send({ cmd: "wake_check" }) } }
            }
        }
    }

    Component {
        id: mediaPage
        ColumnLayout {
            spacing: 6
            PageTitle { title: JD.tr("Музыка и видео"); subtitle: JD.tr("Свой плеер: песни с YouTube скачиваются и играют прямо на острове") }
            GroupTitle { text: JD.tr("ВИДЕО") }
            Group {
                Row {
                    title: JD.tr("Где включать видео")
                    subtitle: ({ ask: JD.tr("Каждый раз спрашивать: в острове, в окне или на YouTube"),
                                 island: JD.tr("Прямо в острове, поверх окон"), window: JD.tr("В отдельном окне плеера"),
                                 browser: JD.tr("На сайте YouTube в браузере") })[win.get("media.video_where") || "ask"]
                    Segmented {
                        options: [{ value: "ask", label: JD.tr("Спрашивать") }, { value: "island", label: JD.tr("Остров") },
                                  { value: "window", label: JD.tr("Окно") }, { value: "browser", label: "YouTube" }]
                        current: win.get("media.video_where") || "ask"
                        onPicked: v => { win.set("media.video_where", v); win.notify(JD.tr("Сохранено")) }
                    }
                }
                Row {
                    visible: (win.get("media.video_where") || "ask") !== "ask"
                    title: JD.tr("Слушаться, если попросить другое")
                    subtitle: JD.tr("«Включи видео про котов в островке» — и оно откроется в островке, что бы ни стояло выше. Выключено — место всегда одно")
                    Toggle { checked: !win.get("media.video_where_strict"); onToggled: v => win.set("media.video_where_strict", !v) }
                }
            }
            GroupTitle { text: JD.tr("МУЗЫКА") }
            Group {
                Row {
                    title: JD.tr("Плеер на острове")
                    subtitle: JD.tr("Пока играет музыка — обложка и эквалайзер сверху экрана, клик открывает плеер")
                    Toggle { checked: win.get("media.show_player") !== false; onToggled: v => win.set("media.show_player", v) }
                }
                Row {
                    title: JD.tr("Островок на виду, пока играет")
                    subtitle: JD.tr("Выключите, если он мешает попадать по вкладкам браузера: тогда уходит, как обычно")
                    Toggle { checked: win.get("media.keep_island") !== false; onToggled: v => win.set("media.keep_island", v) }
                }
                Row {
                    title: JD.tr("Приглушать музыку")
                    subtitle: JD.tr("Тише, пока ассистент слушает и отвечает")
                    Toggle { checked: win.get("media.duck") !== false; onToggled: v => win.set("media.duck", v) }
                }
                Row {
                    title: JD.tr("Боковые кнопки мыши")
                    subtitle: JD.tr("Передняя — громче, держать — следующий трек. Задняя — тише и предыдущий. Обе сразу — пауза. «Назад» и «вперёд» в браузере с мыши отключатся")
                    Toggle { checked: !!win.get("media.mouse_buttons"); onToggled: v => win.set("media.mouse_buttons", v) }
                }
                Row {
                    title: JD.tr("Выравнивать громкость")
                    subtitle: JD.tr("Тихие треки поднимаются без хрипа; вступает со следующим запуском плеера")
                    Toggle { checked: !!win.get("media.normalize"); onToggled: v => win.set("media.normalize", v) }
                }
                Row {
                    title: JD.tr("Цвет трека")
                    subtitle: ({ theme: JD.tr("Цвет обложки, а если она ничего не говорит — цвет того, о чём музыка: тема персонажа, палитра игры. Название трека уходит модели"),
                                 cover: JD.tr("Главный цвет обложки, без вопросов к модели") })[win.get("media.color") || "theme"]
                    Segmented {
                        options: [{ value: "theme", label: JD.tr("По теме") }, { value: "cover", label: JD.tr("По обложке") }]
                        current: win.get("media.color") || "theme"
                        onPicked: v => win.set("media.color", v)
                    }
                }
                Row {
                    visible: (win.get("media.color") || "theme") === "theme"
                    title: JD.tr("Искать незнакомые треки")
                    subtitle: JD.tr("Если модель не знает трек, она поищет его в интернете — дольше и дороже, но точнее")
                    Toggle { checked: win.get("media.color_web") !== false; onToggled: v => win.set("media.color_web", v) }
                }
                Row {
                    title: JD.tr("Громкость плеера")
                    SSlider { key: "media.volume"; from: 0; to: 130; step: 5; decimals: 0; unit: "%" }
                }
                Row {
                    title: JD.tr("Никогда не включать")
                    subtitle: JD.tr("Слова через запятую: трек с ними в названии пропускается, например lofi")
                    Field { key: "media.never" }
                }
                Row {
                    title: JD.tr("Скачанная музыка")
                    subtitle: JD.tr("Песни сохраняются и потом играют без интернета")
                    Btn { text: JD.tr("Открыть папку"); onClicked: Quickshell.execDetached(["sh", "-c", 'xdg-open "$(xdg-user-dir MUSIC)/JustDay/YouTube"']) }
                }
            }
            Note {
                text: JD.tr("Скажите или напишите: «включи песню Back in Black», «включи видео про чёрные дыры», «пауза», «следующая», «громче». ") +
                      JD.tr("Можно и списком: «включи пять песен Linkin Park».")
            }
        }
    }

    Component {
        id: buttonsPage
        ColumnLayout {
            spacing: 6
            PageTitle { title: JD.tr("Кнопки"); subtitle: win.onWin ? JD.tr("Работают в любой программе, пока запущен островок") : JD.tr("Глобальные сочетания KDE. Формат: Meta+J, Ctrl+Alt+Space, F19") }
            Group {
                visible: win.onWin
                Row { title: JD.tr("Говорить"); subtitle: JD.tr("Нажать — слушает до паузы"); Text { text: "Win+J"; color: win.t1; font.family: win.font; font.pixelSize: 13 } }
                Row { title: JD.tr("Написать"); subtitle: JD.tr("Узкий поиск программ, файлов и окон; не нашлось — уходит ассистенту"); Text { text: "Alt+Space"; color: win.t1; font.family: win.font; font.pixelSize: 13 } }
            }
            Group {
                visible: !win.onWin
                Row { title: JD.tr("Говорить"); subtitle: JD.tr("Нажать — слушает до паузы, зажать — пока держите"); Field { id: talkKey; initial: win.d.hotkeys ? win.d.hotkeys.talk : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Кнопка мыши"); subtitle: JD.tr("Вторая клавиша «говорить», например F19 с G502"); Field { id: extraKey; initial: win.d.hotkeys ? win.d.hotkeys.extra : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Отменить всё"); Field { id: cancelKey; initial: win.d.hotkeys ? win.d.hotkeys.cancel : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Написать"); subtitle: JD.tr("Поле ввода на острове; выделенный на экране текст прикрепляется сам"); Field { id: typeKey; initial: win.d.hotkeys ? win.d.hotkeys.type : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Да / разрешить"); subtitle: JD.tr("Ответить на вопрос острова, не отрываясь от клавиатуры"); Field { id: yesKey; initial: win.d.hotkeys ? win.d.hotkeys.yes : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Нет / отклонить"); Field { id: noKey; initial: win.d.hotkeys ? win.d.hotkeys.no : ""; implicitWidth: 180 } }
            }

            // Панель инструментов: те же глобальные сочетания, только открывают они окна внутри
            // острова, а не отдельные программы.
            PageTitle { visible: !win.onWin; title: JD.tr("Панель инструментов"); subtitle: JD.tr("Открывают окна прямо в острове") }
            Group {
                visible: !win.onWin
                Row { title: JD.tr("Меню приложений"); subtitle: JD.tr("Разделы, значки, поиск и кнопка питания — вместо меню KDE");
                      Field { id: menuKey; initial: win.d.hotkeys ? win.d.hotkeys.menu : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Поиск"); subtitle: JD.tr("Узкий поиск программ, файлов и окон; не нашлось — уходит ассистенту");
                      Field { id: appsKey; initial: win.d.hotkeys ? win.d.hotkeys.apps : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Буфер обмена"); subtitle: JD.tr("История скопированного; пароли в неё не попадают");
                      Field { id: clipKey; initial: win.d.hotkeys ? win.d.hotkeys.clip : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Эмодзи"); subtitle: JD.tr("Поиск по-русски, вставка в то окно, где курсор");
                      Field { id: emojiKey; initial: win.d.hotkeys ? win.d.hotkeys.emoji : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Нагрузка машины"); subtitle: JD.tr("Процессор, память, видеокарта, тяжёлые программы");
                      Field { id: loadKey; initial: win.d.hotkeys ? win.d.hotkeys.load : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Закрепить в доке"); subtitle: JD.tr("Программу активного окна; повторно — открепить. По умолчанию Meta+P");
                      Field { id: pinKey; initial: win.d.hotkeys ? win.d.hotkeys.pin : ""; implicitWidth: 180 } }
            }
            PageTitle { visible: !win.onWin; title: JD.tr("Док · Meta+1…9"); subtitle: JD.tr("Meta+N открывает N-ю программу слева направо. Забирает слоты у панели задач Plasma.") }
            Group {
                visible: !win.onWin
                Row { title: JD.tr("Док · слот 1"); subtitle: JD.tr("N-я программа слева направо (запуск или фокус)");
                      Field { id: dock1Key; initial: win.d.hotkeys ? (win.d.hotkeys.dock1 || "") : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Док · слот 2"); subtitle: JD.tr("N-я программа слева направо (запуск или фокус)");
                      Field { id: dock2Key; initial: win.d.hotkeys ? (win.d.hotkeys.dock2 || "") : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Док · слот 3"); subtitle: JD.tr("N-я программа слева направо (запуск или фокус)");
                      Field { id: dock3Key; initial: win.d.hotkeys ? (win.d.hotkeys.dock3 || "") : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Док · слот 4"); subtitle: JD.tr("N-я программа слева направо (запуск или фокус)");
                      Field { id: dock4Key; initial: win.d.hotkeys ? (win.d.hotkeys.dock4 || "") : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Док · слот 5"); subtitle: JD.tr("N-я программа слева направо (запуск или фокус)");
                      Field { id: dock5Key; initial: win.d.hotkeys ? (win.d.hotkeys.dock5 || "") : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Док · слот 6"); subtitle: JD.tr("N-я программа слева направо (запуск или фокус)");
                      Field { id: dock6Key; initial: win.d.hotkeys ? (win.d.hotkeys.dock6 || "") : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Док · слот 7"); subtitle: JD.tr("N-я программа слева направо (запуск или фокус)");
                      Field { id: dock7Key; initial: win.d.hotkeys ? (win.d.hotkeys.dock7 || "") : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Док · слот 8"); subtitle: JD.tr("N-я программа слева направо (запуск или фокус)");
                      Field { id: dock8Key; initial: win.d.hotkeys ? (win.d.hotkeys.dock8 || "") : ""; implicitWidth: 180 } }
                Row { title: JD.tr("Док · слот 9"); subtitle: JD.tr("N-я программа слева направо (запуск или фокус)");
                      Field { id: dock9Key; initial: win.d.hotkeys ? (win.d.hotkeys.dock9 || "") : ""; implicitWidth: 180 } }
                Row {
                    title: ""
                    Btn {
                        text: JD.tr("Применить")
                        primary: true
                        onClicked: win.run(["hotkey", "set", "--talk", talkKey.text, "--extra", extraKey.text, "--cancel", cancelKey.text,
                                            "--type", typeKey.text, "--yes", yesKey.text, "--no", noKey.text,
                                            "--apps", appsKey.text, "--clip", clipKey.text, "--emoji", emojiKey.text,
                                            "--load", loadKey.text, "--menu", menuKey.text, "--pin", pinKey.text,
                                            "--dock1", dock1Key.text,
                                            "--dock2", dock2Key.text,
                                            "--dock3", dock3Key.text,
                                            "--dock4", dock4Key.text,
                                            "--dock5", dock5Key.text,
                                            "--dock6", dock6Key.text,
                                            "--dock7", dock7Key.text,
                                            "--dock8", dock8Key.text,
                                            "--dock9", dock9Key.text],
                                           r => win.notify(r.ok ? JD.tr("Сочетания обновлены") : JD.tr("Не получилось")))
                    }
                }
            }
            Note {
                text: (win.onWin ? "" : JD.tr("<b>Кнопка на мыши Logitech (G502 и др.)</b>: назначьте ей клавишу F19 через libratbag, например<br>") +
                      JD.tr("<tt>ratbagctl &lt;мышь&gt; profile 0 button 5 action set key KEY_F19</tt>. F13 не подходит: в KDE она открывает Системные настройки.<br><br>") +
                      JD.tr("<b>Пустое поле</b> снимает сочетание совсем.<br><br>") +
                      JD.tr("<b>Клавиша Windows</b> по умолчанию открывает меню JustDay (<tt>Meta</tt>), а не лаунчер Plasma: JustDay забирает её при установке. ") +
                      JD.tr("Вернуть лаунчеру KDE — очистите поле «Меню приложений» или «По умолчанию» в Параметрах системы → Комбинации клавиш. ") +
                      JD.tr("Закрепить в доке — <tt>Meta+P</tt>. <tt>Meta+1…9</tt> — слоты дока (не панель задач Plasma).<br><br>") +
                      JD.tr("<b>Двойное нажатие</b> кнопки «говорить» отменяет всё — промежуток настраивается в разделе «Голос и звук».<br><br>")) +
                      JD.tr("<b>В поле ввода</b>: Enter — отправить, Shift+Enter — новая строка, ↑/↓ — прошлые просьбы, Tab — подсказка команды, Esc — закрыть. Начните с <tt>/</tt>, чтобы увидеть быстрые команды. Пустое поле убрать выделенный текст: Backspace.")
            }
        }
    }

    Component {
        id: modelPage
        ColumnLayout {
            id: mp
            spacing: 6
            property var models: win.d.models || ({ current: {}, providers: [] })
            property string provider: models.current.provider || "claude"
            property var info: (models.providers || []).find(p => p.id === mp.provider) || ({})
            PageTitle { title: JD.tr("Модель"); subtitle: JD.tr("Какая нейросеть думает. Память, навыки и инструменты общие для всех") }
            // Без Claude Code отвечают бесплатные модели, а вписать их ключи можно было только в знакомстве:
            // страница предлагала подписку и провайдеров, которых на этой машине нет.
            Component.onCompleted: if (win.noClaude) JD.send({ cmd: "free_key" })
            Group {
                visible: win.noClaude
                Repeater {
                    model: JD.freeProviders
                    Row {
                        id: freeRow
                        required property var modelData
                        title: modelData.name + (modelData.has ? "  ✓" : "")
                        subtitle: JD.tr(modelData.note)
                        RowLayout {
                            spacing: 8
                            Btn { text: JD.tr("Взять ключ ↗"); onClicked: JD.openExternal(freeRow.modelData.keys) }
                            Field { id: freeKey; echoMode: TextInput.Password; implicitWidth: 180; placeholderText: freeRow.modelData.has ? "••••••••" : JD.tr("вставьте ключ"); onAccepted: freeSave.clicked() }
                            Btn {
                                id: freeSave
                                property bool busy_: false
                                text: busy_ ? JD.tr("проверяю…") : JD.tr("Сохранить")
                                primary: true
                                enabled: !!freeKey.text && !busy_
                                onClicked: {
                                    if (!freeKey.text) return
                                    busy_ = true
                                    JD.send({ cmd: "free_key", id: freeRow.modelData.id, key: freeKey.text })
                                    freeKey.text = ""
                                }
                                Connections {
                                    target: JD
                                    function onFreeResultChanged() {
                                        if (!freeSave.busy_ || JD.freeResult.id !== freeRow.modelData.id) return
                                        freeSave.busy_ = false
                                        win.notify(JD.freeResult.ok ? JD.tr("Ключ сохранён") : JD.freeResult.error || JD.tr("Не получилось"))
                                    }
                                }
                            }
                        }
                    }
                }
                Row {
                    title: JD.tr("Подписка Claude")
                    subtitle: JD.tr("Поставится Claude Code и попросит войти. После входа думать будет Claude, а здесь появятся его настройки")
                    Btn { text: JD.tr("Подключить"); onClicked: JD.send({ cmd: "terminal_run", what: "claude_login" }) }
                }
            }
            Note {
                visible: win.noClaude
                text: JD.tr("Ключи хранятся в «Диспетчере учётных данных» Windows. Если один сервис упрётся в лимит, ответит другой. Текст просьб уходит тому, чей ключ отвечает.")
            }
            Group {
                visible: !win.noClaude
                Row {
                    title: JD.tr("Провайдер")
                    subtitle: mp.info.desc || ""
                    Segmented {
                        options: [{ value: "claude", label: "Claude" }, { value: "ollama", label: JD.tr("Локальная") }, { value: "ollama_cloud", label: "Ollama Cloud" },
                                  { value: "openrouter", label: "OpenRouter" }, { value: "deepseek", label: "DeepSeek" }, { value: "custom", label: JD.tr("Свой адрес") }]
                        current: mp.provider
                        onPicked: v => {
                            mp.provider = v
                            const info = (mp.models.providers || []).find(p => p.id === v) || {}
                            const suggested = (v === "ollama" && win.d.local_models && win.d.local_models.length) ? win.d.local_models[0] : ((info.suggested || [])[0] || "")
                            if (suggested) win.set("brain.model", suggested)
                            win.set("brain.provider", v)
                        }
                    }
                }
                Row {
                    title: JD.tr("Модель")
                    subtitle: JD.tr("Можно ввести любое название модели провайдера")
                    RowLayout {
                        spacing: 8
                        Choice {
                            implicitWidth: 240
                            options: (mp.provider === "ollama" ? (win.d.local_models || []) : (mp.info.suggested || [])).map(m => ({ value: m, label: m }))
                            currentIndex: Math.max(0, options.findIndex(o => o.value === win.get("brain.model")))
                            onActivated: i => { win.set("brain.model", options[i].value); modelField.text = options[i].value }
                        }
                        Field { id: modelField; key: "brain.model"; implicitWidth: 200 }
                    }
                }
                Row {
                    visible: !!mp.info.needs_key
                    title: JD.tr("API-ключ")
                    subtitle: mp.info.has_key ? JD.tr("Ключ сохранён в связке ключей") : (Qt.platform.os === "windows" ? JD.tr("Хранится в «Диспетчере учётных данных» Windows, не в файлах") : JD.tr("Хранится в KWallet / GNOME Keyring, не в файлах"))
                    SecretField { secret: mp.provider; has: !!mp.info.has_key; restarts: true }
                }
                Row {
                    // 17.1: чужому человеку (и на Windows) вход в Claude нужен первым делом, а `claude auth login`
                    // в терминале он сам не найдёт.
                    visible: mp.provider === "claude" && mp.info.claude_login !== undefined
                    title: JD.tr("Аккаунт Claude")
                    subtitle: mp.info.claude_login ? JD.tr("Вход выполнен")
                            : mp.info.claude_login === false ? JD.tr("Войдите подпиской Claude или ключом Anthropic")
                            : JD.tr("Claude Code не найден")
                    RowLayout {
                        spacing: 8
                        Btn {
                            visible: mp.info.claude_login === false
                            text: JD.tr("Войти"); primary: true
                            onClicked: JD.send({ cmd: "terminal_run", what: "claude_login" })
                        }
                        Btn { glyph: "refresh-cw"; text: JD.tr("Проверить"); onClicked: win.reload() }
                    }
                }
                Row {
                    id: ollama
                    visible: !!mp.info.account
                    readonly property var acc: mp.info.account || ({})
                    title: JD.tr("Аккаунт Ollama")
                    subtitle: acc.signed_in ? JD.tr("Вход выполнен") + (acc.user ? ": " + acc.user : "")
                            : acc.error ? acc.error : JD.tr("Нужен бесплатный аккаунт на ollama.com — карта не нужна")
                    RowLayout {
                        spacing: 8
                        Btn {
                            visible: !ollama.acc.signed_in && !!ollama.acc.signin_url
                            text: JD.tr("Войти"); primary: true
                            onClicked: JD.openExternal(ollama.acc.signin_url)
                        }
                        Btn {
                            visible: !ollama.acc.signed_in && !!ollama.acc.signin_url
                            glyph: "copy"
                            text: JD.tr("Скопировать ссылку")
                            onClicked: {
                                Quickshell.execDetached(["wl-copy", ollama.acc.signin_url])
                                win.notify(JD.tr("Ссылка скопирована"))
                            }
                        }
                        Btn { glyph: "refresh-cw"; text: JD.tr("Проверить"); onClicked: win.reload() }
                    }
                    Row {
                        visible: !ollama.acc.signed_in && !!ollama.acc.signin_url
                        title: JD.tr("Ссылка для входа")
                        subtitle: ollama.acc.signin_url || ""
                        RowLayout {
                            Btn {
                                glyph: "copy"
                                text: JD.tr("Скопировать")
                                onClicked: {
                                    Quickshell.execDetached(["wl-copy", ollama.acc.signin_url])
                                    win.notify(JD.tr("Ссылка скопирована"))
                                }
                            }
                        }
                    }
                }
                Row { visible: mp.provider === "custom"; title: JD.tr("Адрес API"); subtitle: JD.tr("Anthropic-совместимый, например LiteLLM"); Field { key: "brain.base_url"; placeholderText: "http://127.0.0.1:4000" } }
                Row {
                    visible: mp.provider === "claude"
                    title: JD.tr("Модель под задачу")
                    subtitle: JD.tr("Лёгкая по умолчанию, сильная — когда задача того стоит. Решает местная модель, она стоит ноль")
                    Toggle { checked: win.get("brain.auto_model") !== false; onToggled: v => win.set("brain.auto_model", v) }
                }
                Row {
                    visible: mp.provider === "claude" && win.get("brain.auto_model") !== false
                    title: JD.tr("Лёгкая модель")
                    Choice {
                        key: "brain.light_model"
                        options: [{ value: "haiku", label: "Haiku" }, { value: "sonnet", label: "Sonnet" }]
                    }
                }
                Row {
                    visible: mp.provider === "claude" && win.get("brain.auto_model") !== false
                    title: JD.tr("Сильная модель")
                    Choice {
                        key: "brain.strong_model"
                        options: [{ value: "sonnet", label: "Sonnet" }, { value: "opus", label: "Opus" }]
                    }
                }
                Row {
                    visible: mp.provider === "claude" && win.get("brain.auto_model") !== false
                    title: JD.tr("Крошечная модель для мелочей")
                    subtitle: JD.tr("«Который час», «как дела» — такое не стоит и лёгкой облачной модели. Имя местной модели, например qwen3:0.6b. Пусто — не использовать")
                    Field { key: "brain.tiny_model"; placeholderText: "qwen3:0.6b" }
                }
                Row {
                    title: JD.tr("Когда кончится лимит")
                    subtitle: JD.tr("Перейти к следующему, у кого есть ключ, и сказать об этом. Пусто — честно ждать")
                    Field { key: "brain.fallbacks"; placeholderText: "openrouter, ollama" }
                }
                Row {
                    fine: true
                    title: JD.tr("Через сколько начать проверять")
                    subtitle: JD.tr("Не раньше этого времени ассистент начнёт спрашивать верхнего, вернулся ли лимит. 0 — не возвращаться самому")
                    SSlider { key: "brain.fallback_back_after_hours"; from: 0; to: 24; step: 1; decimals: 0; unit: JD.tr(" ч") }
                }
                Row {
                    fine: true
                    title: JD.tr("Как часто спрашивать")
                    subtitle: JD.tr("Один крошечный вопрос, не разговор. Ответил — поднимаемся обратно, молчит — работаем дальше там, где работаем")
                    SSlider { key: "brain.fallback_check_minutes"; from: 5; to: 120; step: 5; decimals: 0; unit: JD.tr(" мин") }
                }
                Row {
                    visible: mp.provider === "claude"
                    title: JD.tr("Сколько думать")
                    subtitle: JD.tr("Больше — умнее, но медленнее")
                    Segmented {
                        options: [{ value: "low", label: JD.tr("Быстро") }, { value: "medium", label: JD.tr("Средне") }, { value: "high", label: JD.tr("Глубоко") }]
                        current: win.get("brain.effort")
                        onPicked: v => win.set("brain.effort", v)
                    }
                }
            }
            Note {
                visible: !win.noClaude
                text: mp.provider === "claude" ? JD.tr("Используются лимиты вашей подписки Claude. Вход: команда <tt>claude</tt>, затем /login.")
                    : mp.provider === "ollama_cloud" ? JD.tr("Большие открытые модели бесплатно: нажмите «Войти», создайте аккаунт на ollama.com и подтвердите подключение этого компьютера, затем «Проверить» и «Перезапустить». Лимиты бесплатного плана сбрасываются каждые 5 часов и раз в неделю. Запросы (ваши фразы и снимки экрана) обрабатываются на серверах Ollama; почта и календарь всё равно остаются локальными.")
                    : mp.provider === "ollama" ? JD.tr("Всё на вашей видеокарте, ничего не уходит в интернет. Модель слабее Claude в сложных действиях с окнами.")
                    : mp.provider === "openrouter" ? JD.tr("Модели с суффиксом :free и openrouter/free бесплатны: 50 запросов в день (одна просьба — несколько запросов), 1000 — если однажды пополнить счёт на $10. Ключ бесплатный: <a href='https://openrouter.ai/keys'>openrouter.ai/keys</a>")
                    : mp.provider === "deepseek" ? JD.tr("Ключ: <a href='https://platform.deepseek.com/api_keys'>platform.deepseek.com</a>")
                    : JD.tr("Любой сервер с Anthropic Messages API. Для провайдеров только с OpenAI API поставьте LiteLLM.")
            }
        }
    }

    Component {
        id: mailPage
        ColumnLayout {
            id: mlp
            spacing: 6
            property bool connecting: false
            property string status: win.get("mail.address") ? (win.d.mail_password ? JD.tr("Подключена: ") + win.get("mail.address") : JD.tr("Нет пароля приложения")) : JD.tr("Не подключена")
            PageTitle { title: JD.tr("Почта и календарь"); subtitle: JD.tr("Письма и события обрабатываются на этом компьютере — в облако ничего не уходит") }
            Note {
                Layout.bottomMargin: 6
                text: JD.tr("<b>Почему «пароль приложения», а не вход через Google?</b> Это не пароль от аккаунта, а отдельный ключ только для почты (IMAP/SMTP), как у Thunderbird. ") +
                      (win.onWin ? JD.tr("Он хранится в «Диспетчере учётных данных» Windows на этом компьютере и передаётся только серверу Google. Отозвать можно в любой момент на странице паролей приложений — остальной аккаунт он не открывает. ") : JD.tr("Он хранится в связке ключей KDE на этом компьютере и передаётся только серверу Google. Отозвать можно в любой момент на странице паролей приложений — остальной аккаунт он не открывает. ")) +
                      JD.tr("Кнопка «Войти через Google» требует, чтобы у приложения была проверенная Google регистрация — у открытого проекта её пока нет.")
            }
            Note {
                visible: win.onWin
                Layout.bottomMargin: 6
                text: JD.tr("Читает и пересказывает письма модель на этом компьютере: для этого нужна <a href='https://ollama.com'>Ollama</a>. Без неё работают уведомления о новых письмах и коды из них.")
            }
            Group {
                Row { title: JD.tr("Состояние"); subtitle: mlp.status; Glyph { name: win.get("mail.address") && win.d.mail_password ? "check" : "circle-alert"; size: 18 } }
                Row { title: JD.tr("Адрес Gmail"); Field { id: mailAddr; initial: win.get("mail.address") || ""; placeholderText: "you@gmail.com" } }
                Row { title: JD.tr("Пароль приложения"); subtitle: JD.tr("16 символов, не основной пароль"); Field { id: mailPw; echoMode: TextInput.Password; placeholderText: win.d.mail_password ? "••••••••" : "xxxx xxxx xxxx xxxx" } }
                Row {
                    title: ""
                    Btn {
                        text: mlp.connecting ? JD.tr("Проверяю…") : JD.tr("Подключить")
                        primary: true
                        busy: mlp.connecting
                        enabled: !!mailAddr.text.trim() && (!!mailPw.text || win.d.mail_password)
                        onClicked: {
                            mlp.connecting = true
                            win.run(["mail", "setup", "--address", mailAddr.text.trim()], r => {
                                mlp.connecting = false
                                win.notify(r.ok ? JD.tr("Почта подключена: во входящих ") + r.inbox : JD.tr("Не удалось войти: ") + (r.error || ""))
                                mailPw.text = ""
                                win.reload()
                            }, { JUSTDAY_SECRET: mailPw.text })
                        }
                    }
                }
            }
            Guide {
                title: JD.tr("Как подключить Gmail — по шагам (2 минуты)")
                open: !win.get("mail.address")
                steps: [
                    JD.tr("Включите двухэтапную аутентификацию, если её ещё нет: <a href='https://myaccount.google.com/signinoptions/twosv'>myaccount.google.com → Безопасность → Двухэтапная аутентификация</a>. Без неё Google не даст создать пароль приложения."),
                    JD.tr("Откройте <a href='https://myaccount.google.com/apppasswords'>myaccount.google.com/apppasswords</a> и войдите в аккаунт."),
                    JD.tr("В поле «Название приложения» напишите <b>JustDay</b> и нажмите «Создать»."),
                    JD.tr("Google покажет пароль из 16 букв в жёлтой рамке. Скопируйте его (пробелы можно оставить). Он показывается один раз."),
                    JD.tr("Вставьте свой адрес Gmail и этот пароль в поля выше и нажмите «Подключить». Если всё верно, внизу появится «Почта подключена» и число писем во входящих."),
                    JD.tr("Проверьте голосом: «проверь почту». Письма читает и пересказывает локальная модель, в облако они не уходят."),
                    JD.tr("Не работает? «Неверный пароль» — создайте новый пароль приложения (старый нельзя посмотреть второй раз). IMAP в Gmail сейчас всегда включён, отдельно его включать не нужно. Отключить доступ: удалите пароль «JustDay» на той же странице.")
                ]
            }

            GroupTitle { text: JD.tr("КАЛЕНДАРЬ") }
            Group {
                id: calGroup
                property bool busy: false
                Row { title: JD.tr("Состояние"); subtitle: win.d.calendar ? JD.tr("Подключено календарей: ") + win.d.calendar : JD.tr("Не подключён"); Glyph { name: win.d.calendar ? "check" : "circle-alert"; size: 18 } }
                Row {
                    title: JD.tr("Ссылка iCal")
                    subtitle: JD.tr("Google Календарь → Настройки → ваш календарь → «Закрытый адрес в формате iCal». Только чтение, без пароля")
                    Field { id: calUrl; echoMode: TextInput.Password; placeholderText: win.d.calendar ? JD.tr("добавить ещё одну ссылку…") : "https://calendar.google.com/…/basic.ics"; implicitWidth: 260 }
                }
                Row {
                    title: ""
                    RowLayout {
                        spacing: 8
                        Btn {
                            visible: !!win.d.calendar
                            text: JD.tr("Отключить все"); danger: true
                            onClicked: win.run(["calendar", "forget"], () => { win.notify(JD.tr("Календари отключены")); win.reload() })
                        }
                        Btn {
                            text: calGroup.busy ? JD.tr("Проверяю…") : JD.tr("Подключить"); primary: true; busy: calGroup.busy; enabled: !!calUrl.text.trim()
                            onClicked: {
                                calGroup.busy = true
                                win.run(["calendar", "setup"], r => { calGroup.busy = false; win.notify(r.ok ? JD.tr("Календарь подключён: сегодня событий ") + r.today : JD.tr("Не получилось: ") + (r.error || "")); calUrl.text = ""; win.reload() },
                                        { JUSTDAY_SECRET: calUrl.text.trim() })
                            }
                        }
                    }
                }
            }
            Guide {
                title: JD.tr("Как подключить Google Календарь — по шагам")
                open: !win.d.calendar
                steps: [
                    JD.tr("Откройте <a href='https://calendar.google.com/calendar/r/settings'>calendar.google.com → Настройки</a> на компьютере (в телефонном приложении этого пункта нет)."),
                    JD.tr("Слева в разделе «Настройки моих календарей» нажмите на нужный календарь (обычно он называется вашим именем)."),
                    JD.tr("Прокрутите вниз до блока «Интеграция календаря» и найдите «<b>Закрытый адрес в формате iCal</b>» (не «Общедоступный»). Нажмите на значок копирования; Google может попросить подтвердить."),
                    JD.tr("Вставьте ссылку (она заканчивается на <b>basic.ics</b>) в поле «Ссылка iCal» выше и нажмите «Подключить». Появится «Календарь подключён» и число событий на сегодня."),
                    JD.tr("Несколько календарей (работа, семья): повторите шаги для каждого — ссылки добавляются, а не заменяют друг друга."),
                    JD.tr("Спросите: «что у меня сегодня?», «какие встречи завтра?». За 2 часа до события оно появится на острове при наведении."),
                    win.onWin ? JD.tr("Ссылка даёт только чтение и хранится в «Диспетчере учётных данных» Windows. Если она утекла — там же в настройках Google нажмите «Сбросить», старая перестанет работать.") : JD.tr("Ссылка даёт только чтение и хранится в связке ключей KDE. Если она утекла — там же в настройках Google нажмите «Сбросить», старая перестанет работать.")
                ]
            }

            GroupTitle { text: JD.tr("ПОВЕДЕНИЕ") }
            Group {
                Row { title: JD.tr("Сообщать о новых письмах"); subtitle: JD.tr("«Новое письмо от …» голосом и на острове"); Toggle { checked: !!win.get("mail.announce"); onToggled: v => win.set("mail.announce", v) } }
                Row { title: JD.tr("Проверять каждые"); SSlider { key: "mail.poll_seconds"; from: 60; to: 900; step: 60; decimals: 0; unit: JD.tr(" с") } }
                Row { title: JD.tr("Что считать важным"); subtitle: JD.tr("Поисковый запрос Gmail"); Field { key: "mail.query"; implicitWidth: 300 } }
            }
        }
    }

    Component {
        id: peoplePage
        ColumnLayout {
            id: pp
            spacing: 6
            property var people: []
            function refresh() { win.run(["contacts", "list"], v => pp.people = Array.isArray(v) ? v : []) }
            Component.onCompleted: refresh()
            PageTitle { title: JD.tr("Люди"); subtitle: JD.tr("Записная книжка, которую ассистент пополняет сам: кто есть кто и как с кем связываться") }
            Group {
                Row { visible: pp.people.length === 0; title: JD.tr("Пока пусто"); subtitle: JD.tr("Скажите, например: «напиши маме» — он спросит, как с ней связаться, и запомнит") }
                Repeater {
                    model: pp.people
                    Row {
                        required property var modelData
                        title: modelData.name + (modelData.aliases && modelData.aliases.length ? "  ·  " + modelData.aliases.join(", ") : "")
                        subtitle: [modelData.email ? JD.tr("почта ") + modelData.email : "", modelData.discord ? "Discord " + modelData.discord : "",
                                   modelData.telegram ? "Telegram " + modelData.telegram : "", modelData.whatsapp ? "WhatsApp " + modelData.whatsapp : "",
                                   modelData.preferred ? JD.tr("обычно через ") + modelData.preferred : "", modelData.note || ""].filter(x => x).join("  ·  ")
                        Btn { glyph: "trash"; text: ""; implicitWidth: 34; danger: true; onClicked: win.run(["contacts", "forget", modelData.name], () => pp.refresh()) }
                    }
                }
            }
            GroupTitle { text: JD.tr("ДОБАВИТЬ ИЛИ ИЗМЕНИТЬ") }
            Group {
                Row { title: JD.tr("Имя"); Field { id: cName; placeholderText: JD.tr("Мама") } }
                Row { title: JD.tr("Как вы его называете"); subtitle: JD.tr("Через запятую"); Field { id: cAliases; placeholderText: JD.tr("мама, мамуля") } }
                Row { title: JD.tr("Почта"); Field { id: cEmail; placeholderText: "name@example.com" } }
                Row { title: "Discord / Telegram / WhatsApp"; RowLayout { spacing: 6; Field { id: cDiscord; placeholderText: "Discord"; implicitWidth: 110 } Field { id: cTelegram; placeholderText: "Telegram"; implicitWidth: 110 } Field { id: cWhatsapp; placeholderText: "WhatsApp"; implicitWidth: 110 } } }
                Row {
                    title: JD.tr("Обычно связываться через")
                    Choice { id: cPreferred; options: [{ value: "", label: "—" }, { value: "discord", label: "Discord" }, { value: "telegram", label: "Telegram" }, { value: "whatsapp", label: "WhatsApp" }, { value: "email", label: JD.tr("Почта") }, { value: "phone", label: JD.tr("Телефон") }] }
                }
                Row { title: JD.tr("Заметка"); subtitle: JD.tr("Например: «живёт в Польше»"); Field { id: cNote; implicitWidth: 300 } }
                Row {
                    title: ""
                    Btn {
                        text: JD.tr("Сохранить")
                        primary: true
                        enabled: !!cName.text.trim()
                        onClicked: {
                            const args = ["contacts", "set", cName.text.trim()]
                            const add = (k, v) => { if (v) args.push(k + "=" + v) }
                            add("aliases", cAliases.text.trim()); add("email", cEmail.text.trim()); add("discord", cDiscord.text.trim())
                            add("telegram", cTelegram.text.trim()); add("whatsapp", cWhatsapp.text.trim())
                            add("preferred", cPreferred.options[cPreferred.currentIndex].value); add("note", cNote.text.trim())
                            win.run(args, () => { pp.refresh(); win.notify(JD.tr("Сохранено")); [cName, cAliases, cEmail, cDiscord, cTelegram, cWhatsapp, cNote].forEach(f => f.text = "") })
                        }
                    }
                }
            }
        }
    }

    Component {
        id: cyclePage
        ColumnLayout {
            id: cyc
            spacing: 6
            property var cycle: win.get("cycle") || ({ enabled: false, steps: [] })
            property string logText: ""
            property string running: ""
            property int editing: -1

            function editStep(index, field, value) {
                if (cyc.editing >= 0 || cyc.running) return
                cyc.editing = index
                win.run(["cycle", "edit", String(index), field, String(value)], result => {
                    cyc.editing = -1
                    if (result && Array.isArray(result.steps)) {
                        cyc.cycle = Object.assign({}, cyc.cycle, { steps: result.steps })
                        win.notify(result.reload && result.reload.ok === false
                            ? JD.tr("Сохранено; вступит в силу после запуска JustDay")
                            : JD.tr("Шаг обновлён"))
                        win.reload()
                    } else {
                        win.notify(JD.tr("Не удалось сохранить шаг"))
                    }
                })
            }

            function refreshLog() {
                win.run(["cycle", "log"], r => cyc.logText = typeof r === "string" ? r : "")
            }
            Component.onCompleted: refreshLog()

            PageTitle {
                title: JD.tr("Цикл ассистента")
                subtitle: JD.tr("Пока вы заняты другим, JustDay выполняет выбранные шаги по расписанию. Запускайте только безопасные команды: цикл не спрашивает подтверждений.")
            }
            Group {
                Row {
                    title: JD.tr("Выполнять цикл")
                    subtitle: cyc.cycle.enabled ? JD.tr("Шаги запускаются, когда ассистент свободен") : JD.tr("Автоматический запуск выключен")
                    Toggle { checked: !!cyc.cycle.enabled; onToggled: value => { win.set("cycle.enabled", value); cyc.cycle = win.get("cycle") } }
                }
            }
            GroupTitle { text: JD.tr("ШАГИ") }
            Group {
                Row { visible: !cyc.cycle.steps || cyc.cycle.steps.length === 0; title: JD.tr("Шагов пока нет"); subtitle: JD.tr("Добавьте [[cycle.steps]] в config.toml") }
                Repeater {
                    model: cyc.cycle.steps || []
                    Row {
                        id: cycleStep
                        required property var modelData
                        required property int index
                        title: cycleStep.modelData.name || JD.tr("Без названия")
                        subtitle: (cycleStep.modelData.at ? JD.tr("Каждый день в ") + cycleStep.modelData.at : JD.tr("Каждые ") + (cycleStep.modelData.every_hours || 24) + JD.tr(" ч"))
                                  + (cycleStep.modelData.away ? " · " + JD.tr("только когда вас нет") : "")
                                  + "\n" + (cycleStep.modelData.run || "")
                        RowLayout {
                            spacing: 5
                            Toggle {
                                checked: cycleStep.modelData.on !== false
                                enabled: cyc.editing < 0 && !cyc.running
                                onToggled: value => cyc.editStep(cycleStep.index, "on", value)
                            }
                            Text { text: JD.tr("Вкл."); color: win.t2; font.family: win.font; font.pixelSize: 11 }
                            Toggle {
                                checked: !!cycleStep.modelData.away
                                enabled: cyc.editing < 0 && !cyc.running
                                onToggled: value => cyc.editStep(cycleStep.index, "away", value)
                            }
                            Text { text: JD.tr("Когда меня нет"); color: win.t2; font.family: win.font; font.pixelSize: 11 }
                            Field {
                                id: scheduleField
                                implicitWidth: 86
                                placeholderText: cycleStep.modelData.at ? "ЧЧ:ММ" : JD.tr("часы")
                                initial: cycleStep.modelData.at || String(cycleStep.modelData.every_hours || 24)
                                enabled: cyc.editing < 0 && !cyc.running
                                onAccepted: cyc.editStep(cycleStep.index, cycleStep.modelData.at ? "at" : "every_hours", text.trim())
                            }
                            Btn {
                                text: JD.tr("Сохранить")
                                enabled: cyc.editing < 0 && !cyc.running
                                onClicked: cyc.editStep(cycleStep.index, cycleStep.modelData.at ? "at" : "every_hours", scheduleField.text.trim())
                            }
                            Btn {
                                glyph: "chevron-up"
                                text: ""
                                implicitWidth: 32
                                enabled: cycleStep.index > 0 && cyc.editing < 0 && !cyc.running
                                onClicked: cyc.editStep(cycleStep.index, "order", "up")
                            }
                            Btn {
                                glyph: "chevron-down"
                                text: ""
                                implicitWidth: 32
                                enabled: cycleStep.index < cyc.cycle.steps.length - 1 && cyc.editing < 0 && !cyc.running
                                onClicked: cyc.editStep(cycleStep.index, "order", "down")
                            }
                            Btn {
                                text: cyc.running === cycleStep.modelData.name ? JD.tr("Запускаю…") : JD.tr("Выполнить")
                                enabled: cyc.editing < 0 && !cyc.running && !!cycleStep.modelData.run
                                onClicked: {
                                    cyc.running = cycleStep.modelData.name
                                    win.run(["cycle", "run", cycleStep.modelData.name], r => {
                                        cyc.running = ""
                                        win.notify(r && r.__failed ? JD.tr("Шаг завершился с ошибкой") : JD.tr("Шаг выполнен"))
                                        cyc.refreshLog()
                                    })
                                }
                            }
                        }
                    }
                }
            }
            GroupTitle { text: JD.tr("ПОСЛЕДНИЕ ЗАПУСКИ") }
            Group {
                Item {
                    Layout.fillWidth: true
                    Layout.preferredWidth: cyc.width
                    implicitHeight: cycleLog.implicitHeight + 24
                    Text {
                        id: cycleLog
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                        text: cyc.logText.trim() ? cyc.logText.trim() : JD.tr("Запусков пока нет")
                        // Журнал пишет модель, читавшая сайты: в AutoText её `<img src=http…>` ушёл бы
                        // запросом наружу сам, едва откроешь настройки. Проверено опытом.
                        textFormat: Text.PlainText
                        color: win.t1
                        font.family: win.font
                        font.pixelSize: 12
                        wrapMode: Text.Wrap
                    }
                }
                Row {
                    title: JD.tr("Обновить журнал")
                    Btn { text: JD.tr("Обновить"); onClicked: cyc.refreshLog() }
                }
            }
        }
    }

    Component {
        id: memoryPage
        ColumnLayout {
            id: memp
            spacing: 6
            property var mem: win.d.memory || ({ files: [] })
            property string editing: ""      // file being edited
            property string header: ""       // its frontmatter, kept as is
            property string body: ""         // text loaded into the editor
            property bool profileOpen: false
            property string profile: ""

            function open(file) {
                if (editing === file) { editing = ""; return }
                win.run(["memory", "read", file], r => {
                    const t = r.text || ""
                    const m = t.match(/^(---\n[\s\S]*?\n---\n)([\s\S]*)$/)
                    memp.header = m ? m[1] : ""
                    memp.body = (m ? m[2] : t).trim()
                    memp.editing = file
                })
            }

            PageTitle { title: JD.tr("Память"); subtitle: JD.tr("Что ассистент запомнил о вас. Хранится в файлах и одинакова для любой модели. Нажмите на заметку, чтобы изменить") }
            Group {
                Row { visible: memp.mem.files.length === 0; title: JD.tr("Пока пусто"); subtitle: JD.tr("Скажите «запомни, что…» или добавьте заметку ниже") }
                Repeater {
                    model: memp.mem.files
                    ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        Layout.preferredWidth: memp.width
                        spacing: 0
                        Row {
                            title: modelData.description || modelData.name
                            subtitle: memp.editing === modelData.file ? JD.tr("Редактирование") : modelData.body.replace(/\*\*/g, "").split("\n").filter(l => l.trim()).slice(0, 2).join(" ").slice(0, 220)
                            RowLayout {
                                spacing: 6
                                Btn { glyph: memp.editing === modelData.file ? "chevron-up" : "file-text"; text: memp.editing === modelData.file ? JD.tr("Свернуть") : JD.tr("Изменить"); onClicked: memp.open(modelData.file) }
                                Btn { glyph: "trash"; text: ""; implicitWidth: 34; danger: true; onClicked: win.run(["memory", "forget", modelData.file], () => { win.notify(JD.tr("Забыто (в корзине)")); memp.editing = ""; win.reload() }) }
                            }
                        }
                        Item {
                            visible: memp.editing === modelData.file
                            Layout.fillWidth: true
                            Layout.preferredWidth: memp.width
                            implicitHeight: visible ? 230 : 0
                            Behavior on implicitHeight { enabled: JD.animOn; NumberAnimation { duration: JD.durBase; easing.type: JD.easeOut } }
                            Rectangle {
                                anchors { fill: parent; leftMargin: 16; rightMargin: 14; bottomMargin: 48 }
                                radius: 8
                                color: win.field
                                Flickable {
                                    id: editFlick
                                    anchors.fill: parent
                                    clip: true
                                    contentHeight: editText.implicitHeight
                                    ScrollBar.vertical: ThinBar {}
                                    TextArea {
                                        id: editText
                                        width: editFlick.width
                                        text: memp.body
                                        wrapMode: TextArea.Wrap
                                        color: win.t1
                                        font.family: win.font
                                        font.pixelSize: 13
                                        selectByMouse: true
                                        background: null
                                    }
                                }
                            }
                            Btn {
                                anchors { right: parent.right; bottom: parent.bottom; rightMargin: 14; bottomMargin: 10 }
                                text: JD.tr("Сохранить")
                                primary: true
                                onClicked: win.run(["memory", "write", modelData.file], () => { win.notify(JD.tr("Память обновлена")); memp.editing = ""; win.reload() },
                                                   { JUSTDAY_TEXT: memp.header + "\n" + editText.text.trim() + "\n" })
                            }
                        }
                    }
                }
            }

            GroupTitle { text: JD.tr("НОВАЯ ЗАМЕТКА") }
            Group {
                Row { title: JD.tr("О чём"); Field { id: noteTitle; placeholderText: JD.tr("Мой основной браузер"); implicitWidth: 300 } }
                Item {
                    Layout.fillWidth: true
                    implicitHeight: 90
                    Rectangle {
                        anchors { fill: parent; leftMargin: 16; rightMargin: 14; bottomMargin: 10 }
                        radius: 8
                        color: win.field
                        TextArea {
                            id: noteText
                            anchors.fill: parent
                            wrapMode: TextArea.Wrap
                            color: win.t1
                            placeholderText: JD.tr("Что запомнить, например: пользуюсь Helium, закладки в нём")
                            placeholderTextColor: win.t3
                            font.family: win.font
                            font.pixelSize: 13
                            background: null
                        }
                    }
                }
                Row {
                    title: ""
                    Btn {
                        text: JD.tr("Запомнить")
                        primary: true
                        enabled: !!noteTitle.text.trim() && !!noteText.text.trim()
                        onClicked: win.run(["memory", "new", noteTitle.text.trim()], () => { win.notify(JD.tr("Запомнил")); noteTitle.text = ""; noteText.text = ""; win.reload() },
                                           { JUSTDAY_TEXT: noteText.text })
                    }
                }
            }

            GroupTitle { text: JD.tr("ПРОФИЛЬ") }
            Group {
                Row {
                    title: JD.tr("Профиль пользователя и компьютера")
                    subtitle: JD.tr("CLAUDE.md: кто вы, какое у вас железо и программы. Ассистент читает его в начале каждого разговора")
                    Btn {
                        text: memp.profileOpen ? JD.tr("Свернуть") : JD.tr("Изменить")
                        glyph: memp.profileOpen ? "chevron-up" : "file-text"
                        onClicked: {
                            if (memp.profileOpen) { memp.profileOpen = false; return }
                            win.run(["memory", "read", memp.mem.profile], r => { memp.profile = r.text || ""; memp.profileOpen = true })
                        }
                    }
                }
                Item {
                    visible: memp.profileOpen
                    Layout.fillWidth: true
                    Layout.preferredWidth: memp.width
                    implicitHeight: visible ? 300 : 0
                    Rectangle {
                        anchors { fill: parent; leftMargin: 16; rightMargin: 14; bottomMargin: 48 }
                        radius: 8
                        color: win.field
                        Flickable {
                            id: profileFlick
                            anchors.fill: parent
                            clip: true
                            contentHeight: profileText.implicitHeight
                            ScrollBar.vertical: ThinBar {}
                            TextArea { id: profileText; width: profileFlick.width; text: memp.profile; wrapMode: TextArea.Wrap; color: win.t1; font.family: "monospace"; font.pixelSize: 12; selectByMouse: true; background: null }
                        }
                    }
                    Btn {
                        anchors { right: parent.right; bottom: parent.bottom; rightMargin: 14; bottomMargin: 10 }
                        text: JD.tr("Сохранить профиль")
                        primary: true
                        onClicked: win.run(["memory", "write", memp.mem.profile], () => { win.notify(JD.tr("Профиль сохранён · применится в новом разговоре")); memp.profileOpen = false },
                                           { JUSTDAY_TEXT: profileText.text })
                    }
                }
            }
            GroupTitle { text: JD.tr("РАЗМЕР") }
            Group {
                // Указатель читается в начале каждого разговора: строки — это токены каждого запроса.
                // Порог тот же, что у еженедельного «память разрослась», чтобы предупреждение не было сюрпризом.
                Row {
                    title: JD.tr("Предупреждать, когда указатель разросся")
                    subtitle: JD.tr("Сейчас строк: ") + (memp.mem.index_lines || 0) + JD.tr(". Каждая уходит модели в каждом разговоре. 0 — не предупреждать")
                    SSlider { key: "memory.warn_lines"; from: 0; to: 120; step: 5; decimals: 0; unit: JD.tr(" строк") }
                }
            }
            RowLayout {
                Layout.topMargin: 10
                spacing: 8
                Btn { glyph: "folder-open"; text: JD.tr("Открыть папку памяти"); onClicked: JD.openExternal(memp.mem.dir) }
                Btn { glyph: "rotate-ccw"; text: JD.tr("Новый разговор"); onClicked: { JD.send({ cmd: "new_session" }); win.notify(JD.tr("Разговор начат заново, память сохранена")) } }
            }
        }
    }

    Component {
        id: privacyPage
        ColumnLayout {
            spacing: 6
            PageTitle { title: JD.tr("Приватность"); subtitle: JD.tr("Что остаётся на компьютере, а что уходит в облако") }
            Group {
                Row { title: JD.tr("Только на компьютере"); subtitle: JD.tr("Звук и распознавание речи, голос, мгновенные команды, почта, ключи и пароли, журнал") ; Glyph { name: "house"; size: 18 } }
                Row { title: JD.tr("Уходит модели"); subtitle: (win.get("brain.provider") === "ollama" ? JD.tr("Ничего: модель локальная. ") : win.get("brain.provider") === "ollama_cloud" ? JD.tr("Серверам Ollama: текст просьб, память и то, что ассистент прочитал инструментами. ") : JD.tr("Текст просьб, профиль и память, то, что ассистент прочитал инструментами (команды, файлы, скриншоты). ")) + (win.noClaude ? "" : JD.tr("Телеметрия Claude Code выключена")); Glyph { name: "cloud"; size: 18 } }
            }
            GroupTitle { visible: !win.noClaude; text: JD.tr("НАСТРОЙКИ") }
            Group {
                visible: !win.noClaude
                Row { visible: !win.onWin; title: JD.tr("Метки кнопок на скриншотах"); subtitle: JD.tr("Шина доступности: точные клики в KDE/Qt-приложениях"); Toggle { checked: !!win.get("desktop.accessibility"); onToggled: v => win.set("desktop.accessibility", v) } }
                Row { visible: !win.noClaude; title: JD.tr("Управление браузером (Claude in Chrome)"); subtitle: JD.tr("Работает только с моделью Claude"); Toggle { checked: !!win.get("brain.chrome"); onToggled: v => win.set("brain.chrome", v) } }
                Row { visible: !win.noClaude; title: JD.tr("Хранение данных у Anthropic"); subtitle: JD.tr("30 дней, если обучение на ваших данных выключено"); Btn { glyph: "external-link"; text: JD.tr("Открыть"); onClicked: JD.openExternal("https://claude.ai/settings/data-privacy-controls") } }
            }
            GroupTitle { text: JD.tr("ОЧИСТКА") }
            Group {
                Row {
                    title: JD.tr("Журнал событий")
                    subtitle: JD.tr("Что вы просили и что он делал") + (win.d.memory ? " · " + win.d.memory.journal_kb + JD.tr(" КБ") : "")
                    Btn { text: confirmJ.armed ? JD.tr("Точно очистить?") : JD.tr("Очистить"); danger: true
                          property bool armed: false; id: confirmJ
                          onClicked: { if (!armed) { armed = true; return } win.run(["memory", "clear-journal"], () => { win.notify(JD.tr("Журнал в корзине")); win.reload() }); armed = false } }
                }
            }
        }
    }

    Component {
        id: diagnosticsPage
        ColumnLayout {
            id: dp
            spacing: 6
            property var results: []
            property bool checking: false
            PageTitle { title: JD.tr("Диагностика"); subtitle: JD.tr("Работают ли части JustDay") }
            Group {
                Repeater {
                    model: win.d.services || []
                    Row {
                        required property var modelData
                        title: ({ "justday.service": JD.tr("Ассистент"), "justday-ui.service": JD.tr("Остров на экране"), "justday-ollama.service": JD.tr("Локальная модель"), "justday-voice.service": JD.tr("Нейроголос") })[modelData.unit] || modelData.unit
                        subtitle: modelData.unit + " · " + modelData.state
                        Rectangle { implicitWidth: 10; implicitHeight: 10; radius: 5; color: modelData.active ? "#30d158" : "#ff453a" }
                    }
                }
            }
            RowLayout {
                Layout.topMargin: 10
                spacing: 8
                Btn { text: dp.checking ? JD.tr("Проверяю…") : JD.tr("Проверить всё"); glyph: "activity"; busy: dp.checking; primary: true
                      onClicked: { dp.checking = true; win.run(["doctor", "--json"], v => { dp.checking = false; dp.results = Array.isArray(v) ? v : [] }) } }
                Btn { glyph: "refresh-cw"; text: JD.tr("Перезапустить ассистента"); onClicked: { win.run(["restart"], () => win.reload()); win.notify(JD.tr("Перезапускаю…")) } }
                Btn { glyph: "file-text"; text: JD.tr("Журнал"); onClicked: JD.send({ cmd: "terminal_run", what: "logs" }) }
            }
            Group {
                visible: dp.results.length > 0
                Layout.topMargin: 10
                Repeater {
                    model: dp.results
                    Row {
                        required property var modelData
                        title: modelData.name
                        subtitle: modelData.detail
                        Glyph { name: modelData.ok ? "check" : "x"; size: 18 }
                    }
                }
            }
        }
    }

    // «Настроить приложение» из меню дока: своя копия ярлыка поверх системной, её видят и меню, и KDE.
    Component {
        id: appPage
        ColumnLayout {
            id: ap
            spacing: 6
            property var c: ({})
            property bool busy: false
            function load() { win.run(["app", JD.editApp], v => { ap.c = v && v.app_config ? v.app_config : {} }) }
            Component.onCompleted: load()
            BackBar {}
            PageTitle { title: ap.c.name || JD.editApp; subtitle: JD.tr("Как программа зовётся, чем выглядит и с чем запускается") }
            Text { visible: ap.c.ok === false; text: JD.tr("Ярлык этой программы не нашёлся"); color: win.t2; font.family: win.font; font.pixelSize: 13 }
            Group {
                visible: ap.c.ok === true
                Row { title: JD.tr("Имя"); Field { id: fName; initial: ap.c.name || "" } }
                Row { title: JD.tr("Значок"); subtitle: JD.tr("Имя значка из темы или путь к картинке"); Field { id: fIcon; initial: ap.c.icon || "" } }
                Row { title: JD.tr("Параметры запуска"); subtitle: JD.tr("Команда целиком: к ней можно дописать свои ключи"); Field { id: fExec; implicitWidth: 320; initial: ap.c.exec || "" } }
                Row { title: JD.tr("Запускать при входе"); Toggle { id: fAuto; checked: !!ap.c.autostart; onToggled: v => checked = v } }
            }
            RowLayout {
                visible: ap.c.ok === true
                Layout.topMargin: 10
                spacing: 8
                Btn {
                    primary: true; busy: ap.busy; text: JD.tr("Сохранить")
                    onClicked: {
                        ap.busy = true
                        const args = ["app", JD.editApp, "--set", "--name", fName.text, "--icon", fIcon.text, "--exec", fExec.text]
                        win.run(fAuto.checked ? args.concat(["--autostart"]) : args, v => {
                            ap.busy = false
                            win.notify(v && v.ok ? JD.tr("Сохранено") : JD.tr("Не сохранилось"))
                            ap.load()
                        })
                    }
                }
                Btn {
                    visible: !!ap.c.edited; text: JD.tr("Вернуть как было")
                    onClicked: win.run(["app", JD.editApp, "--reset"], () => ap.load())
                }
            }
        }
    }

    Component {
        id: aboutPage
        ColumnLayout {
            spacing: 14
            Item { implicitHeight: 20 }
            Rectangle {
                Layout.alignment: Qt.AlignHCenter
                implicitWidth: 88; implicitHeight: 88; radius: 24
                color: JD.accentBlue
                Glyph { anchors.centerIn: parent; name: "sparkles"; size: 44 }
            }
            Text { Layout.alignment: Qt.AlignHCenter; text: "JustDay"; color: win.t1; font.family: win.font; font.pixelSize: 30; font.weight: Font.Bold }
            Text { Layout.alignment: Qt.AlignHCenter; text: (Qt.platform.os === "windows" ? JD.tr("Голосовой ИИ-ассистент для Windows · версия ") : JD.tr("Голосовой ИИ-ассистент для Linux · версия ")) + (win.d.about ? win.d.about.version : ""); color: win.t2; font.family: win.font; font.pixelSize: 13 }
            Group {
                Layout.topMargin: 10
                Row { visible: !win.noClaude; title: "Claude Code"; subtitle: win.d.about ? win.d.about.claude : "" }
                Row { title: JD.tr("Отчёты о сбоях"); subtitle: JD.crashCount > 0 ? String(JD.crashCount) : JD.tr("нет"); Btn { visible: JD.crashCount > 0; text: JD.tr("Собрать архив"); onClicked: Quickshell.execDetached(["justday", "report"]) } }
                Row { title: JD.tr("Файл настроек"); subtitle: win.d.about ? win.d.about.config : ""; Btn { text: JD.tr("Открыть"); onClicked: JD.openExternal(win.d.about.config) } }
                Row { title: JD.tr("Руководство"); subtitle: JD.tr("Как всё устроено, модели, приватность, решение проблем"); Btn { glyph: "file-text"; text: JD.tr("Открыть"); onClicked: JD.openManual() } }
                Row { title: JD.tr("Лицензия"); subtitle: JD.tr("GNU GPL v3 · © 2026 0nigiris · иконки Lucide (ISC)") }
                Row { title: JD.tr("Исходный код"); subtitle: "github.com/0nigiris/JustDay"; Btn { glyph: "external-link"; text: "GitHub"; onClicked: JD.openExternal("https://github.com/0nigiris/JustDay") } }
            }
            GroupTitle { text: JD.tr("МОДУЛИ") }
            Group {
                id: modGroup
                property var list: []
                property string busyId: ""
                function load() { win.run(["module", "list"], v => { modGroup.list = v || [] }) }
                Component.onCompleted: load()
                Repeater {
                    model: modGroup.list
                    Row {
                        required property var modelData
                        title: modelData.title
                        subtitle: modelData.active ? JD.tr("работает") : JD.tr("не запущен")
                        Btn {
                            glyph: "refresh-cw"; text: modelData.id === "island" ? JD.tr("Перерисовать") : JD.tr("Перезапустить")
                            busy: modGroup.busyId === modelData.id
                            onClicked: { modGroup.busyId = modelData.id; win.run(["module", "restart", modelData.id], v => { modGroup.busyId = ""; modGroup.load() }) }
                        }
                    }
                }
            }
            GroupTitle { text: JD.tr("ЧАСТИ") }
            Group {
                id: partsGroup
                property var list: []
                property string busyId: ""
                function load() { win.run(["parts", "json"], v => { partsGroup.list = v || [] }) }
                Component.onCompleted: load()
                Connections {
                    target: JD
                    function onPartsChanged() {
                        const p = JD.parts[partsGroup.busyId]
                        if (p && !p.running) { partsGroup.busyId = ""; partsGroup.load() }
                    }
                }
                Repeater {
                    model: partsGroup.list
                    Row {
                        required property var modelData
                        title: modelData.name + " · " + modelData.size
                        readonly property string fail: (JD.parts[modelData.name] || {}).error || ""
                        subtitle: fail ? JD.tr("не встало") + ": " + fail : modelData.have ? modelData.what : modelData.what + ". " + JD.tr("Без неё: ") + modelData.without
                        Btn {
                            visible: !modelData.have
                            glyph: "download"; text: JD.tr("Поставить"); busy: partsGroup.busyId === modelData.name
                            onClicked: { partsGroup.busyId = modelData.name; JD.installParts([modelData.name]) }
                        }
                    }
                }
            }
            GroupTitle { visible: !win.noClaude; text: JD.tr("РОУТЕРЫ") }
            Group {
                id: ladGroup
                visible: !win.noClaude
                property var cards: []
                // Одна строка на модуль: «● работает сейчас → следующий → запасной»; ступень без ключа помечена.
                function chain(c) {
                    return c.rungs.map(r => (r.now ? "● " : "") + r.name + (r.model ? " (" + r.model + ")" : "") + (r.ready ? "" : " — " + r.note)).join("  →  ")
                }
                function load() { win.run(["ladders"], v => { ladGroup.cards = (v && v.cards) || [] }) }
                Component.onCompleted: load()
                // П16: порядок нейросетей правится стрелками, а не строкой «openrouter, ollama» в поле.
                // Верхняя (домашняя) стоит на месте: туда роутер возвращается, менять её — на странице «Модель».
                readonly property var known: ["openrouter", "ollama_cloud", "ollama", "deepseek", "minimax", "moonshot", "custom"]
                readonly property var fb: (win.get("brain.fallbacks") || []).map(String)
                function move(i, by) {
                    const l = fb.slice(), j = i + by
                    if (j < 0 || j >= l.length) return
                    const t = l[i]; l[i] = l[j]; l[j] = t
                    win.set("brain.fallbacks", l); load()
                }
                function drop(i) { win.set("brain.fallbacks", fb.filter((x, k) => k !== i)); load() }
                function add(n) { win.set("brain.fallbacks", fb.concat([n])); load() }
                Repeater {
                    model: ladGroup.cards.filter(c => c.id !== "brain")
                    Row { required property var modelData; title: modelData.title; subtitle: ladGroup.chain(modelData) }
                }
                Row {
                    title: JD.tr("Что для чего")
                    subtitle: [JD.tr("Мелочи") + " → " + (win.get("brain.tiny_model") || JD.tr("лёгкая")),
                               JD.tr("Обычное") + " → " + (win.get("brain.light_model") || "haiku"),
                               JD.tr("Сложное") + " → " + (win.get("brain.strong_model") || "sonnet"),
                               JD.tr("Большая работа") + " → " + (win.get("brain.huge_model") || win.get("brain.strong_model") || "opus")].join("  ·  ")
                }
                Repeater {
                    model: (ladGroup.cards.find(c => c.id === "brain") || { rungs: [] }).rungs
                    Row {
                        required property var modelData
                        required property int index
                        title: (index === 0 ? JD.tr("Сначала") : index + ". " + JD.tr("Потом")) + ": " + modelData.name + (modelData.now ? "  ●" : "")
                        subtitle: (modelData.model || "") + (modelData.ready ? "" : (modelData.model ? " — " : "") + JD.tr(modelData.note))
                        RowLayout {
                            visible: index > 0
                            spacing: 4
                            MiniBtn { glyph: "chevron-up"; enabled: index > 1; label: JD.tr("Выше"); onClicked: ladGroup.move(index - 1, -1) }
                            MiniBtn { glyph: "chevron-down"; enabled: index < ladGroup.fb.length; label: JD.tr("Ниже"); onClicked: ladGroup.move(index - 1, 1) }
                            MiniBtn { glyph: "x"; label: JD.tr("Убрать"); onClicked: ladGroup.drop(index - 1) }
                        }
                    }
                }
                Row {
                    visible: addFlow.children.length > 1
                    title: JD.tr("Добавить в роутер")
                    subtitle: JD.tr("Встанет последним. Без ключа ступень пропускается")
                    Flow {
                        id: addFlow
                        Layout.maximumWidth: 320
                        spacing: 6
                        Repeater {
                            model: ladGroup.known.filter(n => n !== (win.get("brain.home_provider") || "claude") && !ladGroup.fb.includes(n))
                            Btn { required property string modelData; text: "+ " + modelData; onClicked: ladGroup.add(modelData) }
                        }
                    }
                }
            }
            GroupTitle { text: JD.tr("ОБНОВЛЕНИЯ") }
            Group {
                id: updGroup
                property var st: null
                property bool checking: false
                Row {
                    title: updGroup.checking ? JD.tr("Проверяю…") : !updGroup.st ? JD.tr("Проверить обновления") : !updGroup.st.ok ? JD.tr("Не удалось проверить") : updGroup.st.behind ? JD.tr("Доступно обновление") : JD.tr("Установлена последняя версия")
                    subtitle: updGroup.st && updGroup.st.ok && updGroup.st.behind ? updGroup.st.changes.slice(0, 3).join(" · ") : updGroup.st && !updGroup.st.ok ? updGroup.st.error : JD.tr("Обновления берутся из GitHub")
                    RowLayout {
                        spacing: 8
                        Btn { glyph: "refresh-cw"; text: JD.tr("Проверить"); busy: updGroup.checking
                              onClicked: { updGroup.checking = true; win.run(["update", "--check"], v => { updGroup.checking = false; updGroup.st = v }) } }
                        Btn { visible: !!(updGroup.st && updGroup.st.behind); text: JD.tr("Обновить"); primary: true; onClicked: JD.runUpdate() }
                    }
                }
                Row { title: JD.tr("Вернуть прошлую версию"); subtitle: JD.tr("Если после обновления что-то сломалось: вернётся то, что стояло до него"); Btn { glyph: "rotate-ccw"; text: JD.tr("Вернуть"); onClicked: JD.rollbackUpdate() } }
                Row { title: JD.tr("Получать бета-версии"); subtitle: JD.tr("Самое новое сразу, но могут быть недоделки. Выключено — только проверенное"); Toggle { checked: win.get("updates.channel") === "main" || (!win.get("updates.channel") && !!updGroup.st && updGroup.st.branch === "main"); onToggled: v => { win.set("updates.channel", v ? "main" : "stable"); updGroup.st = null } } }
                Row { title: JD.tr("Проверять автоматически"); subtitle: JD.tr("Раз в 6 часов; на острове появится кнопка"); Toggle { checked: win.get("updates.check") !== false; onToggled: v => win.set("updates.check", v) } }
            }
        }
    }
}
