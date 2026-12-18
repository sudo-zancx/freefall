import AppKit
import Combine
import QuartzCore
import SwiftUI

/// State of the companion and everything around it (label pill, bubble,
/// confirmation pill, ink). Positions are Quartz global points. Advanced at
/// 60 Hz by `OverlayController`; views read `pose` and the published fields.
public final class BuddyModel: ObservableObject {
    public struct Pose: Equatable {
        public var tip: CGPoint = .zero
        public var tilt: Double = 0
        public var scale: Double = 1
        public var breath: Double = 0  // 0...1
        public var trail: [TrailDot] = []
        public var shake: CGFloat = 0
        public var time: Double = 0
    }

    public struct TrailDot: Equatable, Identifiable {
        public var id: Int
        public var point: CGPoint
        public var size: CGFloat
        public var alpha: Double
    }

    public struct Bubble: Equatable {
        public enum Style: Equatable { case transcript, say }
        public var text: String
        public var style: Style
        public var start: Double
        /// Characters visible at `time` (type-on 22 ms per char, capped 0.9 s).
        public func visible(at time: Double) -> Int {
            guard style == .say else { return text.count }
            let per = min(0.022, 0.9 / Double(max(1, text.count)))
            return min(text.count, max(0, Int((time - start) / per)))
        }
        public func expired(at time: Double) -> Bool {
            guard style == .say else { return false }
            let typed = min(0.9, 0.022 * Double(text.count))
            let words = Double(text.split(separator: " ").count)
            return time > start + typed + 3 + Self.secondsPerWord * words + Theme.Duration.slow
        }
        /// Reading time: an answer of 50 words stays about 18 seconds.
        static let secondsPerWord = 0.3
        public func opacity(at time: Double) -> Double {
            guard style == .say else { return 1 }
            let typed = min(0.9, 0.022 * Double(text.count))
            let words = Double(text.split(separator: " ").count)
            let fadeStart = start + typed + 3 + Self.secondsPerWord * words
            return time < fadeStart ? 1 : max(0, 1 - (time - fadeStart) / Theme.Duration.slow)
        }
    }

    public struct Confirm: Equatable {
        public var id: String
        public var summary: String
        public var total: Double
        public var start: Double
        public var pausedFor: Double = 0
        public var hoverStart: Double?
        public func remaining(at time: Double) -> Double {
            let paused = pausedFor + (hoverStart.map { time - $0 } ?? 0)
            return max(0, total - (time - start - paused))
        }
    }

    /// A drawing on the overlay. Shapes: circle, rect (inspect), highlight,
    /// arrow (from `rect.origin` to `end`), label (a bubble next to `rect`),
    /// text. Fades out over its last `fade` seconds.
    public struct Ink: Identifiable, Equatable {
        public var id = UUID()
        public var shape: String
        public var rect: CGRect  // global points
        public var color: Color
        public var until: Double
        public var text: String?
        /// Arrow head, global points.
        public var end: CGPoint?
        /// Draw only inside these rects (the target app's windows, global
        /// points); nil draws anywhere.
        public var clip: [CGRect]?
        /// A hand-drawn line (global points), drawn over `drawTime` seconds from `start`.
        public var stroke: [CGPoint] = []
        public var start: Double = 0
        public var drawTime: Double = 0
        public func drawn(at t: Double) -> Double {
            guard drawTime > 0 else { return 1 }
            let u = min(1, max(0, (t - start) / drawTime))
            return u * u * (3 - 2 * u)
        }
        public var fade: Double = 0.8
        /// Inks drawn together (a mark and its note) share a group and are
        /// dismissed together.
        public var group: UUID?
        /// Shown with a close button: anything that stays up long enough to be in the way.
        public var dismissable: Bool { shape != "rect" && shape != "text" }

        public func opacity(at t: Double) -> Double {
            guard fade > 0 else { return t < until ? 1 : 0 }
            return max(0, min(1, (until - t) / fade))
        }
    }

    /// How long Guide ink and points stay up (seconds), fading at the end.
    public static let guideInkSeconds = 6.0

    /// Act: Freefall clicks and types. Guide: it only points and draws.
    public enum Mode: String, CaseIterable, Sendable {
        case act, guide
        public var title: String { self == .act ? "Act" : "Guide" }
        public var symbol: String { self == .act ? "cursorarrow.click.2" : "hand.point.up.left" }
    }

