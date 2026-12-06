import QtQuick
import UniTotem.Native 1.0

// The RSS bar: a crawl in one or two lanes and an optional clock. `config` is the SetTicker settings, `items` the merged
// headlines. The host places this item; `barHeight` is the height it asks for (0 when there is nothing to show).
// The crawl is a linear function of the lane time `t`: every page sits at (stream start - speed * t), pages follow each
// other without a gap. `t` is the frame clock (FrameAnimation) unless `time` is set (tests: a fixed phase, in seconds).
Item {
    id: root

    TickerEngine {
        id: eng
        sync: root.syncRender
        nowMs: root.nowMs
    }
    Connections {
        target: eng
        function onLanesReset() { root._clock = 0 }
    }

    property var config: ({})
    property var items: []
    property bool active: true
    property real time: -1              // lane time override in seconds; negative = frame clock
    property real nowMs: -1             // wall clock override for the clock and the selection; negative = real
    property real refWidth: 0           // window size for the font (percent of the smaller side); 0 = the window of this item
    property real refHeight: 0
    property bool syncRender: false
    property real slotWidth: 0          // room kept at one end for the keyboard button, 0 = none
    property string slotSide: "end"     // "start" | "end"
    readonly property color fgColor: eng.fgColor
    readonly property real barHeight: eng.barHeight
    implicitHeight: eng.barHeight

    readonly property real windowW: refWidth > 0 ? refWidth : (Window.window ? Window.width : 0)
    readonly property real windowH: refHeight > 0 ? refHeight : (Window.window ? Window.height : 0)

    property real _clock: 0
    readonly property real t: time >= 0 ? time : _clock


    function applySize() { if (windowW > 0 && windowH > 0) eng.setSize(root.width, windowW, windowH) }
    function applySlot() { eng.setSlot(slotWidth, slotSide) }
    onSlotWidthChanged: applySlot()
    onSlotSideChanged: applySlot()
    onWidthChanged: applySize()
    onWindowWChanged: applySize()
    onWindowHChanged: applySize()
    onConfigChanged: { eng.setConfig(root.config); applySize() }
    onItemsChanged: eng.setItems(root.items)
    onTimeChanged: if (time >= 0) eng.advance(time)
    Component.onCompleted: { applySlot(); eng.setConfig(root.config); eng.setItems(root.items); applySize() }

    FrameAnimation {
        running: root.active && root.time < 0 && eng.barHeight > 0
        onTriggered: root._clock += frameTime
    }

    Timer {
        interval: 250
        repeat: true
        running: root.active && root.time < 0
        onTriggered: eng.advance(root._clock)
    }

    clip: true

    Rectangle {
        anchors.fill: parent
        color: eng.bgColor
        visible: eng.barHeight > 0
    }

    Repeater {
        model: eng.laneCount
        delegate: Item {
            id: lane
            required property int index
            x: eng.laneX
            y: eng.laneTops[index]
            width: eng.laneWidth
            height: eng.lineHeight
            clip: true
            visible: eng.barHeight > 0

            Repeater {
                model: lane.index === 0 ? eng.lane0 : eng.lane1
                delegate: Item {
                    id: page
                    required property real pageStart
                    required property real pageWidth
                    required property var tiles
                    x: pageStart - eng.speedPx * root.t
                    height: lane.height
                    visible: x < lane.width && x + pageWidth > 0
                    Repeater {
                        model: page.tiles
                        delegate: TickerTile {
                            required property var modelData
                            required property int index
                            x: index * 2048
                            image: modelData
                        }
                    }
                }
            }
        }
    }

    Item {
        x: eng.clockX
        width: eng.clockWidth
        height: eng.barHeight
        visible: eng.clockOn && eng.clockWidth > 0
        TickerTile { padding: 0; image: eng.clockImage }
    }
}
