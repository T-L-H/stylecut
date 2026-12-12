import Foundation
import Network
import UIKit
import UserNotifications
import StyleCutKit

/// Finds the paired Mac, sends the manifest, then every queued asset as resumable, verified chunks.
/// Nothing is ever deleted from the phone; verification only updates the asset's transferState.
@MainActor
final class TransferClient: ObservableObject {
    @Published var status = "Not paired"
    @Published var progress: [String: Double] = [:]     // assetId → 0..1
    @Published var connected = false
    /// Questions from Premiere (via the Bridge), newest first; media cached under Caches/Review/.
    @Published var reviewItems: [ReviewItem] = []
    @Published var reviewMedia: [String: URL] = [:]      // "<itemId>/<name>" → local file
    /// StyleCut is on screen (scene active); sent to the Bridge, which pushes questions only while it is not.
    private(set) var onScreen = true
    /// The Bridge sends Apple pushes (it has an APNs key): no local notification of our own then.
    private var bridgePushes = false
    private var notifiedItems = Set(UserDefaults.standard.stringArray(forKey: "notifiedReviewItems") ?? [])
    private var answerWaiters: [String: CheckedContinuation<ReviewAnswerAck, Never>] = [:]
    /// Live mirror (Live.swift): the newest picture of Premiere while the Live screen is open.
    @Published var liveInfo: LiveFrameInfo?
    @Published var liveImage: UIImage?
    @Published var liveReceivedAt: Date?
    private(set) var watchingLive = false
    private var shoutWaiters: [String: CheckedContinuation<ShoutAck, Never>] = [:]
    private var watchWaiters: [String: CheckedContinuation<WatchTimelineAck, Never>] = [:]

    private var browser: NWBrowser?
    private var connection: NWConnection?
    private weak var model: RemoteModel?
    private var pairing: PairingPayload?
    private var pending: [String: (asset: MediaAsset, url: URL, offer: Offer)] = [:]
    private var waiting: [String: CheckedContinuation<Data, Error>] = [:]
    private var syncing = false
    private var syncAgain = false
    /// Extra time iOS gives after the phone locks (about 30 s): keeps a take sending and questions arriving.
    private var backgroundTask: UIBackgroundTaskIdentifier = .invalid

    init(model: RemoteModel) {
        self.model = model
        if let s = KeychainStore.load(), let u = URL(string: s), let p = PairingPayload(url: u) {
            pairing = p
            status = "Paired with \(p.hostName)"
        }
    }

    func pair(with url: URL) -> Bool {
        guard let p = PairingPayload(url: url) else { return false }
        KeychainStore.save(url.absoluteString)   // the secret lives only in the Keychain
        pairing = p
        status = "Paired with \(p.hostName)"
        return true
    }

    var isPaired: Bool { pairing != nil }
    var macName: String? { pairing?.hostName }

    func start() {
        guard let p = pairing, browser == nil, connection == nil else { return }
        let b = NWBrowser(for: .bonjourWithTXTRecord(type: StyleCutNetwork.serviceType, domain: nil), using: .tcp)
        b.browseResultsChangedHandler = { [weak self] results, _ in
            Task { @MainActor in
                guard let self, self.connection == nil else { return }
                for r in results {
                    if case .bonjour(let txt) = r.metadata, txt["id"] == p.bridgeId { self.connect(r.endpoint); break }
                }
            }
        }
        b.start(queue: .main)
        browser = b
        status = "Looking for \(p.hostName)…"
    }

    private func connect(_ endpoint: NWEndpoint) {
        guard let p = pairing else { return }
        let c = NWConnection(to: endpoint, using: StyleCutNetwork.parameters(psk: p.psk, identity: p.bridgeId))
        c.stateUpdateHandler = { [weak self] st in
            Task { @MainActor in
                guard let self else { return }
                switch st {
                case .ready: self.connected = true; self.status = "Connected to \(p.hostName)"; self.readLoop(); Task { await self.sync() }
                case .failed(let e): self.status = "Connection failed: \(e)"; self.reset()
                case .cancelled: self.reset()
                default: break
                }
            }
        }
        c.start(queue: .main)
        connection = c
    }

    private func reset() {
        connected = false
        connection = nil
        for (_, w) in waiting { w.resume(throwing: CancellationError()) }
        waiting = [:]
        for (id, w) in answerWaiters { w.resume(returning: ReviewAnswerAck(itemId: id, ok: false, reason: "lost the connection to the Mac")) }
        answerWaiters = [:]
        // look for the Mac again (it may have restarted or the phone changed network)
        browser?.cancel(); browser = nil
        Task { try? await Task.sleep(nanoseconds: 3_000_000_000); self.start() }
    }

