import SwiftUI
import UserNotifications
import PhotosUI
import AVKit
import StyleCutKit

@main
struct StyleCutRemoteApp: App {
    @UIApplicationDelegateAdaptor(NotificationDelegate.self) private var notifications
    @StateObject private var model = RemoteModel()
    @Environment(\.scenePhase) private var phase
    var body: some Scene {
        WindowGroup {
            RootView().environmentObject(model).preferredColorScheme(.dark).tint(Theme.accent)
                .onAppear { notifications.model = model; model.client?.start() }
                // the Bridge's pairing code (scanned with the Camera app, or sent to the Simulator in debug builds)
                .onOpenURL { url in if model.client?.pair(with: url) == true { model.client?.resume() } }
        }
        .onChange(of: phase) { _, p in
            if p == .active { model.client?.resume() }
            if p == .background { model.client?.enteredBackground() }
        }
    }
}

/// Shows question banners while the app is open and opens the question when its notification is tapped.
final class NotificationDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    weak var model: RemoteModel?
    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .sound, .list]
    }
    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        if let id = response.notification.request.content.userInfo["reviewItemId"] as? String {
            await MainActor.run { model?.openReviewItemId = id }
        }
    }
}

struct RootView: View {
    @EnvironmentObject var model: RemoteModel
    @State private var newName = ""
    @State private var creating = false
    @State private var tutorial = false
    @State private var deleting: ProductionStore?
    @AppStorage("tutorialSeen") private var tutorialSeen = false

    var body: some View {
        // the current walkthrough step sits above the whole navigation stack, so it stays on every screen and
        // pushes the navigation bar (and its back button) down instead of covering it
        VStack(spacing: 0) {
            if let c = model.client { WalkthroughGuide(client: c) }
            stack
        }
        .background(Color(.systemBackground).ignoresSafeArea())
    }

    var stack: some View {
        NavigationStack {
            List {
                if let c = model.client { ReviewEntrySection(client: c) }
                if model.productions.isEmpty {
                    Section {
                        VStack(alignment: .leading, spacing: 10) {
                            Image(systemName: "film.stack").font(.largeTitle).foregroundStyle(Theme.accent)
                            Text("Start your first production").font(.title3.weight(.semibold))
                            Text("A production is one shoot: your songs, your camera setups and every take.")
                                .font(.subheadline).foregroundStyle(.secondary)
                            Button("New production") { creating = true }.buttonStyle(PrimaryButtonStyle()).padding(.top, 4)
                            Button("How StyleCut works") { tutorial = true }.frame(maxWidth: .infinity).font(.subheadline)
                        }.padding(.vertical, 8)
                    }
                }
                ForEach(model.productions, id: \.manifest.production.productionId) { p in
                    NavigationLink(value: p.manifest.production.productionId) {
                        VStack(alignment: .leading) {
                            Text(p.manifest.production.name).font(.headline)
                            Text("\(plural(p.manifest.songs.count, "song")) · \(plural(p.manifest.angles.count, "setup")) · \(plural(p.manifest.takes.count, "take"))")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .swipeActions { Button("Delete", role: .destructive) { deleting = p } }
                    .contextMenu { Button("Delete production", systemImage: "trash", role: .destructive) { deleting = p } }
                }
            }
            .navigationTitle("Productions")
            .confirmationDialog("Delete “\(deleting?.manifest.production.name ?? "")”?",
                                isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
                                titleVisibility: .visible) {
                Button("Delete from this iPhone", role: .destructive) { if let p = deleting { model.deleteProduction(p) }; deleting = nil }
                Button("Cancel", role: .cancel) { deleting = nil }
            } message: {
                Text("Its songs, setups and takes are removed from this iPhone. Copies already in Photos and on your Mac stay.")
            }
            .navigationDestination(for: ReviewRoute.self) { r in
                if let c = model.client {
                    switch r {
                    case .list: ReviewListView(client: c)
                    case .item(let id): ReviewItemView(client: c, itemId: id)
                    }
                }
            }
            .sheet(item: Binding(get: { model.openReviewItemId.map(ReviewSheetID.init) }, set: { model.openReviewItemId = $0?.id })) { r in
                if let c = model.client { NavigationStack { ReviewItemView(client: c, itemId: r.id) } }
            }
            .navigationDestination(for: String.self) { id in
                ProductionView().onAppear { model.current = model.productions.first { $0.manifest.production.productionId == id } }
            }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button { tutorial = true } label: { Image(systemName: "questionmark.circle") }.accessibilityLabel("Tutorial")
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button { creating = true } label: { Image(systemName: "plus") }.accessibilityLabel("New production")
                }
            }
            .fullScreenCover(isPresented: $tutorial) { TutorialView() }
            .onAppear { if !tutorialSeen { tutorial = true } }
            .alert("New production", isPresented: $creating) {
                TextField("Name", text: $newName)
                Button("Create") { model.createProduction(name: newName); newName = "" }
                Button("Cancel", role: .cancel) {}
            }
            .alert("Error", isPresented: Binding(get: { model.lastError != nil }, set: { if !$0 { model.lastError = nil } })) {
                Button("OK") { model.lastError = nil }
            } message: { Text(model.lastError ?? "") }
        }
    }
}

