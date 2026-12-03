import XCTest
@testable import StyleCutKit

final class ProductionStoreTests: XCTestCase {
    func testDynamicSizesAndAngleFirstOrder() throws {
        var p = try ProductionStore.create(name: "Promo")
        let songs = try (0..<3).map { try p.addSong("Song \($0)") }
        let angles = try (0..<2).map { try p.addAngle("Angle \($0)") }
        var order: [(String, String)] = []
        while let next = p.nextMissing() {
            order.append((next.song, next.angle))
            try p.addTake(song: next.song, angle: next.angle, assetFilename: "x.mov", sync: nil)
        }
        XCTAssertEqual(order.map(\.1), [angles[0].angleId, angles[0].angleId, angles[0].angleId,
                                        angles[1].angleId, angles[1].angleId, angles[1].angleId])
        XCTAssertEqual(order.prefix(3).map(\.0), songs.map(\.songId))
    }

    func testTakesNeverOverwriteAndPreferred() throws {
        var p = try ProductionStore.create(name: "P")
        let s = try p.addSong("S"), a = try p.addAngle("A")
        let t1 = try p.addTake(song: s.songId, angle: a.angleId, assetFilename: "1.mov", sync: nil)
        let t2 = try p.addTake(song: s.songId, angle: a.angleId, assetFilename: "2.mov", sync: nil)
        XCTAssertEqual([t1.takeNumber, t2.takeNumber], [1, 2])
        XCTAssertEqual(p.cellStatus(song: s.songId, angle: a.angleId), .multipleTakes)
        try p.setPreferred(t1.takeId)
        XCTAssertEqual(p.cellStatus(song: s.songId, angle: a.angleId), .preferredSelected)
        try p.setStatus(t2.takeId, "rejected")
        let t3 = try p.addTake(song: s.songId, angle: a.angleId, assetFilename: "3.mov", sync: nil)
        XCTAssertEqual(t3.takeNumber, 3)
    }

    func testRenameKeepsFolderAndRemoveNeedsConfirmation() throws {
        var p = try ProductionStore.create(name: "P")
        let s = try p.addSong("Café Night!"), a = try p.addAngle("Wide")
        XCTAssertEqual(s.folderName, "Cafe_Night")
        try p.renameSong(s.songId, to: "Totally new")
        XCTAssertEqual(p.manifest.songs[0].folderName, "Cafe_Night")
        _ = try p.addTake(song: s.songId, angle: a.angleId, assetFilename: "x.mov", sync: nil)
        XCTAssertThrowsError(try p.removeSong(s.songId))
        try p.removeSong(s.songId, confirmed: true)
        XCTAssertEqual(p.manifest.assets.count, 1, "media records are never deleted")
    }

    func testMoveSemantics() throws {
        var p = try ProductionStore.create(name: "P")
        let ids = try (0..<4).map { try p.addSong("S\($0)").songId }
        p.moveSongs(from: IndexSet(integer: 0), to: 3)
        XCTAssertEqual(p.manifest.songs.map(\.songId), [ids[1], ids[2], ids[0], ids[3]])
    }
}

final class MergeTests: XCTestCase {
    func testMacOwnedFieldsSurviveAndNothingIsDeleted() throws {
        var phone = try ProductionStore.create(name: "P")
        let s = try phone.addSong("S"), a = try phone.addAngle("A")
        let t = try phone.addTake(song: s.songId, angle: a.angleId, assetFilename: "t.mov", sync: SyncMetadata())
        var mac = try JSONValue.from(phone.manifest)
        // Mac/backend wrote these
        var assets = mac["assets"]!.arrayValue!
        assets[0]["relativePath"] = .string("Songs/S/A/t.mov")
        assets[0]["transferState"] = .string("verified")
        mac["assets"] = .array(assets)
        var takes = mac["takes"]!.arrayValue!
        var sync = takes[0]["sync"]!
        sync["appliedOffsetSec"] = .number(-2.0)
        sync["decision"] = .object(["confidence": .string("high")])
        takes[0]["sync"] = sync
        mac["takes"] = .array(takes)
        mac["detachedByBackend"] = .bool(true)   // unknown field at root survives
        // phone renames the song, marks the take preferred, and drops nothing
        try phone.renameSong(s.songId, to: "Renamed")
        try phone.setPreferred(t.takeId)
        let merged = ManifestMerge.merge(mac: mac, phone: try JSONValue.from(phone.manifest))
        let m = try merged.decode(ProductionManifest.self)
        XCTAssertEqual(m.songs[0].name, "Renamed")
        XCTAssertEqual(m.takes[0].status, "preferred")
        XCTAssertEqual(m.assets[0].relativePath, "Songs/S/A/t.mov")
        XCTAssertEqual(m.assets[0].transferState, "verified")
        XCTAssertEqual(m.takes[0].sync?.appliedOffsetSec, -2.0)
        XCTAssertNotNil(merged["takes"]?.arrayValue?[0]["sync"]?["decision"])
        XCTAssertEqual(merged["detachedByBackend"], .bool(true))
        // phone no longer has the angle -> moved to detached on the Mac, not lost
        var phone2 = phone
        phone2.manifest.angles = []
        phone2.manifest.takes = []
        let merged2 = ManifestMerge.merge(mac: merged, phone: try JSONValue.from(phone2.manifest))
        XCTAssertEqual(merged2["detached"]?.arrayValue?.count, 2)
        XCTAssertEqual(merged2["assets"]?.arrayValue?.count, 1)
    }
}

