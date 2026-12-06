.pragma library
// Geometry of the Welcome page (first-boot.html.j2): the centred <main> (shrink-to-fit width, translate(-50%, -50%)) with the
// title, the hotspot line (wrapped words and <code> boxes) and the QR code. All values in pixels of the pane; `m` is a TextMetrics.

var SANS = "DejaVu Sans", MONO = "DejaVu Sans Mono"

function words(text) { return text === "" ? [] : text.split(/ +/).filter(function (w) { return w !== "" }) }

// The tokens of "Connect to <ssid> wifi with password <password> to begin."; code tokens are drawn in a box
function tokens(wifi) {
    var out = []
    function plain(t) { words(t).forEach(function (w) { out.push({ text: w, code: false }) }) }
    plain("Connect to")
    out.push({ text: wifi.ssid, code: true })
    plain("wifi with password")
    out.push({ text: wifi.password, code: true })
    plain("to begin.")
    return out
}

function layout(m, W, H, wifi) {
    var vw = W / 100
    var r = { vw: vw, h1: {}, h5: null, qr: null }
    var fs1 = 3.5 * vw, lh1 = 1.2 * fs1
    r.h1 = { size: fs1, lineHeight: lh1, adv: m.advance("Welcome to UniTotem", SANS, true, fs1) }
    var maxContent = r.h1.adv, content = lh1 + 8
    if (wifi) {
        var fs2 = 1.5 * vw, lh2 = 1.2 * fs2, padX = 0.25 * vw, padY = 0.125 * vw
        var space = m.advance(" ", SANS, false, fs2)
        var toks = tokens(wifi)
        toks.forEach(function (t) {
            t.width = t.code ? m.advance(t.text, MONO, false, fs2) + 2 * padX : m.advance(t.text, SANS, false, fs2)
        })
        var one = toks.reduce(function (s, t) { return s + t.width }, 0) + space * (toks.length - 1)
        var qrSide = 20 * vw
        maxContent = Math.max(maxContent, one, qrSide)
        r.mainW = Math.min(maxContent, W / 2)
        if (maxContent <= W / 2) r.mainW = maxContent
        var lines = [], cur = [], curW = 0
        toks.forEach(function (t) {
            var w = cur.length ? curW + space + t.width : t.width
            if (cur.length && w > r.mainW) { lines.push({ tokens: cur, width: curW }); cur = [t]; curW = t.width }
            else { cur.push(t); curW = w }
        })
        lines.push({ tokens: cur, width: curW })
        r.h5 = { size: fs2, lineHeight: lh2, padX: padX, padY: padY, space: space, lines: lines, height: lines.length * lh2 }
        // the strut of the QR block (16 px, line-height normal) sits below the SVG's baseline
        var strut = m.descent(SANS, false, 16)
        r.qr = { side: qrSide, height: qrSide + strut }
        // margin-bottom of the h5 (8 px) collapses into the 3.5rem margin-top of the QR block
        r.h5Top = lh1 + 8
        r.qrTop = r.h5Top + r.h5.height + 56
        content = r.qrTop + r.qr.height
    } else {
        r.mainW = r.h1.adv
    }
    r.mainH = content
    r.mainLeft = W / 2 - r.mainW / 2
    r.mainTop = H / 2 - content / 2
    return r
}
