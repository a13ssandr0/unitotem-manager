.pragma library
// Pixel geometry of the stage; same rules as native/layout.py (pane_pixels, ticker_pixels), checked against it by test_native_layout.py.

function snap(position, size) {
    var start = Math.floor(position + 0.5)
    return [start, Math.floor(position + size + 0.5) - start]
}

function clamp(value, low, high) {
    return Math.min(high, Math.max(low, value))
}

// [panes box, ticker box] inside an area of width x height pixels, each [x, y, w, h]
function tickerGeometry(mode, position, bar, width, height) {
    bar = clamp(+bar || 0, 0, height)
    if ((mode !== "overlay" && mode !== "reserve") || bar <= 0)
        return [[0, 0, width, height], [0, 0, 0, 0]]
    var top = position === "top"
    var ticker = [0, top ? 0 : height - bar, width, bar]
    if (mode === "overlay")
        return [[0, 0, width, height], ticker]
    return [[0, top ? bar : 0, width, height - bar], ticker]
}

// area: {left, top, width, height} percent of the window; returns [areaX, areaY, areaW, areaH] in pixels (not snapped)
function areaBox(area, width, height) {
    return [area.left * width / 100, area.top * height / 100, area.width * width / 100, area.height * height / 100]
}

// Snapped pixel rectangle [x, y, w, h] of a pane (percent of the panes' box) in the window
function paneRect(px, py, pw, ph, area, mode, position, bar, width, height) {
    var a = areaBox(area, width, height)
    var box = tickerGeometry(mode, position, bar, a[2], a[3])[0]
    var ox = a[0] + box[0], oy = a[1] + box[1]
    var x = snap(ox + px * box[2] / 100, pw * box[2] / 100)
    var y = snap(oy + py * box[3] / 100, ph * box[3] / 100)
    return [x[0], y[0], x[1], y[1]]
}

function tickerRect(area, mode, position, bar, width, height) {
    var a = areaBox(area, width, height)
    var t = tickerGeometry(mode, position, bar, a[2], a[3])[1]
    var x = snap(a[0] + t[0], t[2]), y = snap(a[1] + t[1], t[3])
    return [x[0], y[0], x[1], y[1]]
}

var BUTTON_PX = 56
var BUTTON_MARGIN = 12
var BUTTON_POSITIONS = ["top-left", "top", "top-right", "left", "right", "bottom-left", "bottom", "bottom-right"]

// The configured position of the keyboard button, bottom-right when it is not one of the eight
function buttonPosition(value) {
    return BUTTON_POSITIONS.indexOf(value) >= 0 ? value : "bottom-right"
}

// Where the keyboard button sits in a layer of width x height pixels: [x, y, w, h, side]. It floats in its corner or edge
// (side "") unless that square overlaps the ticker bar `ticker` ([x, y, w, h], zero size when there is none): then it is a
// slot of the bar, as high as the bar, at its start for the left positions and at its end for every other (a slot in the middle
// of a centred position would split the lanes); side is "start" or "end". Same rules as keyboard.py button_slot.
function buttonSlot(position, ticker, width, height) {
    position = buttonPosition(position)
    var size = BUTTON_PX, margin = BUTTON_MARGIN
    var left = position.indexOf("left") >= 0, right = position.indexOf("right") >= 0
    var x = Math.max(0, left ? margin : (right ? width - size - margin : (width - size) / 2))
    var y = Math.max(0, position.indexOf("top") === 0 ? margin
        : (position.indexOf("bottom") === 0 ? height - size - margin : (height - size) / 2))
    var tx = ticker[0], ty = ticker[1], tw = ticker[2], th = ticker[3]
    if (!(tw > 0 && th > 0) || !(x < tx + tw && tx < x + size && y < ty + th && ty < y + size))
        return [x, y, size, size, ""]
    var w = Math.min(size, tw)
    return left ? [tx, ty, w, th, "start"] : [tx + tw - w, ty, w, th, "end"]
}

// "contain" | "cover" | "fill" or a number -> 0 | 1 | 2
function fitValue(fit) {
    if (fit === "cover" || fit === 1) return 1
    if (fit === "fill" || fit === 2) return 2
    return 0
}

// Container of a Show payload: 1 web, 2 image, 3 video, 4 audio, "boot" -> name of the content kind
function containerKind(container) {
    switch (container) {
    case 1: case "1": case "web": return "web"
    case 2: case "2": case "image": return "image"
    case 3: case "3": case "video": return "video"
    case 4: case "4": case "audio": return "audio"
    case "boot": return "boot"
    }
    return ""
}

// A local path becomes a file URL; everything else is left to Qt
function toUrl(src) {
    src = String(src || "")
    return src.charAt(0) === "/" ? "file://" + src : src
}
