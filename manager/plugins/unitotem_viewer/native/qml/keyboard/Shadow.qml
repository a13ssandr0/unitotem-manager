import QtQuick

// Drop shadow of a rounded rectangle (`box-shadow: 0 OFFSET BLUR #000a`) from stacked translucent rectangles: each layer one
// step larger, the falloff is linear over BLUR (the CSS one is gaussian: an approximation). Plain layers, not RectangularShadow: the effect shaders do not run on the software scene graph of the test rigs.
// The item takes the size of the box it shadows (anchors.fill).
Item {
    id: shadow

    property real blurPx: 24
    property real offsetY: 4
    // opacity at the edge of the box: the CSS colour #000a (0.667) halved, a blurred edge is at half its opacity
    property real alpha: 0.333
    property real radiusPx: 10
    readonly property int steps: 24

    Repeater {
        model: shadow.steps
        Rectangle {
            required property int index
            readonly property real grow: (index + 1) * shadow.blurPx / shadow.steps
            x: -grow
            y: shadow.offsetY - grow
            width: shadow.width + 2 * grow
            height: shadow.height + 2 * grow
            radius: shadow.radiusPx + grow
            color: "#000000"
            opacity: 1 - Math.pow(1 - shadow.alpha, 1 / shadow.steps)
        }
    }
}