    /// How quickly it moves between steps.
    public enum Pace: String, CaseIterable, Sendable {
        case deliberate, balanced, fast
        public var title: String { rawValue.prefix(1).uppercased() + rawValue.dropFirst() }
    }

    /// Where the panel sits along the top of the screen.
    public enum Dock: String, CaseIterable, Sendable { case leading, center, trailing }

    @Published public private(set) var mode: Mode = .act
    @Published public private(set) var pace: Pace = .balanced
    /// The user changed the mode or pace in the panel (not when the brain reports it).
    public var onModeChange: ((Mode) -> Void)?
    public var onPaceChange: ((Pace) -> Void)?

    public func setMode(_ m: Mode, fromUser: Bool = false) {
        guard m != mode else { return }
        mode = m
        if fromUser { onModeChange?(m) }
    }

    public func setPace(_ p: Pace, fromUser: Bool = false) {
        guard p != pace else { return }
        pace = p
        if fromUser { onPaceChange?(p) }
    }

    /// Optional inbound fields that show the brain's current settings:
    /// `{"mode": "act"|"guide"}` and `{"pace": "deliberate"|"balanced"|"fast"}`.
    public func applySettings(_ d: [String: Any]) {
        if let m = (d["mode"] as? String).flatMap(Mode.init(rawValue:)) { setMode(m) }
        if let p = (d["pace"] as? String).flatMap(Pace.init(rawValue:)) { setPace(p) }
    }

    /// The panel is folded into a small orb (its X). A question unfolds it.
    @Published public var minimised = false
    @Published public var dock: Dock = Dock(rawValue: UserDefaults.standard.string(forKey: "FreefallPanelDock") ?? "") ?? .center {
        didSet { UserDefaults.standard.set(dock.rawValue, forKey: "FreefallPanelDock") }
    }
    /// The user is dragging the panel: it keeps the mouse until they let go.
    public var dragging = false
    /// Close buttons on screen (global points), so clicks reach them.
    public var controlRects: [CGRect] { controlsByScreen.values.flatMap { $0 } }
    private var controlsByScreen: [String: [CGRect]] = [:]
    func setControlRects(_ rects: [CGRect], screen: String) { controlsByScreen[screen] = rects }

    /// The user closed one drawing (and the note that came with it).
    public func dismissInk(_ id: UUID) {
        guard let i = ink.first(where: { $0.id == id }) else { return }
        ink.removeAll { $0.id == id || (i.group != nil && $0.group == i.group) }
    }

    /// The user closed a Guide point: the orb stops holding there.
    public func releaseHold() {
        holdUntil = nil
        velocity = .zero
    }
    #if DEBUG
    /// Snapshots: put the orb somewhere without a flight.
    func place(_ p: CGPoint) {
        pose.tip = p
        recent.removeAll()
    }
    #endif

    /// The orb is holding at a Guide point.
    public var holding: Bool { holdUntil.map { $0 > pose.time } ?? false }

    @Published public var state: BuddyState = .idle
    @Published public var labelText: String = ""
    /// A live status line under the label (the protocol's optional `detail`),
    /// for example "waiting for the model, 3 s". Empty when there is none.
    @Published public private(set) var detail: String = ""
    /// When `labelText` last changed, so the panel can stream a new step in.
    public private(set) var labelStart: Double = 0
    @Published public private(set) var pose = Pose()
    @Published public var bubble: Bubble?
    @Published public var confirm: Confirm?
    @Published public var micLevel: Double = 0
    @Published public var ink: [Ink] = []
    @Published public var visible = true
    @Published public private(set) var burstStart: Double?
    @Published public private(set) var ripple: (point: CGPoint, time: Double)? {
        didSet {}
    }

