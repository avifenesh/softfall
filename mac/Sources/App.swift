import AppKit
import ApplicationServices
import AVFoundation
import Carbon.HIToolbox
import Combine
import SwiftUI

@_silgen_name("_AXUIElementGetWindow")
private func _AXUIElementGetWindow(_ element: AXUIElement, _ windowID: UnsafeMutablePointer<CGWindowID>) -> AXError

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
    private let process = Process(), input = Pipe(), output = Pipe(), errPipe = Pipe(), lock = NSLock()
    private let exited = DispatchSemaphore(value: 0), errDone = DispatchGroup()
    private var rest = Data(), errData = Data()

    var exitStatus: Int32 { process.isRunning ? 0 : process.terminationStatus }
    var errorText: String {
        lock.lock()
        defer { lock.unlock() }
        return String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    }

    init(_ script: String, line: @escaping (J) -> Void, ended: @escaping () -> Void) throws {
        process.executableURL = python
        process.arguments = [brainFolder.appending(path: script).path]
        process.environment = childEnv
        process.standardInput = input
        process.standardOutput = output
        process.standardError = errPipe
        process.terminationHandler = { [weak self] _ in self?.exited.signal() }
        output.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard let self, !data.isEmpty else {
                h.readabilityHandler = nil
                guard let self else { DispatchQueue.main.async(execute: ended); return }
                DispatchQueue.global(qos: .utility).async {
                    _ = self.exited.wait(timeout: .now() + 0.5)
                    _ = self.errDone.wait(timeout: .now() + 0.2)
                    DispatchQueue.main.async(execute: ended)
                }
                return
            }
            rest.append(data)
            while let end = rest.firstIndex(of: 10) {
                let text = rest[rest.startIndex..<end]
                rest = Data(rest[(end + 1)...])
                if let m = try? JSONSerialization.jsonObject(with: text) as? J { line(m) }
            }
        }
        try process.run()
        errDone.enter()
        let errHandle = errPipe.fileHandleForReading
        DispatchQueue.global(qos: .utility).async { [weak self] in
            defer { self?.errDone.leave() }
            while true {
                let chunk = errHandle.availableData
                if chunk.isEmpty { break }
                guard let self else { break }
                self.lock.lock()
                self.errData.append(chunk)
                if self.errData.count > 4096 { self.errData = Data(self.errData.suffix(4096)) }
                self.lock.unlock()
            }
        }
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

/// Event-driven focus and window watcher using NSWorkspace + Accessibility notifications.
/// Emits {"t":"desk", "focus":..., "windows":[...]} matching GNOME's schema.
final class DeskWatcher {
    private var emit: ((J) -> Void)?
    private var wsObservers: [NSObjectProtocol] = []
    private var axObserver: AXObserver?
    private var axApp: AXUIElement?
    private var axWindow: AXUIElement?
    private var watchedPid: pid_t = 0
    private var debounce: DispatchWorkItem?
    private var lastSent = ""

    private static let appNotifications: [String] = [
        kAXFocusedWindowChangedNotification,
        kAXMainWindowChangedNotification,
        kAXWindowCreatedNotification,
        kAXUIElementDestroyedNotification,
    ]
    private static let windowNotifications: [String] = [
        kAXTitleChangedNotification,
        kAXMovedNotification,
        kAXResizedNotification,
        kAXWindowMiniaturizedNotification,
        kAXWindowDeminiaturizedNotification,
    ]

    deinit { stop() }

