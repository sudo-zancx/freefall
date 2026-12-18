import AppKit
import SwiftUI

/// The status panel at the top of the screen: what Freefall is doing, what
/// it has to say, the review when a step needs the user's OK, and the field
/// for a new task. Its X folds it into a small orb; it can be dragged to
/// either top corner. Glass on screen, solid with Reduce Transparency.
struct StatusPanel: View {
    @ObservedObject var model: BuddyModel
    let time: Double
    @FocusState private var typing: Bool

    private var shape: RoundedRectangle { RoundedRectangle(cornerRadius: Theme.Panel.radius, style: .continuous) }
    private var expanded: Bool { model.composing || model.confirm != nil || model.bubble != nil }
    private var shown: Bool { model.state != .idle || expanded || model.inCall }
    private var folded: Bool { model.minimised && model.confirm == nil && !model.composing }
    /// The state the glyph shows: on a call with nothing else going on, it listens.
    private var glyphState: BuddyState {
        if model.confirm != nil { return .waiting }
        return model.inCall && [.idle, .done].contains(model.state) ? .listening : model.state
    }
    private var stoppable: Bool { model.confirm == nil && [.listening, .thinking, .working, .paused].contains(model.state) }

    var body: some View {
        Group {
            if shown {
                if folded { mini.transition(.scale(scale: 0.6).combined(with: .opacity)) } else { full.transition(.panel) }
            }
        }
        .animation(Theme.Motion.snappy, value: shown)
        .animation(Theme.Motion.snappy, value: folded)
        .animation(Theme.Motion.snappy, value: expanded)
        .animation(Theme.Motion.snappy, value: model.composing)
    }

    // MARK: - Panel

    private var full: some View {
        VStack(alignment: .leading, spacing: 0) {
            if model.composing {
                composer
            } else {
                header
                if let c = model.confirm {
                    review(c).transition(.opacity.combined(with: .move(edge: .top)))
                } else if let b = model.bubble {
                    message(b).transition(.opacity)
                }
            }
        }
        .frame(width: model.composing ? Theme.Panel.composeWidth : Theme.Panel.width, alignment: .leading)
        .fixedSize(horizontal: false, vertical: true)
        .modifier(PanelMaterial(shape: shape))
    }

    private var header: some View {
        HStack(spacing: 11) {
            PanelGlyph(state: glyphState, level: model.micLevel, time: time)
                .frame(width: 30, height: 30)
            VStack(alignment: .leading, spacing: 1) {
                // Old and new step overlap while one replaces the other, so the header never jumps.
                ZStack(alignment: .leading) {
                    ShimmerText(text: title, shimmer: model.state == .thinking && model.confirm == nil, time: time)
                        .font(.system(size: 13.5, weight: .semibold))
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                        .id(title)
                        .transition(.stepChange)
                }
                if !subtitle.isEmpty || guiding {
                    HStack(spacing: 6) {
                        if guiding { Tag(text: "Guide") }
                        if !subtitle.isEmpty {
                            Text(subtitle)
                                .font(.system(size: 11.5))
                                .foregroundStyle(.secondary)
                                .lineLimit(1)
                                .id(subtitle)
                                .transition(.opacity)
                        }
                    }
                }
            }
            .animation(Theme.Motion.snappy, value: title)
            Spacer(minLength: 6)
            if stoppable { StopButton { model.onStop?() } }
            if model.inCall {
                RoundIconButton(symbol: "keyboard", help: "Type instead", label: "Type instead") {
                    model.call(false)
                    model.compose(true)
                }
                CallButton(model: model)
            }
            if model.confirm == nil {
                RoundIconButton(symbol: "xmark", help: "Minimise", label: "Minimise Freefall's panel") { model.minimised = true }
            }
        }
        .padding(.leading, 11)
        .padding(.trailing, 11)
        .frame(minHeight: 52)
        .contentShape(Rectangle())
        .accessibilityElement(children: .contain)
    }

    /// Guide mode while a task runs: a small tag says it only points.
    private var guiding: Bool { model.mode == .guide && model.confirm == nil && [.thinking, .working, .paused].contains(model.state) }

