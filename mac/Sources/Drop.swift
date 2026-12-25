import AppKit

/// The orb: a drop of light that turns into a cursor and back. The same as softfall/drop.py. Places have their origin at the top left, as events do.
typealias Tint = [[CGFloat]]
/// Its light in every state, and the deeper color it runs into.
private let tints: [String: Tint] = [
    "listening": [[0.56, 0.85, 1.0], [0.18, 0.58, 0.90]], "thinking": [[0.76, 0.70, 1.0], [0.50, 0.42, 0.95]], "done": [[0.62, 0.95, 0.80], [0.16, 0.66, 0.48]],
    "hold": [[1.0, 0.78, 0.42], [0.93, 0.55, 0.10]], "paused": [[0.72, 0.74, 0.80], [0.42, 0.44, 0.52]], "muted": [[0.60, 0.62, 0.68], [0.36, 0.38, 0.45]],
]
func shade(_ state: String) -> Tint { tints[state] ?? tints["listening"]! }
func rgb(_ c: [CGFloat], _ alpha: CGFloat = 1) -> CGColor { CGColor(srgbRed: c[0], green: c[1], blue: c[2], alpha: alpha) }
func far(_ a: CGPoint, _ b: CGPoint) -> CGFloat { hypot(a.x - b.x, a.y - b.y) }
let resting: Set = ["listening", "watching", "muted"]
/// Reduce Motion is on, or a rehearsal acts as if.
var still: Bool { stiff || NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }
nonisolated(unsafe) var stiff = false

private let points = 48
/// The cursor, as places at even distances on its edge.
private let edge: [CGPoint] = {
    let arrow = [CGPoint(x: 0, y: 0), CGPoint(x: 0, y: 21), CGPoint(x: 5.6, y: 15.6), CGPoint(x: 14.6, y: 15.2)]
    let sides = arrow.indices.map { (arrow[$0], arrow[($0 + 1) % arrow.count]) }, whole = sides.reduce(0) { $0 + far($1.0, $1.1) }
    return (0..<points).map { i in
        var left = CGFloat(i) / CGFloat(points) * whole, side = 0
        while side < sides.count - 1, left > far(sides[side].0, sides[side].1) { left -= far(sides[side].0, sides[side].1); side += 1 }
        let (a, b) = sides[side], k = left / far(a, b)
        return CGPoint(x: a.x + (b.x - a.x) * k, y: a.y + (b.y - a.y) * k)
    }
}()

struct Look {
    var r: CGFloat = 11, tint: Tint = softfallTint, level: CGFloat = 0, sharp: CGFloat = 0, lean: CGFloat = 0, way: CGFloat = 0
    var t: CGFloat = 0  // seconds, or 0 to keep still
    var trail: [CGPoint] = []  // earlier places from here, newest first
    var turn: CGFloat?, slash = false, tick: CGFloat = 0
    var left: CGFloat?  // what remains of a countdown

    /// Round when sharp is 0, the cursor when it is 1. It ripples with the voice and leans the way it looks.
    fileprivate func outline(_ more: CGFloat = 0) -> CGPath {
        let path = CGMutablePath(), c = cos(way), s = sin(way)
        path.addLines(between: edge.enumerated().map { j, e in
            let a = -0.75 * CGFloat.pi - CGFloat(j) / CGFloat(points) * 2 * .pi
            let ripple = level * (0.12 * sin(3 * a + 7 * t) + 0.06 * sin(5 * a - 10 * t)), out = (r + level * 5) * (1 + ripple + (t > 0 ? 0.035 * sin(2 * a + 1.6 * t) : 0)) + more
            var u = out * cos(a - way), v = out * sin(a - way)
            (u, v) = (u * (1 + lean * (u > 0 ? 1.7 : 0.1)), v * (1 - lean * (u > 0 ? 0.28 : 0.11)))
            let x = u * c - v * s, y = u * s + v * c
            return CGPoint(x: x + (e.x - x) * sharp, y: y + (e.y - y) * sharp)
        })
        path.closeSubpath()
        return path
    }
}
private let softfallTint = shade("listening")

