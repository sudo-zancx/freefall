import AppKit
import SwiftUI

/// Transparent panel covering one screen at screen-saver level. Click-through
/// everywhere except over a pill (stop, cancel, now): `OverlayController`
/// turns mouse events on only while the pointer is over one. Never activates
/// Freefall. `sharingType = .none` keeps it out of ScreenCaptureKit unless the
/// user lets the model see Freefall.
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
    /// Only while the user types to Freefall, or answers it: at any other time
    /// AppKit could hand the keyboard to one of these panels when another closes,
    /// and Freefall's own typing would land in Freefall.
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
/// click ripple, Freefall's orb with its trail, and the status panel.
struct OverlayRootView: View {
    @ObservedObject var model: BuddyModel
    /// Quartz origin of this screen (global points, top-left).
    let origin: CGPoint
    let size: CGSize
    /// Height of the menu bar (and notch) on this screen.
    var topInset: CGFloat = 0
    @State private var drag: CGSize = .zero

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
                InkControls(model: model, origin: origin, size: size, time: pose.time, notesTop: topInset + 84)
            }
            if let r = model.ripple {
                let k = min(1, max(0, (pose.time - r.time) / 0.42))
                ZStack {
                    Circle().fill(Theme.Palette.orbGlow.opacity(0.25 * (1 - k)))
                        .frame(width: 26, height: 26).scaleEffect(0.5 + 0.7 * k)
                    Circle().stroke(Theme.Palette.orbGlow, lineWidth: 2)
                        .frame(width: 26, height: 26).scaleEffect(0.4 + 1.1 * k)
                        .opacity(0.8 * (1 - k))
                }
                .position(local(r.point))
                .allowsHitTesting(false)
            }
            if model.visible && onThisScreen {
                if model.pointerShown {
                    OrbTrail(dots: pose.trail, origin: origin)
                    BuddyView(state: model.state, pressed: model.ripple.map { pose.time - $0.time < 0.09 } ?? false, time: pose.time)
                        .position(x: tip.x + pose.shake, y: tip.y)
                        .transition(.opacity)
                    if model.holding {
                        CloseChip(label: "Dismiss pointer") { model.releaseHold() }
                            .position(x: tip.x - 20, y: tip.y - 20)
                            .transition(.opacity)
                    }
                }
                panel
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

    private var alignment: Alignment {
        switch model.dock {
        case .leading: return .topLeading
        case .center: return .top
        case .trailing: return .topTrailing
        }
    }

    /// The panel, docked at the top: centre or either corner. Dragging it
    /// follows the pointer; letting go snaps it to the nearest of the three.
    private var panel: some View {
        StatusPanel(model: model, time: model.pose.time)
            .background(GeometryReader { g in
                Color.clear.preference(key: PillFrameKey.self, value: g.frame(in: .named("overlay")))
            })
            .offset(drag)
            .simultaneousGesture(
                DragGesture(minimumDistance: 4, coordinateSpace: .named("overlay"))
                    .onChanged { v in
                        model.dragging = true
                        drag = v.translation
                    }
                    .onEnded { v in
                        let x = v.location.x
                        let dock: BuddyModel.Dock = x < size.width / 3 ? .leading : x > size.width * 2 / 3 ? .trailing : .center
                        withAnimation(Theme.Motion.buddy) {
                            model.dock = dock
                            drag = .zero
                        }
                        model.dragging = false
                    },
                including: model.composing ? .subviews : .all  // text selection wins while typing
            )
            .frame(width: size.width - 2 * Theme.Panel.edgeInset, alignment: alignment)
            .padding(.horizontal, Theme.Panel.edgeInset)
            .padding(.top, topInset + 8)
    }
}