    /// Off: the pointer is Freefall's own. It stays where it last acted and
    /// never trails the user's.
    public var followPointer = false
    /// The panel's text field is open; `draft` is what is in it.
    @Published public private(set) var composing = false
    @Published public var draft = ""
    public var onSubmit: ((String) -> Void)?
    /// On a call the microphone is open and the panel stays up.
    @Published public private(set) var inCall = false
    public var onCall: ((Bool) -> Void)?
    public func call(_ on: Bool) {
        guard on != inCall else { return }
        inCall = on
        if on { compose(false); if state != .working { pose.tip = Displays.pointer } }
        if !on { setMicLevel(0); if bubble?.style == .transcript { bubble = nil } }
        onCall?(on)
    }
    /// Keyboard focus for the panel, set by the overlay that owns the windows.
    var onComposing: ((Bool) -> Void)?
    /// The text field opened or closed (for the brain: while it is open the user is typing to Freefall).
    public var onComposeChange: ((Bool) -> Void)?

    /// Open or close the text field, on the screen the user's pointer is on.
    public func compose(_ on: Bool) {
        guard on != composing else { return }
        if on { pose.tip = Displays.pointer; flight = nil; bubble = nil }
        composing = on
        onComposing?(on)
        onComposeChange?(on)
    }

    func submit() {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        draft = ""
        compose(false)
        set(state: .thinking)
        onSubmit?(text)
    }
    /// The pointer is on screen only while there is something to show with it.
    public var pointerShown: Bool { state == .working || state == .waiting || flight != nil || hasActed && state == .thinking || holdUntil != nil }
    /// True once this task has moved the pointer.
    public private(set) var hasActed = false
    /// Global frame of the visible pill (for click routing), set by the view.
    public var pillRect: CGRect?
    public var onStop: (() -> Void)?
    public var onConfirm: ((String, Bool) -> Void)?

    var flight: Flight?
    var landing: [(Double, () -> Void)] = []
    var velocity = CGPoint.zero
    var lastAdvance: Double = 0
    var lastStateChange: Double = 0
    var errorStart: Double?
    var stateReset: Double?
    var rawLevel: Double = 0
    /// Where the tip has been lately (global points, time): the fading trail.
    var recent: [(point: CGPoint, time: Double)] = []
    var trailSerial = 0

    public init() {
        let p = Displays.pointer
        pose.tip = CGPoint(x: p.x + Theme.Buddy.restOffset.width, y: p.y + Theme.Buddy.restOffset.height)
    }

    public static var now: Double { CACurrentMediaTime() }

    // MARK: - Commands from the session

