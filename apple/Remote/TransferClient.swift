import Foundation
import Network
import StyleCutKit

/// Finds the paired Mac, sends the manifest, then every queued asset as resumable, verified chunks.
/// Nothing is ever deleted from the phone; verification only updates the asset's transferState.
@MainActor
final class TransferClient: ObservableObject {
    @Published var status = "Not paired"
    @Published var progress: [String: Double] = [:]     // assetId → 0..1
    @Published var connected = false

    private var browser: NWBrowser?
    private var connection: NWConnection?
    private weak var model: RemoteModel?
    private var pairing: PairingPayload?
    private var pending: [String: (asset: MediaAsset, url: URL, offer: Offer)] = [:]
    private var waiting: [String: CheckedContinuation<Data, Error>] = [:]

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

    func start() {
        guard let p = pairing, browser == nil else { return }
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
        guard let model, let conn = connection else { return }
        conn.sendJSON(.hello, Hello(deviceId: model.deviceId, appVersion: "0.1", role: "remote"))
        for p in model.productions {
            do {
                conn.sendMessage(.manifest, try JSONEncoder().encode(p.manifest))
                _ = try await await_("manifestAck")
                for a in p.manifest.assets where ["queued", "failed", "on_device"].contains(a.transferState ?? "") {
                    guard let url = model.fileURL(for: a, in: p) else { continue }
                    try await send(asset: a, url: url, production: p)
                }
            } catch { status = "Transfer interrupted: \(error.localizedDescription)"; return }
        }
        status = "Up to date"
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
