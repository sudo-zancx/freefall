import AppKit
import Carbon
import FreefallClient
import SwiftUI

/// `freefall-client overlay`: the pointer and the island for a brain that
/// runs without the app (the command line). One JSON object per line on stdin:
///
///   {"label": "Working", "detail": "Pressing Equals"}   {"fly": [x, y]}
///   {"confirm": "id", "summary": "Press Send?", "seconds": 30}
///   {"mark": "circle", "rect": [x, y, w, h], "text": "note"}   {"sticky": "text"}   {"clear": true}
///   {"say": "text"}   {"error": "text"}   {"done": true}
///
/// Points are Quartz global points. Writes `stop` on stdout when the user
/// presses Stop and `answer ID yes|no` to a confirmation. Inbound `mode` and
/// `pace` fields are accepted and ignored: there are no switches for them.
/// With --hotkey, Control-Option-Space, Control-Shift-Space (keyboards whose
/// Alt is not Option) or the menu bar icon opens a text field and what the user
/// enters comes out as `task ["text"]`. The microphone button starts a call:
/// `call on|off`, `voice on|off` as somebody speaks and pauses, and what is said as `said ["text"]` (FREEFALL_CALL_FILE: from an audio file, for tests). Leaves shortly after stdin closes. Posts no input.
enum OverlayBridge {
    static var keep: OverlayController?
    static var hotkeys: [Hotkey] = []
    static var menuBar: MenuBarIcon?
    static var voice: AnyObject?

    static func emit(_ word: String, _ text: String) {
        guard let d = try? JSONSerialization.data(withJSONObject: [text]) else { return }
        FileHandle.standardOutput.write(Data("\(word) ".utf8) + d + Data("\n".utf8))
    }

    @MainActor static func setCall(_ on: Bool, model m: BuddyModel, file: URL?) {
        guard #available(macOS 26.0, *) else {
            if on { m.call(false); m.showError("Calls need macOS 26") }
            return
        }
        if !on { (voice as? VoiceCall)?.stop(); voice = nil; return }
        let v = VoiceCall()
        v.onHeard = { m.transcript($0); emit("hearing", $0) }
        v.onSaid = { emit("said", $0) }
        if ProcessInfo.processInfo.environment["FREEFALL_HEAR_AUDIO"] == "1" { v.onSound = { emit("sound", $0.path) } }
        v.onVoice = { FileHandle.standardOutput.write(Data("voice \($0 ? "on" : "off")\n".utf8)) }
        v.onLevel = { m.setMicLevel($0) }
        v.onEnd = { why in
            FileHandle.standardOutput.write(Data("call off\n".utf8))
            if let why { voice = nil; m.call(false); m.showError("No call"); m.say(why) }
        }
        voice = v
        FileHandle.standardOutput.write(Data("call on\n".utf8))
        v.start(file: file)
    }

    static func run(_ args: Args) {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let overlay = OverlayController()
        overlay.show()
        // Load the better speech model now, in the background, so the first call has it.
        if #available(macOS 26.0, *), ProcessInfo.processInfo.environment["FREEFALL_PARAKEET"] != "0" {
            Task.detached(priority: .utility) { await Parakeet.shared.load() }
        }
        // Review screenshots, or filming a demo: the island shows in screen recordings, and so in
        // what the model sees too. Off otherwise, so the model never reads its own island.
        if args.flags.contains("sheet") || args.flags.contains("recordable") { overlay.setVisibleToCapture(true) }
        overlay.model.onStop = {
            FileHandle.standardOutput.write(Data("stop\n".utf8))
        }
        overlay.model.onConfirm = { id, ok in
            FileHandle.standardOutput.write(Data("answer \(id) \(ok ? "yes" : "no")\n".utf8))
        }
        keep = overlay
        overlay.model.onComposeChange = { on in FileHandle.standardOutput.write(Data("compose \(on ? "on" : "off")\n".utf8)) }
        if args.flags.contains("hotkey") {
            overlay.model.onSubmit = { text in
                emit("task", text)
            }
            let file = ProcessInfo.processInfo.environment["FREEFALL_CALL_FILE"].map { URL(fileURLWithPath: $0) }
            overlay.model.onCall = { on in DispatchQueue.main.async { MainActor.assumeIsolated { setCall(on, model: overlay.model, file: file) } } }
            let m = overlay.model
            let toggle = { m.compose(!m.composing) }
            hotkeys = [controlKey | optionKey, controlKey | shiftKey].map {
                Hotkey(keyCode: UInt32(kVK_Space), modifiers: UInt32($0), down: toggle, up: {})
            }
            menuBar = MenuBarIcon(onClick: toggle, inCall: { m.inCall }, onCall: { m.call(!m.inCall) })
        }
        Thread.detachNewThread {
            while let line = readLine() {
                guard let d = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any] else { continue }
                DispatchQueue.main.async { apply(d, to: overlay.model) }
            }
            DispatchQueue.main.async {
                // Let the last words be read, then go.
                let linger = overlay.model.bubble == nil ? 1.2 : 5.0
                DispatchQueue.main.asyncAfter(deadline: .now() + linger) { exit(0) }
            }
        }
        app.run()
    }

    static func apply(_ d: [String: Any], to m: BuddyModel) {
        if let on = d["compose"] as? Bool { m.compose(on) }
        if let on = d["call"] as? Bool { m.call(on) }
        m.applySettings(d)  // `mode` / `pace`: accepted, ignored
        if let label = d["label"] as? String { m.setLabel(label, detail: d["detail"] as? String) }
        if let p = d["fly"] as? [Double], p.count == 2 {
            let to = CGPoint(x: p[0], y: p[1])
            if let s = d["seconds"] as? Double { m.reach(to: to, seconds: s, click: d["click"] as? Bool ?? true) } else { m.fly(to: to) }
        }
        if let kind = d["mark"] as? String, let r = d["rect"] as? [Double], r.count == 4 {
            m.mark(kind, around: CGRect(x: r[0], y: r[1], width: r[2], height: r[3]), note: d["text"] as? String ?? "")
        }
        if let text = d["sticky"] as? String { m.sticky(text) }
        if d["clear"] as? Bool == true { m.clearInk() }
        if let id = d["confirm"] as? String {
            m.requestConfirm(id: id, summary: d["summary"] as? String ?? "Go on?", countdown: d["seconds"] as? Double ?? 30)
        }
        if let text = d["say"] as? String { m.say(text) }
        if let text = d["error"] as? String { m.showError(text) }
        if d["done"] as? Bool == true { m.set(state: .done); m.retireInk() }
    }
}