    private var title: String {
        if model.confirm != nil { return "Approve this step?" }
        if model.inCall && model.state == .idle { return "Listening" }
        return model.labelText.isEmpty ? "Freefall" : model.labelText
    }

    private var subtitle: String {
        if model.confirm != nil { return "Paused for your review. Hover to hold the timer." }
        if !model.detail.isEmpty { return model.detail }
        switch model.state {
        case .listening: return model.inCall ? "Speak, or press the keyboard to type" : ""
        case .paused: return "Press Stop to end the task"
        default: return ""
        }
    }

    /// The answer, typed on; or what the user said, in secondary ink.
    private func message(_ b: BuddyModel.Bubble) -> some View {
        let shownText = String(b.text.prefix(b.visible(at: time)))
        return ZStack(alignment: .topLeading) {
            // The whole text holds the layout, so lines never jump as it types on.
            Text(b.text).hidden()
            Text(shownText).foregroundStyle(b.style == .transcript ? .secondary : .primary)
        }
        .font(.system(size: 13.5))
        .lineSpacing(2.5)
        .lineLimit(12)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 16)
        .padding(.top, 1)
        .padding(.bottom, 15)
        .opacity(b.opacity(at: time))
        .accessibilityLabel(b.text)
    }

    private func review(_ c: BuddyModel.Confirm) -> some View {
        let left = c.remaining(at: time)
        return VStack(alignment: .leading, spacing: 12) {
            Text(c.summary)
                .font(.system(size: 14, weight: .medium))
                .lineLimit(4)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 12)
                .padding(.vertical, 10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(.primary.opacity(0.055)))
                .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(.primary.opacity(0.06)))
            HStack(spacing: 8) {
                CountdownRing(fraction: left / c.total, held: c.hoverStart != nil)
                    .frame(width: 15, height: 15)
                Text(c.hoverStart != nil ? "Held" : "\(Int(left.rounded(.up))) s")
                    .font(.system(size: 12, weight: .medium).monospacedDigit())
                    .foregroundStyle(.secondary)
                    .contentTransition(.numericText(countsDown: true))
                Spacer(minLength: 0)
                Button("Dismiss") { model.answerConfirm(false) }
                    .buttonStyle(PanelButtonStyle(prominent: false))
                    .keyboardShortcut(.cancelAction)
                    .help("Skip this step (Esc)")
                Button("Approve") { model.answerConfirm(true) }
                    .buttonStyle(PanelButtonStyle(prominent: true))
                    .keyboardShortcut(.defaultAction)
                    .help("Let Freefall do it (Return)")
            }
        }
        .padding(.horizontal, 14)
        .padding(.bottom, 14)
        .onHover { model.hoverConfirm($0) }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Freefall asks: \(c.summary)")
    }

    // MARK: - Typing a task

    private var composer: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                PanelGlyph(state: .idle, level: 0, time: time).frame(width: 30, height: 30)
                TextField("Ask Freefall to do something", text: $model.draft)
                    .textFieldStyle(.plain)
                    .font(.system(size: 15.5))
                    .focused($typing)
                    .onSubmit { model.submit() }
                    .onExitCommand { model.compose(false) }
                    .accessibilityLabel("Task for Freefall")
                CallButton(model: model)
                    .keyboardShortcut("d", modifiers: .command)
                SendButton(enabled: !model.draft.trimmingCharacters(in: .whitespaces).isEmpty) { model.submit() }
            }
            .padding(.leading, 11)
            .padding(.trailing, 11)
            .frame(height: 54)
            Rectangle().fill(.primary.opacity(0.07)).frame(height: 1).padding(.horizontal, 12)
            HStack(spacing: 8) {
                Segmented(items: BuddyModel.Mode.allCases, selection: model.mode, title: \.title, symbol: { $0.symbol }) {
                    model.setMode($0, fromUser: true)
                }
                .help("Act: Freefall clicks and types. Guide: it only points and draws.")
                Segmented(items: BuddyModel.Pace.allCases, selection: model.pace, title: \.title, symbol: { _ in nil }) {
                    model.setPace($0, fromUser: true)
                }
                .help("How quickly Freefall moves between steps")
                Spacer(minLength: 0)
                KeyHint(keys: "\u{2318}D", text: "Talk")
            }
            .padding(.horizontal, 11)
            .frame(height: 42)
        }
        .onAppear { typing = true }
        .onDisappear { typing = false }
    }

    // MARK: - Folded

    private var mini: some View {
        Button { model.minimised = false } label: {
            PanelGlyph(state: glyphState, level: model.micLevel, time: time)
                .frame(width: 30, height: 30)
                .padding(6)
                .overlay(alignment: .topTrailing) {
                    if model.bubble != nil {  // something to read
                        Circle().fill(Theme.Palette.accent).frame(width: 7, height: 7)
                            .overlay(Circle().strokeBorder(.white.opacity(0.9), lineWidth: 1))
                            .offset(x: -3, y: 3)
                    }
                }
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .modifier(PanelMaterial(shape: Circle()))
        .help(model.labelText.isEmpty ? "Show Freefall" : "\(model.labelText). Click to show.")
        .accessibilityLabel("Show Freefall's panel")
    }
}

