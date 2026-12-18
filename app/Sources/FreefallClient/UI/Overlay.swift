import AppKit
import SwiftUI

/// Transparent panel covering one screen at screen-saver level. Click-through
/// everywhere except over the island and the small close buttons:
/// `OverlayController` turns mouse events on only while the pointer is over
/// one. Never activates the app. `sharingType = .none` keeps it out of ScreenCaptureKit unless the
/// user lets the model see the overlay.
final class OverlayPanel: NSPanel {
    let displayID: CGDirectDisplayID

    init(screen: NSScreen, displayID: CGDirectDisplayID) {
        self.displayID = displayID
        super.init(contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        level = .screenSaver
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        ignoresMouseEvents = true
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        becomesKeyOnlyIfNeeded = true
        collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        sharingType = .none
        setFrame(screen.frame, display: false)
    }
    /// Drive mode lets clicks through this window only while it ignores mouse events.
    override var ignoresMouseEvents: Bool {
        didSet { OwnWindows.set(windowNumber, ignoresMouseEvents: ignoresMouseEvents) }
    }
    /// Only while the user types a task, or answers a review: at any other time
    /// AppKit could hand the keyboard to one of these panels when another closes,
    /// and the agent's own typing would land here.
    var takesKeys = false
    override var canBecomeKey: Bool { takesKeys }
    override var canBecomeMain: Bool { false }
}

struct PillFrameKey: PreferenceKey {
    static var defaultValue: CGRect = .null
    static func reduce(value: inout CGRect, nextValue: () -> CGRect) {
        let n = nextValue()
        if !n.isNull { value = n }
    }
}

struct ControlFrameKey: PreferenceKey {
    static var defaultValue: [CGRect] = []
    static func reduce(value: inout [CGRect], nextValue: () -> [CGRect]) { value += nextValue() }
}

/// Everything drawn on one screen: ink and its close buttons, notes, the
/// agent's pointer, and the island at the top centre.
struct OverlayRootView: View {
    @ObservedObject var model: BuddyModel
    /// Quartz origin of this screen (global points, top-left).
    let origin: CGPoint
    let size: CGSize
    /// Height of the menu bar (and notch) on this screen.
    var topInset: CGFloat = 0
    /// The camera housing, in this screen's points (top-left origin); nil without a notch.
    var notch: CGRect?

    func local(_ p: CGPoint) -> CGPoint { CGPoint(x: p.x - origin.x, y: p.y - origin.y) }
    private var key: String { "\(Int(origin.x)),\(Int(origin.y))" }

    var body: some View {
        let pose = model.pose
        let tip = local(pose.tip)
        let onThisScreen = CGRect(origin: .zero, size: size).insetBy(dx: -60, dy: -60).contains(tip)
        ZStack(alignment: .topLeading) {
            Color.clear
            if !model.ink.isEmpty {
                InkLayer(inks: model.ink, origin: origin, time: pose.time)
                InkControls(model: model, origin: origin, size: size, time: pose.time, notesTop: topInset + 12)
            }
            if model.visible && onThisScreen {
                if model.pointerShown {
                    let h = BuddyView.hotspot, d = BuddyView.size
                    BuddyView(state: model.state, pressed: model.ripple.map { pose.time - $0.time < 0.12 } ?? false, time: pose.time)
                        .position(x: tip.x - h.x + d / 2, y: tip.y - h.y + d / 2)
                    if model.holding {
                        CloseChip(label: "Dismiss pointer") { model.releaseHold() }
                            .position(x: tip.x + 24, y: tip.y + 22)  // below right of the arrow
                    }
                }
                island
            }
            if let b = model.bubble, b.style == .say, CGRect(origin: .zero, size: size).contains(local(model.sayPointer)) {
                let leftSide = local(model.sayPointer).x > size.width / 2
                ReplyPill(bubble: b, time: pose.time)
                    .frame(width: size.width - 48, height: size.height - 40, alignment: leftSide ? .bottomLeading : .bottomTrailing)
                    .offset(x: 24, y: 0)
                    .allowsHitTesting(false)
                    .transition(.opacity)
            }
        }
        .coordinateSpace(name: "overlay")
        .frame(width: size.width, height: size.height)
        .onPreferenceChange(PillFrameKey.self) { r in
            model.pillRect = r.isNull ? nil : r.offsetBy(dx: origin.x, dy: origin.y)
        }
        .onPreferenceChange(ControlFrameKey.self) { rects in
            model.setControlRects(rects.map { $0.offsetBy(dx: origin.x, dy: origin.y) }, screen: key)
        }
        .accessibilityHidden(model.confirm == nil && !model.composing)
    }