/// The small X in a drawing's upper-left corner.
struct CloseChip: View {
    var label = "Dismiss"
    let action: () -> Void
    @State private var hover = false
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        Button(action: action) {
            Image(systemName: "xmark")
                .font(.system(size: 7.5, weight: .heavy))
                .foregroundStyle(hover ? Color.white : Color.primary.opacity(0.75))
                .frame(width: 18, height: 18)
                .background(Circle().fill(hover ? Theme.Palette.accent : Color(nsColor: .windowBackgroundColor).opacity(0.94)))
                .overlay(Circle().strokeBorder(.primary.opacity(0.12), lineWidth: 0.5))
                .shadow(color: .black.opacity(0.2), radius: 3, y: 1)
                .contentShape(Circle().inset(by: -4))
        }
        .buttonStyle(.plain)
        .onHover { hover = $0 }
        .background(GeometryReader { g in
            Color.clear.preference(key: ControlFrameKey.self, value: [g.frame(in: .named("overlay")).insetBy(dx: -4, dy: -4)])
        })
        .animation(.easeOut(duration: Theme.Duration.micro), value: hover)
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
    /// Notes start below the status panel, wherever it is docked.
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
            VStack(alignment: .trailing, spacing: 12) {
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

/// A note on paper at the right edge, with its X in the upper-left corner.
struct StickyNote: View {
    let text: String
    let grown: Double
    let close: () -> Void

    var body: some View {
        Text(text)
            .font(.system(size: 13.5, weight: .medium))
            .foregroundStyle(Theme.Panel.paperInk.opacity(0.88))
            .lineSpacing(2)
            .fixedSize(horizontal: false, vertical: true)
            .frame(width: 204, alignment: .leading)
            .padding(.horizontal, 14)
            .padding(.top, 14)
            .padding(.bottom, 13)
            .background(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .fill(LinearGradient(colors: [Theme.Panel.paper, Theme.Panel.paper.opacity(0.94)], startPoint: .top, endPoint: .bottom))
                    .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(Theme.Panel.paperEdge.opacity(0.7), lineWidth: 0.5))
                    .shadow(color: .black.opacity(0.18), radius: 12, y: 6)
                    .shadow(color: .black.opacity(0.08), radius: 1, y: 0.5)
            )
            .overlay(alignment: .topLeading) {
                CloseChip(label: "Dismiss note", action: close).offset(x: -7, y: -7)
                    .environment(\.colorScheme, .light)
            }
            .offset(x: 18 * (1 - grown))
            .accessibilityElement(children: .contain)
            .accessibilityLabel("Note: \(text)")
    }
}

/// All ink on one screen, drawn in one canvas. Shapes are clipped to their
/// `clip` rects (the target app's windows); labels are not, so a label next
/// to a window edge stays readable.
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
                    c.stroke(Path(ellipseIn: r), with: .color(ink.color), lineWidth: 3)
                case "highlight":
                    let p = Path(roundedRect: r.insetBy(dx: -3, dy: -3), cornerRadius: 6)
                    c.fill(p, with: .color(ink.color.opacity(0.14)))
                    c.stroke(p, with: .color(ink.color), lineWidth: 2.5)
                case "arrow":
                    guard let e = ink.end else { continue }
                    Self.arrow(&c, from: r.origin, to: CGPoint(x: e.x - origin.x, y: e.y - origin.y), color: ink.color)
                case "label":
                    Self.label(&c, ink.text ?? "", near: r, size: size, color: ink.color)
                case "text":
                    c.draw(c.resolve(Text(ink.text ?? "").font(Theme.Typography.headline).foregroundColor(ink.color)),
                           at: CGPoint(x: r.midX, y: r.midY))
                default:  // rect (inspect)
                    c.stroke(Path(roundedRect: r, cornerRadius: 6), with: .color(ink.color),
                             style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
                }
            }
        }
        .allowsHitTesting(false)
    }

    /// A pen line with a thin light edge, so it reads on any background.
    static func stroke(_ c: inout GraphicsContext, _ ink: BuddyModel.Ink, origin: CGPoint, upTo u: Double) {
        guard u > 0, ink.stroke.count > 1 else { return }
        var p = Path()
        p.addLines(ink.stroke.map { CGPoint(x: $0.x - origin.x, y: $0.y - origin.y) })
        let part = p.trimmedPath(from: 0, to: u)
        var glow = c
        glow.addFilter(.blur(radius: 4))
        glow.stroke(part, with: .color(ink.color.opacity(0.35)), style: StrokeStyle(lineWidth: 7, lineCap: .round, lineJoin: .round))
        c.stroke(part, with: .color(.white.opacity(0.8)), style: StrokeStyle(lineWidth: 5.5, lineCap: .round, lineJoin: .round))
        c.stroke(part, with: .color(ink.color), style: StrokeStyle(lineWidth: 3, lineCap: .round, lineJoin: .round))
    }

    static func arrow(_ c: inout GraphicsContext, from a: CGPoint, to b: CGPoint, color: Color) {
        let angle = atan2(b.y - a.y, b.x - a.x), head: CGFloat = 14
        var line = Path()
        line.move(to: a)
        line.addLine(to: CGPoint(x: b.x - cos(angle) * head * 0.6, y: b.y - sin(angle) * head * 0.6))
        c.stroke(line, with: .color(color), style: StrokeStyle(lineWidth: 3, lineCap: .round))
        var tip = Path()
        tip.move(to: b)
        tip.addLine(to: CGPoint(x: b.x - cos(angle - .pi / 7) * head, y: b.y - sin(angle - .pi / 7) * head))
        tip.addLine(to: CGPoint(x: b.x - cos(angle + .pi / 7) * head, y: b.y - sin(angle + .pi / 7) * head))
        tip.closeSubpath()
        c.fill(tip, with: .color(color))
    }

    /// A bubble below the target (above it near the bottom edge), kept on screen.
    static func label(_ c: inout GraphicsContext, _ text: String, near r: CGRect, size: CGSize, color: Color) {
        guard !text.isEmpty else { return }
        let t = c.resolve(Text(text).font(Theme.Typography.headline).foregroundColor(.white))
        let m = t.measure(in: CGSize(width: 280, height: 60))
        let w = m.width + 20, h = m.height + 10
        let below = r.maxY + 10 + h < size.height
        let x = min(max(8, r.midX - w / 2), size.width - w - 8)
        let y = below ? r.maxY + 10 : r.minY - 10 - h
        let box = CGRect(x: x, y: y, width: w, height: h)
        let pill = Path(roundedRect: box, cornerRadius: min(h / 2, 12), style: .continuous)
        var shadow = c
        shadow.addFilter(.shadow(color: .black.opacity(0.22), radius: 6, y: 3))
        shadow.fill(pill, with: .color(color))
        c.stroke(pill, with: .color(.white.opacity(0.35)), lineWidth: 0.75)
        c.draw(t, in: box.insetBy(dx: 10, dy: 5))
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
        // `freefall-client overlay` speaks to the brain on stdout: tell it
        // when the user changes the mode or pace in the panel.
        if CommandLine.arguments.dropFirst().first == "overlay" {
            if model.onModeChange == nil {
                model.onModeChange = { FileHandle.standardOutput.write(Data("mode \($0.rawValue)\n".utf8)) }
            }
            if model.onPaceChange == nil {
                model.onPaceChange = { FileHandle.standardOutput.write(Data("pace \($0.rawValue)\n".utf8)) }
            }
        }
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

    /// Typing goes to the panel while its field is open, without activating
    /// Freefall: the user's app stays the active one and gets its keys back.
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

    /// Let the model see Freefall: include the overlay in screen capture.
    public func setVisibleToCapture(_ on: Bool) {
        visibleToCapture = on
        panels.forEach { $0.sharingType = on ? .readOnly : .none }
    }

    /// True when the user lets the model see Freefall: then anything on the
    /// pill can reach the model through a frame.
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
                                                              topInset: max(24, screen.frame.maxY - screen.visibleFrame.maxY)))
            p.contentView = host
            p.orderFrontRegardless()
            OwnWindows.set(p.windowNumber, ignoresMouseEvents: p.ignoresMouseEvents)
            return p
        }
    }

    func step() {
        let pointer = Displays.pointer
        model.advance(pointer: pointer)
        // Clicks pass through except over a pill.
        let pill = model.pillRect?.insetBy(dx: -2, dy: -2)
        // The pill takes clicks once the pointer reaches it, so drive mode
        // treats it as a window on top even while the panel lets clicks through.
        OwnWindows.setTakingClicks((pill.map { [$0] } ?? []) + model.controlRects)
        let overPill = model.dragging || (pill?.contains(pointer) ?? false) || model.controlRects.contains { $0.contains(pointer) }
        // Return and Esc answer a question on the pill; otherwise the keyboard is never Freefall's.
        let keys = model.composing || model.confirm != nil
        if !keys, panels.contains(where: { $0.takesKeys || $0.isKeyWindow }) { giveBack() }
        if keys, model.confirm != nil, !model.composing { for p in panels { p.takesKeys = true } }
        for p in panels where p.ignoresMouseEvents == overPill {
            p.ignoresMouseEvents = !overPill
        }
    }
}