    func start(_ emit: @escaping (J) -> Void) {
        stop()
        if ProcessInfo.processInfo.environment["SOFTFALL_COMPUTER"] != nil { return }
        self.emit = emit
        lastSent = ""
        let nc = NSWorkspace.shared.notificationCenter
        let names: [Notification.Name] = [
            NSWorkspace.didActivateApplicationNotification,
            NSWorkspace.didHideApplicationNotification,
            NSWorkspace.didUnhideApplicationNotification,
            NSWorkspace.didTerminateApplicationNotification,
            NSWorkspace.activeSpaceDidChangeNotification,
        ]
        for name in names {
            wsObservers.append(nc.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                self?.attachFrontmost()
                self?.schedulePush(immediate: name == NSWorkspace.didActivateApplicationNotification)
            })
        }
        attachFrontmost()
        push()
    }

    func stop() {
        debounce?.cancel()
        debounce = nil
        let nc = NSWorkspace.shared.notificationCenter
        for o in wsObservers { nc.removeObserver(o) }
        wsObservers = []
        detachAX()
        emit = nil
        lastSent = ""
    }

    private func detachAX() {
        if let obs = axObserver {
            if let win = axWindow {
                for n in Self.windowNotifications { AXObserverRemoveNotification(obs, win, n as CFString) }
            }
            if let app = axApp {
                for n in Self.appNotifications { AXObserverRemoveNotification(obs, app, n as CFString) }
            }
            CFRunLoopRemoveSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(obs), .commonModes)
        }
        axObserver = nil
        axApp = nil
        axWindow = nil
        watchedPid = 0
    }

    private func attachFrontmost() {
        guard AXIsProcessTrusted() else { detachAX(); return }
        guard let front = NSWorkspace.shared.frontmostApplication, front != .current else { return }
        let pid = front.processIdentifier
        if pid == watchedPid, axObserver != nil {
            attachFocusedWindow()
            return
        }
        detachAX()
        var obs: AXObserver?
        let callback: AXObserverCallback = { _, _, notification, refcon in
            guard let refcon else { return }
            let watcher = Unmanaged<DeskWatcher>.fromOpaque(refcon).takeUnretainedValue()
            let kind = notification as String
            DispatchQueue.main.async { watcher.onAX(kind) }
        }
        guard AXObserverCreate(pid, callback, &obs) == .success, let obs else { return }
        let appEl = AXUIElementCreateApplication(pid)
        let refcon = Unmanaged.passUnretained(self).toOpaque()
        for n in Self.appNotifications {
            AXObserverAddNotification(obs, appEl, n as CFString, refcon)
        }
        CFRunLoopAddSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(obs), .commonModes)
        axObserver = obs
        axApp = appEl
        watchedPid = pid
        attachFocusedWindow()
    }

    private func attachFocusedWindow() {
        guard let obs = axObserver, let appEl = axApp else { return }
        if let old = axWindow {
            for n in Self.windowNotifications { AXObserverRemoveNotification(obs, old, n as CFString) }
            axWindow = nil
        }
        guard let winEl = focusedAXElement(for: appEl) else { return }
        let refcon = Unmanaged.passUnretained(self).toOpaque()
        for n in Self.windowNotifications {
            AXObserverAddNotification(obs, winEl, n as CFString, refcon)
        }
        axWindow = winEl
    }

    private func onAX(_ kind: String) {
        guard emit != nil else { return }
        if kind == kAXFocusedWindowChangedNotification || kind == kAXMainWindowChangedNotification || kind == kAXUIElementDestroyedNotification || kind == kAXWindowCreatedNotification {
            attachFocusedWindow()
        }
        schedulePush(immediate: false)
    }

    private func schedulePush(immediate: Bool) {
        debounce?.cancel()
        if immediate {
            debounce = nil
            push()
            return
        }
        let work = DispatchWorkItem { [weak self] in self?.push() }
        debounce = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.06, execute: work)
    }

    private func focusedAXElement(for appEl: AXUIElement) -> AXUIElement? {
        for attr in [kAXFocusedWindowAttribute, kAXMainWindowAttribute] {
            var value: AnyObject?
            if AXUIElementCopyAttributeValue(appEl, attr as CFString, &value) == .success, let v = value, CFGetTypeID(v) == AXUIElementGetTypeID() {
                return (v as! AXUIElement)
            }
        }
        return nil
    }

    private func axWindowInfo(for pid: pid_t) -> (id: CGWindowID, title: String?, frame: CGRect?)? {
        guard pid > 0, AXIsProcessTrusted() else { return nil }
        let appEl = AXUIElementCreateApplication(pid)
        guard let winEl = focusedAXElement(for: appEl) else { return nil }
        var winID: CGWindowID = 0
        _ = _AXUIElementGetWindow(winEl, &winID)
        var titleObj: AnyObject?
        let title = AXUIElementCopyAttributeValue(winEl, kAXTitleAttribute as CFString, &titleObj) == .success ? titleObj as? String : nil
        var posObj: AnyObject?, sizeObj: AnyObject?
        var pos = CGPoint.zero, size = CGSize.zero
        var frame: CGRect?
        if AXUIElementCopyAttributeValue(winEl, kAXPositionAttribute as CFString, &posObj) == .success,
           AXUIElementCopyAttributeValue(winEl, kAXSizeAttribute as CFString, &sizeObj) == .success,
           let posVal = posObj, let sizeVal = sizeObj,
           CFGetTypeID(posVal) == AXValueGetTypeID(), CFGetTypeID(sizeVal) == AXValueGetTypeID(),
           AXValueGetValue(posVal as! AXValue, .cgPoint, &pos),
           AXValueGetValue(sizeVal as! AXValue, .cgSize, &size),
           size.width > 0, size.height > 0 {
            frame = CGRect(origin: pos, size: size)
        }
        return (winID, title, frame)
    }

    private func snapshot() -> J {
        let myPid = ProcessInfo.processInfo.processIdentifier
        let myBundle = Bundle.main.bundleIdentifier ?? "io.softfall.Softfall"
        var appsByPid: [pid_t: NSRunningApplication] = [:]
        for app in NSWorkspace.shared.runningApplications {
            appsByPid[app.processIdentifier] = app
        }
        let frontApp = NSWorkspace.shared.frontmostApplication
        let frontPid: pid_t = (frontApp != nil && frontApp != .current) ? frontApp!.processIdentifier : 0
        let focusedAX = axWindowInfo(for: frontPid)
        let rawList = (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]]) ?? []

        var windows: [J] = []
        var matchedFocus = false
        for info in rawList {
            let layer = (info[kCGWindowLayer as String] as? NSNumber)?.intValue ?? 0
            if layer != 0 { continue }
            let alpha = (info[kCGWindowAlpha as String] as? NSNumber)?.doubleValue ?? 1.0
            if alpha <= 0 { continue }
            let ownerPid = pid_t((info[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value ?? 0)
            if ownerPid <= 0 || ownerPid == myPid { continue }
            let app = appsByPid[ownerPid]
            if app?.bundleIdentifier == myBundle { continue }
            let winID = CGWindowID((info[kCGWindowNumber as String] as? NSNumber)?.uint32Value ?? 0)
            if winID == 0 { continue }
            guard let boundsDict = info[kCGWindowBounds as String] as? NSDictionary,
                  let cgRect = CGRect(dictionaryRepresentation: boundsDict),
                  cgRect.width > 0, cgRect.height > 0 else { continue }

            var title = (info[kCGWindowName as String] as? String) ?? ""
            var rect = cgRect
            let isFocused: Bool
            if let focusedAX, focusedAX.id != 0 {
                isFocused = winID == focusedAX.id
                if isFocused {
                    matchedFocus = true
                    if let axTitle = focusedAX.title, !axTitle.isEmpty { title = axTitle }
                    if let axFrame = focusedAX.frame { rect = axFrame }
                }
            } else {
                isFocused = !matchedFocus && frontPid > 0 && ownerPid == frontPid
                if isFocused {
                    matchedFocus = true
                    if let axTitle = focusedAX?.title, !axTitle.isEmpty { title = axTitle }
                }
            }
            let appName = app?.localizedName ?? (info[kCGWindowOwnerName as String] as? String) ?? ""
            var entry: J = [
                "id": Int(winID),
                "title": title,
                "app": appName,
                "pid": Int(ownerPid),
                "x": Int(rect.origin.x.rounded()),
                "y": Int(rect.origin.y.rounded()),
                "w": Int(rect.size.width.rounded()),
                "h": Int(rect.size.height.rounded()),
                "focused": isFocused,
            ]
            if let bid = app?.bundleIdentifier, !bid.isEmpty { entry["bundle_id"] = bid }
            windows.append(entry)
        }

        if !matchedFocus, let focusedAX, focusedAX.id != 0, frontPid > 0, let rect = focusedAX.frame {
            let app = appsByPid[frontPid]
            var entry: J = [
                "id": Int(focusedAX.id),
                "title": focusedAX.title ?? "",
                "app": app?.localizedName ?? "",
                "pid": Int(frontPid),
                "x": Int(rect.origin.x.rounded()),
                "y": Int(rect.origin.y.rounded()),
                "w": Int(rect.size.width.rounded()),
                "h": Int(rect.size.height.rounded()),
                "focused": true,
            ]
            if let bid = app?.bundleIdentifier, !bid.isEmpty { entry["bundle_id"] = bid }
            windows.insert(entry, at: 0)
            matchedFocus = true
        }

        if !matchedFocus, frontPid > 0, let idx = windows.firstIndex(where: { ($0["pid"] as? Int) == Int(frontPid) }) {
            windows[idx]["focused"] = true
            if let axTitle = focusedAX?.title, !axTitle.isEmpty { windows[idx]["title"] = axTitle }
        }

        let focus: Any = windows.first(where: { ($0["focused"] as? Bool) == true }) ?? NSNull()
        return ["t": "desk", "focus": focus, "windows": windows]
    }

    private func push() {
        guard let emit else { return }
        let payload = snapshot()
        guard let data = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]),
              let key = String(data: data, encoding: .utf8) else { return }
        guard key != lastSent else { return }
        lastSent = key
        emit(payload)
    }
}