    /// Clicks reach the island only while it shows something.
    private var islandActive: Bool {
        model.state != .idle || model.composing || model.confirm != nil || model.bubble != nil || model.inCall
    }

    /// Flush with the top edge, centred on the notch (or the screen).
    private var island: some View {
        Island(model: model, time: model.pose.time, notch: notch?.size)
            .background(GeometryReader { g in
                Color.clear.preference(key: PillFrameKey.self, value: islandActive ? g.frame(in: .named("overlay")) : .null)
            })
            .fixedSize()
            .frame(width: size.width, alignment: .top)
            .offset(x: (notch?.midX ?? size.width / 2) - size.width / 2)
    }
}

/// The small X by a drawing: a plain black dot with a white X and the same
/// thin white edge as the pointer, so it reads on any background.
struct CloseChip: View {
    var label = "Dismiss"
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: "xmark")
                .font(.system(size: 7, weight: .bold))
                .foregroundStyle(.white)
                .frame(width: 16, height: 16)
                .background(Circle().fill(.black))
                .overlay(Circle().stroke(.white, lineWidth: 1))
                .contentShape(Circle().inset(by: -4))
        }
        .buttonStyle(.plain)
        .background(GeometryReader { g in
            Color.clear.preference(key: ControlFrameKey.self, value: [g.frame(in: .named("overlay")).insetBy(dx: -4, dy: -4)])
        })
        .help(label)
        .accessibilityLabel(label)
    }
}

/// A close button on each drawing (one per mark and its note) and the
/// notes themselves, stacked at the right edge.
struct InkControls: View {
    @ObservedObject var model: BuddyModel
    let origin: CGPoint
    let size: CGSize
    let time: Double
    /// Notes start just below the menu bar.
    var notesTop: CGFloat = 76

    struct Item: Identifiable {
        let id: UUID
        let point: CGPoint
        let opacity: Double
    }

    var items: [Item] {
        var seen = Set<UUID>()
        var out: [Item] = []
        let screen = CGRect(origin: .zero, size: size)
        for ink in model.ink where ink.dismissable && ink.shape != "sticky" && time >= ink.start {
            if let g = ink.group {
                if seen.contains(g) { continue }
                seen.insert(g)
            }
            var r = ink.rect.offsetBy(dx: -origin.x, dy: -origin.y)
            if let e = ink.end { r = r.union(CGRect(origin: CGPoint(x: e.x - origin.x, y: e.y - origin.y), size: .zero)) }
            guard screen.intersects(r.insetBy(dx: -2, dy: -2)) else { continue }
            let p = CGPoint(x: min(max(r.minX - 6, 12), size.width - 12), y: min(max(r.minY - 6, 12), size.height - 12))
            out.append(Item(id: ink.id, point: p, opacity: ink.opacity(at: time)))
        }
        return out
    }

    var notes: [BuddyModel.Ink] {
        model.ink.filter { ink in
            ink.shape == "sticky" && time >= ink.start
                && CGRect(origin: .zero, size: size).contains(ink.rect.origin.applying(.init(translationX: -origin.x, y: -origin.y)))
        }
    }

    var body: some View {
        ZStack(alignment: .topLeading) {
            Color.clear.allowsHitTesting(false)
            ForEach(items) { item in
                CloseChip(label: "Dismiss drawing") { model.dismissInk(item.id) }
                    .opacity(item.opacity)
                    .position(item.point)
            }
            VStack(alignment: .trailing, spacing: 8) {
                ForEach(notes) { note in
                    StickyNote(text: note.text ?? "", grown: note.drawn(at: time)) { model.dismissInk(note.id) }
                        .opacity(note.opacity(at: time))
                }
            }
            .frame(width: size.width - 16, alignment: .topTrailing)
            .padding(.top, notesTop)
        }
        .frame(width: size.width, height: size.height, alignment: .topLeading)
    }
}

