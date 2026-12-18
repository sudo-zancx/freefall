#if DEBUG
import AppKit
import SwiftUI

/// Debug only: draws the real overlay (panel, orb, ink, notes) offscreen over
/// a stand-in desktop, once per state and theme, and writes 2x PNGs. Nothing
/// is put on screen and no input is posted.
///
///   FREEFALL_UI_SNAPSHOTS=/path/to/dir freefall-client overlay < /dev/null
enum UISnapshots {
    static let size = CGSize(width: 720, height: 440)
    /// Stand-in window and its controls, in stage points.
    static let card = CGRect(x: 118, y: 150, width: 400, height: 230)
    static let field = CGRect(x: 134, y: 232, width: 220, height: 26)
    static let button = CGRect(x: 362, y: 232, width: 64, height: 26)

    struct Scene {
        let name: String
        let build: (BuddyModel, Double) -> Double  // returns the time to draw at
    }

    static func scenes() -> [Scene] {
        let fieldMid = CGPoint(x: field.midX, y: field.midY), buttonMid = CGPoint(x: button.midX, y: button.midY)
        func settle(_ m: BuddyModel, _ t: Double) -> Double { m.advance(pointer: .zero, now: t); return t }
        func land(_ m: BuddyModel, at p: CGPoint, _ t: Double) { m.place(p) }
        return [
            Scene(name: "listening") { m, t in
                m.setLabel("Listening")
                m.transcript("Find Jev in the company directory and open his profile")
                m.micLevel = 0.62
                return settle(m, t + 0.37)
            },
            Scene(name: "thinking") { m, t in
                m.setLabel("Thinking", detail: "Reading the screen")
                return settle(m, t + 0.62)
            },
            Scene(name: "working") { m, t in
                m.setLabel("Working", detail: "Typing \u{201C}Jev\u{201D} in Search")
                land(m, at: CGPoint(x: 600, y: 340), t)
                m.fly(to: fieldMid)
                let f = m.flight!
                var k = 0.0
                while k < f.duration * 0.62 { m.advance(pointer: .zero, now: f.startTime + k); k += 1.0 / 60 }
                return settle(m, f.startTime + k)
            },
            Scene(name: "review") { m, t in
                land(m, at: buttonMid, t)
                m.requestConfirm(id: "s", summary: "Send the message \u{201C}On my way\u{201D} to Alex in Messages", countdown: 10)
                return settle(m, m.confirm!.start + 3.4)
            },
            Scene(name: "paused") { m, t in
                m.setLabel("Paused")
                return settle(m, t + 1)
            },
            Scene(name: "error") { m, t in
                m.showError("Can\u{2019}t find the Search field")
                return settle(m, t + 1)
            },
            Scene(name: "done") { m, t in
                m.set(state: .done)
                m.say("Found Jev Okafor in the Directory. His profile is open in the window behind.")
                return settle(m, m.bubble!.start + 2.4)
            },
            Scene(name: "compose") { m, t in
                m.compose(true)
                m.place(CGPoint(x: 600, y: 360))
                m.draft = "Find Jev in the directory"
                return settle(m, t + 1)
            },
            Scene(name: "guide") { m, t in
                m.setMode(.guide)
                m.setLabel("Working", detail: "Showing where to search")
                m.mark("circle", around: field, note: "Type the name here")
                m.sticky("Results open in the list below. Press Return after typing the name.")
                m.point(to: buttonMid, hold: 30)
                return settle(m, t + 1.6)
            },
            Scene(name: "call") { m, t in
                m.call(true)
                m.place(CGPoint(x: 600, y: 360))
                m.micLevel = 0.45
                return settle(m, t + 0.8)
            },
            Scene(name: "minimised") { m, t in
                m.setLabel("Working", detail: "Pressing Search")
                land(m, at: buttonMid, t)
                m.minimised = true
                return settle(m, t + 1.2)
            },
        ]
    }

    @MainActor static func renderAll(to dir: String) {
        try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let dock = UserDefaults.standard.string(forKey: "FreefallPanelDock")
        defer { UserDefaults.standard.set(dock, forKey: "FreefallPanelDock") }
        for theme in ["light", "dark"] {
            let appearance = NSAppearance(named: theme == "dark" ? .darkAqua : .aqua)!
            NSApp.appearance = appearance
            for s in scenes() {
                let m = BuddyModel()
                m.dock = .center
                m.place(CGPoint(x: 600, y: 360))
                _ = s.build(m, BuddyModel.now)
                let view = SnapshotStage(model: m, dark: theme == "dark")
                    .environment(\.colorScheme, theme == "dark" ? .dark : .light)
                    .environment(\.snapshotGlass, true)
                appearance.performAsCurrentDrawingAppearance {
                    write(view, to: "\(dir)/\(s.name)-\(theme).png", appearance: appearance)
                }
            }
        }
    }

    @MainActor static func write<V: View>(_ view: V, to path: String, appearance: NSAppearance) {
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
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
        print(path)
    }
}

/// A stand-in desktop: a wallpaper, one window, and the real overlay on top.
struct SnapshotStage: View {
    @ObservedObject var model: BuddyModel
    let dark: Bool

    func hex(_ v: UInt32) -> Color { Color(nsColor: NSColor(hex: v)) }

    var body: some View {
        let card = UISnapshots.card
        ZStack(alignment: .topLeading) {
            LinearGradient(colors: dark ? [hex(0x101830), hex(0x2A2340), hex(0x4A2E3C)]
                                        : [hex(0x9DBDF0), hex(0xCAD6EE), hex(0xF3D2B8)],
                           startPoint: .topLeading, endPoint: .bottomTrailing)
            // A menu bar strip, so the panel's place under it reads.
            Rectangle().fill(dark ? Color.black.opacity(0.25) : Color.white.opacity(0.35)).frame(height: 24)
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
                    .frame(width: UISnapshots.field.width, height: UISnapshots.field.height)
                    .background(RoundedRectangle(cornerRadius: 7).fill(Color(nsColor: .textBackgroundColor)))
                    .overlay(RoundedRectangle(cornerRadius: 7).stroke(.separator))
                    Text("Search").font(.system(size: 13, weight: .semibold))
                        .frame(width: UISnapshots.button.width, height: UISnapshots.button.height)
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
            .frame(width: card.width, height: card.height)
            .background(RoundedRectangle(cornerRadius: 12).fill(Color(nsColor: .windowBackgroundColor))
                .shadow(color: .black.opacity(0.25), radius: 22, y: 12))
            .offset(x: card.minX, y: card.minY)
            OverlayRootView(model: model, origin: .zero, size: UISnapshots.size, topInset: 24)
        }
        .frame(width: UISnapshots.size.width, height: UISnapshots.size.height)
        .clipped()
    }
}

#endif