final class Softfall: NSObject, NSApplicationDelegate, NSMenuDelegate, NSWindowDelegate {
    private enum HoldFinish { case none, close, mute }
    private let stage = Stage(), desk = DeskWatcher()
    private var brain: Child?, monitor: Any?, item: NSStatusItem!, toggleKey: HotKey?, escape: HotKey?
    private var holdMonitors: [Any] = [], holdDown = false, holdAborted = false, holdTriggered = false
    private var holdTimer: DispatchWorkItem?, holdFinishTimer: DispatchWorkItem?, holdFinish = HoldFinish.none
    private var brainReady = false, sockIno: UInt64 = 0, sockDev: Int32 = 0
    private var muted = false, touched = 0.0, requests: [String: Int32] = [:], film: Film?
    private var windows: [String: NSWindow] = [:], last: NSRunningApplication?, lastError = "", sockFd: Int32 = -1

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
        if ProcessInfo.processInfo.environment["SOFTFALL_TEST"] != nil || Allowed.canLaunch { open() } else { permissions() }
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
    func applicationWillTerminate(_: Notification) {
        clearHoldMonitors()
        desk.stop()
        brain?.close()
        if sockFd >= 0 { Darwin.close(sockFd); sockFd = -1 }
        let path = run.appending(path: "ask.sock").path
        var st = stat()
        if sockIno != 0, stat(path, &st) == 0, st.st_ino == sockIno, st.st_dev == sockDev {
            unlink(path)
        }
    }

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
        setHoldKey()
    }

    private func clearHoldMonitors() {
        holdTimer?.cancel()
        holdTimer = nil
        holdFinishTimer?.cancel()
        holdFinishTimer = nil
        holdDown = false
        holdAborted = false
        holdTriggered = false
        holdFinish = .none
        for m in holdMonitors { NSEvent.removeMonitor(m) }
        holdMonitors = []
    }

    /// Optional single-modifier push-to-talk (hold >= 220ms) and tap-to-toggle (< 220ms) alongside the global toggle shortcut.
    private func setHoldKey() {
        clearHoldMonitors()
        let mode = HoldKey.saved
        guard mode != .off else { return }
        let onFlags: (NSEvent) -> Void = { [weak self] e in self?.handleHoldFlags(e, mode: mode) }
        let onKeyDown: (NSEvent) -> Void = { [weak self] e in
            if e.cgEvent?.getIntegerValueField(.eventSourceUserData) == 0x46_52_45_45 { return }
            guard let self, self.holdDown, !self.holdTriggered else { return }
            self.holdAborted = true
            self.holdTimer?.cancel()
            self.holdTimer = nil
        }
        if let g = NSEvent.addGlobalMonitorForEvents(matching: .flagsChanged, handler: onFlags) { holdMonitors.append(g) }
        if let g = NSEvent.addGlobalMonitorForEvents(matching: .keyDown, handler: onKeyDown) { holdMonitors.append(g) }
        if let l = NSEvent.addLocalMonitorForEvents(matching: .flagsChanged, handler: { e in onFlags(e); return e }) { holdMonitors.append(l) }
        if let l = NSEvent.addLocalMonitorForEvents(matching: .keyDown, handler: { e in onKeyDown(e); return e }) { holdMonitors.append(l) }
    }

    private func handleHoldFlags(_ e: NSEvent, mode: HoldKey) {
        if e.cgEvent?.getIntegerValueField(.eventSourceUserData) == 0x46_52_45_45 { return }
        let code = Int(e.keyCode)
        let flags = e.modifierFlags.intersection([.command, .control, .option, .shift, .function])
        let rawFlags = Int(e.modifierFlags.rawValue)
        let targetCode: Int, pressed: Bool, hasOthers: Bool
        switch mode {
        case .off: return
        case .fn:
            targetCode = kVK_Function
            pressed = flags.contains(.function)
            hasOthers = !flags.subtracting(.function).isEmpty
        case .rightOption:
            targetCode = kVK_RightOption
            // Use device-dependent right/left option masks so Left Option cannot wedge Right Option holdDown.
            let rightDown = (rawFlags & Int(NX_DEVICERALTKEYMASK)) != 0
            let leftDown = (rawFlags & Int(NX_DEVICELALTKEYMASK)) != 0
            pressed = rightDown
            hasOthers = !flags.subtracting(.option).isEmpty || leftDown
        }
        if code != targetCode {
            if holdDown && !pressed {
                // Target modifier was released concurrently while another modifier changed; complete release cleanly.
                finishHoldRelease()
                return
            }
            if holdDown, !holdTriggered, hasOthers {
                holdAborted = true
                holdTimer?.cancel()
                holdTimer = nil
            }
            return
        }
        if pressed {
            guard !holdDown else { return }
            if hasOthers { return }
            holdDown = true
            holdAborted = false
            holdTriggered = false
            holdFinish = .none
            holdFinishTimer?.cancel()
            holdFinishTimer = nil
            let work = DispatchWorkItem { [weak self] in
                guard let self, self.holdDown, !self.holdAborted else { return }
                self.holdTriggered = true
                if self.brain == nil {
                    self.open()
                    if self.brain != nil { self.holdFinish = .close }
                } else if self.muted {
                    self.brain?.send(#"{"t":"mute","on":false}"#)
                    self.holdFinish = .mute
                }
            }
            holdTimer = work
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.22, execute: work)
        } else if holdDown {
            finishHoldRelease()
        }
    }

    private func finishHoldRelease() {
        holdDown = false
        holdTimer?.cancel()
        holdTimer = nil
        if holdAborted {
            holdAborted = false
            holdTriggered = false
            holdFinish = .none
            return
        }
        if !holdTriggered {
            holdFinish = .none
            holdFinishTimer?.cancel()
            holdFinishTimer = nil
            toggle()
        } else {
            holdTriggered = false
            scheduleHoldFinish(initial: true)
        }
    }

    private func scheduleHoldFinish(initial: Bool) {
        holdFinishTimer?.cancel()
        holdFinishTimer = nil
        guard holdFinish != .none, brain != nil else { return }
        // If brain.py is still cold-starting from closed state, wait for it to become ready before closing.
        if holdFinish == .close, !brainReady {
            let fallback = DispatchWorkItem { [weak self] in
                guard let self, !self.holdDown, self.holdFinish == .close, !self.brainReady, self.brain != nil else { return }
                self.holdFinish = .none
                self.close()
            }
            holdFinishTimer = fallback
            DispatchQueue.main.asyncAfter(deadline: .now() + 12.0, execute: fallback)
            return
        }
        // Wait while the user is still speaking or an action is running so utterances are never cut off.
        guard ["listening", "watching", "muted"].contains(stage.state) else { return }
        let delay = initial ? 1.2 : 0.8
        let work = DispatchWorkItem { [weak self] in
            guard let self, !self.holdDown, self.holdFinish != .none, self.brain != nil else { return }
            guard ["listening", "watching", "muted"].contains(self.stage.state) else { return }
            let action = self.holdFinish
            self.holdFinish = .none
            if action == .close {
                self.close()
            } else if action == .mute, !self.muted {
                self.brain?.send(#"{"t":"mute","on":true}"#)
            }
        }
        holdFinishTimer = work
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: work)
    }

    // ---- open and closed

    @objc func toggle() { brain == nil ? open() : close() }

    func open() {
        guard brain == nil else { return }
        guard Allowed.ready, ProcessInfo.processInfo.environment["SOFTFALL_TEST"] != nil || Allowed.hands else { permissions(); return }
        touched = 0
        muted = false
        brainReady = false
        lastError = ""
        do {
            weak var ref: Child?
            let mine = try Child("brain.py", line: { [weak self] m in
                DispatchQueue.main.async {
                    guard let self, let ref, self.brain === ref else { return }
                    self.handle(m)
                }
            }, ended: { [weak self] in
                guard let self, let ref, self.brain === ref else { return }
                let status = ref.exitStatus, why = ref.errorText
                self.close()
                if status != 0 {
                    let lines = why.split(separator: "\n").map(String.init).filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
                    let brief = lines.suffix(6).joined(separator: "\n")
                    self.lastError = brief.isEmpty ? "Softfall stopped unexpectedly (exit \(status))." : String(brief.suffix(400))
                    self.permissions()
                }
            })
            ref = mine
            brain = mine
        } catch { NSLog("Softfall: \(error)"); lastError = error.localizedDescription; permissions(); return }
        stage.place("pointer")
        stage.open()
        monitor = NSEvent.addGlobalMonitorForEvents(matching: [.mouseMoved, .leftMouseDown, .rightMouseDown, .leftMouseDragged, .scrollWheel, .keyDown]) { [weak self] e in
            // computer-use-mac marks what it sends, so it is not mistaken for your own hands.
            guard let self, e.cgEvent?.getIntegerValueField(.eventSourceUserData) != 0x46_52_45_45, CACurrentMediaTime() - touched > 0.12 else { return }
            touched = CACurrentMediaTime()
            brain?.send(#"{"t":"user"}"#)
        }
        desk.start { [weak self] m in self?.brain?.send(json(m)) }
        film = Film.wanted()
    }

    func close() {
        guard let b = brain else { return }
        brain = nil
        brainReady = false
        holdFinish = .none
        holdFinishTimer?.cancel()
        holdFinishTimer = nil
        desk.stop()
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

    private func grabEscape(_ name: String) {
        // Escape belongs to the apps except while Softfall is doing something.
        let busy = ["acting", "hold", "thinking"].contains(name)
        if busy { giveBack() }
        if busy, escape == nil { escape = HotKey(kVK_Escape, 0) { [weak self] in self?.brain?.send(#"{"t":"stop"}"#) } }
        if !busy { escape = nil }
    }

    private func state(_ name: String) {
        let wasReady = brainReady
        brainReady = true
        stage.state(name)
        grabEscape(name)
        if holdFinish != .none {
            if ["listening", "watching", "muted"].contains(name) {
                if !holdDown {
                    scheduleHoldFinish(initial: !wasReady)
                }
            } else {
                holdFinishTimer?.cancel()
                holdFinishTimer = nil
            }
        }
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
            stage.hold(n("ms"), rect(m))
            grabEscape("hold")
        case "hold_extend": stage.extendHold(n("ms"))
        case "glide": if let r = rect(m) { stage.glide(r, n("ms"), tap: m["tap"] as? Bool ?? false) }
        case "lean": stage.lean(n("way"))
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
        DispatchQueue.global(qos: .utility).async {
            defer { Darwin.close(fd) }
            var wait = timeval(tv_sec: 5, tv_usec: 0)
            setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &wait, socklen_t(MemoryLayout<timeval>.size))
            var noSigPipe: Int32 = 1
            setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSigPipe, socklen_t(MemoryLayout<Int32>.size))
            data.withUnsafeBytes { raw in
                guard let base = raw.baseAddress else { return }
                var offset = 0
                while offset < data.count {
                    let n = write(fd, base.advanced(by: offset), data.count - offset)
                    if n > 0 {
                        offset += n
                    } else if n < 0 && errno == EINTR {
                        continue
                    } else {
                        break
                    }
                }
            }
        }
    }

    /// A socket in a folder only this user can open. The brain refuses requests unless the settings allow them.
    private func listen() {
        let path = run.appending(path: "ask.sock").path, fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { NSLog("Softfall: no socket for agents"); return }
        var listening = false
        defer { if !listening { Darwin.close(fd) } }
        unlink(path)
        var at = sockaddr_un()
        at.sun_family = sa_family_t(AF_UNIX)
        withUnsafeMutableBytes(of: &at.sun_path) { $0.copyBytes(from: path.utf8.prefix(103)) }
        let ok = withUnsafePointer(to: &at) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size)) } }
        guard ok == 0, chmod(path, 0o600) == 0, Darwin.listen(fd, 4) == 0 else { NSLog("Softfall: no socket for agents"); return }
        var st = stat()
        if stat(path, &st) == 0 {
            sockIno = st.st_ino
            sockDev = st.st_dev
        }
        listening = true
        sockFd = fd
        Thread.detachNewThread {
            var failures = 0
            while true {
                let c = accept(fd, nil, nil)
                if c < 0 {
                    let err = errno
                    if err == EINTR { continue }
                    if err == EBADF || err == EINVAL || err == ENOTSOCK { break }
                    failures = min(failures + 1, 6)
                    Thread.sleep(forTimeInterval: min(1.0, 0.05 * Double(1 << (failures - 1))))
                    continue
                }
                failures = 0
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
        let view = PermissionsView(start: { [weak self] in
            self?.lastError = ""
            self?.windows["permissions"]?.close()
            self?.open()
        }, error: lastError)
        if let existing = windows["permissions"] {
            existing.contentView = NSHostingView(rootView: view)
        }
        show("permissions", "Softfall", CGSize(width: 520, height: 530), view)
    }
}

