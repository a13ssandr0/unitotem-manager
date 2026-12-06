import QtQuick
import QtWebEngine
import "Geometry.js" as Geo

// The content of one window: margin colour, the panes of the layout inside the content area, the ticker bar, the screensaver
// (home page below, playlist above, shield on top) and the Identify label. `stage` is the StageController.
Item {
    id: root

    focus: true
    Keys.onPressed: stage.keyActivity()

    // Passive: reports that somebody uses the window and consumes nothing
    HoverHandler {
        property point last: Qt.point(-1, -1)
        onPointChanged: {
            if (point.position !== last) {
                last = point.position
                stage.noteActivity()
            }
        }
    }
    PointHandler { onActiveChanged: stage.noteActivity() }

    readonly property real vmin: Math.min(width, height) / 100
    // Height of the ticker bar in pixels: what Ticker.qml asks for, 0 without a bar
    readonly property real tickerBar: {
        const it = tickerLoader.item
        if (!it || stage.tickerMode === "off") return 0
        return it.barHeight !== undefined ? it.barHeight : it.implicitHeight
    }
    // The bar's width does not depend on its height (reading it from the box would loop through barHeight)
    readonly property real tickerWidth: Geo.tickerRect(stage.area, stage.tickerMode, stage.tickerPosition, 1, width, height)[2]
    readonly property var tickerBox: Geo.tickerRect(stage.area, stage.tickerMode, stage.tickerPosition, tickerBar, width, height)

    // The keyboard button: floating, or a slot of the ticker bar when its square would overlap the bar
    readonly property var buttonSlot: Geo.buttonSlot(stage.keyboardConfig.button_position,
        (!!stage.keyboardConfig.enabled && stage.contentVisible) ? tickerBox : [0, 0, 0, 0], width, height)
    readonly property bool buttonInBar: buttonSlot[4] !== ""

    WebEngineProfilePrototype {
        id: webProfilePrototype
        storageName: "unitotem"
        persistentStoragePath: stage.profileDir
        cachePath: stage.cacheDir
        httpCacheType: WebEngineProfile.DiskHttpCache
        persistentCookiesPolicy: WebEngineProfile.ForcePersistentCookies
    }
    property var webProfile: null
    Component.onCompleted: {
        webProfile = webProfilePrototype.instance()
        webProfile.downloadRequested.connect(function (download) { download.cancel() })
    }

    Rectangle {
        anchors.fill: parent
        color: stage.marginColor
    }

    // Home page of an interactive window, below the playlist
    Loader {
        id: home
        anchors.fill: parent
        z: 1
        active: stage.saverOn && root.webProfile !== null
        sourceComponent: WebView {
            profile: root.webProfile
            pinch: true
            allowInsecureCerts: stage.allowInsecureCerts
            active: stage.active
            Component.onCompleted: open(stage.homeUrl)
            Connections {
                target: stage
                function onSaverChanged() { if (stage.saverOn && String(url) !== stage.homeUrl) open(stage.homeUrl) }
            }
        }
    }

    Item {
        id: content
        anchors.fill: parent
        z: 10
        visible: stage.contentVisible

        Rectangle {
            anchors.fill: parent
            color: stage.marginColor
        }

        Repeater {
            id: panes
            model: stage.paneModel
            delegate: Pane {
                required property real px
                required property real py
                required property real pw
                required property real ph
                readonly property var box: Geo.paneRect(px, py, pw, ph, stage.area, stage.tickerMode, stage.tickerPosition,
                                                        root.tickerBar, root.width, root.height)
                x: box[0]
                y: box[1]
                width: box[2]
                height: box[3]
                webProfile: root.webProfile
                contentActive: stage.active && stage.contentVisible
            }
        }

        Loader {
            id: tickerLoader
            z: 5
            active: stage.tickerMode !== "off"
            source: "Ticker.qml"
            x: root.tickerBox[0]
            y: root.tickerBox[1]
            width: root.tickerWidth
            height: root.tickerBox[3]
            clip: true
            onLoaded: {
                item.config = Qt.binding(function () { return stage.tickerConfig })
                item.items = Qt.binding(function () { return stage.tickerItems })
                item.active = Qt.binding(function () { return stage.active && stage.contentVisible })
                item.slotWidth = Qt.binding(function () { return root.buttonInBar ? root.buttonSlot[2] : 0 })
                item.slotSide = Qt.binding(function () { return root.buttonInBar ? root.buttonSlot[4] : "end" })
            }
        }
    }

    // On-screen keyboard: above the home page and the playlist, hidden while the screensaver is up
    Loader {
        id: keyboardLoader
        anchors.fill: parent
        z: 15
        visible: !stage.saverUp
        active: !!stage.keyboardConfig.enabled
        source: "Keyboard.qml"
        onLoaded: {
            item.slot = Qt.binding(function () { return root.buttonSlot })
            item.slotColor = Qt.binding(function () { return tickerLoader.item ? tickerLoader.item.fgColor : "#ffffff" })
        }
    }

    // The focused text field of a page, in stage pixels, for the keyboard to sit next to
    Connections {
        target: stage
        function onFieldRect(pane, r) {
            for (var i = 0; i < panes.count; i++) {
                var p = panes.itemAt(i)
                if (p && p.paneId === pane && keyboardLoader.item && r[4] > 0) {
                    var k = p.width / r[4]
                    keyboardLoader.item.fieldRect = [p.x + r[0] * k, p.y + r[1] * k, r[2] * k, r[3] * k]
                    return
                }
            }
        }
    }

    // While the screensaver is up (and for a moment after it) the shield swallows every touch, pointer and wheel event
    MouseArea {
        id: shield
        anchors.fill: parent
        z: 20
        visible: stage.shieldActive
        enabled: visible
        hoverEnabled: true
        acceptedButtons: Qt.AllButtons
        preventStealing: true
        onPressed: stage.shieldEvent(true)
        onReleased: stage.shieldEvent(false)
        onPositionChanged: stage.shieldEvent(false)
        onClicked: stage.shieldEvent(false)
        onDoubleClicked: stage.shieldEvent(false)
        onCanceled: stage.shieldEvent(false)
        onWheel: function (wheel) { wheel.accepted = true; stage.shieldEvent(true) }
    }

    // Guided setup of the touch panel, above the shield and below the Identify label
    TouchSetup {
        anchors.fill: parent
        z: 25
        state: stage.touchState
    }

    // Name of the output and the screen's caption, over everything; takes no input
    Rectangle {
        anchors.fill: parent
        z: 30
        visible: stage.identifyVisible
        color: "#cc000000"
        Column {
            anchors.centerIn: parent
            spacing: 2 * root.vmin
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: stage.identifyName
                color: "white"
                font.bold: true
                font.pixelSize: Math.max(1, Math.round(16 * root.vmin))
                horizontalAlignment: Text.AlignHCenter
            }
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: stage.identifyCaption
                color: "white"
                opacity: 0.85
                font.pixelSize: Math.max(1, Math.round(5 * root.vmin))
                horizontalAlignment: Text.AlignHCenter
            }
        }
    }
}
