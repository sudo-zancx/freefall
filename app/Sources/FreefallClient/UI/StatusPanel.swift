import SwiftUI

/// The status panel at the top centre of the screen: what Freefall is doing,
/// what it has to say, and the question when it needs an answer. System
/// material, system text styles and system buttons throughout.
struct StatusPanel: View {
    @ObservedObject var model: BuddyModel
    let time: Double
    @FocusState private var typing: Bool

    private var shape: RoundedRectangle { RoundedRectangle(cornerRadius: expanded ? 20 : 19, style: .continuous) }
    private var expanded: Bool { model.composing || model.confirm != nil || model.bubble != nil }
    private var shown: Bool { model.state != .idle || expanded || model.inCall }

    var body: some View {
        Group {
            if shown {
                VStack(alignment: .leading, spacing: 0) {
                    if model.composing { field } else { header }
                    if !model.composing, let c = model.confirm {
                        confirmation(c).transition(.identity)
                    } else if !model.composing, let b = model.bubble {
                        Text(b.text)
                            .font(.body)
                            .foregroundStyle(b.style == .transcript ? .secondary : .primary)
                            .lineLimit(16)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.horizontal, 14)
                            .padding(.bottom, 12)
                            .opacity(b.opacity(at: time))
                            .transition(.identity)
                    }
                }
                .frame(width: model.composing ? 440 : expanded ? 340 : nil, alignment: .leading)
                .fixedSize(horizontal: !expanded, vertical: true)
                .modifier(PanelMaterial(shape: shape))
                .transition(.opacity.combined(with: .scale(scale: 0.96, anchor: .top)))
            }
        }
        .animation(Theme.Motion.snappy, value: shown)
        .animation(Theme.Motion.snappy, value: expanded)
    }

    private var field: some View {
        HStack(spacing: 10) {
            PointerShape().fill(Theme.Palette.pointer).frame(width: 18, height: 18)
            TextField("What should I do?", text: $model.draft)
                .textFieldStyle(.plain)
                .font(.title3)
                .focused($typing)
                .onSubmit { model.submit() }
                .onExitCommand { model.compose(false) }
                .accessibilityLabel("Task for Freefall")
            CallButton(model: model)
        }
        .padding(.leading, 15)
        .padding(.trailing, 10)
        .frame(height: 46)
        .onAppear { typing = true }
        .onDisappear { typing = false }
        .transition(.identity)
    }

    private var header: some View {
        HStack(spacing: 8) {
            StatusSymbol(state: model.inCall && [.idle, .done].contains(model.state) ? .listening : model.state, micLevel: model.micLevel)
                .frame(width: 18, height: 18)
            Text(model.inCall && model.state == .idle ? "Listening" : model.labelText.isEmpty ? "Freefall" : model.labelText)
                .font(.headline)
                .lineLimit(1)
                .contentTransition(.identity)
            if expanded { Spacer(minLength: 0) }
            if model.confirm == nil, [.listening, .thinking, .working, .paused].contains(model.state) {
                Button { model.onStop?() } label: {
                    Image(systemName: "stop.fill")
                        .font(.system(size: 9, weight: .semibold))
                        .frame(width: 22, height: 22)
                        .background(.quaternary, in: Circle())
                        .contentShape(Circle())
                }
                .buttonStyle(.plain)
                .help("Stop (press Esc twice)")
                .accessibilityLabel("Stop task")
            }
            if model.inCall { CallButton(model: model) }
        }
        .padding(.leading, 13)
        .padding(.trailing, 9)
        .frame(height: 38)
    }

    private func confirmation(_ c: BuddyModel.Confirm) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(c.summary)
                .font(.body)
                .lineLimit(3)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: 8) {
                Text("Cancels in \(Int(c.remaining(at: time).rounded(.up))) s")
                    .font(.subheadline.monospacedDigit())
                    .foregroundStyle(.secondary)
                Spacer(minLength: 0)
                Button("Cancel") { model.answerConfirm(false) }
                    .keyboardShortcut(.cancelAction)
                Button("Allow") { model.answerConfirm(true) }
                    .keyboardShortcut(.defaultAction)
                    .buttonStyle(.borderedProminent)
            }
            .controlSize(.regular)
        }
        .padding(.horizontal, 14)
        .padding(.bottom, 13)
        .onHover { model.hoverConfirm($0) }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Freefall asks to \(c.summary.lowercased())")
    }
}

/// Starts a call (talk, he listens) and hangs up.
struct CallButton: View {
    @ObservedObject var model: BuddyModel
    var body: some View {
        Button { model.call(!model.inCall) } label: {
            Image(systemName: model.inCall ? "phone.down.fill" : "mic.fill")
                .font(.system(size: model.inCall ? 10 : 13, weight: .semibold))
                .foregroundStyle(model.inCall ? AnyShapeStyle(.white) : AnyShapeStyle(.secondary))
                .frame(width: model.inCall ? 22 : 28, height: model.inCall ? 22 : 28)
                .background(model.inCall ? AnyShapeStyle(.red) : AnyShapeStyle(.quaternary), in: Circle())
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .help(model.inCall ? "Hang up" : "Talk instead")
        .accessibilityLabel(model.inCall ? "Hang up" : "Start a call")
    }
}

/// One SF Symbol per state, animated by the system's own symbol effects.
struct StatusSymbol: View {
    let state: BuddyState
    var micLevel: Double = 0

    var body: some View {
        switch state {
        case .thinking:
            Image(systemName: "ellipsis").symbolEffect(.variableColor.iterative, options: .repeating)
                .foregroundStyle(.secondary)
        case .listening:
            Image(systemName: "waveform", variableValue: 0.2 + 0.8 * micLevel).foregroundStyle(.tint)
        case .working:
            PointerShape().fill(Theme.Palette.pointer).padding(1.5)
        case .waiting:
            Image(systemName: "hand.raised.fill").foregroundStyle(.orange)
        case .paused:
            Image(systemName: "pause.fill").foregroundStyle(.secondary)
        case .error:
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.red)
        case .done:
            Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        case .idle:
            PointerShape().fill(Theme.Palette.pointer).padding(1.5)
        }
    }
}

/// Liquid Glass on macOS 26, the regular material before it, and a solid
/// window background when the user asked for less transparency.
struct PanelMaterial<S: Shape>: ViewModifier {
    let shape: S
    @ViewBuilder func body(content: Content) -> some View {
        if Theme.Accessibility.reduceTransparency || Theme.Accessibility.increaseContrast
            || ProcessInfo.processInfo.environment["FREEFALL_SOLID"] == "1" {
            content.background(Color(nsColor: .windowBackgroundColor), in: shape)
                .overlay(shape.stroke(.separator, lineWidth: 1))
                .shadow(color: .black.opacity(0.2), radius: 10, y: 4)
        } else if #available(macOS 26.0, *) {
            content.glassEffect(.regular, in: shape)
        } else {
            content.background(.regularMaterial, in: shape)
                .overlay(shape.stroke(.separator, lineWidth: 0.5))
                .shadow(color: .black.opacity(0.18), radius: 12, y: 5)
        }
    }
}