// ---- permissions

enum Allowed {
    static var hands: Bool { AXIsProcessTrusted() }
    static var eyes: Bool { CGPreflightScreenCaptureAccess() }
    static var ears: Bool { AVCaptureDevice.authorizationStatus(for: .audio) == .authorized }
    static var ready: Bool { FileManager.default.isExecutableFile(atPath: python.path) }
    static var canLaunch: Bool { hands && ready }
    static var all: Bool { hands && eyes && ears && ready }

    static func askHands() {
        AXIsProcessTrustedWithOptions([kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary)
    }
    static func askEyes() {
        if !CGRequestScreenCaptureAccess() {
            NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")!)
        }
    }
    static func askEars(_ done: (() -> Void)? = nil) {
        if AVCaptureDevice.authorizationStatus(for: .audio) == .denied {
            NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone")!)
        }
        AVCaptureDevice.requestAccess(for: .audio) { _ in done?() }
    }
    static func relaunch() {
        let url = Bundle.main.bundleURL
        if url.pathExtension.lowercased() == "app" {
            let config = NSWorkspace.OpenConfiguration()
            config.createsNewApplicationInstance = true
            NSWorkspace.shared.openApplication(at: url, configuration: config) { _, _ in
                DispatchQueue.main.async { NSApp.terminate(nil) }
            }
        } else if let exe = Bundle.main.executableURL {
            let p = Process()
            p.executableURL = exe
            try? p.run()
            NSApp.terminate(nil)
        }
    }
}

/// Lightweight live microphone level meter for the Permissions window.
final class MicMeter: NSObject, ObservableObject, AVCaptureAudioDataOutputSampleBufferDelegate {
    @Published var level = 0.0
    private let session = AVCaptureSession(), out = AVCaptureAudioDataOutput(), queue = DispatchQueue(label: "softfall.micmeter")
    private var running = false, input: AVCaptureDeviceInput?, observers: [NSObjectProtocol] = [], lastUpdate = 0.0