/// A plain white note at the right edge: black text, a hairline edge, and a
/// small grey X inside its top-right corner.
struct StickyNote: View {
    let text: String
    let grown: Double
    let close: () -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Text(text)
                .font(.system(size: 13))
                .foregroundStyle(Color.black)
                .lineSpacing(2)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button(action: close) {
                Image(systemName: "xmark")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(Color(white: 0.45))
                    .frame(width: 14, height: 14)
                    .contentShape(Rectangle().inset(by: -4))
            }
            .buttonStyle(.plain)
            .background(GeometryReader { g in
                Color.clear.preference(key: ControlFrameKey.self, value: [g.frame(in: .named("overlay")).insetBy(dx: -4, dy: -4)])
            })
            .help("Dismiss note")
            .accessibilityLabel("Dismiss note")
        }
        .frame(width: 232)
        .padding(.leading, 12)
        .padding(.trailing, 8)
        .padding(.vertical, 10)
        .background(RoundedRectangle(cornerRadius: 8, style: .continuous).fill(Color.white))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).stroke(Color.black.opacity(0.18), lineWidth: 0.5))
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Note: \(text)")
    }
}

/// All ink on one screen, drawn in one canvas with one plain pen
/// (`Theme.Palette.pointer`), thin and without glow or fill. Shapes are
/// clipped to their `clip` rects (the target app's windows); labels are not,
/// so a label next to a window edge stays readable.
struct InkLayer: View {
    let inks: [BuddyModel.Ink]
    let origin: CGPoint
    let time: Double

    var body: some View {
        Canvas { ctx, size in
            for ink in inks where time >= ink.start {
                var c = ctx
                c.opacity = ink.opacity(at: time) * (ink.stroke.isEmpty ? ink.drawn(at: time) : 1)
                let r = ink.rect.offsetBy(dx: -origin.x, dy: -origin.y)
                let pen = Theme.Palette.pointer
                if !ink.stroke.isEmpty {
                    Self.stroke(&c, ink, origin: origin, upTo: ink.drawn(at: time))
                    continue
                }
                if ink.shape == "sticky" { continue }  // drawn as a view, with its close button
                if let clip = ink.clip, ink.shape != "label" {
                    var p = Path()
                    for w in clip { p.addRect(w.offsetBy(dx: -origin.x, dy: -origin.y)) }
                    c.clip(to: p)
                }
                switch ink.shape {
                case "circle":
                    c.stroke(Path(ellipseIn: r), with: .color(pen), lineWidth: 2.5)
                case "highlight":
                    c.stroke(Path(roundedRect: r.insetBy(dx: -3, dy: -3), cornerRadius: 5), with: .color(pen), lineWidth: 2.5)
                case "arrow":
                    guard let e = ink.end else { continue }
                    Self.arrow(&c, from: r.origin, to: CGPoint(x: e.x - origin.x, y: e.y - origin.y), color: pen)
                case "label":
                    Self.label(&c, ink.text ?? "", near: r, size: size)
                case "text":
                    c.draw(c.resolve(Text(ink.text ?? "").font(Theme.Typography.headline).foregroundColor(pen)),
                           at: CGPoint(x: r.midX, y: r.midY))
                default:  // rect (inspect)
                    c.stroke(Path(roundedRect: r, cornerRadius: 5), with: .color(pen),
                             style: StrokeStyle(lineWidth: 1.5, dash: [6, 4]))
                }
            }
        }
        .allowsHitTesting(false)
    }

    /// A plain pen line, drawn up to `u` of its length.
    static func stroke(_ c: inout GraphicsContext, _ ink: BuddyModel.Ink, origin: CGPoint, upTo u: Double) {
        guard u > 0, ink.stroke.count > 1 else { return }
        var p = Path()
        p.addLines(ink.stroke.map { CGPoint(x: $0.x - origin.x, y: $0.y - origin.y) })
        c.stroke(p.trimmedPath(from: 0, to: u), with: .color(Theme.Palette.pointer),
                 style: StrokeStyle(lineWidth: 2.5, lineCap: .round, lineJoin: .round))
    }

