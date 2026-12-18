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

/// Freefall's own pointer: a soft glowing orb, centred on the point it acts
/// on. A bright core, a deeper rim, a thin light edge so it reads on any
/// background, and a halo that breathes while it works (still with Reduce
/// Motion). Words and symbols live in the status panel; the orb shows state
/// by colour only.
public struct BuddyView: View {
    public let state: BuddyState
    public var pressed: Bool
    /// Seconds, for the halo's breath. 0 draws it still.
    public var time: Double

    public init(state: BuddyState, pressed: Bool = false, time: Double = 0) {
        self.state = state
        self.pressed = pressed
        self.time = time
    }

    var tint: (core: Color, body: Color, deep: Color, glow: Color) {
        switch state {
        case .waiting, .paused: return (Color(nsColor: NSColor(hex: 0xFFE6A8)), Theme.Palette.hold, Theme.Palette.holdDeep, Theme.Palette.hold)
        case .error: return (Color(nsColor: NSColor(hex: 0xFFC2CF)), Theme.Palette.cutaway, Theme.Palette.cutaway, Theme.Palette.cutaway)
        default: return (Theme.Palette.orbCore, Theme.Palette.orbBody, Theme.Palette.orbDeep, Theme.Palette.orbGlow)
        }
    }

    public var body: some View {
        let c = tint
        let breath = (time == 0 || Theme.Motion.reduce) ? 0.5 : (1 - cos(2 * .pi * time / 1.8)) / 2
        let d = Theme.Orb.diameter
        ZStack {
            // Halo: a soft radial falloff (no blur, so it is cheap at 60 Hz).
            Circle()
                .fill(RadialGradient(colors: [c.glow.opacity(0.42 + 0.12 * breath), c.glow.opacity(0.16), c.glow.opacity(0)],
                                     center: .center, startRadius: d * 0.45, endRadius: d * (1.25 + 0.12 * breath)))
                .frame(width: d * 2.8, height: d * 2.8)
            // Body.
            Circle()
                .fill(RadialGradient(colors: [c.core, c.body, c.deep], center: UnitPoint(x: 0.36, y: 0.32),
                                     startRadius: 0, endRadius: d * 0.62))
                .frame(width: d, height: d)
                .overlay(Circle().strokeBorder(.white.opacity(0.92), lineWidth: 1.6))
                .overlay(  // specular glint
                    Ellipse().fill(.white.opacity(0.75)).frame(width: d * 0.34, height: d * 0.22)
                        .blur(radius: 0.8).offset(x: -d * 0.14, y: -d * 0.2))
                .shadow(color: c.deep.opacity(0.45), radius: 3, y: 1.5)
        }
        .frame(width: 28, height: 28)
        .scaleEffect(pressed ? 0.78 : 1)
        .animation(.spring(response: 0.18, dampingFraction: 0.55), value: pressed)
        .animation(.easeInOut(duration: Theme.Duration.fast), value: state)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

/// The comet behind a moving orb: one tapering stroke through the recent
/// path, brightest at the head. Empty (and so invisible) with Reduce Motion.
struct OrbTrail: View {
    let dots: [BuddyModel.TrailDot]
    let origin: CGPoint

    var body: some View {
        Canvas { c, _ in
            guard dots.count > 1, let head = dots.last else { return }
            let pts = dots.map { CGPoint(x: $0.point.x - origin.x, y: $0.point.y - origin.y) }
            let n = pts.count
            // Three passes, each shorter and wider: one tapering stroke with no beads at the joints.
            for (share, width, alpha) in [(1.0, 1.6, 0.28), (0.62, 3.6, 0.32), (0.3, 6.5, 0.38)] {
                let from = min(n - 2, Int((Double(n - 1) * (1 - share)).rounded(.down)))
                var path = Path()
                path.addLines(Array(pts[from...]))
                c.stroke(path, with: .linearGradient(Gradient(colors: [Theme.Palette.orbGlow.opacity(0), Theme.Palette.orbGlow.opacity(alpha * head.alpha)]),
                                                     startPoint: pts[from], endPoint: pts[n - 1]),
                         style: StrokeStyle(lineWidth: width, lineCap: .round, lineJoin: .round))
            }
        }
        .allowsHitTesting(false)
    }
}