    deinit {
        let s = session, obs = observers, inp = input
        for o in obs { NotificationCenter.default.removeObserver(o) }
        queue.async {
            if s.isRunning { s.stopRunning() }
            if let inp {
                s.beginConfiguration()
                s.removeInput(inp)
                s.commitConfiguration()
            }
        }
    }

    func start() {
        guard Allowed.ears, NSApp.activationPolicy() != .prohibited else { return }
        queue.async { [weak self] in
            guard let self, !self.running else { return }
            self.running = true
            self.setup()
        }
    }

    func stop() {
        queue.async { [weak self] in
            guard let self, self.running else { return }
            self.running = false
            for o in self.observers { NotificationCenter.default.removeObserver(o) }
            self.observers = []
            if self.session.isRunning { self.session.stopRunning() }
            if let input = self.input {
                self.session.beginConfiguration()
                self.session.removeInput(input)
                self.session.commitConfiguration()
                self.input = nil
            }
            DispatchQueue.main.async { self.level = 0 }
        }
    }

    private func setup() {
        guard running else { return }
        out.audioSettings = [
            AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 16000, AVNumberOfChannelsKey: 1,
            AVLinearPCMBitDepthKey: 16, AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false, AVLinearPCMIsNonInterleaved: false,
        ]
        out.setSampleBufferDelegate(self, queue: queue)
        session.beginConfiguration()
        if session.outputs.isEmpty, session.canAddOutput(out) { session.addOutput(out) }
        session.commitConfiguration()
        rebind()
        let nc = NotificationCenter.default
        for name in [AVCaptureDevice.wasConnectedNotification, AVCaptureDevice.wasDisconnectedNotification] {
            observers.append(nc.addObserver(forName: name, object: nil, queue: nil) { [weak self] _ in
                self?.queue.async { self?.rebind() }
            })
        }
    }

