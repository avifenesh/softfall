import AppKit

let ORB: CGFloat = 52  // what a click reaches at a fixed place
private let FIELD: CGFloat = 128, TRAVEL: CGFloat = 200  // the pictures of the orb and of the cursor, with room for light and trail

/// A window that floats over everything, in every space, and never takes the focus.
class Floating: NSPanel {
    static var rehearsal = false  // tests only: nothing appears on the screen
    var keys = false
    private var up = false
    override var canBecomeKey: Bool { keys }
    override var isVisible: Bool { Self.rehearsal ? up : super.isVisible }
    override func orderFrontRegardless() { up = true; if !Self.rehearsal { super.orderFrontRegardless() } }
    override func orderOut(_ sender: Any?) { up = false; super.orderOut(sender) }

    init(_ size: CGSize, _ view: NSView, clicks: Bool) {
        super.init(contentRect: CGRect(origin: .zero, size: size), styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        level = .screenSaver
        ignoresMouseEvents = !clicks
        hidesOnDeactivate = false
        isReleasedWhenClosed = false
        animationBehavior = .none
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        contentView = view
    }
}

/// One drop in the middle of a small window.
final class DropView: NSView {
    var look: Look? { didSet { if look != nil || oldValue != nil { needsDisplay = true } } }
    override var isFlipped: Bool { true }
    override func draw(_: CGRect) {
        guard let look, let cg = NSGraphicsContext.current?.cgContext else { return }
        paint(cg, CGPoint(x: bounds.midX, y: bounds.midY), look)
    }
}

/// What takes the clicks. Beside the pointer it is there only once the pointer rests on the drop.
final class HitView: NSView {
    var clicked: () -> Void = {}, menu_: () -> Void = {}
    override func viewDidMoveToWindow() {
        setAccessibilityElement(true)
        setAccessibilityRole(.button)
        setAccessibilityLabel("Softfall")
    }
    override func acceptsFirstMouse(for _: NSEvent?) -> Bool { true }
    override func mouseDown(with _: NSEvent) { clicked() }
    override func rightMouseDown(with _: NSEvent) { menu_() }
    override func accessibilityPerformPress() -> Bool { clicked(); return true }
    override func draw(_: CGRect) { NSColor(white: 0, alpha: 0.004).setFill(); bounds.fill() }
}

/// Over one screen, under the drop: light around the window in hand, a preview of what comes, and the time that runs out around a control. Clicks go through it.
final class SheetView: NSView {
    private(set) var screen = CGRect.zero  // in the coordinates of events
    private let glow = CALayer(), pane = CALayer(), sweep = CAGradientLayer(), box = CALayer(), track = CAShapeLayer(), ring = CAShapeLayer(), wave = CAShapeLayer()
    private var plan: [CALayer] = [], lit = false
    private let blue = shade("listening")[0], amber = shade("hold")[0]

    override init(frame: CGRect) {
        super.init(frame: frame)
        wantsLayer = true
        glow.borderWidth = 2
        glow.cornerRadius = 12
        glow.shadowOffset = .zero
        glow.shadowRadius = 8
        glow.shadowOpacity = 0.75
        pane.masksToBounds = true
        pane.cornerRadius = 12
        sweep.colors = [rgb(blue, 0), rgb(blue, 0.26)]
        (sweep.startPoint, sweep.endPoint) = (CGPoint(x: 0.5, y: 1), CGPoint(x: 0.5, y: 0))
        pane.addSublayer(sweep)
        box.borderColor = rgb([0.18, 0.58, 0.90], 0.95)
        box.backgroundColor = rgb(blue, 0.10)
        box.borderWidth = 2
        box.cornerRadius = 9
        for (shape, width, color) in [(track, 3.5, rgb(amber, 0.35)), (ring, 3.5, rgb([0.94, 0.59, 0.12])), (wave, 2.5, rgb([0.18, 0.58, 0.90]))] {
            shape.fillColor = nil
            shape.lineWidth = width
            shape.strokeColor = color
            shape.lineCap = .round
        }
        for l in [glow, pane, box, track, ring, wave] { l.opacity = 0; layer!.addSublayer(l) }
    }
    required init?(coder _: NSCoder) { nil }

    private func now(_ work: () -> Void) { CATransaction.begin(); CATransaction.setDisableActions(true); work(); CATransaction.commit() }
    private func slow(_ seconds: Double, _ work: () -> Void) { CATransaction.begin(); CATransaction.setAnimationDuration(seconds); work(); CATransaction.commit() }
    /// From the coordinates of events to this screen, where y points up.
    private func here(_ r: CGRect) -> CGRect { CGRect(x: r.minX - screen.minX, y: screen.maxY - r.maxY, width: r.width, height: r.height) }

    func over(_ screen: CGRect, _ scale: CGFloat) {
        guard screen != self.screen else { return }
        clear()
        self.screen = screen
        for l in [glow, pane, sweep, box, track, ring, wave] { l.contentsScale = scale }
    }