    /// Called when the app comes back to the foreground: reconnects if needed and sends anything still waiting
    /// (a take interrupted by locking continues from the chunks the Mac already has).
    func resume() {
        endBackgroundTime()
        // Always a fresh connection: after sleep or a network change the old one can still look "ready" while the
        // Mac no longer has it (live 2026-12-12: "Connected" on the phone, no questions, nothing on the Mac's side).
        // Cancelling runs reset(), which answers anything waiting and looks for the Mac again.
        if let c = connection { c.cancel() } else { browser?.cancel(); browser = nil; start() }
    }

    /// Something new to send (a take, a reference photo): send it now, or right after the current pass.
    func requestSync() {
        guard isPaired else { return }
        if !connected { start(); return }   // sync runs when the connection is ready
        if syncing { syncAgain = true; return }
        Task { await sync() }
    }

    /// Tells the Bridge where to push and whether StyleCut is on screen (it pushes only while it is not).
    func reportPresence() {
        guard let conn = connection, connected else { return }
        #if DEBUG
        let sandbox = true
        #else
        let sandbox = false
        #endif
        conn.sendJSON(.pushRegister, PushRegistration(deviceToken: UserDefaults.standard.string(forKey: "apnsToken"),
                                                      foreground: onScreen, sandbox: sandbox))
    }

    func setOnScreen(_ on: Bool) {
        onScreen = on
        reportPresence()
    }

    /// The phone was locked or the app left the screen: ask iOS for its extra time so a take keeps sending and a
    /// question from Premiere can still raise a notification. iOS ends it after about 30 s; whatever is left is sent
    /// when the app is opened again. Later questions come as Apple pushes from the Bridge (PushNotifier).
    func enteredBackground() {
        guard isPaired, backgroundTask == .invalid else { return }
        backgroundTask = UIApplication.shared.beginBackgroundTask(withName: "StyleCut: sending and questions") { [weak self] in
            Task { @MainActor in self?.endBackgroundTime() }
        }
    }

    private func endBackgroundTime() {
        guard backgroundTask != .invalid else { return }
        UIApplication.shared.endBackgroundTask(backgroundTask)
        backgroundTask = .invalid
    }

    private func readLoop() {
        connection?.receiveStyleCut { [weak self] type, data, error in
            Task { @MainActor in
                guard let self else { return }
                if error != nil { self.connection?.cancel(); return }
                if let type, let data { self.dispatch(type, data) }
                self.readLoop()
            }
        }
    }

    private func dispatch(_ type: WireType, _ data: Data) {
        let key: String
        switch type {
        case .reviewList:
            if let l = try? JSONDecoder().decode(ReviewList.self, from: data) { receivedReview(l.items) }
            return
        case .reviewMedia:
            if let (h, bytes) = ReviewMediaFrame.decode(data) { storeMedia(h, bytes) }
            return
        case .liveFrame:
            if let (info, jpeg) = LiveFrame.decode(data) {
                liveInfo = info
                if info.premiere, let img = UIImage(data: jpeg) { liveImage = img }
                liveReceivedAt = Date()
            }
            return
        case .watchTimelineAck:
            if let a = try? JSONDecoder().decode(WatchTimelineAck.self, from: data) { watchWaiters.removeValue(forKey: a.requestId)?.resume(returning: a) }
            return
        case .shoutAck:
            if let a = try? JSONDecoder().decode(ShoutAck.self, from: data) { shoutWaiters.removeValue(forKey: a.shoutId)?.resume(returning: a) }
            return
        case .pushRegisterAck:
            if let a = try? JSONDecoder().decode(PushRegistrationAck.self, from: data) { bridgePushes = a.pushReady }
            return
        case .reviewAnswerAck:
            if let a = try? JSONDecoder().decode(ReviewAnswerAck.self, from: data) { answerWaiters.removeValue(forKey: a.itemId)?.resume(returning: a) }
            return
        case .manifestAck: key = "manifestAck"
        case .offerReply: key = "offerReply:" + ((try? JSONDecoder().decode(OfferReply.self, from: data))?.transferId ?? "")
        case .verified: key = "verified:" + ((try? JSONDecoder().decode(Verified.self, from: data))?.transferId ?? "")
        default: return
        }
        waiting.removeValue(forKey: key)?.resume(returning: data)
    }