struct ProductionView: View {
    @EnvironmentObject var model: RemoteModel
    @State private var tab = "record"
    var ready: Bool { !(model.current?.manifest.songs.isEmpty ?? true) && !(model.current?.manifest.angles.isEmpty ?? true) }
    var body: some View {
        TabView(selection: $tab) {
            Group {
                if ready { RecordView() } else { SetupFirstView() }
            }.tabItem { Label("Record", systemImage: "record.circle") }.tag("record")
            MatrixView().tabItem { Label("Progress", systemImage: "square.grid.3x3") }.tag("progress")
            TakesView().tabItem { Label("Takes", systemImage: "film") }.tag("takes")
            TransfersView().tabItem { Label("Mac", systemImage: "desktopcomputer") }.tag("mac")
        }
        .navigationTitle(model.current?.manifest.production.name ?? "")
        .navigationBarTitleDisplayMode(.inline)
    }
}

/// Record tab before there is anything to record: add songs and camera setups right here.
struct SetupFirstView: View {
    @EnvironmentObject var model: RemoteModel
    @State private var importing = false
    @State private var addingSetup = false
    var songs: Int { model.current?.manifest.songs.count ?? 0 }
    var setups: Int { model.current?.manifest.angles.count ?? 0 }
    var body: some View {
        VStack(spacing: 14) {
            Spacer()
            Image(systemName: "record.circle").font(.system(size: 40)).foregroundStyle(Theme.accent)
            Text("Get ready to record").font(.title3.weight(.semibold))
            Text("Add your songs and the camera setups you'll film from. You can add more any time from the Record screen.")
                .font(.subheadline).foregroundStyle(.secondary).multilineTextAlignment(.center).padding(.horizontal, 32)
            VStack(spacing: 10) {
                step(done: songs > 0, text: songs > 0 ? "\(songs) song\(songs == 1 ? "" : "s")" : "Add songs (audio files)") { importing = true }
                step(done: setups > 0, text: setups > 0 ? "\(setups) camera setup\(setups == 1 ? "" : "s")" : "Add a camera setup") { addingSetup = true }
            }.padding(.horizontal, 32)
            Spacer()
        }
        .addSongsAndSetups(importing: $importing, addingSetup: $addingSetup)
    }

    func step(done: Bool, text: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack {
                Image(systemName: done ? "checkmark.circle.fill" : "plus.circle.fill").foregroundStyle(done ? Theme.ok : Theme.accent)
                Text(text).foregroundStyle(.primary)
                Spacer()
                if done { Image(systemName: "plus").font(.caption).foregroundStyle(.secondary) }
            }
            .padding(14).background(Theme.surface2, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        }
        .buttonStyle(.plain)
    }
}

func plural(_ n: Int, _ word: String) -> String { "\(n) \(word)\(n == 1 ? "" : "s")" }

/// "Add songs" (audio files) and "Add a camera setup" (just a name), shared by the Record screen and its first-run page.
struct AddSongsAndSetups: ViewModifier {
    @EnvironmentObject var model: RemoteModel
    @Binding var importing: Bool
    @Binding var addingSetup: Bool
    @State private var name = ""
    func body(content: Content) -> some View {
        content
            .fileImporter(isPresented: $importing, allowedContentTypes: [.audio], allowsMultipleSelection: true) { r in
                if case .success(let urls) = r { model.importSongs(urls) }
            }
            .alert("New camera setup", isPresented: $addingSetup) {
                TextField("e.g. Wide, Close, Side", text: $name)
                Button("Add") { model.update { _ = try $0.addAngle(name) }; name = "" }
                Button("Cancel", role: .cancel) { name = "" }
            } message: { Text("Add a reference photo and notes later in Edit songs & setups.") }
    }
}

extension View {
    func addSongsAndSetups(importing: Binding<Bool>, addingSetup: Binding<Bool>) -> some View {
        modifier(AddSongsAndSetups(importing: importing, addingSetup: addingSetup))
    }
}

// MARK: Setup — dynamic songs and angles

struct SetupView: View {
    @EnvironmentObject var model: RemoteModel
    @State private var importing = false
    @State private var newAngle = ""
    @State private var confirmDelete: (kind: String, id: String)?

