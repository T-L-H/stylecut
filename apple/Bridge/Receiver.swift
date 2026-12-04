import Foundation
import AVFoundation
import StyleCutKit

/// Resumable, verified file reception (docs/PROTOCOL.md §1 Transfer rules).
/// Partial data: <production>/.incoming/<transferId>.partial + <transferId>.json (ChunkLedger).
actor Receiver {
    let store: ManifestStore
    private var ledgers: [String: (ledger: ChunkLedger, productionId: String, dir: URL)] = [:]
    var onProgress: (@Sendable (String, Double) -> Void)?

    init(store: ManifestStore) { self.store = store }

    func setProgressHandler(_ h: @escaping @Sendable (String, Double) -> Void) { onProgress = h }

    func handleOffer(_ offer: Offer) async throws -> OfferReply {
        guard let dir = try await store.folder(for: offer.productionId) else {
            return OfferReply(transferId: offer.transferId, status: .reject, haveChunks: [], reason: "send manifest first")
        }
        if try await store.existingAsset(withHash: offer.sha256, productionId: offer.productionId) != nil {
            return OfferReply(transferId: offer.transferId, status: .duplicate, haveChunks: [])
        }
        let incoming = dir.appendingPathComponent(".incoming", isDirectory: true)
        try FileManager.default.createDirectory(at: incoming, withIntermediateDirectories: true)
        let ledgerURL = incoming.appendingPathComponent("\(offer.transferId).json")
        var ledger = ChunkLedger(offer: offer)
        if let data = try? Data(contentsOf: ledgerURL), let old = try? JSONDecoder().decode(ChunkLedger.self, from: data),
           old.sha256 == offer.sha256, old.chunkSize == offer.chunkSize, old.byteSize == offer.byteSize {
            ledger = old   // resume
        }
        let partial = incoming.appendingPathComponent("\(offer.transferId).partial")
        if !FileManager.default.fileExists(atPath: partial.path) {
            FileManager.default.createFile(atPath: partial.path, contents: nil)
            ledger.received = []
        }
        ledgers[offer.transferId] = (ledger, offer.productionId, dir)
        try persist(offer.transferId)
        return OfferReply(transferId: offer.transferId, status: .accept, haveChunks: ledger.received.sorted())
    }

    /// Returns true when the chunk was accepted.
    func handleChunk(_ frame: ChunkFrame) throws -> Bool {
        let id = frame.transferId.uuidString.lowercased()
        guard var entry = ledgers[id] ?? ledgers.first(where: { $0.key.lowercased() == id })?.value else { return false }
        let index = Int(frame.index)
        guard entry.ledger.expectedLength(of: index) == frame.bytes.count else { return false }
        let partial = entry.dir.appendingPathComponent(".incoming/\(entry.ledger.transferId).partial")
        let h = try FileHandle(forWritingTo: partial)
        defer { try? h.close() }
        try h.seek(toOffset: UInt64(index * entry.ledger.chunkSize))
        try h.write(contentsOf: frame.bytes)
        _ = entry.ledger.accept(index: index, length: frame.bytes.count)
        ledgers[entry.ledger.transferId] = entry
        if index % 16 == 0 || entry.ledger.isComplete { try persist(entry.ledger.transferId) }
        onProgress?(entry.ledger.transferId, entry.ledger.progress)
        return true
    }

    /// A clap-along take just arrived: ask the backend (through its file queue) to measure the headphone delay from it.
    /// The result is stored per output route in Metadata/Calibration.json and applied to every later take's sync.
    private func queueCalibration(productionDir: URL, takeId: String) {
        let inbox = store.root.appendingPathComponent(".backend/queue/inbox", isDirectory: true)
        let job: [String: Any] = ["jobId": "calibrate-\(takeId)", "type": "calibrate_from_take",
                                  "params": ["productionDir": productionDir.path, "takeId": takeId]]
        do {
            try FileManager.default.createDirectory(at: inbox, withIntermediateDirectories: true)
            let data = try JSONSerialization.data(withJSONObject: job)
            let tmp = inbox.appendingPathComponent(".calibrate-\(takeId).tmp")
            try data.write(to: tmp)
            try? FileManager.default.removeItem(at: inbox.appendingPathComponent("calibrate-\(takeId).json"))
            try FileManager.default.moveItem(at: tmp, to: inbox.appendingPathComponent("calibrate-\(takeId).json"))
        } catch {}
    }

    func handleComplete(_ transferId: String) async -> Verified {
        guard let entry = ledgers[transferId] else {
            return Verified(transferId: transferId, ok: false, sha256: nil, relativePath: nil, error: "unknown transfer")
        }
        let incoming = entry.dir.appendingPathComponent(".incoming")
        let partial = incoming.appendingPathComponent("\(transferId).partial")
        guard entry.ledger.isComplete else {
            return Verified(transferId: transferId, ok: false, sha256: nil, relativePath: nil, error: "missing chunks \(entry.ledger.missing.prefix(10))")
        }
        do {
            let sha = try FileHash.sha256(of: partial)
            guard sha == entry.ledger.sha256 else {
                try? FileManager.default.removeItem(at: partial)
                try? FileManager.default.removeItem(at: incoming.appendingPathComponent("\(transferId).json"))
                ledgers[transferId] = nil
                return Verified(transferId: transferId, ok: false, sha256: sha, relativePath: nil, error: BridgeError.hashMismatch.localizedDescription)
            }
            guard let doc = try await store.load(entry.productionId)?.1 else { throw BridgeError.unknownProduction }
            let manifest = try doc.decode(ProductionManifest.self)
            guard let asset = manifest.assets.first(where: { $0.assetId == entry.ledger.assetId }) else { throw BridgeError.unknownAsset }
            let folder = Organizer.destinationFolder(for: asset, in: manifest)
            let name = Organizer.fileName(for: asset, in: manifest)
            let rel = "\(folder)/\(name)"
            let dest = entry.dir.appendingPathComponent(rel)
            try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
            if FileManager.default.fileExists(atPath: dest.path) { try FileManager.default.removeItem(at: dest) }
            try FileManager.default.moveItem(at: partial, to: dest)
            try? FileManager.default.removeItem(at: incoming.appendingPathComponent("\(transferId).json"))
            let media = await MediaInfo.probe(dest)
            try await store.markVerified(productionId: entry.productionId, assetId: asset.assetId, relativePath: rel,
                                         sha256: sha, byteSize: entry.ledger.byteSize, media: media)
            ledgers[transferId] = nil
            if let take = manifest.takes.first(where: { $0.assetId == asset.assetId }), take.isCalibration {
                queueCalibration(productionDir: entry.dir, takeId: take.takeId)
            }
            return Verified(transferId: transferId, ok: true, sha256: sha, relativePath: rel, error: nil)
        } catch {
            return Verified(transferId: transferId, ok: false, sha256: nil, relativePath: nil, error: error.localizedDescription)
        }
    }

    private func persist(_ id: String) throws {
        guard let e = ledgers[id] else { return }
        try atomicWrite(JSONEncoder().encode(e.ledger), to: e.dir.appendingPathComponent(".incoming/\(id).json"))
    }
}

