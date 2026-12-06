import QtQuick
import "Css.js" as Css

// One <span> of the Welcome page: fades in with a blur (0.8 s after `delay`) around content that grows from 0.75 to 1.
// `box` is the element's rectangle in pane coordinates; children are placed in pane coordinates minus (originX, originY).
Item {
    id: root
    property real time: 0
    property real delay: 0
    property rect box: Qt.rect(0, 0, 0, 0)
    property real padding: 12
    property bool shown: true
    default property alias content: scaler.data
    readonly property real originX: Math.floor(box.x - padding)
    readonly property real originY: Math.floor(box.y - padding)
    readonly property real fade: Css.fadeIn(time, delay)
    readonly property real scaleNow: Css.welcomeScale(time)

    x: originX
    y: originY
    width: Math.ceil(box.x + box.width + padding) - originX
    height: Math.ceil(box.y + box.height + padding) - originY
    visible: shown && fade > 0
    opacity: fade

    FxBlur {
        anchors.fill: parent
        blurPx: 4 * (1 - root.fade)
        Item {
            id: scaler
            anchors.fill: parent
            transform: Scale {
                origin.x: root.box.x + root.box.width / 2 - root.originX
                origin.y: root.box.y + root.box.height / 2 - root.originY
                xScale: root.scaleNow
                yScale: root.scaleNow
            }
        }
    }
}
