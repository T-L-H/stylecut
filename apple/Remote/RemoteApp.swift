import SwiftUI
import Accelerate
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
                .onAppear { notifications.model = model; model.client?.start(); Keyboard.installTapToDismiss() }
                // the Bridge's pairing code (scanned with the Camera app, or sent to the Simulator in debug builds)
                .onOpenURL { url in if model.client?.pair(with: url) == true { model.client?.resume() } }
        }
        .onChange(of: phase) { _, p in
            if p == .active { model.client?.resume(); Keyboard.installTapToDismiss() }
            model.client?.setOnScreen(p == .active)
            if p == .background { model.client?.enteredBackground() }
        }
    }
}

/// Shows question banners while the app is open and opens the question when its notification is tapped.
final class NotificationDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    weak var model: RemoteModel?
    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        // Apple push: the token goes to the Bridge, which notifies while StyleCut is not open (Push.swift)
        application.registerForRemoteNotifications()
        return true
    }
    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        UserDefaults.standard.set(deviceToken.map { String(format: "%02x", $0) }.joined(), forKey: "apnsToken")
        Task { @MainActor in model?.client?.reportPresence() }
    }
    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        print("StyleCut: no Apple push token (\(error.localizedDescription))")
    }
    /// The app stays portrait; a video playing full screen may turn sideways, and the live mirror of Premiere is landscape.
    func application(_ application: UIApplication, supportedInterfaceOrientationsFor window: UIWindow?) -> UIInterfaceOrientationMask {
        OrientationLock.live ? .landscape : OrientationLock.fullScreenVideo ? .allButUpsideDown : .portrait
    }
    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        []   // StyleCut is open: the question already shows in the app (card / Questions badge), so no banner or sound
    }
    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        if let id = response.notification.request.content.userInfo["reviewItemId"] as? String {
            await MainActor.run { model?.openLiveItemId = id }
        }
    }
}

