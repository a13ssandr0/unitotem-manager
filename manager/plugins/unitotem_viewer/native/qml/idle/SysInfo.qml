import QtQuick
import UniTotem.Native 1.0

// System information block at the bottom left: 1vw margin, 1vw text, lines of `lineHeight` (a factor of the font size, or 0 =
// "normal": whole-pixel ascent plus descent), same geometry as the <p> of no-assets.html.j2 and first-boot.html.j2.
// The address is a separate item so the Welcome scene can fade it in (it is a <span> there).
Item {
    id: root
    property var sysinfo: ({})
    property string address: ""
    property real lineFactor: 1.5
    property real addressOpacity: 1
    property real addressBlur: 0
    readonly property real vw: width / 100
    readonly property var lines: {
        const s = sysinfo || {}
        const out = ["UniTotem " + (s.version || ""), "Running on " + (s.osVersion || "")]
        out.push("IP address: ")
        if (s.screenLabel) out.push(s.screenLabel)
        out.push("Hostname: " + (s.hostname || ""))
        return out
    }
    readonly property real fontSize: vw
    readonly property real lineHeight: lineFactor > 0 ? lineFactor * fontSize : (probe ? probe.ascent + probe.descent : 0)
    readonly property real blockTop: height - vw - lines.length * lineHeight
    readonly property int addressLine: 2

    VectorText { id: probe; visible: false; text: "x"; pixelSizeF: root.fontSize }
    Repeater {
        model: root.lines
        VectorText {
            required property int index
            required property string modelData
            text: modelData
            color: "white"
            pixelSizeF: root.fontSize
            textX: root.vw
            lineTop: root.blockTop + index * root.lineHeight
            lineHeight: root.lineHeight
        }
    }
    VectorText { id: label; visible: false; text: "IP address: "; pixelSizeF: root.fontSize }
    // the value of the "IP address" line (a <span> in the Welcome page: it fades in there)
    FxBlur {
        anchors.fill: parent
        blurPx: root.addressBlur
        opacity: root.addressOpacity
        VectorText {
            text: root.address
            color: "white"
            pixelSizeF: root.fontSize
            textX: root.vw + (label ? label.advance : 0)
            lineTop: root.blockTop + root.addressLine * root.lineHeight
            lineHeight: root.lineHeight
        }
    }
}