    func clear() {
        now { for l in [glow, pane, box, track, ring, wave] { l.removeAllAnimations(); l.opacity = 0 } }
        lit = false
        ahead([])
    }

    /// A window that fills the screen shows the light inside its edge.
    func shine(_ r: CGRect?, read: Bool = false) {
        guard let r else { if lit { slow(0.5) { glow.opacity = 0 } }; lit = false; return }
        let at = here(r.insetBy(dx: -2, dy: -2).intersection(screen))
        guard at.width >= 40, at.height >= 40 else { return }
        now {
            glow.frame = at
            pane.frame = at
            glow.shadowPath = CGPath(roundedRect: CGRect(origin: .zero, size: at.size), cornerWidth: 12, cornerHeight: 12, transform: nil).copy(strokingWithWidth: 5, lineCap: .round, lineJoin: .round, miterLimit: 1)
        }
        slow(0.28) { glow.opacity = 1 }
        lit = true
        guard read, !still else { return }
        // Light passes over the window once while it is read.
        let tall = min(70, at.height * 0.4), pass = CABasicAnimation(keyPath: "position.y"), fade = CAKeyframeAnimation(keyPath: "opacity")
        now { sweep.frame = CGRect(x: 0, y: at.height, width: at.width, height: tall) }
        (pass.fromValue, pass.toValue) = (at.height + tall / 2, -tall / 2)
        pass.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
        (fade.values, fade.keyTimes) = ([0, 1, 1, 0], [0, 0.1, 0.9, 1])
        (pass.duration, fade.duration) = (1, 1)
        sweep.add(pass, forKey: "pass")
        pane.add(fade, forKey: "fade")
    }

    func asks(_ yes: Bool) {
        slow(0.2) { glow.borderColor = rgb(yes ? amber : blue, 0.75); glow.shadowColor = rgb(yes ? amber : blue) }
        if !yes { now { for l in [track, ring] { l.removeAllAnimations(); l.opacity = 0 } } }
    }

    /// Time runs out around the control.
    func count(_ r: CGRect, _ seconds: Double) {
        let at = here(r).insetBy(dx: -5, dy: -5), c = min(18, at.width / 2, at.height / 2), path = CGPath(roundedRect: at, cornerWidth: c, cornerHeight: c, transform: nil)
        let run = CABasicAnimation(keyPath: "strokeEnd")
        (run.fromValue, run.toValue, run.duration) = (1, 0, seconds)
        now {
            for l in [track, ring] { l.path = path; l.opacity = 1 }
            ring.strokeEnd = 0
            ring.add(run, forKey: "run")
        }
    }

    /// Smoothly extend an active countdown ring when the user gets grace time to finish answering.
    func extendCount(_ seconds: Double, fraction: CGFloat) {
        guard let path = ring.path else { return }
        let dur = max(0.05, seconds)
        let clamped = min(1, max(0.05, fraction))
        let from = ring.presentation()?.strokeEnd ?? 0
        now {
            ring.removeAnimation(forKey: "run")
            for l in [track, ring] { l.path = path; l.opacity = 1 }
            ring.strokeEnd = 0
            if still {
                let run = CABasicAnimation(keyPath: "strokeEnd")
                (run.fromValue, run.toValue, run.duration) = (clamped, 0, dur)
                ring.add(run, forKey: "run")
            } else {
                let rise = min(0.18, dur * 0.15)
                let anim = CAKeyframeAnimation(keyPath: "strokeEnd")
                anim.values = [from, clamped, 0]
                anim.keyTimes = [0, NSNumber(value: rise / dur), 1]
                anim.duration = dur
                anim.timingFunctions = [CAMediaTimingFunction(name: .easeOut), CAMediaTimingFunction(name: .linear)]
                ring.add(anim, forKey: "run")
            }
        }
    }

    /// The target lights up before the cursor is there. After a click a wave leaves from it.
    func aim(_ r: CGRect?, _ ms: Double) {
        guard let r else { return }
        let flash = CAKeyframeAnimation(keyPath: "opacity"), long = ms / 1000 + 0.61
        (flash.values, flash.duration, flash.keyTimes) = ([0, 1, 1, 0], long, [0, NSNumber(value: 0.09 / long), NSNumber(value: (ms / 1000 + 0.35) / long), 1])
        now { box.frame = here(r).insetBy(dx: -4, dy: -4); box.add(flash, forKey: "flash") }
    }
    func tap(_ p: CGPoint, _ ms: Double) {
        if still { return }
        let at = here(CGRect(origin: p, size: .zero)).origin, grow = CABasicAnimation(keyPath: "path"), fade = CABasicAnimation(keyPath: "opacity"), both = CAAnimationGroup()
        let ring = { (r: CGFloat) in CGPath(ellipseIn: CGRect(x: at.x - r, y: at.y - r, width: 2 * r, height: 2 * r), transform: nil) }
        (grow.fromValue, grow.toValue, fade.fromValue, fade.toValue) = (ring(6), ring(30), 1, 0)
        (both.animations, both.duration, both.beginTime) = ([grow, fade], 0.45, CACurrentMediaTime() + ms / 1000)
        both.timingFunction = CAMediaTimingFunction(controlPoints: 0.215, 0.61, 0.355, 1)
        wave.add(both, forKey: "wave")
    }