    public func setLabel(_ label: String, detail: String? = nil) {
        let s = BuddyState(label: label)
        let d = (detail ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        // Working: the step itself is the title. Otherwise the detail is a status line under the label.
        if s == .working {
            set(state: s, text: String((d.isEmpty ? label : d).prefix(80)))
        } else {
            set(state: s, text: s == .idle ? "" : label, detail: String(d.prefix(80)))
        }
    }

    public func set(state s: BuddyState, text: String? = nil, detail: String = "") {
        let changed = s != state
        state = s
        let newText = text ?? s.word
        if newText != labelText { labelStart = Self.now }
        labelText = newText
        if self.detail != detail { self.detail = detail }
        if changed {
            lastStateChange = Self.now
            Announcer.shared.announce("Freefall is \(labelText.isEmpty ? "idle" : labelText)")
        }
        // What the user said has been understood once work starts.
        if bubble?.style == .transcript, s != .listening, s != .thinking { bubble = nil }
        errorStart = s == .error ? Self.now : nil
        if s == .done { burstStart = Self.now }
        if s == .idle || s == .done { hasActed = false }
        stateReset = (s == .error || s == .done) ? Self.now + 4 : nil
        if s != .waiting, let c = confirm {
            // Never drop a pending confirmation silently: the brain is blocked
            // on the reply. Leaving the waiting state answers no.
            confirm = nil
            onConfirm?(c.id, false)
        }
    }

    public func showError(_ text: String) { set(state: .error, text: String(text.prefix(60))) }

    public func say(_ text: String) { bubble = Bubble(text: text, style: .say, start: Self.now) }
    public func transcript(_ text: String) { bubble = Bubble(text: text, style: .transcript, start: Self.now) }

    public func requestConfirm(id: String, summary: String, countdown: Double) {
        confirm = Confirm(id: id, summary: summary, total: max(1, countdown), start: Self.now)
        minimised = false  // a question is never folded away
        set(state: .waiting, text: "Waiting for you")
        Announcer.shared.announce("Freefall wants to \(summary.lowercased()) in \(Int(countdown)) seconds", high: true)
    }

    public func answerConfirm(_ approved: Bool) {
        guard let c = confirm else { return }
        confirm = nil
        onConfirm?(c.id, approved)
        set(state: approved ? .working : .idle)
    }

    public func hoverConfirm(_ inside: Bool) {
        guard var c = confirm else { return }
        let t = Self.now
        if inside, c.hoverStart == nil { c.hoverStart = t }
        if !inside, let h = c.hoverStart { c.pausedFor += t - h; c.hoverStart = nil }
        confirm = c
    }

    public func setMicLevel(_ level: Double) { rawLevel = min(1, max(0, level)) }

    public func draw(_ i: Ink) {
        ink.append(i)
        if ink.count > 24 { ink.removeFirst(ink.count - 24) }
    }

    /// Draw around `r` by hand, the pointer tracing the line.
    public func mark(_ kind: String, around r: CGRect, note: String) {
        let t = Self.now, seconds = kind == "underline" ? 0.28 : 0.42
        let from = pose.tip
        let line = Strokes.make(kind, around: r, from: from)
        guard let first = line.first else { return }
        let reach = Theme.Motion.reduce ? 0 : min(0.3, 0.1 + Double(hypot(first.x - from.x, first.y - from.y)) / 4000)
        hasActed = true
        if reach > 0 {
            flight = Flight.reach(from: from, to: first, at: t, seconds: reach, bend: Double.random(in: -1...1))
            quiet = true
        }
        let box = line.reduce(CGRect(origin: first, size: .zero)) { $0.union(CGRect(origin: $1, size: .zero)) }
        let group = UUID()
        var i = Ink(shape: kind, rect: box, color: Theme.Palette.pointer, until: t + 14, text: nil)
        i.group = group
        i.stroke = line
        i.start = t + reach
        i.drawTime = Theme.Motion.reduce ? 0 : seconds
        draw(i)
        if !note.isEmpty {
            var l = Ink(shape: "label", rect: box, color: Theme.Palette.pointer, until: t + 14, text: note)
            l.group = group
            l.start = t + reach + seconds * 0.8
            l.drawTime = 0.18
            draw(l)
        }
    }

    /// A paper note on the screen the pointer is on; new ones go below.
    public func sticky(_ text: String) {
        let t = Self.now
        var i = Ink(shape: "sticky", rect: CGRect(origin: pose.tip, size: .zero), color: .yellow, until: .infinity, text: text)
        i.start = t
        i.drawTime = Theme.Motion.reduce ? 0 : 0.22
        stickies += 1
        if ink.filter({ $0.shape == "sticky" }).count >= 4, let old = ink.firstIndex(where: { $0.shape == "sticky" }) { ink.remove(at: old) }
        draw(i)
    }
    private var stickies = 0

    /// The task is over: notes and marks stay long enough to be read.
    public func retireInk(after seconds: Double = 12) {
        let t = Self.now
        for k in ink.indices where ink[k].until > t + seconds { ink[k].until = t + seconds }
    }

    /// `clear`, and Esc: every drawing goes at once.
    public func clearInk() {
        if !ink.isEmpty { ink.removeAll() }
        holdUntil = nil
    }

    /// While set and in the future, the companion stays where it landed
    /// instead of following the pointer (a Guide point).
    public private(set) var holdUntil: Double?

    /// Guide: fly to a target and stay there for `hold` seconds. The user's
    /// real pointer never moves: only the overlay does.
    public func point(to target: CGPoint, hold: Double = BuddyModel.guideInkSeconds) {
        fly(to: target)
        holdUntil = Self.now + hold + (flight?.duration ?? 0)
    }

    /// Fly the tip to a global point; `then` runs 50 ms after landing (the click).
    public func fly(to target: CGPoint, then: (() -> Void)? = nil) {
        let t = Self.now
        holdUntil = nil
        hasActed = true
        quiet = false
        if Theme.Motion.reduce {
            pose.tip = target
            flight = nil
            if let then { landing.append((t + 0.15, then)) }
            return
        }
        flight = Flight.plan(from: pose.tip, to: target, at: t)
        if let then, let f = flight { landing.append((f.startTime + f.duration, then)) }
    }

    /// Async variant for the executor: returns once the Drop has landed.
    public func flyAndLand(to target: CGPoint) async {
        await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
            DispatchQueue.main.async { self.fly(to: target) { c.resume() } }
        }
    }

