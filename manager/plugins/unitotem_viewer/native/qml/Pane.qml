import QtQuick
import "Geometry.js" as Geo

// One pane of the window: a backdrop and the view of the asset on show. Created once per pane id and never re-created while the pane
// lives (a split, a close or a splitter drag only moves it), so its media keeps playing. Hard cuts between assets.
// A web page is loaded out of sight and swapped in when it is ready, so the asset on screen stays until then.
Item {
    id: pane

    required property int paneId
    property bool contentActive: true         // false while the screensaver hides the playlist or the window is off
    property var webProfile: null
    property string backdrop: "#000000"
    property bool inert: false                // idle and boot panes take no pointer events
    readonly property string kind: front.kind
    property var request: ({})
    property int showSeq: 0

    clip: true

    component Slot: Loader {
        id: slot
        property string kind: ""
        property bool shown: false
        property int seq: 0
        anchors.fill: parent
        opacity: shown ? 1 : 0
        enabled: shown && !pane.inert
        Connections {
            target: slot.item
            ignoreUnknownSignals: true
            function onReady() { pane.slotReady(slot) }
            function onLoaded() { stage.reportLoaded(pane.paneId, slot.kind === "web" ? String(slot.item.url) : String(pane.request.src)) }
            function onFailed(reason) { stage.reportFailed(pane.paneId, slot.kind === "web" ? String(slot.item.url) : String(pane.request.src), reason) }
        }
    }

    Rectangle {
        anchors.fill: parent
        color: pane.backdrop
    }

    Slot { id: slotA; shown: true }
    Slot { id: slotB }
    property Slot front: slotA
    property Slot back: slotB

    readonly property var files: ({
        "web": "WebView.qml", "image": "ImageView.qml", "pdf": "PdfView.qml", "video": "VideoView.qml", "audio": "AudioView.qml",
        "boot": "IdleView.qml", "idle": "IdleView.qml"
    })

    function clearSlot(slot) {
        slot.shown = false
        slot.source = ""
        slot.kind = ""
    }

    // Common and kind-specific properties of a freshly (re)configured view
    function configure(slot, p) {
        var it = slot.item
        if (!it) return
        it.active = Qt.binding(function () { return pane.contentActive })
        it.fit = p.fit
        it.bgColor = p.bg
        switch (slot.kind) {
        case "image":
            it.source = Geo.toUrl(p.src)
            break
        case "video":
        case "audio":
            it.volume = p.volume
            it.muted = p.muted
            it.audioDevice = Qt.binding(function () { return stage.audioDevice })
            it.source = Geo.toUrl(p.src)
            break
        case "pdf":
            it.cacheDir = stage.pdfCacheDir
            it.file = p.pdfFile
            it.page = p.pdfPage
            break
        case "web":
            it.zoom = p.zoom
            it.pinch = p.pinch
            it.allowInsecureCerts = Qt.binding(function () { return stage.allowInsecureCerts })
            it.open(p.src)
            break
        default:    // boot and idle
            it.kind = Qt.binding(function () { return slot.kind === "boot" ? "boot" : stage.idleKind })
            it.sysinfo = Qt.binding(function () { return stage.sysinfo })
            it.address = Qt.binding(function () { return stage.address })
            it.screenIndex = Qt.binding(function () { return stage.screenIndex })
            it.screenCount = Qt.binding(function () { return stage.screenCount })
            if ("wifi" in it) it.wifi = Qt.binding(function () { return stage.wifi.ssid ? stage.wifi : null })
        }
    }

    // `Show` of this pane (payload from StageController.paneShow)
    function show(p) {
        showSeq++
        request = p
        var kind = p.idle ? "idle" : p.container
        if (!files[kind]) return
        inert = p.idle || p.container === "boot"
        if (kind === "web") {
            if (front.kind === "web") {         // a page on screen stays visible while the next one navigates
                backdrop = p.bg || "#000000"
                configure(front, p)
                return
            }
            clearSlot(back)
            back.kind = "web"
            back.seq = showSeq
            back.setSource(files.web, {"profile": pane.webProfile})
            configure(back, p)
            return
        }
        clearSlot(back)
        backdrop = p.bg || "#000000"
        if (files[front.kind] !== files[kind])
            front.source = files[kind]
        front.kind = kind
        configure(front, p)
    }

    function slotReady(slot) {
        if (slot !== back || slot.seq !== showSeq) return
        var old = front
        slot.shown = true
        front = slot
        back = old
        clearSlot(old)
        backdrop = request.bg || "#000000"
    }

    Connections {
        target: stage
        function onPaneShow(id, p) { if (id === pane.paneId) pane.show(p) }
        function onPaneAssetAudio(id, volume, muted) {
            if (id !== pane.paneId || !front.item) return
            front.item.volume = volume
            front.item.muted = muted
        }
        function onRefreshRequested() {
            if (front.kind === "web" && !(pane.request && pane.request.idle) && front.item) front.item.reload()
        }
    }

    Component.onCompleted: stage.paneReady(paneId)
    Component.onDestruction: stage.paneGone(paneId)
}