    /// What comes next, faintly: words in the field they will fill, and a number on each place.
    func ahead(_ items: [(at: CGRect, n: Int?, text: String?)]) {
        plan.forEach { $0.removeFromSuperlayer() }
        plan = []
        func words(_ s: String, _ size: CGFloat, _ weight: NSFont.Weight, _ color: CGColor, _ frame: CGRect) -> CATextLayer {
            let l = CATextLayer()
            (l.string, l.font, l.fontSize, l.foregroundColor) = (s, NSFont.systemFont(ofSize: size, weight: weight), size, color)
            (l.truncationMode, l.frame, l.contentsScale) = (.end, here(frame), glow.contentsScale)
            return l
        }
        now {
            for i in items {
                if let text = i.text { plan.append(words(text, 13, .regular, rgb([0.12, 0.44, 0.84], 0.66), CGRect(x: i.at.minX + 11, y: i.at.minY + (min(i.at.height, 40) - 17) / 2, width: max(10, i.at.width - 22), height: 17))) }
                if let n = i.n {
                    let disc = CALayer(), number = words("\(n)", 11, .semibold, .white, .zero)
                    disc.frame = here(CGRect(x: i.at.minX - 8, y: i.at.minY - 10, width: 18, height: 18))
                    (disc.backgroundColor, disc.borderColor, disc.borderWidth, disc.cornerRadius) = (rgb([0.12, 0.50, 0.84]), .white, 1.5, 9)
                    (number.frame, number.alignmentMode) = (CGRect(x: 0, y: 2, width: 18, height: 14), .center)
                    disc.addSublayer(number)
                    plan.append(disc)
                }
            }
            plan.forEach(layer!.addSublayer)
        }
    }
}

/// One thing Softfall drew, in the coordinates of events.
struct Mark {
    let key: String, shape: String, text: String, at: CGRect?, to: CGPoint, born: Double
    init(_ m: [String: Any], _ key: String, _ born: Double) {
        let n = { (k: String) in CGFloat((m[k] as? NSNumber)?.doubleValue ?? 0) }
        (self.key, self.born) = (key, born)
        shape = m["shape"] as? String ?? "circle"
        text = m["text"] as? String ?? ""
        at = m["x"] == nil ? nil : CGRect(x: n("x"), y: n("y"), width: n("w"), height: n("h"))
        to = CGPoint(x: n("x2"), y: n("y2"))
    }
}

/// Rings, boxes, arrows and notes over one screen. Clicks go through it.
final class MarksView: NSView {
    var marks: [Mark] = [], origin = CGPoint.zero, first = false
    private var link: CADisplayLink?
    override var isFlipped: Bool { true }