    /// Move like a hand, for `seconds`. `click`: a press lands with it.
    public func reach(to target: CGPoint, seconds: Double, click: Bool) {
        guard !Theme.Motion.reduce else { return fly(to: target) }
        holdUntil = nil
        hasActed = true
        quiet = !click
        flight = Flight.reach(from: pose.tip, to: target, at: Self.now, seconds: seconds, bend: Double.random(in: -1...1))
    }
    /// The flight under way ends without a click.
    private var quiet = false

    public func clickRipple(at p: CGPoint) { ripple = (p, Self.now) }

    // MARK: - Frame step

    public func advance(pointer: CGPoint, now t: Double = BuddyModel.now) {
        let dt = lastAdvance == 0 ? 1.0 / 60 : min(0.05, t - lastAdvance)
        lastAdvance = t
        var p = pose
        p.time = t
        // mic level: 40 ms attack, 180 ms release
        let tau = rawLevel > micLevel ? 0.04 : 0.18
        let lv = micLevel + (rawLevel - micLevel) * (1 - exp(-dt / tau))
        if abs(lv - micLevel) > 0.002 { micLevel = lv }

        if let f = flight {
            let pz = f.pose(at: t)
            p.tip = pz.point
            p.tilt = pz.tilt
            p.scale = pz.scale
            if f.finished(at: t) {
                flight = nil
                p.tilt = 0
                p.scale = 1
                if !quiet { clickRipple(at: f.end) }
                quiet = false
            }
        } else if let i = ink.last(where: { !$0.stroke.isEmpty && t >= $0.start && t < $0.start + $0.drawTime }) {
            p.tip = Strokes.point(on: i.stroke, at: i.drawn(at: t))  // the pen
        } else if followPointer && state != .working && state != .waiting && !(holdUntil.map { t < $0 } ?? false) {
            // Critically-damped-ish spring toward pointer + rest offset.
            let target = CGPoint(x: pointer.x + Theme.Buddy.restOffset.width, y: pointer.y + Theme.Buddy.restOffset.height)
            let k = 120.0, damp = 2 * sqrt(k) * 0.72
            let ax = k * (target.x - p.tip.x) - damp * velocity.x
            let ay = k * (target.y - p.tip.y) - damp * velocity.y
            velocity = CGPoint(x: velocity.x + ax * dt, y: velocity.y + ay * dt)
            p.tip = CGPoint(x: p.tip.x + velocity.x * dt, y: p.tip.y + velocity.y * dt)
        }
        // landing callbacks
        if !landing.isEmpty {
            let due = landing.filter { $0.0 <= t }
            landing.removeAll { $0.0 <= t }
            due.forEach { $0.1() }
        }
        // idle breathing 2 s after the last state change
        if !Theme.Motion.reduce, flight == nil, t - lastStateChange > 2 {
            p.breath = (1 - cos(2 * .pi * (t - lastStateChange - 2) / Theme.Buddy.breathPeriod)) / 2
        } else {
            p.breath = 0
        }
        // error shake: 3 cycles, 6 pt, 0.4 s
        if let e = errorStart, t - e < 0.4, !Theme.Motion.reduce {
            p.shake = 6 * sin((t - e) / 0.4 * 3 * 2 * .pi) * (1 - (t - e) / 0.4)
        } else {
            p.shake = 0
        }
        p.trail = trail(after: p.tip, at: t)
        if let r = stateReset, t > r { stateReset = nil; set(state: .idle, text: "") }
        if let b = bubble, b.expired(at: t) { bubble = nil }
        if let c = confirm, c.remaining(at: t) <= 0 { answerConfirm(false) }  // time-out means no
        if ink.contains(where: { $0.until < t }) { ink.removeAll { $0.until < t } }
        if let h = holdUntil, t >= h { holdUntil = nil; velocity = .zero }
        if let r = ripple, t - r.time > 0.6 { ripple = nil }
        if let b = burstStart, t - b > 0.7 { burstStart = nil }
        pose = p
    }

