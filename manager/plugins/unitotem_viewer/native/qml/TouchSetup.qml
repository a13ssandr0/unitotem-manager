import QtQuick

// Veil of the guided touch panel setup: one target (a circle or the quarter to touch), step dots, an error text; while a result is tried a
// dot follows each finger. It swallows every touch. `state` is the node's: {phase: running | try | error, method, step, total, spot: {x, y}, message}.
Item {
    id: root

    property var state: ({})
    readonly property string phase: (state && state.phase) || ""
    readonly property real vmin: Math.min(width, height) / 100
    readonly property int total: Math.max(1, Math.min(12, Number(state && state.total) || 4))
    readonly property int step: Math.max(0, Math.min(total, Number(state && state.step) || 0))
    readonly property bool hasSpot: !!(state && state.spot)
    readonly property real spotX: hasSpot ? Math.max(0, Math.min(1, Number(state.spot.x))) : 0
    readonly property real spotY: hasSpot ? Math.max(0, Math.min(1, Number(state.spot.y))) : 0

    visible: phase === "running" || phase === "try" || phase === "error"

    Rectangle {
        anchors.fill: parent
        color: root.phase === "try" ? "#8c070c16" : "#e6070c16"
    }

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.AllButtons
        preventStealing: true
        onWheel: function (wheel) { wheel.accepted = true }
    }

    // Quarter of the screen the spot is in (simple method)
    Rectangle {
        id: quarter
        visible: root.phase === "running" && root.hasSpot && root.state.method !== "points"
        x: root.spotX < 0.5 ? 0 : root.width / 2
        y: root.spotY < 0.5 ? 0 : root.height / 2
        width: root.width / 2
        height: root.height / 2
        color: "#8cff9800"
        border.color: "#ff9800"
        border.width: 0.8 * root.vmin
        SequentialAnimation on opacity {
            running: quarter.visible
            loops: Animation.Infinite
            NumberAnimation { to: 0.45; duration: 550 }
            NumberAnimation { to: 1; duration: 550 }
        }
    }

    // Circle to touch (precise method)
    Rectangle {
        id: target
        visible: root.phase === "running" && root.hasSpot && root.state.method === "points"
        width: 14 * root.vmin
        height: width
        x: root.spotX * root.width - width / 2
        y: root.spotY * root.height - height / 2
        radius: width / 2
        color: "transparent"
        border.color: "#ff9800"
        border.width: 0.9 * root.vmin
        Rectangle {
            anchors.centerIn: parent
            width: parent.width * 0.38
            height: width
            radius: width / 2
            color: "#ff9800"
        }
        SequentialAnimation {
            running: target.visible
            loops: Animation.Infinite
            ParallelAnimation {
                NumberAnimation { target: target; property: "scale"; to: 1.18; duration: 550; easing.type: Easing.InOutQuad }
                NumberAnimation { target: target; property: "opacity"; to: 0.65; duration: 550 }
            }
            ParallelAnimation {
                NumberAnimation { target: target; property: "scale"; to: 1; duration: 550; easing.type: Easing.InOutQuad }
                NumberAnimation { target: target; property: "opacity"; to: 1; duration: 550 }
            }
        }
    }

    Column {
        visible: root.phase === "error"
        anchors.centerIn: parent
        width: parent.width - 16 * root.vmin
        spacing: 1.6 * root.vmin
        Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            text: "That did not work"
            color: "white"
            font.bold: true
            font.pixelSize: Math.round(5 * root.vmin)
        }
        Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
            text: String((root.state && root.state.message) || "Look at the computer.")
            color: "white"
            opacity: 0.75
            font.pixelSize: Math.round(2.8 * root.vmin)
        }
    }

    Row {
        visible: root.phase === "running"
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 6 * root.vmin
        spacing: 2 * root.vmin
        Repeater {
            model: root.total
            Rectangle {
                required property int index
                width: 2 * root.vmin
                height: width
                radius: width / 2
                color: index < root.step ? "#4caf50" : (index === root.step ? "#ffffff" : "#47ffffff")
            }
        }
    }

    // A dot under each finger while a result is tried
    MultiPointTouchArea {
        anchors.fill: parent
        enabled: root.phase === "try"
        maximumTouchPoints: 10
        touchPoints: [TouchPoint { id: p0 }, TouchPoint { id: p1 }, TouchPoint { id: p2 }, TouchPoint { id: p3 }, TouchPoint { id: p4 },
                      TouchPoint { id: p5 }, TouchPoint { id: p6 }, TouchPoint { id: p7 }, TouchPoint { id: p8 }, TouchPoint { id: p9 }]
        Repeater {
            model: [p0, p1, p2, p3, p4, p5, p6, p7, p8, p9]
            Rectangle {
                required property var modelData
                visible: modelData.pressed
                width: 9 * root.vmin
                height: width
                radius: width / 2
                x: modelData.x - width / 2
                y: modelData.y - height / 2
                color: "#29b6f6"
                opacity: 0.85
            }
        }
    }
}
