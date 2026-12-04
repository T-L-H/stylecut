import SwiftUI

/// "Studio dark": the same tokens as the Premiere panel (premiere/styles.css), so both feel like one product.
/// Change the accent here to restyle the app (e.g. "Ink and amber": 0xF0A83A).
enum Theme {
    static let accent = Color(hex: 0x4F9DFF)
    static let bg = Color(hex: 0x111113)
    static let surface = Color(hex: 0x1E1E20)
    static let surface2 = Color(hex: 0x28282B)
    static let line = Color(hex: 0x36363A)
    static let muted = Color(hex: 0x8D8D94)
    static let ok = Color(hex: 0x4CC38A)
    static let warn = Color(hex: 0xE6B450)
    static let rec = Color(hex: 0xFF453A)
}

extension Color {
    init(hex: UInt32) {
        self.init(red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255, blue: Double(hex & 0xFF) / 255)
    }
}

/// A quiet rounded card.
struct CardStyle: ViewModifier {
    var highlighted = false
    func body(content: Content) -> some View {
        content.padding(12)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
                .stroke(highlighted ? Theme.accent : Theme.line, lineWidth: 1))
    }
}
extension View {
    func card(highlighted: Bool = false) -> some View { modifier(CardStyle(highlighted: highlighted)) }
}

/// The one filled button on a screen.
struct PrimaryButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View { Filled(configuration: configuration) }
    private struct Filled: View {
        let configuration: Configuration
        @Environment(\.isEnabled) private var enabled
        var body: some View {
            configuration.label.font(.body.weight(.semibold)).foregroundStyle(.white)
                .padding(.vertical, 12).padding(.horizontal, 18).frame(maxWidth: .infinity)
                .background(Theme.accent.opacity(configuration.isPressed ? 0.8 : 1), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                .opacity(enabled ? 1 : 0.4)
        }
    }
}

/// Big round record / stop button.
struct RecordButton: View {
    let recording: Bool
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            ZStack {
                Circle().stroke(.white.opacity(0.9), lineWidth: 4).frame(width: 74, height: 74)
                if recording {
                    RoundedRectangle(cornerRadius: 6).fill(Theme.rec).frame(width: 30, height: 30)
                } else {
                    Circle().fill(Theme.rec).frame(width: 60, height: 60)
                }
            }
        }
        .accessibilityLabel(recording ? "Stop recording" : "Record")
        .animation(.easeOut(duration: 0.15), value: recording)
    }
}
