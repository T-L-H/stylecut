import SwiftUI
import StyleCutKit
import UniformTypeIdentifiers

@main
struct StyleCutBridgeApp: App {
    @StateObject private var model = BridgeModel()
    var body: some Scene {
        WindowGroup("StyleCut Bridge") { ContentView().environmentObject(model).frame(minWidth: 760, minHeight: 520) }
        MenuBarExtra("StyleCut", systemImage: model.service.listening ? "dot.radiowaves.left.and.right" : "antenna.radiowaves.left.and.right.slash") {
            Text(model.service.listening ? "Receiving from iPhone" : "Not listening")
            Button("Quit") { NSApp.terminate(nil) }
        }
    }
}

@MainActor
final class BridgeModel: ObservableObject {
    @AppStorage("stylecutRoot") var rootPath = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("StyleCut").path
    @AppStorage("backendPath") var backendPath = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("stylecut/.venv/bin/stylecut-backend").path
    // Read once at launch: each Keychain read of an ad-hoc-signed build can raise its own password prompt
    // (live: two prompts at launch, and the window never became active afterwards).
    @Published var pairing: PairingPayload
    @Published var service: BridgeService
    @Published var backend: BackendLauncher
    struct ProductionEntry: Identifiable { var id: URL { dir }; let dir: URL; let manifest: ProductionManifest }
    @Published var productions: [ProductionEntry] = []
    @Published var importMessage = ""
    let uiAssist: UIAssistRunner
    let capture: SessionCapture

    init() {
        let root = URL(fileURLWithPath: UserDefaults.standard.string(forKey: "stylecutRoot")
                       ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("StyleCut").path)
        try? FileManager.default.createDirectory(at: root.appendingPathComponent("Productions"), withIntermediateDirectories: true)
        let p = PairingKeychain.loadOrCreate()
        pairing = p
        service = BridgeService(root: root, pairing: p)
        backend = BackendLauncher(executable: URL(fileURLWithPath: UserDefaults.standard.string(forKey: "backendPath")
                                  ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("stylecut/.venv/bin/stylecut-backend").path), root: root)
        uiAssist = UIAssistRunner(root: root)
        capture = SessionCapture(root: root)
        service.start()
        backend.start()
        uiAssist.start()
        capture.start()
        Task { await refresh() }
        #if DEBUG
        // Development: creating <root>/.backend/dev/pair-simulator does the same as the debug button (for scripted tests).
        let trigger = root.appendingPathComponent(".backend/dev/pair-simulator")
        Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            Task { @MainActor in
                guard FileManager.default.fileExists(atPath: trigger.path) else { return }
                try? FileManager.default.removeItem(at: trigger)
                self?.pairSimulator()
            }
        }
        #endif
    }

    func refresh() async { productions = await service.store.allProductions().map { ProductionEntry(dir: $0.0, manifest: $0.1) } }

    #if DEBUG
    func pairSimulator() {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/xcrun")
        p.arguments = ["simctl", "openurl", "booted", pairing.url.absoluteString]
        do { try p.run(); service.note("Sent the pairing link to the booted iOS Simulator") }
        catch { service.note("Could not reach the iOS Simulator: \(error.localizedDescription)") }
    }
    #endif

    func rotatePairing() {
        pairing = PairingKeychain.rotate()
        service.stop()
        service = BridgeService(root: URL(fileURLWithPath: rootPath), pairing: pairing)
        service.start()
    }

    func importPackage(_ url: URL) {
        Task {
            do {
                let r = try await PackageImporter.importPackage(url, store: service.store, receiverRoot: URL(fileURLWithPath: rootPath))
                importMessage = "Imported \(r.imported.count), failed \(r.failed.count), unassigned \(r.unassigned.count)"
                await refresh()
            } catch { importMessage = "Import failed: \(error.localizedDescription)" }
        }
    }
}

struct ContentView: View {
    @EnvironmentObject var model: BridgeModel
    @State private var tab = "pair"
    @State private var pickingPackage = false

    var body: some View {
        NavigationSplitView {
            List(selection: $tab) {
                Label("Pair iPhone", systemImage: "qrcode").tag("pair")
                Label("Review", systemImage: "iphone.and.arrow.forward").tag("review")
                Label("Transfers", systemImage: "arrow.down.circle").tag("transfers")
                Label("Productions", systemImage: "film.stack").tag("productions")
                Label("Backend", systemImage: "cpu").tag("backend")
                Label("UI Assist", systemImage: "cursorarrow.click.2").tag("uiassist")
                Label("Log", systemImage: "list.bullet.rectangle").tag("log")
            }
        } detail: {
            switch tab {
            case "pair": pairView
            case "review": ReviewQueueView(service: model.service)
            case "transfers": transfersView
            case "productions": productionsView
            case "backend": backendView
            case "uiassist": UIAssistView(runner: model.uiAssist, capture: model.capture)
            default: List(model.service.log, id: \.self) { Text($0).font(.caption.monospaced()) }
            }
        }
        .fileImporter(isPresented: $pickingPackage, allowedContentTypes: [.zip, .data]) { r in
            if case .success(let url) = r { model.importPackage(url) }
        }
    }