/// Draws into a context whose y axis points down.
func paint(_ cg: CGContext, _ at: CGPoint, _ look: Look) {
    let light = look.tint[0], deep = look.tint[1], r = look.r, sharp = look.sharp
    cg.saveGState()
    defer { cg.restoreGState() }
    cg.translateBy(x: at.x, y: at.y)
    cg.setLineCap(.round)
    cg.setLineJoin(.round)
    func line(_ width: CGFloat, _ color: CGColor, _ path: (CGContext) -> Void) {
        cg.setLineWidth(width)
        cg.setStrokeColor(color)
        path(cg)
        cg.strokePath()
    }
    func fill(_ path: CGPath, _ color: CGColor) { cg.addPath(path); cg.setFillColor(color); cg.fillPath() }
    var before = CGPoint(x: 4 * sharp, y: 6 * sharp)
    for (i, p) in look.trail.enumerated() {
        let k = 1 - CGFloat(i + 1) / CGFloat(look.trail.count + 1), next = CGPoint(x: p.x + 4 * sharp, y: p.y + 6 * sharp)
        line(9 * k, rgb(light, 0.34 * k)) { $0.move(to: before); $0.addLine(to: next) }
        before = next
    }
    if sharp < 0.98 { for (more, alpha) in [(8.0, 0.13), (4.0, 0.24)] { fill(look.outline(more), rgb(light, alpha * (1 - sharp))) } }
    cg.translateBy(x: 0.8, y: 1.8)
    fill(look.outline(1.2), CGColor(srgbRed: 0.03, green: 0.08, blue: 0.16, alpha: 0.30))
    cg.translateBy(x: -0.8, y: -1.8)
    let body = look.outline()
    cg.saveGState()
    cg.addPath(body)
    cg.clip()
    let shine = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB), colors: [rgb(light.map { $0 + (1 - $0) * 0.85 }), rgb(light), rgb(deep)] as CFArray, locations: [0, 0.45, 1])!
    cg.drawLinearGradient(shine, start: CGPoint(x: -r, y: -r), end: CGPoint(x: r + 2, y: r + 5), options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
    cg.restoreGState()
    line(1.5, rgb([1, 1, 1], 0.95)) { $0.addPath(body) }
    // With y pointing down, "not clockwise" is what looks clockwise.
    if let turn = look.turn { line(1.8, rgb(light, 0.85)) { $0.addArc(center: .zero, radius: r + 5.5, startAngle: turn, endAngle: turn + 1.5, clockwise: false) } }
    if let left = look.left, left > 0 { line(3, rgb(deep)) { $0.addArc(center: .zero, radius: r + 7, startAngle: -.pi / 2, endAngle: -.pi / 2 + left * 2 * .pi, clockwise: false) } }
    if look.slash {
        let d = r * 0.85
        for (width, color) in [(4.6, rgb([0.07, 0.08, 0.11])), (2.0, rgb([0.95, 0.96, 0.98]))] { line(width, color) { $0.move(to: CGPoint(x: -d, y: -d)); $0.addLine(to: CGPoint(x: d, y: d)) } }
    }
    if look.tick > 0 {
        let k = r / 10
        line(2.4, CGColor(srgbRed: 0.04, green: 0.23, blue: 0.17, alpha: look.tick)) { $0.addLines(between: [CGPoint(x: -4.5 * k, y: 0.3 * k), CGPoint(x: -1.2 * k, y: 3.6 * k), CGPoint(x: 5 * k, y: -3.4 * k)]) }
    }
}

/// Where the drop is and what it looks like, from one picture to the next.
/// At home it rests beside the pointer, or at a fixed place. For a step it leaves as the traveller, and comes back after.
final class Motion {
    var state = "listening", level: CGFloat = 0, fixed = true, home = CGPoint.zero, want: CGPoint?, frozen = false, armed = false, light: CGPoint?, ticked = -9.0
    private(set) var away = false, at = CGPoint.zero, lean: CGFloat = 0, shown: CGFloat = 0
    private(set) var r: CGFloat = 6.2
    private var chasing = false, over: Double?, tint_ = shade("listening"), way: CGFloat = 0, sharp: CGFloat = 0
    private var path: (from: CGPoint, to: CGPoint, begin: Double, long: Double, bend: CGFloat)?, leave = 0.0, trail: [CGPoint] = [], calm = 0.0, last = 0.0

    func set(_ new: String, _ now: Double) {
        if new != state { calm = now }
        state = new
        if resting.contains(new) {
            light = nil
            leave = now + (now - ticked < 0.2 ? 0.75 : 0.4)
        }
    }

    /// The pointer is here, and want is where the drop would rest beside it. It stays while the pointer is near, and takes clicks once the pointer rests on it.
    func point(_ p: CGPoint, _ want: CGPoint, _ now: Double) {
        self.want = want
        let d = far(p, home)
        if d > 64, !frozen { chasing = true }
        if d > (armed ? 18 : 14) { (over, armed) = (nil, false) } else if over == nil, !chasing { over = now }
    }

