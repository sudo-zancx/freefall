import AppKit
import SwiftUI

/// The island: one solid black shape attached to the top edge of the screen,
/// merged with the notch (or standing in for one). It changes only its size:
/// collapsed when idle, a little wider than the notch while listening, and
/// grown below the notch to show one line of status, an answer, a review or
/// the text field. No icons, no cards, no blur, no glow.
struct Island: View {
    @ObservedObject var model: BuddyModel
    let time: Double
    /// The hardware notch (width, height), or nil on a screen without one.
    var notch: CGSize?
    @FocusState private var typing: Bool

    enum Phase: Equatable { case idle, listening, compose, review, status }

    private var phase: Phase {
        if model.composing { return .compose }
        if model.confirm != nil { return .review }
        if say != nil { return .status }
        if model.state == .listening || (model.inCall && [.idle, .done].contains(model.state)) { return .listening }
        if model.state != .idle { return .status }
        return .idle
    }

    /// An answer to show (not what the user said).
    private var say: BuddyModel.Bubble? { model.bubble?.style == .say ? model.bubble : nil }

    /// Rows above this line are beside the camera: nothing is drawn there.
    private var band: CGFloat { notch?.height ?? 0 }
    private var base: CGSize { notch ?? Theme.Island.plainNotch }
    private var wing: CGFloat { model.inCall ? 58 : Theme.Island.wing }

    private var width: CGFloat {
        switch phase {
        case .idle: return notch?.width ?? Theme.Island.idlePill.width
        case .listening: return notch.map { $0.width + 2 * wing } ?? base.width + (model.inCall ? 30 : 0)
        case .compose: return Theme.Island.composeWidth
        case .review, .status: return Theme.Island.wideWidth
        }
    }

    private var radius: CGFloat {
        switch phase {
        case .idle: return notch == nil ? Theme.Island.idlePill.height / 2 : min(10, base.height / 3)
        case .listening: return min(14, base.height / 2)
        default: return Theme.Island.radius
        }
    }

    private var ear: CGFloat { phase == .idle ? 0 : Theme.Island.ear }

    /// What the size depends on (text changes within a phase do not animate).
    private var sizeKey: String {
        "\(phase)-\(model.inCall)-\(detail.isEmpty)-\(say?.start ?? 0)"
    }

    var body: some View {
        content
            .frame(width: width, alignment: .top)
            .frame(minHeight: phase == .idle ? (notch?.height ?? Theme.Island.idlePill.height) : nil, alignment: .top)
            .fixedSize(horizontal: false, vertical: true)
            .background(IslandShape(radius: radius, ear: ear).fill(Color.black))
            .clipShape(IslandShape(radius: radius, ear: ear))
            .contentShape(Rectangle())
            .environment(\.colorScheme, .dark)
            .animation(Theme.Island.spring, value: sizeKey)
            .onHover { if model.confirm != nil { model.hoverConfirm($0) } }
            .accessibilityElement(children: .contain)
    }

    @ViewBuilder private var content: some View {
        switch phase {
        case .idle:
            Color.clear.frame(height: notch?.height ?? Theme.Island.idlePill.height)
        case .listening:
            listening.transition(.opacity)
        case .compose:
            composer.transition(.opacity)
        case .review:
            if let c = model.confirm { review(c).transition(.opacity) }
        case .status:
            status.transition(.opacity)
        }
    }

    // MARK: - Listening

    private var listening: some View {
        HStack(spacing: 0) {
            HStack(spacing: 7) {
                Image(systemName: "mic.fill")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(Theme.Island.text)
                if model.inCall { LevelBars(level: model.micLevel) }
            }
            .frame(width: notch == nil ? nil : wing)
            .padding(.leading, notch == nil ? 14 : 0)
            Spacer(minLength: 0)
            Group {
                if model.inCall {
                    PlainButton(title: "End", label: "End the call") { model.call(false) }
                } else {
                    LevelBars(level: model.micLevel)
                }
            }
            .frame(width: notch == nil ? nil : wing)
            .padding(.trailing, notch == nil ? 14 : 0)
        }
        .frame(height: base.height)
        .accessibilityLabel(model.inCall ? "On a call, listening" : "Listening")
    }

    // MARK: - Status, answer, error

    private var title: String {
        if let say { return say.text }
        if model.inCall && model.state == .idle { return "Listening" }
        return model.labelText.isEmpty ? model.state.word : model.labelText
    }

    private var detail: String {
        if say != nil { return "" }
        if !model.detail.isEmpty { return model.detail }
        if model.state == .thinking, let b = model.bubble, b.style == .transcript { return b.text }
        return ""
    }

    private var stoppable: Bool { [.listening, .thinking, .working, .paused].contains(model.state) }