    func show(_ new: [Mark]) {
        marks = new
        needsDisplay = true
        link?.invalidate()
        link = displayLink(target: self, selector: #selector(frame_))
        link?.add(to: .main, forMode: .common)
    }
    @objc private func frame_() {
        needsDisplay = true
        if marks.allSatisfy({ CACurrentMediaTime() - $0.born > 0.5 }) { link?.invalidate(); link = nil }
    }

    /// Nudge a candidate pill vertically away from already-placed pills so stacked Guide Mode notes stay legible.
    private func placePill(_ candidate: CGRect, in screen: CGRect, placed: [CGRect]) -> CGRect {
        let gap: CGFloat = 6
        var r = candidate
        r.origin.x = max(screen.minX + 8, min(r.minX, screen.maxX - r.width - 8))
        r.origin.y = max(screen.minY + 8, min(r.minY, screen.maxY - r.height - 8))
        let initialY = r.origin.y
        func hits(_ rect: CGRect) -> [CGRect] {
            placed.filter { rect.minX < $0.maxX + gap && rect.maxX + gap > $0.minX && rect.minY < $0.maxY + gap && rect.maxY + gap > $0.minY }
        }
        var collided = hits(r)
        var tries = 0
        while !collided.isEmpty, tries < 12 {
            let nextY = (collided.map(\.maxY).max() ?? r.maxY) + gap
            if nextY + r.height > screen.maxY - 8 { break }
            r.origin.y = nextY
            collided = hits(r)
            tries += 1
        }
        if !collided.isEmpty {
            r.origin.y = initialY
            collided = hits(r)
            tries = 0
            while !collided.isEmpty, tries < 12 {
                let nextY = (collided.map(\.minY).min() ?? r.minY) - r.height - gap
                if nextY < screen.minY + 8 { break }
                r.origin.y = nextY
                collided = hits(r)
                tries += 1
            }
        }
        r.origin.y = max(screen.minY + 8, min(r.minY, screen.maxY - r.height - 8))
        return r
    }

    override func draw(_: CGRect) {
        guard let cg = NSGraphicsContext.current?.cgContext else { return }
        cg.translateBy(x: -origin.x, y: -origin.y)
        cg.setLineCap(.round)
        cg.setLineJoin(.round)
        let screen = CGRect(origin: origin, size: bounds.size)
        var edge = screen.minY + 96
        var placed: [CGRect] = []
        for m in marks {
            let k = still ? 1 : 1 - pow(1 - min(1, max(0, CGFloat(CACurrentMediaTime() - m.born) / 0.38)), 3)
            let r = m.at ?? .zero, path = CGMutablePath()
            switch m.shape {
            case "circle":
                let w = max(16, r.width * 0.6 + 6), h = max(16, r.height * 0.6 + 6)
                path.addArc(center: .zero, radius: 1, startAngle: -.pi / 2, endAngle: -.pi / 2 + 2 * .pi * k, clockwise: false, transform: CGAffineTransform(a: w, b: 0, c: 0, d: h, tx: r.midX, ty: r.midY))
            case "box": path.addRoundedRect(in: r.insetBy(dx: -6, dy: -6), cornerWidth: 9, cornerHeight: 9)
            case "arrow":
                let end = CGPoint(x: r.minX + (m.to.x - r.minX) * k, y: r.minY + (m.to.y - r.minY) * k), turn = atan2(m.to.y - r.minY, m.to.x - r.minX)
                path.move(to: r.origin)
                path.addLine(to: end)
                for side in [2.6, -2.6] {
                    path.move(to: end)
                    path.addLine(to: CGPoint(x: end.x + 15 * cos(turn + side), y: end.y + 15 * sin(turn + side)))
                }
            default: break
            }
            for (width, color) in [(7.0, CGColor(red: 0.04, green: 0.05, blue: 0.08, alpha: 0.38 * k)), (3.2, CGColor(red: 0.56, green: 0.85, blue: 1, alpha: 0.96 * k))] where !path.isEmpty {
                cg.addPath(path)
                cg.setLineWidth(width)
                cg.setStrokeColor(color)
                cg.strokePath()
            }
            if m.text.isEmpty || m.at == nil && !first { continue }
            // A mark on another screen keeps its words there. If anchor lies outside all screens, fall back to primary.
            if let at = m.at {
                let anchor = m.shape == "note" || m.shape == "arrow" ? at.origin : CGPoint(x: at.midX, y: at.midY)
                if !screen.contains(anchor) {
                    let topY = NSScreen.screens.first?.frame.maxY ?? 0
                    let onAnyScreen = NSScreen.screens.contains {
                        CGRect(x: $0.frame.minX, y: topY - $0.frame.maxY, width: $0.frame.width, height: $0.frame.height).contains(anchor)
                    }
                    if onAnyScreen || !first { continue }
                }
            }
            let words = NSAttributedString(string: m.text, attributes: [.font: NSFont.systemFont(ofSize: 14, weight: .medium), .foregroundColor: NSColor(red: 0.957, green: 0.96, blue: 0.973, alpha: k)])
            let size = words.boundingRect(with: CGSize(width: 300, height: 600), options: [.usesLineFragmentOrigin]).size
            var pill = CGRect(x: 0, y: 0, width: ceil(size.width) + 24, height: ceil(size.height) + 14)
            if m.at == nil {
                pill.origin = CGPoint(x: screen.maxX - pill.width - 24, y: edge)
                pill = placePill(pill, in: screen, placed: placed)
                edge = max(edge, pill.maxY + 8)
            } else {
                switch m.shape {
                case "note": pill.origin = r.origin
                case "arrow": pill.origin = CGPoint(x: r.minX - pill.width / 2, y: m.to.y < r.minY ? r.minY + 8 : r.minY - pill.height - 8)
                default: pill.origin = CGPoint(x: r.midX - pill.width / 2, y: r.maxY + r.height * 0.1 + 16)
                }
                if pill.maxY > screen.maxY - 8 { pill.origin.y = r.minY - pill.height - 16 }
                pill = placePill(pill, in: screen, placed: placed)
            }
            placed.append(pill)
            let c = min(13, pill.height / 2)
            cg.addPath(CGPath(roundedRect: pill, cornerWidth: c, cornerHeight: c, transform: nil))
            cg.setFillColor(CGColor(red: 0.07, green: 0.075, blue: 0.094, alpha: 0.96 * k))
            cg.fillPath()
            words.draw(with: CGRect(x: pill.minX + 12, y: pill.minY + 7, width: ceil(size.width), height: ceil(size.height)), options: [.usesLineFragmentOrigin])
        }
        if first, !marks.isEmpty {
            let earliest = marks.map(\.born).min() ?? 0
            let k = still ? 1 : 1 - pow(1 - min(1, max(0, CGFloat(CACurrentMediaTime() - earliest) / 0.38)), 3)
            let hint = NSAttributedString(string: "Clear marks · say “clear”", attributes: [.font: NSFont.systemFont(ofSize: 12, weight: .medium), .foregroundColor: NSColor(red: 0.90, green: 0.92, blue: 0.96, alpha: 0.80 * k)])
            let size = hint.boundingRect(with: CGSize(width: 280, height: 60), options: [.usesLineFragmentOrigin]).size
            let raw = CGRect(x: screen.maxX - ceil(size.width) - 44, y: screen.maxY - ceil(size.height) - 34, width: ceil(size.width) + 20, height: ceil(size.height) + 10)
            let pill = placePill(raw, in: screen, placed: placed)
            let c = min(11, pill.height / 2), path = CGPath(roundedRect: pill, cornerWidth: c, cornerHeight: c, transform: nil)
            cg.addPath(path)
            cg.setFillColor(CGColor(red: 0.07, green: 0.075, blue: 0.094, alpha: 0.72 * k))
            cg.fillPath()
            cg.addPath(path)
            cg.setLineWidth(1)
            cg.setStrokeColor(CGColor(red: 0.56, green: 0.85, blue: 1, alpha: 0.22 * k))
            cg.strokePath()
            hint.draw(with: CGRect(x: pill.minX + 10, y: pill.minY + 5, width: ceil(size.width), height: ceil(size.height)), options: [.usesLineFragmentOrigin])
        }
    }
}

/// The dark rounded box that holds the caption and the text field.
private final class Pill: NSView {
    init(_ alpha: CGFloat, _ radius: CGFloat) {
        super.init(frame: .zero)
        wantsLayer = true
        layer!.backgroundColor = CGColor(red: 0.07, green: 0.075, blue: 0.094, alpha: alpha)
        layer!.cornerRadius = radius
        layer!.cornerCurve = .continuous
    }
    required init?(coder _: NSCoder) { nil }
}

/// What the last picture showed. With Reduce Motion a change is over in one step, so only this tells that there is something new to draw.
private struct Pose: Equatable { var state: String, home: CGPoint, at: CGPoint, away: Bool, clicks: Bool, r: CGFloat, ticking: Bool }

/// Everything you see: the drop, the words beside it, the text field, and the light over the window it works in.
final class Stage: NSObject, NSTextFieldDelegate {
    let drop = Motion(), hit = HitView(frame: CGRect(x: 0, y: 0, width: ORB, height: ORB))
    var state: String { drop.state }
    var asked: (String) -> Void = { _ in }, pointer: () -> CGPoint = { NSEvent.mouseLocation }
    var windows: [Floating] { [sheet, orb, traveller, caption, button] }
    private(set) var marks: [Mark] = []
    let home = DropView(frame: CGRect(x: 0, y: 0, width: FIELD, height: FIELD))
    private let gone = DropView(frame: CGRect(x: 0, y: 0, width: TRAVEL, height: TRAVEL)), over = SheetView(frame: .zero)
    private let orb: Floating, traveller: Floating, button: Floating, sheet: Floating, caption: Floating, words = NSTextField(wrappingLabelWithString: "")
    private var entry: Floating?, field: NSTextField?, low = false, menu = false, hush: DispatchWorkItem?, link: CADisplayLink?, pictured = 0.0, pose: Pose?, seen = CGPoint(x: -1, y: -1)
    private var goal: CGRect?, holdEnd = 0.0, holdTime = 1.0, holdFrom: CGFloat = 0, holdExtendAt = 0.0  // the control in hand, and the countdown
    private var nod: (begin: Double, way: CGFloat)?  // scroll-nod vertical lean
    private var drawn: [[String: Any]] = [], sheets: [Floating] = [], spot = "pointer"