    var body: some View {
        List {
            Section("Songs") {
                ForEach(model.current?.manifest.songs ?? []) { s in
                    VStack(alignment: .leading) {
                        TextField("Name", text: Binding(get: { s.name }, set: { n in model.update { try $0.renameSong(s.songId, to: n) } }))
                        Text(s.audioAssetId == nil ? "No audio file" : "\(s.originalFilename ?? "") · \(Int(s.durationSec ?? 0))s" + (SongClip.label(s).map { " · records \($0)" } ?? ""))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    .swipeActions { Button("Remove", role: .destructive) { remove("song", s.songId) } }
                }
                .onMove { from, to in model.update { $0.moveSongs(from: from, to: to) } }
                Button("Import songs (audio files)…") { importing = true }
            }
            Section("Camera angles") {
                ForEach(model.current?.manifest.angles ?? []) { a in
                    AngleRow(angle: a).swipeActions { Button("Remove", role: .destructive) { remove("angle", a.angleId) } }
                }
                .onMove { from, to in model.update { $0.moveAngles(from: from, to: to) } }
                HStack {
                    TextField("New angle name", text: $newAngle)
                    Button("Add") { model.update { _ = try $0.addAngle(newAngle) }; newAngle = "" }.disabled(newAngle.isEmpty)
                }
            }
        }
        .toolbar { EditButton() }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.audio], allowsMultipleSelection: true) { r in
            if case .success(let urls) = r { model.importSongs(urls) }
        }
        .confirmationDialog("This has recorded takes. Remove it from the production? Video files are kept.",
                            isPresented: Binding(get: { confirmDelete != nil }, set: { if !$0 { confirmDelete = nil } }), titleVisibility: .visible) {
            Button("Remove", role: .destructive) {
                if let c = confirmDelete {
                    model.update { c.kind == "song" ? try $0.removeSong(c.id, confirmed: true) : try $0.removeAngle(c.id, confirmed: true) }
                }
                confirmDelete = nil
            }
        }
    }

    private func remove(_ kind: String, _ id: String) {
        model.update { p in
            do { try kind == "song" ? p.removeSong(id) : p.removeAngle(id) }
            catch ProductionStore.StoreError.needsConfirmation(_) { confirmDelete = (kind, id) }
        }
    }
}

struct AngleRow: View {
    @EnvironmentObject var model: RemoteModel
    let angle: CameraAngle
    @State private var pick: PhotosPickerItem?
    var body: some View {
        HStack(alignment: .top) {
            PhotosPicker(selection: $pick, matching: .images) {
                if let img = model.referenceImage(for: angle) {
                    Image(uiImage: img).resizable().scaledToFill().frame(width: 56, height: 56).clipped().cornerRadius(6)
                } else {
                    Image(systemName: "photo.badge.plus").frame(width: 56, height: 56).background(.gray.opacity(0.2), in: RoundedRectangle(cornerRadius: 6))
                }
            }
            VStack(alignment: .leading) {
                TextField("Name", text: Binding(get: { angle.name }, set: { n in model.update { try $0.renameAngle(angle.angleId, to: n) } }))
                TextField("Filming notes", text: Binding(get: { angle.filmingInstructions ?? "" }, set: { n in
                    model.update { p in if let i = p.manifest.angles.firstIndex(where: { $0.angleId == angle.angleId }) { p.manifest.angles[i].filmingInstructions = n } }
                })).font(.caption)
            }
        }
        .onChange(of: pick) { _, item in
            Task { if let data = try? await item?.loadTransferable(type: Data.self) { model.setReferenceImage(data, for: angle.angleId) } }
        }
    }
}

// MARK: Recording matrix

struct MatrixView: View {
    @EnvironmentObject var model: RemoteModel
    var body: some View {
        ScrollView([.horizontal, .vertical]) {
            if let p = model.current {
                Grid(alignment: .leading, horizontalSpacing: 10, verticalSpacing: 8) {
                    GridRow {
                        Text("")
                        ForEach(p.manifest.angles) { Text($0.name).font(.caption.bold()) }
                    }
                    ForEach(p.manifest.songs) { s in
                        GridRow {
                            Text(s.name).font(.caption)
                            ForEach(p.manifest.angles) { a in
                                let st = p.cellStatus(song: s.songId, angle: a.angleId)
                                let n = p.manifest.takes.filter { $0.songId == s.songId && $0.angleId == a.angleId && $0.status != "rejected" }.count
                                Text(n == 0 ? "—" : "\(n)\(st == .preferredSelected || st == .ready ? " ★" : "")")
                                    .frame(minWidth: 44).padding(4)
                                    .background(color(st).opacity(0.25), in: RoundedRectangle(cornerRadius: 4))
                            }
                        }
                    }
                }.padding()
            }
        }
    }
    func color(_ s: ProductionStore.CellStatus) -> Color {
        switch s { case .notStarted: return .gray; case .ready: return .green; case .needsReview: return .orange; default: return .blue }
    }
}

