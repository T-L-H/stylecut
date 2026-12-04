import Foundation

/// Phone-side production editing. Mirrors backend/stylecut/production.py (the tested reference):
/// no hard-coded counts, UUID identities, folder names fixed at creation, take numbers never reused,
/// destructive operations require confirmation and never delete media records.
public struct ProductionStore: Sendable {
    public var manifest: ProductionManifest

    public enum StoreError: Error, Equatable {
        case emptyName, unknown(String), needsConfirmation(affected: [String]), notShared
    }

    public static func create(name: String, aspect: AspectRatio? = AspectRatio(width: 9, height: 16)) throws -> ProductionStore {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !n.isEmpty else { throw StoreError.emptyName }
        let now = ISO8601.now()
        return ProductionStore(manifest: ProductionManifest(
            schemaVersion: 1,
            production: Production(productionId: UUID().uuidString.lowercased(), name: n, createdAt: now, updatedAt: now,
                                   defaultAspectRatio: aspect, notes: "", folderName: Slug.make(n, fallback: "Production")),
            songs: [], angles: [], takes: [], assets: [], recordingSessions: []))
    }

    public init(manifest: ProductionManifest) { self.manifest = manifest }

    mutating func touch() { manifest.production.updatedAt = ISO8601.now() }

    // MARK: songs
    @discardableResult
    public mutating func addSong(_ name: String, originalFilename: String? = nil) throws -> Song {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !n.isEmpty else { throw StoreError.emptyName }
        let folder = Slug.unique(Slug.make(n, fallback: "Song"), taken: Set(manifest.songs.compactMap(\.folderName)))
        let s = Song(songId: UUID().uuidString.lowercased(), name: n, folderName: folder, originalFilename: originalFilename,
                     notes: "", referenceStatus: "none", replicationStatus: "none")
        manifest.songs.append(s)
        touch()
        return s
    }

    public mutating func renameSong(_ id: String, to name: String) throws {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !n.isEmpty else { throw StoreError.emptyName }
        guard let i = manifest.songs.firstIndex(where: { $0.songId == id }) else { throw StoreError.unknown(id) }
        manifest.songs[i].name = n   // folderName intentionally unchanged
        touch()
    }

    /// Sets the part of a song to record. Nil (or the whole song) clears it; values are kept inside the song and at
    /// least one second long.
    public mutating func setSongClip(_ id: String, start: Double?, end: Double?) throws {
        guard let i = manifest.songs.firstIndex(where: { $0.songId == id }) else { throw StoreError.unknown(id) }
        let dur = manifest.songs[i].durationSec ?? .infinity
        var s = max(0, start ?? 0)
        var e = min(dur, end ?? dur)
        if s >= dur { s = 0 }
        if e - s < 1 { e = min(dur, s + 1) }
        if e - s < 1 { s = max(0, e - 1) }
        manifest.songs[i].recordStartSec = s > 0.05 ? s : nil
        manifest.songs[i].recordEndSec = e < dur - 0.05 ? e : nil
        touch()
    }

    public mutating func moveSongs(from: IndexSet, to: Int) {
        manifest.songs.stylecutMove(fromOffsets: from, toOffset: to)
        touch()
    }

    /// Attach (or replace) a song's audio. The previous asset record is kept.
    @discardableResult
    public mutating func setSongAudio(_ songId: String, filename: String) throws -> MediaAsset {
        guard let i = manifest.songs.firstIndex(where: { $0.songId == songId }) else { throw StoreError.unknown(songId) }
        let a = addAsset(kind: "song_audio", filename: filename)
        manifest.songs[i].audioAssetId = a.assetId
        manifest.songs[i].originalFilename = filename
        manifest.songs[i].durationSec = nil
        manifest.songs[i].bpm = nil
        return a
    }

    public mutating func removeSong(_ id: String, confirmed: Bool = false) throws {
        let affected = manifest.takes.filter { $0.songId == id }.map(\.takeId)
        if !affected.isEmpty && !confirmed { throw StoreError.needsConfirmation(affected: affected) }
        manifest.songs.removeAll { $0.songId == id }
        manifest.takes.removeAll { $0.songId == id }       // media assets stay in `assets`
        for i in manifest.assets.indices { manifest.assets[i].sharedSongIds?.removeAll { $0 == id } }
        touch()
    }

    // MARK: angles
    @discardableResult
    public mutating func addAngle(_ name: String, description: String = "", instructions: String = "") throws -> CameraAngle {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !n.isEmpty else { throw StoreError.emptyName }
        let folder = Slug.unique(Slug.make(n, fallback: "Angle"), taken: Set(manifest.angles.compactMap(\.folderName)))
        let a = CameraAngle(angleId: UUID().uuidString.lowercased(), name: n, folderName: folder, description: description,
                            referenceImageAssetId: nil, filmingInstructions: instructions, cameraSettings: CameraSettings())
        manifest.angles.append(a)
        touch()
        return a
    }

