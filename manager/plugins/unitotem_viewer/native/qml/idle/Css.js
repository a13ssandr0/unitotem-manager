.pragma library
// CSS timing and animation arithmetic shared by the idle scenes (so a frame can be rendered at any animation time).

// cubic-bezier(x1, y1, x2, y2) at input progress x (0..1): solves x(s) = x by bisection, returns y(s)
function bezier(x1, y1, x2, y2, x) {
    if (x <= 0) return 0
    if (x >= 1) return 1
    var lo = 0, hi = 1, s = x
    for (var i = 0; i < 40; i++) {
        s = (lo + hi) / 2
        var u = 1 - s
        var bx = 3 * u * u * s * x1 + 3 * u * s * s * x2 + s * s * s
        if (bx < x) lo = s; else hi = s
    }
    u = 1 - s
    return 3 * u * u * s * y1 + 3 * u * s * s * y2 + s * s * s
}

function ease(x) { return bezier(0.25, 0.1, 0.25, 1, x) }

// steps(n) with the jump at the end
function steps(n, x) {
    if (x >= 1) return 1
    return Math.floor(Math.max(0, x) * n + 1e-9) / n
}

function clamp01(x) { return Math.min(1, Math.max(0, x)) }

// Progress (0..1) of an animation with a delay and a duration at time t seconds, before the timing function
function progress(t, delay, duration) { return clamp01((t - delay) / duration) }

// Welcome background: background-position-x as a fraction 0..1, keyframes 0% -> 100% -> 0% over 5 s, `ease` on each half
function gradientPosition(t) {
    var f = (t % 5 + 5) % 5 / 5
    return f < 0.5 ? ease(f * 2) : 1 - ease((f - 0.5) * 2)
}

// Welcome scale: 0.75 -> 1 over 3 s, cubic-bezier(.5,1,.89,1), kept at 1 afterwards
function welcomeScale(t) { return 0.75 + 0.25 * bezier(0.5, 1, 0.89, 1, progress(t, 0, 3)) }

// Welcome fade-in of a span: 0 -> 1 over 0.8 s after `delay`, cubic-bezier(.11,0,.5,0)
function fadeIn(t, delay) { return bezier(0.11, 0, 0.5, 0, progress(t, delay, 0.8)) }

// Boot ring angle in degrees: 0 -> 1080 over 3 s in steps(60)
function ringAngle(t) { return 1080 * steps(60, ((t % 3) + 3) % 3 / 3) }

// Boot glow opacity: 0 -> 1 over 1.5 s in steps(15), alternate, infinite (the reversed pass runs the steps backwards)
function glowOpacity(t) {
    var cycle = ((t % 3) + 3) % 3
    return cycle < 1.5 ? steps(15, cycle / 1.5) : 1 - steps(15, (cycle - 1.5) / 1.5)
}