// MARK: - Pieces

extension AnyTransition {
    /// The panel grows out of the top edge.
    static var panel: AnyTransition {
        Theme.Motion.reduce ? .opacity : .opacity.combined(with: .scale(scale: 0.94, anchor: .top))
    }
    /// A new step slides up into place.
    static var stepChange: AnyTransition {
        Theme.Motion.reduce ? .opacity
            : .asymmetric(insertion: .opacity.combined(with: .offset(y: 6)), removal: .opacity.combined(with: .offset(y: -6)))
    }
}

/// The leading glyph: a live waveform when listening, a small orb that
/// shimmers while thinking and pulses while acting, a symbol otherwise.
struct PanelGlyph: View {
    let state: BuddyState
    let level: Double
    let time: Double

    var body: some View {
        switch state {
        case .listening:
            Waveform(level: level, time: time)
        case .thinking:
            MiniOrb(time: time, ring: .spin)
        case .working:
            MiniOrb(time: time, ring: .pulse)
        case .idle:
            MiniOrb(time: time, ring: .none)
        case .waiting:
            badge("hand.raised.fill", Theme.Palette.hold)
        case .paused:
            badge("pause.fill", .secondary)
        case .error:
            badge("exclamationmark", Theme.Palette.cutaway)
        case .done:
            badge("checkmark", Theme.Palette.landed)
        }
    }

    private func badge<S: ShapeStyle>(_ symbol: String, _ tint: S) -> some View {
        ZStack {
            Circle().fill(tint).opacity(0.16)
            Image(systemName: symbol)
                .font(.system(size: 12.5, weight: .bold))
                .foregroundStyle(tint)
        }
        .frame(width: 26, height: 26)
        .transition(.scale(scale: 0.7).combined(with: .opacity))
    }
}

/// The orb in miniature, for the panel.
struct MiniOrb: View {
    enum Ring { case none, spin, pulse }
    let time: Double
    let ring: Ring

    var body: some View {
        let still = Theme.Motion.reduce || time == 0
        let d: CGFloat = 13
        ZStack {
            Circle()
                .fill(RadialGradient(colors: [Theme.Palette.orbGlow.opacity(0.35), Theme.Palette.orbGlow.opacity(0)],
                                     center: .center, startRadius: d * 0.4, endRadius: d * 1.1))
                .frame(width: d * 2.3, height: d * 2.3)
            switch ring {
            case .spin:
                Circle()
                    .trim(from: 0, to: 0.72)
                    .stroke(AngularGradient(colors: [Theme.Palette.orbGlow.opacity(0), Theme.Palette.orbGlow],
                                            center: .center, startAngle: .zero, endAngle: .degrees(260)),
                            style: StrokeStyle(lineWidth: 2, lineCap: .round))
                    .frame(width: d + 9, height: d + 9)
                    .rotationEffect(.degrees(still ? 0 : time * 300))
            case .pulse:
                let k = still ? 0.35 : (time / 1.3).truncatingRemainder(dividingBy: 1)
                Circle().stroke(Theme.Palette.orbGlow, lineWidth: 1.5)
                    .frame(width: d, height: d)
                    .scaleEffect(1 + 0.85 * k)
                    .opacity(0.75 * (1 - k))
            case .none:
                EmptyView()
            }
            Circle()
                .fill(RadialGradient(colors: [Theme.Palette.orbCore, Theme.Palette.orbBody, Theme.Palette.orbDeep],
                                     center: UnitPoint(x: 0.36, y: 0.32), startRadius: 0, endRadius: d * 0.62))
                .frame(width: d, height: d)
                .overlay(Circle().strokeBorder(.white.opacity(0.85), lineWidth: 1))
        }
        .frame(width: 30, height: 30)
        .accessibilityHidden(true)
    }
}

