import AppKit

let ORB: CGFloat = 52
private let tints: [String: (CGFloat, CGFloat, CGFloat)] = [
    "listening": (0.56, 0.85, 1.0), "hearing": (0.56, 0.85, 1.0), "thinking": (0.76, 0.70, 1.0),
    "acting": (0.62, 0.95, 0.80), "hold": (1.0, 0.78, 0.42), "paused": (0.72, 0.74, 0.80), "watching": (0.56, 0.85, 1.0), "muted": (0.52, 0.54, 0.60),
]
let resting: Set = ["listening", "watching", "muted"]
var still: Bool { NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }

func drawOrb(_ cg: CGContext, _ c: CGPoint, state: String, level: CGFloat, hold: CGFloat = 0, base: CGFloat = 11, dark: Bool = true) {
    let (r, g, b) = tints[state] ?? tints["listening"]!
    let s = CACurrentMediaTime(), breath = still ? 0 : CGFloat(sin(s * 1.7)) * 0.6, radius = base + breath + level * 7
    func disc(_ at: CGPoint, _ rad: CGFloat, _ color: CGColor) {
        cg.setFillColor(color)
        cg.fillEllipse(in: CGRect(x: at.x - rad, y: at.y - rad, width: rad * 2, height: rad * 2))
    }
    let halo = dark ? CGColor(red: r, green: g, blue: b, alpha: 1) : CGColor(red: 0.10, green: 0.52, blue: 0.76, alpha: 1)
    disc(c, radius + 9, halo.copy(alpha: 0.07)!)
    disc(c, radius + 5, halo.copy(alpha: 0.12)!)
    disc(c, radius + 1.5, CGColor(red: 0.07, green: 0.08, blue: 0.11, alpha: 0.92))
    disc(c, radius, CGColor(red: r, green: g, blue: b, alpha: 0.30))
    // A light that drifts inside the orb. It turns faster while Softfall thinks.
    let turn = still ? 0 : CGFloat(s) * (state == "thinking" ? 5 : 1.1)
    disc(CGPoint(x: c.x + cos(turn) * radius * 0.3, y: c.y - sin(turn) * radius * 0.3), radius * 0.52, CGColor(red: r, green: g, blue: b, alpha: 0.95))
    if state == "watching" {
        let at = still ? CGFloat.pi / 2 : -CGFloat((s * 1.4).truncatingRemainder(dividingBy: 2 * .pi))
        cg.setLineWidth(1.8)
        cg.setStrokeColor(CGColor(red: r, green: g, blue: b, alpha: 0.75))
        cg.addArc(center: c, radius: radius + 6, startAngle: at, endAngle: at - 1.5, clockwise: true)
        cg.strokePath()
    }
    if state == "muted" {
        cg.setLineCap(.round)
        for (width, color) in [(5.0, CGColor(red: 0.07, green: 0.08, blue: 0.11, alpha: 1)), (2.2, CGColor(red: 0.93, green: 0.94, blue: 0.97, alpha: 1))] {
            cg.setLineWidth(width)
            cg.setStrokeColor(color)
            cg.move(to: CGPoint(x: c.x - 9, y: c.y + 9))
            cg.addLine(to: CGPoint(x: c.x + 9, y: c.y - 9))
            cg.strokePath()
        }
    }
    if hold > 0 {
        cg.setLineWidth(2.5)
        cg.setStrokeColor(CGColor(red: r, green: g, blue: b, alpha: 1))
        cg.addArc(center: c, radius: radius + 7, startAngle: .pi / 2, endAngle: .pi / 2 - hold * 2 * .pi, clockwise: true)
        cg.strokePath()
    }
}

/// A window that floats over everything, in every space, and never takes the focus.
class Floating: NSPanel {
    var keys = false
    override var canBecomeKey: Bool { keys }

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

final class OrbView: NSView {
    var state = "listening", level: CGFloat = 0, shown: CGFloat = 0, holdEnd = 0.0, holdTime = 1.0
    var clicked: () -> Void = {}, menu_: () -> Void = {}
    private var link: CADisplayLink?, last = 0.0, drawn = ""

