import AppKit
import AVFoundation
import Carbon.HIToolbox
import SwiftUI

struct Palette {
    let ground, rail, ink, quiet, lift, line, accent, onAccent, glow, warn, tab: Color
    init(_ scheme: ColorScheme) {
        func c(_ dark: UInt32, _ light: UInt32) -> Color {
            let v = scheme == .dark ? dark : light
            return Color(red: Double(v >> 16) / 255, green: Double(v >> 8 & 255) / 255, blue: Double(v & 255) / 255)
        }
        ground = c(0x14151b, 0xfbfcfe); rail = c(0x0f1015, 0xeff3f8); ink = c(0xeef0f5, 0x171a22); quiet = c(0x9399a8, 0x5d6575)
        lift = c(0x1f212a, 0xe9eef5); line = c(0x2b2e39, 0xd8dfe9); accent = c(0x8fd8ff, 0x0b6fa8); onAccent = c(0x0d2230, 0xffffff)
        glow = c(0x1a2831, 0xdff0fa); warn = c(0xffc76b, 0x8a5200); tab = c(0x1f212a, 0xffffff)
    }
}

struct Plain: ButtonStyle {
    let c: Palette, main: Bool
    init(_ c: Palette, main: Bool = false) { (self.c, self.main) = (c, main) }
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.fontWeight(main ? .semibold : .medium).foregroundStyle(main ? c.onAccent : c.ink)
            .padding(.horizontal, 13).frame(minHeight: 34).background(main ? c.accent : c.lift, in: .rect(cornerRadius: 11, style: .continuous))
            .opacity(configuration.isPressed ? 0.7 : 1).contentShape(.rect)
    }
}

struct Toggle_: ToggleStyle {
    let c: Palette
    func makeBody(configuration: Configuration) -> some View {
        Button { configuration.isOn.toggle() } label: {
            Capsule().fill(configuration.isOn ? c.accent : c.line).frame(width: 44, height: 26)
                .overlay(alignment: configuration.isOn ? .trailing : .leading) { Circle().fill(.white).shadow(color: .black.opacity(0.25), radius: 1.5, y: 1).padding(3) }
                .animation(.easeOut(duration: 0.14), value: configuration.isOn)
        }.buttonStyle(.plain)
    }
}

struct LiveOrb: View {
    var body: some View {
        TimelineView(.animation) { _ in
            let t = still ? 0 : CGFloat(CACurrentMediaTime().truncatingRemainder(dividingBy: 1000))
            Canvas { g, size in g.withCGContext { paint($0, CGPoint(x: size.width / 2, y: size.height / 2), Look(r: 13 + sin(t * 1.7) * 0.6, t: t)) } }
        }.accessibilityHidden(true)
    }
}

/// The key that opens the orb. Control Option Space switches the keyboard language on a Mac, so the default is another one.
struct Shortcut {
    var code: Int, mods: Int, name: String
    static var saved: Shortcut {
        get {
            let d = UserDefaults.standard
            guard let name = d.string(forKey: "keyName") else { return Shortcut(code: kVK_Space, mods: controlKey | shiftKey, name: "Space") }
            return Shortcut(code: d.integer(forKey: "keyCode"), mods: d.integer(forKey: "keyMods"), name: name)
        }
        set {
            UserDefaults.standard.set(newValue.code, forKey: "keyCode")
            UserDefaults.standard.set(newValue.mods, forKey: "keyMods")
            UserDefaults.standard.set(newValue.name, forKey: "keyName")
        }
    }
    var text: String { [(controlKey, "⌃"), (optionKey, "⌥"), (shiftKey, "⇧"), (cmdKey, "⌘")].filter { mods & $0.0 != 0 }.map(\.1).joined() + " " + name }

    private static let specialKeys: [Int: String] = [
        kVK_Return: "Return", kVK_ANSI_KeypadEnter: "Enter", kVK_Tab: "Tab", kVK_Space: "Space",
        kVK_Delete: "Delete", kVK_ForwardDelete: "Forward Delete", kVK_Escape: "Escape",
        kVK_LeftArrow: "Left", kVK_RightArrow: "Right", kVK_DownArrow: "Down", kVK_UpArrow: "Up",
        kVK_Home: "Home", kVK_End: "End", kVK_PageUp: "Page Up", kVK_PageDown: "Page Down", kVK_Help: "Help",
        kVK_F1: "F1", kVK_F2: "F2", kVK_F3: "F3", kVK_F4: "F4", kVK_F5: "F5",
        kVK_F6: "F6", kVK_F7: "F7", kVK_F8: "F8", kVK_F9: "F9", kVK_F10: "F10",
        kVK_F11: "F11", kVK_F12: "F12", kVK_F13: "F13", kVK_F14: "F14", kVK_F15: "F15",
        kVK_F16: "F16", kVK_F17: "F17", kVK_F18: "F18", kVK_F19: "F19",
    ]

    static func keyName(for e: NSEvent) -> String? {
        if let special = specialKeys[Int(e.keyCode)] { return special }
        let raw = (e.charactersIgnoringModifiers ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard let scalar = raw.unicodeScalars.first,
              !CharacterSet.controlCharacters.contains(scalar),
              !(0xF700...0xF8FF).contains(scalar.value) else { return nil }
        return raw.uppercased()
    }
}

/// Optional single-modifier key: hold to talk, or tap to toggle the orb.
enum HoldKey: String, CaseIterable {
    case off = "off"
    case fn = "fn"
    case rightOption = "rightOption"

    static var saved: HoldKey {
        get { HoldKey(rawValue: UserDefaults.standard.string(forKey: "holdKey") ?? "") ?? .off }
        set { UserDefaults.standard.set(newValue.rawValue, forKey: "holdKey") }
    }

    var label: String {
        switch self {
        case .off: "Off"
        case .fn: "Fn (Globe)"
        case .rightOption: "Right Option (⌥)"
        }
    }

    static var options: [(String, String)] { allCases.map { ($0.rawValue, $0.label) } }
}

/// Live microphone list that refreshes when audio devices are plugged in or unplugged.
final class MicList: ObservableObject {
    @Published var items: [(String, String)] = []
    private var observers: [NSObjectProtocol] = []

    init() {
        refresh()
        let nc = NotificationCenter.default
        for name in [AVCaptureDevice.wasConnectedNotification, AVCaptureDevice.wasDisconnectedNotification, NSApplication.didBecomeActiveNotification] {
            observers.append(nc.addObserver(forName: name, object: nil, queue: .main) { [weak self] n in
                let dead = (name == AVCaptureDevice.wasDisconnectedNotification) ? (n.object as? AVCaptureDevice)?.uniqueID : nil
                self?.refresh(excluding: dead)
            })
        }
    }

    deinit {
        for o in observers { NotificationCenter.default.removeObserver(o) }
    }

