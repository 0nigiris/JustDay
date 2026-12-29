// Док: полоса программ у края экрана. Закреплённое, открытое и значок, из которого достаётся меню.
//
// Окна и имена приходят от демона: у открытого окна есть только appId вроде «org.kde.dolphin», и
// превратить его в «Finder» может лишь тот, кто читал .desktop-файлы. Поэтому здесь нет ни своего
// списка программ, ни своего поиска.
//
// ───────────── про увеличение ─────────────
//
// Сначала было сделано наоборот: значок рос, а его ячейка стояла на месте. Так проще и так не
// дрожит, но выходит панель инструментов с ховером, а не док. Весь смысл дока в том, что это одна
// сплошная поверхность, которая целиком отвечает на положение курсора: ближний значок больше всех,
// соседи подхватывают волну, и **все расступаются**, освобождая ему место. Полоса при этом
// расширяется. Без раздвигания значки налезали бы друг на друга, а без него же не было бы главного
// ощущения — что двигаешь не курсор, а саму поверхность.
//
// Отсюда две вещи, которых нет у обычного ховера.
//
// Первая: раскладка считается не привязками, а своим шагом физики на каждый кадр (FrameAnimation).
// Каждый значок имеет цель, текущий размер и скорость; пружина подтягивает размер к цели, а позиции
// пересчитываются из **тех же** текущих размеров. Поэтому нарисованное и занятое место совпадают
// всегда, и наложиться значки не могут в принципе.
//
// Вторая: положение курсора переводится обратно в «спокойные» координаты полосы. Курсор стоит на
// месте в координатах экрана, а полоса под ним едет и растёт; если считать расстояния по
// нарисованным местам, получается обратная связь и дрожь. Поэтому каждый кадр по нарисованной
// раскладке ищется, какой ячейке и в какой её доле курсор соответствует, и уже от этого места
// считаются расстояния до спокойных центров.
import QtQuick
import Quickshell