    private func await_(_ key: String) async throws -> Data {
        try await withCheckedThrowingContinuation { waiting[key] = $0 }
    }

    /// Manifest first, then each asset whose transferState is queued/failed/on_device and whose file exists.
    func sync() async {
        guard !syncing else { syncAgain = true; return }
        syncing = true
        defer { syncing = false }
        repeat {
            syncAgain = false
            guard await syncPass() else { return }
        } while syncAgain
    }

    /// One pass over every production; false when the connection broke (the next connection starts again).
    private func syncPass() async -> Bool {
        guard let model, let conn = connection else { return false }
        conn.sendJSON(.hello, Hello(deviceId: model.deviceId, appVersion: "0.1", role: "remote"))
        if watchingLive { conn.sendJSON(.liveWatch, LiveWatch(on: true)) }   // a reconnect while watching
        reportPresence()
        for p in model.productions {
            do {
                conn.sendMessage(.manifest, try JSONEncoder().encode(p.manifest))
                _ = try await await_("manifestAck")
                for a in p.manifest.assets where ["queued", "failed", "on_device"].contains(a.transferState ?? "") {
                    guard let url = model.fileURL(for: a, in: p) else { continue }
                    try await send(asset: a, url: url, production: p)
                }
            } catch { status = "Transfer interrupted: \(error.localizedDescription)"; return false }
        }
        status = "Up to date"
        return true
    }

    private func send(asset: MediaAsset, url: URL, production p: ProductionStore) async throws {
        guard let conn = connection else { throw CancellationError() }
        let size = (try FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int) ?? 0
        let sha = try await Task.detached { try FileHash.sha256(of: url) }.value
        let transferId = UUID()
        let tid = transferId.uuidString.lowercased()
        let offer = Offer(transferId: tid, assetId: asset.assetId, productionId: p.manifest.production.productionId,
                          sha256: sha, byteSize: size, chunkSize: defaultChunkSize, originalFilename: asset.originalFilename)
        for attempt in 1...3 {
            conn.sendJSON(.offer, offer)
            let reply = try JSONDecoder().decode(OfferReply.self, from: try await await_("offerReply:\(tid)"))
            if reply.status == .duplicate { mark(asset.assetId, "verified", sha: sha); return }
            if reply.status == .reject { throw NSError(domain: "StyleCut", code: 2, userInfo: [NSLocalizedDescriptionKey: reply.reason ?? "rejected"]) }
            var ledger = ChunkLedger(offer: offer)
            ledger.received = Set(reply.haveChunks)
            let h = try FileHandle(forReadingFrom: url)
            defer { try? h.close() }
            for i in ledger.missing {
                try h.seek(toOffset: UInt64(i * offer.chunkSize))
                let bytes = try h.read(upToCount: ledger.expectedLength(of: i)) ?? Data()
                let frame = ChunkFrame(transferId: transferId, index: UInt32(i), bytes: bytes).encoded()
                try await withCheckedThrowingContinuation { (c: CheckedContinuation<Void, Error>) in
                    conn.sendMessage(.chunk, frame) { e in if let e { c.resume(throwing: e) } else { c.resume() } }
                }
                progress[asset.assetId] = Double(i + 1) / Double(ledger.chunkCount)
            }
            conn.sendJSON(.complete, Complete(transferId: tid))
            let v = try JSONDecoder().decode(Verified.self, from: try await await_("verified:\(tid)"))
            if v.ok { mark(asset.assetId, "verified", sha: sha); return }
            mark(asset.assetId, attempt == 3 ? "failed" : "queued", sha: sha)
        }
    }

    // MARK: review (questions from Premiere)

    private func receivedReview(_ items: [ReviewItem]) {
        reviewItems = items
        for it in items {
            for name in [it.image, it.video].compactMap({ $0 }) where reviewMedia["\(it.itemId)/\(name)"] == nil {
                connection?.sendJSON(.reviewMediaRequest, ReviewMediaRequest(itemId: it.itemId, name: name))
            }
            // on screen: the question shows in the app; off screen: the Bridge's Apple push, else a local one
            if !notifiedItems.contains(it.itemId) {
                if onScreen || bridgePushes { markNotified(it.itemId) } else { notify(it) }
            }
        }
    }

    private static var mediaDir: URL {
        let d = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("Review", isDirectory: true)
        try? FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
        return d
    }

