#if DEBUG
import AppKit
import SwiftUI

/// Debug only: draws the real overlay (island, pointer, ink, notes) offscreen
/// over a stand-in desktop, once per state, screen and theme, and writes 2x
/// PNGs: the whole screen, and a crop of the top centre. Nothing is put on
/// screen and no input is posted.
///
///   FREEFALL_UI_SNAPSHOTS=/path/to/dir freefall-client overlay < /dev/null
enum UISnapshots {
    /// A simulated screen: its size, menu bar height and notch (if any).
    struct Screen {
        let name: String
        let size: CGSize
        let menuBar: CGFloat
        let notch: CGRect?
    }

    static let screens: [Screen] = [
        // 14-inch MacBook Pro: 1512 x 982 points, a 185 x 32 pt notch at top centre.
        Screen(name: "notch", size: CGSize(width: 1512, height: 982), menuBar: 32,
               notch: CGRect(x: (1512 - 185) / 2, y: 0, width: 185, height: 32)),
        Screen(name: "plain", size: CGSize(width: 1440, height: 900), menuBar: 24, notch: nil),
    ]

    /// Stand-in window and its controls, relative to the window.
    static let cardSize = CGSize(width: 420, height: 240)
    static func card(_ s: Screen) -> CGRect {
        CGRect(x: s.size.width / 2 - 260, y: 250, width: cardSize.width, height: cardSize.height)
    }
    static func field(_ s: Screen) -> CGRect { let c = card(s); return CGRect(x: c.minX + 16, y: c.minY + 82, width: 220, height: 26) }
    static func button(_ s: Screen) -> CGRect { let c = card(s); return CGRect(x: c.minX + 244, y: c.minY + 82, width: 64, height: 26) }

    struct Scene {
        let name: String
        let build: (BuddyModel, Screen, Double) -> Void
    }

    static func scenes() -> [Scene] {
        func settle(_ m: BuddyModel, _ t: Double) { m.advance(pointer: .zero, now: t) }
        func mid(_ r: CGRect) -> CGPoint { CGPoint(x: r.midX, y: r.midY) }
        return [
            Scene(name: "idle") { m, _, t in settle(m, t + 0.5) },
            Scene(name: "listening") { m, _, t in
                m.setLabel("Listening")
                m.setMicLevel(0.6)
                settle(m, t + 0.4)
                settle(m, t + 0.8)
            },
            Scene(name: "thinking") { m, _, t in
                m.setLabel("Thinking", detail: "Reading the screen")
                settle(m, t + 0.6)
            },
            Scene(name: "working") { m, s, t in
                m.setLabel("Working", detail: "Typing \u{201C}Jev\u{201D} in Search")
                m.place(CGPoint(x: s.size.width / 2 + 260, y: 600))
                m.fly(to: mid(field(s)))
                let f = m.flight!
                var k = 0.0
                while k < f.duration * 0.7 { m.advance(pointer: .zero, now: f.startTime + k); k += 1.0 / 60 }
            },
            Scene(name: "click") { m, s, t in
                m.setLabel("Working", detail: "Pressing Search")
                m.place(mid(button(s)))
                m.clickRipple(at: mid(button(s)))
                settle(m, t + 0.04)
            },
            Scene(name: "review") { m, s, t in
                m.place(mid(button(s)))
                m.requestConfirm(id: "s", summary: "Send the message \u{201C}On my way\u{201D} to Alex in Messages", countdown: 10)
                settle(m, m.confirm!.start + 3.4)
            },
            Scene(name: "paused") { m, _, t in
                m.setLabel("Paused")
                settle(m, t + 1)
            },
            Scene(name: "error") { m, _, t in
                m.showError("Can\u{2019}t find the Search field")
                settle(m, t + 1)
            },
            Scene(name: "done") { m, _, t in
                m.set(state: .done)
                m.say("Found Jev Okafor in the Directory. His profile is open in the window behind, with his phone number and desk location.")
                m.sayPointer = CGPoint(x: 1100, y: 500)  // pointer on the right: the pill goes bottom left
                settle(m, m.bubble!.start + 2.4)
            },
            Scene(name: "compose") { m, _, t in
                m.compose(true)
                m.place(CGPoint(x: 900, y: 600))  // compose puts the tip at the real pointer
                settle(m, t + 0.5)
            },
            Scene(name: "compose-text") { m, _, t in
                m.compose(true)
                m.place(CGPoint(x: 900, y: 600))
                m.draft = "Find Jev in the directory"
                settle(m, t + 0.5)
            },
            Scene(name: "guide") { m, s, t in
                m.setLabel("Working", detail: "Showing where to search")
                m.mark("circle", around: field(s), note: "Type the name here")
                m.sticky("Results open in the list below. Press Return after typing the name.")
                m.point(to: mid(button(s)), hold: 30)
                settle(m, t + 1.6)
            },
            Scene(name: "call") { m, _, t in
                m.call(true)
                m.place(CGPoint(x: 900, y: 600))
                m.setMicLevel(0.45)
                settle(m, t + 0.4)
                settle(m, t + 0.8)
            },
        ]
    }