    private var status: some View {
        HStack(alignment: .center, spacing: 14) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(model.state == .error && say == nil ? Theme.Island.error : Theme.Island.text)
                    .lineLimit(say == nil ? 1 : 3)
                    .truncationMode(.tail)
                    .fixedSize(horizontal: false, vertical: true)
                if !detail.isEmpty {
                    Text(detail)
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.Island.secondary)
                        .lineLimit(1)
                        .truncationMode(.tail)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if model.inCall { PlainButton(title: "End call", label: "End the call") { model.call(false) } }
            if stoppable { PlainButton(title: "Stop", label: "Stop the task") { model.onStop?() } }
        }
        .padding(.horizontal, 18)
        .padding(.top, band + 9)
        .padding(.bottom, 12)
        .accessibilityElement(children: .contain)
    }

    // MARK: - Review

    private func review(_ c: BuddyModel.Confirm) -> some View {
        let left = Int(c.remaining(at: time).rounded(.up))
        return VStack(alignment: .leading, spacing: 10) {
            Text(c.summary)
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(Theme.Island.text)
                .lineLimit(3)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 18) {
                Text("\(left) s")
                    .font(.system(size: 12).monospacedDigit())
                    .foregroundStyle(Theme.Island.secondary)
                    .accessibilityLabel("\(left) seconds left")
                Spacer(minLength: 0)
                PlainButton(title: "Cancel", label: "Cancel this step") { model.answerConfirm(false) }
                    .keyboardShortcut(.cancelAction)
                PlainButton(title: "Allow", label: "Allow this step", strong: true) { model.answerConfirm(true) }
                    .keyboardShortcut(.defaultAction)
            }
        }
        .padding(.horizontal, 18)
        .padding(.top, band + 10)
        .padding(.bottom, 12)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Allow: \(c.summary)")
    }

    // MARK: - Typing a task

    private var composer: some View {
        ZStack(alignment: .leading) {
            if model.draft.isEmpty {
                Text("Ask anything")
                    .foregroundStyle(Theme.Island.secondary)
                    .allowsHitTesting(false)
            }
            TextField("", text: $model.draft)
                .textFieldStyle(.plain)
                .foregroundStyle(Theme.Island.text)
                .focused($typing)
                .onSubmit { model.submit() }
                .onExitCommand { model.compose(false) }
                .accessibilityLabel("Task")
            // Command-D still starts a call; nothing is drawn for it.
            Button("") { model.call(true) }
                .keyboardShortcut("d", modifiers: .command)
                .buttonStyle(.plain)
                .frame(width: 0, height: 0)
                .opacity(0)
                .accessibilityHidden(true)
        }
        .font(.system(size: 14))
        .padding(.horizontal, 18)
        .frame(height: 40)
        .padding(.top, band)
        .onAppear { typing = true }
        .onDisappear { typing = false }
    }
}

/// Black, flush with the top edge: square top, round bottom corners, and
/// small concave ears where it meets the edge. `ear` reaches outside the
/// rect on both sides.
struct IslandShape: Shape {
    var radius: CGFloat
    var ear: CGFloat

    var animatableData: AnimatablePair<CGFloat, CGFloat> {
        get { AnimatablePair(radius, ear) }
        set { radius = newValue.first; ear = newValue.second }
    }

    func path(in rect: CGRect) -> Path {
        let r = max(0, min(radius, rect.height / 2, rect.width / 2))
        let e = max(0, min(ear, rect.height / 2))
        var p = Path()
        p.move(to: CGPoint(x: rect.minX - e, y: rect.minY))
        p.addLine(to: CGPoint(x: rect.maxX + e, y: rect.minY))
        if e > 0 { p.addQuadCurve(to: CGPoint(x: rect.maxX, y: rect.minY + e), control: CGPoint(x: rect.maxX, y: rect.minY)) }
        p.addLine(to: CGPoint(x: rect.maxX, y: rect.maxY - r))
        p.addQuadCurve(to: CGPoint(x: rect.maxX - r, y: rect.maxY), control: CGPoint(x: rect.maxX, y: rect.maxY))
        p.addLine(to: CGPoint(x: rect.minX + r, y: rect.maxY))
        p.addQuadCurve(to: CGPoint(x: rect.minX, y: rect.maxY - r), control: CGPoint(x: rect.minX, y: rect.maxY))
        p.addLine(to: CGPoint(x: rect.minX, y: rect.minY + e))
        if e > 0 { p.addQuadCurve(to: CGPoint(x: rect.minX - e, y: rect.minY), control: CGPoint(x: rect.minX, y: rect.minY)) }
        p.closeSubpath()
        return p
    }
}

/// Four plain white bars that follow the microphone level.
struct LevelBars: View {
    let level: Double
    var body: some View {
        let k = min(1, max(0, level * 1.4))
        HStack(alignment: .center, spacing: 2.5) {
            ForEach(Array([0.55, 1, 0.8, 0.6].enumerated()), id: \.offset) { _, s in
                RoundedRectangle(cornerRadius: 1)
                    .fill(Theme.Island.text)
                    .frame(width: 2.5, height: 3 + 11 * k * s)
            }
        }
        .frame(height: 16)
        .accessibilityHidden(true)
    }
}

/// A text button: grey, white on hover; `strong` is white and bold.
struct PlainButton: View {
    let title: String
    let label: String
    var strong = false
    let action: () -> Void
    @State private var hover = false

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 13, weight: strong ? .bold : .medium))
                .foregroundStyle(strong || hover ? Theme.Island.text : Theme.Island.secondary)
                .padding(.vertical, 4)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hover = $0 }
        .accessibilityLabel(label)
    }
}
