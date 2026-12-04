import SwiftUI
import StyleCutKit

/// Starting a production: one question per page (name, camera angles, b-roll, songs, which part of each song).
/// It only asks; every answer is the user's and can be changed later in Edit songs & setups.
struct NewProductionFlow: View {
    @EnvironmentObject var model: RemoteModel
    @Environment(\.dismiss) private var dismiss
    let finished: (_ productionId: String) -> Void

    enum Page: Int, CaseIterable { case name, angles, broll, songs, parts }
    @State private var page: Page = .name
    @State private var name = ""
    @State private var angleCount = 2
    @State private var angleNames: [String] = NewProductionFlow.suggested
    @State private var broll: Bool?
    @State private var importing = false
    @State private var clipping: Song?
    @FocusState private var nameFocused: Bool

    static let suggested = ["Wide", "Close", "Side", "Top", "Angle 5", "Angle 6", "Angle 7", "Angle 8"]
    var songs: [Song] { model.current?.manifest.songs ?? [] }
    var productionId: String? { model.current?.manifest.production.productionId }

    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 18) {
                ProgressView(value: Double(page.rawValue + 1), total: Double(Page.allCases.count)).tint(Theme.accent)
                Text("Question \(page.rawValue + 1) of \(Page.allCases.count)").font(.caption).foregroundStyle(.secondary)
                ScrollView { VStack(alignment: .leading, spacing: 12) { content }.frame(maxWidth: .infinity, alignment: .leading) }
                    .scrollDismissesKeyboard(.interactively)
                Button(nextTitle) { next() }.buttonStyle(PrimaryButtonStyle()).disabled(!canGoOn)
            }
            .padding()
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    if page == .name { Button("Cancel") { dismiss() } }
                    else { Button("Finish later") { done() } }
                }
            }
            .navigationTitle("New production").navigationBarTitleDisplayMode(.inline)
        }
        .interactiveDismissDisabled(page != .name)
        .fileImporter(isPresented: $importing, allowedContentTypes: [.audio], allowsMultipleSelection: true) { r in
            if case .success(let urls) = r { model.importSongs(urls) }
        }
        .sheet(item: $clipping) { s in
            SongClipSheet(song: s, url: model.songAudioURL(s.songId)) { start, end in
                model.update { try $0.setSongClip(s.songId, start: start, end: end) }
            }
            .presentationDetents([.height(430)])
        }
    }

    @ViewBuilder var content: some View {
        switch page {
        case .name:
            question("What's this project called?", "Usually the artist or the video's name.")
            TextField("e.g. Summer video", text: $name).textFieldStyle(.roundedBorder).font(.title3)
                .focused($nameFocused).submitLabel(.next).onSubmit { if canGoOn { next() } }
                .task { try? await Task.sleep(for: .milliseconds(600)); nameFocused = true }
        case .angles:
            question("How many camera angles?", "A camera angle is one place you put the phone. You'll record every song from each one.")
            Stepper(value: $angleCount, in: 1...8) {
                Text(plural(angleCount, "angle")).font(.title3.weight(.semibold))
            }
            Text("Name them so you know where the phone goes:").font(.subheadline).foregroundStyle(.secondary)
            ForEach(0..<angleCount, id: \.self) { i in
                HStack {
                    Text("\(i + 1)").font(.subheadline.monospacedDigit()).foregroundStyle(.secondary).frame(width: 20)
                    TextField("Angle \(i + 1)", text: $angleNames[i]).textFieldStyle(.roundedBorder).submitLabel(.done)
                }
            }
        case .broll:
            question("Will this have b-roll?", "B-roll is extra footage with no music (walking, details, scenery). You can record it whenever you like.")
            choice("Yes, I'll record b-roll", selected: broll == true) { broll = true }
            choice("No b-roll", selected: broll == false) { broll = false }
        case .songs:
            question("Which songs?", "Add the audio file for each song. They come from Files (iCloud Drive, AirDrop, etc.).")
            Button { importing = true } label: { Label("Add songs", systemImage: "plus") }.buttonStyle(.bordered).controlSize(.large)
            ForEach(songs) { s in
                Label(s.name, systemImage: "music.note").padding(.vertical, 2)
            }
        case .parts:
            question("Which part of each song?", "Record the whole song, or pick just the part you need (like the chorus).")
            ForEach(songs) { s in
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(s.name)
                        Text(SongClip.label(s) ?? "Whole song").font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Pick part") { clipping = s }.buttonStyle(.bordered)
                        .disabled(s.durationSec == nil || model.songAudioURL(s.songId) == nil)
                }
                .padding(12).background(Theme.surface2, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            }
        }
    }

    var canGoOn: Bool {
        switch page {
        case .name: return !name.trimmingCharacters(in: .whitespaces).isEmpty
        case .angles: return angleNames.prefix(angleCount).allSatisfy { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
        case .broll: return broll != nil
        case .songs, .parts: return true
        }
    }

    var nextTitle: String {
        switch page {
        case .songs: return songs.isEmpty ? "Skip for now" : "Next"
        case .parts: return "Start recording"
        default: return "Next"
        }
    }

    func next() {
        switch page {
        case .name:
            model.createProduction(name: name.trimmingCharacters(in: .whitespaces))
            page = .angles
        case .angles:
            let names = angleNames.prefix(angleCount).map { $0.trimmingCharacters(in: .whitespaces) }
            model.update { p in for n in names { _ = try p.addAngle(n) } }
            page = .broll
        case .broll:
            if let id = productionId { model.setPlansBroll(broll == true, productionId: id) }
            page = .songs
        case .songs:
            if songs.isEmpty { done() } else { page = .parts }
        case .parts:
            done()
        }
    }

    func done() {
        dismiss()
        if let id = productionId { finished(id) }
    }

    func question(_ title: String, _ detail: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.title2.weight(.bold))
            Text(detail).font(.subheadline).foregroundStyle(.secondary)
        }.padding(.bottom, 6)
    }

    func choice(_ title: String, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack {
                Image(systemName: selected ? "checkmark.circle.fill" : "circle").foregroundStyle(selected ? Theme.accent : .secondary)
                Text(title).foregroundStyle(.primary)
                Spacer()
            }
            .padding(14).background(Theme.surface2, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        }.buttonStyle(.plain)
    }
}