    func refresh(excluding deadID: String? = nil) {
        let live = Mic.all().filter { $0.isConnected && $0.uniqueID != deadID }
        let next = [("", "System default")] + live.map { ($0.uniqueID, $0.localizedName) }
        if next.count != items.count || zip(next, items).contains(where: { $0.0 != $1.0 || $0.1 != $1.1 }) {
            items = next
        }
    }
}

enum ShellSplitError: Error, LocalizedError {
    case unclosedQuote
    case trailingEscape
    var errorDescription: String? {
        switch self {
        case .unclosedQuote: return "No closing quotation"
        case .trailingEscape: return "No escaped character"
        }
    }
}

/// POSIX shell-style tokenization matching Python's shlex.split for command fields.
func shellSplit(_ input: String) throws -> [String] {
    enum Quote { case none, single, double }
    var tokens: [String] = [], current = "", hasToken = false, quote = Quote.none, escaping = false
    for c in input {
        if escaping {
            if quote == .double, c != "\"", c != "\\" { current.append("\\") }
            current.append(c)
            escaping = false
            hasToken = true
        } else if quote == .single {
            if c == "'" { quote = .none } else { current.append(c) }
            hasToken = true
        } else if quote == .double {
            if c == "\"" { quote = .none } else if c == "\\" { escaping = true } else { current.append(c) }
            hasToken = true
        } else if c.isWhitespace {
            if hasToken { tokens.append(current); current = ""; hasToken = false }
        } else if c == "'" {
            quote = .single; hasToken = true
        } else if c == "\"" {
            quote = .double; hasToken = true
        } else if c == "\\" {
            escaping = true; hasToken = true
        } else {
            current.append(c); hasToken = true
        }
    }
    if escaping { throw ShellSplitError.trailingEscape }
    if quote != .none { throw ShellSplitError.unclosedQuote }
    if hasToken { tokens.append(current) }
    return tokens
}

/// POSIX shell-style quoting matching Python's shlex.join for command fields.
func shellJoin(_ args: [String]) -> String {
    let safe = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_@%+=:,./-")
    return args.map { arg in
        if arg.isEmpty { return "''" }
        if arg.unicodeScalars.allSatisfy({ safe.contains($0) }) { return arg }
        return "'" + arg.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }.joined(separator: " ")
}

/// The settings file, the models and the voices, through bridge.py.
final class Store: ObservableObject {
    @Published var conf: J = [:]
    @Published var wrong = ""
    @Published var keyRevision = 0
    @Published var voices: [String] = []
    @Published var people: [String] = []
    @Published var kept: [String] = []
    @Published var efforts: [String: [String]] = [:]
    @Published var missing: [String] = []
    @Published var file = ""
    @Published var checks: [[String: String]] = []
    @Published var services: [String: [[String]]] = [:]  // name and address, by the table they belong to
    @Published var agents: [(name: String, command: [String])] = []  // those that are here
    @Published var found: [[String]] = []  // keys in the environment: service, table, variable
    @Published var about: [String: [String: String]] = [:]
    @Published var servers: [J]?
    @Published var asleep: [J] = []
    @Published var loggedout: [String] = []  // agents that are here without a login
    private var child: Child?, seq = 0, waiting: [Int: (Any?, String?) -> Void] = [:], progress: [Int: (Double) -> Void] = [:], follow: [Int: (String, String) -> Void] = [:]

    init() {
        child = try? Child("bridge.py", line: { [weak self] m in DispatchQueue.main.async { self?.got(m) } }, ended: {})
        ask(["do": "load"], done: take)
    }
    deinit { child?.close() }

    private func got(_ m: J) {
        guard let id = m["id"] as? Int else { return }
        if let part = m["done"] as? Double { progress[id]?(part); return }
        if let now = m["now"] as? String { follow[id]?(now, m["text"] as? String ?? ""); return }
        (progress[id], follow[id]) = (nil, nil)
        waiting.removeValue(forKey: id)?(m["ok"], m["error"] as? String)
    }

    func ask(_ m: J, progress part: ((Double) -> Void)? = nil, now: ((String, String) -> Void)? = nil, done: @escaping (Any?, String?) -> Void) {
        seq += 1
        waiting[seq] = done
        (progress[seq], follow[seq]) = (part, now)
        child?.send(json(m.merging(["id": seq]) { $1 }))
    }

    /// Ask once the field that is being written in has saved its text.
    func settled(_ m: J, done: @escaping (Any?, String?) -> Void) {
        NSApp.keyWindow?.makeFirstResponder(nil)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.ask(m, done: done) }
    }

    func take(_ ok: Any?, _ error: String?) {
        if let error { wrong = error; return }
        guard let m = ok as? J else { return }
        conf = m["conf"] as? J ?? [:]
        wrong = m["wrong"] as? String ?? ""
        voices = m["voices"] as? [String] ?? []
        people = m["people"] as? [String] ?? []
        kept = m["kept"] as? [String] ?? []
        efforts = m["efforts"] as? [String: [String]] ?? [:]
        missing = m["missing"] as? [String] ?? []
        file = m["file"] as? String ?? ""
        services = ["openai": m["apis"], "anthropic": m["messages"], "speech": m["speeches"]].mapValues { ($0 as? [[String]]) ?? [] }
        agents = (m["agents"] as? [[Any]] ?? []).compactMap { a in a.count == 3 && a[2] as? Bool == true ? (a[0] as? String ?? "", a[1] as? [String] ?? []) : nil }
        found = m["found"] as? [[String]] ?? []
        about = ["where": m["where"], "heard": m["heard"]].mapValues { ($0 as? [String: String]) ?? [:] }
    }

    func find() {
        servers = nil
        ask(["do": "servers"]) { [weak self] ok, _ in self?.servers = ok as? [J] ?? [] }
        logins()
        ask(["do": "asleep"]) { [weak self] ok, _ in self?.asleep = ok as? [J] ?? [] }
    }

    func logins() { ask(["do": "loggedout"]) { [weak self] ok, _ in self?.loggedout = ok as? [String] ?? [] } }

    func value(_ name: String) -> Any? {
        let p = name.split(separator: ".").map(String.init)
        return p.count == 1 ? conf[name] : (conf[p[0]] as? J)?[p[1]]
    }
    func save(_ name: String, _ v: Any) {
        let before = conf, p = name.split(separator: ".").map(String.init)
        if p.count == 1 { conf[name] = v } else { var t = conf[p[0]] as? J ?? [:]; t[p[1]] = v; conf[p[0]] = t }
        ask(["do": "save", "name": name, "value": v]) { [weak self] ok, error in
            if error != nil { self?.conf = before }
            self?.take(ok, error)
        }
    }
}

private let near = [
    ("claude", "Claude", "your Claude Code login"), ("codex", "ChatGPT", "your Codex login"), ("opencode", "OpenCode", "its own login"),
    ("pi", "Pi", "its own login"), ("local", "Local model", "a server on this Mac"), ("harness", "Another agent", "any that speaks ACP"),
]
private let far = [("openai", "OpenAI API", "or a service like it"), ("anthropic", "Anthropic API", "or a service like it")]
private let speakers = [
    ("here", "This Mac", "nothing leaves it"), ("codex", "ChatGPT", "your Codex login"), ("gemini", "Google", "your Antigravity login"),
    ("openai", "A speech service", "with a key, or your own server"), ("harness", "Another agent", "one that takes sound"),
]
private let homes = ["claude": "https://claude.com/claude-code", "codex": "https://developers.openai.com/codex", "opencode": "https://opencode.ai", "pi": "https://pi.dev"]
private let icons = ["Model": "sparkle", "Listening": "mic", "Acting": "cursorarrow", "You": "person", "Orb": "drop", "Checkup": "checkmark.circle"]
private let efforts = ["": "Its default", "none": "Off", "off": "Off", "minimal": "Minimal", "low": "Low", "medium": "Medium", "high": "High", "xhigh": "Extra high", "max": "Max"]
private func levels(_ store: Store, _ kind: String) -> [(String, String)] { [("", "Its default")] + (store.efforts[kind] ?? []).map { ($0, efforts[$0] ?? $0) } }

struct SettingsView: View {
    let changedKey: () -> Void
    @State var page = "Model"
    @StateObject private var store = Store()
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let c = Palette(scheme)
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 4) {
                LiveOrb().frame(width: 58, height: 58)
                Text("Softfall").font(.system(size: 19, weight: .semibold)).tracking(-0.4).padding(.leading, 10).padding(.bottom, 14)
                ForEach(["Model", "Listening", "Acting", "You", "Orb", "Checkup"], id: \.self) { name in
                    Button { page = name } label: {
                        HStack(spacing: 11) {
                            Image(systemName: icons[name] ?? "circle").font(.system(size: 14, weight: .medium)).frame(width: 18)
                            Text(name).fontWeight(.medium)
                        }.foregroundStyle(page == name ? c.ink : c.quiet).padding(.horizontal, 12).frame(maxWidth: .infinity, minHeight: 40, alignment: .leading)
                            .background(page == name ? c.tab : .clear, in: .rect(cornerRadius: 11, style: .continuous)).contentShape(.rect)
                    }.buttonStyle(.plain).accessibilityAddTraits(page == name ? .isSelected : [])
                }
                Spacer()
            }.padding(.horizontal, 14).padding(.top, 38).frame(width: 208).background(c.rail)
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    if !store.wrong.isEmpty { Text(store.wrong).foregroundStyle(c.warn).font(.system(size: 13)).padding(.bottom, 12) }
                    switch page {
                    case "Model": ModelPage(c: c)
                    case "Listening": ListeningPage(c: c)
                    case "Acting": ActingPage(c: c)
                    case "You": YouPage(c: c)
                    case "Checkup": CheckupPage(c: c)
                    default: OrbPage(c: c, changedKey: changedKey)
                    }
                }.padding(.horizontal, 40).padding(.top, 44).padding(.bottom, 40).frame(maxWidth: 760, alignment: .leading).id(page)
            }.frame(maxWidth: .infinity, alignment: .leading)
        }
        .environmentObject(store).font(.system(size: 14)).foregroundStyle(c.ink).tint(c.accent).background(c.ground).ignoresSafeArea()
        .frame(minWidth: 780, minHeight: 520)
    }
}