struct RootView: View {
    @EnvironmentObject var model: RemoteModel
    @State private var path = NavigationPath()
    @State private var openingId: String?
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
        NavigationStack(path: $path) {
            List {
                if let c = model.client { MacSection(client: c) }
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
            .fullScreenCover(item: Binding(get: { model.openLiveItemId.map(ReviewSheetID.init) }, set: { model.openLiveItemId = $0?.id })) { r in
                if let c = model.client { LiveView(client: c, initialItem: r.id) }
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
            .sheet(isPresented: $creating) {
                NewProductionFlow { id in openingId = id }
            }
            .onChange(of: creating) { _, open in
                if !open, let id = openingId { openingId = nil; path.append(id) }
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
    /// Record opens once there are setups and something to record: songs, or b-roll the user said they'd film.
    var ready: Bool {
        guard let p = model.current, !p.manifest.angles.isEmpty else { return false }
        return !p.manifest.songs.isEmpty || model.plansBroll(p.manifest.production.productionId)
    }
    var body: some View {
        // the approval banner sits above the tabs, so it never covers a tab's own content (it did as a safe-area inset)
        VStack(spacing: 0) {
        if let c = model.client { ApprovalBanner(client: c) }
        TabView(selection: $tab) {
            Group {
                if ready { RecordView() } else { SetupFirstView() }
            }.tabItem { Label("Record", systemImage: "record.circle") }.tag("record")
            MatrixView().tabItem { Label("Progress", systemImage: "square.grid.3x3") }.tag("progress")
            TakesView().tabItem { Label("Takes", systemImage: "film") }.tag("takes")
        }
        }
        .navigationTitle(model.current?.manifest.production.name ?? "")
        .navigationBarTitleDisplayMode(.inline)
        .onChange(of: model.recordJump) { _, j in if j != nil { tab = "record" } }
        .onChange(of: model.brollJump) { _, j in if j { tab = "record" } }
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

/// Progress: a checklist per camera setup (the order you shoot in). Every song needs a take from every setup.
struct MatrixView: View {
    @EnvironmentObject var model: RemoteModel
    var body: some View {
        ScrollView {
            if let p = model.current {
                let total = p.manifest.songs.count * p.manifest.angles.count
                let done = p.progress(angle: nil).cellsRecorded
                VStack(alignment: .leading, spacing: 14) {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(done == total && total > 0 ? "Everything is recorded" : "\(done) of \(total) recorded").font(.title2.weight(.bold))
                        Text("Each song needs a take from each camera setup. Tap Record next to anything missing.")
                            .font(.subheadline).foregroundStyle(.secondary)
                        ProgressView(value: Double(done), total: Double(max(1, total))).tint(Theme.accent)
                    }
                    let brollClips = p.manifest.assets.filter { $0.kind == "shared" && $0.category == "broll" }.count
                    if model.plansBroll(p.manifest.production.productionId) || brollClips > 0 {
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("B-roll").font(.headline)
                                Text(brollClips == 0 ? "None yet · extra footage with no music" : "\(plural(brollClips, "clip")) · record as many as you like")
                                    .font(.subheadline).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button("Record") { model.brollJump = true }.buttonStyle(.bordered)
                        }.card()
                    }
                    ForEach(Array(p.manifest.angles.enumerated()), id: \.element.angleId) { i, a in
                        let setupDone = p.manifest.songs.filter { p.cellStatus(song: $0.songId, angle: a.angleId) != .notStarted }.count
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Text("Setup \(i + 1) · \(a.name)").font(.headline)
                                Spacer()
                                Text("\(setupDone) of \(p.manifest.songs.count)").font(.subheadline.monospacedDigit()).foregroundStyle(.secondary)
                            }
                            ForEach(p.manifest.songs) { s in
                                ProgressRow(store: p, song: s, angle: a)
                            }
                        }.card()
                    }
                }.padding()
            }
        }
    }
}

/// One song from one setup: done or not, in words, with Record for the missing ones.
struct ProgressRow: View {
    @EnvironmentObject var model: RemoteModel
    let store: ProductionStore
    let song: Song
    let angle: CameraAngle
    var body: some View {
        let takes = store.manifest.takes.filter { $0.songId == song.songId && $0.angleId == angle.angleId && !$0.isCalibration && $0.status != "rejected" }
        let onMac = takes.allSatisfy { t in ["verified", "imported_manually"].contains(store.manifest.assets.first { $0.assetId == t.assetId }?.transferState ?? "") }
        let picked = takes.contains { $0.status == "preferred" }
        HStack(spacing: 10) {
            Image(systemName: takes.isEmpty ? "circle" : "checkmark.circle.fill")
                .foregroundStyle(takes.isEmpty ? Color.secondary : Theme.ok).font(.title3)
            VStack(alignment: .leading, spacing: 2) {
                Text(song.name).font(.body)
                if !takes.isEmpty {
                    Text([takes.count == 1 ? "1 take" : "\(takes.count) takes",
                          picked ? "your pick chosen" : nil,
                          onMac ? "on the Mac" : "waiting to send to the Mac"].compactMap { $0 }.joined(separator: " · "))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            Spacer()
            if takes.isEmpty {
                Button("Record") { model.recordJump = .init(song: song.songId, angle: angle.angleId) }
                    .buttonStyle(.bordered).controlSize(.small)
            }
        }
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
    /// The calibration explanation, shown before any clicks play.
    @State private var calibrationIntro = false
    /// Shown for a few seconds after a calibration take is kept.
    @State private var calibrationSent = false
    /// Recording b-roll: plain video with no music (picked in the song menu).
    @State private var broll = false
    @State private var brollSaved = false
    static let calibrationSec = 20.0

    struct PendingTake: Identifiable {
        let id = UUID()
        let file: URL
        let sync: SyncMetadata
        let calibration: Bool
        var broll = false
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
                    ForEach(broll ? [] : model.audio.warnings, id: \.self) {
                        Label($0, systemImage: "exclamationmark.triangle.fill").font(.caption).foregroundStyle(Theme.warn)
                            .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                            .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 10))
                    }
                    Spacer()
                    if let n = countdown {
                        Text("\(n)").font(.system(size: 120, weight: .bold, design: .rounded)).monospacedDigit()
                            .foregroundStyle(.white).shadow(radius: 8)
                            .contentTransition(.numericText(countsDown: true))
                            .accessibilityLabel(broll ? "Recording starts in \(n)" : "Song starts in \(n)")
                        Spacer()
                    }
                    if isRecording && rec.isCalibration {
                        ClapGuide(position: rec.songPositionSec, total: Self.calibrationSec)
                        Spacer()
                    }
                    if isRecording {
                        Text(String(format: "● REC  %.1fs", rec.songPositionSec)).font(.callout.weight(.semibold)).monospacedDigit()
                            .foregroundStyle(.white).padding(.horizontal, 12).padding(.vertical, 6).background(Theme.rec, in: Capsule())
                    }
                }.padding(10)
            }
            .padding(.horizontal, 10)

            if progress.cellsTotal > 0 { VStack(spacing: 6) {
                HStack {
                    Text("\(progress.angleSongsDone) of \(progress.angleSongsTotal) songs on this setup").font(.caption)
                    Spacer()
                    Text("\(progress.cellsRecorded)/\(progress.cellsTotal) overall").font(.caption).foregroundStyle(.secondary)
                }.monospacedDigit()
                ProgressView(value: Double(progress.cellsRecorded), total: Double(max(1, progress.cellsTotal))).tint(Theme.accent)
            }.padding(.horizontal) }

            if let m = pendingMove, let to = model.current?.manifest.angles.first(where: { $0.angleId == m.angle }) {
                MoveCameraCard(angle: to, image: model.referenceImage(for: to)) {
                    angleId = m.angle; songId = m.song; pendingMove = nil
                } stay: { pendingMove = nil }
            } else if brollSaved {
                Label("B-roll saved: it goes to the Mac with your takes", systemImage: "checkmark.circle.fill")
                    .font(.callout).foregroundStyle(Theme.ok).padding(.horizontal)
            } else if calibrationSent {
                Label("Calibration sent: the Mac measures your headphone delay from it", systemImage: "checkmark.circle.fill")
                    .font(.callout).foregroundStyle(Theme.ok).padding(.horizontal)
            } else if allDone {
                Label("Every song is recorded from every setup", systemImage: "checkmark.seal.fill").font(.callout).foregroundStyle(Theme.ok)
            }

            HStack(alignment: .center) {
                VStack(alignment: .leading, spacing: 6) {
                    Menu {
                        Picker("Song", selection: Binding(get: { broll ? nil : songId }, set: { songId = $0; broll = false })) {
                            ForEach(model.current?.manifest.songs ?? []) { s in
                                Text("\(s.name) · take \(model.current?.nextTakeNumber(song: s.songId, angle: angleId ?? "") ?? 1)").tag(Optional(s.songId))
                            }
                        }
                        Divider()
                        Button { broll = true } label: { Label(broll ? "B-roll (no music) ✓" : "B-roll (no music)", systemImage: "video") }
                        if !broll, let s = song, s.audioAssetId != nil, s.durationSec != nil {
                            Button { clipping = s } label: { Label("Part to record…", systemImage: "scissors") }
                        }
                        Button { importing = true } label: { Label("Add songs…", systemImage: "plus") }
                    } label: {
                        if broll { chip(icon: "video", text: "B-roll") }
                        else { chip(icon: "music.note", text: song.map { $0.name + (SongClip.label($0).map { " · " + $0 } ?? "") } ?? "Song") }
                    }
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
                    Button { calibrationIntro = true }
                        label: { Label("Measure headphone delay…", systemImage: "metronome") }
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
            if let j = model.recordJump { angleId = j.angle; songId = j.song; broll = false; model.recordJump = nil }
            if model.brollJump { broll = true; model.brollJump = false }
            angleId = angleId ?? model.current?.nextMissing()?.angle ?? model.current?.manifest.angles.first?.angleId
            songId = songId ?? model.current?.nextMissing(angle: angleId)?.song ?? model.current?.manifest.songs.first?.songId
            prepareCamera()
        }
        .onDisappear { cancelCountdown() }
        .onChange(of: model.brollJump) { _, j in if j { broll = true; model.brollJump = false } }
        .onChange(of: model.recordJump) { _, j in
            guard let j else { return }
            angleId = j.angle; songId = j.song; broll = false; pendingMove = nil; model.recordJump = nil
        }
        .onChange(of: rec.songPositionSec) { _, pos in
            // stop by itself at the end of the part picked (or the end of the song)
            guard isRecording else { return }
            if rec.isCalibration { if pos >= Self.calibrationSec + 0.5 { Task { await stop() } }; return }   // after the last click
            if rec.isBroll { return }   // b-roll runs until you stop it
            guard let s = song, let end = s.recordEndSec ?? s.durationSec else { return }
            if pos >= end + 0.3 { Task { await stop() } }
        }
        .sheet(item: $clipping) { s in
            SongClipSheet(song: s, url: model.songAudioURL(s.songId)) { start, end in
                model.update { try $0.setSongClip(s.songId, start: start, end: end) }
            }
            .presentationDetents([.height(430)])
        }
        .sheet(isPresented: $calibrationIntro) {
            CalibrationIntro(seconds: Int(Self.calibrationSec)) { calibrationIntro = false; startAfterCountdown(calibration: true) }
                cancel: { calibrationIntro = false }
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
    func startAfterCountdown(calibration: Bool = false, broll: Bool = false) {
        var url: URL?
        if !calibration && !broll {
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
            rec.start(songURL: url, fromSec: calibration || broll ? 0 : (song?.recordStartSec ?? 0), audio: model.audio,
                      calibration: calibration, broll: broll)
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
                RecordButton(recording: false) { startAfterCountdown(broll: broll) }
                    .disabled(!broll && (songId == nil || angleId == nil))
            }
        }
    }

    /// Stops the take and shows it for review; nothing is saved or sent until the user keeps it.
    func stop() async {
        let calibration = rec.isCalibration, isBroll = rec.isBroll
        guard let result = await rec.stop(audio: model.audio) else { return }
        if isBroll { review = PendingTake(file: result.0, sync: result.1, calibration: false, broll: true, song: "", angle: angleId ?? ""); return }
        guard let s = songId, let a = angleId else { return }
        review = PendingTake(file: result.0, sync: result.1, calibration: calibration, song: s, angle: a)
    }

    func finish(_ t: PendingTake, keep: Bool) async {
        guard keep else {
            try? FileManager.default.removeItem(at: t.file)   // retake: same song and setup, countdown again
            if t.broll { startAfterCountdown(broll: true); return }
            songId = t.song; angleId = t.angle
            startAfterCountdown(calibration: t.calibration)
            return
        }
        if t.broll {
            await model.addBroll(file: t.file)
            withAnimation { brollSaved = true }
            Task { try? await Task.sleep(for: .seconds(6)); withAnimation { brollSaved = false } }
            return
        }
        await model.addRecordedTake(song: t.song, angle: t.angle, file: t.file, sync: t.sync,
                                    note: t.calibration ? "calibration: clap along to 1 s clicks" : "")
        if t.calibration {
            withAnimation { calibrationSent = true }
            Task { try? await Task.sleep(for: .seconds(6)); withAnimation { calibrationSent = false } }
            return
        }
        // Angle-first: next song from the same setup; when the setup is finished, ask the user to move the camera.
        switch model.current?.nextStep(currentAngle: t.angle) {
        case .record(let song, let angle)?: songId = song; angleId = angle
        case .moveCamera(let to, let song)?: pendingMove = (to, song)
        case .done?: allDone = true
        case nil: break
        }
    }
}

/// The part of a song to record, picked like a song sticker on Instagram: drag the song's waveform under the box, the
/// part inside the box plays on a loop. Length buttons (15 s … whole song) and the box's right handle set how long.
struct SongClipSheet: View {
    let song: Song
    let url: URL?
    let save: (_ start: Double?, _ end: Double?) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var start: Double = 0
    @State private var length: Double = 30
    @State private var levels: [Float] = []          // loudness, 3 bars per second
    @State private var player: AVAudioPlayer?
    @State private var playing = false
    @State private var position: Double = 0          // playhead, song seconds
    @State private var dragFrom: Double?             // start when a waveform drag began
    @State private var resizeFrom: Double?           // length (right handle) or start (left handle) when a handle drag began
    @State private var endHold: Double = 0           // the end that stays put while the left handle moves the start
    @State private var pinLeft: CGFloat?             // box edge held still under the other handle while one is dragged
    @State private var pinRight: CGFloat?
    @State private var pinScale: CGFloat?            // zoom held still while a handle is dragged
    @State private var ticker: Timer?
    static let perSec = 3.0
    static let presets: [(String, Double?)] = [("15s", 15), ("30s", 30), ("45s", 45), ("1 min", 60), ("Whole", nil)]
    var duration: Double { max(1, song.durationSec ?? 1) }
    var end: Double { min(duration, start + length) }

    var body: some View {
        NavigationStack {
            VStack(spacing: 22) {
                VStack(spacing: 4) {
                    Text("\(SongClip.time(start)) – \(SongClip.time(end))").font(.title2.monospacedDigit().weight(.semibold))
                    Text(length >= duration - 0.5 ? "Whole song" : "\(Int(length.rounded())) seconds of \(SongClip.time(duration))")
                        .font(.subheadline).foregroundStyle(.secondary)
                }
                strip.frame(height: 96)
                HStack(spacing: 8) {
                    ForEach(Self.presets, id: \.0) { name, secs in
                        let on = secs.map { abs(length - min($0, duration)) < 0.5 } ?? (length >= duration - 0.5)
                        Button(name) { setLength(secs ?? duration) }
                            .font(.subheadline.weight(.semibold)).padding(.horizontal, 12).padding(.vertical, 8)
                            .background(on ? Theme.accent : Color.secondary.opacity(0.18), in: Capsule())
                            .foregroundStyle(on ? .white : .primary)
                            .disabled(secs.map { $0 >= duration } ?? false)
                    }
                }
                Button { playing ? pause() : play(from: start) } label: {
                    Image(systemName: playing ? "pause.circle.fill" : "play.circle.fill").font(.system(size: 52))
                }.foregroundStyle(Theme.accent)
                Text("Drag the song under the box, or the tabs on its edges.").font(.footnote).foregroundStyle(.secondary)
                Spacer(minLength: 0)
            }
            .padding(.top, 8)
            .navigationTitle(song.name).navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("Done") { save(start, end); dismiss() }.bold() }
            }
        }
        .onAppear {
            start = song.recordStartSec ?? 0
            length = max(5, (song.recordEndSec ?? duration) - start)
            if song.recordStartSec == nil && song.recordEndSec == nil { length = min(30, duration) }   // like Instagram: start at 30 s
            loadLevels()
            play(from: start)
        }
        .onDisappear { ticker?.invalidate(); player?.stop() }
    }

    /// The waveform slides under a fixed box in the middle (song shows on both sides, so it can be dragged either way);
    /// what is inside the box is the part that gets recorded.
    var strip: some View {
        GeometryReader { geo in
            let inset: CGFloat = 20
            let usable = geo.size.width - inset * 2
            // a steady scale like Instagram (7 pt per second, so the rest of the song shows past the box); long parts
            // zoom out so the box always fits the screen
            let scale = pinScale ?? min(7, usable / max(length, 1))
            let boxW = CGFloat(length) * scale
            let boxX = pinLeft ?? pinRight.map { $0 - boxW } ?? (geo.size.width - boxW) / 2
            ZStack(alignment: .topLeading) {
                Canvas { ctx, size in
                    let barW: CGFloat = max(1, scale / CGFloat(Self.perSec) * 0.55)
                    for (i, v) in levels.enumerated() {
                        let t = Double(i) / Self.perSec
                        let x = boxX + CGFloat(t - start) * scale
                        guard x > -4, x < size.width + 4 else { continue }
                        let h = max(4, CGFloat(v) * size.height * 0.9)
                        let inside = t >= start && t < end
                        let played = playing && t >= start && t <= position
                        let color: Color = played ? .white : inside ? Theme.accent : Color.secondary.opacity(0.35)
                        ctx.fill(Path(roundedRect: CGRect(x: x, y: (size.height - h) / 2, width: barW, height: h), cornerRadius: barW / 2), with: .color(color))
                    }
                    if levels.isEmpty {       // still reading the song (or no audio): a flat line keeps the box readable
                        ctx.fill(Path(CGRect(x: 0, y: size.height / 2 - 1, width: size.width, height: 2)), with: .color(.secondary.opacity(0.3)))
                    }
                }
                RoundedRectangle(cornerRadius: 12).stroke(Theme.accent, lineWidth: 3)
                    .frame(width: boxW, height: geo.size.height).offset(x: boxX).allowsHitTesting(false)
                // left handle: moves where the part starts (its end stays put)
                handle.offset(x: boxX - 18, y: geo.size.height / 2 - 20)
                    .gesture(DragGesture(minimumDistance: 1)
                        .onChanged { g in
                            if resizeFrom == nil { resizeFrom = start; endHold = end; pinRight = boxX + boxW; pinScale = scale; pause() }
                            start = min(endHold - 5, max(0, resizeFrom! + Double(g.translation.width / (pinScale ?? scale))))
                            length = endHold - start
                        }
                        .onEnded { _ in resizeFrom = nil; pinRight = nil; pinScale = nil; play(from: start) })
                // right handle: moves where the part ends
                handle.offset(x: boxX + boxW - 18, y: geo.size.height / 2 - 20)
                    .gesture(DragGesture(minimumDistance: 1)
                        .onChanged { g in
                            if resizeFrom == nil { resizeFrom = length; pinLeft = boxX; pinScale = scale; pause() }
                            length = min(duration - start, max(5, resizeFrom! + Double(g.translation.width / (pinScale ?? scale))))
                        }
                        .onEnded { _ in resizeFrom = nil; pinLeft = nil; pinScale = nil; play(from: max(start, end - 3)) })
            }
            .contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 2)
                .onChanged { g in
                    if dragFrom == nil { dragFrom = start; pause() }
                    start = min(max(0, duration - length), max(0, dragFrom! - Double(g.translation.width / scale)))
                }
                .onEnded { _ in dragFrom = nil; play(from: start) })
        }
    }

    /// A grab tab on an edge of the box (wide touch area around a thin bar).
    var handle: some View {
        Capsule().fill(Theme.accent).frame(width: 8, height: 40).padding(.horizontal, 14).contentShape(Rectangle())
    }

    func setLength(_ secs: Double) {
        length = min(secs, duration)
        if start + length > duration { start = max(0, duration - length) }
        play(from: start)
    }

    func play(from t: Double) {
        guard let url else { return }
        if player == nil { player = try? AVAudioPlayer(contentsOf: url); player?.prepareToPlay() }
        guard let p = player else { return }
        p.currentTime = t; p.play(); playing = true; position = t
        ticker?.invalidate()
        ticker = Timer.scheduledTimer(withTimeInterval: 1 / 30, repeats: true) { _ in
            Task { @MainActor in
                guard let p = player, playing else { return }
                if p.currentTime >= end || !p.isPlaying { p.currentTime = start; if !p.isPlaying { p.play() } }   // loop the part
                position = p.currentTime
            }
        }
    }

    func pause() { player?.pause(); playing = false; ticker?.invalidate() }

    /// Loudness per bar (a third of a second), read once in the background.
    func loadLevels() {
        guard let url, levels.isEmpty else { return }
        Task.detached(priority: .userInitiated) {
            guard let f = try? AVAudioFile(forReading: url) else { return }
            let hop = AVAudioFrameCount(f.processingFormat.sampleRate / SongClipSheet.perSec)
            guard hop > 0, let buf = AVAudioPCMBuffer(pcmFormat: f.processingFormat, frameCapacity: hop) else { return }
            var out: [Float] = []
            while f.framePosition < f.length {
                do { try f.read(into: buf, frameCount: hop) } catch { break }
                guard let ch = buf.floatChannelData?[0], buf.frameLength > 0 else { break }
                var rms: Float = 0
                vDSP_rmsqv(ch, 1, &rms, vDSP_Length(buf.frameLength))
                out.append(rms)
            }
            let peak = max(out.max() ?? 1, 0.0001)
            let shaped = out.map { min(1, pow($0 / peak, 0.7)) }
            await MainActor.run { levels = shaped }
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
            Text(take.calibration ? "Calibration take" : take.broll ? "Your b-roll" : "Watch your take").font(.headline).padding(.top)
            if take.calibration {
                Text("You should hear your claps (the clicks were only in your headphones). Keep sends it to the Mac; "
                     + "Retake if you missed a lot of clicks.").font(.subheadline).foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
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

/// What the calibration take is for and what to do, before any clicks play.
struct CalibrationIntro: View {
    let seconds: Int
    let start: () -> Void
    let cancel: () -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Measure your headphone delay").font(.title3.weight(.semibold))
            Text("Bluetooth headphones play the song a little late. Measuring it once per pair lets the Mac line every "
                 + "take up with the music exactly.").font(.subheadline).foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 8) {
                step(1, "Put in the headphones you'll perform with.")
                step(2, "After the countdown you'll hear a click every second for \(seconds) seconds.")
                step(3, "Clap right on each click, loud enough for the phone to hear. It stops by itself.")
            }
            Spacer(minLength: 0)
            HStack {
                Button("Cancel", action: cancel).buttonStyle(.bordered).controlSize(.large)
                Button(action: start) { Text("Start").frame(maxWidth: .infinity) }
                    .buttonStyle(.borderedProminent).tint(Theme.accent).controlSize(.large)
            }
        }
        .padding(20)
    }
    func step(_ n: Int, _ text: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text("\(n)").font(.callout.weight(.bold)).foregroundStyle(Theme.accent).frame(width: 18)
            Text(text).font(.callout)
        }
    }
}