Item {
    id: dv

    readonly property bool atTop: JD.dockPlace === "top"
    readonly property real icon: JD.dockIconSize
    readonly property real gap: Math.max(4, Math.min(64, JD.dockCfg.spacing === undefined ? 20 : JD.dockCfg.spacing))
    readonly property real cell: icon + gap
    readonly property real pad: Math.round(icon * 0.18)
    readonly property real dotRoom: 11
    // Closed icons sink a touch so the row feels centered; running keep the normal baseline (no raise).
    readonly property real restDrop: Math.max(1, Math.round(icon * 0.06))
    readonly property bool magnify: JD.dockCfg.magnify !== false
    // Подписи: нет совсем, под курсором или всегда. Раньше было только «да/нет», а «всегда» — это
    // другой док: имена под всеми значками сразу, как в Dockish и в старых доках.
    readonly property string labelMode: {
        const raw = JD.dockCfg.labels
        if (raw === false) return "off"
        if (raw === true || raw === undefined) return "hover"
        const word = String(raw).trim().toLowerCase()
        return ["off", "hover", "always"].indexOf(word) >= 0 ? word : "hover"
    }
    readonly property bool labels: labelMode !== "off"
    // Чем отмечено открытое: точка, чёрточка, полоса, свечение — или ничем.
    readonly property string mark: {
        const word = String(JD.dockCfg.indicator || "dot").trim().toLowerCase()
        return ["dot", "line", "bar", "glow", "none"].indexOf(word) >= 0 ? word : "dot"
    }
    // Открытые окна под подписью: живые картинки, если KWin разрешил (WindowPeek.qml), иначе снимок или заголовки.
    readonly property bool preview: JD.dockCfg.preview !== false
    // Черта: сколько места занимает, какой толщины, какой высоты и насколько заметна.
    readonly property real sepWidth: JD.dockCfg.separator_room ? Math.max(2, Math.min(80, JD.dockCfg.separator_room)) : Math.round(gap * 0.8)
    readonly property real sepThick: Math.max(1, Math.min(6, JD.dockCfg.separator_width === undefined ? 1 : JD.dockCfg.separator_width))
    readonly property real sepHeight: Math.max(0.1, Math.min(1, (JD.dockCfg.separator_height === undefined ? 62 : JD.dockCfg.separator_height) / 100))
    readonly property real sepInk: Math.max(0, Math.min(1, (JD.dockCfg.separator_opacity === undefined ? 16 : JD.dockCfg.separator_opacity) / 100))
    // ───────────── «колесо» ─────────────
    //
    // Отдельный нрав полосы, на выбор. Обычный док — сплошное поле: под курсором растёт то, что
    // ближе, и никакого «выбранного» нет вовсе. Колесо добавляет под это поле **защёлки**: у полосы
    // появляются дискретные положения, как у хорошего переключателя, и переход между ними —
    // короткий механический щелчок.
    //
    // Зачем так. Выбор, который меняется ровно на геометрической середине между значками, дрожит:
    // рука стоит на границе, и выбранное прыгает туда-сюда от дрожания кисти. Поэтому середина не
    // переключает ничего: переключает только заход в соседа достаточно глубоко (0,58), а обратно —
    // такой же заход назад. Это и есть гистерезис, и он тут не украшение, а то, что делает выбор
    // устойчивым.
    //
    // Что НЕ меняется: увеличение остаётся непрерывным и считается от курсора, как прежде. Защёлка
    // добавляет толчок пружине, а не подменяет собой поле. Логическое состояние меняется мгновенно,
    // инерция есть только у картинки.
    readonly property bool wheel: JD.dockCfg.wheel === true
    readonly property real detent: Math.max(0, Math.min(3, (JD.dockCfg.detent === undefined ? 90 : JD.dockCfg.detent) / 100))
    property int committed: -1           // ячейка, на которой колесо стоит сейчас
    property var nudges: []              // сдвиг ячейки в точках: короткий толчок вбок при щелчке
    property var nudgeSpeeds: []

    readonly property bool showRunning: JD.dockCfg.show_running !== false
    readonly property bool showTrash: JD.dockCfg.show_trash !== false
    // Док уехал за край — кошке незачем перебирать лапами в пустоту: под нагрузкой это тридцать
    // кадров в секунду, которых никто не видит.
    property bool awake: true
    // Для линзы стекла: под доком окно (там не обои), какой экран и его размер.
    property bool lensCovered: false
    property bool lensPrimary: true
    property real lensScreenW: 1920
    property real lensScreenH: 1080
    readonly property bool showCat: JD.dockCfg.cat !== false
    readonly property bool showClock: JD.dockCfg.clock === true
    readonly property bool showTrayButton: JD.dockCfg.tray_button === true
    // Значок меню: «apple» — то, что тема значков зовёт start-here (в макосных темах это яблоко),
    // «grid» — своя сетка точек. Файл готовит демон: в темах такие значки нарисованы «цветом
    // текста», которого разрисовщик Qt не разрешает, и на тёмном доке вышло бы чёрное пятно.
    // Темы без start-here есть, поэтому сетка ещё и запасной вариант.
    readonly property string launcherWant: JD.dockCfg.launcher || "grid"
    readonly property string launcherIcon: launcherWant === "grid" ? "" : JD.dockLauncher
    // Сколько места оставить под увеличенный значок и подпись: они выходят за карточку, и им нужна
    // своя высота в окне, иначе верхушка срезается.
    readonly property real headroom: Math.round(icon * 0.55) + 30
    // Место под имя под значком — только в режиме «всегда»: в остальных подпись живёт в плашке
    // под курсором и высоты карточке не добавляет.
    readonly property real labelRoom: labelMode === "always" ? 14 : 0
    readonly property real cardHeight: icon + pad * 2 + dotRoom + restDrop + labelRoom
    // Спокойный размер значка, посаженный по центру карточки над полосой подписей. Увеличение
    // растёт от этого края, поэтому ряд стоит на месте; точки запуска сидят сразу за rowBottom/rowTop.
    readonly property real trayBody: cardHeight - labelRoom
    readonly property real rowBottom: (trayBody + icon * 1.08) / 2
    readonly property real rowTop: (trayBody - icon * 1.08) / 2

    implicitWidth: laneLength
    implicitHeight: cardHeight + headroom

    // ───────────── что в полосе ─────────────
    //
    // Окна, разложенные по программам. Незнакомая программа — не беда: значок всё равно будет,
    // только подписанный тем, как окно назвало себя само.
    // Что мы только что сделали с окном, пока демон об этом не сказал. Список окон приходит по
    // сокету, и между щелчком и ответом проходит кадр-другой. Быстрые щелчки по значку попадали
    // ровно в эту щель: второй щелчок видел прежнее состояние и сворачивал уже свёрнутое или
    // поднимал уже поднятое — отсюда «откроется, подождёт, закроется». Своё намерение помним
    // полсекунды: этого хватает демону ответить, и этого мало, чтобы разойтись с правдой.
    property var justDid: ({})
    function remember(id, minimized) {
        const next = ({})
        const now = Date.now()
        for (const k in justDid) if (now - justDid[k].at < 500) next[k] = justDid[k]
        next[String(id)] = { minimized: minimized, at: now }
        justDid = next
        forget.restart()
    }
    Timer { id: forget; interval: 520; onTriggered: dv.justDid = ({}) }

    readonly property var grouped: {
        const skip = JD.dockSkip, byKey = ({}), order = []
        const mine = dv.justDid, fresh = Date.now()
        const separate = JD.dockSeparate || []
        for (const w of JD.windows) {
            const a = String(w.app || "").toLowerCase()
            if (!a || skip.indexOf(a) >= 0) continue
            const hit = JD.dockLookup(a)
            // Anti-detect browsers (octium, …): one dock slot per profile window.
            const split = separate.indexOf(a) >= 0 || !!(hit && hit.separate)
            const key = split ? ("win:" + a + ":" + String(w.id || ""))
                      : (hit ? hit.key : "win:" + a)
            if (!byKey[key]) {
                // Unmatched .exe (Wine) → wine icon, not the theme's generic gear fallback.
                // На Windows окно само несёт значок своего exe (winwindows): темы, где искать по имени, там нет.
                const rawIcon = hit ? hit.icon : (w.icon || (a.endsWith(".exe") ? "wine" : a))
                const label = split
                    ? ((w.title || "").trim() || (hit ? hit.name : (w.app || "")))
                    : (hit ? hit.name : (w.app || ""))
                byKey[key] = { key: key, kind: hit ? hit.kind : "", id: hit ? hit.id : "",
                               name: label, icon: rawIcon, wins: [], split: split }
                order.push(key)
            }
            // Своё свежее намерение важнее того, что успел сказать демон.
            const said = mine[String(w.id)]
            byKey[key].wins.push(said && fresh - said.at < 500
                ? Object.assign({}, w, { minimized: said.minimized, active: !said.minimized })
                : w)
        }
        return { by: byKey, order: order }
    }

    // Состав полосы задаётся списком в настройках, а не вшит сюда. Слова простые: launcher, pinned,
    // running, trash, cat, clock — что именно поставить; sep — черта; space — пустой промежуток.
    // Порядок в списке и есть порядок на экране, поэтому «часы слева, перед программами» — это не
    // новая настройка, а другой порядок слов.
    readonly property var layoutWords: {
        const raw = JD.dockCfg.layout
        const list = (Array.isArray(raw) && raw.length ? raw
                     : ["launcher", "sep", "pinned", "running", "sep", "trash", "sep", "cat", "clock"])
        const words = list.map(w => String(w).trim().toLowerCase()).filter(w => !!w)
        // Кнопку включили в настройках, а в порядке её нет — поставить самому, перед корзиной:
        // там и так живёт всё системное. Иначе настройка была бы включена и ничего не делала.
        if (JD.dockCfg.tray_button === true && words.indexOf("tray") < 0) {
            const at = words.indexOf("trash")
            words.splice(at >= 0 ? at : words.length, 0, "tray")
        }
        return words
    }

    // ───────────── перетаскивание значков ─────────────
    //
    // Пока значок тащат, порядок живёт здесь, а не у демона: спрашивать демона на каждый пиксель
    // — это разговор по сокету тридцать раз в секунду ради того, что и так видно. Наружу порядок
    // уходит один раз, когда значок отпустили.
    readonly property bool reorder: JD.dockCfg.reorder !== false
    readonly property bool rubber: JD.dockCfg.drag_style === "rubber"
    property string dragKey: ""          // что тащим
    property string pressKey: ""         // под каким закреплённым нажали (до порога DragHandler)
    property real dragLocal: 0           // курсор в координатах карточки
    property real dragSceneX: 0          // курсор в сцене: значок клеится к нему, а не к плывущей карточке
    property bool dragMoved: false       // жест сдвинул значок: отпускание не должно ещё и запустить его
    // Насколько курсор с значком ушёл от края экрана внутрь. Закреплённый значок, утащенный
    // дальше значка ростом, отпускается не на место, а из дока — как и ждёт рука после макоси.
    property real dragAway: 0
    readonly property bool dragOut: dragKey !== "" && dragAway > icon * 0.9 && pinnedKeysNow().indexOf(dragKey) >= 0
    property real lastCycle: 0
    property var pinOverride: []         // порядок закреплённого, пока тащим (и до ответа демона)
    // Зрительный порядок всех значков программ, включая незакреплённые. Пустой — естественный.
    // Без него список окон приходит каждый раз в другом порядке, и открытый значок на кадр
    // уезжает к яблоку, потом возвращается.
    property var appOrder: []
    property var runMemo: []
    // Визуальный порядок живёт отдельно от модели: модель во время жеста не меняется, Repeater
    // не пересоздаёт значки, жест не обрывается. Соседи едут пружиной (slideOff), не Behavior.
    property var dragOrder: []
    // В какой ячейке полосы сейчас стоит каждый значок. Ячейки те же, что без жеста, и лупа над
    // ними работает как обычно — меняется только, кто в какой стоит (Р2-4). Раньше вместо этого
    // замораживали всю раскладку, и док на время жеста умирал: лупа стояла, значок в руке не рос.
    property var dragDest: []
    property var laneHold: null          // полоса не пересобирается, пока палец на значке
    property var slideOff: []
    property var slideVel: []
    property int slideTick: 0
    property bool slideOn: false
    property bool dropAnim: false
    property bool dropCommit: false

    readonly property var entries: {
        const out = [], by = grouped.by, taken = ({})
        // Местный порядок годится, пока в нём ровно то же, что у демона. Закрепили новое или
        // убрали лишнее — местный порядок устарел, и слушаем демона.
        const known = JD.dockItems
        let pinnedItems = known
        if (!dv.appOrder.length && dv.pinOverride.length === known.length && known.length) {
            const mapped = dv.pinOverride.map(k => known.find(i => i.key === k)).filter(i => !!i)
            if (mapped.length === known.length) pinnedItems = mapped
        }
        const pinnedBy = ({})
        for (const it of pinnedItems) { taken[it.key] = true; pinnedBy[it.key] = it }
        const rawExtra = showRunning ? grouped.order.filter(k => !taken[k] && by[k]) : []
        const extra = []
        const extraSeen = ({})
        const memo = dv.appOrder.length ? dv.appOrder : dv.runMemo
        for (const k of memo) {
            if (!taken[k] && by[k] && !extraSeen[k]) { extra.push(k); extraSeen[k] = true }
        }
        for (const k of rawExtra) if (!extraSeen[k]) { extra.push(k); extraSeen[k] = true }
        const alive = ({})
        for (const it of pinnedItems) alive[it.key] = "pin"
        for (const k of extra) alive[k] = "run"
        const visual = []
        const seen = ({})
        const seed = dv.appOrder.length ? dv.appOrder : pinnedItems.map(it => it.key).concat(extra)
        for (const k of seed) if (alive[k] && !seen[k]) { visual.push(k); seen[k] = true }
        let insertAt = visual.findIndex(k => alive[k] === "run")
        if (insertAt < 0) insertAt = visual.length
        for (const it of pinnedItems) if (!seen[it.key]) {
            visual.splice(insertAt, 0, it.key); seen[it.key] = true; insertAt++
        }
        for (const k of extra) if (!seen[k]) { visual.push(k); seen[k] = true }

        // Черта, за которой ничего нет, — это черта в пустоте. Поэтому разделители и промежутки
        // кладём только между тем, что действительно встало в полосу.
        const put = (item) => {
            if (item.t !== "sep" && item.t !== "space") { out.push(item); return }
            if (!out.length) return                        // в самом начале — незачем
            const last = out[out.length - 1]
            if (last.t === "sep" || last.t === "space") return   // две подряд — тоже незачем
            out.push(item)
        }

        for (const word of layoutWords) {
            if (word === "launcher") put({ t: "launcher" })
            else if (word === "sep") put({ t: "sep" })
            else if (word === "space") put({ t: "space" })
            else if (word === "trash") { if (showTrash) put({ t: "trash" }) }
            else if (word === "cat") { if (showCat) put({ t: "cat" }) }
            else if (word === "clock") { if (showClock) put({ t: "clock" }) }
            else if (word === "tray") { if (showTrayButton) put({ t: "tray" }) }
            else if (word === "pinned" || word === "running") {
                // Оба слова — одна полоса значков. Иначе перетащенный открытый значок
                // после отпускания возвращается в свой блок и телепортируется.
                const ip = layoutWords.indexOf("pinned"), ir = layoutWords.indexOf("running")
                if (ip >= 0 && ir >= 0 && word !== (ip < ir ? "pinned" : "running")) continue
                for (const key of visual) {
                    if (alive[key] === "pin") {
                        const it = pinnedBy[key]
                        const live = by[key]
                        put({ t: "app", key: key, kind: it.kind, id: it.id, name: it.name, icon: it.icon,
                              pinned: true, wins: live ? live.wins : [] })
                    } else {
                        const g = by[key]
                        if (!g) continue
                        put({ t: "app", key: key, kind: g.kind, id: g.id, name: g.name, icon: g.icon,
                              pinned: false, wins: g.wins })
                    }
                }
            }
        }
        // Черта в самом конце висит ни на чём.
        while (out.length && (out[out.length - 1].t === "sep" || out[out.length - 1].t === "space")) out.pop()
        return out
    }

    // Ячейки по порядку с готовыми размерами: разделитель узкий, остальное — одинаковые квадраты.
    readonly property var lane: {
        // Жест держит свою копию: новое окно или другой порядок окон не пересоздаёт делегаты.
        if ((dv.dragKey !== "" || dv.dropAnim) && dv.laneHold && dv.laneHold.length)
            return dv.laneHold
        const out = []
        let at = pad
        for (let i = 0; i < entries.length; i++) {
            const t = entries[i].t
            const w = t === "sep" ? dv.sepWidth
                    : t === "space" ? Math.round(cell * 0.6)
                    : t === "cat" ? Math.round(cell * 1.2)
                    : t === "clock" ? Math.round(cell * 1.25) : cell
            out.push(Object.assign({}, entries[i], { at: at, w: w, i: i }))
            at += w
        }
        return out
    }
    // Спокойная длина полосы — та, при которой ничего не увеличено. По ней считаются расстояния.
    readonly property real restLength: (lane.length ? lane[lane.length - 1].at + lane[lane.length - 1].w : 0) + pad

    // ───────────── движок увеличения ─────────────
    readonly property string animStyle: JD.dockCfg.animation || "spring"
    readonly property real amp: Math.max(0, Math.min(2, (JD.dockCfg.magnify_scale === undefined ? 80 : JD.dockCfg.magnify_scale) / 100))
    readonly property real spread: Math.max(0.4, Math.min(6, (JD.dockCfg.magnify_spread === undefined ? 200 : JD.dockCfg.magnify_spread) / 100))
    // Extra panel width so magnified end-icons are not clipped. Exclusive zone still
    // uses card height only — this is paint/hit room, not magnet depth.
    readonly property real magExtra: Math.round(icon * amp * spread * 1.8) + 16
    // Жёсткость и затухание — наружу: «пружинисто» у каждого своё, а на 185 герцах разница видна.
    readonly property real springK: Math.max(10, Math.min(600, JD.dockCfg.spring === undefined ? 180 : JD.dockCfg.spring))
    readonly property real springDamp: animStyle === "smooth" ? 1.0
        : Math.max(0.3, Math.min(1, JD.dockCfg.damping === undefined ? 0.8 : JD.dockCfg.damping))
    // Размер растра для значка: увеличенные точки на DPR и ещё вдвое. Раньше значок растягивали
    // трансформацией поверх маленькой текстуры — и под курсором док рассыпался в квадратики.
    readonly property int iconPx: {
        const dpr = Math.max(1, (typeof Screen !== "undefined" && Screen.devicePixelRatio) ? Screen.devicePixelRatio : 1)
        const mag = 1 + Math.max(0, amp)
        return Math.max(96, Math.min(384, Math.round(icon * mag * dpr * 2)))
    }

    property real pointerScene: -99999   // курсор в координатах окна: он-то на месте и стоит
    property bool engaged: false         // курсор в полосе
    property int tick: 0                 // растёт на каждый шаг физики — по нему пересобирается раскладка
    property var sizes: []               // текущий множитель размера каждой ячейки
    property var speeds: []              // и его скорость

    // Полоса пересобирается часто: открылось окно, сменилась корзина, переставили значок. Если
    // каждый раз сбрасывать размеры в единицу, увеличение под курсором схлопывается на ровном
    // месте — и это было видно каждый раз, когда под курсором открывалось окно. Пока число ячеек
    // то же, размеры и скорости остаются: их подтянет та же пружина.
    function resetPhysics() {
        const n = lane.length
        const s = sizes.length === n ? sizes.slice() : []
        const v = speeds.length === n ? speeds.slice() : []
        while (s.length < n) { s.push(1); v.push(0) }
        sizes = s; speeds = v; tick++
    }
    onLaneChanged: {
        if (dragKey !== "" || dropAnim || (laneHold && laneHold.length)) return
        resetPhysics(); iconPublish.restart()
    }
    onGroupedChanged: refreshRunMemo()
    Component.onCompleted: { resetPhysics(); iconPublish.restart(); refreshRunMemo() }

    // Середина, вокруг которой полоса растёт. Задаётся снаружи: центрирует док окно, а не он сам.
    property real anchorCentre: 0

    // Куда курсор попадает в спокойных координатах полосы.
    //
    // Тут два подвоха, и оба неочевидны.
    //
    // Первый: считать место курсора по нарисованной раскладке нельзя. Цель тогда зависит от того,
    // докуда доехала анимация, а анимация едет к цели; петля не сходится, и увеличение то
    // недотягивает, то дёргается. Значит, решаем уравнение: ищем спокойное место u, которое при
    // своих же размерах рисуется ровно под курсором.
    //
    // Второй: полоса, расширяясь, ещё и переезжает — она центрирована, и её левый край уходит
    // влево ровно на половину прироста. Если этого не учесть, курсор оказывается не там, где
    // думает решение, увеличение садится между значками и до полного размера не доходит никогда.
    // Поэтому в уравнении участвует и общая длина: центр − длина/2 + путь до u = курсор.
    //
    // Растяжение в любой точке от 1 до 1+amp, поэтому простая итерация сходится за три-четыре шага.
    function solveRest(scene) {
        let u = scene - anchorCentre + restLength / 2 - pad
        for (let step = 0; step < 7; step++) {
            let total = pad * 2, before = pad
            for (let i = 0; i < lane.length; i++) {
                const k = targetSize(i, u)
                const w = lane[i].w * k
                total += w
                if (u >= lane[i].at + lane[i].w) before += w
                else if (u > lane[i].at) before += (u - lane[i].at) * k
            }
            const err = scene - (anchorCentre - total / 2 + before)
            if (Math.abs(err) < 0.2) break
            u += err / (1 + amp * 0.5)
        }
        return u
    }

    // Пока значок в руке, лупа идёт за ним, даже если курсор ушёл с карточки вверх.
    function restUnderPointer() {
        if (dragKey !== "") return solveRest(dragSceneX)
        return engaged ? solveRest(pointerScene) : -99999
    }

    // Виджеты правилу не подчиняются: кошка и часы показывают цифру, а не ждут нажатия, и прыгать
    // под курсором им незачем — от этого цифру только труднее прочитать.
    //
    // Значок меню — тоже. Он не программа, а кнопка, и нарисован он голым силуэтом без подложки:
    // выросши в полтора раза, яблоко пересекает кромку карточки, и половина его оказывается над
    // обоями. У значка с подложкой это читается как «поднялся», у силуэта — как «вылез из рамки».
    // На самой макоси яблоко живёт в строке меню и не увеличивается вовсе.
    function targetSize(i, u) {
        const s = lane[i]
        if (!magnify || u < -9000 || s.t === "cat" || s.t === "clock" || s.t === "sep"
            || s.t === "launcher") return 1
        const d = (s.at + s.w / 2 - u) / (cell * spread)
        return 1 + amp * Math.exp(-d * d)
    }

    // Шаг пружины. Затухание здесь — доля от критического: 1 значит «дойти до размера и замереть»,
    // 0,75 — с маленьким перелётом. Сначала оно было написано как «умножить скорость на что-нибудь
    // каждый кадр», и такая запись значит совсем другое: при 0,75 скорость теряла половину за кадр,
    // пружина ползла к размеру секундами, и увеличение выглядело вялым, хотя цель была верная.
    function stepPhysics(dt) {
        // После пропущенного кадра нельзя швырять пружину на всю задолженность — она взорвётся.
        // Жёсткую пружину режем на шаги 1/170, раскладку публикуем один раз за кадр.
        dt = Math.max(0.001, Math.min(0.033, dt))
        // Лупа работает и во время жеста: значок в руке клеится к курсору в координатах сцены,
        // поэтому дышащая под ним карточка хват не дёргает.
        const u = restUnderPointer()
        const n = lane.length
        const s = sizes, v = speeds
        const omega = Math.sqrt(springK)
        const c = 2 * springDamp * omega
        let moving = false
        // Колесо с защёлками во время жеста молчит: щелчок под рукой, которая несёт значок, — шум.
        if (wheel && !slideOn) moving = settleWheel(u, dt) || moving
        let left = dt
        const hmax = 1 / 170
        while (left > 0.00005) {
            const h = Math.min(hmax, left)
            left -= h
            for (let i = 0; i < n; i++) {
                const target = targetSize(i, u)
                v[i] += (-(s[i] - target) * springK - c * v[i]) * h
                s[i] += v[i] * h
            }
        }
        for (let i = 0; i < n; i++) {
            const target = targetSize(i, u)
            if (Math.abs(target - s[i]) < 0.0025 && Math.abs(v[i]) < 0.006) {
                s[i] = target
                v[i] = 0
            } else {
                moving = true
            }
        }
        tick++
        if (slideOn) moving = stepSlide(dt) || moving
        return moving
    }

    // Сдвиг значков при перестановке: остаток пути до своей ячейки, который пружина гасит до нуля.
    // Ячейка сама плывёт с лупой, а остаток — нет, поэтому значок не отстаёт от увеличения и не
    // налезает на соседа. Модель меняется один раз, когда всё доехало, иначе Repeater мигает.
    function stepSlide(dt) {
        const n = lane.length
        if (!n) return false
        if (slideOff.length !== n || slideVel.length !== n) {
            const o = slideOff.slice(), v = slideVel.slice()
            while (o.length < n) { o.push(0); v.push(0) }
            if (o.length > n) { o.length = n; v.length = n }
            slideOff = o
            slideVel = v
        }
        const off = slideOff
        const vel = slideVel
        // Критическое затухание, мелкие шаги: без перелёта и без щелчка в конце.
        const omega = 16
        const k = omega * omega
        const c = 2 * omega
        let moving = false
        let left = dt
        const hmax = 1 / 170
        while (left > 0.00005) {
            const h = Math.min(hmax, left)
            left -= h
            for (let i = 0; i < n; i++) {
                vel[i] += (-off[i] * k - c * vel[i]) * h
                off[i] += vel[i] * h
            }
        }
        for (let i = 0; i < n; i++) {
            if (Math.abs(off[i]) < 0.15 && Math.abs(vel[i]) < 2) {
                off[i] = 0
                vel[i] = 0
            } else moving = true
        }
        slideTick++
        if (!moving && dropAnim) dropCommit = true
        return moving
    }

    // Выбираемые ячейки: черта и промежуток защёлок не имеют — на них колесо не стоит.
    function pickable() {
        const out = []
        for (let i = 0; i < lane.length; i++) {
            const t = lane[i].t
            if (t !== "sep" && t !== "space") out.push(i)
        }
        return out
    }
    function restCentre(i) { return lane[i].at + lane[i].w / 2 }

    // Защёлки и сдвиги. Возвращает true, пока что-то ещё движется.
    function settleWheel(u, dt) {
        const spots = pickable()
        if (!spots.length) return false
        if (nudges.length !== lane.length) {
            const z = [], zv = []
            for (let i = 0; i < lane.length; i++) { z.push(0); zv.push(0) }
            nudges = z; nudgeSpeeds = zv
        }
        if (u > -9000) {
            if (committed < 0 || committed >= lane.length || spots.indexOf(committed) < 0)
                commitTo(nearestSpot(u, spots), 0)
            else {
                const here = restCentre(committed)
                const at = spots.indexOf(committed)
                // Бросок через несколько значков не отыгрывается по одному: цель берётся сразу от
                // курсора, а толчок даётся один. Иначе быстрый проход вдоль полосы превращается в
                // очередь из пяти анимаций, и полоса ещё секунду живёт своей жизнью.
                const far = nearestSpot(u, spots)
                if (Math.abs(spots.indexOf(far) - at) > 1) commitTo(far, u > here ? 1 : -1)
                else {
                    const step = u > here ? 1 : -1
                    const nextAt = at + step
                    if (nextAt >= 0 && nextAt < spots.length) {
                        const next = spots[nextAt]
                        const span = restCentre(next) - here
                        const part = span === 0 ? 0 : (u - here) / span
                        if (part >= 0.58) commitTo(next, step)
                    }
                }
            }
        }
        // Сдвиг вбок возвращается своей пружиной, жёстче основной: он обязан кончиться раньше, чем
        // человек успеет заметить его как движение.
        let moving = false
        const w = Math.sqrt(520), cc = 2 * 0.85 * w
        for (let i = 0; i < lane.length; i++) {
            nudgeSpeeds[i] += (-nudges[i] * 520 - cc * nudgeSpeeds[i]) * dt
            nudges[i] += nudgeSpeeds[i] * dt
            if (Math.abs(nudges[i]) > 0.02 || Math.abs(nudgeSpeeds[i]) > 0.02) moving = true
        }
        return moving
    }
    function nearestSpot(u, spots) {
        let best = spots[0], bestD = Infinity
        for (const i of spots) {
            const d = Math.abs(restCentre(i) - u)
            if (d < bestD) { bestD = d; best = i }
        }
        return best
    }
    // Щелчок защёлки: новой ячейке — толчок пружине вверх, прежней — короткий отпуск вниз, обеим —
    // крошечный сдвиг по ходу движения. Всё это толчки, а не анимации поверх физики: вторая
    // анимация поверх пружины — ровно то, из-за чего значки однажды застыли внахлёст.
    function commitTo(i, dir) {
        const was = committed
        committed = i
        if (was === i || !detent) return
        const push = detent * 1.1
        if (speeds[i] !== undefined) speeds[i] += push
        if (was >= 0 && speeds[was] !== undefined) speeds[was] -= push * 0.35
        if (nudges.length === lane.length && dir !== 0) {
            nudgeSpeeds[i] += dir * 26 * detent
            if (was >= 0) nudgeSpeeds[was] -= dir * 13 * detent
        }
        tick++
    }

    FrameAnimation {
        id: physics
        running: false
        onTriggered: {
            const go = dv.stepPhysics(frameTime)
            if (dv.dropCommit) dv.finishDrop()
            if (!go) running = false
        }
    }
    // «Сразу» — это не «без пружины с прежними настройками», а вовсе без физики: размер равен цели
    // в тот же кадр. Раньше этот стиль не делал ничего и молча оставался пружиной.
    // Курсор ушёл с полосы — защёлка не щёлкает: уход это не выбор. Спецификация просит об этом
    // отдельно, и правильно: подпрыгнувший на прощание док выглядит капризным.
    // Курсор уходит с задержкой (leaveWait): пружины к этому времени уже успокоились под старым
    // курсором и уснули. Без побудки здесь значки так и оставались раздутыми, и док прятался
    // вместе с ними. Медленный уход ловил это всегда: последний шаг курсора не двигал пружины.
    onEngagedChanged: { if (!engaged) committed = -1; wake() }

    function wake() {
        if (JD.animOn && animStyle !== "instant") physics.running = true
        else { physics.running = false; instantly(); if (dropCommit) finishDrop() }
    }
    // Анимации выключены совсем — значит просто ставим целевые размеры без физики.
    function instantly() {
        const u = restUnderPointer()
        for (let i = 0; i < lane.length; i++) { sizes[i] = targetSize(i, u); speeds[i] = 0 }
        tick++
        if (!slideOn) return
        const o = [], v = []
        for (let i = 0; i < lane.length; i++) { o.push(0); v.push(0) }
        slideOff = o
        slideVel = v
        slideTick++
        if (dropAnim) dropCommit = true
    }

    // Нарисованная раскладка: позиции пересчитываются из ТЕХ ЖЕ размеров, которые сейчас рисуются.
    // Поэтому занятое место и видимое совпадают всегда, и наложиться значки не могут.
    readonly property var geom: {
        tick                                   // зависимость от шага физики
        const out = []
        let at = pad
        for (let i = 0; i < lane.length; i++) {
            const k = sizes[i] === undefined ? 1 : sizes[i]
            const w = lane[i].w * k
            out.push({ x: at, w: w, k: k })
            at += w
        }
        return out
    }
    readonly property real laneLength: geom.length ? geom[geom.length - 1].x + geom[geom.length - 1].w + pad : restLength

    // Кто сейчас «выбран». В обычном доке это просто ячейка под курсором. В режиме колеса — та, на
    // которой стоит защёлка: иначе подпись меняется на геометрической середине, а увеличение и
    // щелчок — позже, и выходит, что подписано одно, а нажмётся другое.
    readonly property var focused: {
        tick
        if (!engaged) return null
        if (wheel && committed >= 0 && committed < lane.length) return lane[committed]
        const local = pointerScene - dv.x - card.x
        for (let i = 0; i < lane.length; i++)
            if (lane[i].t !== "sep" && local >= geom[i].x && local < geom[i].x + geom[i].w) return lane[i]
        return null
    }

    // ───────────── карточка ─────────────
    readonly property Rectangle blurItem: card

    // Сколько пустоты между карточкой и краем экрана. Док лежит не вплотную к краю — так он
    // выглядит предметом, а не куском рамки, — но **чувствовать** курсор обязан до самого края.
    // Иначе человек уводит мышь вниз до упора, что и значит «к доку», а док там уже не его: ряд
    // пикселей у самого низа принадлежал никому, и полоса на курсор не отзывалась вовсе.
    property real edgeRoom: 0
    readonly property Item hotItem: hot

    // Полоска между карточкой и краем экрана — и только она. Накрывать карточку этой зоной нельзя:
    // наведение достаётся верхнему элементу, и накрывающая зона отбирает его у самой карточки. Так
    // уже вышло: у края значки увеличивались, но нажимать там было нечего, а на самой карточке
    // нажимались, но не увеличивались. Поэтому зон две, они не пересекаются, и каждая делает своё.
    Item {
        id: hot
        x: card.x
        width: card.width
        y: dv.atTop ? card.y - dv.edgeRoom : card.y + card.height
        height: dv.edgeRoom

        HoverHandler {
            id: edgeHover
            onPointChanged: {
                const x = point.scenePosition.x
                // Пока значок в руке, он клеится к курсору, даже если DragHandler
                // не отдал очередной translation.
                if (dv.dragKey !== "") dv.moveDrag(x)
                if (dv.engaged && Math.abs(x - dv.pointerScene) < 0.4 && dv.dragKey === "") return
                dv.pointerScene = x
                dv.engaged = true
                dv.wake()
            }
            onHoveredChanged: {
                if (hovered) { dv.cancelLeave(); dv.engaged = true; dv.pointerScene = point.scenePosition.x; dv.jelly(0.96) }
                else if (!cardHover.hovered && !tipHover.hovered) dv.leaveLane()
                dv.wake()
            }
        }
    }

    // Уход с полосы — с короткой задержкой: курсор часто прыгает с карточки на плашку
    // подписи/превью (и обратно). Без паузы leaveLane гасит tip и срывает engaged → EdgeReveal
    // прячет док, как будто курсор уже ушёл. macOS-док так не делает: пока курсор над доком
    // или его всплывающей UI, полоса остаётся.
    function overDockUi() {
        return cardHover.hovered || edgeHover.hovered || tipHover.hovered
    }
    function cancelLeave() { leaveWait.stop() }
    function leaveLane() { leaveWait.restart() }
    function leaveLaneNow() {
        if (overDockUi()) return
        engaged = false
        ctxClose.restart()
        tipWait.stop()
        tipShown = false
    }
    Timer {
        id: leaveWait
        interval: 220
        onTriggered: dv.leaveLaneNow()
    }

    Rectangle {
        id: card
        width: dv.laneLength
        height: dv.cardHeight
        y: dv.atTop ? 0 : dv.height - height
        radius: Math.round(dv.cardHeight * 0.3)
        // Без размытия под доком та же прозрачность превращается в кашу: значки читаются по тому,
        // что за ними, а не по себе. Нет размытия — нет и прозрачности.
        // Р3-7: при 28% чёрного на светлых обоях док выходил светло-серым под чёрным островком —
        // два разных языка. Теперь материал тот же, что у меню островка, только с размытием чуть
        // прозрачнее; и рамка та же тонкая, что у островка.
        color: JD.blurOn ? JD.glass(Qt.rgba(JD.menuSurface.r, JD.menuSurface.g, JD.menuSurface.b, 0.72)) : JD.menuSurface
        border.width: 1
        border.color: JD.glassOn ? "transparent" : Qt.rgba(1, 1, 1, 0.10)
        transform: Scale {
            origin.x: card.width / 2
            origin.y: dv.atTop ? 0 : card.height
            yScale: dv.squash
            xScale: 1 + (1 - dv.squash) * 0.45
        }
        GlassLens {
            id: lens
            radius: parent.radius
            covered: dv.lensCovered
            primary: dv.lensPrimary
            screenW: dv.lensScreenW
            screenH: dv.lensScreenH
            at: Qt.point(dv.x + card.x, dv.y + card.y)
        }
        GlassEdge { radius: parent.radius }

        // Щелчок по пустому месту полосы — мимо значков — тоже закрывает меню. Он объявлен до
        // значков, то есть лежит под ними, и их нажатия у них не отбирает.
        TapHandler {
            acceptedButtons: Qt.LeftButton | Qt.RightButton
            gesturePolicy: TapHandler.ReleaseWithinBounds
            onTapped: { dv.closeCtx(); dv.closeStack() }
        }

        // Курсор берём в координатах сцены нарочно: в координатах карточки он «двигался» бы сам,
        // когда полоса под ним растёт и переезжает, — и получилась бы обратная связь.
        HoverHandler {
            id: cardHover
            onPointChanged: {
                const x = point.scenePosition.x
                if (dv.engaged && Math.abs(x - dv.pointerScene) < 0.4) return
                dv.pointerScene = x
                dv.engaged = true
                dv.wake()
            }
            onHoveredChanged: {
                if (hovered) { dv.cancelLeave(); dv.engaged = true; dv.pointerScene = point.scenePosition.x }
                else if (!edgeHover.hovered && !tipHover.hovered) dv.leaveLane()
                dv.wake()
            }
        }


        // Перетаскивание живёт на карточке, а не на значке: пока тащат, порядок в модели
        // меняется и Repeater пересоздаёт делегаты — DragHandler на слоте умер бы на первом же
        // шаге, и жест обрывался бы. Здесь handler переживает перестановку.
        DragHandler {
            id: dockReorder
            enabled: dv.reorder
            target: null
            // Два пикселя ловили щелчок на ходу: рука ещё ехала, а док уже считал это перетягиванием
            // и программа не открывалась. Восемь — меньше, чем любое намеренное перетаскивание.
            dragThreshold: 8
            property double startedAt: 0
            property string startedKey: ""
            property real farthest: 0   // activeTranslation к моменту отпускания уже обнулён
            xAxis.enabled: true
            yAxis.enabled: true
            // Жест нельзя отбирать посреди удержания: TapHandler срывал его, значок
            // отпускался и пружиной уезжал обратно.
            grabPermissions: PointerHandler.CanTakeOverFromAnything
            onActiveChanged: {
                if (active) {
                    dv.dragMoved = false
                    dv.dragAway = 0
                    const x = centroid.scenePosition.x
                    dv.dragSceneX = x
                    dv.dragLocal = x - dv.x - card.x
                    const key = dv.pressKey || dv.appKeyAtSceneX(x)
                    startedAt = Date.now()
                    farthest = 0
                    startedKey = key || ""
                    if (key) dv.startDrag(key)
                    if (dv.dragKey !== "") dv.moveDrag(x)
                } else {
                    // Короткий рывок, не ушедший из дока, — это щелчок на ходу, а не перестановка.
                    const click = !dv.dragOut && Date.now() - startedAt < 250 && farthest < 24
                    if (dv.dragKey !== "") dv.endDrag()
                    dv.pressKey = ""
                    if (click && startedKey !== "") {
                        const e = dv.lane.find(x => x && x.key === startedKey)
                        if (e) dv.press(e, e.wins || [])
                    }
                }
            }
            // centroidChanged — это смена точки, не её координаты, и на движении не приходит.
            // translation идёт за курсором: иначе значок замирает там, где его схватили.
            onTranslationChanged: if (active) {
                farthest = Math.max(farthest, Math.hypot(activeTranslation.x, activeTranslation.y))
                if (Math.abs(activeTranslation.x) > 6 || Math.abs(activeTranslation.y) > 6) dv.dragMoved = true
                dv.dragAway = dv.atTop ? activeTranslation.y : -activeTranslation.y
                const x = centroid.scenePosition.x
                dv.dragSceneX = x
                if (dv.dragKey !== "") dv.moveDrag(x)
            }
        }

        Repeater {
            model: dv.lane
            delegate: Item {
                id: slot
                required property var modelData
                required property int index
                readonly property var e: modelData
                readonly property var wins: e.wins || []
                readonly property bool running: wins.length > 0
                readonly property bool active: wins.some(w => w.activated && !w.minimized)
                // Ячейка, в которой значок стоит сейчас: во время жеста это не всегда его собственная.
                readonly property int place: (dv.slideOn && dv.dragDest.length > index) ? dv.dragDest[index] : index
                readonly property var g: dv.geom[place] || ({ x: e.at, w: e.w, k: 1 })
                readonly property real k: g.k
                // Тащимый значок идёт за курсором. Соседи сдвигаются пружиной slideOff: модель
                // полосы при этом не меняется, делегаты не пересоздаются и жест не обрывается.
                // Behavior on x сюда нельзя — при выключении на полпути Qt бросает привязку.
                readonly property bool dragged: dv.dragKey !== "" && dv.dragKey === e.key
                // Приподнят, только пока палец на значке. Без Behavior нарочно: после отпускания
                // он сразу на одной линии с остальными, а не продолжает оседать за край.
                // Вверх значок идёт за курсором, пока хватает окна: дальше его срезал бы край.
                // «На резинке» (пункт 11 его списка 28.12): значок отстаёт от курсора всё сильнее, как на
                // натянутой резинке, и тянется в длину, пока не оторвётся из дока; оторвался — отпускает.
                readonly property real liftCap: dv.headroom * 0.7
                readonly property real pull: Math.max(0, dv.dragAway)
                readonly property real dragLift: !dragged ? 0 : Math.round(dv.icon * 0.22 + (dv.rubber
                    ? liftCap * (1 - Math.exp(-pull / (liftCap * 1.6))) : Math.min(pull, liftCap)))
                readonly property real stretch: dragged && dv.rubber && !dv.dragOut ? 0.14 * Math.min(1, pull / (dv.icon * 0.9)) : 0
                readonly property real nudgeX: (!dv.slideOn && dv.wheel && dv.nudges.length === dv.lane.length) ? dv.nudges[index] : 0
                readonly property real slideX: {
                    dv.slideTick
                    return (dv.slideOn && dv.slideOff.length > index) ? dv.slideOff[index] : 0
                }
                // Хват — в координатах сцены, каждый кадр: карточка под ним дышит с лупой, а
                // значок остаётся серединой под курсором.
                x: (dragged ? (dv.dragSceneX - dv.x - card.x - g.w / 2) : (g.x + slideX)) + nudgeX
                z: dragged ? 2 : 0
                y: 0
                width: g.w
                height: card.height

                // Разделитель: волосяная черта, а не пустота. Без неё закреплённое и просто
                // открытое сливаются в один ряд, и непонятно, что исчезнет после закрытия окна.
                Rectangle {
                    visible: slot.e.t === "sep"
                    width: dv.sepThick
                    height: dv.icon * dv.sepHeight
                    radius: width / 2
                    anchors.centerIn: parent
                    color: Qt.rgba(1, 1, 1, dv.sepInk)
                }

                Item {
                    id: art
                    visible: slot.e.t !== "sep"
                    anchors.horizontalCenter: parent.horizontalCenter
                    // Размер уже посчитан шагом физики — здесь только показываем. Своей анимации
                    // тут быть не должно: она разошлась бы с раскладкой, и значки бы налезли.
                    // Та же история, что и с местом: размер под пальцем считает физика, а
                    // взятый значок просто чуть крупнее. Анимации тут нет нарочно — ей было бы
                    // где замереть на полпути.
                    // Рисуем значок сразу в увеличенных точках. Трансформация растянула бы
                    // текстуру, нарисованную для спокойного размера, — отсюда и были квадратики.
                    // Значок программы чуть больше ячейки раскладки. Перетаскивание этот размер
                    // не меняет, поэтому отпускание не роняет значок.
                    // Яблоко, кошка и корзина живут в той же коробке, что и значки программ:
                    // иначе их середина не совпадает с рядом и они сидят ниже остальных.
                    readonly property bool dockChrome: slot.e.t === "launcher" || slot.e.t === "cat" || slot.e.t === "trash"
                    readonly property real draw: dv.icon * slot.k
                        * ((slot.e.t === "app" || dockChrome) ? 1.08 : 1)
                        * (drop.containsDrag ? 1.14 : 1)
                        * (slotTap.pressed ? JD.pressScaleSmall : 1)
                    width: draw
                    height: draw
                    // Коробка размером со значок программы, по центру ряда. Всё, что ниже ростом,
                    // берёт ту же середину и не свисает под программами.
                    readonly property real appBox: dv.icon * slot.k * 1.08
                    readonly property real mid: dv.atTop ? dv.rowTop + appBox / 2 : dv.rowBottom - appBox / 2
                    y: mid - draw / 2 + (dv.atTop ? slot.dragLift : -slot.dragLift) + slot.bounce
                    opacity: slot.dragged ? (dv.dragOut ? 0.35 : 0.86) : (slotTap.pressed ? 0.88 : 1)
                    Behavior on opacity { enabled: JD.animOn; NumberAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                    // Тянется от края дока, а не от середины: так видно, к чему значок ещё привязан.
                    // Отрыв отпускает его пружиной, а не скачком.
                    transform: Scale {
                        origin.x: art.width / 2
                        origin.y: dv.atTop ? 0 : art.height
                        xScale: 1 - slot.stretch * 0.4
                        yScale: 1 + slot.stretch
                        Behavior on yScale { enabled: JD.animOn && (!slot.dragged || dv.dragOut); SpringAnimation { spring: 5; damping: 0.25 } }
                        Behavior on xScale { enabled: JD.animOn && (!slot.dragged || dv.dragOut); SpringAnimation { spring: 5; damping: 0.25 } }
                    }

                    // Значок меню. Сетка из точек — то, что у этого значка значит «все программы»
                    // на любом рабочем столе; цвета — островка, чтобы он не выглядел чужим.
                    // Яблоко (или что тема зовёт start-here) рисуем без подложки: у макосных тем
                    // это готовый значок со своей формой, и квадрат под ним выглядит наклейкой.
                    // Что в ячейке, определяется её типом, и остальное в ней не заводится: раньше в каждой
                    // ячейке жили сразу все виды содержимого, скрытые через `visible`, а скрытая картинка
                    // всё равно декодируется — кошка (5 кадров), корзина, меню в каждой ячейке программы (Р-41).
                    Loader {
                        anchors.fill: parent
                        active: slot.e.t === "launcher" && dv.launcherIcon !== ""
                        sourceComponent: Image {
                            anchors.fill: parent
                            anchors.margins: Math.round(dv.icon * 0.06)
                            source: dv.launcherIcon ? "file://" + dv.launcherIcon : ""
                            sourceSize: Qt.size(dv.iconPx, dv.iconPx)
                            fillMode: Image.PreserveAspectFit
                            mipmap: false
                            smooth: true
                            antialiasing: true
                        }
                    }

                    Loader {
                        anchors.fill: parent
                        active: slot.e.t === "launcher" && dv.launcherIcon === ""
                        sourceComponent: Rectangle {
                            anchors.fill: parent
                            radius: width * 0.27
                            color: JD.accentBlue  // свой знак — цвета акцента островка, а не своего синего
                            border.width: 1
                            border.color: Qt.rgba(1, 1, 1, 0.22)
                            Grid {
                                anchors.centerIn: parent
                                rows: 3
                                columns: 3
                                spacing: Math.max(2, Math.round(dv.icon * 0.12))
                                Repeater {
                                    model: 9
                                    delegate: Rectangle {
                                        width: Math.max(3, Math.round(dv.icon * 0.15))
                                        height: width
                                        radius: width / 2
                                        color: "#ffffff"
                                    }
                                }
                            }
                        }
                    }

                    Icon {
                        // Slight inset so filled theme plates (MacTahoe etc.) are not
                        // edge-to-edge in the cell — reads less "solid block", keeps aspect.
                        anchors.fill: parent
                        anchors.margins: Math.round(dv.icon * 0.02)
                        visible: slot.e.t === "app"
                        name: slot.e.icon || ""
                        fallback: "application-x-executable"
                        implicitSize: dv.icon
                        // Растр просят с запасом на увеличение: под курсором значок вырастает в
                        // полтора раза, и нарисованный по обычному размеру он там расплывается.
                        // Prefer ~3x for fine logos (Discord Clyde eyes).
                        renderSize: dv.iconPx
                        theme: true
                        syncLoad: true
                        iconPalette: String(JD.dockCfg.icon_style || "original").toLowerCase()
                        iconPaletteTint: {
                            const t = String(JD.dockCfg.icon_tint || "").trim()
                            return t ? t : "#7AC8FF"
                        }
                    }
                    Loader {
                        anchors.fill: parent
                        active: slot.e.t === "trash"
                        sourceComponent: Icon {
                            anchors.fill: parent
                            name: JD.trashFull ? "user-trash-full" : "user-trash"
                            fallback: "user-trash"
                            implicitSize: dv.icon
                            renderSize: dv.iconPx
                            theme: true
                            syncLoad: true
                        }
                    }
                    // Кнопка лотка: значки чужих программ за одной кнопкой, вместо полосы, которая
                    // занимает край экрана постоянно. Светится, пока полоса открыта, — иначе
                    // непонятно, нажата она или нет.
                    Loader {
                        anchors.fill: parent
                        active: slot.e.t === "tray"
                        sourceComponent: Item {
                        anchors.fill: parent
                        Rectangle {
                            anchors.centerIn: parent
                            width: dv.icon
                            height: dv.icon
                            radius: Math.round(dv.icon * 0.28)
                            color: JD.trayOn ? Qt.rgba(JD.accentBlue.r, JD.accentBlue.g, JD.accentBlue.b, 0.22)
                                             : Qt.rgba(1, 1, 1, 0.10)
                            Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                            Icon {
                                anchors.centerIn: parent
                                name: "layout-grid"
                                fallback: "view-grid"
                                implicitSize: Math.round(dv.icon * 0.58)
                                tint: JD.trayOn ? JD.accentBlue : JD.text1
                            }
                        }
                        }
                    }
                    Loader {
                        anchors.fill: parent
                        active: slot.e.t === "cat"
                        sourceComponent: DockCat {
                            anchors.centerIn: parent
                            cpu: JD.cpu
                            awake: dv.awake
                            sleepBelow: JD.dockCfg.cat_sleep_below || 0
                            size: dv.icon
                        }
                    }
                    Loader {
                        anchors.fill: parent
                        active: slot.e.t === "clock"
                        sourceComponent: DockClock {
                            anchors.centerIn: parent
                            awake: dv.awake
                            size: dv.icon
                        }
                    }
                }

                // Под грузом значок светится: цель перетаскивания обязана быть видна без сомнений.
                Rectangle {
                    visible: drop.containsDrag
                    anchors.centerIn: art
                    width: dv.icon * 1.5
                    height: width
                    radius: width / 2
                    color: Qt.rgba(JD.accentBlue.r, JD.accentBlue.g, JD.accentBlue.b, 0.3)
                    z: -1
                }

                // Открыто — отметка под значком. Оно же и подсказка, что значок не запустит
                // второе окно. Вид отметки — на вкус: точка, чёрточка, полоса или свечение.
                Rectangle {
                    visible: dv.mark !== "none"
                    width: dv.mark === "dot" ? (slot.wins.length > 1 ? 10 : 4)
                         : dv.mark === "line" ? Math.round(dv.icon * 0.42)
                         : dv.mark === "bar" ? Math.round(dv.icon * 0.66)
                         : Math.round(dv.icon * 0.8)
                    height: dv.mark === "bar" ? 3 : dv.mark === "glow" ? Math.round(dv.icon * 0.8) : 4
                    radius: height / 2
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: dv.mark === "glow"
                       ? (dv.atTop ? dv.rowTop : dv.rowBottom - dv.icon * 1.08) + (dv.icon * 1.08 - height) / 2
                       : dv.atTop ? dv.rowTop - height - 3
                         : dv.rowBottom + 3
                    z: dv.mark === "glow" ? -1 : 0
                    color: slot.active ? JD.accentBlue : Qt.rgba(1, 1, 1, 0.55)
                    // Появляется и исчезает, а не мигает: окно закрыли — отметка уходит, уменьшаясь.
                    opacity: !slot.running ? 0 : dv.mark === "glow" ? 0.28 : 1
                    scale: slot.running ? 1 : 0.7
                    Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                    Behavior on opacity { enabled: JD.animOn; NumberAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                    Behavior on scale { enabled: JD.animOn; NumberAnimation { duration: JD.durFast; easing.type: Easing.OutBack } }
                }

                // Отскок при запуске: программа открывается не мгновенно, и без него неясно,
                // услышали нажатие или нет. Три затухающих скачка — не больше: док не мультфильм.
                property real bounce: 0
                readonly property bool launching: dv.bouncing !== "" && dv.bouncing === (e.key || e.t)
                onLaunchingChanged: if (launching) bounceAnim.restart()
                SequentialAnimation {
                    id: bounceAnim
                    loops: 3
                    NumberAnimation { target: slot; property: "bounce"; to: dv.atTop ? 13 : -13
                                      duration: 190; easing.type: Easing.OutQuad }
                    NumberAnimation { target: slot; property: "bounce"; to: 0
                                      duration: 240; easing.type: Easing.OutQuad }
                }

                // Запомнить, какой закреплённый значок нажали. Сам жест ведёт DragHandler на
                // карточке — он не умирает, когда Repeater переставляет делегаты.
                PointHandler {
                    enabled: dv.reorder && slot.e.t === "app" && !!slot.e.key
                    acceptedButtons: Qt.LeftButton
                    onActiveChanged: {
                        if (active) dv.pressKey = slot.e.key
                        else if (!dockReorder.active && dv.dragKey === "") dv.pressKey = ""
                    }
                }

                // Имя под значком — режим «всегда». Оно обрезается по ячейке, а не раздвигает её:
                // док, у которого ширина ячейки зависит от длины имени, перестаёт быть ровным рядом.
                Text {
                    visible: dv.labelMode === "always" && slot.e.t !== "sep" && !!text
                    width: parent.width - 4
                    x: 2
                    y: card.height - dv.labelRoom
                    horizontalAlignment: Text.AlignHCenter
                    elide: Text.ElideRight
                    textFormat: Text.PlainText
                    font.family: JD.fontFamily
                    font.pixelSize: 10
                    color: slot.running ? JD.text1 : JD.text2
                    // Значок меню подписывать нечем: «Программы» в ячейку не влезает и обрезается
                    // в «Програм…», а яблоко и так понятно.
                    text: slot.e.t === "app" ? (slot.e.name || "")
                        : slot.e.t === "trash" ? JD.tr("Корзина")
                        : slot.e.t === "tray" ? JD.tr("Лоток") : ""
                }

                // Колесо по значку перебирает окна этой программы — так же, как в доке макоси и в
                // Dockish. Программе с одним окном перебирать нечего, и колесо там молчит.
                WheelHandler {
                    enabled: slot.wins.length > 1
                    onWheel: event => {
                        if (Math.abs(event.angleDelta.y) < 30) return
                        dv.cycle(slot.wins, event.angleDelta.y < 0 ? 1 : -1)
                        event.accepted = true
                    }
                }

                // Бросить файл на значок — отдать его этой программе, на корзину — выбросить. Это
                // то, ради чего док вообще стоит на краю экрана: до него дотягиваются, не отпуская
                // перетаскиваемое. Значок под грузом приподнимается и светится — иначе непонятно,
                // попал ты в него или в соседа, а попасть надо в один из тридцати.
                DropArea {
                    id: drop
                    anchors.fill: parent
                    enabled: slot.e.t === "app" || slot.e.t === "trash"
                    onDropped: event => {
                        if (!event.hasUrls || !event.urls.length) return
                        if (slot.e.t === "trash") JD.dropToTrash(event.urls)
                        else { dv.startBounce(slot.e); JD.dropOn(slot.e, event.urls) }
                        event.accept(Qt.CopyAction)
                    }
                }

                HoverHandler { enabled: slot.e.t !== "sep"; cursorShape: Qt.PointingHandCursor }
                TapHandler {
                    id: slotTap
                    enabled: slot.e.t !== "sep"
                    gesturePolicy: TapHandler.ReleaseWithinBounds
                    // В режиме колеса нажимается то, что защёлкнуто, а не то, под чем курсор: иначе
                    // бывает случай, когда увеличено одно, а запускается другое, — а этого не
                    // должно быть никогда.
                    onTapped: {
                        const e = dv.wheel && dv.committed >= 0 && dv.committed < dv.lane.length
                                ? dv.lane[dv.committed] : slot.e
                        dv.press(e, e.wins || [])
                    }
                }
                // Средняя кнопка закрывает окно. Это самый короткий путь из всех: до «закрыть» в
                // меню правой кнопки три движения, до крестика в чужом заголовке — прицеливание, а
                // здесь значок уже под курсором и уже увеличен. Одно окно — закроется оно; несколько
                // — то, что сейчас наверху, по одному на нажатие, а не все разом: «закрыть всё»
                // средней кнопкой было бы ловушкой.
                TapHandler {
                    enabled: slot.wins.length > 0
                    acceptedButtons: Qt.MiddleButton
                    gesturePolicy: TapHandler.ReleaseWithinBounds
                    onTapped: {
                        const wins = slot.wins
                        const front = wins.find(w => w.active && !w.minimized) || wins.find(w => !w.minimized) || wins[0]
                        if (front) JD.windowDo("close", front.id)
                    }
                }
                TapHandler {
                    enabled: slot.e.t !== "sep"
                    acceptedButtons: Qt.RightButton
                    gesturePolicy: TapHandler.ReleaseWithinBounds
                    onTapped: {
                        // Второй раз по тому же значку — закрыть: иначе единственный способ убрать
                        // меню это целиться мимо, а мимо ещё надо попасть.
                        if (dv.ctxEntry === slot.e) { dv.closeCtx(); return }
                        dv.openCtx(slot.e, slot.wins, slot.g.x + slot.g.w / 2)
                    }
                }
            }
        }
    }


    // Tell the genie effect / overlay where each dock icon sits on the screen.
    function publishIcons() {
        const icons = ({})
        for (let i = 0; i < lane.length; i++) {
            const e = lane[i]
            if (e.t !== "app") continue
            const g = geom[i]
            if (!g) continue
            const r = JD.dockIconScreenRect(g)
            if (!r) continue
            if (e.key) icons[e.key] = r
            if (e.id) icons[String(e.id).toLowerCase()] = r
            // Per-window slots (octium profiles) and appId aliases.
            for (const w of (e.wins || [])) {
                if (w && w.id) icons[String(w.id)] = r
                if (w && w.app) icons[String(w.app).toLowerCase()] = r
            }
            // Bare app id from key app:foo
            if (e.key && e.key.indexOf(":") > 0)
                icons[e.key.split(":").slice(1).join(":").toLowerCase()] = r
        }
        icons["*"] = { x: Math.round(JD.screenWidth / 2 - 24),
                       y: Math.round(dv.atTop ? 8 : JD.screenHeight - 56), w: 48, h: 48 }
        JD.publishDockIcons(icons)
    }
    Timer {
        id: iconPublish
        interval: 280
        onTriggered: dv.publishIcons()
    }
    // Do NOT republish on every magnify geom tick — that rewrote kwinrc + reconfigureEffect
    // dozens of times per second and froze Plasma / blanked dock icons. Rest positions on
    // lane / dockRect / windows changes are enough for the genie effect.
    onAwakeChanged: if (awake) { iconPublish.restart(); jelly(0.8) }
    // Желе (п. 36): карточка выезжает сплюснутой и пружинит, как капля, — ширина при этом
    // раздаётся в стороны, будто объём сохраняется. По стеклу пробегает рябь.
    property real squash: 1
    function jelly(k) {
        if (!JD.animOn || !JD.glassOn) return
        jellyAnim.from = k
        jellyAnim.restart()
        lens.kick()
    }
    SpringAnimation { id: jellyAnim; target: dv; property: "squash"; to: 1; spring: 4.5; damping: 0.16; epsilon: 0.002 }
    Connections {
        target: JD
        function onDockRectChanged() { iconPublish.restart() }
        function onWindowsChanged() { iconPublish.restart() }
    }

    // ───────────── подпись под курсором ─────────────
    //
    // Не сразу: подпись, выскакивающая в тот же миг, превращает проход вдоль дока в мельтешение
    // плашек. Полсекунды — это ровно «я тут остановился и смотрю».
    property bool tipShown: false
    property string tipFor: ""
    // shell.qml mask + EdgeReveal.keepVisible need these from outside DockView.
    readonly property Item tipItem: tip
    readonly property Item ctxItem: ctx
    readonly property bool tipHovered: tipHover.hovered
    readonly property bool dockUiActive: engaged || tipHovered || tipShown || !!ctxEntry
    Timer { id: tipWait; interval: 480; onTriggered: dv.tipShown = true }
    onFocusedChanged: {
        const key = focused ? (focused.key || focused.t) : ""
        if (key === tipFor) return
        tipFor = key
        // Подпись уже открыта — соседний значок меняет её на месте: ждать полсекунды у каждого, когда
        // человек как раз просматривает окна, незачем.
        if (key && tipShown && labels && dragKey === "") return
        tipShown = false
        if (key && labels && dragKey === "") tipWait.restart(); else tipWait.stop()
    }

    Rectangle {
        id: tip
        // Пока значок несут рукой, подписи быть не должно. focused — это ячейка под курсором, а при
        // перетаскивании ячейки едут сами: человек тащил Discord, значки сдвинулись, и над курсором
        // оказался Roblox — плашка называла чужую программу и висела не там, где рука.
        readonly property bool want: dv.labelMode === "hover" && dv.tipShown && !!dv.focused
                                     && !ctx.visible && dv.dragKey === ""
        // О чём подпись. Курсор ушёл — focused сразу пуст, а плашка ещё гаснет: без памяти о последнем значке
        // она на прощание схлопывалась в пустую пилюлю.
        property var held: null
        readonly property var entry: dv.focused || held
        Connections { target: dv; function onFocusedChanged() { if (dv.focused) tip.held = dv.focused } }
        readonly property string text: !entry ? ""
            : entry.t === "launcher" ? "Программы"
            : entry.t === "trash" ? (JD.trashFull ? "Корзина — не пуста" : "Корзина пуста")
            : entry.t === "cat" ? "Процессор " + Math.round(JD.cpu) + "%"
            : entry.t === "clock" ? Qt.formatDate(new Date(), "d MMMM, dddd")
            : (entry.name || "")
        readonly property var wins: entry && entry.wins ? entry.wins : []
        // Карточки — когда KWin отдаёт живые окна (JD.peekGranted) или когда есть хоть один снимок.
        // Never show empty blue frames with the app logo — that looked like a broken teleport tip.
        readonly property bool thumbsReady: {
            const _ = JD.thumbs
            if (!dv.preview || wins.length === 0) return false
            if (JD.peekGranted) return true
            if (JD.thumbCaptureBroken) return false
            for (let i = 0; i < Math.min(wins.length, 5); i++) {
                if (JD.thumbPath(wins[i].id)) return true
            }
            return false
        }
        readonly property bool showsThumbs: thumbsReady
        // Список окон под именем программы нужен, только если он говорит что-то новое. У Equibop,
        // Discord и десятка других единственное окно называется ровно так же, как программа, — и
        // подсказка печатала «Equibop» дважды, одно под другим. Несколько окон перечислять надо
        // всегда; свёрнутое — тоже (пометка «свёрнуто» это новость); а одинокое окно с тем же
        // именем или вовсе без названия не добавляет ничего.
        readonly property bool winListAdds: {
            if (wins.length !== 1) return wins.length > 0
            if (wins[0].minimized) return true
            const plain = s => String(s || "").trim().toLowerCase().replace(/\s+/g, " ")
            const title = plain(wins[0].title)
            return !!title && title !== plain(text)
        }
        // Compact window-title list (macOS/KDE style) when preview is on but thumbs unavailable.
        readonly property bool showsWinList: dv.preview && winListAdds && !showsThumbs
        readonly property bool expanded: showsThumbs || showsWinList
        // Громкость программы прямо в подсказке (Р-49): тот же ручей, что у правой кнопки. Ползунок виден,
        // только когда программа что-то играет, а колесо над подсказкой крутит громкость и без него.
        readonly property var streams: entry ? audio.streamsFor(entry) : []
        readonly property real volume: audio.volumeOf(streams)
        readonly property bool muted: audio.mutedOf(streams)
        readonly property real volH: expanded && streams.length ? 26 : 0
        readonly property int at: dv.focused ? dv.focused.i : -1
        // Ask for thumbs in the background; tip stays classic until a JPEG lands (or capture is marked broken).
        onWinsChanged: tip.requestThumbs()
        onWantChanged: {
            if (want) tip.requestThumbs()
            else { frozenX = liveX; frozenY = liveY }
        }
        function requestThumbs() {
            if (!want || !dv.preview || JD.peekGranted || JD.thumbCaptureBroken) return
            // Снимок — это вырезка из картинки всего экрана, и честен он только для окна наверху: под
            // остальными карточками оказывалось то, что лежало поверх них. Прочим остаётся прошлый снимок
            // или значок программы.
            for (const w of wins.slice(0, thumbN))
                if (w && w.id && w.active && !w.private) JD.requestThumb(w.id)
        }
        // Cap tip width. Chromium/Electron page titles are huge; sizing from
        // titleLab.implicitWidth made a full-width black strip that looked like a broken
        // Helium/CSD title bar floating above the dock — not a real window decoration.
        readonly property real tipMax: Math.min(360, Math.max(200, Math.round(dv.width * 0.42)))
        // Миниатюры в этот предел не влезали: две карточки по 148 шире плашки и торчали за её
        // края тёмным пятном поверх дока (9 ноя, «ЧТО ЭТО»). Плашку с миниатюрами растят по ним,
        // а сколько их показать, решает ширина дока.
        readonly property int thumbN: Math.max(1, Math.min(5, Math.floor((dv.width - 8) / 232)))
        width: showsThumbs ? Math.max(Math.min(tipMax, tipText.implicitWidth + 20), winRow.implicitWidth + 16)
             : Math.min(tipMax,
                        showsWinList ? Math.max(tipText.implicitWidth + 20, winList.implicitWidth + 20)
                      : tipText.implicitWidth + 20)
        height: showsThumbs ? 28 + winRow.implicitHeight + 10 + volH
              : showsWinList ? 28 + winList.implicitHeight + 8 + volH
              : 26
        radius: expanded ? 14 : 13
        color: Qt.rgba(0, 0, 0, 0.9)
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.12)
        // Live geometry while shown; freeze last spot while fading out (no lag-slide up-left).
        readonly property real liveX: {
            const g = at >= 0 && at < dv.geom.length ? dv.geom[at] : null
            return Math.max(0, Math.min(dv.width - width, (g ? g.x + g.w / 2 : 0) - width / 2))
        }
        readonly property real liveY: dv.atTop ? card.height + 10 : dv.height - card.height - height - 10
        property real frozenX: 0
        property real frozenY: 0
        x: want ? liveX : frozenX
        y: want ? liveY : frozenY
        opacity: want ? 1 : 0
        visible: opacity > 0.01
        // Opacity fade only — no Behavior on x/y/width/height/scale (those caused the wild leave slide).
        Behavior on opacity { enabled: JD.animOn; NumberAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
        Label1 {
            id: tipText
            anchors { top: parent.top; topMargin: 5; horizontalCenter: parent.horizontalCenter }
            width: Math.min(implicitWidth, tip.tipMax - 20)
            elide: Text.ElideRight
            text: tip.text
        }
        // ─── карточки окон ───
        Row {
            id: winRow
            visible: tip.showsThumbs
            anchors { top: tipText.bottom; topMargin: 6; horizontalCenter: parent.horizontalCenter }
            spacing: 8
            Repeater {
                // Число, а не сам список: список приходит новым на каждый сдвиг любого окна, и карточки
                // пересоздавались бы вместе с потоками — картинка мигала бы.
                model: tip.visible && dv.preview ? Math.min(tip.wins.length, tip.thumbN) : 0
                delegate: Item {
                    id: cardWin
                    required property int index
                    readonly property var w: tip.wins[index] || ({})
                    readonly property string thumb: { const _ = JD.thumbs; return JD.thumbPath(w.id) }
                    readonly property bool live: !!peekLoad.item && peekLoad.item.ready
                    readonly property real picH: 116
                    width: 12 + Math.round(Math.max(96, Math.min(212, picH * (w.w > 0 && w.h > 0 ? w.w / w.h : 1.6))))
                    height: picH + 34
                    Rectangle {
                        anchors.fill: parent
                        radius: 10
                        color: Qt.rgba(1, 1, 1, thumbCardHover.hovered ? 0.16 : 0.06)
                        border.width: cardWin.w.active ? 2 : 1
                        border.color: cardWin.w.active ? JD.accentBlue : Qt.rgba(1, 1, 1, 0.14)
                    }
                    Label2 {
                        anchors { left: parent.left; right: closeWin.left; top: parent.top; leftMargin: 8; rightMargin: 2; topMargin: 6 }
                        font.pixelSize: 11
                        elide: Text.ElideRight
                        color: cardWin.w.minimized ? JD.text3 : JD.text1
                        text: (cardWin.w.title || "").trim() || "без названия"
                    }
                    Rectangle {
                        id: closeWin
                        anchors { right: parent.right; top: parent.top; margins: 3 }
                        width: 20; height: 20; radius: 10
                        // Место занято всегда, иначе заголовок прыгал бы под курсором.
                        opacity: thumbCardHover.hovered ? 1 : 0
                        color: closeHover.hovered ? JD.accentRed : Qt.rgba(1, 1, 1, 0.12)
                        Icon { anchors.centerIn: parent; name: "x"; implicitSize: 12 }
                        HoverHandler { id: closeHover; cursorShape: Qt.PointingHandCursor }
                        TapHandler {
                            gesturePolicy: TapHandler.ReleaseWithinBounds
                            onTapped: JD.windowDo("close", String(cardWin.w.id))
                        }
                    }
                    Rectangle {
                        anchors { fill: parent; topMargin: 27; leftMargin: 6; rightMargin: 6; bottomMargin: 7 }
                        radius: 6
                        color: Qt.rgba(0, 0, 0, 0.45)
                        Icon {
                            anchors.centerIn: parent
                            visible: !cardWin.live && !shotPic.visible
                            theme: true
                            name: tip.entry ? tip.entry.icon || "" : ""
                            implicitSize: 44
                            opacity: cardWin.w.minimized ? 0.6 : 1
                        }
                        Image {
                            id: shotPic
                            anchors.fill: parent
                            fillMode: Image.PreserveAspectFit
                            asynchronous: true
                            cache: false
                            visible: !!cardWin.thumb && !cardWin.live && !cardWin.w.private
                            source: cardWin.thumb ? "file://" + cardWin.thumb : ""
                        }
                        Loader {
                            id: peekLoad
                            anchors.fill: parent
                            active: !JD.peekMissing && !!cardWin.w.id && !cardWin.w.private
                            source: "WindowPeek.qml"
                            onStatusChanged: if (status === Loader.Error) JD.peekMissing = true
                            onLoaded: item.uuid = Qt.binding(() => String(cardWin.w.id || ""))
                        }
                        Connections {
                            target: peekLoad.item
                            function onGrantedChanged() { if (peekLoad.item && peekLoad.item.granted) JD.peekGranted = true }
                        }
                    }
                    HoverHandler { id: thumbCardHover; cursorShape: Qt.PointingHandCursor }
                    TapHandler {
                        onTapped: {
                            if (closeHover.hovered) return
                            JD.windowDo("focus", String(cardWin.w.id))
                            dv.tipShown = false
                        }
                    }
                    TapHandler { acceptedButtons: Qt.MiddleButton; onTapped: JD.windowDo("close", String(cardWin.w.id)) }
                }
            }
        }
        // ─── clean macOS-style tip: compact clickable window titles, no empty frames ───
        Column {
            id: winList
            visible: tip.showsWinList
            anchors { top: tipText.bottom; topMargin: 4; horizontalCenter: parent.horizontalCenter }
            spacing: 2
            width: Math.min(tip.tipMax - 20, Math.max(160, tipText.implicitWidth))
            Repeater {
                model: tip.showsWinList ? tip.wins.slice(0, 5) : []
                delegate: Item {
                    required property var modelData
                    // Width from tip cap + app name — never from the raw page title
                    // (titleLab.implicitWidth stretched Helium tips across the screen).
                    width: winList.width
                    height: 22
                    Rectangle {
                        anchors.fill: parent
                        radius: 6
                        color: Qt.rgba(1, 1, 1, winRowHover.hovered ? 0.12 : 0)
                    }
                    Label2 {
                        id: titleLab
                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 8; rightMargin: 8 }
                        font.pixelSize: 11
                        elide: Text.ElideRight
                        color: modelData.minimized ? JD.text3 : (modelData.active ? JD.accentBlue : JD.text1)
                        text: ((modelData.title || "").trim() || "без названия") + (modelData.minimized ? " · свёрнуто" : "")
                    }
                    HoverHandler { id: winRowHover }
                    TapHandler {
                        onTapped: {
                            JD.windowDo("focus", String(modelData.id))
                            dv.tipShown = false
                        }
                    }
                }
            }
            Label2 {
                visible: tip.showsWinList && tip.wins.length > 5
                anchors.horizontalCenter: parent.horizontalCenter
                font.pixelSize: 11
                color: JD.text3
                text: "и ещё " + (tip.wins.length - 5)
            }
        }
        Label2 {
            visible: tip.showsThumbs && tip.wins.length > tip.thumbN
            anchors { top: winRow.bottom; topMargin: 2; horizontalCenter: parent.horizontalCenter }
            font.pixelSize: 11
            color: JD.text3
            text: "и ещё " + (tip.wins.length - tip.thumbN)
        }
        Item {
            visible: tip.volH > 0
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom; bottomMargin: 6 }
            height: 18
            Row {
                anchors { left: parent.left; right: parent.right; leftMargin: 12; rightMargin: 12; verticalCenter: parent.verticalCenter }
                spacing: 8
                Icon {
                    anchors.verticalCenter: parent.verticalCenter
                    name: tip.muted ? "volume-x" : tip.volume > 0.5 ? "volume-2" : "volume-1"
                    implicitSize: 14
                    tint: tip.muted ? JD.text3 : JD.text1
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                    TapHandler { gesturePolicy: TapHandler.ReleaseWithinBounds; onTapped: audio.setMuted(tip.streams, !tip.muted) }
                }
                Rectangle {
                    id: tipVolTrack
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width - 14 - 8 - 34 - 8
                    height: 7
                    radius: 3.5
                    color: Qt.rgba(1, 1, 1, 0.18)
                    Rectangle {
                        height: parent.height
                        radius: parent.radius
                        width: parent.width * Math.max(0, Math.min(1, tip.volume))
                        color: tip.muted ? JD.text3 : JD.accentBlue
                    }
                    // Ловить мимо полоски тоже: в 7 пикселей рукой не попасть, и «громкость не работает»
                    // было именно про это. Выше ста тут не пускаем — усиление только в микшере.
                    HoverHandler { margin: 7; cursorShape: Qt.PointingHandCursor }
                    DragHandler {
                        target: null
                        margin: 7
                        yAxis.enabled: false
                        onCentroidChanged: if (active) audio.setVolume(tip.streams, Math.min(1, centroid.position.x / tipVolTrack.width))
                    }
                    TapHandler {
                        margin: 7
                        gesturePolicy: TapHandler.ReleaseWithinBounds
                        // запас слева лежит на значке «без звука» — его нажатие не громкость
                        onSingleTapped: eventPoint => { if (eventPoint.position.x > -4) audio.setVolume(tip.streams, Math.min(1, eventPoint.position.x / tipVolTrack.width)) }
                    }
                }
                Label2 {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 34
                    horizontalAlignment: Text.AlignRight
                    font.pixelSize: 11
                    color: JD.text3
                    text: Math.round(Math.max(0, tip.volume) * 100) + "%"
                }
            }
        }
        WheelHandler {
            enabled: tip.streams.length > 0
            onWheel: e => audio.setVolume(tip.streams, Math.max(0, tip.volume) + (e.angleDelta.y > 0 ? 0.05 : -0.05))
        }
        // Pointer over the tip counts as still on the dock (do not leaveLane / autohide).
        HoverHandler {
            id: tipHover
            onHoveredChanged: {
                if (hovered) { dv.cancelLeave(); dv.engaged = true }
                else if (!cardHover.hovered && !edgeHover.hovered) dv.leaveLane()
                dv.wake()
            }
        }
    }

    // ───────────── правая кнопка ─────────────
    //
    // Не системное меню, а свои три строки: закрепить, закрыть, настройки. Столько и нужно — всё
    // остальное у программы есть в её собственном окне.
    DockAudio { id: audio }

    // ───────────── стопка ─────────────
    property var stackEntry: null
    property var stackItems: []
    property real stackAt: 0
    function openStack(e) {
        if (!e || !e.id) return
        closeCtx()
        if (stackEntry && stackEntry.id === e.id) { closeStack(); return }
        stackEntry = e
        stackItems = []
        const i = lane.findIndex(s => s.key === e.key)
        stackAt = i >= 0 && geom[i] ? geom[i].x + geom[i].w / 2 : dv.width / 2
        JD.folderList(e.id)
    }
    function closeStack() { stackEntry = null; stackItems = [] }
    Connections {
        target: JD
        function onFolderItemsChanged() {
            if (dv.stackEntry && JD.folderPath === dv.stackEntry.id) dv.stackItems = JD.folderItems
        }
    }

    property var ctxEntry: null
    property var ctxWins: []
    property string ctxConfirm: ""     // пункт, который ждёт второго щелчка
    property real ctxAt: 0
    // Ручьи звука той программы, по которой нажали правой кнопкой. Пересчитываются, когда меняется
    // и выбор, и сам список ручьёв: программа могла заиграть уже после открытия меню.
    readonly property var ctxStreams: ctxEntry ? audio.streamsFor(ctxEntry) : []
    readonly property real ctxVolume: audio.volumeOf(ctxStreams)
    readonly property bool ctxMuted: audio.mutedOf(ctxStreams)
    function openCtx(e, wins, at) {
        if (e.t === "sep") return
        ctxEntry = e; ctxWins = wins || []; ctxAt = at; ctxConfirm = ""
        ctxClose.stop()
    }
    function closeCtx() { ctxEntry = null; ctxWins = []; ctxConfirm = "" }
    Timer { id: ctxClose; interval: 1400; onTriggered: dv.closeCtx() }

    // ───────────── стопка: что лежит в папке ─────────────
    //
    // Решёткой, а не списком: у файлов есть имена, но узнают их по значкам, и в решётке за один
    // взгляд видно вдвое больше. Папки первыми — это то, куда идут дальше, а файлы то, что берут.
    Rectangle {
        id: stack
        visible: !!dv.stackEntry
        width: Math.min(dv.width - 24, 92 * Math.max(1, Math.min(5, dv.stackItems.length)) + 24)
        height: Math.min(360, stackGrid.contentHeight + (stackMore.visible ? 46 : 22))
        radius: 18
        color: Qt.rgba(0, 0, 0, 0.92)
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.12)
        x: Math.max(0, Math.min(dv.width - width, dv.stackAt - width / 2))
        y: dv.atTop ? card.height + 10 : dv.height - card.height - height - 10
        HoverHandler { }

        GridView {
            id: stackGrid
            anchors { fill: parent; margins: 11; bottomMargin: stackMore.visible ? 34 : 11 }
            clip: true
            cellWidth: 92
            cellHeight: 84
            model: dv.stackItems
            boundsBehavior: Flickable.StopAtBounds
            delegate: Item {
                required property var modelData
                width: 92
                height: 84
                Rectangle {
                    anchors.fill: parent
                    anchors.margins: 3
                    radius: 10
                    color: cellHover.hovered ? JD.fill1 : "transparent"
                    Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                }
                Column {
                    anchors.centerIn: parent
                    spacing: 5
                    Icon {
                        anchors.horizontalCenter: parent.horizontalCenter
                        name: modelData.dir ? "folder" : "file"
                        fallback: modelData.dir ? "folder" : "text-x-generic"
                        implicitSize: 30
                        theme: true
                    }
                    Text {
                        width: 82
                        horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideMiddle
                        maximumLineCount: 2
                        wrapMode: Text.Wrap
                        font.family: JD.fontFamily
                        font.pixelSize: 10
                        color: JD.text2
                        text: modelData.name
                    }
                }
                HoverHandler { id: cellHover; cursorShape: Qt.PointingHandCursor }
                TapHandler {
                    gesturePolicy: TapHandler.ReleaseWithinBounds
                    onTapped: { JD.folderOpen(modelData.path); dv.closeStack() }
                }
            }
        }

        // Папка может быть большой, и честнее сказать, сколько осталось за краем, чем молча
        // показать первые сорок и сделать вид, что это всё.
        Label2 {
            id: stackMore
            visible: JD.folderMore > 0
            anchors { left: parent.left; bottom: parent.bottom; leftMargin: 14; bottomMargin: 10 }
            font.pixelSize: 11
            color: JD.text3
            text: JD.tr("…и ещё ") + JD.folderMore
        }
        PillButton {
            visible: !!dv.stackEntry
            anchors { right: parent.right; bottom: parent.bottom; rightMargin: 11; bottomMargin: 7 }
            height: 24
            label: JD.tr("Открыть папку")
            onClicked: { JD.folderOpen(dv.stackEntry.id); dv.closeStack() }
        }
    }

    Rectangle {
        id: ctx
        visible: !!dv.ctxEntry
        width: Math.max(dv.ctxStreams.length ? 272 : 210, dv.ctxWins.length ? 264 : 0)
        height: ctxRows.implicitHeight + 12
        radius: 14
        color: Qt.rgba(0, 0, 0, 0.9)
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.12)
        x: Math.max(0, Math.min(dv.width - width, dv.ctxAt - width / 2))
        y: dv.atTop ? card.height + 8 : dv.height - card.height - height - 8
        HoverHandler { onHoveredChanged: hovered ? ctxClose.stop() : ctxClose.restart() }
        Column {
            id: ctxRows
            y: 6
            width: parent.width

            // ───────────── громкость этой программы ─────────────
            //
            // Системная громкость — это громкость всего сразу, и когда мешает один Discord, крутить
            // приходится весь звук. Ползунок появляется только тогда, когда программа действительно
            // что-то играет: пустой ползунок у молчащего значка — обещание, которого он не держит.
            Item {
                width: parent.width
                height: dv.ctxStreams.length ? 42 : 0
                visible: dv.ctxStreams.length > 0
                Row {
                    anchors { left: parent.left; right: parent.right; leftMargin: 12; rightMargin: 12
                              verticalCenter: parent.verticalCenter }
                    spacing: 9
                    Icon {
                        anchors.verticalCenter: parent.verticalCenter
                        name: dv.ctxMuted ? "volume-x" : dv.ctxVolume > 0.5 ? "volume-2" : "volume-1"
                        implicitSize: 15
                        tint: dv.ctxMuted ? JD.text3 : JD.text1
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                        TapHandler {
                            gesturePolicy: TapHandler.ReleaseWithinBounds
                            onTapped: audio.setMuted(dv.ctxStreams, !dv.ctxMuted)
                        }
                    }
                    // Полоска, за которую тянут. Значение отдаётся сразу, без пружин: звук — это то,
                    // что правят на слух, и задержка между рукой и громкостью тут недопустима.
                    Rectangle {
                        id: volTrack
                        anchors.verticalCenter: parent.verticalCenter
                        width: ctx.width - 24 - 15 - 9 - 40
                        height: 7
                        radius: 3.5
                        color: Qt.rgba(1, 1, 1, 0.18)
                        Rectangle {
                            height: parent.height
                            radius: parent.radius
                            width: parent.width * Math.max(0, Math.min(1, dv.ctxVolume))
                            color: dv.ctxMuted ? JD.text3 : JD.accentBlue
                        }
                        Rectangle {
                            width: 14
                            height: 14
                            radius: 7
                            color: "#ffffff"
                            y: (parent.height - height) / 2
                            x: Math.max(0, Math.min(parent.width - width,
                                        parent.width * Math.max(0, Math.min(1, dv.ctxVolume)) - width / 2))
                        }
                        // По всей высоте строки, а не по самой полоске (см. подсказку выше)
                        HoverHandler { margin: 16; cursorShape: Qt.PointingHandCursor }
                        DragHandler {
                            target: null
                            margin: 16
                            xAxis.enabled: true
                            yAxis.enabled: false
                            onCentroidChanged: if (active) audio.setVolume(dv.ctxStreams, Math.min(1, centroid.position.x / volTrack.width))
                        }
                        TapHandler {
                            margin: 16
                            gesturePolicy: TapHandler.ReleaseWithinBounds
                            onSingleTapped: eventPoint => { if (eventPoint.position.x > -4) audio.setVolume(dv.ctxStreams, Math.min(1, eventPoint.position.x / volTrack.width)) }
                        }
                    }
                    Label2 {
                        anchors.verticalCenter: parent.verticalCenter
                        width: 34
                        horizontalAlignment: Text.AlignRight
                        font.pixelSize: 11
                        color: JD.text3
                        text: Math.round(Math.max(0, dv.ctxVolume) * 100) + "%"
                    }
                }
            }
            Rectangle {
                visible: dv.ctxStreams.length > 0
                width: parent.width - 24
                x: 12
                height: 1
                color: Qt.rgba(1, 1, 1, 0.08)
            }

            Repeater {
                model: dv.ctxActions
                delegate: Item {
                    id: ctxRow
                    required property var modelData
                    readonly property bool sep: modelData.id === "sep"
                    readonly property bool asking: dv.ctxConfirm === modelData.id
                    width: parent.width
                    height: sep ? 9 : 32

                    Rectangle {
                        visible: ctxRow.sep
                        anchors.centerIn: parent
                        width: parent.width - 24
                        height: 1
                        color: Qt.rgba(1, 1, 1, 0.08)
                    }

                    Rectangle {
                        visible: !ctxRow.sep
                        anchors.fill: parent
                        color: ctxRow.asking ? Qt.rgba(1, 0.27, 0.23, 0.18)
                             : rowHover.hovered ? JD.fill1 : "transparent"
                        Behavior on color { enabled: JD.animOn; ColorAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                    }
                    Row {
                        visible: !ctxRow.sep
                        anchors.fill: parent
                        anchors.leftMargin: 12
                        anchors.rightMargin: ctxRow.modelData.closes ? 34 : 12
                        spacing: 9
                        Icon {
                            anchors.verticalCenter: parent.verticalCenter
                            name: ctxRow.asking ? "circle-alert" : ctxRow.modelData.icon
                            implicitSize: 15
                            tint: ctxRow.modelData.danger ? JD.accentRed
                                : ctxRow.modelData.dim ? JD.text3 : JD.text1
                        }
                        Label1 {
                            anchors.verticalCenter: parent.verticalCenter
                            width: parent.width - 15 - 9
                            text: ctxRow.asking ? ctxRow.modelData.confirm : ctxRow.modelData.label
                            color: ctxRow.modelData.danger ? JD.accentRed
                                 : ctxRow.modelData.dim ? JD.text3 : JD.text1
                        }
                    }

                    // Крестик у окна закрывает именно его. Он появляется под курсором, а не висит
                    // всегда: строка — это прежде всего «перейти к окну», и красный крестик у
                    // каждой строки превратил бы список окон в список кнопок «уничтожить».
                    Rectangle {
                        visible: !!ctxRow.modelData.closes
                        anchors { right: parent.right; rightMargin: 8; verticalCenter: parent.verticalCenter }
                        width: 22
                        height: 22
                        radius: 11
                        color: killHover.hovered ? Qt.rgba(1, 0.27, 0.23, 0.30) : "transparent"
                        opacity: rowHover.hovered || killHover.hovered ? 1 : 0
                        Behavior on opacity { enabled: JD.animOn; NumberAnimation { duration: JD.durFast; easing.type: JD.easeOut } }
                        Icon {
                            anchors.centerIn: parent
                            name: "x"
                            implicitSize: 12
                            tint: killHover.hovered ? JD.accentRed : JD.text2
                        }
                        HoverHandler { id: killHover; cursorShape: Qt.PointingHandCursor }
                        TapHandler {
                            gesturePolicy: TapHandler.ReleaseWithinBounds
                            onTapped: {
                                JD.windowDo("close", String(ctxRow.modelData.closes))
                                if (dv.ctxWins.length <= 1) dv.closeCtx()
                            }
                        }
                    }

                    HoverHandler { id: rowHover; enabled: !ctxRow.sep; cursorShape: Qt.PointingHandCursor }
                    TapHandler {
                        enabled: !ctxRow.sep
                        gesturePolicy: TapHandler.ReleaseWithinBounds
                        onTapped: {
                            // Необратимое ждёт второго щелчка по тому же пункту. Это не «вы
                            // уверены?» перед каждым действием — только перед тем, что нельзя
                            // отменить, и прямо на месте, без отдельного окна.
                            if (ctxRow.modelData.confirm && !ctxRow.asking) {
                                dv.ctxConfirm = ctxRow.modelData.id
                                ctxClose.restart()
                                return
                            }
                            dv.doCtx(ctxRow.modelData.id)
                            dv.closeCtx()
                        }
                    }
                }
            }
        }
    }

    readonly property var ctxActions: {
        const e = ctxEntry
        if (!e) return []
        // «Открыть» в меню того, что открывается обычным щелчком, — пункт-эхо: он ничего не добавляет.
        if (e.t === "launcher") return [{ id: "settings", label: "Настроить док", icon: "sliders-horizontal" }]
        // Очистить корзину предлагается только тогда, когда в ней что-то есть: пункт, который
        // ничего не делает, — обещание впустую. Он же и единственный необратимый в этом меню,
        // поэтому ждёт второго щелчка.
        if (e.t === "trash") {
            const rows = [{ id: "trash", label: "Открыть корзину", icon: "folder-open" }]
            if (JD.trashFull) rows.push({ id: "empty", label: "Очистить корзину", icon: "trash-2",
                                          danger: true, confirm: "Точно очистить?" })
            return rows
        }
        if (e.t === "cat") return [{ id: "load", label: "Нагрузка машины", icon: "cpu" },
                                   { id: "settings", label: "Настроить док", icon: "sliders-horizontal" }]
        if (e.t === "clock") return [{ id: "settings", label: "Настроить док", icon: "sliders-horizontal" }]
        // Запущенному щелчок только переключает окна, новое окно — отдельное действие. Незапущенный
        // открывается щелчком, и пункт «Открыть» был бы повтором.
        const out = ctxWins.length ? [{ id: "open", label: "Новое окно", icon: "plus" }] : []
        if (e.id) out.push(e.pinned ? { id: "unpin", label: "Убрать из дока", icon: "minus" }
                                    : { id: "pin", label: "Оставить в доке", icon: "plus" })
        // Окна перечислены поимённо. Раньше меню умело только «закрыть всё», и чтобы убрать одно
        // лишнее окно из шести, приходилось искать его самому. Строка ведёт к окну, крестик в
        // строке закрывает именно его.
        if (ctxWins.length) {
            out.push({ id: "sep" })
            for (let i = 0; i < ctxWins.length; i++) {
                const w = ctxWins[i]
                out.push({ id: "focus:" + w.id, closes: w.id, dim: !!w.minimized,
                           icon: w.minimized ? "chevron-down" : w.active ? "app-window" : "square",
                           label: JD.flat(w.title || e.name || "Окно") })
            }
            if (ctxWins.length > 1) {
                // Свернуть всё разом раньше делал щелчок по значку, но щелчок теперь ведёт по
                // окнам по кругу, и этому действию нужно место, откуда его не нажмёшь случайно.
                out.push({ id: "minimize", label: "Свернуть все окна", icon: "chevron-down" })
                out.push({ id: "close", label: "Закрыть все окна", icon: "x", danger: true })
            }
            out.push({ id: "sep" })
        }
        // Имя, значок, параметры запуска и автозапуск (пункт 10 его списка 28.12). Только для
        // программ с ярлыком: у папок и файлов в доке настраивать нечего.
        if (e.kind === "app" && e.id) out.push({ id: "edit", label: "Настроить приложение", icon: "pencil" })
        out.push({ id: "settings", label: "Настроить док", icon: "sliders-horizontal" })
        return out
    }


    // Колесо и щелчок по значку с несколькими окнами идут по кругу. Свернуть все
    // осталось в меню правой кнопки: щелчком это слишком легко нажать случайно.
    function cycle(wins, step, guard) {
        if (!wins || wins.length < 2) return
        const wait = guard === undefined ? 180 : guard
        const now = Date.now()
        if (wait && now - lastCycle < wait) return
        lastCycle = now
        let at = wins.findIndex(w => w.active && !w.minimized)
        if (at < 0) at = 0
        const next = wins[(at + step + wins.length) % wins.length]
        if (next) JD.windowDo("focus", next.id)
    }

    // Нажатие: яблоко открывает меню; не запущено — запустить; несколько окон — по кругу;
    // одно и уже сверху — свернуть. Функция пропала при переделке перетаскивания, и щелчок
    // по яблоку доходил сюда и падал: Property 'press' is not a function.
    function press(e, wins) {
        if (!e) return
        if (dragMoved) { dragMoved = false; return }
        if (ctxEntry) { closeCtx(); return }
        closeCtx()
        closeStack()
        if (e.t === "launcher") { JD.toggleStart(); return }
        if (JD.menuOpen) JD.closeMenu()
        if (e.t === "trash") { Quickshell.execDetached(["xdg-open", "trash:///"]); return }
        if (e.t === "tray") { JD.trayToggle(); return }
        if (e.t === "cat" || e.t === "clock") { JD.openTools(e.t === "cat" ? "load" : "emoji"); return }
        if (e.kind === "dir") { openStack(e); return }
        if (!wins || wins.length === 0) { startBounce(e); JD.dockRun(e); return }
        if (wins.length > 1) { cycle(wins, 1, 0); return }
        const front = wins.find(w => w.active && !w.minimized)
        if (front) {
            dv.remember(front.id, true)
            const g = e.i !== undefined && e.i < dv.geom.length ? dv.geom[e.i] : null
            const iconRect = g ? JD.dockIconScreenRect(g) : null
            JD.minimizeGenie(front, iconRect)
            return
        }
        const up = wins.find(w => !w.minimized) || wins[0]
        dv.remember(up.id, false)
        JD.windowDo("focus", up.id)
    }

    function doCtx(what) {
        const e = ctxEntry, wins = ctxWins
        if (what === "menu") JD.toggleStart()
        else if (what === "settings") JD.openSettings("panel-dock")
        else if (what === "edit") { JD.editApp = e.id; JD.openSettings("app") }
        else if (what === "trash") Quickshell.execDetached(["xdg-open", "trash:///"])
        else if (what === "empty") JD.send({ cmd: "trash_empty" })
        else if (what === "load") JD.openTools("load")
        else if (what === "open") JD.dockRun(e)
        else if (what === "pin") JD.dockPin(e.kind, e.id, true)
        else if (what === "unpin") JD.dockPin(e.kind, e.id, false)
        else if (what === "close") for (const w of wins) JD.windowDo("close", w.id)
        else if (what === "minimize") {
            const g = e && e.i !== undefined && e.i < dv.geom.length ? dv.geom[e.i] : null
            const iconRect = g ? JD.dockIconScreenRect(g) : null
            for (const w of wins) JD.minimizeGenie(w, iconRect)
        }
        else if (what.startsWith("focus:")) JD.windowDo("focus", what.slice(6))
    }

    function sameList(a, b) {
        if (!a || !b || a.length !== b.length) return false
        for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false
        return true
    }

    // Порядок незакреплённых помним сами. Список окон демон присылает как получится,
    // и без памяти значок на мгновение встаёт в другое место — чаще всего ближе к яблоку.
    function refreshRunMemo() {
        if (dragKey !== "" || dropAnim || (laneHold && laneHold.length)) return
        const taken = ({})
        for (const it of (JD.dockItems || [])) taken[it.key] = true
        const raw = []
        const g = grouped
        if (!g || !g.order) return
        for (const k of g.order) if (!taken[k] && g.by[k]) raw.push(k)
        const alive = ({})
        for (const k of raw) alive[k] = true
        const src = appOrder.length ? appOrder : runMemo
        const out = []
        const seen = ({})
        for (const k of src) if (!taken[k] && alive[k] && !seen[k]) { out.push(k); seen[k] = true }
        for (const k of raw) if (!seen[k]) { out.push(k); seen[k] = true }
        if (!sameList(out, runMemo)) runMemo = out
    }

    // Какой значок программы сейчас под сценой X — и закреплённый, и просто открытый.
    function appKeyAtSceneX(sceneX) {
        const local = sceneX - dv.x - card.x
        const moved = slideOn && dragDest.length === lane.length
        for (let i = 0; i < lane.length; i++) {
            const e = lane[i]
            if (!e || e.t !== "app" || !e.key) continue
            const g = geom[moved ? dragDest[i] : i]
            if (g && local >= g.x && local < g.x + g.w) return e.key
        }
        return ""
    }

    function pinnedKeyAtSceneX(sceneX) { return appKeyAtSceneX(sceneX) }

    function appKeysNow() {
        const keys = []
        for (let i = 0; i < lane.length; i++) {
            const e = lane[i]
            if (e && e.t === "app" && e.key) keys.push(e.key)
        }
        return keys
    }

    function pinnedKeysNow() {
        const keys = []
        for (let i = 0; i < lane.length; i++) {
            const e = lane[i]
            if (e && e.t === "app" && e.pinned && e.key) keys.push(e.key)
        }
        return keys
    }

    // Порядок значков → в какой ячейке стоит каждый. Яблоко, черты и часы стоят на своих местах.
    function destMap(order) {
        const n = lane.length
        const out = []
        for (let i = 0; i < n; i++) out.push(i)
        const spots = []
        const srcOf = ({})
        for (let i = 0; i < n; i++)
            if (lane[i].t === "app" && lane[i].key) { spots.push(i); srcOf[lane[i].key] = i }
        for (let h = 0; h < order.length && h < spots.length; h++)
            if (srcOf[order[h]] !== undefined) out[srcOf[order[h]]] = spots[h]
        return out
    }

    // Взяли значок. Модель не переписываем: новый массив в полосе пересоздал бы делегаты
    // и оборвал бы жест. Курсор записывается до dragKey, чтобы значок не вспыхнул у яблока.
    function startDrag(key) {
        if (!reorder || !key) return
        if (dropAnim || dropCommit) finishDrop()
        const keys = appKeysNow()
        if (keys.indexOf(key) < 0) return
        const snap = []
        for (let i = 0; i < lane.length; i++) snap.push(lane[i])
        laneHold = snap
        dragOrder = keys.slice()
        dragDest = destMap(dragOrder)
        const z = [], v = []
        for (let i = 0; i < lane.length; i++) { z.push(0); v.push(0) }
        slideOff = z
        slideVel = v
        if (!(dragSceneX > -9000) && pointerScene > -9000) dragSceneX = pointerScene
        dragLocal = dragSceneX - dv.x - card.x
        slideTick++
        slideOn = true
        dropAnim = false
        dropCommit = false
        pressKey = key
        dragKey = key
        tipWait.stop()
        tipShown = false
        wake()
    }

    // Куда встать, считается в спокойных координатах полосы, а не в нарисованных: нарисованные
    // плывут с лупой, и граница между соседями убегала бы от курсора — значок метался бы туда-сюда.
    function moveDrag(sceneX) {
        dragSceneX = sceneX
        dragLocal = sceneX - dv.x - card.x
        if (dragKey === "") return
        wake()                               // лупа идёт за значком на каждом движении, не только на перестановке
        const spots = []
        for (let i = 0; i < lane.length; i++)
            if (lane[i].t === "app" && lane[i].key) spots.push(i)
        if (dragDest.length !== lane.length || !spots.length) return
        const u = solveRest(sceneX)
        let to = spots.length - 1
        for (let i = 0; i < spots.length - 1; i++)
            if (u < (restCentre(spots[i]) + restCentre(spots[i + 1])) * 0.5) { to = i; break }
        const keys = appKeysNow()
        const next = []
        for (let i = 0; i < keys.length; i++) if (keys[i] !== dragKey) next.push(keys[i])
        const at = Math.max(0, Math.min(next.length, to))
        next.splice(at, 0, dragKey)
        let same = next.length === dragOrder.length
        for (let i = 0; same && i < next.length; i++) if (next[i] !== dragOrder[i]) same = false
        if (same) return
        dragOrder = next
        reseat(destMap(next))
    }

    // Переехавший сосед начинает путь оттуда, где он нарисован сейчас, и доезжает пружиной.
    function reseat(dest) {
        const off = slideOff.slice()
        for (let i = 0; i < lane.length; i++) {
            if (dest[i] === dragDest[i] || lane[i].key === dragKey) continue
            const was = geom[dragDest[i]], now = geom[dest[i]]
            if (was && now) off[i] = (off[i] || 0) + was.x - now.x
        }
        slideOff = off
        dragDest = dest
        slideTick++
    }

    function endDrag() {
        if (dragKey === "") return
        // Утащенный из дока: порядок не меняем (иначе dock_arrange вслед вернул бы его в закреплённые),
        // соседи пружиной едут на старые места, а сам значок уходит, когда демон пришлёт новый док.
        if (dragOut) {
            const gone = lane.find(e => e && e.key === dragKey)
            if (gone) JD.dockPin(gone.kind, gone.id, false)
            dragOrder = appKeysNow()
            reseat(destMap(dragOrder))
        }
        dragAway = 0
        const n = lane.length
        const off = slideOff.length === n ? slideOff.slice() : []
        const vel = slideVel.length === n ? slideVel.slice() : []
        while (off.length < n) { off.push(0); vel.push(0) }
        // Отпущенный значок доезжает в свою ячейку от того места, где его отпустили.
        for (let i = 0; i < n; i++) {
            const g = geom[dragDest[i]]
            if (lane[i] && lane[i].key === dragKey && g) {
                off[i] = (dragSceneX - dv.x - card.x - g.w / 2) - g.x
                vel[i] = 0
            }
        }
        slideOff = off
        slideVel = vel
        slideTick++
        // Курсор всё это время был у значка; без этого лупа после отпускания прыгнула бы туда,
        // где жест начинался.
        pointerScene = dragSceneX
        dragKey = ""
        pressKey = ""
        dropAnim = true
        slideOn = true
        // Подпись не вспыхивает в миг отпускания и не остаётся над чужим значком.
        tipShown = false
        if (focused && labels) tipWait.restart()
        wake()
    }

    function finishDrop() {
        dropCommit = false
        const order = dragOrder.slice()
        const now = appKeysNow()
        const changed = order.length > 0 && (order.length !== now.length || order.some((k, i) => k !== now[i]))
        const pinSet = ({})
        const nowPins = []
        for (const it of (JD.dockItems || [])) { pinSet[it.key] = true; nowPins.push(it.key) }
        const pins = []
        for (const k of order) if (pinSet[k]) pins.push(k)
        const pinsChanged = pins.length === nowPins.length && pins.length > 0 && pins.some((k, i) => k !== nowPins[i])
        if (changed) {
            appOrder = order
            pinOverride = pins
        }
        dropAnim = false
        slideOn = false
        dragKey = ""
        dragOrder = []
        dragDest = []
        laneHold = null
        slideOff = []
        slideVel = []
        slideTick++
        if (pinsChanged) JD.dockArrange(pins)
        refreshRunMemo()
    }

    // Перетаскивание без мыши: взять n-й значок программы (закреплённый или открытый),
    // отнести в точку x спокойной полосы и отпустить.
    function dragProbe(n, x) { return dragWalk(n, x, x, 1) }

    // Где сейчас нарисован каждый значок: x в карточке и в сцене, ширина, размер.
    function paintedNow() {
        const out = []
        for (let i = 0; i < lane.length; i++) {
            const g = geom[(slideOn && dragDest.length > i) ? dragDest[i] : i] || { x: 0, w: 0, k: 1 }
            const held = dragKey !== "" && lane[i].key === dragKey
            const x = held ? dragSceneX - dv.x - card.x - g.w / 2 : g.x + (slideOff[i] || 0)
            out.push({ x: x, sx: x + card.x, w: g.w, k: g.k, held: held })
        }
        return out
    }

    // Пронести n-й значок от from до to за steps шагов и отпустить, ничего не сохраняя. Отдаёт то,
    // чем жест плох на глаз: насколько соседи налезли друг на друга (в точках), самый большой
    // скачок соседа за шаг (телепорт виден как скачок в целую ячейку), размер значка в руке (лупа
    // жива — больше 1) и сколько отпущенному осталось до ячейки, когда всё успокоилось.
    function dragWalk(n, from, to, steps) {
        const spots = lane.filter(s => s.t === "app" && s.key)
        const pick = spots[Math.max(0, Math.min(spots.length - 1, n))]
        if (!pick) return JSON.stringify({ pinned: 0 })
        const savedOverride = pinOverride.slice()
        const savedApp = appOrder.slice()
        const savedMemo = runMemo.slice()
        const scene = x => anchorCentre - restLength / 2 + x
        engaged = true
        pointerScene = scene(from)
        dragSceneX = pointerScene
        startDrag(pick.key)
        const src = lane.findIndex(s => s.key === pick.key)
        const k = Math.max(1, Math.min(400, steps || 1))
        let jump = 0, overlap = 0, prev = null
        const overlaps = (rows) => {
            const r = rows.filter(c => !c.held).sort((a, b) => a.x - b.x)
            let o = 0
            for (let i = 1; i < r.length; i++) o = Math.max(o, r[i - 1].x + r[i - 1].w - r[i].x)
            return o
        }
        for (let st = 0; st < k; st++) {
            moveDrag(scene(k === 1 ? from : from + (to - from) * st / (k - 1)))
            for (let f = 0; f < 3; f++) stepPhysics(1 / 120)
            const now = paintedNow()
            overlap = Math.max(overlap, overlaps(now))
            if (prev) for (let i = 0; i < now.length; i++)
                if (!now[i].held) jump = Math.max(jump, Math.abs(now[i].sx - prev[i].sx))
            prev = now
        }
        for (let i = 0; i < 240 && stepPhysics(1 / 120); i++) { /* до схождения */ }
        const settled = paintedNow()
        overlap = Math.max(overlap, overlaps(settled))
        const order = dragOrder.slice()
        const held = settled[src] ? settled[src].k : 0
        endDrag()
        for (let i = 0; i < 600 && stepPhysics(1 / 120); i++) { /* доезжает */ }
        const landed = Math.abs(slideOff[src] || 0)
        dragKey = ""
        dropAnim = false
        dropCommit = false
        slideOn = false
        dragOrder = []
        dragDest = []
        laneHold = null
        slideOff = []
        slideVel = []
        slideTick++
        pinOverride = savedOverride
        appOrder = savedApp
        runMemo = savedMemo
        engaged = false
        pointerScene = -99999
        dragSceneX = 0
        wake()
        return JSON.stringify({ took: pick.key, order: order, overlap: Math.round(overlap), jump: Math.round(jump),
                                held: Math.round(held * 100) / 100, landed: Math.round(landed * 10) / 10,
                                cells: lane.map((s, i) => [s.t, Math.round(settled[i].x), Math.round(settled[i].w)]) })
    }

    // Прогулка курсора по полосе маленькими шагами: где именно колесо щёлкает. Одной пробой этого
    // не увидеть — гистерезис по определению зависит от того, откуда пришли, а каждая проба
    // начинает с чистого листа. Здесь состояние живёт от шага к шагу, как под настоящей рукой.
    function wheelWalk(from, to, steps) {
        const was = engaged, wasAt = pointerScene, wasCommit = committed
        engaged = true
        committed = -1
        const events = []
        const n = Math.max(2, Math.min(400, steps || 60))
        let last = -1
        for (let k = 0; k < n; k++) {
            const x = from + (to - from) * k / (n - 1)
            pointerScene = anchorCentre - restLength / 2 + x
            for (let f = 0; f < 3; f++) stepPhysics(1 / 120)
            if (committed !== last) {
                events.push({ x: Math.round(x), cell: committed,
                              name: committed >= 0 && committed < lane.length
                                    ? (lane[committed].name || lane[committed].t) : "" })
                last = committed
            }
        }
        const centres = lane.map((s, i) => ({ t: s.t, c: Math.round(restCentre(i)) }))
        engaged = was
        pointerScene = wasAt
        committed = wasCommit
        wake()
        return JSON.stringify({ from: from, to: to, commits: events, centres: centres })
    }

    // Проверка движка без мыши: поставить курсор в точку полосы, дать физике сойтись и вернуть
    // получившуюся раскладку. Синтетическая мышь на вейланде врёт, а «значки расступаются» иначе
    // никак не проверить числом. Состояние восстанавливается первым же настоящим движением мыши.
    // Снимок самой полосы дока в файл: глазами посмотреть на раскладку без экрана (`qs ipc call island dockShot путь`).
    function shot(path) {
        card.grabToImage(r => r.saveToFile(path))
        // Состояние линзы — чтобы по снимку было видно, почему стекло без обоев.
        return "ok lens=" + lens.opacity.toFixed(2) + " ready=" + lens.ready + " covered=" + lens.covered
            + " wall=" + (lens.wall ? lens.wall.src : "нет")
    }
    // Подпись над значком n без мыши: навести, дождаться кадров, снять в файл и отпустить.
    function tipShot(n, path) {
        if (n < 0 || n >= lane.length) return "всего " + lane.length + ": " + lane.map(e => e.name || e.t).join(", ")
        engaged = true
        pointerScene = dv.x + card.x + geom[n].x + geom[n].w / 2
        wake()
        tipShotWait.path = path
        tipShotWait.restart()
        return (lane[n].name || lane[n].t) + ": " + (lane[n].wins || []).length
    }
    Timer {
        id: tipShotWait
        property string path: ""
        interval: 2500
        onTriggered: {
            tip.grabToImage(r => r.saveToFile(path))
            console.info("подпись дока:", tip.text, "поток", JD.peekGranted, "нет модуля", JD.peekMissing)
            dv.leaveLane()
        }
    }
    function probe(x) {
        const wasEngaged = engaged, wasAt = pointerScene
        engaged = true
        // x — место вдоль спокойной полосы, от её левого края. Устойчивая мера: нарисованная
        // полоса под курсором и шире, и сдвинута, и мерить по ней — мерить резиновой линейкой.
        pointerScene = anchorCentre - restLength / 2 + x
        for (let n = 0; n < 400 && stepPhysics(1 / 120); n++) { /* до схождения */ }
        const out = { at: x, u: Math.round(restUnderPointer()), length: Math.round(laneLength), rest: Math.round(restLength),
                      wheel: wheel, committed: committed,
                      committedName: wheel && committed >= 0 && committed < lane.length ? (lane[committed].name || lane[committed].t) : "",
                      amp: amp, spread: spread, centre: Math.round(anchorCentre),
                      cells: lane.map((s, i) => ({ t: s.t, x: Math.round(geom[i].x), rest: s.at,
                                                   w: Math.round(geom[i].w), k: Number(geom[i].k.toFixed(3)),
                                                   goal: Number(targetSize(i, restUnderPointer()).toFixed(3)) })) }
        engaged = wasEngaged
        pointerScene = wasAt
        wake()
        return out
    }

    // Какой значок сейчас подпрыгивает. Гасим сами через полторы секунды: ждать появления окна
    // нельзя — программа может и не открыться, а значок так и останется скакать.
    property string bouncing: ""
    function startBounce(e) { bouncing = e.key || e.t; bounceStop.restart() }
    Timer { id: bounceStop; interval: 1500; onTriggered: dv.bouncing = "" }

    // Где на экране значок меню — считает shell.qml: только он видит и док, и его окно сразу.
    // По нарисованной раскладке, а не по спокойной: полоса под курсором шире, чем в покое.
    readonly property real launcherCenter: geom.length ? geom[0].x + geom[0].w / 2 : 0
}
