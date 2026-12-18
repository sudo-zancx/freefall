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

    enum Phase: Equatable { case idle, active, compose, review }

    /// Everything stays on the top row, beside the notch: the left side says what is
    /// happening, the right side holds the buttons. Answers go to the reply pill.
    private var phase: Phase {
        if model.composing { return .compose }
        if model.confirm != nil { return .review }
        if model.inCall || ![.idle, .done].contains(model.state) { return .active }
        return .idle
    }

    private var base: CGSize { notch ?? Theme.Island.plainNotch }
    /// The notch's own width stays empty: the camera is there.
    private var gap: CGFloat { notch?.width ?? 0 }
    private var leftWidth: CGFloat {
        switch phase {
        case .idle: return 0
        case .active: return 128
        case .compose: return 260
        case .review: return 160
        }
    }
    private var rightWidth: CGFloat {
        switch phase {
        case .idle: return 0
        case .active: return buttons.isEmpty ? 44 : CGFloat(buttons.count) * 52 + 12
        case .compose: return 0
        case .review: return 160
        }
    }
    /// Both sides as wide as the wider one, so the gap stays exactly over the camera.
    private var side: CGFloat { max(leftWidth, rightWidth) }
    private var width: CGFloat { phase == .idle ? (notch?.width ?? Theme.Island.idlePill.width) : gap + 2 * side }

    private var buttons: [(String, String, () -> Void)] {
        var b: [(String, String, () -> Void)] = []
        if [.listening, .thinking, .working, .paused].contains(model.state) && !(model.inCall && model.state == .listening) {
            b.append(("Stop", "Stop the task", { model.onStop?() }))
        }
        if model.inCall { b.append(("End", "End the call", { model.endCall() })) }
        return b
    }

    /// Who has the turn, in one word: you are talking, he is on it, or he waits for you.
    private var turnWord: String {
        switch model.state {
        case .listening: return "Listening"
        case .thinking, .working: return "Working"
        case .waiting, .paused: return "Your turn"
        case .error: return "Didn't work"
        default: return model.inCall ? "Your turn" : ""
        }
    }

    /// The step being done, or nothing: no "Thinking", no "busy". The motion says that.
    private var label: String {
        switch model.state {
        case .working, .waiting, .paused: return model.labelText
        case .error: return model.labelText
        default: return ""
        }
    }

    var body: some View {
        content
            .frame(width: width, height: phase == .idle ? (notch?.height ?? Theme.Island.idlePill.height) : base.height)
            .background(IslandShape(radius: phase == .idle ? min(10, base.height / 3) : min(14, base.height / 2), ear: phase == .idle ? 0 : Theme.Island.ear).fill(Color.black))
            .clipShape(IslandShape(radius: min(14, base.height / 2), ear: phase == .idle ? 0 : Theme.Island.ear))
            .contentShape(Rectangle())
            .environment(\.colorScheme, .dark)
            .animation(Theme.Island.spring, value: "\(phase)-\(leftWidth)-\(rightWidth)")
            .onHover { if model.confirm != nil { model.hoverConfirm($0) } }
            .accessibilityElement(children: .contain)
    }

    @ViewBuilder private var content: some View {
        if phase == .idle {
            Color.clear
        } else {
            HStack(spacing: 0) {
                left.frame(width: side, alignment: .leading).clipped()
                Color.clear.frame(width: gap)
                right.frame(width: side, alignment: .trailing).clipped()
            }
            .transition(.opacity)
        }
    }

    @ViewBuilder private var left: some View {
        switch phase {
        case .compose: composer.padding(.leading, 16)
        case .review:
            if let c = model.confirm {
                Text(c.summary).font(.system(size: 12, weight: .medium)).foregroundStyle(Theme.Island.text)
                    .lineLimit(1).truncationMode(.tail).padding(.leading, 16)
                    .accessibilityLabel("Allow: \(c.summary)")
            }
        default:
            HStack(spacing: 9) {
                IslandMotion(model: model, time: time).frame(width: 22)
                Text(turnWord).font(.system(size: 12, weight: .medium)).foregroundStyle(model.state == .error ? Theme.Island.error : Theme.Island.text)
                    .lineLimit(1)
            }
            .padding(.leading, 12)
            .accessibilityLabel(label.isEmpty ? model.state.word : label)
        }
    }

    @ViewBuilder private var right: some View {
        switch phase {
        case .review:
            if let c = model.confirm {
                HStack(spacing: 12) {
                    Text("\(Int(c.remaining(at: time).rounded(.up)))").font(.system(size: 11).monospacedDigit())
                        .foregroundStyle(Theme.Island.secondary)
                    PlainButton(title: "Cancel", label: "Cancel this step") { model.answerConfirm(false) }.keyboardShortcut(.cancelAction)
                    PlainButton(title: "Allow", label: "Allow this step", strong: true) { model.answerConfirm(true) }.keyboardShortcut(.defaultAction)
                }
                .padding(.trailing, 14)
            }
        case .compose:
            Color.clear
        default:
            HStack(spacing: 14) {
                if buttons.isEmpty {
                    LevelBars(level: model.inCall ? model.micLevel : 0)
                } else {
                    ForEach(Array(buttons.enumerated()), id: \.offset) { _, b in
                        PlainButton(title: b.0, label: b.1, action: b.2)
                    }
                }
            }
            .padding(.trailing, 14)
        }
    }

    private var composer: some View {
        ZStack(alignment: .leading) {
            if model.draft.isEmpty {
                Text("Ask anything").foregroundStyle(Theme.Island.secondary).allowsHitTesting(false)
            }
            TextField("", text: $model.draft)
                .textFieldStyle(.plain)
                .foregroundStyle(Theme.Island.text)
                .focused($typing)
                .onSubmit { model.submit() }
                .onExitCommand { model.compose(false) }
                .accessibilityLabel("Task")
            Button("") { model.call(true) }
                .keyboardShortcut("d", modifiers: .command)
                .buttonStyle(.plain).frame(width: 0, height: 0).opacity(0).accessibilityHidden(true)
        }
        .font(.system(size: 13))
        .onAppear { typing = true }
        .onDisappear { typing = false }
    }
}