    /// The last fifth of a second of the tip's path, oldest first, fading with age.
    /// Jumps (Reduce Motion, a new screen) leave no streak.
    func trail(after tip: CGPoint, at t: Double) -> [TrailDot] {
        let life = 0.2
        if Theme.Motion.reduce { recent.removeAll(); return [] }
        if let last = recent.last {
            let d = hypot(tip.x - last.point.x, tip.y - last.point.y)
            if d > 900 { recent.removeAll() }
            if d > 0.5 || recent.isEmpty { recent.append((tip, t)) }
        } else {
            recent.append((tip, t))
        }
        recent.removeAll { t - $0.time > life }
        guard recent.count > 1 else { return [] }
        return recent.map { r in
            trailSerial &+= 1
            let k = max(0, 1 - (t - r.time) / life)
            return TrailDot(id: trailSerial, point: r.point, size: CGFloat(2 + 5 * k), alpha: k * k)
        }
    }
}

/// Lines as a hand draws them: a circle that overshoots its start, an
/// underline with a little sway, an arrow with its head.
public enum Strokes {
    public static func make(_ kind: String, around r: CGRect, from: CGPoint) -> [CGPoint] {
        switch kind {
        case "underline":
            let y = r.maxY + 3, sway = Double.random(in: 1...2.5)
            return (0...24).map { k in
                let u = Double(k) / 24
                return CGPoint(x: r.minX - 3 + (r.width + 6) * u, y: y + sin(u * .pi * 1.3) * sway - u)
            }
        case "arrow":
            let side: CGFloat = r.minX > 120 ? -1 : 1
            let tip = CGPoint(x: side < 0 ? r.minX - 6 : r.maxX + 6, y: r.midY)
            let tail = CGPoint(x: tip.x + side * 78, y: tip.y + 46)
            let mid = CGPoint(x: tip.x + side * 50, y: tip.y + 4)
            var line = (0...20).map { k -> CGPoint in
                let u = Double(k) / 20, a = (1 - u) * (1 - u), b = 2 * (1 - u) * u, c = u * u
                return CGPoint(x: a * tail.x + b * mid.x + c * tip.x, y: a * tail.y + b * mid.y + c * tip.y)
            }
            line += [CGPoint(x: tip.x + side * 14, y: tip.y - 9), tip, CGPoint(x: tip.x + side * 13, y: tip.y + 11)]
            return line
        case "highlight":
            let b = r.insetBy(dx: -4, dy: -3)
            return [CGPoint(x: b.minX, y: b.minY), CGPoint(x: b.maxX, y: b.minY), CGPoint(x: b.maxX, y: b.maxY),
                    CGPoint(x: b.minX, y: b.maxY), CGPoint(x: b.minX, y: b.minY)]
        default:
            let rx = r.width / 2 + max(9, r.width * 0.07), ry = r.height / 2 + max(8, r.height * 0.22)
            let start = Double.random(in: -2.5 ... -2.0), wobble = Double.random(in: 0...6)
            return (0...64).map { k in
                let u = Double(k) / 64, a = start + u * 2 * .pi * 1.07
                let g = 1 + 0.018 * sin(a * 2 + wobble) + 0.035 * u
                return CGPoint(x: r.midX + cos(a) * rx * g, y: r.midY + sin(a) * ry * g)
            }
        }
    }

    /// The point a fraction `u` of the way along the line.
    public static func point(on line: [CGPoint], at u: Double) -> CGPoint {
        guard line.count > 1 else { return line.first ?? .zero }
        let at = min(max(u, 0), 1) * Double(line.count - 1), k = min(Int(at), line.count - 2), f = at - Double(k)
        return CGPoint(x: line[k].x + (line[k + 1].x - line[k].x) * f, y: line[k].y + (line[k + 1].y - line[k].y) * f)
    }
}

/// VoiceOver announcements, throttled to one per 1.5 s (high priority skips the throttle).
public final class Announcer {
    public static let shared = Announcer()
    var last: Double = 0
    public func announce(_ text: String, high: Bool = false) {
        let t = CACurrentMediaTime()
        guard high || t - last > 1.5 else { return }
        last = t
        let priority: NSAccessibilityPriorityLevel = high ? .high : .medium
        NSAccessibility.post(element: NSApp as Any, notification: .announcementRequested,
                             userInfo: [.announcement: text, .priority: priority.rawValue])
    }
}