    override func viewDidMoveToWindow() {
        link?.invalidate()
        link = window == nil ? nil : displayLink(target: self, selector: #selector(frame_))
        link?.add(to: .main, forMode: .common)
        setAccessibilityElement(true)
        setAccessibilityRole(.button)
        setAccessibilityLabel("Softfall")
    }
    @objc private func frame_() {
        shown += (level - shown) * 0.22
        // At rest the orb only breathes, which needs few pictures, and none when it is muted.
        let calm = resting.contains(state) && abs(level - shown) < 0.02, now = CACurrentMediaTime()
        if calm, drawn == state, still || state == "muted" || now - last < 0.066 { return }
        (last, drawn) = (now, state)
        needsDisplay = true
    }
    override func acceptsFirstMouse(for _: NSEvent?) -> Bool { true }
    override func mouseDown(with _: NSEvent) { clicked() }
    override func rightMouseDown(with _: NSEvent) { menu_() }
    override func accessibilityPerformPress() -> Bool { clicked(); return true }
    override func draw(_: CGRect) {
        guard let cg = NSGraphicsContext.current?.cgContext else { return }
        drawOrb(cg, CGPoint(x: bounds.midX, y: bounds.midY), state: state, level: shown, hold: state == "hold" ? max(0, (holdEnd - CACurrentMediaTime()) / holdTime) : 0)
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

    override func draw(_: CGRect) {
        guard let cg = NSGraphicsContext.current?.cgContext else { return }
        cg.translateBy(x: -origin.x, y: -origin.y)
        cg.setLineCap(.round)
        cg.setLineJoin(.round)
        let screen = CGRect(origin: origin, size: bounds.size)
        var edge = screen.minY + 96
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
            let words = NSAttributedString(string: m.text, attributes: [.font: NSFont.systemFont(ofSize: 14, weight: .medium), .foregroundColor: NSColor(red: 0.957, green: 0.96, blue: 0.973, alpha: k)])
            let size = words.boundingRect(with: CGSize(width: 300, height: 600), options: [.usesLineFragmentOrigin]).size
            var pill = CGRect(x: 0, y: 0, width: ceil(size.width) + 24, height: ceil(size.height) + 14)
            if m.at == nil {
                pill.origin = CGPoint(x: screen.maxX - pill.width - 24, y: edge)
                edge += pill.height + 8
            } else {
                switch m.shape {
                case "note": pill.origin = r.origin
                case "arrow": pill.origin = CGPoint(x: r.minX - pill.width / 2, y: m.to.y < r.minY ? r.minY + 8 : r.minY - pill.height - 8)
                default: pill.origin = CGPoint(x: r.midX - pill.width / 2, y: r.maxY + r.height * 0.1 + 16)
                }
                if pill.maxY > screen.maxY - 8 { pill.origin.y = r.minY - pill.height - 16 }
                pill.origin.x = max(screen.minX + 8, min(pill.minX, screen.maxX - pill.width - 8))
            }
            // A mark on another screen keeps its words there.
            if let at = m.at, !screen.contains(at.origin) { continue }
            let c = min(13, pill.height / 2)
            cg.addPath(CGPath(roundedRect: pill, cornerWidth: c, cornerHeight: c, transform: nil))
            cg.setFillColor(CGColor(red: 0.07, green: 0.075, blue: 0.094, alpha: 0.96 * k))
            cg.fillPath()
            words.draw(with: CGRect(x: pill.minX + 12, y: pill.minY + 7, width: ceil(size.width), height: ceil(size.height)), options: [.usesLineFragmentOrigin])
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

/// Everything you see: the orb, the line beside it, the text field, the cursor and the box around its target.
final class Stage: NSObject, NSTextFieldDelegate {
    let view = OrbView(frame: CGRect(x: 0, y: 0, width: ORB, height: ORB))
    private let orb: Floating, caption: Floating, words = NSTextField(wrappingLabelWithString: "")
    private let sheet: Floating, cursor = CAShapeLayer(), box = CALayer()
    private var entry: Floating?, field: NSTextField?, low = false, hush: DispatchWorkItem?, rest: DispatchWorkItem?
    private var drawn: [[String: Any]] = []
    /// A screen that comes or goes moves the edges the orb and the drawings hang on.
    func screens() { place(); draw(drawn) }
    var asked: (String) -> Void = { _ in }
    private(set) var marks: [Mark] = []
    private var sheets: [Floating] = [], spot = "top"

    override init() {
        orb = Floating(CGSize(width: ORB, height: ORB), view, clicks: true)
        let pill = Pill(0.86, 14)
        words.font = .systemFont(ofSize: 14, weight: .medium)
        words.textColor = NSColor(red: 0.957, green: 0.96, blue: 0.973, alpha: 1)
        words.isSelectable = false
        pill.addSubview(words)
        caption = Floating(CGSize(width: 100, height: 40), pill, clicks: false)
        caption.alphaValue = 0
        let glass = NSView()
        glass.wantsLayer = true
        sheet = Floating(CGSize(width: 100, height: 100), glass, clicks: false)
        super.init()
        let arrow = CGMutablePath()
        // Drawn upwards: the layer's origin is the tip of the arrow.
        arrow.addLines(between: [CGPoint(x: 0, y: 0), CGPoint(x: 0, y: -21), CGPoint(x: 5.6, y: -15.6), CGPoint(x: 14.6, y: -15.2)])
        arrow.closeSubpath()
        cursor.path = arrow
        cursor.fillColor = CGColor(red: 0.20, green: 0.62, blue: 0.95, alpha: 1)
        cursor.strokeColor = .white
        cursor.lineWidth = 1.7
        cursor.lineJoin = .round
        cursor.shadowOpacity = 0.35
        cursor.shadowRadius = 2
        cursor.shadowOffset = CGSize(width: 1, height: -1.5)
        cursor.opacity = 0
        box.borderColor = CGColor(red: 0.56, green: 0.85, blue: 1, alpha: 0.95)
        box.backgroundColor = CGColor(red: 0.56, green: 0.85, blue: 1, alpha: 0.10)
        box.borderWidth = 2
        box.cornerRadius = 9
        box.opacity = 0
        glass.layer!.addSublayer(box)
        glass.layer!.addSublayer(cursor)
    }

    func open() {
        view.state = "listening"
        orb.alphaValue = 0
        orb.orderFrontRegardless()
        NSAnimationContext.runAnimationGroup { $0.duration = 0.22; orb.animator().alphaValue = 1 }
    }

    func close() {
        dismiss()
        draw([])
        say("", 0)
        cursor.removeAllAnimations()
        cursor.opacity = 0
        box.opacity = 0
        sheet.orderOut(nil)
        NSAnimationContext.runAnimationGroup({ $0.duration = 0.16; orb.animator().alphaValue = 0 }, completionHandler: { self.orb.orderOut(nil) })
    }

    func place(_ spot: String? = nil) {
        let spot = spot ?? self.spot
        self.spot = spot
        guard let screen = NSScreen.screens.first?.visibleFrame else { return }
        let part = spot.split(separator: "-")
        low = part.first == "bottom"
        let x = part.last == "left" ? screen.minX + 24 : part.last == "right" ? screen.maxX - ORB - 24 : screen.midX - ORB / 2
        orb.setFrameOrigin(CGPoint(x: x.rounded(), y: low ? screen.minY + 10 : screen.maxY - ORB - 6))
    }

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

    private func beside(_ size: CGSize) -> CGRect {
        let screen = NSScreen.screens.first?.visibleFrame ?? .zero
        let x = max(screen.minX + 16, min(orb.frame.midX - size.width / 2, screen.maxX - size.width - 16))
        return CGRect(origin: CGPoint(x: x.rounded(), y: low ? orb.frame.maxY + 4 : orb.frame.minY - size.height - 4), size: size)
    }

    func say(_ text: String, _ ms: Double) {
        hush?.cancel()
        let fade = DispatchWorkItem { [caption] in
            NSAnimationContext.runAnimationGroup({ $0.duration = 0.3; caption.animator().alphaValue = 0 }, completionHandler: { if caption.alphaValue == 0 { caption.orderOut(nil) } })
        }
        hush = fade
        guard !text.isEmpty else { fade.perform(); return }
        words.stringValue = text
        let size = words.sizeThatFits(CGSize(width: 430, height: 400))
        words.frame = CGRect(x: 15, y: 9, width: ceil(size.width), height: ceil(size.height))
        caption.setFrame(beside(CGSize(width: ceil(size.width) + 30, height: ceil(size.height) + 18)), display: true)
        caption.orderFrontRegardless()
        NSAnimationContext.runAnimationGroup { $0.duration = 0.14; caption.animator().alphaValue = 1 }
        DispatchQueue.main.asyncAfter(deadline: .now() + ms / 1000 + 0.14, execute: fade)
    }

    func state(_ name: String) {
        view.state = name
        rest?.cancel()
        // The cursor stays where it worked and moves on from there. It fades once the task is over.
        guard resting.contains(name), cursor.opacity > 0 else { return }
        let work = DispatchWorkItem { [self] in
            CATransaction.begin()
            CATransaction.setAnimationDuration(0.4)
            cursor.opacity = 0
            CATransaction.commit()
        }
        rest = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.1, execute: work)
    }

    /// Places come in the coordinates of events: the origin is the top left corner of the first screen.
    func glide(_ r: CGRect, _ ms: Double) {
        guard let first = NSScreen.screens.first else { return }
        let flip = { (p: CGPoint) in CGPoint(x: p.x, y: first.frame.maxY - p.y) }
        let to = flip(CGPoint(x: r.midX, y: r.midY))
        guard let screen = NSScreen.screens.first(where: { $0.frame.contains(to) }) else { return }
        rest?.cancel()
        let moved = sheet.frame != screen.frame
        if moved { sheet.setFrame(screen.frame, display: false) }
        sheet.orderFrontRegardless()
        let here = { (p: CGPoint) in CGPoint(x: p.x - screen.frame.minX, y: p.y - screen.frame.minY) }
        let start = cursor.opacity > 0 && !moved ? cursor.presentation()?.position ?? cursor.position : here(NSEvent.mouseLocation)
        let move = CABasicAnimation(keyPath: "position")
        move.fromValue = start
        move.toValue = here(to)
        move.duration = still ? 0 : ms / 1000
        move.timingFunction = CAMediaTimingFunction(controlPoints: 0.215, 0.61, 0.355, 1)
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        cursor.contentsScale = screen.backingScaleFactor
        cursor.opacity = 1
        cursor.position = here(to)
        cursor.add(move, forKey: "glide")
        if r.width >= 4, r.height >= 4, r.width * r.height <= 400_000 {
            let low = here(flip(CGPoint(x: r.minX, y: r.maxY)))
            box.frame = CGRect(x: low.x - 4, y: low.y - 4, width: r.width + 8, height: r.height + 8)
            let flash = CAKeyframeAnimation(keyPath: "opacity")
            flash.values = [0, 0, 1, 1, 0]
            flash.duration = ms * 0.6 / 1000 + 0.61
            flash.keyTimes = [0, NSNumber(value: ms * 0.6 / 1000 / flash.duration), NSNumber(value: (ms * 0.6 / 1000 + 0.09) / flash.duration), NSNumber(value: (ms * 0.6 / 1000 + 0.35) / flash.duration), 1]
            box.add(flash, forKey: "flash")
        }
        CATransaction.commit()
    }

    // ---- typing a request

    func ask() {
        guard entry == nil else { return }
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