// MARK: Recording — angle-first

struct RecordView: View {
    @EnvironmentObject var model: RemoteModel
    @StateObject private var rec = RecordingController()
    @State private var angleId: String?
    @State private var songId: String?
    @State private var pendingMove: (angle: String, song: String)?
    @State private var allDone = false
    @AppStorage("useFrontCamera") private var front = false
    @AppStorage("resolution") private var resolution = "1920x1080"
    @AppStorage("fps") private var fps = 30.0
    @AppStorage("countdownSec") private var countdownSec = 3
    /// Seconds left before the song starts (nil = no countdown running).
    @State private var countdown: Int?
    @State private var countdownTask: Task<Void, Never>?
    /// The take just recorded, held until the user keeps it or retakes it.
    @State private var review: PendingTake?
    @State private var importing = false
    @State private var addingSetup = false
    @State private var editing = false
    @State private var clipping: Song?

    struct PendingTake: Identifiable {
        let id = UUID()
        let file: URL
        let sync: SyncMetadata
        let calibration: Bool
        let song: String
        let angle: String
    }

    var progress: ProductionStore.ShootProgress {
        model.current?.progress(angle: angleId) ?? .empty
    }

    var isRecording: Bool { if case .recording = rec.phase { return true }; return false }
    var busy: Bool { isRecording || countdown != nil || rec.phase == .saving || rec.phase == .preparing }

    var body: some View {
        VStack(spacing: 12) {
            ZStack(alignment: .top) {
                CameraPreview(session: rec.recorder.session).background(.black)
                    .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
                VStack(spacing: 8) {
                    HStack(alignment: .top, spacing: 10) {
                        if let a = angle, let img = model.referenceImage(for: a) {
                            Image(uiImage: img).resizable().scaledToFill().frame(width: 56, height: 56)
                                .clipShape(RoundedRectangle(cornerRadius: 8))   // match this setup
                        }
                        VStack(alignment: .leading, spacing: 2) {
                            if let a = angle {
                                Text("Setup \(progress.angleIndex) of \(progress.angleCount)").font(.caption).foregroundStyle(.secondary)
                                Text(a.name).font(.headline)
                                if let n = a.filmingInstructions, !n.isEmpty { Text(n).font(.caption).foregroundStyle(.secondary).lineLimit(2) }
                            }
                        }
                        Spacer()
                        cameraControls
                    }
                    .padding(10).background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
                    ForEach(model.audio.warnings, id: \.self) {
                        Label($0, systemImage: "exclamationmark.triangle.fill").font(.caption).foregroundStyle(Theme.warn)
                            .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                            .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 10))
                    }
                    Spacer()
                    if let n = countdown {
                        Text("\(n)").font(.system(size: 120, weight: .bold, design: .rounded)).monospacedDigit()
                            .foregroundStyle(.white).shadow(radius: 8)
                            .contentTransition(.numericText(countsDown: true))
                            .accessibilityLabel("Song starts in \(n)")
                        Spacer()
                    }
                    if isRecording {
                        Text(String(format: "● REC  %.1fs", rec.songPositionSec)).font(.callout.weight(.semibold)).monospacedDigit()
                            .foregroundStyle(.white).padding(.horizontal, 12).padding(.vertical, 6).background(Theme.rec, in: Capsule())
                    }
                }.padding(10)
            }
            .padding(.horizontal, 10)

            VStack(spacing: 6) {
                HStack {
                    Text("\(progress.angleSongsDone) of \(progress.angleSongsTotal) songs on this setup").font(.caption)
                    Spacer()
                    Text("\(progress.cellsRecorded)/\(progress.cellsTotal) overall").font(.caption).foregroundStyle(.secondary)
                }.monospacedDigit()
                ProgressView(value: Double(progress.cellsRecorded), total: Double(max(1, progress.cellsTotal))).tint(Theme.accent)
            }.padding(.horizontal)

            if let m = pendingMove, let to = model.current?.manifest.angles.first(where: { $0.angleId == m.angle }) {
                MoveCameraCard(angle: to, image: model.referenceImage(for: to)) {
                    angleId = m.angle; songId = m.song; pendingMove = nil
                } stay: { pendingMove = nil }
            } else if allDone {
                Label("Every song is recorded from every setup", systemImage: "checkmark.seal.fill").font(.callout).foregroundStyle(Theme.ok)
            }