// ---- pieces

private struct Head: View {
    let c: Palette, title: String, text: String
    var body: some View {
        Text(title).font(.system(size: 27, weight: .semibold)).tracking(-0.7)
        Text(text).font(.system(size: 13)).foregroundStyle(c.quiet).padding(.top, 5).fixedSize(horizontal: false, vertical: true)
    }
}
private struct Group_: View {
    let c: Palette, name: String
    var body: some View { Text(name).font(.system(size: 13, weight: .semibold)).foregroundStyle(c.accent).padding(.top, 26).padding(.bottom, 2) }
}
private struct Row<V: View>: View {
    let c: Palette, name: String, why: String
    @ViewBuilder let control: V
    var body: some View {
        HStack(spacing: 20) {
            VStack(alignment: .leading, spacing: 2) {
                Text(name).fontWeight(.medium)
                if !why.isEmpty { Text(why).font(.system(size: 13)).foregroundStyle(c.quiet).fixedSize(horizontal: false, vertical: true) }
            }
            Spacer(minLength: 0)
            control
        }.padding(.vertical, 12).overlay(alignment: .bottom) { c.line.frame(height: 1) }
    }
}
private struct Choice: View {
    @EnvironmentObject var store: Store
    let c: Palette, name: String, options: [(String, String)]
    var body: some View {
        let now = store.value(name) as? String ?? ""
        Menu {
            ForEach(options, id: \.0) { o in Button { store.save(name, o.0) } label: { if o.0 == now { Label(o.1, systemImage: "checkmark") } else { Text(o.1) } } }
        } label: {
            HStack(spacing: 8) {
                Text(options.first { $0.0 == now }?.1 ?? now).fontWeight(.medium).lineLimit(1)
                Image(systemName: "chevron.down").font(.system(size: 10, weight: .bold)).foregroundStyle(c.quiet)
            }.padding(.horizontal, 13).frame(minHeight: 34).background(c.lift, in: .rect(cornerRadius: 11, style: .continuous)).contentShape(.rect)
        }.menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
    }
}
private struct Switch: View {
    @EnvironmentObject var store: Store
    let c: Palette, name: String, title: String
    var body: some View { Toggle(title, isOn: Binding { store.value(name) as? Bool ?? false } set: { store.save(name, $0) }).toggleStyle(Toggle_(c: c)).accessibilityLabel(title) }
}
private struct Scale: View {
    @EnvironmentObject var store: Store
    let c: Palette, name: String, range: ClosedRange<Double>, step: Double
    var unit = "", none = "", label = ""
    @State private var held: Double?
    @FocusState private var focused: Bool
    var body: some View {
        let now = held ?? (store.value(name) as? NSNumber)?.doubleValue ?? range.lowerBound, part = min(1, max(0, (now - range.lowerBound) / (range.upperBound - range.lowerBound)))
        let said = !none.isEmpty && now == 0 ? none : now.formatted(.number.precision(.fractionLength(0...2))) + (unit.isEmpty ? "" : " " + unit)
        HStack(spacing: 14) {
            Text(said).font(.system(size: 13)).monospacedDigit().foregroundStyle(c.quiet).frame(width: 62, alignment: .trailing)
            GeometryReader { g in
                ZStack(alignment: .leading) {
                    Capsule().fill(c.line).frame(height: 4)
                    Capsule().fill(c.accent).frame(width: 16 + (g.size.width - 16) * part, height: 4)
                    if focused {
                        Circle().stroke(c.accent.opacity(0.45), lineWidth: 3).frame(width: 22, height: 22).offset(x: (g.size.width - 16) * part - 3)
                    }
                    Circle().fill(c.accent).frame(width: 16, height: 16).offset(x: (g.size.width - 16) * part)
                }.frame(maxHeight: .infinity).contentShape(.rect).gesture(DragGesture(minimumDistance: 0).onChanged { focused = true; held = value($0.location.x, g.size.width) }.onEnded { set(value($0.location.x, g.size.width)) })
            }.frame(width: 180, height: 26)
        }
        .focusable()
        .focused($focused)
        .focusEffectDisabled()
        .onKeyPress { press in
            let big = press.modifiers.contains(.shift) ? 5.0 : 1.0
            switch press.key {
            case .leftArrow, .downArrow:
                nudge(now - step * big)
                return .handled
            case .rightArrow, .upArrow:
                nudge(now + step * big)
                return .handled
            case .pageDown:
                nudge(now - step * 5)
                return .handled
            case .pageUp:
                nudge(now + step * 5)
                return .handled
            case .home:
                nudge(range.lowerBound)
                return .handled
            case .end:
                nudge(range.upperBound)
                return .handled
            default:
                return .ignored
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(label.isEmpty ? name : label)
        .accessibilityValue(said)
        .accessibilityAdjustableAction { nudge(now + ($0 == .increment ? step : -step)) }
    }
    private func nudge(_ raw: Double) {
        let clamped = min(range.upperBound, max(range.lowerBound, raw))
        let snapped = range.lowerBound + ((clamped - range.lowerBound) / step).rounded() * step
        set(min(range.upperBound, max(range.lowerBound, snapped)))
    }
    private func value(_ x: Double, _ w: Double) -> Double { range.lowerBound + (min(1, max(0, (x - 8) / (w - 16))) * (range.upperBound - range.lowerBound) / step).rounded() * step }
    private func set(_ v: Double) { let v = (v * 100).rounded() / 100; held = nil; store.save(name, step >= 1 ? Int(v) : v as Any) }
}
private struct Field: View {
    @EnvironmentObject var store: Store
    let c: Palette, name: String, hint: String
    var width = 250.0, list = false, words = false
    @State private var text = ""
    @FocusState private var on: Bool
    var body: some View {
        TextField(hint, text: $text, prompt: Text(hint).foregroundStyle(c.quiet)).textFieldStyle(.plain).focused($on).padding(.horizontal, 12).frame(width: width, height: 34).background(c.lift, in: .rect(cornerRadius: 11, style: .continuous))
            .overlay { RoundedRectangle(cornerRadius: 11, style: .continuous).stroke(on ? c.accent : .clear, lineWidth: 1.5) }
            .onAppear(perform: read).onChange(of: json(store.value(name) ?? "")) { if !on { read() } }.onSubmit(write).onChange(of: on) { if !on { write() } }.onDisappear { if on { write() } }
    }
    private func read() {
        if let items = store.value(name) as? [String] {
            text = words ? shellJoin(items) : items.joined(separator: ", ")
        } else {
            text = store.value(name) as? String ?? ""
        }
    }
    private func write() {
        let clean = text.trimmingCharacters(in: .whitespaces)
        let new: Any
        if list {
            if words {
                do {
                    new = try shellSplit(text)
                } catch {
                    store.wrong = "I can’t read that: \(error.localizedDescription)"
                    return
                }
            } else {
                new = clean.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
            }
        } else {
            new = clean
        }
        if json(new) != json(store.value(name) ?? "") { store.save(name, new) }
    }
}

/// What few people need, one click away.
private struct Fold<V: View>: View {
    let c: Palette
    @State var open = false
    @ViewBuilder let inside: V
    var body: some View {
        Button { withAnimation(.easeOut(duration: 0.14)) { open.toggle() } } label: {
            HStack(spacing: 7) { Text("Fine tuning"); Image(systemName: "chevron.right").font(.system(size: 9, weight: .bold)).rotationEffect(.degrees(open ? 90 : 0)) }
                .font(.system(size: 13, weight: .medium)).foregroundStyle(c.quiet).padding(.vertical, 8).contentShape(.rect)
        }.buttonStyle(.plain).padding(.top, 18)
        if open { inside }
    }
}
/// How a try went.
private struct Said: View {
    let c: Palette, text: String, state: Bool?
    var body: some View { Text((state == true ? "✓  " : "") + text).font(.system(size: 13)).foregroundStyle(state == nil ? c.quiet : state! ? c.accent : c.warn).fixedSize(horizontal: false, vertical: true) }
}

/// The models an account or a server offers.
private struct Browse: View {
    @EnvironmentObject var store: Store
    let c: Palette, kind: String, name: String
    @State private var names: [String] = []
    @State private var browsing = false
    @State private var note = ""
    @State private var search = ""
    @State private var gen = 0
    var body: some View {
        Button("Browse") {
            gen += 1
            let token = gen
            (browsing, note, names) = (true, "Loading…", [])
            store.settled(["do": "models", "name": kind]) { ok, error in
                guard token == gen else { return }
                names = ok as? [String] ?? []
                note = error ?? (names.isEmpty ? "It lists no models. Type the name instead." : "")
            }
        }.buttonStyle(Plain(c)).popover(isPresented: $browsing) {
            VStack(alignment: .leading, spacing: 8) {
                TextField("Search", text: $search).textFieldStyle(.plain).padding(.horizontal, 12).frame(height: 34).background(c.lift, in: .rect(cornerRadius: 11))
                if !note.isEmpty { Text(note).foregroundStyle(c.quiet).padding(8) }
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(names.filter { search.isEmpty || $0.localizedCaseInsensitiveContains(search) }, id: \.self) { n in
                            Button { store.save(name, n); browsing = false } label: { Text(n).padding(8).frame(maxWidth: .infinity, alignment: .leading).contentShape(.rect) }.buttonStyle(.plain)
                        }
                    }
                }.frame(height: names.isEmpty ? 0 : 260)
            }.padding(12).frame(width: 330).font(.system(size: 14))
        }
    }
}

