import AppKit
import ScreenCaptureKit
import SwiftUI

/// Tests only: with SOFTFALL_FILM set to a file, the session is filmed from open to close. SOFTFALL_FILM_BOX is "x,y,w,h".
final class Film {
    private var stopper: (() -> Void)?

    static func wanted() -> Film? {
        let env = ProcessInfo.processInfo.environment
        guard let path = env["SOFTFALL_FILM"] else { return nil }
        guard #available(macOS 15.0, *) else {
            NSLog("Softfall film: recording requires macOS 15.0 or newer.")
            return nil
        }
        let film = Film(), box = (env["SOFTFALL_FILM_BOX"] ?? "").split(separator: ",").compactMap { Double($0) }
        let recorder = FilmRecorder()
        film.stopper = { recorder.stop() }
        Task { do { try await recorder.start(path, box) } catch { NSLog("Softfall film: \(error)") } }
        return film
    }

    func stop() {
        stopper?()
        stopper = nil
    }
}

@available(macOS 15.0, *)
private final class FilmRecorder: NSObject, SCRecordingOutputDelegate, SCStreamDelegate {
    private let lock = NSLock()
    private var stopped = false, stream: SCStream?, out: SCRecordingOutput?

    private var isStopped: Bool {
        lock.lock()
        defer { lock.unlock() }
        return stopped
    }

    func start(_ path: String, _ box: [Double]) async throws {
        guard !isStopped else { return }
        let all = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard !isStopped else { return }
        guard let screen = all.displays.first(where: { $0.frame.origin == .zero }) ?? all.displays.first else { return }
        let r = box.count == 4 ? CGRect(x: box[0], y: box[1], width: box[2], height: box[3]) : CGRect(origin: .zero, size: screen.frame.size)
        let filter = SCContentFilter(display: screen, excludingWindows: []), conf = SCStreamConfiguration()
        conf.sourceRect = r
        conf.width = Int(r.width) / 2 * 2
        conf.height = Int(r.height) / 2 * 2
        conf.minimumFrameInterval = CMTime(value: 1, timescale: 60)
        conf.showsCursor = true
        let how = SCRecordingOutputConfiguration()
        how.outputURL = URL(filePath: path)
        how.outputFileType = .mp4
        let s = SCStream(filter: filter, configuration: conf, delegate: self), o = SCRecordingOutput(configuration: how, delegate: self)
        try s.addRecordingOutput(o)
        guard !isStopped else { return }
        try await s.startCapture()
        let shouldStop: Bool = {
            lock.lock()
            defer { lock.unlock() }
            if stopped { return true }
            stream = s
            out = o
            return false
        }()
        if shouldStop {
            try? await s.stopCapture()
        }
    }

    func recordingOutputDidStartRecording(_: SCRecordingOutput) {
        let at = Double(clock_gettime_nsec_np(CLOCK_UPTIME_RAW)) / 1e9  // the clock Python's time.monotonic() reads
        try? "\(at)".write(toFile: (ProcessInfo.processInfo.environment["SOFTFALL_FILM"] ?? "") + ".start", atomically: true, encoding: .utf8)
    }

    func stop() {
        let s: SCStream? = {
            lock.lock()
            defer { lock.unlock() }
            stopped = true
            let current = stream
            stream = nil
            out = nil
            return current
        }()
        if let s {
            Task { try? await s.stopCapture(); withExtendedLifetime(self) {} }
        }
    }
}

/// Tests only: every kind of mark, and the orb when it is muted and when it watches.
private struct MarksSample: NSViewRepresentable {
    func makeNSView(context _: Context) -> MarksView {
        let v = MarksView(frame: CGRect(x: 0, y: 0, width: 940, height: 760))
        v.first = true
        v.show([["shape": "circle", "x": 120, "y": 90, "w": 110, "h": 36, "text": "Click here first"], ["shape": "box", "x": 420, "y": 90, "w": 180, "h": 60, "text": "Then choose one of these, and press the button under it when you are done"],
                ["shape": "arrow", "x": 250, "y": 420, "x2": 150, "y2": 320, "text": "This one"], ["shape": "note", "text": "2 : 1", "id": "s"], ["shape": "note", "x": 420, "y": 420, "text": "A note with a place"]].map { Mark($0, "", 0) })
        return v
    }
    func updateNSView(_: MarksView, context _: Context) {}
}