/// The pointer glyph in the menu bar: a click opens the text field, a right
/// click offers a call and Quit.
final class MenuBarIcon: NSObject {
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let onClick: () -> Void
    private let inCall: () -> Bool
    private let onCall: () -> Void

    init(onClick: @escaping () -> Void, inCall: @escaping () -> Bool, onCall: @escaping () -> Void) {
        self.onClick = onClick
        self.inCall = inCall
        self.onCall = onCall
        super.init()
        let image = NSImage(size: NSSize(width: 18, height: 18), flipped: true) { rect in
            guard let c = NSGraphicsContext.current?.cgContext else { return false }
            c.addPath(PointerShape().path(in: rect.insetBy(dx: 1, dy: 1)).cgPath)
            c.setFillColor(.black)
            c.fillPath()
            return true
        }
        image.isTemplate = true
        item.button?.image = image
        item.button?.toolTip = "Ask anything"
        item.button?.setAccessibilityLabel("Ask anything")
        item.button?.target = self
        item.button?.action = #selector(clicked)
        item.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
    }

    @objc private func clicked() {
        if NSApp.currentEvent?.type == .rightMouseUp {
            let menu = NSMenu()
            menu.addItem(withTitle: inCall() ? "Hang Up" : "Start a Call", action: #selector(call), keyEquivalent: "").target = self
            menu.addItem(.separator())
            menu.addItem(withTitle: "Quit", action: #selector(quit), keyEquivalent: "").target = self
            menu.popUp(positioning: nil, at: NSPoint(x: 0, y: (item.button?.bounds.height ?? 22) + 4), in: item.button)
        } else {
            DispatchQueue.main.async(execute: onClick)  // after the menu bar has let go of the click
        }
    }

    @objc private func call() { DispatchQueue.main.async(execute: onCall) }
    @objc private func quit() { exit(0) }
}