/// One choice of several, with a dot when it can be used right away.
private struct Tile: View {
    let c: Palette, name: String, about: String, on: Bool
    var ready = false, away = false
    let choose: () -> Void
    var body: some View {
        Button(action: choose) {
            HStack(alignment: .top, spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(name).fontWeight(.medium).foregroundStyle(away ? c.quiet : c.ink)
                    Text(about).font(.system(size: 13)).foregroundStyle(c.quiet).lineLimit(1)
                }
                Spacer(minLength: 0)
                if ready { Circle().fill(c.accent).frame(width: 9, height: 9).padding(.top, 4).help("Ready to use").accessibilityLabel("Ready to use") }
            }.padding(.horizontal, 15).padding(.vertical, 12).frame(maxWidth: .infinity, alignment: .leading).background(on ? c.glow : c.lift, in: .rect(cornerRadius: 15, style: .continuous))
                .overlay { RoundedRectangle(cornerRadius: 15, style: .continuous).stroke(on ? c.accent : .clear, lineWidth: 1.5) }.contentShape(.rect)
        }.buttonStyle(.plain).accessibilityAddTraits(on ? .isSelected : [])
    }
}
private let two = Array(repeating: GridItem(.flexible(), spacing: 10), count: 2)

/// Which service, at which address, with which key.
private struct Service: View {
    @EnvironmentObject var store: Store
    let c: Palette, kind: String
    @FocusState private var typing: Bool
    var body: some View {
        let now = store.value("\(kind).url") as? String ?? "", known = store.services[kind] ?? []
        if !known.isEmpty {
            Row(c: c, name: "Service", why: "Each has its own key and its own models") {
                Menu {
                    ForEach(known, id: \.self) { a in Button { store.settled(["do": "move", "name": kind, "value": a[1]], done: store.take) } label: { if a[1] == now { Label(a[0], systemImage: "checkmark") } else { Text(a[0]) } } }
                    Button("Another address") { typing = true }
                } label: {
                    HStack(spacing: 8) {
                        Text(known.first { $0[1] == now }?[0] ?? "Another address").fontWeight(.medium)
                        Image(systemName: "chevron.down").font(.system(size: 10, weight: .bold)).foregroundStyle(c.quiet)
                    }.padding(.horizontal, 13).frame(minHeight: 34).background(c.lift, in: .rect(cornerRadius: 11, style: .continuous)).contentShape(.rect)
                }.menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
            }
        }
        Row(c: c, name: "Address", why: kind == "local" ? "Empty means the server that runs here" : "") { Field(c: c, name: "\(kind).url", hint: kind == "local" ? "Found by itself" : "https://", width: 320).focused($typing) }
        Key(c: c, kind: kind).id(now)
    }
}

/// The key for an address: whether there is one, where to get one, and a field for it. The key itself is never shown.
private struct Key: View {
    @EnvironmentObject var store: Store
    let c: Palette, kind: String
    @State private var key = ""
    @State private var kept = "Save"
    @State private var now: J = [:]
    @State private var saveReset: DispatchWorkItem?
    var body: some View {
        let there = now["there"] as? Bool ?? false, origin = now["where"] as? String ?? "", page = now["page"] as? String ?? ""
        HStack(spacing: 20) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Key").fontWeight(.medium)
                Text(there ? "✓  " + (origin == "keyring" ? "One is in your keychain" : origin == "key_cmd" ? "From your command" : "From \(origin)") : "Goes into your keychain, never into the settings file." + (page.isEmpty ? " A local server needs none." : ""))
                    .font(.system(size: 13)).foregroundStyle(there ? c.accent : c.quiet).fixedSize(horizontal: false, vertical: true)
                if !there, let url = URL(string: page), !page.isEmpty { Link("Get a key", destination: url).font(.system(size: 13, weight: .medium)).foregroundStyle(c.accent).padding(.top, 3) }
            }
            Spacer(minLength: 0)
            SecureField("Paste it here", text: $key).textFieldStyle(.plain).padding(.horizontal, 12).frame(width: 180, height: 34).background(c.lift, in: .rect(cornerRadius: 11, style: .continuous)).onSubmit(save)
            Button(kept, action: save).buttonStyle(Plain(c, main: kept == "Saved")).padding(.leading, -12)
            if there && origin == "keyring" { Button("Remove") { store.ask(["do": "drop_key", "name": kind]) { _, _ in look(); store.keyRevision += 1 } }.buttonStyle(Plain(c)).padding(.leading, -12) }
        }.padding(.vertical, 12).overlay(alignment: .bottom) { c.line.frame(height: 1) }.onAppear(perform: look).onChange(of: store.keyRevision) { look() }.onDisappear { saveReset?.cancel(); saveReset = nil }
    }
    private func look() { store.ask(["do": "about_key", "name": kind]) { ok, _ in now = ok as? J ?? [:] } }
    private func save() {
        let secret = key.trimmingCharacters(in: .whitespacesAndNewlines)
        key = ""
        guard !secret.isEmpty else { return }
        store.ask(["do": "key", "name": kind, "value": secret]) { ok, _ in
            let saved = ok as? Bool == true
            saveReset?.cancel()
            kept = saved ? "Saved" : "Not saved"
            let reset = DispatchWorkItem { kept = "Save" }
            saveReset = reset
            DispatchQueue.main.asyncAfter(deadline: .now() + (saved ? 2.0 : 3.0), execute: reset)
            look()
            store.keyRevision += 1
        }
    }
}

/// The agents that are here, one click each, and a field for any other command.
private struct Agents: View {
    @EnvironmentObject var store: Store
    let c: Palette, name: String
    var body: some View {
        let now = store.value(name) as? [String] ?? []
        if !store.agents.isEmpty {
            LazyVGrid(columns: two, spacing: 10) {
                ForEach(store.agents, id: \.name) { a in Tile(c: c, name: a.name, about: shellJoin(a.command), on: a.command == now, ready: true) { store.save(name, a.command) } }
            }.padding(.top, 14)
        }
        Row(c: c, name: "Command", why: "What starts the agent in ACP mode") { Field(c: c, name: name, hint: "qwen --acp", list: true, words: true) }
    }
}