    @MainActor static func renderAll(to dir: String) {
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        for screen in screens {
            for theme in ["light", "dark"] {
                let appearance = NSAppearance(named: theme == "dark" ? .darkAqua : .aqua)!
                NSApp.appearance = appearance
                for s in scenes() {
                    let m = BuddyModel()
                    m.place(CGPoint(x: screen.size.width / 2 + 260, y: 600))
                    s.build(m, screen, BuddyModel.now)
                    let view = SnapshotStage(model: m, screen: screen, dark: theme == "dark")
                        .environment(\.colorScheme, theme == "dark" ? .dark : .light)
                    let base = "\(dir)/\(screen.name)-\(theme)-\(s.name)"
                    appearance.performAsCurrentDrawingAppearance {
                        write(view, size: screen.size, to: base, appearance: appearance)
                    }
                }
            }
        }
    }

    /// Writes `base.png` (the whole screen) and `base-top.png` (the top
    /// centre, 640 x 180 pt), both at 2x.
    @MainActor static func write<V: View>(_ view: V, size: CGSize, to base: String, appearance: NSAppearance) {
        let host = NSHostingView(rootView: view.frame(width: size.width, height: size.height))
        host.appearance = appearance
        host.frame = CGRect(origin: .zero, size: size)
        let window = NSWindow(contentRect: host.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.appearance = appearance
        window.contentView = host
        host.layoutSubtreeIfNeeded()
        host.display()
        guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2), pixelsHigh: Int(size.height * 2),
                                         bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                         colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return }
        rep.size = size
        host.cacheDisplay(in: host.bounds, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: base + ".png"))
        print(base + ".png")
        // Top centre crop, in pixels (the bitmap's origin is top-left).
        let crop = CGRect(x: (size.width / 2 - 320) * 2, y: 0, width: 640 * 2, height: 180 * 2)
        if let cg = rep.cgImage?.cropping(to: crop) {
            let top = NSBitmapImageRep(cgImage: cg)
            try? top.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: base + "-top.png"))
        }
    }
}

/// A stand-in desktop: a wallpaper, a menu bar, the hardware notch (drawn
/// first, so the island must merge with it), one window, and the real overlay.
struct SnapshotStage: View {
    @ObservedObject var model: BuddyModel
    let screen: UISnapshots.Screen
    let dark: Bool

    func hex(_ v: UInt32) -> Color { Color(nsColor: NSColor(hex: v)) }

    var body: some View {
        let card = UISnapshots.card(screen)
        ZStack(alignment: .topLeading) {
            LinearGradient(colors: dark ? [hex(0x0F1626), hex(0x242036), hex(0x3A2A33)]
                                        : [hex(0xDCE6F2), hex(0xEEF1F5), hex(0xF6ECE2)],
                           startPoint: .topLeading, endPoint: .bottomTrailing)
            // Menu bar with a few stand-in items either side.
            Rectangle().fill(dark ? Color.black.opacity(0.3) : Color.white.opacity(0.55)).frame(height: screen.menuBar)
            HStack(spacing: 18) {
                Image(systemName: "apple.logo").font(.system(size: 14, weight: .medium))
                Text("Finder").font(.system(size: 13, weight: .bold))
                ForEach(["File", "Edit", "View", "Go", "Window", "Help"], id: \.self) { Text($0).font(.system(size: 13)) }
                Spacer()
                Image(systemName: "wifi").font(.system(size: 13))
                Image(systemName: "battery.75percent").font(.system(size: 14))
                Text("Thu 18 Dec  09:41").font(.system(size: 13))
            }
            .foregroundStyle(dark ? Color.white : Color.black)
            .padding(.horizontal, 18)
            .frame(width: screen.size.width, height: screen.menuBar)
            if let n = screen.notch {
                UnevenRoundedRectangle(bottomLeadingRadius: 9, bottomTrailingRadius: 9, style: .continuous)
                    .fill(Color.black)
                    .frame(width: n.width, height: n.height)
                    .offset(x: n.minX, y: n.minY)
            }
            window
                .frame(width: card.width, height: card.height)
                .background(RoundedRectangle(cornerRadius: 12).fill(Color(nsColor: .windowBackgroundColor))
                    .shadow(color: .black.opacity(0.25), radius: 22, y: 12))
                .offset(x: card.minX, y: card.minY)
            OverlayRootView(model: model, origin: .zero, size: screen.size, topInset: screen.menuBar, notch: screen.notch)
        }
        .frame(width: screen.size.width, height: screen.size.height)
        .clipped()
    }

    private var window: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 7) {
                Circle().fill(hex(0xFF5F57)).frame(width: 11, height: 11)
                Circle().fill(hex(0xFEBC2E)).frame(width: 11, height: 11)
                Circle().fill(hex(0x28C840)).frame(width: 11, height: 11)
                Spacer()
            }
            Text("Directory").font(.system(size: 17, weight: .semibold)).padding(.top, 4)
            HStack(spacing: 8) {
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundStyle(.secondary)
                    Text("Jev")
                    Spacer()
                }
                .padding(.horizontal, 8)
                .frame(width: 220, height: 26)
                .background(RoundedRectangle(cornerRadius: 7).fill(Color(nsColor: .textBackgroundColor)))
                .overlay(RoundedRectangle(cornerRadius: 7).stroke(.separator))
                Text("Search").font(.system(size: 13, weight: .semibold))
                    .frame(width: 64, height: 26)
                    .background(RoundedRectangle(cornerRadius: 7).fill(.quaternary))
            }
            VStack(alignment: .leading, spacing: 7) {
                ForEach(0..<3, id: \.self) { i in
                    Capsule().fill(.primary.opacity(0.08)).frame(width: [250, 200, 280][i], height: 7)
                }
            }
            .padding(.top, 8)
            Spacer()
        }
        .padding(16)
    }
}

#endif
