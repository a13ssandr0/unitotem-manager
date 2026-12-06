import QtQuick
import UniTotem.Native 1.0

// One key of the panel. Colours follow the CSS of keyboard.js, in its priority: lit, enter, pressed, hovered, kind.
// The key only reports its pointer (in its own coordinates); Keyboard.qml decides what a press types.
Rectangle {
    id: key

    property var keyData: ({})
    property real labelPx: 16
    property bool down: false
    readonly property string fn: keyData.fn || ""
    readonly property bool isEnter: fn === "enter"
    readonly property bool isGap: fn === "gap"
    readonly property bool lit: keyData.on === true

    signal keyPressed(real mx, real my)
    signal keyMoved(real mx, real my)
    signal keyReleased(real mx, real my, bool inside)
    signal keyCancelled()

    visible: !isGap
    radius: isEnter ? height / 2 : 10
    color: {
        if (lit) return "#4a90e2"
        if (isEnter) return area.containsMouse ? "#0a4cb4" : (down ? "#b8c4d6" : "#0b57cf")
        if (down) return "#b8c4d6"
        if (area.containsMouse) return "#e3e7ec"
        return (fn === "" || fn === "space") ? "#ffffff" : "#e1e3e0"
    }

    VectorText {
        anchors.centerIn: parent
        visible: text !== ""
        text: key.keyData.label || ""
        pixelSizeF: key.labelPx
        color: (key.isEnter || key.lit) ? "#ffffff" : "#1f1f1f"
    }

    // the first variant of the key, top right (`.ut-hint`: 0.55 em)
    VectorText {
        anchors.top: parent.top
        anchors.topMargin: 3
        anchors.right: parent.right
        anchors.rightMargin: 6
        visible: text !== ""
        text: key.keyData.hint || ""
        pixelSizeF: key.labelPx * 0.55
        color: "#8a8f98"
    }

    MouseArea {
        id: area
        anchors.fill: parent
        enabled: !key.isGap
        hoverEnabled: true
        onPressed: (mouse) => {
            key.down = true
            key.keyPressed(mouse.x, mouse.y)
        }
        onPositionChanged: (mouse) => {
            if (pressed) key.keyMoved(mouse.x, mouse.y)
        }
        onReleased: (mouse) => {
            key.down = false
            key.keyReleased(mouse.x, mouse.y,
                            mouse.x >= 0 && mouse.y >= 0 && mouse.x <= key.width && mouse.y <= key.height)
        }
        onCanceled: {
            key.down = false
            key.keyCancelled()
        }
    }
}
