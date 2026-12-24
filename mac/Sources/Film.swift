import AppKit
import ScreenCaptureKit
import SwiftUI

/// Tests only: with SOFTFALL_FILM set to a file, the session is filmed from open to close. SOFTFALL_FILM_BOX is "x,y,w,h".
final class Film: NSObject, SCRecordingOutputDelegate, SCStreamDelegate {
    private var stream: SCStream?, out: SCRecordingOutput?

    static func wanted() -> Film? {
        let env = ProcessInfo.processInfo.environment
        guard let path = env["SOFTFALL_FILM"] else { return nil }
        let film = Film(), box = (env["SOFTFALL_FILM_BOX"] ?? "").split(separator: ",").compactMap { Double($0) }
        Task { do { try await film.start(path, box) } catch { NSLog("Softfall film: \(error)") } }
        return film
    }

    private func start(_ path: String, _ box: [Double]) async throws {
        let all = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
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
        try await s.startCapture()
        (stream, out) = (s, o)
    }

    func recordingOutputDidStartRecording(_: SCRecordingOutput) {
        let at = Double(clock_gettime_nsec_np(CLOCK_UPTIME_RAW)) / 1e9  // the clock Python's time.monotonic() reads
        try? "\(at)".write(toFile: (ProcessInfo.processInfo.environment["SOFTFALL_FILM"] ?? "") + ".start", atomically: true, encoding: .utf8)
    }

    func stop() { let s = stream; Task { try? await s?.stopCapture(); withExtendedLifetime(self) {} } }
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

/// Tests only: "Softfall --pictures FOLDER" draws every window, dark and light, without showing one.
enum Pictures {
    static func take(_ folder: String) {
        let sizes = ["Permissions": CGSize(width: 520, height: 470), "Model": CGSize(width: 940, height: 1240), "Listening": CGSize(width: 940, height: 900), "Checkup": CGSize(width: 940, height: 900)]
        var left: [() -> Void] = []
        for (scheme, look) in [("dark", NSAppearance.Name.darkAqua), ("light", .aqua)] {
            for page in ["Model", "Listening", "Acting", "You", "Orb", "Checkup", "Permissions", "Marks"] {
                left.append {
                    let size = sizes[page] ?? CGSize(width: 940, height: 760)
                    let view = page == "Marks" ? AnyView(VStack { MarksSample(); Canvas { g, _ in g.withCGContext { drawOrb($0, CGPoint(x: 40, y: 40), state: "muted", level: 0); drawOrb($0, CGPoint(x: 120, y: 40), state: "watching", level: 0) } }.frame(height: 80) }.background(.white)) : page == "Permissions" ? AnyView(PermissionsView(start: {})) : AnyView(SettingsView(changedKey: {}, page: page))
                    let host = NSHostingView(rootView: view.environment(\.colorScheme, scheme == "dark" ? .dark : .light)), w = NSWindow(contentRect: CGRect(origin: CGPoint(x: -20000, y: -20000), size: size), styleMask: [.borderless], backing: .buffered, defer: false)
                    w.appearance = NSAppearance(named: look)
                    w.isReleasedWhenClosed = false
                    w.contentView = host
                    host.frame = CGRect(origin: .zero, size: size)
                    DispatchQueue.main.asyncAfter(deadline: .now() + (page == "Checkup" ? 6 : 1.5)) {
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