/// Tests only: the light around a window with a preview and a countdown, and the drop in every state.
private struct DropSample: NSViewRepresentable {
    final class Page: NSView {
        let sheet = SheetView(frame: CGRect(x: 0, y: 0, width: 940, height: 300))
        override var isFlipped: Bool { true }
        override func viewDidMoveToWindow() {
            guard window != nil, sheet.superview == nil else { return }
            addSubview(sheet)
            sheet.over(CGRect(x: 0, y: 0, width: 940, height: 300), 2)
            sheet.asks(false)
            sheet.shine(CGRect(x: 30, y: 20, width: 560, height: 170))
            sheet.ahead([(CGRect(x: 60, y: 60, width: 320, height: 36), 1, "The meeting moved to Thursday."), (CGRect(x: 420, y: 60, width: 90, height: 36), 2, nil)])
            sheet.count(CGRect(x: 420, y: 120, width: 90, height: 36), 6)
        }
        override func draw(_: CGRect) {
            guard let cg = NSGraphicsContext.current?.cgContext else { return }
            let looks: [Look] = [Look(r: 4), Look(r: 6.2, t: 3), Look(r: 8, level: 0.7, t: 3), Look(r: 8, tint: shade("thinking"), lean: 1, way: 0.4, t: 3), Look(r: 8, sharp: 1, trail: [CGPoint(x: -20, y: 9), CGPoint(x: -45, y: 22), CGPoint(x: -70, y: 40)]),
                                 Look(r: 10, tint: shade("done"), tick: 1), Look(r: 8, tint: shade("hold"), left: 0.6), Look(r: 6.2, turn: 1), Look(r: 8, tint: shade("muted"), slash: true)]
            for (i, look) in looks.enumerated() { paint(cg, CGPoint(x: 60 + CGFloat(i) * 100, y: 250), look) }
        }
    }
    func makeNSView(context _: Context) -> Page { Page() }
    func updateNSView(_: Page, context _: Context) {}
}

/// Tests only: "Softfall --pictures FOLDER" draws every window, dark and light, without showing one.
enum Pictures {
    static func take(_ folder: String) {
        let sizes = ["Permissions": CGSize(width: 520, height: 530), "Model": CGSize(width: 1000, height: 1240), "Listening": CGSize(width: 1000, height: 1300), "Checkup": CGSize(width: 1000, height: 960)]
        var left: [() -> Void] = []
        for (scheme, look) in [("dark", NSAppearance.Name.darkAqua), ("light", .aqua)] {
            for page in ["Model", "Listening", "Acting", "You", "Orb", "Checkup", "Permissions", "Marks"] {
                left.append {
                    let size = sizes[page] ?? CGSize(width: 1000, height: 840)
                    let view = page == "Marks" ? AnyView(VStack { MarksSample(); DropSample().frame(width: 940, height: 300) }.background(.white)) : page == "Permissions" ? AnyView(PermissionsView(start: {})) : AnyView(SettingsView(changedKey: {}, page: page))
                    let host = NSHostingView(rootView: view.environment(\.colorScheme, scheme == "dark" ? .dark : .light)), w = NSWindow(contentRect: CGRect(origin: CGPoint(x: -20000, y: -20000), size: size), styleMask: [.borderless], backing: .buffered, defer: false)
                    host.sizingOptions = []
                    w.appearance = NSAppearance(named: look)
                    w.isReleasedWhenClosed = false
                    w.contentView = host
                    host.frame = CGRect(origin: .zero, size: size)
                    DispatchQueue.main.asyncAfter(deadline: .now() + (page == "Checkup" ? 6 : page == "Model" ? 4 : 1.5)) {
                        host.layoutSubtreeIfNeeded()
                        if let rep = host.bitmapImageRepForCachingDisplay(in: host.bounds) {
                            host.cacheDisplay(in: host.bounds, to: rep)
                            try? rep.representation(using: .png, properties: [:])?.write(to: URL(filePath: "\(folder)/\(scheme)-\(page.lowercased()).png"))
                        }
                        w.contentView = nil
                        if left.isEmpty { exit(0) } else { left.removeFirst()() }
                    }
                }
            }
        }
        left.removeFirst()()
    }
}