/// During a calibration take: what to do, a circle that flashes on every click, and the seconds left.
struct ClapGuide: View {
    let position: Double
    let total: Double
    var body: some View {
        let beat = position - position.rounded(.down) < 0.18   // a click plays at every whole second
        VStack(spacing: 10) {
            Text("Clap on each click").font(.title2.weight(.bold)).foregroundStyle(.white)
            Circle().fill(beat ? Theme.accent : Color.white.opacity(0.25)).frame(width: 64, height: 64)
                .scaleEffect(beat ? 1.15 : 1).animation(.easeOut(duration: 0.12), value: beat)
            Text("\(max(0, Int((total - position).rounded(.up)))) s left").font(.callout.monospacedDigit()).foregroundStyle(.white)
        }
        .padding(18).background(.black.opacity(0.45), in: RoundedRectangle(cornerRadius: 16))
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

/// Every take you kept, by song: whether it reached the Mac and which one is your pick. Tap one to watch it and choose.
struct TakesView: View {
    @EnvironmentObject var model: RemoteModel
    @State private var open: Take?
    @State private var openBroll: MediaAsset?
    var takes: [Take] { model.current?.manifest.takes ?? [] }
    var body: some View {
        List {
            Section {
                Text("Every take you kept, by song, then your b-roll. Tap one to watch it, make it your pick for that setup, or set it aside.")
                    .font(.subheadline).foregroundStyle(.secondary)
            }
            if let c = model.client { SendToMacSection(client: c) }
            if takes.filter({ !$0.isCalibration }).isEmpty {
                Text("No takes yet. Record one on the Record tab.").foregroundStyle(.secondary)
            }
            ForEach(model.current?.manifest.songs ?? []) { s in
                let mine = takes.filter { $0.songId == s.songId && !$0.isCalibration }
                    .sorted { (angleIndex($0), $0.takeNumber) < (angleIndex($1), $1.takeNumber) }
                if !mine.isEmpty {
                    Section(s.name) {
                        ForEach(mine) { t in Button { open = t } label: { TakeRow(take: t) }.tint(.primary) }
                    }
                }
            }
            let broll = (model.current?.manifest.assets ?? []).filter { $0.kind == "shared" && $0.category == "broll" }
            if !broll.isEmpty {
                Section {
                    ForEach(Array(broll.enumerated()), id: \.element.assetId) { i, a in
                        Button { openBroll = a } label: {
                            HStack {
                                Image(systemName: "video").foregroundStyle(.secondary)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("B-roll \(i + 1)")
                                    Text(TakeWords.transfer(a.transferState)).font(.caption).foregroundStyle(.secondary)
                                }
                                Spacer()
                                Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
                            }
                        }.tint(.primary)
                    }
                } header: { Text("B-roll") } footer: {
                    Text("Extra footage with no music. On the Mac it goes in Shared/broll, for any song.")
                }
            }
            let checks = takes.filter(\.isCalibration)
            if !checks.isEmpty {
                Section {
                    ForEach(checks) { t in TakeRow(take: t) }
                } header: { Text("Headphone delay checks") } footer: {
                    Text("Clap-along recordings the Mac uses to measure your headphone delay. They are never used as footage.")
                }
            }
        }
        .sheet(item: $open) { t in TakeDetail(takeId: t.takeId).presentationDetents([.large]) }
        .sheet(item: $openBroll) { a in
            NavigationStack {
                VStack(spacing: 16) {
                    if let p = model.current, let u = model.fileURL(for: a, in: p) { PreviewPlayer(url: u) }
                    else { Text("This clip is no longer on this iPhone (it is on the Mac).").foregroundStyle(.secondary) }
                    Text(TakeWords.transfer(a.transferState)).font(.subheadline).foregroundStyle(.secondary)
                    Spacer()
                }
                .padding()
                .navigationTitle("B-roll").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { openBroll = nil } } }
            }.presentationDetents([.large])
        }
    }
    func angleIndex(_ t: Take) -> Int { model.current?.manifest.angles.firstIndex { $0.angleId == t.angleId } ?? 0 }
}