    public mutating func renameAngle(_ id: String, to name: String) throws {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !n.isEmpty else { throw StoreError.emptyName }
        guard let i = manifest.angles.firstIndex(where: { $0.angleId == id }) else { throw StoreError.unknown(id) }
        manifest.angles[i].name = n
        touch()
    }

    public mutating func moveAngles(from: IndexSet, to: Int) {
        manifest.angles.stylecutMove(fromOffsets: from, toOffset: to)
        touch()
    }

    public mutating func removeAngle(_ id: String, confirmed: Bool = false) throws {
        let affected = manifest.takes.filter { $0.angleId == id }.map(\.takeId)
        if !affected.isEmpty && !confirmed { throw StoreError.needsConfirmation(affected: affected) }
        manifest.angles.removeAll { $0.angleId == id }
        manifest.takes.removeAll { $0.angleId == id }
        touch()
    }

    // MARK: assets & takes
    @discardableResult
    public mutating func addAsset(kind: String, filename: String, category: String? = nil, sharedSongIds: [String] = []) -> MediaAsset {
        let a = MediaAsset(assetId: UUID().uuidString.lowercased(), kind: kind,
                           category: category ?? (kind == "performance" ? "performance" : "other"),
                           originalFilename: filename, sharedSongIds: sharedSongIds, allowCrossSongReuse: false,
                           transferState: "on_device", premiereProjectItemIds: [], createdAt: ISO8601.now())
        manifest.assets.append(a)
        touch()
        return a
    }

    public func nextTakeNumber(song: String, angle: String) -> Int {
        (manifest.takes.filter { $0.songId == song && $0.angleId == angle }.map(\.takeNumber).max() ?? 0) + 1
    }

    @discardableResult
    public mutating func addTake(song: String, angle: String, assetFilename: String, sync: SyncMetadata?, takeId: String = UUID().uuidString.lowercased()) throws -> Take {
        guard manifest.songs.contains(where: { $0.songId == song }) else { throw StoreError.unknown(song) }
        guard manifest.angles.contains(where: { $0.angleId == angle }) else { throw StoreError.unknown(angle) }
        let asset = addAsset(kind: "performance", filename: assetFilename)
        let t = Take(takeId: takeId, songId: song, angleId: angle, takeNumber: nextTakeNumber(song: song, angle: angle),
                     recordedAt: ISO8601.now(), assetId: asset.assetId, status: "recorded", notes: "", sync: sync)
        manifest.takes.append(t)
        touch()
        return t
    }

    public mutating func setPreferred(_ takeId: String) throws {
        guard let t = manifest.takes.first(where: { $0.takeId == takeId }) else { throw StoreError.unknown(takeId) }
        for i in manifest.takes.indices where manifest.takes[i].songId == t.songId && manifest.takes[i].angleId == t.angleId && manifest.takes[i].status == "preferred" {
            manifest.takes[i].status = "recorded"
        }
        if let i = manifest.takes.firstIndex(where: { $0.takeId == takeId }) { manifest.takes[i].status = "preferred" }
        touch()
    }

    public mutating func setStatus(_ takeId: String, _ status: String) throws {
        guard let i = manifest.takes.firstIndex(where: { $0.takeId == takeId }) else { throw StoreError.unknown(takeId) }
        manifest.takes[i].status = status
        touch()
    }

    /// Reclassify a take's footage as shared (e.g. a cinematic intro) and assign it to songs.
    public mutating func markShared(takeId: String, category: String, songIds: [String]) throws {
        guard let t = manifest.takes.first(where: { $0.takeId == takeId }), let aid = t.assetId,
              let i = manifest.assets.firstIndex(where: { $0.assetId == aid }) else { throw StoreError.unknown(takeId) }
        manifest.assets[i].kind = "shared"
        manifest.assets[i].category = category
        var ids = [t.songId]
        for s in songIds where !ids.contains(s) { ids.append(s) }
        manifest.assets[i].sharedSongIds = ids
        touch()
    }

    // MARK: recording matrix (angle-first)
    public enum CellStatus: String, Sendable {
        case notStarted = "not_started", recording, recorded, multipleTakes = "multiple_takes",
             preferredSelected = "preferred_take_selected", needsReview = "needs_review",
             imported, ready = "ready_for_editing"
    }

    public func cellStatus(song: String, angle: String) -> CellStatus {
        let takes = manifest.takes.filter { $0.songId == song && $0.angleId == angle && !$0.isCalibration }
        let live = takes.filter { $0.status != "rejected" }
        if takes.contains(where: { $0.status == "recording" }) { return .recording }
        if live.isEmpty { return .notStarted }
        if live.contains(where: { $0.status == "needs_review" }) { return .needsReview }
        let preferred = live.contains { $0.status == "preferred" }
        let imported = live.allSatisfy { t in
            manifest.assets.first(where: { $0.assetId == t.assetId }).map { ["verified", "imported_manually"].contains($0.transferState ?? "") } ?? false
        }
        if imported && (preferred || live.count == 1) { return .ready }
        if imported { return .imported }
        if preferred { return .preferredSelected }
        return live.count > 1 ? .multipleTakes : .recorded
    }

