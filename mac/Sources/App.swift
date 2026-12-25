import AppKit
import AVFoundation
import Carbon.HIToolbox
import Combine
import SwiftUI

let run = FileManager.default.homeDirectoryForCurrentUser.appending(path: "Library/Application Support/Softfall")
let python = FileManager.default.homeDirectoryForCurrentUser.appending(path: ".local/share/softfall/voice/bin/python")
let brainFolder = Bundle.main.resourceURL!.appending(path: "brain")
/// The brain's programs find the microphone and the private folder through these.
let childEnv = ProcessInfo.processInfo.environment.merging([
    "SOFTFALL_APP": Bundle.main.executablePath!, "SOFTFALL_RUN": run.path, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
]) { $1 }

typealias J = [String: Any]

func json(_ v: Any) -> String {
    String(data: (try? JSONSerialization.data(withJSONObject: v, options: .fragmentsAllowed)) ?? Data("null".utf8), encoding: .utf8)!
}

/// A child that talks JSON lines on private pipes.
final class Child {
    private let process = Process(), input = Pipe(), output = Pipe(), lock = NSLock()
    private var rest = Data()

    init(_ script: String, line: @escaping (J) -> Void, ended: @escaping () -> Void) throws {
        process.executableURL = python
        process.arguments = [brainFolder.appending(path: script).path]
        process.environment = childEnv
        process.standardInput = input
        process.standardOutput = output
        output.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard let self, !data.isEmpty else { h.readabilityHandler = nil; DispatchQueue.main.async(execute: ended); return }
            rest.append(data)
            while let end = rest.firstIndex(of: 10) {
                let text = rest[rest.startIndex..<end]
                rest = Data(rest[(end + 1)...])
                if let m = try? JSONSerialization.jsonObject(with: text) as? J { line(m) }
            }
        }
        try process.run()
    }

    func send(_ text: String) {
        lock.lock()
        defer { lock.unlock() }
        try? input.fileHandleForWriting.write(contentsOf: Data((text + "\n").utf8))
    }

    func close() {
        try? input.fileHandleForWriting.close()
        let p = process
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { if p.isRunning { p.terminate() } }
    }
}

/// A key that works everywhere, through the one call that needs no permission.
final class HotKey {
    private static var all: [UInt32: () -> Void] = [:], next: UInt32 = 1, listening = false
    private var ref: EventHotKeyRef?, id: UInt32

    init?(_ code: Int, _ mods: Int, _ act: @escaping () -> Void) {
        id = Self.next
        Self.next += 1
        if !Self.listening {
            Self.listening = true
            var kind = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
            InstallEventHandler(GetApplicationEventTarget(), { _, e, _ in
                var id = EventHotKeyID()
                GetEventParameter(e, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID), nil, MemoryLayout<EventHotKeyID>.size, nil, &id)
                HotKey.all[id.id]?()
                return noErr
            }, 1, &kind, nil, nil)
        }
        guard RegisterEventHotKey(UInt32(code), UInt32(mods), EventHotKeyID(signature: 0x46524545, id: id), GetApplicationEventTarget(), 0, &ref) == noErr else { return nil }
        Self.all[id] = act
    }
    deinit { if let ref { UnregisterEventHotKey(ref) }; Self.all[id] = nil }
}

final class Softfall: NSObject, NSApplicationDelegate, NSMenuDelegate, NSWindowDelegate {
    private let stage = Stage()
    private var brain: Child?, monitor: Any?, item: NSStatusItem!, toggleKey: HotKey?, escape: HotKey?
    private var muted = false, touched = 0.0, requests: [String: Int32] = [:], film: Film?
    private var windows: [String: NSWindow] = [:], last: NSRunningApplication?

