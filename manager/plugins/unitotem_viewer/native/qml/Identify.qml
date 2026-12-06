import QtQuick
import UniTotem.Native 1.0

// Identify overlay (`#identify` of boot-screen.html): the name of the output and its screen over the whole window, on a black veil
// of 80 %. Name 16vmin bold with line-height 1.1, caption 5vmin at 85 % opacity 2vmin below it, both centred as a column.
// The caller shows it for 5 s (`shown`); it takes no input.
Item {
    id: root

    property string name: ""
    property string caption: ""
    property bool shown: false
    readonly property real vmin: Math.min(width, height) / 100
    readonly property string fontFile: Qt.resolvedUrl("../../static/NotoSans.ttf")
    property TextMetrics metrics: TextMetrics {}
    readonly property string family: metrics ? metrics.registerFont(fontFile) : ""
    readonly property real nameSize: 16 * vmin
    readonly property real nameLine: 1.1 * nameSize
    readonly property real captionSize: 5 * vmin
    // caption line-height is `normal`: whole-pixel ascent plus descent; an empty caption has no line but keeps its margin
    readonly property real captionLine: caption === "" || !metrics ? 0 : metrics.ascent(family, false, captionSize) + metrics.descent(family, false, captionSize)
    readonly property real blockHeight: nameLine + 2 * vmin + captionLine
    readonly property real blockTop: (height - blockHeight) / 2

    visible: shown
    enabled: false

    Rectangle { anchors.fill: parent; color: "#cc000000" }
    VectorText {
        text: root.name
        bold: true
        family: root.family
        color: "white"
        pixelSizeF: root.nameSize
        textX: (root.width - advance) / 2
        lineTop: root.blockTop
        lineHeight: root.nameLine
    }
    VectorText {
        text: root.caption
        family: root.family
        color: "white"
        opacity: 0.85
        pixelSizeF: root.captionSize
        textX: (root.width - advance) / 2
        lineTop: root.blockTop + root.nameLine + 2 * root.vmin
        lineHeight: root.captionLine
    }
}