    /// Travel to the target. The way bends up a little.
    func go(_ to: CGPoint, _ ms: Double, _ now: Double) {
        let from = away ? at : home
        (away, at, trail) = (true, from, [])
        path = (from, to, now, max(ms, 1) / 1000, min(24, far(from, to) * 0.06))
    }

    func stay() { (away, path, trail) = (false, nil, []) }

    /// One picture further. True while something still moves.
    func step(_ now: Double) -> Bool {
        let dt = CGFloat(min(0.1, max(0, now - last)))
        last = now
        func toward(_ a: CGFloat, _ b: CGFloat, _ speed: CGFloat) -> CGFloat { a + (b - a) * (still ? 1 : 1 - exp(-dt * speed)) }
        func toward(_ a: CGPoint, _ b: CGPoint, _ speed: CGFloat) -> CGPoint { CGPoint(x: toward(a.x, b.x, speed), y: toward(a.y, b.y, speed)) }
        func leaves() { trail = still ? [] : Array(([at] + trail).prefix(6)) }
        shown += (level - shown) * 0.22
        let ticking = now - ticked < 0.76
        if !fixed, let want, chasing, !frozen {
            home = toward(home, want, 13)
            if far(home, want) < 0.4 { (home, chasing) = (want, false) }
        }
        if let over, !armed, now - over > 0.25 { armed = true }
        var back = false
        if let p = path {
            let k = still ? 1 : CGFloat(min(1, (now - p.begin) / p.long)), eased = 1 - pow(1 - k, 3)
            leaves()
            at = CGPoint(x: p.from.x + (p.to.x - p.from.x) * eased, y: p.from.y + (p.to.y - p.from.y) * eased - sin(.pi * eased) * p.bend)
            if k >= 1 { path = nil }
        } else if away, resting.contains(state), now > leave, !ticking {
            back = true
            leaves()
            at = toward(at, home, 6)
            if far(at, home) < 1.5 { stay() }
        } else if !trail.isEmpty { trail.removeLast() }
        let thinks = state == "thinking", here = away ? at : home
        sharp = toward(sharp, !away || ticking || back || thinks ? 0 : 1, 18)
        lean = toward(lean, thinks && light != nil ? min(1, far(here, light!) / 60) : 0, 9)
        if thinks, let light { way = atan2(light.y - here.y, light.x - here.x) }
        let quiet = resting.contains(state) && level < 0.05 && now - calm > 8
        if level >= 0.05 { calm = now }
        let size: CGFloat = fixed && !away ? 11 : armed || ticking ? 10 : quiet ? 4 : resting.contains(state) ? 6.2 : 8
        r = toward(r, size, 12)
        let aim = shade(ticking ? "done" : state)
        tint_ = zip(tint_, aim).map { zip($0, $1).map { toward($0, $1, 12) } }
        return !resting.contains(state) || away || chasing && !fixed || ticking || !trail.isEmpty || over != nil && !armed || abs(level - shown) >= 0.02 || abs(r - size) > 0.1
            || abs(sharp) > 0.02 || abs(lean) > 0.02 || zip(tint_, aim).contains { zip($0, $1).contains { abs($0 - $1) > 0.01 } }
    }

    /// The one at a fixed place stays there while the other one is away.
    func look(_ now: Double, away gone: Bool, left: CGFloat?) -> Look {
        let one = gone == away, k = now - ticked, s = CGFloat(now.truncatingRemainder(dividingBy: 1000))
        return Look(r: (one ? r : 11) + (still || gone && sharp > 0.5 ? 0 : sin(s * 1.7) * 0.35), tint: tint_, level: shown * (gone ? 1 - sharp : 1), sharp: gone ? sharp : 0, lean: one ? lean : 0, way: way,
                    t: still ? 0 : s, trail: gone ? short() : [], turn: state == "watching" && !gone ? (still ? -.pi / 2 : s * 1.4) : nil, slash: state == "muted" && !gone,
                    tick: one ? CGFloat(max(0, min(1, k / 0.16, (0.76 - k) / 0.2))) : 0, left: left)
    }

    /// The trail from here, no longer than the picture has room for.
    private func short() -> [CGPoint] {
        var out: [CGPoint] = []
        for p in trail {
            let d = CGPoint(x: p.x - at.x, y: p.y - at.y), long = hypot(d.x, d.y)
            if long > 84 { out.append(CGPoint(x: d.x * 84 / long, y: d.y * 84 / long)); break }
            out.append(d)
        }
        return out
    }
}
