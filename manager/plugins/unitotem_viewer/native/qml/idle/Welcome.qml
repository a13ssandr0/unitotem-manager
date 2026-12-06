import QtQuick
import UniTotem.Native 1.0
import "Css.js" as Css
import "WelcomeLayout.js" as Layout

// First-boot Welcome page (first-boot.html.j2): four-colour -45deg gradient at 400 % size sliding for ever, the title, the hotspot
// line and the QR code growing from 0.75 to 1 while they fade in with a blur, the system information at the bottom left.
// The look is fixed: every number here is the page's.
Item {
    id: root
    property var sysinfo: ({})
    property string address: ""
    property var wifi: null
    property real time: 0
    readonly property real vw: width / 100
    property TextMetrics metrics: TextMetrics {}
    // layout of the page; computed once the metrics object exists, and again when the size or the hotspot changes
    property var geo: ({ h1: { size: 1, lineHeight: 1, adv: 0 }, h5: null, qr: null, mainW: 0, mainH: 0, mainLeft: 0, mainTop: 0, h5Top: 0, qrTop: 0 })
    function relayout() { if (metrics) geo = Layout.layout(metrics, width, height, wifi) }
    Component.onCompleted: relayout()
    onWidthChanged: relayout()
    onHeightChanged: relayout()
    onWifiChanged: relayout()

    // background: 4W x 4H gradient box, line at -45deg (towards the top left), background-position-x from 0 % to 100 %
    Item {
        id: background
        anchors.fill: parent
        clip: true
        readonly property real boxX: -3 * root.width * Css.gradientPosition(root.time)
        readonly property real boxY: -1.5 * root.height
        readonly property real line: (4 * root.width + 4 * root.height) * Math.SQRT1_2
        Rectangle {
            width: background.line
            height: background.line
            x: background.boxX + 2 * root.width - width / 2
            y: background.boxY + 2 * root.height - height / 2
            rotation: 225
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: "#ee7752" }
                GradientStop { position: 1 / 3; color: "#e73c7e" }
                GradientStop { position: 2 / 3; color: "#23a6d5" }
                GradientStop { position: 1; color: "#23d5ab" }
            }
        }
    }

    // <h1><b>Welcome to UniTotem</b></h1>
    WelcomeSpan {
        id: title
        time: root.time
        delay: 0.1
        box: Qt.rect(root.geo.mainLeft, root.geo.mainTop, root.geo.mainW, root.geo.h1.lineHeight)
        VectorText {
            text: "Welcome to UniTotem"
            bold: true
            color: "white"
            pixelSizeF: root.geo.h1.size
            textX: (root.width - advance) / 2 - title.originX
            lineTop: root.geo.mainTop - title.originY
            lineHeight: root.geo.h1.lineHeight
        }
    }

    // <h5>Connect to <code>ssid</code> wifi with password <code>password</code> to begin.</h5>
    WelcomeSpan {
        id: hotspot
        shown: root.geo.h5 !== null
        time: root.time
        delay: 1
        box: root.geo.h5 ? Qt.rect(root.geo.mainLeft, root.geo.mainTop + root.geo.h5Top, root.geo.mainW, root.geo.h5.height)
                         : Qt.rect(0, 0, 0, 0)
        Repeater {
            model: root.geo.h5 ? root.geo.h5.lines : []
            Item {
                id: line
                required property int index
                required property var modelData
                readonly property real lineLeft: root.width / 2 - modelData.width / 2
                readonly property real rowTop: root.geo.mainTop + root.geo.h5Top + index * root.geo.h5.lineHeight
                Repeater {
                    model: line.modelData.tokens
                    Item {
                        id: token
                        required property int index
                        required property var modelData
                        readonly property real tokenX: {
                            var x = line.lineLeft
                            for (var i = 0; i < index; i++) x += line.modelData.tokens[i].width + root.geo.h5.space
                            return x
                        }
                        readonly property real padX: modelData.code ? root.geo.h5.padX : 0
                        Rectangle {
                            visible: token.modelData.code
                            readonly property real asc: root.metrics ? root.metrics.ascent("DejaVu Sans Mono", false, root.geo.h5.size) : 0
                            readonly property real desc: root.metrics ? root.metrics.descent("DejaVu Sans Mono", false, root.geo.h5.size) : 0
                            readonly property real base: line.rowTop + Math.floor((root.geo.h5.lineHeight - (asc + desc)) / 2) + asc
                            x: Math.round(token.tokenX) - hotspot.originX
                            y: Math.round(base - asc - root.geo.h5.padY) - hotspot.originY
                            width: Math.round(token.tokenX + token.modelData.width) - Math.round(token.tokenX)
                            height: Math.round(base + desc + root.geo.h5.padY) - Math.round(base - asc - root.geo.h5.padY)
                            radius: 0.25 * root.vw
                            color: "#f2f1f1"
                        }
                        VectorText {
                            text: token.modelData.text
                            family: token.modelData.code ? "DejaVu Sans Mono" : "DejaVu Sans"
                            color: token.modelData.code ? "#d63384" : "white"
                            pixelSizeF: root.geo.h5.size
                            textX: token.tokenX + token.padX - hotspot.originX
                            lineTop: line.rowTop - hotspot.originY
                            lineHeight: root.geo.h5.lineHeight
                        }
                    }
                }
            }
        }
    }

    // <div class="qr"> with the SVG of the hotspot
    WelcomeSpan {
        id: qr
        shown: root.geo.qr !== null
        time: root.time
        delay: 2
        box: root.geo.qr ? Qt.rect(root.width / 2 - root.geo.qr.side / 2, root.geo.mainTop + root.geo.qrTop, root.geo.qr.side, root.geo.qr.height)
                         : Qt.rect(0, 0, 0, 0)
        Image {
            readonly property real side: root.geo.qr ? root.geo.qr.side : 0
            x: root.width / 2 - side / 2 - qr.originX
            y: root.geo.mainTop + root.geo.qrTop - qr.originY
            width: side
            height: side
            sourceSize: Qt.size(Math.ceil(side), Math.ceil(side))
            source: root.wifi ? "data:image/svg+xml;utf8," + encodeURIComponent(root.wifi.qrcode) : ""
            smooth: true
        }
    }

    // system information; the address is a <span> that fades in like the others (third child of its <p>)
    SysInfo {
        anchors.fill: parent
        sysinfo: root.sysinfo
        address: root.address
        lineFactor: 0
        addressOpacity: Css.fadeIn(root.time, 2)
        addressBlur: 4 * (1 - Css.fadeIn(root.time, 2))
    }
}