    var pairView: some View {
        // Scrolls when the window is short; the code shrinks with the window (never cropped).
        ScrollView {
        VStack(spacing: 16) {
            #if DEBUG
            // Development only: hands the pairing link to the booted iOS Simulator (it has no camera to scan the
            // code), without the secret leaving this app and the simulator.
            Button("Pair the booted iOS Simulator (debug)") { model.pairSimulator() }
            #endif
            Text("Scan with StyleCut Remote → Settings → Pair with Mac").font(.headline)
            if let img = PairingKeychain.qrImage(for: model.pairing) {
                Image(nsImage: img).interpolation(.none).resizable().aspectRatio(1, contentMode: .fit)
                    .frame(minWidth: 180, maxWidth: 300)
            }
            Text(model.service.listening ? "Listening on the local network" : "Not listening").foregroundStyle(model.service.listening ? .green : .red)
            Text("Connected: \(model.service.peers.joined(separator: ", "))").font(.caption)
            Button("Revoke all paired iPhones (new code)", role: .destructive) { model.rotatePairing() }
        }.padding().frame(maxWidth: .infinity)
        }
    }

    var transfersView: some View {
        VStack(alignment: .leading) {
            HStack {
                Button("Import AirDrop Package…") { pickingPackage = true }
                Text(model.importMessage).font(.caption)
            }.padding(.bottom, 8)
            List(model.service.transfers.values.sorted { $0.name < $1.name }) { t in
                VStack(alignment: .leading) {
                    HStack { Text(t.name); Spacer(); Text(t.state).font(.caption) }
                    ProgressView(value: t.progress)
                }
            }
        }.padding()
    }

    var productionsView: some View {
        List(model.productions) { entry in
            let dir = entry.dir, m = entry.manifest
            VStack(alignment: .leading) {
                Text(m.production.name).font(.headline)
                let verified = m.assets.filter { $0.transferState == "verified" }.count
                Text("\(m.songs.count) songs · \(m.angles.count) angles · \(m.takes.count) takes · \(verified)/\(m.assets.count) files on this Mac").font(.caption)
                Button("Show in Finder") { NSWorkspace.shared.activateFileViewerSelecting([dir]) }
            }
        }.task { await model.refresh() }
    }

    var backendView: some View { BackendView(model: model, backend: model.backend) }
}

/// Watches the launcher itself (a nested ObservableObject does not refresh ContentView: the page kept saying
/// "Stopped" and showing an old error while the backend was running).
struct BackendView: View {
    @ObservedObject var model: BridgeModel
    @ObservedObject var backend: BackendLauncher
    var body: some View {
        Form {
            TextField("StyleCut root", text: $model.rootPath)
            TextField("stylecut-backend executable", text: $model.backendPath)
            HStack {
                Text(backend.running ? "Running" : "Stopped").foregroundStyle(backend.running ? .green : .secondary)
                Button(backend.running ? "Stop" : "Start") {
                    if backend.running { backend.stop() }
                    else { backend.executable = URL(fileURLWithPath: model.backendPath); backend.start() }
                }
            }
            if backend.lastOutput.contains("Address already in use") {
                Text("Another StyleCut backend is already running on this Mac, so this one stopped. The panel uses the "
                     + "running one; stop it first if you want the Bridge to run it.").font(.caption).foregroundStyle(.orange)
            }
            Section("Output") {
                Text(backend.lastOutput.isEmpty ? "—" : backend.lastOutput).font(.caption.monospaced())
                    .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            }
        }.formStyle(.grouped)
    }
}

/// The questions waiting for the phone (written by the Premiere panel), as the phone will see them.
struct ReviewQueueView: View {
    @ObservedObject var service: BridgeService
    var body: some View {
        List {
            Section("\(service.openReview.count) open — answered on the iPhone (StyleCut Remote › Review)") {
                ForEach(service.openReview) { it in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(it.title).font(.headline)
                        if let d = it.detail { Text(d).font(.caption) }
                        Text([it.kind.rawValue, it.sequenceName, it.createdAt].compactMap { $0 }.joined(separator: " · "))
                            .font(.caption2).foregroundStyle(.secondary)
                    }
                }
            }
            Section("Phones connected") { Text(service.peers.isEmpty ? "none" : service.peers.joined(separator: ", ")) }
        }
    }
}