/// The model servers that run on this machine.
private struct Servers: View {
    @EnvironmentObject var store: Store
    let c: Palette
    var body: some View {
        let now = store.value("local.url") as? String ?? ""
        VStack(alignment: .leading, spacing: 10) {
            if let found = store.servers {
                if found.isEmpty {
                    let idle = store.asleep.first
                    Text(idle.map { "\($0["name"] as? String ?? "") is installed but does not run. Start it: \($0["start"] as? String ?? "")" } ?? "No model server runs on this Mac. Start Ollama, LM Studio, llama-server or oMLX, then look again.").font(.system(size: 13)).foregroundStyle(c.warn).fixedSize(horizontal: false, vertical: true)
                } else {
                    LazyVGrid(columns: two, spacing: 10) {
                        let best = found.first { $0["model"] as? String ?? "" != "" }
                        tile("Automatic", best.map { "\($0["name"] as? String ?? ""), \($0["model"] as? String ?? "")" } ?? "whichever runs here", "", now)
                        ForEach(found.indices, id: \.self) { i in tile(found[i]["name"] as? String ?? "", about(found[i]), found[i]["url"] as? String ?? "", now) }
                    }
                }
                Button("Look again", action: store.find).buttonStyle(Plain(c))
            } else {
                Text("Looking for model servers…").font(.system(size: 13)).foregroundStyle(c.quiet)
            }
        }.padding(.top, 14).onAppear { if store.servers == nil { store.find() } }
    }
    private func tile(_ name: String, _ about: String, _ url: String, _ now: String) -> some View {
        Tile(c: c, name: name, about: about, on: now == url, ready: true) { store.settled(["do": "move", "name": "local", "value": url], done: store.take) }
    }
    private func about(_ s: J) -> String {
        let models = s["models"] as? [String] ?? []
        return s["locked"] as? Bool == true ? "needs a key" : models.isEmpty ? "no model yet" : models.count == 1 ? models[0] : "\(models.count) models"
    }
}

// ---- pages

/// The model that answers now, and whether it can.
private struct InUse: View {
    @EnvironmentObject var store: Store
    let c: Palette
    @State private var now: J = [:]
    @State private var said = ""
    @State private var well: Bool?
    @State private var busy = false
    var body: some View {
        let good = now["well"] as? Bool ?? true
        HStack(spacing: 18) {
            Canvas { g, size in g.withCGContext { paint($0, CGPoint(x: size.width / 2, y: size.height / 2), Look(r: 15, tint: shade(good ? "done" : "hold"))) } }.frame(width: 56, height: 56).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(now["name"] as? String ?? "Looking …").font(.system(size: 20, weight: .semibold)).tracking(-0.4)
                if said.isEmpty { Text(now["text"] as? String ?? "").font(.system(size: 13)).foregroundStyle(good ? c.quiet : c.warn).fixedSize(horizontal: false, vertical: true) } else { Said(c: c, text: said, state: well) }
            }
            Spacer(minLength: 0)
            if good {
                Button("Try it") {
                    (busy, well, said) = (true, nil, "Asking it to open the calculator…")
                    store.settled(["do": "try"]) { ok, error in (busy, well, said) = (false, error == nil, error ?? ok as? String ?? "") }
                }.buttonStyle(Plain(c, main: true)).disabled(busy)
            }
        }.padding(.horizontal, 22).padding(.vertical, 18).background(c.lift, in: .rect(cornerRadius: 20, style: .continuous)).padding(.top, 20)
            .onAppear(perform: look).onChange(of: json(store.conf)) { said = ""; look() }.onChange(of: store.keyRevision) { said = ""; look() }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in look(); store.logins() }  // they may have logged in meanwhile
    }
    /// A slow answer about an earlier choice must not take the place of the one for the newer.
    private func look() {
        let about = json(store.conf)
        store.ask(["do": "inuse"]) { ok, error in
            guard about == json(store.conf) else { return }
            now = ok as? J ?? ["name": "Model", "well": false, "text": error ?? ""]
        }
    }
}

private struct ModelPage: View {
    @EnvironmentObject var store: Store
    let c: Palette
    var body: some View {
        let now = store.value("planner") as? String ?? "claude", here = near.filter { !store.missing.contains($0.0) } + near.filter { store.missing.contains($0.0) }
        Head(c: c, title: "Model", text: "Plain commands never need one. Everything longer goes to the model you pick here.")
        InUse(c: c)
        Group_(c: c, name: "On this Mac")
        LazyVGrid(columns: two, spacing: 10) {
            ForEach(here, id: \.0) { p in
                let away = store.missing.contains(p.0), out = store.loggedout.contains(p.0)
                Tile(c: c, name: p.1, about: away ? "not installed" : out ? "nobody is logged in" : about(p.0) ?? p.2, on: now == p.0, ready: !away && !out && ready(p.0), away: away) { store.save("planner", p.0) }
            }
        }.padding(.top, 8).onAppear { if store.servers == nil { store.find() } }
        Group_(c: c, name: "With an API key")
        LazyVGrid(columns: two, spacing: 10) {
            ForEach(far, id: \.0) { p in
                let more = (store.services[p.0]?.count ?? 1) - 1, key = store.found.first { $0[1] == p.0 }
                Tile(c: c, name: p.1, about: key.map { "your \($0[2]) is here" } ?? "or \(more) services like it", on: now == p.0) { store.save("planner", p.0) }
            }
        }.padding(.top, 8)
        Group_(c: c, name: (near + far).first { $0.0 == now }?.1 ?? "")
        if store.missing.contains(now), let home = homes[now].flatMap(URL.init) { Link("Get it", destination: home).font(.system(size: 13, weight: .medium)).foregroundStyle(c.accent) }
        if now == "local" { Servers(c: c) }
        VStack(spacing: 0) {
            if now == "harness" { Agents(c: c, name: "harness.command") }
            if ["openai", "anthropic", "local"].contains(now) { Service(c: c, kind: now) }
            Row(c: c, name: "Model", why: "Small models answer faster") {
                Field(c: c, name: "\(now).model", hint: now == "local" ? "The one it has loaded" : ["openai", "anthropic"].contains(now) ? "Choose one" : "Its own quick model")
                Browse(c: c, kind: now, name: "\(now).model")
            }
            Row(c: c, name: "Thinking", why: "More is slower") { Choice(c: c, name: "\(now).effort", options: levels(store, now)) }
        }.id(now)
        Deciding(c: c)
    }
    private func ready(_ name: String) -> Bool { name == "harness" ? !store.agents.isEmpty : name != "local" || store.servers?.contains { $0["model"] as? String ?? "" != "" } == true }
    private func about(_ name: String) -> String? {
        if name == "harness", !store.agents.isEmpty { return store.agents.prefix(2).map(\.name).joined(separator: ", ") + (store.agents.count > 2 ? " and \(store.agents.count - 2) more" : "") }
        guard name == "local" else { return nil }
        if let best = store.servers?.first(where: { $0["model"] as? String ?? "" != "" }) { return "\(best["name"] as? String ?? ""), \(best["model"] as? String ?? "")" }
        return store.asleep.first.map { "\($0["name"] as? String ?? "") is here, but not running" }
    }
}

/// The small model that says pass or hold before the planner is asked.
private struct Deciding: View {
    @EnvironmentObject var store: Store
    let c: Palette
    @State private var said = ""
    @State private var well: Bool?
    @State private var busy = false
    var body: some View {
        let use = store.value("decider.use") as? String ?? "same"
        Group_(c: c, name: "The small model in front")
        Text("It reads your words first and says whether there is anything to do. Only then is the model above asked, which costs far more.").font(.system(size: 13)).foregroundStyle(c.quiet).fixedSize(horizontal: false, vertical: true)
        VStack(spacing: 0) {
            Row(c: c, name: "Which one", why: "The cheapest model of the same account, unless you choose another") { Choice(c: c, name: "decider.use", options: [("same", "The cheapest there"), ("off", "None, always ask"), ("systemone", "A decision model")] + (near + far).map { ($0.0, $0.1) }) }
            if use != "same", use != "off" {
                if use == "harness" { Row(c: c, name: "Command", why: "It must speak the Agent Client Protocol") { Field(c: c, name: "decider.command", hint: "qwen --acp", list: true, words: true) } }
                if ["openai", "anthropic", "local", "systemone"].contains(use) {
                    let direct = store.value("decider.url") as? String ?? ""
                    let url = direct.isEmpty ? (store.value("\(use).url") as? String ?? "") : direct
                    Row(c: c, name: "Address", why: use == "systemone" ? "One that answers at /systemone, such as llama-server" : "Empty means the one set for that model above") { Field(c: c, name: "decider.url", hint: store.value("\(use).url") as? String ?? "http://127.0.0.1:9931/v1", width: 320) }
                    Key(c: c, kind: "decider").id("\(use)|\(url)")
                }
                Row(c: c, name: "Model", why: "The smaller the better") {
                    Field(c: c, name: "decider.model", hint: use == "systemone" ? "The one it serves" : (store.value("\(use).model") as? String).flatMap { $0.isEmpty ? nil : $0 } ?? (use == "local" ? "The one it has loaded" : "Its own quick model"))
                    if use != "systemone" { Browse(c: c, kind: "decider", name: "decider.model") }
                }
                if use != "systemone" { Row(c: c, name: "Thinking", why: "It answers with one word, so little is enough") { Choice(c: c, name: "decider.effort", options: levels(store, use)) } }
            }
        }.id(use).padding(.top, 8)
        if use != "off" {
            HStack(spacing: 16) {
                Button("Try it") {
                    (busy, well, said) = (true, nil, "Asking it three questions…")
                    store.settled(["do": "try", "name": "decider"]) { ok, error in (busy, well, said) = (false, error == nil, error ?? ok as? String ?? "") }
                }.buttonStyle(Plain(c)).disabled(busy)
                Said(c: c, text: said, state: well)
            }.padding(.top, 20)
        }
    }
}