final class WireTests: XCTestCase {
    func testFramingAndChunkRoundTrip() throws {
        let payload = Data("hello".utf8)
        let f = WireFraming.frame(.offer, payload)
        let (t, len) = WireFraming.parseHeader(f)!
        XCTAssertEqual(t, .offer)
        XCTAssertEqual(len, 5)
        let id = UUID()
        let c = ChunkFrame(transferId: id, index: 70_000, bytes: Data([1, 2, 3]))
        let d = ChunkFrame.decode(c.encoded())!
        XCTAssertEqual(d.transferId, id)
        XCTAssertEqual(d.index, 70_000)
        XCTAssertEqual(d.bytes, Data([1, 2, 3]))
    }

    func testLedgerResume() {
        let offer = Offer(transferId: "t", assetId: "a", productionId: "p", sha256: String(repeating: "0", count: 64),
                          byteSize: 10_000_001, chunkSize: 4_000_000, originalFilename: "x.mov")
        var l = ChunkLedger(offer: offer)
        XCTAssertEqual(l.chunkCount, 3)
        XCTAssertEqual(l.expectedLength(of: 2), 2_000_001)
        XCTAssertFalse(l.accept(index: 2, length: 4_000_000), "wrong size rejected")
        XCTAssertTrue(l.accept(index: 0, length: 4_000_000))
        XCTAssertEqual(l.missing, [1, 2])
        XCTAssertTrue(l.accept(index: 1, length: 4_000_000))
        XCTAssertTrue(l.accept(index: 2, length: 2_000_001))
        XCTAssertTrue(l.isComplete)
    }

    func testPairingURLAndPSK() {
        let p = PairingPayload.generate(bridgeId: "bridge-1", hostName: "Studio Mac")
        let q = PairingPayload(url: p.url)
        XCTAssertEqual(q, p)
        XCTAssertEqual(p.psk.withUnsafeBytes { Data($0) }, q!.psk.withUnsafeBytes { Data($0) })
        XCTAssertNil(PairingPayload(url: URL(string: "stylecut://pair?v=1&bridge=x&secret=short")!))
    }

    func testHash() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try Data("abc".utf8).write(to: url)
        XCTAssertEqual(try FileHash.sha256(of: url), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    }
}

final class OrganizerTests: XCTestCase {
    func testDestinations() throws {
        var p = try ProductionStore.create(name: "P")
        let s = try p.addSong("Song One"), a = try p.addAngle("Close Up")
        let t = try p.addTake(song: s.songId, angle: a.angleId, assetFilename: "IMG_0001.MOV", sync: nil)
        let asset = p.manifest.assets.first { $0.assetId == t.assetId }!
        XCTAssertEqual(Organizer.destinationFolder(for: asset, in: p.manifest), "Songs/Song_One/Close_Up")
        XCTAssertTrue(Organizer.fileName(for: asset, in: p.manifest).hasPrefix("Song_One_Close_Up_T1_"))
        try p.markShared(takeId: t.takeId, category: "intro", songIds: [])
        let shared = p.manifest.assets.first { $0.assetId == t.assetId }!
        XCTAssertEqual(Organizer.destinationFolder(for: shared, in: p.manifest), "Shared/intro")
    }
}

final class UIAssistTests: XCTestCase {
    func testLetterboxedMonitorRect() {
        // 9:16 frame in a wide monitor view: pillarboxed, centred
        let r = ProgramMonitorGeometry.videoRect(in: UIRect(x: 100, y: 50, width: 800, height: 450), frameWidth: 1080, frameHeight: 1920)
        XCTAssertEqual(r.height, 450, accuracy: 1e-9)
        XCTAssertEqual(r.width, 253.125, accuracy: 1e-9)
        XCTAssertEqual(r.x, 100 + (800 - 253.125) / 2, accuracy: 1e-9)
    }