    private func storeMedia(_ h: ReviewMediaRequest, _ bytes: Data) {
        // names come from the Bridge's item list; keep only the last path component
        let safe = (h.itemId + "-" + h.name).replacingOccurrences(of: "/", with: "_")
        let url = Self.mediaDir.appendingPathComponent(safe)
        do { try bytes.write(to: url, options: .atomic); reviewMedia["\(h.itemId)/\(h.name)"] = url } catch {}
    }

    func media(_ item: ReviewItem, _ name: String?) -> URL? { name.flatMap { reviewMedia["\(item.itemId)/\($0)"] } }

    private var requestedMedia: Set<String> = []
    /// Asks the Mac for one of an item's media files (decision clips are fetched when the user opens them).
    func requestMedia(_ item: ReviewItem, _ name: String?) {
        guard let name, reviewMedia["\(item.itemId)/\(name)"] == nil, connected else { return }
        let key = "\(item.itemId)/\(name)"
        if requestedMedia.contains(key) { return }
        requestedMedia.insert(key)
        connection?.sendJSON(.reviewMediaRequest, ReviewMediaRequest(itemId: item.itemId, name: name))
    }

    /// Start or stop the live picture of Premiere (only sent while a phone watches).
    func watchLive(_ on: Bool) {
        watchingLive = on
        if !on { liveInfo = nil; liveImage = nil; liveReceivedAt = nil }
        if connected { connection?.sendJSON(.liveWatch, LiveWatch(on: on)) }
    }

    /// "Something's wrong": goes to the supervisor on the Mac with the picture the editor was looking at.
    func shout(_ note: String) async -> ShoutAck {
        let s = Shout(note: note, at: ISO8601DateFormatter().string(from: Date()), frameAt: liveInfo?.at)
        guard let conn = connection, connected else { return ShoutAck(shoutId: s.shoutId, ok: false, reason: "not connected to the Mac") }
        return await withCheckedContinuation { c in
            shoutWaiters[s.shoutId] = c
            conn.sendJSON(.shout, s)
        }
    }

    /// "Watch timeline": the run pauses at the next step and Premiere exports the timeline; the video comes back as the
    /// question `request.itemId`.
    func watchTimeline(_ sequenceId: String?) async -> (WatchTimelineRequest, WatchTimelineAck) {
        let r = WatchTimelineRequest(sequenceId: sequenceId, at: ISO8601DateFormatter().string(from: Date()))
        guard let conn = connection, connected else { return (r, WatchTimelineAck(requestId: r.requestId, ok: false, reason: "not connected to the Mac")) }
        let ack = await withCheckedContinuation { c in
            watchWaiters[r.requestId] = c
            conn.sendJSON(.watchTimeline, r)
        }
        return (r, ack)
    }

    /// Sends the answer and waits for the Bridge to record it.
    func answer(_ a: ReviewAnswer) async -> ReviewAnswerAck {
        guard let conn = connection, connected else { return ReviewAnswerAck(itemId: a.itemId, ok: false, reason: "not connected to the Mac") }
        return await withCheckedContinuation { c in
            answerWaiters[a.itemId] = c
            conn.sendJSON(.reviewAnswer, a)
        }
    }

    /// A local notification for a new question (shown while the app runs or was recently in use; see docs).
    private func markNotified(_ id: String) {
        notifiedItems.insert(id)
        UserDefaults.standard.set(Array(notifiedItems.suffix(500)), forKey: "notifiedReviewItems")
    }

    private func notify(_ it: ReviewItem) {
        markNotified(it.itemId)
        let c = UNMutableNotificationContent()
        c.title = it.title
        c.body = it.detail ?? (it.sequenceName.map { "In \($0)" } ?? "StyleCut has a question")
        c.sound = .default
        c.userInfo = ["reviewItemId": it.itemId]
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "review-" + it.itemId, content: c, trigger: nil))
    }

    private func mark(_ assetId: String, _ state: String, sha: String) {
        model?.update { p in
            if let i = p.manifest.assets.firstIndex(where: { $0.assetId == assetId }) {
                p.manifest.assets[i].transferState = state
                p.manifest.assets[i].sha256 = sha
            }
        }
        progress[assetId] = state == "verified" ? 1 : progress[assetId]
    }
}

/// Pairing secret in the iOS Keychain.
enum KeychainStore {
    static let service = "com.stylecut.remote.pairing"
    static func save(_ value: String) {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service]
        SecItemDelete(base as CFDictionary)
        var add = base
        add[kSecValueData as String] = Data(value.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(add as CFDictionary, nil)
    }
    static func load() -> String? {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne]
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }
}