    static func arrow(_ c: inout GraphicsContext, from a: CGPoint, to b: CGPoint, color: Color) {
        let angle = atan2(b.y - a.y, b.x - a.x), head: CGFloat = 14
        var line = Path()
        line.move(to: a)
        line.addLine(to: CGPoint(x: b.x - cos(angle) * head * 0.6, y: b.y - sin(angle) * head * 0.6))
        c.stroke(line, with: .color(color), style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
        var tip = Path()
        tip.move(to: b)
        tip.addLine(to: CGPoint(x: b.x - cos(angle - .pi / 7) * head, y: b.y - sin(angle - .pi / 7) * head))
        tip.addLine(to: CGPoint(x: b.x - cos(angle + .pi / 7) * head, y: b.y - sin(angle + .pi / 7) * head))
        tip.closeSubpath()
        c.fill(tip, with: .color(color))
    }

    /// A plain white note below the target (above it near the bottom edge),
    /// black text, kept on screen.
    static func label(_ c: inout GraphicsContext, _ text: String, near r: CGRect, size: CGSize) {
        guard !text.isEmpty else { return }
        let t = c.resolve(Text(text).font(.system(size: 13)).foregroundColor(.black))
        let m = t.measure(in: CGSize(width: 260, height: 60))
        let w = m.width + 20, h = m.height + 12
        let below = r.maxY + 10 + h < size.height
        let x = min(max(8, r.midX - w / 2), size.width - w - 8)
        let y = below ? r.maxY + 10 : r.minY - 10 - h
        let box = CGRect(x: x, y: y, width: w, height: h)
        let note = Path(roundedRect: box, cornerRadius: 6, style: .continuous)
        c.fill(note, with: .color(.white))
        c.stroke(note, with: .color(.black.opacity(0.18)), lineWidth: 0.5)
        c.draw(t, in: box.insetBy(dx: 10, dy: 6))
    }
}

/// Owns the overlay windows and steps the model at 60 Hz.
public final class OverlayController {
    public let model: BuddyModel
    var panels: [OverlayPanel] = []
    var timer: Timer?
    var observer: NSObjectProtocol?

    public init(model: BuddyModel = BuddyModel()) {
        self.model = model
    }

    public func show() {
        #if DEBUG
        if let dir = ProcessInfo.processInfo.environment["FREEFALL_UI_SNAPSHOTS"] {
            MainActor.assumeIsolated { UISnapshots.renderAll(to: dir) }
            exit(0)
        }
        #endif
        rebuild()
        model.onComposing = { [weak self] on in self?.takeKeyboard(on) }
        timer?.invalidate()
        let t = Timer(timeInterval: 1.0 / 60, repeats: true) { [weak self] _ in self?.step() }
        RunLoop.main.add(t, forMode: .common)
        timer = t
        if observer == nil {
            observer = NotificationCenter.default.addObserver(
                forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
            ) { [weak self] _ in self?.rebuild() }
        }
    }

    /// Typing goes to the island while its field is open, without activating
    /// this app: the user's app stays the active one and gets its keys back.
    func takeKeyboard(_ on: Bool) {
        let here = NSScreen.screens.firstIndex { NSMouseInRect(NSEvent.mouseLocation, $0.frame, false) } ?? 0
        guard panels.indices.contains(here) else { return }
        if on {
            if let app = NSWorkspace.shared.frontmostApplication, app.processIdentifier != getpid() { before = app }
            panels[here].takesKeys = true
            panels[here].makeKeyAndOrderFront(nil)
            focusField(in: panels[here])
        } else {
            giveBack()
        }
    }

    /// The app that had the keyboard before the panel took it.
    private var before: NSRunningApplication?

    /// No panel keeps the keyboard: it goes back to the app the user was in.
    func giveBack() {
        let held = panels.contains { $0.isKeyWindow }
        for p in panels {
            p.takesKeys = false
            if p.isKeyWindow {
                p.makeFirstResponder(nil)
                p.resignKey()
                p.orderOut(nil)
                p.orderFrontRegardless()
            }
        }
        guard held, let app = before ?? NSWorkspace.shared.frontmostApplication, app.processIdentifier != getpid() else { return }
        AXUIElementSetAttributeValue(AXUIElementCreateApplication(app.processIdentifier), kAXFrontmostAttribute as CFString, kCFBooleanTrue)
    }

