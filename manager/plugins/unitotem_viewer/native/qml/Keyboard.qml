import QtQuick
import UniTotem.Native 1.0
import "keyboard"
import "keyboard/OneEuro.js" as OneEuro
import "Geometry.js" as Geo

// The on-screen keyboard over the stage: the toggle button, the panel (header, keys, resize grip), the variants popup and the
// key preview. Drawn after keyboard.js of the CEF viewer, with its sizes at 1:1. The keys come from KeyboardModel (keyboard.py),
// which decides what a key types; this item sends the pointer events of its own controls only.
Item {
    id: root
    anchors.fill: parent

    // set by Stage.qml: [x, y, w, h] of the focused text field in layer pixels, or null
    property var fieldRect: null
    // set by Stage.qml while the page is inert: no button and no panel
    property bool inert: false
    // set by Stage.qml: [x, y, w, h, side] of the toggle button (Geometry.js buttonSlot): a slot of the ticker bar or the floating square
    property var slot: Geo.buttonSlot(position, [0, 0, 0, 0], width, height)
    // colour of the glyph in a ticker slot (the bar's text colour)
    property color slotColor: "#ffffff"
    readonly property bool integrated: slot[4] !== ""

    readonly property int buttonPx: 56
    readonly property int headerPx: 40
    readonly property int gapPx: 8
    readonly property int keepPx: 160          // width of the header that always stays on the screen
    readonly property int rowWeight: 786       // width of a tablet row in key weight units (see ROW_WEIGHT in keyboard.js)
    readonly property real keyPx: Math.min(40, Math.max(12, 0.019 * bw))
    readonly property var stageConfig: stage.keyboardConfig || ({})
    readonly property var positions: ["top-left", "top", "top-right", "left", "right", "bottom-left", "bottom", "bottom-right"]
    readonly property string position: positions.indexOf(stageConfig.button_position) >= 0
                                       ? stageConfig.button_position : "bottom-right"

    // the panel, in layer pixels; the size is kept proportional to the layer by resized()
    property real bx: 0
    property real by: 0
    property real bw: 0
    property real bh: 0
    property bool touched: false               // the visitor moved or resized the panel
    property bool opened: false
    property bool openedByUser: false          // opened with the button: stays open until X or the button
    property bool moving: false
    property real lastW: 0
    property real lastH: 0

    // variants popup and key preview
    property var press: null                   // {item, id, repeat, alts, long} of the key held down
    property var altList: []
    property var altGeo: ({xs: [], ys: [], ws: [], w: 0, h: 0, rows: []})
    property int altLit: -1
    property bool altsVisible: false
    property real altX: 0
    property real altY: 0
    property string previewLabel: ""
    property bool previewVisible: false
    property real previewX: 0
    property real previewY: 0
    property real previewW: 56
    readonly property real previewH: buttonPx * 1.3

    readonly property string labelFamily: "DejaVu Sans"   // the family VectorText draws with (the CSS sans-serif of the image)

    readonly property int rowsCount: kbd.rows.length
    readonly property real bodyH: bh - headerPx
    readonly property real rowH: rowsCount > 0 ? (bodyH - 2 * gapPx - gapPx * (rowsCount - 1)) / rowsCount : 0

    KeyboardModel {
        id: kbd
        layoutId: root.stageConfig.layout || "en-US"
        onText: (text) => stage.typeText(text)
        onKey: (name) => stage.pressKey(name)
    }

    KeyboardIdle {
        id: idle
        onExpired: {
            // a key held down is input: the timeout starts again
            if (root.press) idle.start()
            else root.close()
        }
    }
    readonly property bool panelOn: opened && !inert
    onPanelOnChanged: if (panelOn) idle.start(); else idle.stop()
    // test hook: the board harness may shorten the time before the panel is shown
    property alias idleTimeoutMs: idle.timeoutMs
    function activity() { idle.activity() }

    Connections {
        target: stage
        function onKeyboardFocusedChanged() { root.focusReport() }
        function onKeyboardSeqChanged() { root.focusReport() }
        function onKeyboardKindChanged() { if (stage.keyboardFocused) kbd.focusKind(stage.keyboardKind) }
    }

    onFieldRectChanged: if (opened && stage.keyboardFocused) placeNear()
    onWidthChanged: resized()
    onHeightChanged: resized()

    Component.onCompleted: {
        resized()
        if (stage.keyboardFocused) focusReport()
    }

    // ── geometry (limits, clamp, defaultBox, resized of keyboard.js) ──

    function clamp() {
        const W = width
        const H = height
        const minW = Math.min(W, Math.max(300, W * 0.3))
        const minH = Math.min(H, Math.max(headerPx + 110, H * 0.18))
        bw = Math.min(Math.max(bw, minW), W)
        bh = Math.min(Math.max(bh, minH), H)
        const keep = Math.min(keepPx, bw)
        bx = Math.min(Math.max(bx, keep - bw), W - keep)
        by = Math.min(Math.max(by, 0), H - headerPx)
    }

    function defaultBox() {
        const W = width
        const H = height
        touched = false
        // a vertical screen is narrow: the keyboard takes nearly all of its width
        bw = W > H ? W * 0.7 : W * 0.96
        bh = Math.min(H * 0.35, bw * 0.42 + headerPx)
        bx = (W - bw) / 2
        by = H - bh - buttonPx - 24
        clamp()
    }

    // The layer changes size when the window is turned or its screen changes mode: the panel keeps its place and size relative to
    // the screen (the size keeps the proportions of the keys, with one factor for both sides)
    function resized() {
        const W = width
        const H = height
        if (W <= 0 || H <= 0) return
        if (lastW <= 0 || lastH <= 0) {
            defaultBox()                       // first size of the layer
        } else if (lastW !== W || lastH !== H) {
            if (touched) {
                const sx = W / lastW
                const sy = H / lastH
                bx *= sx
                by *= sy
                bw *= sx
                bh *= sx
            } else {
                defaultBox()
            }
        }
        lastW = W
        lastH = H
        clamp()
    }

    // ── showing and hiding ──

    function placeNear() {
        if (!fieldRect) return
        const [, fy, , fh] = fieldRect
        const gap = 12
        const H = height
        bx = (width - bw) / 2                  // always centred
        if (fy + fh + gap + bh <= H) by = fy + fh + gap
        else by = fy - gap - bh               // no room below: above the field
        clamp()
    }

    // A focus report (on, or a touch on a field that already has the focus) opens the keyboard; losing the focus closes what
    // opened itself. The visitor's own opening stays until X or the button.
    function focusReport() {
        idle.activity()
        if (!stage.keyboardFocused) {
            if (!openedByUser) opened = false
            return
        }
        kbd.focusKind(stage.keyboardKind)
        if (!opened) {
            opened = true
            openedByUser = false
        }
        placeNear()
    }

    function close() {
        opened = false
        openedByUser = false
    }

    function toggleByButton() {
        if (opened) {
            close()
        } else {
            defaultBox()                       // a button opening starts where the keyboard always starts
            opened = true
            openedByUser = true
        }
    }

    // ── toggle button ──

    // Floating square, or exactly the slot the ticker bar keeps for it (no background of its own: the bar's)
    Item {
        id: toggle
        objectName: "keyboardToggle"
        visible: root.stageConfig.enabled !== false && !root.inert
        x: root.slot[0]
        y: root.slot[1]
        width: root.slot[2]
        height: root.slot[3]
        Rectangle {
            anchors.fill: parent
            visible: !root.integrated
            radius: 12
            color: "#d91e1e1e"                 // rgba(30, 30, 30, .85)
        }
        KeyboardIcon {
            x: Math.round((parent.width - width) / 2)
            y: Math.round((parent.height - height) / 2)
            glyphSize: root.integrated ? Math.max(8, Math.min(parent.height, parent.width) / 2) : 28
            color: root.integrated ? root.slotColor : "#ffffff"
        }
        MouseArea {
            anchors.fill: parent
            onClicked: root.toggleByButton()
        }
    }

    // ── panel ──

    Shadow {
        anchors.fill: panel
        visible: panel.visible && !root.moving
    }

    Rectangle {
        id: panel
        visible: root.opened && !root.inert
        x: root.bx
        y: root.by
        width: root.bw
        height: root.bh
        color: "#222222"
        radius: 10
        clip: true

        // swallows the pointer over the panel (the gaps between the keys included)
        MouseArea {
            anchors.fill: parent
            onPressed: (mouse) => idle.activity()
        }

        // Passive: any touch or pointer movement over the panel is input and nothing is consumed
        // (the page and the ticker move under a resting pointer, which Qt answers with hover events at the same place: not input)
        HoverHandler {
            property point last: Qt.point(-1, -1)
            onPointChanged: {
                if (point.position !== last) {
                    last = point.position
                    idle.activity()
                }
            }
        }
        PointHandler {
            property point last: Qt.point(-1, -1)
            onActiveChanged: idle.activity()
            onPointChanged: {
                if (point.position !== last) {
                    last = point.position
                    idle.activity()
                }
            }
        }

        Rectangle {
            id: header
            x: 0
            y: 0
            width: parent.width
            height: root.headerPx
            color: "#111111"

            VectorText {
                x: 14
                anchors.verticalCenter: parent.verticalCenter
                text: "Keyboard"
                pixelSizeF: 14
                color: "#cccccc"
            }

            MouseArea {
                id: dragArea
                anchors.fill: parent
                property var filterX
                property var filterY
                property real lastX: 0
                property real lastY: 0
                onPressed: (mouse) => {
                    const p = mapToItem(root, mouse.x, mouse.y)
                    const t = Date.now()
                    filterX = OneEuro.create(p.x, t)
                    filterY = OneEuro.create(p.y, t)
                    lastX = p.x
                    lastY = p.y
                    root.moving = true
                }
                onPositionChanged: (mouse) => {
                    idle.activity()
                    const p = mapToItem(root, mouse.x, mouse.y)
                    const t = Date.now()
                    const x = filterX(p.x, t)
                    const y = filterY(p.y, t)
                    root.bx += x - lastX
                    root.by += y - lastY
                    lastX = x
                    lastY = y
                    root.touched = true
                    root.clamp()
                }
                onReleased: {
                    root.moving = false
                    root.clamp()
                }
                onCanceled: {
                    root.moving = false
                    root.clamp()
                }
            }

            Item {
                id: closeButton
                width: root.headerPx
                height: root.headerPx
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter

                VectorText {
                    anchors.centerIn: parent
                    text: "✕"
                    pixelSizeF: 22
                    color: "#ffffff"
                }
                MouseArea {
                    anchors.fill: parent
                    onClicked: root.close()
                }
            }
        }

        Item {
            id: body
            x: 0
            y: root.headerPx
            width: parent.width
            height: parent.height - root.headerPx

            Rectangle {
                anchors.fill: parent
                color: "#eff4fa"
            }

            Repeater {
                model: kbd.rows
                delegate: Item {
                    id: rowItem
                    x: 8
                    y: 8 + index * (root.rowH + root.gapPx)
                    width: body.width - 16
                    height: root.rowH
                    property var geo: root.rowGeometry(modelData, width)

                    Repeater {
                        model: modelData
                        delegate: Key {
                            id: keyItem
                            x: rowItem.geo.xs[index]
                            width: rowItem.geo.ws[index]
                            height: rowItem.height
                            keyData: modelData
                            labelPx: root.keyPx
                            onKeyPressed: (mx, my) => root.keyDown(keyItem, mx, my)
                            onKeyMoved: (mx, my) => root.keyMove(keyItem, mx, my)
                            onKeyReleased: (mx, my, inside) => root.keyUp(keyItem, mx, my, inside)
                            onKeyCancelled: root.keyCancel(keyItem)
                        }
                    }
                }
            }
        }

        // resize grip: two diagonal bands, `linear-gradient(135deg, ...)` of 36 px
        Canvas {
            id: grip
            width: 36
            height: 36
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            onPaint: {
                const c = getContext("2d")
                c.reset()
                c.save()
                c.beginPath()
                c.rect(0, 0, width, height)
                c.clip()
                c.fillStyle = "#888888"
                // the points with x + y between 0.5 and 0.58 of twice the side, and between 0.7 and 0.78
                const s = width
                for (const [a, b] of [[0.5, 0.58], [0.7, 0.78]]) {
                    c.beginPath()
                    c.moveTo(a * 2 * s, 0)
                    c.lineTo(b * 2 * s, 0)
                    c.lineTo(0, b * 2 * s)
                    c.lineTo(0, a * 2 * s)
                    c.closePath()
                    c.fill()
                }
                c.restore()
            }
            MouseArea {
                id: gripArea
                anchors.fill: parent
                property var filterX
                property var filterY
                property real lastX: 0
                property real lastY: 0
                onPressed: (mouse) => {
                    const p = mapToItem(root, mouse.x, mouse.y)
                    const t = Date.now()
                    filterX = OneEuro.create(p.x, t)
                    filterY = OneEuro.create(p.y, t)
                    lastX = p.x
                    lastY = p.y
                }
                onPositionChanged: (mouse) => {
                    idle.activity()
                    const p = mapToItem(root, mouse.x, mouse.y)
                    const t = Date.now()
                    const x = filterX(p.x, t)
                    const y = filterY(p.y, t)
                    root.bw += x - lastX
                    root.bh += y - lastY
                    lastX = x
                    lastY = y
                    root.touched = true
                    root.clamp()
                }
                onReleased: root.clamp()
            }
        }
    }

    // ── rows and keys ──

    // Widths and x of the keys of one row: each key is its weight's share of the row (as keyboard.js sizeKeys) less its share of
    // the gaps, so the row is flush to both sides. Keys without a weight share the room left. The numeric pad is equal keys.
    function rowGeometry(row, rowW) {
        const n = row.length
        const xs = []
        const ws = []
        if (kbd.numeric) {
            const each = (rowW - gapPx * (n - 1)) / n
            for (let i = 0; i < n; i++) { xs.push(i * (each + gapPx)); ws.push(each) }
            return {xs: xs, ws: ws}
        }
        const total = Math.max(rowWeight, row.reduce((t, k) => t + (k.weight || 0), 0))
        let fixed = 0
        let zeros = 0
        for (let i = 0; i < n; i++) {
            const w = row[i].weight || 0
            if (!w) { ws.push(-1); zeros++; continue }
            const share = w / total
            const px = share * rowW - gapPx * (1 - share)
            ws.push(px)
            fixed += px
        }
        const zeroW = zeros ? Math.max(0, (rowW - fixed - gapPx * (n - 1)) / zeros) : 0
        let x = 0
        for (let i = 0; i < n; i++) {
            if (ws[i] < 0) ws[i] = zeroW
            xs.push(x)
            x += ws[i] + gapPx
        }
        return {xs: xs, ws: ws}
    }

    // Press, long press, slide and release of a key: a key types on release when the press started and ended on it; backspace
    // and the arrows repeat while held; a key with variants opens them after a long press.
    function cancelPress() {
        longTimer.stop()
        repeatDelay.stop()
        repeatTimer.stop()
        previewVisible = false
        altsVisible = false
        altLit = -1
        if (press) press.item.down = false
        press = null
    }

    function keyDown(item, mx, my) {
        idle.activity()
        cancelPress()
        const d = item.keyData
        if (!d || d.fn === "gap") return
        press = {item: item, id: d.id || "", repeat: !!d.repeat, alts: d.alts || [], long: false}
        if (press.repeat) {
            kbd.tap(press.id)
            repeatDelay.start()
            return
        }
        if (press.alts.length) {
            showPreview(item, d.label || "")
            longTimer.start()
        }
    }

    function keyMove(item, mx, my) {
        idle.activity()
        if (!press || press.item !== item || !press.long) return
        altLit = pickVariant(item.mapToItem(root, mx, my))
    }

    function keyUp(item, mx, my, inside) {
        idle.activity()
        if (!press || press.item !== item) return
        const p = press
        let chosen = -1
        if (p.long) {
            const pt = item.mapToItem(root, mx, my)
            // the variants are picked on their own row or on the row of the key: a release anywhere else cancels
            const onPopup = pt.x >= altX && pt.x <= altX + altGeo.w && pt.y >= altY && pt.y <= altY + altGeo.h
            const rowTop = item.mapToItem(root, 0, 0).y
            const onRow = pt.y >= rowTop && pt.y <= rowTop + item.height
            if (onPopup || onRow) chosen = pickVariant(pt)
        }
        cancelPress()
        if (p.repeat) return
        if (p.long) {
            if (chosen >= 0) kbd.tapAlt(p.id, chosen)
            return
        }
        if (inside) kbd.tap(p.id)
    }

    function keyCancel(item) {
        if (press && press.item === item) cancelPress()
    }

    // The variants popup (`#ut-kbd-alts`): white, wrapped rows of 56 px keys, 4 px padding and gaps, at most 80 % of the layer.
    function layoutVariants(list) {
        const pad = 4
        const gap = 4
        const cell = buttonPx
        const maxW = width * 0.8
        const inner = Math.max(cell, maxW - 2 * pad)
        const advance = (label) => metrics.advance(label, root.labelFamily, false, 26)
        const rows = []
        let row = null
        let cur = 0
        for (let i = 0; i < list.length; i++) {
            const w = Math.max(cell, advance(list[i].label))
            if (!row || (row.items.length && cur + gap + w > inner)) {
                row = {items: [], w: 0}
                rows.push(row)
                cur = 0
            }
            if (row.items.length) cur += gap
            cur += w
            row.items.push({i: i, w: w})
            row.w = cur
        }
        const widest = rows.reduce((m, r) => Math.max(m, r.w), 0)
        const cw = Math.min(maxW, 2 * pad + widest)
        const xs = []
        const ys = []
        const ws = []
        rows.forEach((r, ri) => {
            let x = pad + (cw - 2 * pad - r.w) / 2
            for (const it of r.items) {
                xs[it.i] = x
                ys[it.i] = pad + ri * (cell + gap)
                ws[it.i] = it.w
                x += it.w + gap
            }
        })
        const ch = 2 * pad + rows.length * cell + Math.max(0, rows.length - 1) * gap
        return {xs: xs, ys: ys, ws: ws, w: cw, h: ch, rows: rows.map(r => r.items.map(it => it.i))}
    }

    // the variant under the point (layer coordinates): the row nearest to its height, then the last variant that starts at or before it
    function pickVariant(pt) {
        const g = altGeo
        if (!g.rows.length) return -1
        const ax = pt.x - altX
        const ay = pt.y - altY
        let best = 0
        let bestDist = Infinity
        g.rows.forEach((items, r) => {
            const centre = 4 + r * (buttonPx + 4) + buttonPx / 2
            const dist = Math.abs(ay - centre)
            if (dist < bestDist) { bestDist = dist; best = r }
        })
        const items = g.rows[best]
        let chosen = items[0]
        for (const i of items) if (ax >= g.xs[i]) chosen = i
        return chosen
    }

    function openVariants() {
        if (!press || press.long || !press.alts.length) return
        press.long = true
        previewVisible = false
        altGeo = layoutVariants(press.alts)
        altList = press.alts
        const p = press.item.mapToItem(root, 0, 0)
        altX = Math.min(Math.max(p.x, 0), Math.max(0, width - altGeo.w))
        altY = Math.max(p.y - altGeo.h - 6, 0)
        altLit = -1
        altsVisible = true
    }

    // the key preview bubble (`#ut-kbd-preview`) above a pressed key with variants
    function showPreview(item, label) {
        if (!label.trim()) return
        previewLabel = label
        previewW = Math.max(buttonPx, metrics.advance(label, root.labelFamily, false, 34) + 20)
        const p = item.mapToItem(root, 0, 0)
        previewX = Math.min(Math.max(p.x + item.width / 2 - previewW / 2, 0), Math.max(0, width - previewW))
        previewY = Math.max(p.y - previewH - 4, 0)
        previewVisible = true
    }

    TextMetrics {
        id: metrics
    }

    Timer {
        id: longTimer
        interval: 380
        onTriggered: root.openVariants()
    }
    Timer {
        id: repeatDelay
        interval: 400
        onTriggered: repeatTimer.start()
    }
    Timer {
        id: repeatTimer
        interval: 60
        repeat: true
        onTriggered: if (root.press) { idle.activity(); kbd.tap(root.press.id) }
    }

    // ── variants and preview: drawn above the panel, no pointer events of their own ──

    // shadows are siblings below their box: a child layer would darken the box
    Shadow {
        anchors.fill: altsBox
        visible: altsBox.visible
    }

    Rectangle {
        id: altsBox
        visible: root.altsVisible
        x: root.altX
        y: root.altY
        width: root.altGeo.w
        height: root.altGeo.h
        color: "#ffffff"
        radius: 10
        Repeater {
            model: root.altList
            delegate: Rectangle {
                x: root.altGeo.xs[index] || 0
                y: root.altGeo.ys[index] || 0
                width: root.altGeo.ws[index] || 0
                height: root.buttonPx
                radius: 8
                color: index === root.altLit ? "#4a90e2" : "transparent"
                VectorText {
                    anchors.centerIn: parent
                    text: modelData.label || ""
                    pixelSizeF: 26
                    color: index === root.altLit ? "#ffffff" : "#111111"
                }
            }
        }
    }

    Shadow {
        anchors.fill: preview
        visible: preview.visible
        offsetY: 2
        blurPx: 14
    }

    Rectangle {
        id: preview
        visible: root.previewVisible
        x: root.previewX
        y: root.previewY
        width: root.previewW
        height: root.previewH
        radius: 10
        color: "#ffffff"
        VectorText {
            anchors.centerIn: parent
            text: root.previewLabel
            pixelSizeF: 34
            color: "#111111"
        }
    }
}