    func testSubjectPointThroughReframe() {
        // 16:9 source reframed into 9:16 (scale 177.78 %), media centre shifted left so the subject (x=0.7) is centred
        let s = 1080.0 / 1080.0 * 1920.0 / 1080.0 * 100   // cover scale
        let w = 1920.0 * s / 100
        let pos = UIPoint(x: 540 - (0.7 - 0.5) * w, y: 960)
        let view = UIRect(x: 0, y: 0, width: 1080, height: 1920)  // 1:1 monitor for easy maths
        let p = ProgramMonitorGeometry.subjectScreenPoint(subjectNorm: UIPoint(x: 0.7, y: 0.5), sourceWidth: 1920, sourceHeight: 1080,
                                                          scalePercent: s, positionPx: pos, frameWidth: 1080, frameHeight: 1920, monitorView: view)!
        XCTAssertEqual(p.x, 540, accuracy: 1e-6)
        XCTAssertEqual(p.y, 960, accuracy: 1e-6)
        // subject cropped out of frame -> nil, never a blind click
        XCTAssertNil(ProgramMonitorGeometry.subjectScreenPoint(subjectNorm: UIPoint(x: 0.05, y: 0.5), sourceWidth: 1920, sourceHeight: 1080,
                                                               scalePercent: s, positionPx: pos, frameWidth: 1080, frameHeight: 1920, monitorView: view))
    }

    func testRequestSafety() throws {
        var r = UIAssistRequest(requestId: "r", action: .objectMask, sequenceId: "a", referenceSequenceId: "a", slotId: "s",
                                atSec: 1, trackIndex: 0, subject: UIPoint(x: 0.5, y: 0.5), frameWidth: 1080, frameHeight: 1920)
        XCTAssertEqual(r.refusalReason(), "target is the reference sequence")
        r.sequenceId = "b"
        XCTAssertNil(r.refusalReason())
        let round = try JSONDecoder().decode(UIAssistRequest.self, from: JSONEncoder().encode(r))
        XCTAssertEqual(round, r)
        XCTAssertTrue(String(data: try JSONEncoder().encode(r), encoding: .utf8)!.contains("\"object_mask\""))
    }

    func testWordFit() throws {
        // OK (wide box) replaced by YES (wider): shrink to the reference width; a shorter word grows to it.
        let ref = UIRect(x: 0, y: 0, width: 137, height: 96)
        XCTAssertEqual(WordFit.scaleFactor(reference: ref, new: UIRect(x: 0, y: 0, width: 155, height: 96))!, 137.0 / 155, accuracy: 1e-9)
        XCTAssertEqual(WordFit.scaleFactor(reference: ref, new: UIRect(x: 0, y: 0, width: 60, height: 96))!, 1.0, accuracy: 1e-9)
        XCTAssertNil(WordFit.scaleFactor(reference: ref, new: UIRect(x: 0, y: 0, width: 0, height: 0)))
        // a 10x10 black bitmap with a bright 4x2 patch at (3,5)
        var px = [UInt8](repeating: 0, count: 10 * 10 * 4)
        for y in 5..<7 { for x in 3..<7 { px[(y * 10 + x) * 4] = 200 } }
        XCTAssertEqual(WordFit.brightBox(rgba: px, width: 10, height: 10), UIRect(x: 0.3, y: 0.5, width: 0.4, height: 0.2))
        XCTAssertNil(WordFit.brightBox(rgba: [UInt8](repeating: 0, count: 400), width: 10, height: 10))
        XCTAssertNil(WordFit.brightBox(rgba: [UInt8](repeating: 255, count: 400), width: 10, height: 10))
        // set_text requests: one line only, and round-trip with the new fields
        let r = UIAssistRequest(requestId: "r", action: .setText, sequenceId: "g", referenceSequenceId: "ref", slotId: "s",
                                atSec: 1, trackIndex: 1, frameWidth: 1080, frameHeight: 1920, text: "YES")
        XCTAssertNil(r.refusalReason())
        var bad = r; bad.text = "A\nB"
        XCTAssertNotNil(bad.refusalReason())
        XCTAssertEqual(try JSONDecoder().decode(UIAssistRequest.self, from: JSONEncoder().encode(r)), r)
        let res = UIAssistResult(requestId: "r", status: .done, detail: "", boxBefore: ref, boxAfter: ref, textSeen: true)
        XCTAssertEqual(try JSONDecoder().decode(UIAssistResult.self, from: JSONEncoder().encode(res)), res)
    }
}