    private func rebind() {
        guard running, let dev = AVCaptureDevice.default(for: .audio) ?? Mic.all().first,
              let next = try? AVCaptureDeviceInput(device: dev) else { return }
        session.beginConfiguration()
        if let old = input { session.removeInput(old) }
        if session.canAddInput(next) {
            session.addInput(next)
            input = next
        }
        session.commitConfiguration()
        if !session.isRunning { session.startRunning() }
    }

    func captureOutput(_: AVCaptureOutput, didOutput sample: CMSampleBuffer, from _: AVCaptureConnection) {
        guard running, let block = CMSampleBufferGetDataBuffer(sample) else { return }
        let length = CMBlockBufferGetDataLength(block)
        guard length >= 2 else { return }
        let count = length / 2
        var bytes = [Int16](repeating: 0, count: count)
        bytes.withUnsafeMutableBytes { buf in
            guard let dst = buf.baseAddress else { return }
            CMBlockBufferCopyDataBytes(block, atOffset: 0, dataLength: count * 2, destination: dst)
        }
        var sum = 0.0
        for s in bytes {
            let f = Double(s) / 32768.0
            sum += f * f
        }
        let rms = sqrt(sum / Double(bytes.count))
        let db = 20.0 * log10(max(rms, 1e-5))
        let norm = min(1.0, max(0.0, (db + 60.0) / 50.0))
        let now = CACurrentMediaTime()
        if now - lastUpdate < 0.06 { return }
        lastUpdate = now
        DispatchQueue.main.async { [weak self] in
            guard let self, self.running else { return }
            self.level = max(norm, self.level * 0.65)
        }
    }
}

struct PermissionsView: View {
    let start: () -> Void
    var error: String = ""
    @State private var now = [false, false, false]
    @State private var ready = Allowed.ready
    @StateObject private var meter = MicMeter()
    @Environment(\.colorScheme) private var scheme
    private let clock = Timer.publish(every: 0.7, on: .main, in: .common).autoconnect()