            HStack(alignment: .center) {
                VStack(alignment: .leading, spacing: 6) {
                    Menu {
                        Picker("Song", selection: $songId) {
                            ForEach(model.current?.manifest.songs ?? []) { s in
                                Text("\(s.name) · take \(model.current?.nextTakeNumber(song: s.songId, angle: angleId ?? "") ?? 1)").tag(Optional(s.songId))
                            }
                        }
                        Divider()
                        if let s = song, s.audioAssetId != nil, s.durationSec != nil {
                            Button { clipping = s } label: { Label("Part to record…", systemImage: "scissors") }
                        }
                        Button { importing = true } label: { Label("Add songs…", systemImage: "plus") }
                    } label: { chip(icon: "music.note", text: song.map { $0.name + (SongClip.label($0).map { " · " + $0 } ?? "") } ?? "Song") }
                    Menu {
                        Picker("Setup", selection: $angleId) {
                            ForEach(model.current?.manifest.angles ?? []) { Text($0.name).tag(Optional($0.angleId)) }
                        }
                        Divider()
                        Button { addingSetup = true } label: { Label("Add setup…", systemImage: "plus") }
                    } label: { chip(icon: "camera", text: angle?.name ?? "Setup") }
                }.tint(.primary).disabled(busy).frame(maxWidth: .infinity, alignment: .leading)
                recordButton
                Menu {
                    Button { if let n = model.current?.nextMissing(angle: angleId) ?? model.current?.nextMissing() { angleId = n.angle; songId = n.song } }
                        label: { Label("Next missing song", systemImage: "forward") }
                    Button { editing = true } label: { Label("Edit songs & setups", systemImage: "music.note.list") }
                    Button { startAfterCountdown(calibration: true) }
                        label: { Label("Calibration take (clap along)", systemImage: "metronome") }
                } label: {
                    Image(systemName: "ellipsis.circle").font(.title2).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .trailing)
                }.disabled(busy).accessibilityLabel("More")
            }.padding(.horizontal)

            HStack(spacing: 6) {
                Image(systemName: "airpodspro").font(.caption2)
                Text(model.audio.routeDescription).font(.caption2)
            }.foregroundStyle(.secondary)
            if case .failed(let m) = rec.phase { Text(m).foregroundStyle(Theme.rec).font(.caption) }
        }
        .padding(.bottom, 8)
        .onAppear {
            angleId = angleId ?? model.current?.nextMissing()?.angle ?? model.current?.manifest.angles.first?.angleId
            songId = songId ?? model.current?.nextMissing(angle: angleId)?.song ?? model.current?.manifest.songs.first?.songId
            prepareCamera()
        }
        .onDisappear { cancelCountdown() }
        .onChange(of: rec.songPositionSec) { _, pos in
            // stop by itself at the end of the part picked (or the end of the song)
            guard isRecording, !rec.isCalibration, let s = song, let end = s.recordEndSec ?? s.durationSec else { return }
            if pos >= end + 0.3 { Task { await stop() } }
        }
        .sheet(item: $clipping) { s in
            SongClipSheet(song: s, url: model.songAudioURL(s.songId)) { start, end in
                model.update { try $0.setSongClip(s.songId, start: start, end: end) }
            }
            .presentationDetents([.medium])
        }
        .onChange(of: resolution) { _, _ in prepareCamera() }
        .onChange(of: fps) { _, _ in prepareCamera() }
        .onChange(of: model.current?.manifest.songs.count) { _, _ in if songId == nil || song == nil { songId = model.current?.nextMissing(angle: angleId)?.song ?? model.current?.manifest.songs.first?.songId } }
        .onChange(of: model.current?.manifest.angles.count) { _, _ in if angleId == nil || angle == nil { angleId = model.current?.manifest.angles.first?.angleId } }
        .addSongsAndSetups(importing: $importing, addingSetup: $addingSetup)
        .sheet(isPresented: $editing) {
            NavigationStack {
                SetupView().navigationTitle("Songs & setups").navigationBarTitleDisplayMode(.inline)
                    .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { editing = false } } }
            }
        }
        .fullScreenCover(item: $review) { t in
            TakeReviewView(take: t) { keep in
                review = nil
                Task { await finish(t, keep: keep) }
            }
        }
    }

    /// Flip, countdown and quality, right on the camera view (no trip to another tab).
    var cameraControls: some View {
        HStack(spacing: 4) {
            Button { countdownSec = [0, 3, 5, 10][(([0, 3, 5, 10].firstIndex(of: countdownSec) ?? 0) + 1) % 4] } label: {
                HStack(spacing: 2) {
                    Image(systemName: countdownSec == 0 ? "timer.slash" : "timer")
                    if countdownSec > 0 { Text("\(countdownSec)s").font(.caption.weight(.semibold)).monospacedDigit() }
                }.frame(minWidth: 40, minHeight: 40)
            }
            .accessibilityLabel(countdownSec == 0 ? "Countdown off" : "Countdown \(countdownSec) seconds")
            Menu {
                Picker("Resolution", selection: $resolution) {
                    ForEach(["1280x720", "1920x1080", "3840x2160"], id: \.self) { Text($0 == "3840x2160" ? "4K" : $0 == "1920x1080" ? "1080p" : "720p").tag($0) }
                }
                Picker("Frame rate", selection: $fps) {
                    ForEach([24.0, 25.0, 30.0, 50.0, 60.0], id: \.self) { Text("\(Int($0)) fps").tag($0) }
                }
            } label: {
                Text("\(resolution == "3840x2160" ? "4K" : resolution == "1920x1080" ? "HD" : "720") · \(Int(fps))")
                    .font(.caption.weight(.semibold)).monospacedDigit().frame(minWidth: 40, minHeight: 40)
            }
            .accessibilityLabel("Video quality")
            Button { front.toggle(); prepareCamera() } label: {
                Image(systemName: "arrow.triangle.2.circlepath.camera").font(.title3).frame(width: 40, height: 40)
            }
            .accessibilityLabel(front ? "Use back camera" : "Use selfie camera")
        }
        .tint(.primary).disabled(busy)
    }

    func prepareCamera() {
        let dims = resolution.split(separator: "x").compactMap { Int($0) }
        rec.prepare(audio: model.audio, position: front ? .front : .back, width: dims.first ?? 1920, height: dims.last ?? 1080, fps: fps)
    }

    /// Counts down (with a tap on the phone each second) so the performer can get into place, then starts the take.
    func startAfterCountdown(calibration: Bool = false) {
        var url: URL?
        if !calibration {
            guard let s = songId, let u = model.songAudioURL(s) else { model.lastError = "This song has no audio file yet. Add it with ⋯ → Edit songs & setups."; return }
            url = u
        }
        countdownTask?.cancel()
        countdownTask = Task { @MainActor in
            let tick = UIImpactFeedbackGenerator(style: .medium)
            for n in stride(from: countdownSec, to: 0, by: -1) {
                withAnimation { countdown = n }
                tick.impactOccurred()
                try? await Task.sleep(for: .seconds(1))
                if Task.isCancelled { return }
            }
            countdown = nil
            rec.start(songURL: url, fromSec: calibration ? 0 : (song?.recordStartSec ?? 0), audio: model.audio, calibration: calibration)
        }
    }

    func cancelCountdown() { countdownTask?.cancel(); countdownTask = nil; countdown = nil }

    var angle: CameraAngle? { model.current?.manifest.angles.first { $0.angleId == angleId } }
    var song: Song? { model.current?.manifest.songs.first { $0.songId == songId } }

    func chip(icon: String, text: String) -> some View {
        HStack(spacing: 5) {
            Image(systemName: icon).font(.caption)
            Text(text).font(.subheadline).lineLimit(1)
            Image(systemName: "chevron.up.chevron.down").font(.caption2).foregroundStyle(.secondary)
        }
        .foregroundStyle(.primary).padding(.horizontal, 10).padding(.vertical, 6)
        .background(Theme.surface2, in: Capsule())
    }

    @ViewBuilder var recordButton: some View {
        switch rec.phase {
        case .recording:
            RecordButton(recording: true) { Task { await stop() } }
        case .saving, .preparing:
            ProgressView().frame(width: 74, height: 74)
        default:
            if countdown != nil {
                RecordButton(recording: true) { cancelCountdown() }.accessibilityLabel("Cancel countdown")
            } else {
                RecordButton(recording: false) { startAfterCountdown() }
                    .disabled(songId == nil || angleId == nil)
            }
        }
    }

    /// Stops the take and shows it for review; nothing is saved or sent until the user keeps it.
    func stop() async {
        let calibration = rec.isCalibration
        guard let result = await rec.stop(audio: model.audio), let s = songId, let a = angleId else { return }
        review = PendingTake(file: result.0, sync: result.1, calibration: calibration, song: s, angle: a)
    }

    func finish(_ t: PendingTake, keep: Bool) async {
        guard keep else {
            try? FileManager.default.removeItem(at: t.file)   // retake: same song and setup, countdown again
            songId = t.song; angleId = t.angle
            startAfterCountdown(calibration: t.calibration)
            return
        }
        await model.addRecordedTake(song: t.song, angle: t.angle, file: t.file, sync: t.sync,
                                    note: t.calibration ? "calibration: clap along to 1 s clicks" : "")
        if t.calibration { return }
        // Angle-first: next song from the same setup; when the setup is finished, ask the user to move the camera.
        switch model.current?.nextStep(currentAngle: t.angle) {
        case .record(let song, let angle)?: songId = song; angleId = angle
        case .moveCamera(let to, let song)?: pendingMove = (to, song)
        case .done?: allDone = true
        case nil: break
        }
    }
}