/// Tests only: "Softfall --rehearse FOLDER" plays one request on windows that are never shown, checks where things are, and draws what would be seen.
enum Rehearsal {
    static func run(_ folder: String, still: Bool) {
        Floating.rehearsal = true
        stiff = still
        let stage = Stage(), top = NSScreen.screens[0].frame.maxY, page = CGRect(x: 100, y: 100, width: 900, height: 600), view = CGRect(x: 60, y: 60, width: 1000, height: 700)
        var mouse = CGPoint(x: 200, y: 300), bad: Int32 = 0
        stage.pointer = { CGPoint(x: mouse.x, y: top - mouse.y) }
        func check(_ ok: Bool, _ what: String) { print(ok ? "ok  " : "FAIL", what); if !ok { bad = 1 } }
        func wait(_ seconds: Double) {
            let end = CACurrentMediaTime() + seconds
            while CACurrentMediaTime() < end { stage.frame_(); RunLoop.main.run(until: Date(timeIntervalSinceNow: 1.0 / 60)) }
        }
        func picture(_ name: String) {
            let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(view.width), pixelsHigh: Int(view.height), bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
            NSColor(red: 0.55, green: 0.62, blue: 0.72, alpha: 1).setFill()
            CGRect(origin: .zero, size: view.size).fill()
            NSColor.white.setFill()
            CGRect(x: page.minX - view.minX, y: view.maxY - page.maxY, width: page.width, height: page.height).fill()
            for w in stage.windows where w.isVisible && w.alphaValue > 0 {
                guard let v = w.contentView, let part = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { continue }
                v.cacheDisplay(in: v.bounds, to: part)
                part.draw(in: CGRect(x: w.frame.minX - view.minX, y: w.frame.minY - (top - view.maxY), width: w.frame.width, height: w.frame.height), from: .zero, operation: .sourceOver, fraction: 1, respectFlipped: false, hints: nil)
            }
            NSGraphicsContext.restoreGraphicsState()
            try? rep.representation(using: .png, properties: [:])?.write(to: URL(filePath: "\(folder)/\(name).png"))
        }
        let field = CGRect(x: 380, y: 260, width: 420, height: 40), send = CGRect(x: 380, y: 420, width: 140, height: 40)
        stage.place("pointer")
        stage.open()
        wait(1)
        check(far(stage.drop.home, CGPoint(x: 225, y: 327)) < 1, "it rests beside the pointer")
        picture("1-rest")
        mouse = CGPoint(x: 700, y: 500)
        wait(1.5)
        let orb = stage.windows[1].frame
        check(far(CGPoint(x: orb.midX, y: top - orb.midY), CGPoint(x: 725, y: 527)) < 1.5, "it follows the pointer")
        mouse = CGPoint(x: 200, y: 300)
        wait(1.5)
        stage.state("muted")
        wait(0.6)
        check(stage.home.look?.slash == true, "it shows that the microphone is off")
        stage.state("listening")
        wait(0.6)
        check(stage.home.look?.slash == false, "and that it is on again")
        stage.tick()
        wait(0.4)
        check((stage.home.look?.tick ?? 0) > 0, "a tick for work without a cursor")
        wait(1.2)
        check(stage.home.look?.tick == 0 && (stage.home.look?.r ?? 9) < 8, "and it goes")
        mouse = CGPoint(x: 219, y: 320)
        wait(0.1)
        check(!stage.windows[4].isVisible, "a quick click goes through it")
        wait(0.5)
        check(stage.windows[4].isVisible, "it takes clicks once the pointer rests on it")
        mouse = CGPoint(x: 200, y: 300)
        stage.state("hearing")
        stage.drop.level = 0.7
        stage.say("Write to Dana that", 2600, maybe: "the meeting")
        wait(0.4)
        check(!stage.windows[4].isVisible, "and gives them back when it leaves")
        picture("2-hearing")
        stage.drop.level = 0
        stage.state("thinking")
        stage.shine(page, read: true)
        wait(0.5)
        picture("3-thinking")
        stage.ahead([(field, 1, "The meeting moved to Thursday."), (send, 2, nil)])
        stage.state("acting")
        stage.glide(field, 190, tap: false)
        stage.say("Typing", 2200)
        wait(0.09)
        picture("4-travel")
        wait(0.4)
        check(far(stage.drop.at, CGPoint(x: field.midX, y: field.midY)) < 1, "it is at the field")
        picture("5-typing")
        stage.ahead([])
        stage.lean(1)
        wait(0.12)
        stage.glide(send, 260, tap: false)
        stage.hold(4000, send)
        stage.say("Clicking Send · Esc to cancel", 4000)
        wait(1)
        stage.extendHold(3000)
        wait(0.1)
        picture("6-asking")
        stage.state("acting")
        stage.glide(send, 190, tap: true)
        wait(0.3)
        stage.tick()
        stage.state("listening")
        wait(0.35)
        picture("7-done")
        wait(2.5)
        check(!stage.drop.away && !stage.windows[2].isVisible, "it comes back")
        for place in ["top", "bottom-left"] {
            stage.place(place)
            stage.state("thinking")
            stage.glide(send, 190, tap: false)
            wait(0.5)
            check(stage.windows[1].isVisible && stage.windows[2].isVisible && stage.windows[4].isVisible, "at \(place) the orb stays while the cursor works")
            stage.state("listening")
            wait(2)
        }
        stage.close()
        wait(0.5)
        check(!stage.windows.contains { $0.isVisible && $0.alphaValue > 0 }, "closed, nothing is left")
        exit(bad)
    }
}
