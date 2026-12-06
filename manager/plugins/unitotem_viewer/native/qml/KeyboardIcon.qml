import QtQuick

// The keyboard glyph of the toggle button: an outline with the same stroke on every side and keys on whole pixels, so no edge is
// thicker or blurrier than another (a font glyph has thicker vertical strokes and lands on fractional positions).
Item {
    id: icon
    property real glyphSize: 28
    property color color: "#ffffff"

    readonly property int stroke: Math.max(1, Math.round(glyphSize / 16))
    readonly property int pad: stroke + Math.max(1, Math.round(glyphSize / 14))
    readonly property int gap: Math.max(1, Math.round(glyphSize / 20))
    readonly property int columns: 8
    // the size follows from whole-pixel keys, so the space between the outline and the keys is the same on all four sides
    readonly property int keyW: Math.max(1, Math.round((glyphSize * 1.2 - 2 * pad - (columns - 1) * gap) / columns))
    readonly property int keyH: Math.max(1, Math.round((glyphSize * 0.68 - 2 * pad - 2 * gap) / 3))
    readonly property int keysX: pad
    readonly property int keysY: pad

    width: 2 * pad + columns * keyW + (columns - 1) * gap
    height: 2 * pad + 3 * keyH + 2 * gap

    Rectangle {
        anchors.fill: parent
        color: "transparent"
        radius: icon.stroke * 2
        border.width: icon.stroke
        border.color: icon.color
    }
    Repeater {
        model: 2 * icon.columns
        Rectangle {
            required property int index
            x: icon.keysX + (index % icon.columns) * (icon.keyW + icon.gap)
            y: icon.keysY + Math.floor(index / icon.columns) * (icon.keyH + icon.gap)
            width: icon.keyW
            height: icon.keyH
            color: icon.color
        }
    }
    Rectangle {
        x: icon.keysX + icon.keyW + icon.gap
        y: icon.keysY + 2 * (icon.keyH + icon.gap)
        width: 6 * icon.keyW + 5 * icon.gap
        height: icon.keyH
        color: icon.color
    }
}