    func applicationDidFinishLaunching(_: Notification) {
        signal(SIGPIPE, SIG_IGN)
        try? FileManager.default.createDirectory(at: run, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        stage.hit.clicked = { [unowned self] in ["thinking", "acting", "hold", "paused"].contains(stage.state) ? brain?.send(#"{"t":"stop"}"#) : stage.ask() }
        stage.hit.menu_ = { [unowned self] in
            stage.freeze(true)
            orbMenu().popUp(positioning: nil, at: CGPoint(x: 0, y: -4), in: stage.hit)
            stage.freeze(false)
        }
        stage.asked = { [unowned self] in brain?.send(json(["t": "text", "text": $0])) }
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = NSImage(systemSymbolName: "circle.circle.fill", accessibilityDescription: "Softfall")
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu
        mainMenu()
        setKey()
        last = NSWorkspace.shared.frontmostApplication
        NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main) { [weak self] n in
            if let app = n.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication, app != .current { self?.last = app }
        }
        NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { [weak self] _ in
            if self?.brain != nil { self?.stage.screens() }
        }
        listen()
        if ProcessInfo.processInfo.environment["SOFTFALL_TEST"] != nil || Allowed.all { open() } else { permissions() }
    }

    /// A click in the Dock: a window that is already there, the orb, or the settings when the orb is out.
    func applicationShouldHandleReopen(_: NSApplication, hasVisibleWindows _: Bool) -> Bool {
        if film != nil { close(); return false }  // tests end a film this way
        if let w = windows.values.first(where: { $0.isVisible || $0.isMiniaturized }) { w.makeKeyAndOrderFront(nil) } else if brain != nil { settings() } else {
            open()
            if windows["permissions"]?.isVisible != true { giveBack() }
        }
        return false
    }

    /// The app you were in gets the keyboard again. Softfall works on that one, not on itself.
    private func giveBack() {
        guard NSApp.isActive, let last, !last.isTerminated else { return }
        NSApp.yieldActivation(to: last)
        last.activate()
    }

    func windowWillClose(_ n: Notification) {
        // What was typed last is saved when its field goes. Then the window ends for good, with its timers and its helper.
        if let w = n.object as? NSWindow {
            windows = windows.filter { $0.value !== w }
            w.makeFirstResponder(nil)
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { w.contentView = nil }
        }
        if !windows.values.contains(where: { $0 != n.object as? NSWindow && $0.isVisible }) { giveBack() }
    }

    /// "softfall settings" in a terminal opens softfall://settings. Any page could too, so it only shows a window.
    func application(_: NSApplication, open urls: [URL]) { if urls.contains(where: { $0.host() == "settings" }) { settings() } }
    func applicationWillTerminate(_: Notification) { brain?.close(); unlink(run.appending(path: "ask.sock").path) }

    private func fill(_ menu: NSMenu) {
        for (title, act) in [("Settings…", #selector(settings)), (brain == nil ? "Open the Orb" : "Close the Orb", #selector(toggle)), ("Permissions…", #selector(permissions))] {
            menu.addItem(withTitle: title, action: act, keyEquivalent: "").target = self
        }
    }

    /// Right click on the orb.
    private func orbMenu() -> NSMenu {
        let menu = NSMenu()
        menu.addItem(withTitle: muted ? "Listen Again" : "Mute", action: #selector(mute), keyEquivalent: "").target = self
        if !stage.marks.isEmpty { menu.addItem(withTitle: "Clear the Screen", action: #selector(clear), keyEquivalent: "").target = self }
        menu.addItem(withTitle: "Settings…", action: #selector(settings), keyEquivalent: "").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: "Close the Orb", action: #selector(toggle), keyEquivalent: "").target = self
        return menu
    }
    @objc private func mute() { brain?.send(#"{"t":"mute"}"#) }
    @objc private func clear() { brain?.send(#"{"t":"clear"}"#) }

    /// Right click in the Dock. macOS adds Quit itself.
    func applicationDockMenu(_: NSApplication) -> NSMenu? {
        let menu = NSMenu()
        fill(menu)
        return menu
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        fill(menu)
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit", action: #selector(NSApplication.terminate), keyEquivalent: "")
    }

    private func mainMenu() {
        let bar = NSMenu(), own = NSMenu(title: "Softfall"), edit = NSMenu(title: "Edit"), file = NSMenu(title: "File")
        for (title, act, key) in [("Undo", Selector(("undo:")), "z"), ("Cut", #selector(NSText.cut), "x"), ("Copy", #selector(NSText.copy), "c"), ("Paste", #selector(NSText.paste), "v"), ("Select All", #selector(NSText.selectAll), "a")] {
            edit.addItem(withTitle: title, action: act, keyEquivalent: key)
        }
        file.addItem(withTitle: "Close", action: #selector(NSWindow.performClose), keyEquivalent: "w")
        own.addItem(withTitle: "Settings…", action: #selector(settings), keyEquivalent: ",").target = self
        own.addItem(.separator())
        own.addItem(withTitle: "Quit Softfall", action: #selector(NSApplication.terminate), keyEquivalent: "q")
        for m in [own, file, edit] { bar.addItem(withTitle: m.title, action: nil, keyEquivalent: "").submenu = m }
        NSApp.mainMenu = bar
    }

    func setKey() {
        toggleKey = nil
        let s = Shortcut.saved
        toggleKey = HotKey(s.code, s.mods) { [unowned self] in toggle() }
    }

    // ---- open and closed

    @objc func toggle() { brain == nil ? open() : close() }

    func open() {
        guard brain == nil else { return }
        guard Allowed.ready else { permissions(); return }
        touched = 0
        muted = false
        do {
            var mine: Child?
            mine = try Child("brain.py", line: { [weak self] m in DispatchQueue.main.async { self?.handle(m) } }, ended: { [weak self] in if let mine, self?.brain === mine { self?.close() } })
            brain = mine
        } catch { NSLog("Softfall: \(error)"); permissions(); return }
        stage.place("pointer")
        stage.open()
        monitor = NSEvent.addGlobalMonitorForEvents(matching: [.mouseMoved, .leftMouseDown, .rightMouseDown, .leftMouseDragged, .scrollWheel, .keyDown]) { [weak self] e in
            // computer-use-mac marks what it sends, so it is not mistaken for your own hands.
            guard let self, e.cgEvent?.getIntegerValueField(.eventSourceUserData) != 0x46_52_45_45, CACurrentMediaTime() - touched > 0.12 else { return }
            touched = CACurrentMediaTime()
            brain?.send(#"{"t":"user"}"#)
        }
        film = Film.wanted()
    }

    func close() {
        guard let b = brain else { return }
        brain = nil
        b.close()
        if let monitor { NSEvent.removeMonitor(monitor) }
        monitor = nil
        escape = nil
        stage.close()
        for fd in requests.values { reply(fd, "The user closed Softfall.") }
        requests = [:]
        film?.stop()
        film = nil
    }

    // ---- what the brain asks for

    private func state(_ name: String) {
        stage.state(name)
        // Escape belongs to the apps except while Softfall is doing something.
        let busy = ["acting", "hold", "thinking"].contains(name)
        if busy { giveBack() }
        if busy, escape == nil { escape = HotKey(kVK_Escape, 0) { [weak self] in self?.brain?.send(#"{"t":"stop"}"#) } }
        if !busy { escape = nil }
    }

    private func handle(_ m: J) {
        let n = { (k: String) in (m[k] as? NSNumber)?.doubleValue ?? 0 }
        let rect = { (m: J) -> CGRect? in
            let v = ["x", "y", "w", "h"].compactMap { (m[$0] as? NSNumber)?.doubleValue }
            return v.count == 4 ? CGRect(x: v[0], y: v[1], width: v[2], height: v[3]) : nil
        }
        switch m["t"] as? String {
        case "state": state(m["state"] as? String ?? "listening")
        case "level": stage.drop.level = n("v")
        case "say": stage.say(m["text"] as? String ?? "", m["ms"] == nil ? 2600 : n("ms"))
        case "hold":
            state("hold")
            stage.hold(n("ms"), rect(m))
        case "glide": if let r = rect(m) { stage.glide(r, n("ms"), tap: m["tap"] as? Bool ?? false) }
        case "heard": stage.say(m["sure"] as? String ?? "", 2600, maybe: m["maybe"] as? String ?? "")
        case "window": stage.shine(rect(m), read: m["read"] as? Bool ?? false)
        case "plan": stage.ahead((m["items"] as? [J] ?? []).compactMap { i in rect(i).map { (at: $0, n: i["n"] as? Int, text: i["text"] as? String) } })
        case "tick": stage.tick()
        case "marks": stage.draw(m["items"] as? [J] ?? [])
        case "muted": muted = m["on"] as? Bool ?? false
        case "orb": stage.place(m["position"] as? String ?? "pointer")
        case "answer":
            if let to = m["to"] as? String, let fd = requests.removeValue(forKey: to) { reply(fd, m["text"] as? String ?? "") }
        default: break
        }
    }

    // ---- other agents, through mcp.py

    private func reply(_ fd: Int32, _ text: String) {
        let data = Data((json(["text": text]) + "\n").utf8)
        _ = data.withUnsafeBytes { write(fd, $0.baseAddress, data.count) }
        Darwin.close(fd)
    }

    /// A socket in a folder only this user can open. The brain refuses requests unless the settings allow them.
    private func listen() {
        let path = run.appending(path: "ask.sock").path, fd = socket(AF_UNIX, SOCK_STREAM, 0)
        unlink(path)
        var at = sockaddr_un()
        at.sun_family = sa_family_t(AF_UNIX)
        withUnsafeMutableBytes(of: &at.sun_path) { $0.copyBytes(from: path.utf8.prefix(103)) }
        let ok = withUnsafePointer(to: &at) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) } }
        guard ok == 0, chmod(path, 0o600) == 0, Darwin.listen(fd, 4) == 0 else { NSLog("Softfall: no socket for agents"); return }
        Thread.detachNewThread {
            while true {
                let c = accept(fd, nil, nil)
                if c < 0 { continue }
                DispatchQueue.global().async {
                    var data = Data(), part = [UInt8](repeating: 0, count: 4096), wait = timeval(tv_sec: 5, tv_usec: 0)
                    setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &wait, socklen_t(MemoryLayout<timeval>.size))
                    while !data.contains(10), data.count < 65536 {
                        let n = read(c, &part, part.count)
                        if n <= 0 { break }
                        data.append(contentsOf: part[0..<n])
                    }
                    guard let m = try? JSONSerialization.jsonObject(with: data) as? J, let text = m["text"] as? String else { Darwin.close(c); return }
                    DispatchQueue.main.async {
                        guard let brain = self.brain else { self.reply(c, "Softfall is closed. The user has to open it first."); return }
                        let id = UUID().uuidString
                        self.requests[id] = c
                        brain.send(json(["t": "request", "id": id, "text": text]))
                    }
                }
            }
        }
    }

    // ---- windows

    private func show(_ name: String, _ title: String, _ size: CGSize, _ view: some View) {
        if windows[name] == nil {
            let w = NSWindow(contentRect: CGRect(origin: .zero, size: size), styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
            w.title = title
            w.titleVisibility = .hidden
            w.titlebarAppearsTransparent = true
            w.isMovableByWindowBackground = true
            w.isReleasedWhenClosed = false
            w.delegate = self
            w.contentView = NSHostingView(rootView: view)
            w.center()
            windows[name] = w
        }
        NSApp.activate(ignoringOtherApps: true)
        windows[name]!.makeKeyAndOrderFront(nil)
    }

    @objc func settings() { show("settings", "Softfall Settings", CGSize(width: 1000, height: 840), SettingsView(changedKey: { [weak self] in self?.setKey() })) }
    @objc func permissions() {
        show("permissions", "Softfall", CGSize(width: 520, height: 470), PermissionsView(start: { [weak self] in self?.windows["permissions"]?.close(); self?.open() }))
    }
}

// ---- permissions

enum Allowed {
    static var hands: Bool { AXIsProcessTrusted() }
    static var eyes: Bool { CGPreflightScreenCaptureAccess() }
    static var ears: Bool { AVCaptureDevice.authorizationStatus(for: .audio) == .authorized }
    static var ready: Bool { FileManager.default.isExecutableFile(atPath: python.path) }
    static var all: Bool { hands && eyes && ears && ready }
}

struct PermissionsView: View {
    let start: () -> Void
    @State private var now = [false, false, false]
    @Environment(\.colorScheme) private var scheme
    private let clock = Timer.publish(every: 0.7, on: .main, in: .common).autoconnect()

    var body: some View {
        let c = Palette(scheme)
        VStack(alignment: .leading, spacing: 0) {
            LiveOrb().frame(width: 58, height: 58).padding(.leading, -9)
            Text("Three things only you can allow").font(.system(size: 25, weight: .semibold)).tracking(-0.6).padding(.top, 6)
            Text("macOS asks for each one. Switch Softfall on in the list it opens.").foregroundStyle(c.quiet).padding(.top, 5).padding(.bottom, 16)
            row(c, 0, "Accessibility", "To click, type and scroll") {
                AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)
            }
            row(c, 1, "Screen Recording", "To see the window you work in. It never records.") {
                if !CGRequestScreenCaptureAccess() { NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")!) }
            }
            row(c, 2, "Microphone", "To hear you, only while the orb is open") {
                if AVCaptureDevice.authorizationStatus(for: .audio) == .denied { NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone")!) }
                AVCaptureDevice.requestAccess(for: .audio) { _ in }
            }
            Spacer()
            if !Allowed.ready { Text("The voice programs are missing. Run in a terminal: softfall setup").foregroundStyle(c.warn) }
            HStack {
                Button("Open the orb") { start() }.buttonStyle(Plain(c, main: true)).disabled(!now[0] || !Allowed.ready).opacity(now[0] ? 1 : 0.45)
                Text("Later: \(Shortcut.saved.text)").foregroundStyle(c.quiet).padding(.leading, 8)
            }
        }
        .padding(34).font(.system(size: 14)).foregroundStyle(c.ink)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading).background(c.ground).ignoresSafeArea()
        .onReceive(clock) { _ in now = [Allowed.hands, Allowed.eyes, Allowed.ears] }
        .onAppear { now = [Allowed.hands, Allowed.eyes, Allowed.ears] }
    }

    private func row(_ c: Palette, _ i: Int, _ name: String, _ why: String, _ ask: @escaping () -> Void) -> some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(name).fontWeight(.medium)
                Text(why).font(.system(size: 13)).foregroundStyle(c.quiet)
            }
            Spacer()
            if now[i] { Text("Allowed").foregroundStyle(c.accent).fontWeight(.medium) } else { Button("Allow", action: ask).buttonStyle(Plain(c)) }
        }.padding(.vertical, 12).overlay(alignment: .bottom) { c.line.frame(height: 1) }
    }
}