private struct ListeningPage: View {
    @EnvironmentObject var store: Store
    let c: Palette
    @StateObject private var mics = MicList()
    @State private var teaching = false
    @State private var testing = false
    @State private var loud = 0.0
    @State private var heard = "Press Test and say a sentence. Nothing is kept"
    @State private var name = NSFullUserName().split(separator: " ").first.map(String.init) ?? "Me"
    @State private var part: Double?
    @State private var note = ""
    var body: some View {
        let use = store.value("speech.use") as? String ?? "here"
        let currentMic = store.value("voice.microphone") as? String ?? ""
        let micOptions = mics.items.contains(where: { $0.0 == currentMic }) || currentMic.isEmpty ? mics.items : mics.items + [(currentMic, "Disconnected microphone")]
        Head(c: c, title: "Listening", text: "The microphone is on only while the orb is open, and a model on this Mac always hears first.")
        Group_(c: c, name: "Who writes down what you say")
        LazyVGrid(columns: two, spacing: 10) {
            ForEach(speakers, id: \.0) { s in
                let away = s.0 == "codex" && store.missing.contains("codex") || s.0 == "gemini" && !store.agents.contains { $0.name == "Antigravity" }
                Tile(c: c, name: s.1, about: away ? "not installed" : s.2, on: use == s.0, ready: !away && ["here", "codex", "gemini"].contains(s.0), away: away) {
                    if use != s.0 { store.save("speech.use", s.0); if store.value("speech.model") as? String ?? "" != "" { store.save("speech.model", "") } }
                }
            }
        }.padding(.top, 8)
        Text(store.about["heard"]?[use] ?? "").font(.system(size: 13)).foregroundStyle(c.quiet).fixedSize(horizontal: false, vertical: true).padding(.top, 12)
        VStack(spacing: 0) {
            Row(c: c, name: "Model on this Mac", why: "It shows your words while you talk") { Choice(c: c, name: "voice.model", options: store.voices.map { ($0, $0) }) }
            if use != "here" {
                if use == "harness" { Agents(c: c, name: "speech.command") }
                if use == "openai" { Service(c: c, kind: "speech") }
                Row(c: c, name: "Its model", why: "") {
                    let url = store.value("speech.url") as? String, usual = store.services["speech"]?.first { $0[1] == url }?.last ?? ""
                    Field(c: c, name: "speech.model", hint: use != "openai" ? "A good one of that account" : usual.isEmpty ? "Choose one" : usual)
                    Browse(c: c, kind: "speech", name: "speech.model")
                }
                Row(c: c, name: "Language", why: "Such as en or de. Empty means it finds out") { Field(c: c, name: "speech.language", hint: "any", width: 120) }
                Row(c: c, name: "Wait for it", why: "After that the words this Mac heard count") { Scale(c: c, name: "speech.wait", range: 1...30, step: 0.5, unit: "s", label: "Wait for it") }
            }
        }.id(use)
        Row(c: c, name: "Is it hearing me?", why: heard) {
            ZStack(alignment: .leading) { Capsule().fill(c.line); Capsule().fill(c.accent).frame(width: 180 * loud) }.frame(width: 180, height: 5).accessibilityHidden(true)
            Button("Test") { test(use) }.buttonStyle(Plain(c, main: true)).disabled(testing).padding(.leading, 2)
        }
        Row(c: c, name: "Microphone", why: "") { Choice(c: c, name: "voice.microphone", options: micOptions) }.onAppear { mics.refresh() }
        Group_(c: c, name: "Who and when")
        Row(c: c, name: "Answer to", why: "Softfall drops everything else before a model sees it, except right after a request") { Choice(c: c, name: "voice.attention", options: [("smart", "Requests"), ("name", "“Softfall …” only"), ("all", "Every word")]) }
        Row(c: c, name: "Voices it knows", why: "Once it knows one, it ignores strangers. Voice prints stay on this machine.") {
            ForEach(store.people, id: \.self) { p in Button("\(p)  ×") { store.ask(["do": "forget", "name": p], done: store.take) }.buttonStyle(Plain(c)).help("Forget \(p)") }
            Button("Add a voice") { teaching.toggle() }.buttonStyle(Plain(c))
        }
        if teaching {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    TextField("Name", text: $name).textFieldStyle(.plain).padding(.horizontal, 12).frame(width: 200, height: 34).background(c.lift, in: .rect(cornerRadius: 11, style: .continuous))
                    Button("Start") {
                        (part, note) = (0, "")
                        store.ask(["do": "learn", "name": name], progress: { part = $0 }) { ok, error in
                            part = nil
                            if let error { note = error } else { store.take(ok, nil); teaching = false }
                        }
                    }.buttonStyle(Plain(c, main: true)).disabled(part != nil)
                }
                Text(note.isEmpty ? "Press Start and read this aloud, as you normally speak, until the bar is full. Read it again if you run out." : note).font(.system(size: 13)).foregroundStyle(note.isEmpty ? c.quiet : c.warn)
                Text("“The lake was calm this morning, and a thin mist lay over the water. Two boats drifted near the old pier, and somebody was whistling a song I half remembered.”").fontWeight(.medium).lineSpacing(3)
                if let part { GeometryReader { g in ZStack(alignment: .leading) { Capsule().fill(c.line); Capsule().fill(c.accent).frame(width: g.size.width * part) } }.frame(height: 5) }
            }.padding(.vertical, 16)
        }
        Group_(c: c, name: "Timing")
        Row(c: c, name: "Stay with you after a request", why: "Until then everything you say goes straight to the model, as if you had said “Softfall”") { Scale(c: c, name: "voice.follow", range: 0...300, step: 10, unit: "s", none: "Off", label: "Stay with you after a request") }
        Row(c: c, name: "Pause that ends a sentence", why: "Shorter answers sooner, longer lets you think") { Scale(c: c, name: "voice.pause", range: 0.2...1.5, step: 0.05, unit: "s", label: "Pause that ends a sentence") }
        Row(c: c, name: "Pause while I dictate", why: "Time to think in a long text. Twice that in mid-sentence, half of it in other requests") { Scale(c: c, name: "voice.write_pause", range: 0...5, step: 0.1, unit: "s", label: "Pause while I dictate") }
        Fold(c: c) {
            Row(c: c, name: "How alike a voice must sound", why: "From 0 to 1. Higher keeps more strangers out and may miss you") { Scale(c: c, name: "voice.match", range: 0.1...0.6, step: 0.01, label: "How alike a voice must sound") }
            Row(c: c, name: "Processor threads", why: "For speech recognition on this Mac") { Scale(c: c, name: "voice.threads", range: 1...16, step: 1, label: "Processor threads") }
        }
    }
    /// One sentence through the microphone, and what each model made of it.
    private func test(_ use: String) {
        (testing, heard) = (true, "One moment …")
        NSApp.keyWindow?.makeFirstResponder(nil)  // saves what is still being typed
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { hearing(use) }
    }
    private func hearing(_ use: String) {
        store.ask(["do": "heard"], progress: { loud = $0 }, now: { kind, text in heard = kind == "ready" ? "Say something …" : kind == "asking" ? "“\(text)”\nAsking the other one …" : "“\(text)”" }) { ok, error in
            (testing, loud) = (false, 0)
            guard let m = ok as? J else { heard = error ?? ""; return }
            let mine = "“\(m["here"] as? String ?? "")”", there = m["there"] as? String ?? "", why = m["why"] as? String ?? ""
            let took = ((m["took"] as? NSNumber)?.doubleValue ?? 0).formatted(.number.precision(.fractionLength(1)))
            heard = use == "here" ? mine : "This Mac: \(mine)\n\(speakers.first { $0.0 == use }?.1 ?? ""): " + (there.isEmpty ? why.isEmpty ? "It heard nothing." : why : "“\(there)”, after \(took) s")
        }
    }
}

