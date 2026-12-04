import SwiftUI

/// The walkthrough behind the "?" button (also shown once on first launch). The Premiere panel tells the same
/// story from the Mac's side (premiere/src/tutorial.js). Keep the two in step.
struct TutorialView: View {
    struct Page: Identifiable { let id = UUID(); let icon: String; let title: String; let body: String }
    static let pages: [Page] = [
        Page(icon: "sparkles", title: "Welcome to StyleCut",
             body: "Record a performance for every song from a few camera setups. On the Mac you edit one song by hand, and StyleCut builds the others the same way. You stay the director."),
        Page(icon: "music.note.list", title: "Add songs and setups",
             body: "Tap + to start a production: StyleCut asks how many camera angles, whether you'll film b-roll, which songs and which part of each, then sets it all up. Change or add more any time on the Record tab. A reference photo per setup (⋯ → Edit songs & setups) helps you put the camera back in the same place."),
        Page(icon: "record.circle", title: "Record setup by setup",
             body: "The Record tab picks the next song for the setup you're on. Flip to the selfie camera at the top right; a countdown gives you time to get in place. Wear your AirPods to hear the song; the iPhone's own mic records you. Takes hold only your footage; the phone notes exactly when the song started, so the Mac lines every take up with the music. Only need part of a song? Tap the song → Part to record. Watch each take, then keep it or retake it."),
        Page(icon: "camera.rotate", title: "Move the camera when asked",
             body: "When every song is done from one setup, StyleCut shows the next setup's photo and notes. Nothing changes until you tap “Camera is ready”."),
        Page(icon: "desktopcomputer", title: "Send to your Mac",
             body: "Pair once with StyleCut Bridge on the Mac by scanning its code. Takes then go over by themselves and are sorted by song and setup."),
        Page(icon: "lightbulb", title: "Check what it learned",
             body: "After the Mac learns from your master edit, “What I learned” shows up under Questions. Tap a choice to watch that moment, and the same moment in a new song, then mark it “My style” or “Not my style”. Only your style is reused."),
        Page(icon: "checkmark.bubble", title: "Watch and approve",
             body: "When the Mac has made the other songs, each edit shows up under Questions. Watch it, then tap “Approve export” or “Needs changes” with a note. Before that, the Mac can send two rough cuts so you can pick Strict or Adaptive."),
    ]

    @Environment(\.dismiss) private var dismiss
    @AppStorage("tutorialSeen") private var seen = false
    @State private var page = 0

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Spacer()
                Button("Skip") { finish() }.foregroundStyle(Theme.muted).padding()
            }
            TabView(selection: $page) {
                ForEach(Array(Self.pages.enumerated()), id: \.offset) { i, p in
                    VStack(spacing: 18) {
                        Spacer()
                        Image(systemName: p.icon).font(.system(size: 44, weight: .regular)).foregroundStyle(Theme.accent)
                            .frame(width: 96, height: 96).background(Theme.accent.opacity(0.14), in: Circle())
                        Text(p.title).font(.title2.weight(.bold)).multilineTextAlignment(.center)
                        Text(p.body).font(.body).foregroundStyle(.secondary).multilineTextAlignment(.center)
                            .fixedSize(horizontal: false, vertical: true).padding(.horizontal, 28)
                        Spacer(); Spacer()
                    }.tag(i)
                }
            }
            .tabViewStyle(.page(indexDisplayMode: .always))
            Button(page == Self.pages.count - 1 ? "Get started" : "Next") {
                if page == Self.pages.count - 1 { finish() } else { withAnimation { page += 1 } }
            }
            .buttonStyle(PrimaryButtonStyle()).padding(.horizontal, 24).padding(.bottom, 24)
        }
        .background(Theme.bg.ignoresSafeArea())
    }

    func finish() { seen = true; dismiss() }
}
