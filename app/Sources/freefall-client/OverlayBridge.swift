import AppKit
import Carbon
import FreefallClient

/// `freefall-client overlay`: the pointer and status panel for a brain that
/// runs without the app (the command line). One JSON object per line on stdin:
///
///   {"label": "Working", "detail": "Pressing Equals"}   {"fly": [x, y]}
///   {"confirm": "id", "summary": "Press Send?", "seconds": 30}
///   {"say": "text"}   {"error": "text"}   {"done": true}
///
/// Points are Quartz global points. Writes `stop` on stdout when the user
/// presses Stop and `answer ID yes|no` to a confirmation.
/// With --hotkey, Control-Option-Space opens a text field and what the user
/// enters comes out as `task ["text"]`. Leaves shortly after stdin closes. Posts no input.
enum OverlayBridge {
    static var keep: OverlayController?
    static var hotkey: Hotkey?

    static func run(_ args: Args) {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let overlay = OverlayController()
        overlay.show()
        if args.flags.contains("sheet") { overlay.setVisibleToCapture(true) }  // review screenshots only
        overlay.model.onStop = {
            FileHandle.standardOutput.write(Data("stop\n".utf8))
        }
        overlay.model.onConfirm = { id, ok in
            FileHandle.standardOutput.write(Data("answer \(id) \(ok ? "yes" : "no")\n".utf8))
        }
        keep = overlay
        if args.flags.contains("hotkey") {
            overlay.model.onSubmit = { text in
                guard let d = try? JSONSerialization.data(withJSONObject: [text]) else { return }
                FileHandle.standardOutput.write(Data("task ".utf8) + d + Data("\n".utf8))
            }
            let m = overlay.model
            hotkey = Hotkey(keyCode: UInt32(kVK_Space), modifiers: UInt32(controlKey | optionKey),
                            down: { m.compose(!m.composing) }, up: {})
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
        if d["compose"] as? Bool == true { m.compose(true) }
        if let label = d["label"] as? String { m.setLabel(label, detail: d["detail"] as? String) }
        if let p = d["fly"] as? [Double], p.count == 2 { m.fly(to: CGPoint(x: p[0], y: p[1])) }
        if let id = d["confirm"] as? String {
            m.requestConfirm(id: id, summary: d["summary"] as? String ?? "Go on?", countdown: d["seconds"] as? Double ?? 30)
        }
        if let text = d["say"] as? String { m.say(text) }
        if let text = d["error"] as? String { m.showError(text) }
        if d["done"] as? Bool == true { m.set(state: .done) }
    }
}