/// Plain-words state of a take.
enum TakeWords {
    static func status(_ t: Take) -> (String, String, Color) {
        if t.isCalibration { return ("Clap check", "metronome", .secondary) }
        switch t.status {
        case "preferred": return ("Your pick", "star.fill", .yellow)
        case "rejected": return ("Set aside, won't be used", "xmark.circle", .secondary)
        case "needs_review": return ("Check this one", "exclamationmark.circle", Theme.warn)
        default: return ("Kept", "checkmark.circle", Theme.ok)
        }
    }
    static func transfer(_ state: String?) -> String {
        switch state ?? "" {
        case "verified", "imported_manually": return "On the Mac"
        case "failed": return "Couldn't send, will retry"
        default: return "Waiting to send to the Mac"
        }
    }
}

struct TakeRow: View {
    @EnvironmentObject var model: RemoteModel
    let take: Take
    var body: some View {
        let angle = model.current?.manifest.angles.first { $0.angleId == take.angleId }?.name ?? "?"
        let asset = model.current?.manifest.assets.first { $0.assetId == take.assetId }
        let (word, icon, color) = TakeWords.status(take)
        HStack(spacing: 12) {
            Image(systemName: icon).foregroundStyle(color).frame(width: 22)
            VStack(alignment: .leading, spacing: 2) {
                Text(take.isCalibration ? "Clap check" : "\(angle) · take \(take.takeNumber)")
                    .strikethrough(take.status == "rejected" && !take.isCalibration)
                Text(asset?.kind == "shared" ? "Shared footage (\(asset?.category ?? ""))" : (take.isCalibration ? "" : word + " · ") + TakeWords.transfer(asset?.transferState))
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            if !take.isCalibration { Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary) }
        }
    }
}