/// What the left side of the island shows instead of words: the user's voice as
/// bars that follow it, or, while the model works, three dots that travel.
struct IslandMotion: View {
    @ObservedObject var model: BuddyModel
    let time: Double
    var body: some View {
        let hearing = model.state == .listening || (model.inCall && model.state == .idle)
        if hearing {
            Wave(level: model.micLevel, time: time)
        } else if model.state == .error {
            Circle().fill(Theme.Island.error).frame(width: 6, height: 6)
        } else {
            HStack(spacing: 3) {
                ForEach(0..<3) { i in
                    let phase = (time * 2.2 - Double(i) * 0.22).truncatingRemainder(dividingBy: 1)
                    let k = Motion_.reduce ? 0.6 : 0.35 + 0.65 * max(0, sin(phase * .pi))
                    Circle().fill(Theme.Island.text.opacity(k)).frame(width: 4, height: 4)
                        .offset(y: Motion_.reduce ? 0 : -2 * max(0, sin(phase * .pi)))
                }
            }
            .accessibilityLabel(model.state == .working ? "Working" : "Thinking")
        }
    }
}
typealias Motion_ = Theme.Motion

/// Five bars that rise with the voice and idle in a slow ripple.
struct Wave: View {
    let level: Double
    let time: Double
    var body: some View {
        let k = min(1, max(0, level * 1.6))
        HStack(alignment: .center, spacing: 2) {
            ForEach(0..<5) { i in
                let idle = Motion_.reduce ? 0 : 0.18 * (1 + sin(time * 3 + Double(i) * 0.9))
                RoundedRectangle(cornerRadius: 1).fill(Theme.Island.text)
                    .frame(width: 2.5, height: 3 + 12 * max(idle, k * [0.5, 0.85, 1, 0.75, 0.45][i]))
            }
        }
        .frame(height: 16)
        .accessibilityLabel("Listening")
    }
}

/// An answer, in a plain black pill near a bottom corner, typed out as if spoken.
/// It grows with the text and goes once read.
struct ReplyPill: View {
    let bubble: BuddyModel.Bubble
    let time: Double
    var body: some View {
        let words = bubble.text.split(separator: " ", omittingEmptySubsequences: true)
        let n = Motion_.reduce ? words.count : min(words.count, max(1, Int((time - bubble.start) * 9) + 1))  // about 9 words a second
        let shown = words.prefix(n).joined(separator: " ")
        Text(shown)
            .font(.system(size: 14, weight: .medium))
            .foregroundStyle(Color.white)
            .lineLimit(4)
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: 520)
            .padding(.horizontal, 18)
            .padding(.vertical, 9)
            .background(Capsule(style: .continuous).fill(Color.black))
            .overlay(Capsule(style: .continuous).strokeBorder(Color.white.opacity(0.22), lineWidth: 1))
            .shadow(color: .black.opacity(0.25), radius: 8, y: 2)
            .fixedSize()
            .animation(Theme.Island.spring, value: n)
            .accessibilityLabel(bubble.text)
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