    /// SwiftUI's focus request is lost when the panel opens a second time, and
    /// keys without a focused field would go nowhere or to the app behind. So
    /// the field is made first responder here, as soon as it is in the window.
    private func focusField(in panel: NSPanel, tries: Int = 30) {
        guard model.composing, tries > 0 else { return }
        func find(_ v: NSView?) -> NSTextField? {
            guard let v else { return nil }
            if let t = v as? NSTextField, t.isEditable { return t }
            for s in v.subviews { if let t = find(s) { return t } }
            return nil
        }
        if let field = find(panel.contentView), panel.isKeyWindow {
            if field.currentEditor() == nil { panel.makeFirstResponder(field) }
            if field.currentEditor() != nil { return }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.01) { [weak self, weak panel] in
            guard let self, let panel else { return }
            self.focusField(in: panel, tries: tries - 1)
        }
    }

    public func hide() {
        timer?.invalidate()
        timer = nil
        panels.forEach { $0.orderOut(nil) }
        OwnWindows.setTakingClicks([])
    }

    /// Let the model see the overlay: include it in screen capture.
    public func setVisibleToCapture(_ on: Bool) {
        visibleToCapture = on
        panels.forEach { $0.sharingType = on ? .readOnly : .none }
    }

    /// True when the user lets the model see the overlay: then anything on the
    /// island can reach the model through a frame.
    public private(set) var visibleToCapture = false

    /// Window numbers to exclude from capture by id (belt and braces).
    public var windowNumbers: [Int] { panels.map(\.windowNumber) }

    func rebuild() {
        for p in panels {
            p.orderOut(nil)
            OwnWindows.set(p.windowNumber, ignoresMouseEvents: false)  // the number may go to another window of ours
        }
        panels = NSScreen.screens.map { screen in
            let id = (screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value ?? CGMainDisplayID()
            let p = OverlayPanel(screen: screen, displayID: id)
            let b = CGDisplayBounds(id)
            let host = NSHostingView(rootView: OverlayRootView(model: model, origin: b.origin, size: b.size,
                                                              topInset: max(24, screen.frame.maxY - screen.visibleFrame.maxY),
                                                              notch: Self.notch(of: screen)))
            p.contentView = host
            p.orderFrontRegardless()
            OwnWindows.set(p.windowNumber, ignoresMouseEvents: p.ignoresMouseEvents)
            return p
        }
    }

    /// The camera housing in the screen's own points (top-left origin), from
    /// the safe area and the two unobscured areas either side of it.
    static func notch(of screen: NSScreen) -> CGRect? {
        let h = screen.safeAreaInsets.top
        guard h > 0, let l = screen.auxiliaryTopLeftArea, let r = screen.auxiliaryTopRightArea else { return nil }
        let w = screen.frame.width - l.width - r.width
        guard w > 0 else { return nil }
        return CGRect(x: l.width, y: 0, width: w, height: h)
    }

    func step() {
        let pointer = Displays.pointer
        model.advance(pointer: pointer)
        // Clicks pass through except over the island.
        let pill = model.pillRect?.insetBy(dx: -2, dy: -2)
        // The island takes clicks once the pointer reaches it, so drive mode
        // treats it as a window on top even while the panel lets clicks through.
        OwnWindows.setTakingClicks((pill.map { [$0] } ?? []) + model.controlRects)
        let overPill = (pill?.contains(pointer) ?? false) || model.controlRects.contains { $0.contains(pointer) }
        // Return and Esc answer a review on the island; otherwise the keyboard is never this app's.
        let keys = model.composing || model.confirm != nil
        if !keys, panels.contains(where: { $0.takesKeys || $0.isKeyWindow }) { giveBack() }
        if keys, model.confirm != nil, !model.composing { for p in panels { p.takesKeys = true } }
        for p in panels where p.ignoresMouseEvents == overPill {
            p.ignoresMouseEvents = !overPill
        }
    }
}