/// The part of a song to record: start and end sliders, a listen button, "Whole song" to clear it.
struct SongClipSheet: View {
    let song: Song
    let url: URL?
    let save: (_ start: Double?, _ end: Double?) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var start: Double = 0
    @State private var end: Double = 0
    @State private var player: AVAudioPlayer?
    @State private var stopAt: Task<Void, Never>?
    var duration: Double { max(1, song.durationSec ?? 1) }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    LabeledContent("Start", value: SongClip.time(start))
                    Slider(value: $start, in: 0...duration, onEditingChanged: { if !$0 { if end - start < 1 { end = min(duration, start + 1) }; listen(restart: true) } })
                    LabeledContent("End", value: SongClip.time(end))
                    Slider(value: $end, in: 0...duration, onEditingChanged: { if !$0 { if end - start < 1 { start = max(0, end - 1) }; listen(fromEnd: true) } })
                } footer: {
                    Text("Only this part plays while you record (\(SongClip.time(end - start)) of \(SongClip.time(duration))). The Mac lines it up with the song by itself.")
                }
                Section {
                    Button { listen() } label: { Label(player?.isPlaying == true ? "Stop" : "Listen to this part", systemImage: player?.isPlaying == true ? "stop.fill" : "play.fill") }
                    Button("Whole song") { start = 0; end = duration }
                }
            }
            .navigationTitle(song.name).navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { save(start, end); dismiss() }
                }
            }
        }
        .onAppear { start = song.recordStartSec ?? 0; end = song.recordEndSec ?? duration }
        .onDisappear { stopAt?.cancel(); player?.stop() }
    }

    /// Plays the part (or the last 3 s before the end, when the end was just moved).
    func listen(fromEnd: Bool = false, restart: Bool = false) {
        stopAt?.cancel()
        if player?.isPlaying == true && !fromEnd && !restart { player?.stop(); player = nil; return }
        player?.stop()
        guard let url, let p = try? AVAudioPlayer(contentsOf: url) else { return }
        let from = fromEnd ? max(start, end - 3) : start
        p.currentTime = from
        p.play()
        player = p
        stopAt = Task { @MainActor in
            try? await Task.sleep(for: .seconds(end - from))
            if !Task.isCancelled { p.stop(); player = nil }
        }
    }
}