    /// A screen that comes or goes moves the edges the orb and the drawings hang on.
    func screens() { place(); draw(drawn) }

    override init() {
        orb = Floating(CGSize(width: FIELD, height: FIELD), home, clicks: false)
        traveller = Floating(CGSize(width: TRAVEL, height: TRAVEL), gone, clicks: false)
        button = Floating(CGSize(width: ORB, height: ORB), hit, clicks: true)
        sheet = Floating(CGSize(width: 100, height: 100), over, clicks: false)
        let pill = Pill(0.86, 14)
        words.isSelectable = false
        pill.addSubview(words)
        caption = Floating(CGSize(width: 100, height: 40), pill, clicks: false)
        caption.alphaValue = 0
        super.init()
        for (i, w) in [orb, traveller, caption, button].enumerated() { w.level = NSWindow.Level(rawValue: NSWindow.Level.screenSaver.rawValue + 1 + i) }
        over.asks(false)
    }

    func open() {
        drop.set("listening", CACurrentMediaTime())
        orb.alphaValue = 0
        orb.orderFrontRegardless()
        NSAnimationContext.runAnimationGroup { $0.duration = 0.22; orb.animator().alphaValue = 1 }
        link = home.displayLink(target: self, selector: #selector(frame_))
        link?.add(to: .main, forMode: .common)
    }

    func close() {
        link?.invalidate()
        link = nil
        dismiss()
        draw([])
        say("", 0)
        over.clear()
        drop.stay()
        goal = nil
        nod = nil
        holdExtendAt = 0
        for w in [sheet, traveller, button] { w.orderOut(nil) }
        NSAnimationContext.runAnimationGroup({ $0.duration = 0.16; orb.animator().alphaValue = 0 }, completionHandler: { if self.link == nil { self.orb.orderOut(nil) } })
    }

    /// Between the coordinates of events, whose origin is the top left corner of the first screen, and those of windows.
    private func turned(_ r: CGRect) -> CGRect { CGRect(x: r.minX, y: (NSScreen.screens.first?.frame.maxY ?? 0) - r.maxY, width: r.width, height: r.height) }
    private func screen(_ p: CGPoint) -> NSScreen? { NSScreen.screens.first { turned($0.frame).contains(p) } ?? NSScreen.screens.first }
    private func center(_ w: NSWindow, _ p: CGPoint) {
        let s = w.frame.size
        w.setFrameOrigin(turned(CGRect(x: p.x - s.width / 2, y: p.y - s.height / 2, width: s.width, height: s.height)).origin)
    }

    /// Beside the pointer, or at a fixed place.
    func place(_ spot: String? = nil) {
        let spot = spot ?? self.spot
        self.spot = spot
        guard let main = NSScreen.screens.first else { return }
        let area = turned(main.visibleFrame), part = spot.split(separator: "-")
        drop.fixed = spot != "pointer"
        drop.armed = drop.fixed
        low = part.first == "bottom"
        seen = CGPoint(x: -1, y: -1)
        if drop.fixed {
            drop.home = CGPoint(x: part.last == "left" ? area.minX + 24 + ORB / 2 : part.last == "right" ? area.maxX - ORB / 2 - 24 : area.midX, y: low ? area.maxY - 36 : area.minY + 32)
        } else {
            follow(CACurrentMediaTime())
            drop.home = drop.want ?? drop.home
        }
        button.setContentSize(drop.fixed ? CGSize(width: ORB, height: ORB) : CGSize(width: 34, height: 34))
        pictured = 0
    }

    /// The drop rests below the pointer, on the side with room.
    private func follow(_ now: Double) {
        let p = turned(CGRect(origin: pointer(), size: .zero)).origin
        guard p != seen, let area = screen(p).map({ turned($0.frame) }) else { return }
        seen = p
        drop.point(p, CGPoint(x: p.x + (p.x + 44 > area.maxX ? -25 : 25), y: p.y + (p.y + 46 > area.maxY ? -25 : 27)), now)
    }

    private func holdLeft(_ now: Double) -> CGFloat? {
        guard drop.state == "hold" else { return nil }
        let target = CGFloat(min(1, max(0, (holdEnd - now) / holdTime)))
        if !still, holdExtendAt > 0, now - holdExtendAt < 0.18 {
            let k = CGFloat(1 - pow(1 - (now - holdExtendAt) / 0.18, 3))
            return holdFrom + (target - holdFrom) * k
        }
        return target
    }

    @objc func frame_() {
        guard link != nil else { return }
        let now = CACurrentMediaTime(), was = drop.away ? drop.at : drop.home, leaned = drop.lean
        drop.frozen = menu || entry != nil
        if !drop.fixed { follow(now) }
        let moves = drop.step(now), here = drop.away ? drop.at : drop.home
        var down: CGFloat = 0
        if drop.away, let n = nod {
            let k = (now - n.begin) / 0.41
            if k < 1 {
                down = 22 * n.way * sin(.pi * CGFloat(max(0, k)))
            } else {
                nod = nil
            }
        } else if !drop.away {
            nod = nil
        }
        // At rest the drop only breathes, which needs few pictures, and none when it is muted.
        let clicks = menu || drop.armed && (drop.fixed || !drop.away)  // the menu hangs on the button
        let new = Pose(state: drop.state, home: drop.home, at: drop.at, away: drop.away, clicks: clicks, r: drop.r, ticking: now - drop.ticked < 0.76)
        if !moves, nod == nil, new == pose, pictured > 0, still || drop.state == "muted" || now - pictured < 0.066 { return }
        (pictured, pose) = (now, new)
        let left = goal == nil ? holdLeft(now) : nil
        center(orb, drop.home)
        home.look = drop.fixed || !drop.away ? drop.look(now, away: false, left: left) : nil
        if drop.away {
            center(traveller, CGPoint(x: drop.at.x, y: drop.at.y + down))
            gone.look = drop.look(now, away: true, left: left)
            if !traveller.isVisible { traveller.orderFrontRegardless() }
        } else if traveller.isVisible {
            traveller.orderOut(nil)
            goal = nil
            nod = nil
        }
        if clicks { center(button, drop.home) }
        if clicks != button.isVisible { clicks ? button.orderFrontRegardless() : button.orderOut(nil) }
        if goal == nil, caption.isVisible, here != was || leaned != drop.lean { settle() }
    }

    /// While the menu is open the drop stays where it is.
    func freeze(_ on: Bool) { menu = on }

    func draw(_ items: [[String: Any]]) {
        drawn = items
        let old = Dictionary(marks.map { ($0.key, $0.born) }, uniquingKeysWith: { a, _ in a })
        marks = items.map { let key = String(data: (try? JSONSerialization.data(withJSONObject: $0, options: .sortedKeys)) ?? Data(), encoding: .utf8)!; return Mark($0, key, old[key] ?? CACurrentMediaTime()) }
        let screens = marks.isEmpty ? [] : NSScreen.screens
        if sheets.map(\.frame) != screens.map(\.frame) {
            sheets.forEach { $0.orderOut(nil) }
            sheets = screens.enumerated().map { i, screen in
                let view = MarksView(frame: CGRect(origin: .zero, size: screen.frame.size)), sheet = Floating(screen.frame.size, view, clicks: false)
                view.origin = CGPoint(x: screen.frame.minX, y: screens[0].frame.maxY - screen.frame.maxY)
                view.first = i == 0
                sheet.setFrame(screen.frame, display: false)
                sheet.orderFrontRegardless()
                return sheet
            }
        }
        for sheet in sheets { (sheet.contentView as? MarksView)?.show(marks) }
    }

    /// Under the control in hand, else next to the drop, and inside the screen.
    private func beside(_ size: CGSize, _ goal: CGRect? = nil) -> CGRect {
        let p = drop.away ? drop.at : drop.home, area = screen(p).map { turned($0.visibleFrame) } ?? .zero
        var at = CGPoint(x: p.x + 22 + 16 * drop.lean, y: p.y - 17 + (drop.away ? 14 : 0))
        if let goal {
            at = CGPoint(x: goal.midX - size.width / 2, y: goal.maxY + 12)
            if at.y + size.height > area.maxY - 8 { at.y = goal.minY - size.height - 12 }
        } else if drop.fixed, !drop.away {
            at = CGPoint(x: p.x - size.width / 2, y: low ? p.y - ORB / 2 - size.height - 4 : p.y + ORB / 2 + 4)
        } else if at.x + size.width > area.maxX - 8 {
            at.x = p.x - 22 - size.width - (drop.away ? 0 : 26)
        }
        at.x = max(area.minX + 8, min(at.x, area.maxX - size.width - 8))
        at.y = max(area.minY + 8, min(at.y, area.maxY - size.height - 8))
        return turned(CGRect(origin: CGPoint(x: at.x.rounded(), y: at.y.rounded()), size: size))
    }
    private func settle() { caption.setFrameOrigin(beside(caption.frame.size, goal).origin) }

    /// maybe: words that may still change, shown faintly.
    func say(_ text: String, _ ms: Double, maybe: String = "") {
        hush?.cancel()
        let fade = DispatchWorkItem { [caption] in
            NSAnimationContext.runAnimationGroup({ $0.duration = 0.3; caption.animator().alphaValue = 0 }, completionHandler: { if caption.alphaValue == 0 { caption.orderOut(nil) } })
        }
        hush = fade
        guard !text.isEmpty || !maybe.isEmpty else { fade.perform(); return }
        let all = NSMutableAttributedString()
        for (part, alpha) in [(text, 1.0), ((text.isEmpty || maybe.isEmpty ? "" : " ") + maybe, 0.5)] {
            all.append(NSAttributedString(string: part, attributes: [.font: NSFont.systemFont(ofSize: 14, weight: .medium), .foregroundColor: NSColor(red: 0.957, green: 0.96, blue: 0.973, alpha: alpha)]))
        }
        words.attributedStringValue = all
        let size = words.sizeThatFits(CGSize(width: 430, height: 400))
        words.frame = CGRect(x: 15, y: 9, width: ceil(size.width), height: ceil(size.height))
        caption.setFrame(beside(CGSize(width: ceil(size.width) + 30, height: ceil(size.height) + 18), goal), display: true)
        caption.orderFrontRegardless()
        NSAnimationContext.runAnimationGroup { $0.duration = 0.14; caption.animator().alphaValue = 1 }
        DispatchQueue.main.asyncAfter(deadline: .now() + ms / 1000 + 0.14, execute: fade)
    }

    func state(_ name: String) {
        drop.set(name, CACurrentMediaTime())
        over.asks(name == "hold")
        if resting.contains(name) { shine(nil); ahead([]) }
    }
    func tick() { drop.ticked = CACurrentMediaTime() }

    func hold(_ ms: Double, _ at: CGRect?) {
        (holdTime, holdEnd, holdFrom, holdExtendAt) = (max(0.001, ms / 1000), CACurrentMediaTime() + ms / 1000, 0, 0)
        goal = at
        if let at { cover(CGPoint(x: at.midX, y: at.midY)) }
        state("hold")
        if let goal { over.count(goal, ms / 1000) }
        if caption.isVisible { settle() }
    }

    func extendHold(_ ms: Double) {
        guard drop.state == "hold", ms > 0 else { return }
        let now = CACurrentMediaTime(), sec = max(0.001, ms / 1000)
        holdFrom = holdLeft(now) ?? 0
        holdExtendAt = now
        holdTime = max(holdTime, sec)
        holdEnd = now + sec
        if goal != nil { over.extendCount(sec, fraction: CGFloat(min(1, sec / holdTime))) }
        if caption.isVisible, !words.attributedStringValue.string.isEmpty {
            hush?.cancel()
            caption.orderFrontRegardless()
            NSAnimationContext.runAnimationGroup { $0.duration = 0.08; caption.animator().alphaValue = 1 }
            let fade = DispatchWorkItem { [caption] in
                NSAnimationContext.runAnimationGroup({ $0.duration = 0.3; caption.animator().alphaValue = 0 }, completionHandler: { if caption.alphaValue == 0 { caption.orderOut(nil) } })
            }
            hush = fade
            DispatchQueue.main.asyncAfter(deadline: .now() + sec, execute: fade)
        }
        pictured = 0
    }

    func lean(_ way: Double) {
        guard !still, way != 0 else { return }
        nod = (CACurrentMediaTime(), way > 0 ? 1 : -1)
        pictured = 0
    }

    /// The sheet lies over the screen with this place on it.
    private func cover(_ p: CGPoint) {
        guard let on = screen(p) else { return }
        if sheet.frame != on.frame { sheet.setFrame(on.frame, display: false) }
        over.over(turned(on.frame), on.backingScaleFactor)
        if !sheet.isVisible { sheet.orderFrontRegardless() }
    }

    func shine(_ r: CGRect?, read: Bool = false) {
        let r = resting.contains(drop.state) ? nil : r
        if let r { cover(CGPoint(x: r.midX, y: r.midY)); drop.light = CGPoint(x: r.midX, y: r.midY) } else { drop.light = nil }
        over.shine(r, read: read)
    }

    func ahead(_ items: [(at: CGRect, n: Int?, text: String?)]) {
        let items = resting.contains(drop.state) ? [] : items
        if let first = items.first { cover(CGPoint(x: first.at.midX, y: first.at.midY)) }
        over.ahead(items)
    }

    func glide(_ r: CGRect, _ ms: Double, tap: Bool) {
        let to = CGPoint(x: r.midX, y: r.midY), small = r.width >= 4 && r.height >= 4 && r.width * r.height <= 400_000
        cover(to)
        drop.go(to, still ? 0 : ms, CACurrentMediaTime())
        goal = small ? r : CGRect(x: to.x - 14, y: to.y - 14, width: 28, height: 28)
        over.aim(small ? r : nil, ms)
        if tap { over.tap(to, ms) }
        if caption.isVisible { settle() }
    }

    // ---- typing a request

    func ask() {
        if entry != nil { dismiss(); return }
        let pill = Pill(0.94, 18), f = NSTextField(string: "")
        f.placeholderAttributedString = NSAttributedString(string: "Tell Softfall what to do", attributes: [.foregroundColor: NSColor(white: 1, alpha: 0.45), .font: NSFont.systemFont(ofSize: 14)])
        f.font = .systemFont(ofSize: 14)
        f.textColor = .white
        f.isBordered = false
        f.drawsBackground = false
        f.focusRingType = .none
        f.appearance = NSAppearance(named: .darkAqua)
        f.frame = CGRect(x: 14, y: 9, width: 312, height: 19)
        f.delegate = self
        pill.addSubview(f)
        pill.layer!.borderWidth = 1
        pill.layer!.borderColor = CGColor(red: 0.56, green: 0.85, blue: 1, alpha: 0.55)
        let panel = Floating(CGSize(width: 340, height: 37), pill, clicks: true)
        panel.keys = true
        panel.level = caption.level
        panel.setFrame(beside(CGSize(width: 340, height: 37)), display: true)
        panel.makeKeyAndOrderFront(nil)
        panel.makeFirstResponder(f)
        (entry, field) = (panel, f)
    }

    func dismiss() { let e = entry; (entry, field) = (nil, nil); e?.orderOut(nil) }

    func control(_: NSControl, textView _: NSTextView, doCommandBy what: Selector) -> Bool {
        if what == #selector(NSResponder.insertNewline(_:)) {
            let text = field?.stringValue.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            dismiss()
            if !text.isEmpty { asked(text) }
            return true
        }
        if what == #selector(NSResponder.cancelOperation(_:)) { dismiss(); return true }
        return false
    }
    func controlTextDidEndEditing(_: Notification) { DispatchQueue.main.async { if self.entry?.isKeyWindow == false { self.dismiss() } } }
}
