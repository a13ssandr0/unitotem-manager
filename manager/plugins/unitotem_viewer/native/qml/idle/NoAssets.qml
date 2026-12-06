import QtQuick
import UniTotem.Native 1.0

// "No Assets" page: black, the title centred, the system information at the bottom left (no-assets.html.j2).
Item {
    id: root
    property var sysinfo: ({})
    property string address: ""
    readonly property real vw: width / 100
    readonly property real titleSize: 3.5 * vw
    // h1: line-height 1.2, margin-bottom 0.5rem (8 px), block centred on the page
    readonly property real titleLine: 1.2 * titleSize

    Rectangle { anchors.fill: parent; color: "black" }
    VectorText {
        text: "No Assets"
        color: "white"
        pixelSizeF: root.titleSize
        textX: (root.width - advance) / 2
        lineTop: root.height / 2 - (root.titleLine + 8) / 2
        lineHeight: root.titleLine
    }
    SysInfo { anchors.fill: parent; sysinfo: root.sysinfo; address: root.address; lineFactor: 1.5 }
}
