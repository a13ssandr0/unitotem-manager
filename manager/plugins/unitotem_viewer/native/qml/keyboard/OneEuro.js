.pragma library
// Inspired by One Euro Filter (Casiez et al., CHI 2012): speed-adaptive low-pass filter for the drag position.
// Returns a filter of one coordinate: call filter(value, timeMs) for every event. The cutoff grows with the speed, so the
// position is steady when the finger is slow and follows it at once when it is fast.
function create(start, time, minCutoff, beta, derivativeCutoff) {
    minCutoff = minCutoff === undefined ? 1.5 : minCutoff
    beta = beta === undefined ? 0.05 : beta
    derivativeCutoff = derivativeCutoff === undefined ? 1 : derivativeCutoff
    var value = start
    var speed = 0
    var last = time
    function alpha(cutoff, dt) {
        return 1 / (1 + 1 / (2 * Math.PI * cutoff * dt))
    }
    return function (next, now) {
        var dt = Math.max((now - last) / 1000, 0.001)
        last = now
        speed += alpha(derivativeCutoff, dt) * ((next - value) / dt - speed)
        value += alpha(minCutoff + beta * Math.abs(speed), dt) * (next - value)
        return value
    }
}