/// Five soft bars that follow the microphone level.
struct Waveform: View {
    let level: Double
    let time: Double

    var body: some View {
        let still = Theme.Motion.reduce || time == 0
        let shape: [Double] = [0.45, 0.8, 1, 0.75, 0.5]
        HStack(alignment: .center, spacing: 2.4) {
            ForEach(0..<5, id: \.self) { i in
                let wobble = still ? 0.8 : 0.6 + 0.4 * sin(time * (7.5 + Double(i) * 1.7) + Double(i) * 1.3)
                let amp = 0.14 + 0.86 * min(1, level * 1.4) * shape[i] * wobble
                Capsule()
                    .fill(LinearGradient(colors: [Theme.Palette.orbCore, Theme.Palette.accent], startPoint: .top, endPoint: .bottom))
                    .frame(width: 2.8, height: 4 + 16 * amp)
            }
        }
        .frame(width: 30, height: 30)
        .accessibilityHidden(true)
    }
}

/// Text with a light band that sweeps across it (thinking). Still with Reduce Motion.
struct ShimmerText: View {
    let text: String
    let shimmer: Bool
    let time: Double

    var body: some View {
        if shimmer && !Theme.Motion.reduce && time != 0 {
            let x = -0.5 + 2.0 * (time / 1.8).truncatingRemainder(dividingBy: 1)
            Text(text).foregroundStyle(LinearGradient(
                stops: [.init(color: .primary.opacity(0.5), location: 0), .init(color: .primary, location: 0.5),
                        .init(color: .primary.opacity(0.5), location: 1)],
                startPoint: UnitPoint(x: x - 0.4, y: 0.5), endPoint: UnitPoint(x: x + 0.4, y: 0.5)))
        } else {
            Text(text).foregroundStyle(shimmer ? AnyShapeStyle(.secondary) : AnyShapeStyle(.primary))
        }
    }
}

struct Tag: View {
    let text: String
    var body: some View {
        Text(text)
            .font(.system(size: 10, weight: .semibold))
            .foregroundStyle(Theme.Palette.accent)
            .padding(.horizontal, 6)
            .frame(height: 16)
            .background(Capsule().fill(Theme.Palette.accent.opacity(0.13)))
    }
}

/// Stop, with its keyboard way: Esc twice.
struct StopButton: View {
    let action: () -> Void
    @State private var hover = false
    var body: some View {
        Button(action: action) {
            HStack(spacing: 5) {
                Image(systemName: "stop.fill").font(.system(size: 8.5, weight: .bold))
                Text("Stop").font(.system(size: 12, weight: .semibold))
                Text("esc esc").font(.system(size: 10, weight: .medium)).foregroundStyle(.tertiary)
            }
            .padding(.horizontal, 10)
            .frame(height: 26)
            .background(Capsule().fill(.primary.opacity(hover ? 0.12 : 0.07)))
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .onHover { hover = $0 }
        .help("Stop the task (or press Esc twice)")
        .accessibilityLabel("Stop task")
    }
}

/// A small round button: minimise, close, type instead.
struct RoundIconButton: View {
    let symbol: String
    let help: String
    let label: String
    var size: CGFloat = 22
    let action: () -> Void
    @State private var hover = false
    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: symbol == "xmark" ? 8.5 : 10, weight: .bold))
                .foregroundStyle(.secondary)
                .frame(width: size, height: size)
                .background(Circle().fill(.primary.opacity(hover ? 0.12 : 0.06)))
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .onHover { hover = $0 }
        .help(help)
        .accessibilityLabel(label)
    }
}