    /// Next song/angle with no takes, finishing every song for one angle before moving on.
    public func nextMissing(angle: String? = nil) -> (song: String, angle: String)? {
        let angles = angle.map { a in manifest.angles.filter { $0.angleId == a } } ?? manifest.angles
        for a in angles {
            for s in manifest.songs where cellStatus(song: s.songId, angle: a.angleId) == .notStarted {
                return (s.songId, a.angleId)
            }
        }
        return nil
    }

    /// Angle-first shoot progress (record every song from one camera setup before moving the camera).
    public struct ShootProgress: Equatable, Sendable {
        public var cellsTotal: Int, cellsRecorded: Int
        public var angleIndex: Int, angleCount: Int          // 1-based index of the current angle; 0 = none
        public var angleSongsDone: Int, angleSongsTotal: Int
        public var angleComplete: Bool { angleSongsTotal > 0 && angleSongsDone == angleSongsTotal }
        public static let empty = ShootProgress(cellsTotal: 0, cellsRecorded: 0, angleIndex: 0, angleCount: 0, angleSongsDone: 0, angleSongsTotal: 0)
    }

    public func progress(angle: String?) -> ShootProgress {
        let songs = manifest.songs, angles = manifest.angles
        let recorded = angles.reduce(0) { n, a in n + songs.filter { cellStatus(song: $0.songId, angle: a.angleId) != .notStarted }.count }
        let idx = angle.flatMap { a in angles.firstIndex { $0.angleId == a } }
        let done = idx.map { i in songs.filter { cellStatus(song: $0.songId, angle: angles[i].angleId) != .notStarted }.count } ?? 0
        return ShootProgress(cellsTotal: songs.count * angles.count, cellsRecorded: recorded,
                             angleIndex: idx.map { $0 + 1 } ?? 0, angleCount: angles.count,
                             angleSongsDone: done, angleSongsTotal: idx == nil ? 0 : songs.count)
    }

    public enum NextStep: Equatable, Sendable {
        case record(song: String, angle: String)        // same camera setup
        case moveCamera(toAngle: String, song: String)  // this setup is finished; the user moves the camera and confirms
        case done
    }

    /// What to record after a take at `currentAngle`: the next missing song from the same setup, else the next setup
    /// (in angle order after the current one, then earlier ones) — never switching setups without the user.
    public func nextStep(currentAngle: String?) -> NextStep {
        if let a = currentAngle, let m = nextMissing(angle: a) { return .record(song: m.song, angle: m.angle) }
        let angles = manifest.angles
        let start = currentAngle.flatMap { a in angles.firstIndex { $0.angleId == a } } ?? -1
        let order = Array(angles.indices.filter { $0 > start }) + Array(angles.indices.filter { $0 <= start })
        for i in order where angles[i].angleId != currentAngle {
            if let m = nextMissing(angle: angles[i].angleId) { return currentAngle == nil ? .record(song: m.song, angle: m.angle) : .moveCamera(toAngle: m.angle, song: m.song) }
        }
        return .done
    }
}

public enum Slug {
    public static func make(_ name: String, fallback: String) -> String {
        let folded = name.folding(options: .diacriticInsensitive, locale: Locale(identifier: "en_US_POSIX"))
        var out = ""
        var lastUnderscore = false
        for scalar in folded.unicodeScalars {
            if scalar.isASCII && CharacterSet.alphanumerics.contains(scalar) {
                out.unicodeScalars.append(scalar)
                lastUnderscore = false
            } else if !lastUnderscore {
                out += "_"
                lastUnderscore = true
            }
        }
        let trimmed = out.trimmingCharacters(in: CharacterSet(charactersIn: "_"))
        return trimmed.isEmpty ? fallback : String(trimmed.prefix(60))
    }

    public static func unique(_ base: String, taken: Set<String>) -> String {
        if !taken.contains(base) { return base }
        var i = 2
        while taken.contains("\(base)_\(i)") { i += 1 }
        return "\(base)_\(i)"
    }
}

extension Array {
    /// Same semantics as SwiftUI's move(fromOffsets:toOffset:), without importing SwiftUI.
    mutating func stylecutMove(fromOffsets source: IndexSet, toOffset destination: Int) {
        let moving = source.map { self[$0] }
        let before = source.filter { $0 < destination }.count
        for i in source.sorted(by: >) { remove(at: i) }
        insert(contentsOf: moving, at: destination - before)
    }
}