    var body: some View {
        let c = Palette(scheme), canStart = now[0] && ready
        VStack(alignment: .leading, spacing: 0) {
            LiveOrb().frame(width: 58, height: 58).padding(.leading, -9)
            Text("Three things only you can allow").font(.system(size: 25, weight: .semibold)).tracking(-0.6).padding(.top, 6)
            Text("macOS asks for each one. Switch Softfall on in the list it opens.").foregroundStyle(c.quiet).padding(.top, 5).padding(.bottom, 16)
            row(c, 0, "Accessibility", "To click, type and scroll") { Allowed.askHands() }
            VStack(alignment: .leading, spacing: 0) {
                row(c, 1, "Screen Recording", "To see the window you work in. It never records.", divider: now[1]) { Allowed.askEyes() }
                if !now[1] {
                    HStack(spacing: 12) {
                        Text("After switching Screen Recording on, relaunch Softfall so macOS applies it.")
                            .font(.system(size: 12)).foregroundStyle(c.quiet).fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                        Button("Relaunch Softfall") {
                            meter.stop()
                            Allowed.relaunch()
                        }.buttonStyle(Plain(c))
                    }.padding(.bottom, 12).overlay(alignment: .bottom) { c.line.frame(height: 1) }
                }
            }
            VStack(alignment: .leading, spacing: 0) {
                row(c, 2, "Microphone", "To hear you, only while the orb is open", divider: !now[2]) { Allowed.askEars() }
                if now[2] {
                    HStack(spacing: 12) {
                        Text("Speak to check your mic").font(.system(size: 12.5)).foregroundStyle(c.quiet)
                        Spacer(minLength: 0)
                        ZStack(alignment: .leading) {
                            Capsule().fill(c.line)
                            Capsule().fill(c.accent).frame(width: 150 * meter.level)
                                .animation(.linear(duration: 0.08), value: meter.level)
                        }.frame(width: 150, height: 5).accessibilityHidden(true)
                    }.padding(.bottom, 12).overlay(alignment: .bottom) { c.line.frame(height: 1) }
                }
            }
            Spacer()
            if !ready { Text("The voice programs are missing. Run in a terminal: softfall setup").foregroundStyle(c.warn).padding(.bottom, 8) }
            if !error.isEmpty {
                Text(error).font(.system(size: 13)).foregroundStyle(c.warn).textSelection(.enabled).fixedSize(horizontal: false, vertical: true).padding(.bottom, 10)
            }
            HStack {
                Button("Open the orb") {
                    meter.stop()
                    start()
                }.buttonStyle(Plain(c, main: true)).disabled(!canStart).opacity(canStart ? 1 : 0.45)
                Text("Later: \(Shortcut.saved.text)").foregroundStyle(c.quiet).padding(.leading, 8)
            }
        }
        .padding(34).font(.system(size: 14)).foregroundStyle(c.ink)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading).background(c.ground).ignoresSafeArea()
        .onReceive(clock) { _ in refresh() }
        .onAppear { refresh() }
        .onDisappear { meter.stop() }
    }

    private func refresh() {
        now = [Allowed.hands, Allowed.eyes, Allowed.ears]
        ready = Allowed.ready
        if now[2] { meter.start() } else { meter.stop() }
    }

    private func row(_ c: Palette, _ i: Int, _ name: String, _ why: String, divider: Bool = true, _ ask: @escaping () -> Void) -> some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(name).fontWeight(.medium)
                Text(why).font(.system(size: 13)).foregroundStyle(c.quiet)
            }
            Spacer()
            if now[i] { Text("Allowed").foregroundStyle(c.accent).fontWeight(.medium) } else { Button("Allow", action: ask).buttonStyle(Plain(c)) }
        }.padding(.vertical, 12).overlay(alignment: .bottom) { if divider { c.line.frame(height: 1) } }
    }
}