/// Starts a call (talk, it listens) and hangs up. Command-D while typing.
struct CallButton: View {
    @ObservedObject var model: BuddyModel
    var body: some View {
        Button { model.call(!model.inCall) } label: {
            Image(systemName: model.inCall ? "phone.down.fill" : "mic.fill")
                .font(.system(size: model.inCall ? 10 : 12.5, weight: .semibold))
                .foregroundStyle(model.inCall ? AnyShapeStyle(.white) : AnyShapeStyle(.secondary))
                .frame(width: model.inCall ? 26 : 30, height: model.inCall ? 26 : 30)
                .background(Circle().fill(model.inCall ? AnyShapeStyle(Theme.Palette.cutaway) : AnyShapeStyle(.primary.opacity(0.07))))
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .help(model.inCall ? "Hang up" : "Talk instead (\u{2318}D)")
        .accessibilityLabel(model.inCall ? "Hang up" : "Talk instead")
    }
}

struct SendButton: View {
    let enabled: Bool
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            Image(systemName: "arrow.up")
                .font(.system(size: 13, weight: .bold))
                .foregroundStyle(enabled ? AnyShapeStyle(.white) : AnyShapeStyle(.tertiary))
                .frame(width: 30, height: 30)
                .background(Circle().fill(enabled ? AnyShapeStyle(Theme.Palette.accent) : AnyShapeStyle(.primary.opacity(0.07))))
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
        .animation(.easeOut(duration: Theme.Duration.fast), value: enabled)
        .help("Start (Return)")
        .accessibilityLabel("Start task")
    }
}

struct KeyHint: View {
    let keys: String
    let text: String
    var body: some View {
        HStack(spacing: 4) {
            Text(keys)
                .font(.system(size: 10, weight: .semibold))
                .padding(.horizontal, 4)
                .frame(height: 16)
                .background(RoundedRectangle(cornerRadius: 4, style: .continuous).strokeBorder(.primary.opacity(0.16)))
            Text(text).font(.system(size: 11))
        }
        .foregroundStyle(.tertiary)
        .accessibilityElement(children: .combine)
    }
}

/// A capsule segmented control whose selection slides between items.
struct Segmented<T: Hashable>: View {
    let items: [T]
    let selection: T
    let title: (T) -> String
    let symbol: (T) -> String?
    let pick: (T) -> Void
    @Namespace private var ns
    @Environment(\.colorScheme) private var scheme

    init(items: [T], selection: T, title: @escaping (T) -> String, symbol: @escaping (T) -> String?, pick: @escaping (T) -> Void) {
        self.items = items
        self.selection = selection
        self.title = title
        self.symbol = symbol
        self.pick = pick
    }