private struct ActingPage: View {
    let c: Palette
    var body: some View {
        Head(c: c, title: "Acting", text: "How soon it starts, and when it waits for you.")
        Group_(c: c, name: "Pace")
        Row(c: c, name: "How fast it moves", why: "Deliberate is easier to follow") { Choice(c: c, name: "behavior.pace", options: [("deliberate", "Deliberate"), ("balanced", "Balanced"), ("fast", "Fast")]) }
        Row(c: c, name: "Start while I talk", why: "Steps that are easy to undo begin before you finish") { Switch(c: c, name: "behavior.start_early", title: "Start while I talk") }
        Row(c: c, name: "See the window", why: "Sends the model a picture of the window you work in") { Switch(c: c, name: "behavior.see", title: "See the window") }
        Group_(c: c, name: "Care")
        Row(c: c, name: "Ask before it closes or deletes", why: "Closing, quitting, deleting and buying need your yes") { Switch(c: c, name: "behavior.ask", title: "Ask before it closes or deletes") }
        Row(c: c, name: "Safe word", why: "Only this lets it go on. Two words are heard best") { Field(c: c, name: "behavior.safe_word", hint: "close it, or yes") }
        Row(c: c, name: "Also ask about", why: "More button words, separated by commas") { Field(c: c, name: "behavior.ask_words", hint: "merge, deploy", list: true) }
        Row(c: c, name: "Wait for my answer", why: "No answer means no") { Scale(c: c, name: "behavior.ask_for", range: 3...30, step: 1, unit: "s", label: "Wait for my answer") }
        Row(c: c, name: "Wait before it sends", why: "Your time to cancel a send or a publish") { Scale(c: c, name: "behavior.hold", range: 0...10, step: 0.5, unit: "s", none: "At once", label: "Wait before it sends") }
        Row(c: c, name: "Also wait on", why: "More button words, separated by commas") { Field(c: c, name: "behavior.hold_words", hint: "share, reply", list: true) }
        Group_(c: c, name: "Other agents")
        Row(c: c, name: "Accept their requests", why: "Lets an agent ask Softfall for something while the orb is open. You see every step") { Switch(c: c, name: "behavior.accept_requests", title: "Accept their requests") }
        Fold(c: c) {
            Row(c: c, name: "Give way to my hands", why: "How long it stays back after you move the mouse or type") { Scale(c: c, name: "behavior.yield_for", range: 0...5, step: 0.1, unit: "s", label: "Give way to my hands") }
            Row(c: c, name: "Give up watching after", why: "For something you asked it to wait for") { Scale(c: c, name: "behavior.watch_for", range: 5...240, step: 5, unit: "min", label: "Give up watching after") }
        }
    }
}

private struct YouPage: View {
    @EnvironmentObject var store: Store
    let c: Palette
    @State private var text = ""
    @FocusState private var on: Bool
    var body: some View {
        Head(c: c, title: "You", text: "What the model should know with every request.")
        Group_(c: c, name: "Your instructions")
        Text("How you like things done, names it should know, what it should never touch.").font(.system(size: 13)).foregroundStyle(c.quiet)
        TextEditor(text: $text).focused($on).scrollContentBackground(.hidden).lineSpacing(3).padding(.horizontal, 9).padding(.vertical, 12).frame(height: 160)
            .background(c.lift, in: .rect(cornerRadius: 13, style: .continuous)).overlay { RoundedRectangle(cornerRadius: 13, style: .continuous).stroke(on ? c.accent : .clear, lineWidth: 1.5) }
            .overlay(alignment: .topLeading) {
                if text.isEmpty { Text("I write in British English. My browser is Firefox. Never touch the folder Taxes.").foregroundStyle(c.quiet).padding(.horizontal, 14).padding(.vertical, 12).allowsHitTesting(false).accessibilityHidden(true) }
            }
            .accessibilityLabel("Your instructions").padding(.top, 12)
            .onAppear(perform: read).onChange(of: store.value("behavior.instructions") as? String) { if !on { read() } }.onChange(of: on) { if !on { write() } }.onDisappear(perform: write)
        Group_(c: c, name: "What it remembers")
        Text("Say “remember that …” and it lands here. It stays on this machine and goes to the model with each request.").font(.system(size: 13)).foregroundStyle(c.quiet).fixedSize(horizontal: false, vertical: true)
        ForEach(store.kept, id: \.self) { line in
            Row(c: c, name: line, why: "") { Button("Forget") { store.ask(["do": "drop", "line": line], done: store.take) }.buttonStyle(Plain(c)) }
        }
        if store.kept.isEmpty { Text("Nothing yet.").foregroundStyle(c.quiet).padding(.top, 14) } else {
            Button("Forget everything") { store.ask(["do": "drop"], done: store.take) }.buttonStyle(Plain(c)).padding(.top, 16)
        }
    }
    private func read() { text = store.value("behavior.instructions") as? String ?? "" }
    private func write() {
        let new = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if let old = store.value("behavior.instructions") as? String, new != old { store.save("behavior.instructions", new) }
    }
}

/// Its colors as they move on screen, with what each one says.
private struct Lights: View {
    let c: Palette
    private let columns = Array(repeating: GridItem(.flexible(), spacing: 0), count: 3)
    private let states: [(String, String)] = [
        ("listening", "Listening"), ("hearing", "Hearing you"), ("thinking", "Thinking"),
        ("acting", "Acting"), ("done", "Done"), ("hold", "Waits for you"),
        ("watching", "Watching"), ("paused", "Paused"), ("muted", "Muted"),
    ]
    var body: some View {
        LazyVGrid(columns: columns, spacing: 14) {
            ForEach(states, id: \.0) { s in
                VStack(spacing: 6) {
                    TimelineView(.animation) { _ in
                        let t = still || s.0 == "muted" ? 0 : CGFloat(CACurrentMediaTime().truncatingRemainder(dividingBy: 1000))
                        let acts = s.0 == "acting"
                        Canvas { g, size in
                            g.withCGContext {
                                paint(
                                    $0,
                                    CGPoint(x: size.width / 2 - (acts ? 7 : 0), y: size.height / 2 - (acts ? 10 : 0)),
                                    Look(
                                        r: 13,
                                        tint: shade(s.0),
                                        level: s.0 == "hearing" ? 0.35 + 0.3 * sin(t * 5) * sin(t * 1.3) : 0,
                                        sharp: acts ? 1 : 0,
                                        t: t,
                                        turn: s.0 == "watching" ? (still ? -.pi / 2 : t * 1.4) : nil,
                                        slash: s.0 == "muted"
                                    )
                                )
                            }
                        }
                    }.frame(height: 60).accessibilityHidden(true)
                    Text(s.1).font(.system(size: 12.5)).foregroundStyle(c.quiet)
                }.frame(maxWidth: .infinity)
            }
        }.padding(.vertical, 18).padding(.horizontal, 8).background(c.lift, in: .rect(cornerRadius: 20, style: .continuous)).padding(.top, 20)
    }
}

private struct HoldKeyPicker: View {
    let c: Palette, changedKey: () -> Void
    @State private var chosen = HoldKey.saved
    var body: some View {
        Menu {
            ForEach(HoldKey.allCases, id: \.self) { option in
                Button {
                    chosen = option
                    HoldKey.saved = option
                    changedKey()
                } label: {
                    if option == chosen { Label(option.label, systemImage: "checkmark") } else { Text(option.label) }
                }
            }
        } label: {
            HStack(spacing: 8) {
                Text(chosen.label).fontWeight(.medium).lineLimit(1)
                Image(systemName: "chevron.down").font(.system(size: 10, weight: .bold)).foregroundStyle(c.quiet)
            }.padding(.horizontal, 13).frame(minHeight: 34).background(c.lift, in: .rect(cornerRadius: 11, style: .continuous)).contentShape(.rect)
        }.menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
    }
}

