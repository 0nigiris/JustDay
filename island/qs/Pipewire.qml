pragma Singleton
import QtQuick
import Quickshell
// Pipewire на Windows: одно устройство — динамики Windows, громкость через pycaw (host.py).
// Ползунок пишет сюда, а раз в две секунды подтягиваем то, что сменили клавишами или в Windows.
QtObject {
    id: pw
    property bool ready: true
    property bool syncing: false
    // Через var: у настоящего Quickshell (по нему смотрит qmllint) этих двух вызовов нет, они есть только в host.py.
    readonly property var host: Quickshell
    property QtObject defaultAudioSink: QtObject {
        property string name: "default"; property string description: "Динамики"
        property bool isSink: true; property bool isStream: false; property var properties: ({})
        property QtObject audio: QtObject {
            id: sinkAudio
            property real volume: 0.5
            property bool muted: false
            property var volumes: [volume]
            onVolumeChanged: if (!pw.syncing) pw.host.setSystemVolume(volume, muted)
            onMutedChanged: if (!pw.syncing) pw.host.setSystemVolume(volume, muted)
        }
    }
    property QtObject defaultAudioSource: null
    property var nodes: ({ values: [] })
    function pull() {
        const got = host.systemVolume()
        if (!got || got.length < 2) return
        const a = sinkAudio
        syncing = true
        if (Math.abs(a.volume - got[0]) > 0.005) a.volume = got[0]
        if (a.muted !== got[1]) a.muted = got[1]
        syncing = false
    }
    // Наушники и колонки для выбора в Микшере. Список меняем, только когда он правда другой: иначе
    // кнопки пересоздавались бы под пальцем.
    property string outs: ""
    property var sinks: []
    function pullOutputs() {
        const got = host.audioOutputs(), key = JSON.stringify(got)
        if (key === outs) return
        outs = key
        const now = got.find(o => o.on)
        if (now) defaultAudioSink.description = now.name
        sinks = got.map(o => ({ id: o.id, on: o.on, name: o.name, description: o.name, isSink: true, isStream: false, audio: true, properties: {} }))
        nodes = { values: sinks.concat(Object.values(apps)) }
    }
    // Программы со звуком: до 1 дек. Микшер на Windows показывал одни динамики. Объект живёт, пока
    // жива программа: иначе ползунок пересоздавался бы под пальцем каждые две секунды.
    property var apps: ({})
    property Component app: Component {
        QtObject {
            id: node
            property int pid: 0
            property string name: ""; readonly property string description: name
            readonly property bool isSink: false
            readonly property bool isStream: true
            property var properties: ({})
            property bool live: false           // false — пишем то, что прочли у Windows, обратно не отправлять
            property QtObject audio: QtObject {
                property real volume: 1
                property bool muted: false
                onVolumeChanged: {
                    if (volume > 1) { volume = 1; return }   // выше 100% Windows программу не усилит
                    if (node.live) pw.host.setAudioSession(node.pid, volume, muted)
                }
                onMutedChanged: if (node.live) pw.host.setAudioSession(node.pid, volume, muted)
            }
        }
    }
    function pullApps() {
        const got = host.audioSessions() || [], now = {}
        let same = got.length === Object.keys(apps).length
        for (const s of got) {
            let n = apps[s.pid]
            if (!n) {
                same = false
                n = app.createObject(pw, { pid: s.pid, name: s.name, properties: {
                    "media.class": "Stream/Output/Audio", "application.name": s.name, "application.process.binary": s.binary } })
            }
            n.live = false
            if (Math.abs(n.audio.volume - s.volume) > 0.005) n.audio.volume = s.volume
            if (n.audio.muted !== s.muted) n.audio.muted = s.muted
            n.live = true
            now[s.pid] = n
        }
        if (same) return
        const gone = Object.values(apps).filter(n => !now[n.pid])
        apps = now
        nodes = { values: sinks.concat(Object.values(apps)) }
        gone.forEach(n => n.destroy())
    }
    property Timer poll: Timer { interval: 2000; running: true; repeat: true; triggeredOnStart: true; onTriggered: { pw.pull(); pw.pullOutputs(); pw.pullApps() } }
}