    var body: some View {
        HStack(spacing: 0) {
            ForEach(items, id: \.self) { item in
                let on = item == selection
                Button { pick(item) } label: {
                    HStack(spacing: 4) {
                        if let s = symbol(item) { Image(systemName: s).font(.system(size: 10, weight: .semibold)) }
                        Text(title(item)).font(.system(size: 11.5, weight: on ? .semibold : .medium))
                    }
                    .foregroundStyle(on ? AnyShapeStyle(.primary) : AnyShapeStyle(.secondary))
                    .padding(.horizontal, 9)
                    .frame(height: 24)
                    .background {
                        if on {
                            Capsule()
                                .fill(scheme == .dark ? Color.white.opacity(0.17) : Color.white)
                                .shadow(color: .black.opacity(scheme == .dark ? 0 : 0.12), radius: 1.5, y: 0.5)
                                .matchedGeometryEffect(id: "selection", in: ns)
                        }
                    }
                    .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(on ? .isSelected : [])
            }
        }
        .padding(2)
        .background(Capsule().fill(.primary.opacity(0.065)))
        .animation(Theme.Motion.snappy, value: selection)
    }
}

/// Time left on a review, as a ring that empties.
struct CountdownRing: View {
    let fraction: Double
    let held: Bool
    var body: some View {
        ZStack {
            Circle().stroke(.primary.opacity(0.12), lineWidth: 2)
            Circle()
                .trim(from: 0, to: max(0, min(1, fraction)))
                .stroke(held ? Theme.Palette.accent : Theme.Palette.hold, style: StrokeStyle(lineWidth: 2, lineCap: .round))
                .rotationEffect(.degrees(-90))
        }
        .accessibilityHidden(true)
    }
}

struct PanelButtonStyle: ButtonStyle {
    let prominent: Bool
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13, weight: .semibold))
            .foregroundStyle(prominent ? AnyShapeStyle(.white) : AnyShapeStyle(.primary))
            .padding(.horizontal, 15)
            .frame(height: 28)
            .background(Capsule().fill(prominent ? AnyShapeStyle(Theme.Palette.accent) : AnyShapeStyle(.primary.opacity(0.08))))
            .overlay(Capsule().strokeBorder(.white.opacity(prominent ? 0.18 : 0), lineWidth: 0.5))
            .contentShape(Capsule())
            .scaleEffect(configuration.isPressed ? 0.96 : 1)
            .opacity(configuration.isPressed ? 0.85 : 1)
            .animation(.easeOut(duration: Theme.Duration.micro), value: configuration.isPressed)
    }
}

/// Liquid Glass on macOS 26, a behind-window NSVisualEffectView before it,
/// and a solid window background when the user asked for less transparency.
/// Offscreen snapshots cannot sample the desktop, so they draw frost.
struct PanelMaterial<S: Shape>: ViewModifier {
    let shape: S
    @Environment(\.snapshotGlass) private var snapshot
    @Environment(\.colorScheme) private var scheme

    @ViewBuilder func body(content: Content) -> some View {
        if Theme.Accessibility.reduceTransparency || Theme.Accessibility.increaseContrast
            || ProcessInfo.processInfo.environment["FREEFALL_SOLID"] == "1" {
            content.background(Color(nsColor: .windowBackgroundColor), in: shape)
                .overlay(shape.stroke(Theme.Accessibility.increaseContrast ? Color.primary.opacity(0.45) : Color(nsColor: .separatorColor), lineWidth: 1))
                .shadow(color: .black.opacity(0.2), radius: 12, y: 5)
        } else if snapshot {
            content
                .background {
                    shape.fill(scheme == .dark ? Color(nsColor: NSColor(hex: 0x23252D, alpha: 0.86)) : Color.white.opacity(0.80))
                        .overlay(shape.fill(LinearGradient(colors: [.white.opacity(scheme == .dark ? 0.06 : 0.35), .clear],
                                                           startPoint: .top, endPoint: .center)))
                }
                .overlay(shape.stroke(.white.opacity(scheme == .dark ? 0.12 : 0.6), lineWidth: 0.75))
                .shadow(color: .black.opacity(scheme == .dark ? 0.4 : 0.16), radius: 18, y: 8)
                .shadow(color: .black.opacity(0.08), radius: 1, y: 0.5)
        } else if #available(macOS 26.0, *) {
            content.glassEffect(.regular, in: shape)
                .shadow(color: .black.opacity(0.10), radius: 14, y: 6)
        } else {
            content
                .background(VisualEffect().clipShape(shape))
                .overlay(shape.stroke(.white.opacity(scheme == .dark ? 0.12 : 0.5), lineWidth: 0.75))
                .shadow(color: .black.opacity(0.18), radius: 16, y: 7)
        }
    }
}

/// The system's behind-window blur (HUD material in dark, popover in light).
struct VisualEffect: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView()
        v.blendingMode = .behindWindow
        v.state = .active
        v.material = .popover
        return v
    }
    func updateNSView(_ v: NSVisualEffectView, context: Context) {
        v.material = context.environment.colorScheme == .dark ? .hudWindow : .popover
    }
}