private struct OrbPage: View {
    let c: Palette, changedKey: () -> Void
    @State private var listening: Any?
    @State private var shown = Shortcut.saved.text
    var body: some View {
        Head(c: c, title: "Orb", text: "A drop of light that says with its color what goes on, and turns into a cursor when it acts.")
        Lights(c: c)
        Group_(c: c, name: "Look")
        Row(c: c, name: "Place", why: "It rests beside your pointer, or at a fixed place on your screen") { Place(c: c) }
        Row(c: c, name: "Say what it is doing", why: "A short line beside the orb, such as “Scrolling down”") { Switch(c: c, name: "orb.captions", title: "Say what it is doing") }
        Row(c: c, name: "Shortcut", why: "Opens and closes the orb") {
            Button(listening == nil ? shown : "Press the new keys") { listening == nil ? record() : end() }.buttonStyle(Plain(c))
        }.onDisappear(perform: end)
        Row(c: c, name: "Hold to talk", why: "Hold a modifier key to speak, or tap it to toggle the orb") {
            HoldKeyPicker(c: c, changedKey: changedKey)
        }
    }
    private func record() {
        listening = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { e in
            let f = e.modifierFlags, mods = (f.contains(.control) ? controlKey : 0) | (f.contains(.option) ? optionKey : 0) | (f.contains(.shift) ? shiftKey : 0) | (f.contains(.command) ? cmdKey : 0)
            if Int(e.keyCode) == kVK_Escape, mods == 0 { end(); return nil }
            guard mods & ~shiftKey != 0, let name = Shortcut.keyName(for: e) else { return nil }
            Shortcut.saved = Shortcut(code: Int(e.keyCode), mods: mods, name: name)
            end()
            changedKey()
            return nil
        }
    }
    private func end() { if let l = listening { NSEvent.removeMonitor(l) }; listening = nil; shown = Shortcut.saved.text }
}

/// Beside the pointer, or one of six places on a small screen.
private struct Place: View {
    @EnvironmentObject var store: Store
    let c: Palette
    var body: some View {
        let now = store.value("orb.position") as? String ?? "pointer"
        VStack(spacing: 8) {
        Button { store.save("orb.position", "pointer") } label: {
            Text("Beside the pointer").fontWeight(.medium).frame(width: 132, height: 34).padding(.horizontal, 8)
                .background(now == "pointer" ? c.accent.opacity(0.14) : c.lift, in: .rect(cornerRadius: 11, style: .continuous))
                .overlay { RoundedRectangle(cornerRadius: 11, style: .continuous).stroke(now == "pointer" ? c.accent : c.line, lineWidth: 1.5) }.contentShape(.rect)
        }.buttonStyle(.plain).accessibilityAddTraits(now == "pointer" ? .isSelected : [])
        VStack(spacing: 22) {
            ForEach(["top", "bottom"], id: \.self) { edge in
                HStack(spacing: 0) {
                    ForEach([edge + "-left", edge, edge + "-right"], id: \.self) { spot in
                        Button { store.save("orb.position", spot) } label: {
                            Circle().fill(spot == now ? c.accent : c.line).frame(width: spot == now ? 14 : 10).frame(width: 44, height: 28).contentShape(.rect)
                        }.buttonStyle(.plain).help(spot.replacingOccurrences(of: "-", with: " ").capitalized).accessibilityLabel(spot.replacingOccurrences(of: "-", with: " ")).accessibilityAddTraits(spot == now ? .isSelected : [])
                    }
                }
            }
        }.padding(8).background(c.lift, in: .rect(cornerRadius: 13, style: .continuous)).overlay { RoundedRectangle(cornerRadius: 13, style: .continuous).stroke(c.line, lineWidth: 1.5) }
        }
    }
}

/// What Softfall needs here, and the settings file itself.
private struct CheckupPage: View {
    @EnvironmentObject var store: Store
    let c: Palette
    @State private var note = "Looking …"
    @State private var sure = false
    @State private var perms = [Allowed.hands, Allowed.eyes, Allowed.ears]
    var body: some View {
        Head(c: c, title: "Checkup", text: "What Softfall needs on this Mac, and what to do when something is missing.")
        VStack(spacing: 0) {
            if store.checks.isEmpty { Text(note).foregroundStyle(c.quiet).frame(maxWidth: .infinity, alignment: .leading) } else {
                one("Control", perms[0] ? "good" : "bad", perms[0] ? "It may click, type and scroll." : "macOS does not let it click and type.", perms[0] ? "" : "Switch Softfall on under Accessibility in System Settings.", allow: perms[0] ? nil : { Allowed.askHands() })
                one("Sight", perms[1] ? "good" : "bad", perms[1] ? "It may look at the window you work in." : "macOS does not let it see your windows.", perms[1] ? "" : "Switch Softfall on under Screen Recording in System Settings.", allow: perms[1] ? nil : { Allowed.askEyes() })
                one("Microphone", perms[2] ? "good" : "bad", perms[2] ? "It may hear you while the orb is open." : "macOS does not let it hear you.", perms[2] ? "" : "Switch Softfall on under Microphone in System Settings.", allow: perms[2] ? nil : { Allowed.askEars { DispatchQueue.main.async { refreshPerms() } } })
            }
            ForEach(store.checks, id: \.self) { m in one(m["name"] ?? "", m["state"] ?? "", m["text"] ?? "", m["fix"] ?? "") }
        }.padding(.top, 14)
            .onAppear {
                refreshPerms()
                store.ask(["do": "checks"]) { ok, error in store.checks = ok as? [[String: String]] ?? []; note = error ?? "" }
            }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in refreshPerms() }
        Group_(c: c, name: "The settings file")
        Text("Everything here is in \((store.file as NSString).abbreviatingWithTildeInPath). You can edit it yourself, and an open orb follows at once. A new file says at every line what it does.").font(.system(size: 13)).foregroundStyle(c.quiet).fixedSize(horizontal: false, vertical: true)
        HStack(spacing: 8) {
            Button("Open the file") {
                store.ask(["do": "file"]) { ok, _ in
                    guard let path = ok as? String else { return }
                    let url = URL(filePath: path)
                    if !NSWorkspace.shared.open(url) {
                        NSWorkspace.shared.open([url], withApplicationAt: URL(filePath: "/System/Applications/TextEdit.app"), configuration: NSWorkspace.OpenConfiguration(), completionHandler: nil)
                    }
                }
            }.buttonStyle(Plain(c))
            Button(sure ? "Put every setting back?" : "Start over") {
                if sure { store.ask(["do": "reset"], done: store.take) } else { DispatchQueue.main.asyncAfter(deadline: .now() + 5) { sure = false } }
                sure.toggle()
            }.buttonStyle(Plain(c))
        }.padding(.top, 14)
        Text("Softfall \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""), \(Bundle.main.object(forInfoDictionaryKey: "SoftfallBuild") as? String ?? "")").font(.system(size: 13)).foregroundStyle(c.quiet).padding(.top, 24)
    }
    private func refreshPerms() { perms = [Allowed.hands, Allowed.eyes, Allowed.ears] }
    private func one(_ name: String, _ state: String, _ text: String, _ fix: String, allow: (() -> Void)? = nil) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 16) {
            Circle().fill(state == "good" ? c.accent : state == "bad" ? c.warn : c.quiet).frame(width: 9, height: 9)
            VStack(alignment: .leading, spacing: 2) {
                Text(name).fontWeight(.medium)
                Text(text).font(.system(size: 13)).foregroundStyle(c.quiet).fixedSize(horizontal: false, vertical: true)
                if !fix.isEmpty { Text(fix).font(.system(size: 13)).textSelection(.enabled).fixedSize(horizontal: false, vertical: true).padding(.horizontal, 11).padding(.vertical, 6).background(c.lift, in: .rect(cornerRadius: 9, style: .continuous)).padding(.top, 5) }
            }
            Spacer(minLength: 0)
            if let allow { Button("Allow", action: allow).buttonStyle(Plain(c)) }
        }.padding(.vertical, 12).overlay(alignment: .bottom) { c.line.frame(height: 1) }
    }
}