/// Media metadata via AVFoundation (duration, dimensions, frame rate, audio format).
enum MediaInfo {
    static func probe(_ url: URL) async -> [String: JSONValue] {
        let asset = AVURLAsset(url: url)
        var out: [String: JSONValue] = [:]
        if let d = try? await asset.load(.duration) { out["durationSec"] = .number(d.seconds) }
        if let v = try? await asset.loadTracks(withMediaType: .video).first {
            let size = (try? await v.load(.naturalSize)) ?? .zero
            let t = (try? await v.load(.preferredTransform)) ?? .identity
            let rotated = size.applying(t)
            let fps = (try? await v.load(.nominalFrameRate)) ?? 0
            out["video"] = .object(["width": .number(abs(rotated.width.rounded())), "height": .number(abs(rotated.height.rounded())),
                                    "frameRate": .number(Double(fps))])
        }
        if let a = try? await asset.loadTracks(withMediaType: .audio).first,
           let desc = try? await a.load(.formatDescriptions).first,
           let asbd = CMAudioFormatDescriptionGetStreamBasicDescription(desc)?.pointee {
            out["audio"] = .object(["sampleRate": .number(asbd.mSampleRate), "channelCount": .number(Double(asbd.mChannelsPerFrame))])
        }
        return out
    }
}