enum SongClip {
    static func time(_ s: Double) -> String { String(format: "%d:%02d", Int(s) / 60, Int(s) % 60) }
    /// "0:45–1:30" when only part of the song is recorded; nil for the whole song.
    static func label(_ s: Song) -> String? {
        guard s.recordStartSec != nil || s.recordEndSec != nil else { return nil }
        return "\(time(s.recordStartSec ?? 0))–\(time(s.recordEndSec ?? s.durationSec ?? 0))"
    }
}

/// The take just recorded: watch it, then keep it (saved and sent to the Mac) or retake it (deleted, counted down again).
struct TakeReviewView: View {
    let take: RecordView.PendingTake
    let done: (_ keep: Bool) -> Void
    var body: some View {
        VStack(spacing: 16) {
            Text(take.calibration ? "Calibration take" : "Watch your take").font(.headline).padding(.top)
            PreviewPlayer(url: take.file)
            Spacer()
            HStack(spacing: 12) {
                Button { done(false) } label: { Label("Retake", systemImage: "arrow.counterclockwise").frame(maxWidth: .infinity) }
                    .buttonStyle(.bordered).controlSize(.large)
                Button { done(true) } label: { Label("Keep", systemImage: "checkmark").frame(maxWidth: .infinity) }
                    .buttonStyle(.borderedProminent).tint(Theme.accent).controlSize(.large)
            }
        }
        .padding()
        .background(Theme.surface.ignoresSafeArea())
    }
}

/// Shown when every song is recorded from the current setup: the next setup, its reference photo and notes. The
/// camera is only considered moved when the user says so.
struct MoveCameraCard: View {
    let angle: CameraAngle
    let image: UIImage?
    let ready: () -> Void
    let stay: () -> Void
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            if let image { Image(uiImage: image).resizable().scaledToFill().frame(width: 64, height: 64).clipped().cornerRadius(6) }
            VStack(alignment: .leading, spacing: 4) {
                Text("Setup finished — move the camera").font(.headline)
                Text("Next: \(angle.name)").font(.subheadline)
                if let n = angle.filmingInstructions, !n.isEmpty { Text(n).font(.caption).foregroundStyle(.secondary) }
                HStack {
                    Button("Camera is ready", action: ready).buttonStyle(.borderedProminent)
                    Button("Stay on this setup", action: stay).buttonStyle(.bordered)
                }
            }
        }
        .card(highlighted: true).padding(.horizontal)
    }
}

