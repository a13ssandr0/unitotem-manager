import QtQuick
import UniTotem.Native 1.0
import "Css.js" as Css

// Boot animation (the `.boot` container of boot-screen.html): the wordmark "UniT  tem" (two non-breaking spaces) in bold Noto Sans,
// 12.5 % of the pane's width, centred; a ring turning in the gap in 18 degree steps (3 turns in 3 s, steps(60)); a copy of the
// wordmark with a 10 px glow (text-shadow) cross-fading in and out (1.5 s, steps(15), alternate).
Item {
    id: root
    property var sysinfo: ({})
    property string address: ""
    property real time: 0
    readonly property string fontFile: Qt.resolvedUrl("../../../static/NotoSans.ttf")
    readonly property string mark: "UniT\u00a0\u00a0tem"
    readonly property real em: width * 0.125
    property TextMetrics metrics: TextMetrics {}
    readonly property string family: metrics ? metrics.registerFont(fontFile) : ""
    // the .loader box: inline-block, line-height normal (whole-pixel ascent + descent), centred in the pane
    readonly property real ascent: metrics ? metrics.ascent(family, true, em) : 0
    readonly property real descent: metrics ? metrics.descent(family, true, em) : 0
    readonly property real boxW: metrics ? metrics.advance(mark, family, true, em) : 0
    readonly property real boxH: ascent + descent
    readonly property real boxX: (width - boxW) / 2
    readonly property real boxY: (height - boxH) / 2

    Rectangle { anchors.fill: parent; color: "black" }

    // glow: the same wordmark, blurred (text-shadow 0 0 0.625rem: gaussian sigma 5 px), under the real one
    VectorText {
        text: root.mark
        bold: true
        family: root.family
        color: "white"
        pixelSizeF: root.em
        shadowBlur: 5
        textX: root.boxX
        lineTop: root.boxY
        lineHeight: root.boxH
        opacity: Css.glowOpacity(root.time)
    }
    VectorText {
        text: root.mark
        bold: true
        family: root.family
        color: "white"
        pixelSizeF: root.em
        textX: root.boxX
        lineTop: root.boxY
        lineHeight: root.boxH
    }
    RingItem {
        // left 2.19em, bottom 0.28em of the box, 0.6em square, border 0.13em
        x: root.boxX + 2.19 * root.em
        y: root.boxY + root.boxH - 0.28 * root.em - width
        width: 0.6 * root.em
        height: width
        ringWidth: 0.13 * root.em
        rotation: Css.ringAngle(root.time)
    }
}