/// Watch a take and decide what happens to it.
struct TakeDetail: View {
    @EnvironmentObject var model: RemoteModel
    @Environment(\.dismiss) private var dismiss
    let takeId: String
    @State private var sharing = false
    var body: some View {
        NavigationStack {
            if let p = model.current, let t = p.manifest.takes.first(where: { $0.takeId == takeId }) {
                let asset = p.manifest.assets.first { $0.assetId == t.assetId }
                let angle = p.manifest.angles.first { $0.angleId == t.angleId }?.name ?? ""
                let song = p.manifest.songs.first { $0.songId == t.songId }?.name ?? ""
                ScrollView {
                    VStack(spacing: 14) {
                        if let a = asset, let u = model.fileURL(for: a, in: p) { PreviewPlayer(url: u) }
                        else { Text("This take's video is no longer on this iPhone.").foregroundStyle(.secondary).padding() }
                        let (word, icon, color) = TakeWords.status(t)
                        Label(word + " · " + TakeWords.transfer(asset?.transferState), systemImage: icon)
                            .font(.subheadline).foregroundStyle(color)
                        VStack(spacing: 10) {
                            if t.status != "preferred" {
                                Button { model.update { try $0.setPreferred(t.takeId) } } label: {
                                    Label("Make this my pick for \(angle)", systemImage: "star").frame(maxWidth: .infinity)
                                }.buttonStyle(.borderedProminent).tint(Theme.accent)
                            }
                            Button { model.update { try $0.setStatus(t.takeId, t.status == "rejected" ? "recorded" : "rejected") } } label: {
                                Label(t.status == "rejected" ? "Use it again" : "Set aside (don't use)", systemImage: t.status == "rejected" ? "arrow.uturn.backward" : "xmark")
                                    .frame(maxWidth: .infinity)
                            }.buttonStyle(.bordered)
                            if !t.isCalibration {
                                Button { dismiss(); model.recordJump = .init(song: t.songId, angle: t.angleId) } label: {
                                    Label("Re-record", systemImage: "record.circle").frame(maxWidth: .infinity)
                                }.buttonStyle(.bordered)
                            }
                            Button { sharing = true } label: {
                                Label("Also use in other songs…", systemImage: "square.on.square").frame(maxWidth: .infinity)
                            }.buttonStyle(.bordered)
                        }.controlSize(.large)
                        Text("Your pick is the take the Mac puts in the edit for this song and setup. Set-aside takes stay on the Mac but are not used. "
                             + "Re-record opens the camera on this song and setup for a new take; this one stays until you set it aside.")
                            .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    }.padding()
                }
                .navigationTitle("\(song) · take \(t.takeNumber)").navigationBarTitleDisplayMode(.inline)
                .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
                .sheet(isPresented: $sharing) { SharedSheet(take: t) }
            }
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

/// Home screen: the Mac connection, for every production (pairing is per iPhone, not per production).
struct MacSection: View {
    @EnvironmentObject var model: RemoteModel
    @ObservedObject var client: TransferClient
    @State private var scanning = false
    var waiting: Int {
        model.productions.flatMap { $0.manifest.assets }
            .filter { $0.kind != "song_audio" && ["queued", "failed", "on_device"].contains($0.transferState ?? "") }.count
    }
    var body: some View {
        Section {
            HStack(spacing: 10) {
                Image(systemName: "desktopcomputer").foregroundStyle(client.connected ? Theme.ok : .secondary)
                VStack(alignment: .leading, spacing: 2) {
                    Text(client.isPaired ? (client.macName ?? "Your Mac") : "No Mac paired yet").font(.headline)
                    Text(client.isPaired ? (client.connected ? "Connected" : client.status) : "Pair once; takes then go over by themselves")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if client.isPaired && waiting > 0 {
                    Text("\(waiting) to send").font(.caption.bold()).padding(.horizontal, 8).padding(.vertical, 2)
                        .background(Capsule().fill(.orange))
                }
            }
            if client.isPaired {
                Button { client.start(); client.requestSync() } label: { Label("Send to Mac now", systemImage: "arrow.up.circle") }
            }
            Button { scanning = true } label: {
                Label(client.isPaired ? "Pair again (scan QR)" : "Pair with Mac (scan QR)", systemImage: "qrcode.viewfinder")
            }
        } header: { Text("Mac") }
        .onAppear { client.start() }
        .sheet(isPresented: $scanning) {
            QRScannerView { code in
                if let u = URL(string: code), client.pair(with: u) { client.start() }
                scanning = false
            }
        }
    }
}

/// Takes tab: what has reached the Mac, and a button to send the rest now. Takes also go by themselves right
/// after "Keep" while the phone is connected.
struct SendToMacSection: View {
    @EnvironmentObject var model: RemoteModel
    @ObservedObject var client: TransferClient
    @State private var exportURL: URL?
    var files: [MediaAsset] { (model.current?.manifest.assets ?? []).filter { $0.kind != "song_audio" } }
    var body: some View {
        let sent = files.filter { $0.transferState == "verified" }.count
        let moving = files.compactMap { client.progress[$0.assetId] }.filter { $0 < 1 }
        Section {
            HStack {
                Image(systemName: sent == files.count && !files.isEmpty ? "checkmark.circle.fill" : "arrow.up.circle")
                    .foregroundStyle(sent == files.count && !files.isEmpty ? Theme.ok : Theme.accent)
                VStack(alignment: .leading, spacing: 2) {
                    Text(files.isEmpty ? "Nothing to send yet" : "\(sent) of \(files.count) on the Mac").font(.headline)
                    Text(!client.isPaired ? "Pair with your Mac on the Productions screen first"
                         : client.connected ? (moving.isEmpty ? "Takes go over by themselves after Keep" : "Sending…")
                         : client.status)
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if let p = moving.first { ProgressView(value: p).frame(width: 70) }
            }
            if client.isPaired && sent < files.count {
                Button { client.start(); client.requestSync() } label: {
                    Label("Send to Mac now", systemImage: "arrow.up.circle.fill").frame(maxWidth: .infinity)
                }.buttonStyle(PrimaryButtonStyle())
            }
            Button("No connection? Export for AirDrop…") {
                do { if let p = model.current { exportURL = try PackageExporter.export(p, model: model) } }
                catch { model.lastError = "Export failed: \(error.localizedDescription)" }
            }.font(.subheadline)
            if let u = exportURL { ShareLink(item: u) { Label("Share \(u.lastPathComponent)", systemImage: "square.and.arrow.up") } }
        } header: { Text("Mac") }
    }
}


struct ReviewSheetID: Identifiable { let id: String }
