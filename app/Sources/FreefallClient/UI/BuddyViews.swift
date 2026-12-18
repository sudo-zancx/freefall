import SwiftUI

/// The pointer's outline: a swept wing in a 28 pt box. Tip at (3, 3), which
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

/// The agent's pointer: a plain solid arrow (black, thin white edge) in a
/// 22 pt box whose hotspot is `PointerShape`'s tip, `hotspot`. No glow, no
/// trail, no colour by state. A click is a quick scale tap toward the tip.
public struct BuddyView: View {
    public let state: BuddyState
    public var pressed: Bool
    public var time: Double

    public init(state: BuddyState, pressed: Bool = false, time: Double = 0) {
        self.state = state
        self.pressed = pressed
        self.time = time
    }

    public static let size: CGFloat = 22
    /// The hotspot inside the box.
    public static let hotspot = CGPoint(x: 3 * size / 28, y: 3 * size / 28)

    public var body: some View {
        ZStack {
            PointerShape().stroke(.white, style: StrokeStyle(lineWidth: 2.2, lineJoin: .round))
            PointerShape().fill(.black)
        }
        .frame(width: Self.size, height: Self.size)
        .scaleEffect(pressed ? 0.84 : 1, anchor: UnitPoint(x: 3.0 / 28, y: 3.0 / 28))
        .animation(Theme.Motion.reduce ? nil : .easeOut(duration: 0.08), value: pressed)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}
