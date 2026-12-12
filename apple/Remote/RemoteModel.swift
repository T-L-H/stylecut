import Foundation
import SwiftUI
import UIKit
import Photos
import AVFoundation
import StyleCutKit

/// App state. Each production lives in Documents/Productions/<productionId>/{Production.json, Media/, Audio/, Images/}.
/// Media files are named by assetId; original names stay in the manifest.
@MainActor
final class RemoteModel: ObservableObject {
    @Published var productions: [ProductionStore] = []
    @Published var current: ProductionStore?
    @Published var lastError: String?
    /// The paired Mac's connection, for the whole app (transfers and review questions).
    @Published var client: TransferClient?
    /// Set by a tapped notification: the question to open.
    @Published var openReviewItemId: String?
    /// A question notification was tapped: it opens over the live picture of Premiere (sideways).
    @Published var openLiveItemId: String?
    /// Set by Progress → Record: the Record tab switches to this song and setup.
    struct RecordJump: Equatable { let song: String; let angle: String }
    @Published var recordJump: RecordJump?
    /// Set to open Record in b-roll mode (from the Progress tab).
    @Published var brollJump = false

    /// Whether the user said this production will have b-roll (asked when it was created; phone-only).
    func plansBroll(_ productionId: String) -> Bool { UserDefaults.standard.bool(forKey: "plansBroll." + productionId) }
    func setPlansBroll(_ on: Bool, productionId: String) {
        UserDefaults.standard.set(on, forKey: "plansBroll." + productionId); objectWillChange.send()
    }
    let audio = AudioSessionManager()
    let deviceId: String

    init() {
        if let d = UserDefaults.standard.string(forKey: "deviceId") { deviceId = d }
        else { deviceId = UUID().uuidString.lowercased(); UserDefaults.standard.set(deviceId, forKey: "deviceId") }
        loadAll()
        client = TransferClient(model: self)
    }

    static var docs: URL { FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0] }
    func dir(_ p: ProductionStore) -> URL { Self.docs.appendingPathComponent("Productions/\(p.manifest.production.productionId)", isDirectory: true) }
    func mediaURL(_ assetId: String, ext: String, in p: ProductionStore) -> URL { dir(p).appendingPathComponent("Media/\(assetId).\(ext)") }

    func fileURL(for asset: MediaAsset, in p: ProductionStore) -> URL? {
        let ext = (asset.originalFilename as NSString).pathExtension
        let u = mediaURL(asset.assetId, ext: ext.isEmpty ? "mov" : ext, in: p)
        return FileManager.default.fileExists(atPath: u.path) ? u : nil
    }

    func loadAll() {
        let root = Self.docs.appendingPathComponent("Productions")
        let dirs = (try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? []
        productions = dirs.compactMap { d in
            guard let data = try? Data(contentsOf: d.appendingPathComponent("Production.json")),
                  let m = try? JSONDecoder().decode(ProductionManifest.self, from: data) else { return nil }
            return ProductionStore(manifest: m)
        }.sorted { $0.manifest.production.updatedAt > $1.manifest.production.updatedAt }
        for p in productions { fillMissingSongLengths(p) }
    }

    /// Songs imported before their length was read (or by an older version) get it from the audio file, so the
    /// part-to-record sliders and stopping at the end of the song work.
    private func fillMissingSongLengths(_ p: ProductionStore) {
        var q = p
        var changed = false
        for (i, s) in q.manifest.songs.enumerated() where s.durationSec == nil {
            guard let aid = s.audioAssetId, let a = q.manifest.assets.first(where: { $0.assetId == aid }),
                  let url = fileURL(for: a, in: q), let f = try? AVAudioFile(forReading: url) else { continue }
            q.manifest.songs[i].durationSec = Double(f.length) / f.processingFormat.sampleRate
            q.manifest.songs[i].sampleRate = Int(f.processingFormat.sampleRate)
            q.manifest.songs[i].channelCount = Int(f.processingFormat.channelCount)
            changed = true
        }
        if changed { save(q) }
    }

    func save(_ p: ProductionStore) {
        do {
            try atomicWrite(JSONEncoder.stylecut.encode(p.manifest), to: dir(p).appendingPathComponent("Production.json"))
            if let i = productions.firstIndex(where: { $0.manifest.production.productionId == p.manifest.production.productionId }) { productions[i] = p }
            else { productions.insert(p, at: 0) }
            if current?.manifest.production.productionId == p.manifest.production.productionId { current = p }
            client?.requestSync()   // the Mac gets every change (and new takes) right away, not on the next connect
        } catch { lastError = "Could not save: \(error.localizedDescription)" }
    }

    func update(_ change: (inout ProductionStore) throws -> Void) {
        guard var p = current else { return }
        do { try change(&p); save(p) } catch { lastError = "\(error)" }
    }

    /// Removes a production from this iPhone (its takes in the Camera Roll stay). The Mac keeps the copy it already has.
    func deleteProduction(_ p: ProductionStore) {
        let id = p.manifest.production.productionId
        do {
            try FileManager.default.removeItem(at: dir(p))
            productions.removeAll { $0.manifest.production.productionId == id }
            if current?.manifest.production.productionId == id { current = nil }
        } catch { lastError = "Could not delete: \(error.localizedDescription)" }
    }

    func createProduction(name: String) {
        do { let p = try ProductionStore.create(name: name); save(p); current = p } catch { lastError = "\(error)" }
    }

    /// Copies an imported audio file into the production and attaches it to the song (bulk import supported).
    func importSongs(_ urls: [URL]) {
        update { p in
            for url in urls {
                let scoped = url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                let song = try p.addSong(url.deletingPathExtension().lastPathComponent, originalFilename: url.lastPathComponent)
                let asset = try p.setSongAudio(song.songId, filename: url.lastPathComponent)
                let dest = mediaURL(asset.assetId, ext: url.pathExtension, in: p)
                try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
                try FileManager.default.copyItem(at: url, to: dest)
                if let i = p.manifest.songs.firstIndex(where: { $0.songId == song.songId }), let f = try? AVAudioFile(forReading: dest) {
                    p.manifest.songs[i].durationSec = Double(f.length) / f.processingFormat.sampleRate
                    p.manifest.songs[i].sampleRate = Int(f.processingFormat.sampleRate)
                    p.manifest.songs[i].channelCount = Int(f.processingFormat.channelCount)
                }
            }
        }
    }

    func referenceImage(for angle: CameraAngle) -> UIImage? {
        guard let p = current, let aid = angle.referenceImageAssetId,
              let a = p.manifest.assets.first(where: { $0.assetId == aid }), let url = fileURL(for: a, in: p) else { return nil }
        return UIImage(contentsOfFile: url.path)
    }

    /// Stores a reference photo for an angle; the previous image asset record is kept.
    func setReferenceImage(_ data: Data, for angleId: String) {
        update { p in
            let asset = p.addAsset(kind: "reference_image", filename: "reference.jpg")
            let dest = mediaURL(asset.assetId, ext: "jpg", in: p)
            try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
            try data.write(to: dest)
            if let i = p.manifest.angles.firstIndex(where: { $0.angleId == angleId }) { p.manifest.angles[i].referenceImageAssetId = asset.assetId }
            if let i = p.manifest.assets.firstIndex(where: { $0.assetId == asset.assetId }) { p.manifest.assets[i].transferState = "queued" }
        }
    }

    func songAudioURL(_ songId: String) -> URL? {
        guard let p = current, let s = p.manifest.songs.first(where: { $0.songId == songId }), let aid = s.audioAssetId,
              let a = p.manifest.assets.first(where: { $0.assetId == aid }) else { return nil }
        return fileURL(for: a, in: p)
    }

    /// Saves a finished take into the production, the Camera Roll, and the transfer queue.
    func addRecordedTake(song: String, angle: String, file: URL, sync: SyncMetadata, note: String = "") async {
        guard var p = current else { return }
        do {
            var take = try p.addTake(song: song, angle: angle, assetFilename: file.lastPathComponent, sync: sync)
            if !note.isEmpty, let ti = p.manifest.takes.firstIndex(where: { $0.takeId == take.takeId }) {
                p.manifest.takes[ti].notes = note
                p.manifest.takes[ti].status = "needs_review"
                take = p.manifest.takes[ti]
            }
            let dest = mediaURL(take.assetId!, ext: "mov", in: p)
            try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
            try FileManager.default.moveItem(at: file, to: dest)
            if let i = p.manifest.assets.firstIndex(where: { $0.assetId == take.assetId }) {
                p.manifest.assets[i].byteSize = (try? FileManager.default.attributesOfItem(atPath: dest.path)[.size] as? Int) ?? nil
                p.manifest.assets[i].sourceDeviceId = deviceId
                p.manifest.assets[i].photosLocalIdentifier = await PhotosSaver.save(dest)
                p.manifest.assets[i].transferState = "queued"
            }
            save(p)   // sends it right away; it keeps going for ~30 s if the phone is locked
        } catch { lastError = "Could not save take: \(error.localizedDescription)" }
    }
}

