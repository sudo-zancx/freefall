import AppKit
import SwiftUI

/// A self-contained backdrop for overlay demos and screenshots: an Altitude
/// sky with a small search card, so captures never include the user's own
/// windows. Used by `freefall-client overlay-demo` and the app's onboarding preview.
public struct DemoStageView: View {
    @ObservedObject var card: DemoCard
    public init(card: DemoCard) { self.card = card }

    public var body: some View {
        ZStack {
            Theme.Gradient.altitude
            VStack(alignment: .leading, spacing: 12) {
                HStack(spacing: 6) {
                    Circle().fill(Color(nsColor: NSColor(hex: 0xFF5F57))).frame(width: 11, height: 11)
                    Circle().fill(Color(nsColor: NSColor(hex: 0xFEBC2E))).frame(width: 11, height: 11)
                    Circle().fill(Color(nsColor: NSColor(hex: 0x28C840))).frame(width: 11, height: 11)
                    Spacer()
                }
                Text("Directory").font(Theme.Typography.title).foregroundStyle(Color(nsColor: NSColor(hex: 0x15171C)))
                HStack(spacing: 8) {
                    HStack(spacing: 6) {
                        Image(systemName: "magnifyingglass").font(.system(size: 11)).foregroundStyle(.gray)
                        Text(card.query.isEmpty ? "Search" : card.query)
                            .font(Theme.Typography.body)
                            .foregroundStyle(card.query.isEmpty ? Color.gray : Color(nsColor: NSColor(hex: 0x15171C)))
                        Spacer()
                    }
                    .padding(.horizontal, 8)
                    .frame(width: 220, height: 26)
                    .background(RoundedRectangle(cornerRadius: 7).fill(.white))
                    .overlay(RoundedRectangle(cornerRadius: 7).stroke(card.query.isEmpty ? Color.black.opacity(0.12) : Color.black.opacity(0.35), lineWidth: card.query.isEmpty ? 0.5 : 1.5))
                    Text("Search").font(Theme.Typography.headline).foregroundStyle(Color(nsColor: NSColor(hex: 0x15171C)))
                        .padding(.horizontal, 10).frame(height: 26)
                        .background(RoundedRectangle(cornerRadius: 7).fill(Color(nsColor: NSColor(hex: 0xF2F3F5))))
                        .overlay(RoundedRectangle(cornerRadius: 7).stroke(Color.black.opacity(0.12), lineWidth: 0.5))
                }
                Text(card.result).font(Theme.Typography.mono).foregroundStyle(Color(nsColor: NSColor(hex: 0x5A606C)))
                Spacer()
            }
            .padding(16)
            .frame(width: 360, height: 190)
            .background(
                RoundedRectangle(cornerRadius: 12).fill(.white)
                    .shadow(color: Color(white: 0, opacity: 0.18), radius: 20, y: 12)
            )
            .environment(\.colorScheme, .light)
            .offset(x: -60, y: -20)
        }
    }
}

public final class DemoCard: ObservableObject {
    @Published public var query = ""
    @Published public var result = "No search yet"
    public init() {}
}

/// The pointer and the status panel in every state, for review screenshots.
public struct BuddySheetView: View {
    public init() {}

    static func model(_ state: BuddyState, _ text: String, say: String? = nil, confirm: String? = nil) -> BuddyModel {
        let m = BuddyModel()
        if let confirm { m.requestConfirm(id: "sheet", summary: confirm, countdown: 10) } else { m.set(state: state, text: text) }
        if let say { m.bubble = .init(text: say, style: .transcript, start: BuddyModel.now) }
        return m
    }
    let models: [BuddyModel] = [
        model(.listening, "Listening"), model(.thinking, "Thinking"), model(.working, "Pressing Equals"),
        model(.paused, "Paused"), model(.error, "Can't find Search"), model(.done, "Done"),
    ]
    let reply = model(.done, "Done", say: "12 × 12 is 144. The result is in Calculator.")
    let ask = model(.waiting, "", confirm: "Send the message to Alex in Messages?")

    public var body: some View {
        VStack(spacing: 22) {
            HStack(spacing: 34) {
                ForEach([BuddyState.working, .waiting, .error], id: \.self) { s in
                    BuddyView(state: s).scaleEffect(3).frame(width: 90, height: 90)
                }
                BuddyView(state: .working)
                Image(nsImage: NSCursor.arrow.image)  // the system pointer, for scale
            }
            LazyVGrid(columns: [GridItem(.fixed(210)), GridItem(.fixed(210)), GridItem(.fixed(210))], spacing: 14) {
                ForEach(Array(models.enumerated()), id: \.offset) { _, m in StatusPanel(model: m, time: BuddyModel.now) }
            }
            HStack(alignment: .top, spacing: 20) {
                StatusPanel(model: reply, time: BuddyModel.now)
                StatusPanel(model: ask, time: BuddyModel.now)
            }
        }
        .padding(28)
        .frame(width: 780)
        .background(Theme.Gradient.altitude)
    }
}
