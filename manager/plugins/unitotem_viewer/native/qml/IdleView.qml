import QtQuick

// Idle scenes of a pane: the boot animation, the Welcome page of a first boot and "No Assets". Same look as the HTML pages of the
// CEF viewer (boot-screen.html `.boot`, first-boot.html.j2, no-assets.html.j2).
Item {
    id: root

    property string kind: "no_assets"          // "no_assets", "first_boot", "boot"
    property var sysinfo: ({})                 // version, osVersion, ip, hostname, screenLabel
    property string address: ""                // live address; falls back to sysinfo.ip
    property int screenIndex: 0
    property int screenCount: 1
    property var wifi: null                    // Welcome: { ssid, password, qrcode (SVG text) } of the hotspot, or null
    property int fit: 0                        // common view properties; an idle scene has nothing to fit
    property string bgColor: ""
    property bool active: true
    // Animation clock in seconds since the scene was shown: runs by itself while `playing`, settable for a deterministic frame
    property real time: 0
    property bool playing: true
    signal loaded()
    signal failed(string reason)

    readonly property string shownAddress: address !== "" ? address : ((sysinfo && sysinfo.ip) || "")
    // sysinfo with the label of a screen of a multi-screen window when the caller gave none
    readonly property var info: {
        const s = Object.assign({}, sysinfo || {})
        if (!s.screenLabel && screenCount > 1 && screenIndex >= 1) s.screenLabel = "Screen " + screenIndex
        return s
    }

    clip: true

    NumberAnimation on time {
        running: root.playing && root.active && root.kind !== "no_assets"
        from: 0; to: 3600; duration: 3600000
    }

    Loader {
        id: scene
        objectName: "scene"
        anchors.fill: parent
        source: root.kind === "boot" ? "idle/Boot.qml" : root.kind === "first_boot" ? "idle/Welcome.qml" : "idle/NoAssets.qml"
        onLoaded: {
            item.sysinfo = Qt.binding(function () { return root.info })
            item.address = Qt.binding(function () { return root.shownAddress })
            if ("time" in item) item.time = Qt.binding(function () { return root.time })
            if ("wifi" in item) item.wifi = Qt.binding(function () { return root.wifi })
            root.loaded()
        }
        onStatusChanged: if (status === Loader.Error) root.failed("idle scene: " + source)
    }
}