extension RemoteModel {
    /// Saves a b-roll clip (no music, no song): shared footage in category "broll", for any song. It goes to the
    /// Camera Roll and the Mac like a take and lands in Shared/broll there.
    func addBroll(file: URL) async {
        guard var p = current else { return }
        do {
            let n = p.manifest.assets.filter { $0.kind == "shared" && $0.category == "broll" }.count + 1
            let asset = p.addAsset(kind: "shared", filename: "B-roll_\(n).mov", category: "broll")
            let dest = mediaURL(asset.assetId, ext: "mov", in: p)
            try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
            try FileManager.default.moveItem(at: file, to: dest)
            if let i = p.manifest.assets.firstIndex(where: { $0.assetId == asset.assetId }) {
                p.manifest.assets[i].byteSize = (try? FileManager.default.attributesOfItem(atPath: dest.path)[.size] as? Int) ?? nil
                p.manifest.assets[i].sourceDeviceId = deviceId
                p.manifest.assets[i].photosLocalIdentifier = await PhotosSaver.save(dest)
                p.manifest.assets[i].transferState = "queued"
            }
            save(p)
        } catch { lastError = "Could not save b-roll: \(error.localizedDescription)" }
    }
}

enum PhotosSaver {
    /// Adds a copy to the Camera Roll (add-only permission). Returns the Photos local identifier.
    static func save(_ url: URL) async -> String? {
        let status = await PHPhotoLibrary.requestAuthorization(for: .addOnly)
        guard status == .authorized || status == .limited else { return nil }
        var id: String?
        do {
            try await PHPhotoLibrary.shared().performChanges {
                let req = PHAssetCreationRequest.forAsset()
                let opts = PHAssetResourceCreationOptions()
                opts.shouldMoveFile = false
                req.addResource(with: .video, fileURL: url, options: opts)
                id = req.placeholderForCreatedAsset?.localIdentifier
            }
        } catch { return nil }
        return id
    }
}