// MARK: Takes — review, preferred, reject, shared

struct TakesView: View {
    @EnvironmentObject var model: RemoteModel
    @State private var sharing: Take?
    var body: some View {
        List {
            ForEach(model.current?.manifest.songs ?? []) { s in
                Section(s.name) {
                    ForEach((model.current?.manifest.takes ?? []).filter { $0.songId == s.songId }.sorted { ($0.angleId, $0.takeNumber) < ($1.angleId, $1.takeNumber) }) { t in
                        TakeRow(take: t)
                            .swipeActions(edge: .leading) {
                                Button("Preferred") { model.update { try $0.setPreferred(t.takeId) } }.tint(.green)
                                Button("Shared…") { sharing = t }.tint(.purple)
                            }
                            .swipeActions { Button(t.status == "rejected" ? "Restore" : "Reject") {
                                model.update { try $0.setStatus(t.takeId, t.status == "rejected" ? "recorded" : "rejected") }
                            }.tint(.orange) }
                    }
                }
            }
        }
        .sheet(item: $sharing) { t in SharedSheet(take: t) }
    }
}

struct TakeRow: View {
    @EnvironmentObject var model: RemoteModel
    let take: Take
    var body: some View {
        let angle = model.current?.manifest.angles.first { $0.angleId == take.angleId }?.name ?? "?"
        let asset = model.current?.manifest.assets.first { $0.assetId == take.assetId }
        HStack {
            VStack(alignment: .leading) {
                Text("\(angle) · take \(take.takeNumber)").strikethrough(take.status == "rejected")
                Text(asset?.kind == "shared" ? "shared (\(asset?.category ?? ""))" : take.status).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Text(asset?.transferState ?? "").font(.caption2)
            if take.status == "preferred" { Image(systemName: "star.fill").foregroundStyle(.yellow) }
        }
    }
}

struct SharedSheet: View {
    @EnvironmentObject var model: RemoteModel
    @Environment(\.dismiss) var dismiss
    let take: Take
    @State private var category = "intro"
    @State private var songs: Set<String> = []
    var body: some View {
        NavigationStack {
            Form {
                Picker("Category", selection: $category) {
                    ForEach(["intro", "outro", "broll", "establishing", "walking", "city", "background", "other"], id: \.self) { Text($0) }
                }
                Section("Use in songs") {
                    ForEach(model.current?.manifest.songs ?? []) { s in
                        Toggle(s.name, isOn: Binding(get: { songs.contains(s.songId) }, set: { on in
                            if on { songs.insert(s.songId) } else { songs.remove(s.songId) }
                        }))
                    }
                }
                Text("Shared footage is stored once and reused. Performance (lip-sync) takes are never reused across songs automatically.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            .toolbar { Button("Save") { model.update { try $0.markShared(takeId: take.takeId, category: category, songIds: Array(songs)) }; dismiss() } }
        }
    }
}

// MARK: Mac connection

struct TransfersView: View {
    @EnvironmentObject var model: RemoteModel
    var body: some View {
        if let c = model.client { TransfersList(client: c) } else { Text("Starting…") }
    }
}

struct TransfersList: View {
    @EnvironmentObject var model: RemoteModel
    @ObservedObject var client: TransferClient
    @State private var scanning = false
    @State private var exportURL: URL?
    var body: some View {
        List {
            Section("Mac") {
                Text(client.status)
                Button("Pair with Mac (scan QR)") { scanning = true }
                Button("Send to Mac now") { client.start(); Task { await client.sync() } }
                Button("Export package for AirDrop…") {
                    do { if let p = model.current { exportURL = try PackageExporter.export(p, model: model) } }
                    catch { model.lastError = "Export failed: \(error.localizedDescription)" }
                }
                if let u = exportURL { ShareLink(item: u) { Label("Share \(u.lastPathComponent)", systemImage: "square.and.arrow.up") } }
            }
            Section("Files") {
                ForEach(model.current?.manifest.assets.filter { $0.kind != "song_audio" } ?? []) { a in
                    HStack {
                        Text(a.originalFilename).lineLimit(1)
                        Spacer()
                        if let p = client.progress[a.assetId], p < 1 { ProgressView(value: p).frame(width: 80) }
                        Text(a.transferState ?? "").font(.caption)
                    }
                }
            }
        }
        .onAppear { client.start() }
        .sheet(isPresented: $scanning) {
            QRScannerView { code in
                if let u = URL(string: code), client.pair(with: u) { client.start() }
                scanning = false
            }
        }
    }
}


struct ReviewSheetID: Identifiable { let id: String }
