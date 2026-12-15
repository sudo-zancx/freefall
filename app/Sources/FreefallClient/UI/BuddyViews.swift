import SwiftUI

/// Freefall's own pointer: a swept wing in a 28 pt box. Tip at (3, 3), which
/// is the hotspot; the trailing edge is one concave curve, so it never reads
/// as the system arrow.
public struct PointerShape: Shape {
    public init() {}
    public func path(in rect: CGRect) -> Path {
        let k = min(rect.width, rect.height) / 28
        func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: rect.minX + x * k, y: rect.minY + y * k) }
        // Corners are cut short and bridged by quadratic curves through the
        // true corner, so the trailing edge stays one smooth sweep.
        var path = Path()
        path.move(to: p(5.2, 3.8))
        path.addLine(to: p(22.6, 10.0))
        path.addQuadCurve(to: p(22.7, 12.4), control: p(25.4, 11.0))
        path.addQuadCurve(to: p(12.4, 22.7), control: p(14.4, 14.4))
        path.addQuadCurve(to: p(10.0, 22.6), control: p(11.0, 25.4))
        path.addLine(to: p(3.8, 5.2))
        path.addQuadCurve(to: p(5.2, 3.8), control: p(3.0, 3.0))
        path.closeSubpath()
        return path
    }
}

/// The pointer as drawn on screen: solid colour, white keyline, one soft
/// shadow, like the system pointer. State shows as colour only; words and
/// symbols are in the status panel.
public struct BuddyView: View {
    public let state: BuddyState
    public var pressed: Bool

    public init(state: BuddyState, pressed: Bool = false) {
        self.state = state
        self.pressed = pressed
    }

    var color: Color {
        switch state {
        case .waiting, .paused: return Theme.Palette.hold
        case .error: return Theme.Palette.cutaway
        default: return Theme.Palette.pointer
        }
    }

    public var body: some View {
        ZStack {
            PointerShape().stroke(.white, style: StrokeStyle(lineWidth: 3.2, lineJoin: .round))
            PointerShape().fill(color)
        }
        .frame(width: 28, height: 28)
        .compositingGroup()
        .shadow(color: .black.opacity(0.28), radius: 2.5, y: 1.5)
        .scaleEffect(pressed ? 0.86 : 1, anchor: UnitPoint(x: 3 / 28, y: 3 / 28))
        .animation(.easeOut(duration: 0.09), value: pressed)
        .animation(.easeInOut(duration: Theme.Duration.fast), value: state)
        .accessibilityHidden(true)
    }
}
