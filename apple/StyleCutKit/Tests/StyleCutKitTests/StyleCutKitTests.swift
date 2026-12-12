import XCTest
import CryptoKit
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

    func testGuidedShootEightByFour() throws {
        var p = try ProductionStore.create(name: "Campaign")
        let songs = try (1...8).map { try p.addSong("Song \($0)") }
        let angles = try ["Front Wide", "Side Close-up", "Low Angle", "Creative"].map { try p.addAngle($0) }
        XCTAssertEqual(p.progress(angle: nil).cellsTotal, 32)
        var angle: String? = nil, moves: [String] = [], recorded = 0
        loop: while true {
            switch p.nextStep(currentAngle: angle) {
            case .record(let s, let a):
                XCTAssertTrue(angle == nil || a == angle, "never switches setups without the user")
                angle = a
                try p.addTake(song: s, angle: a, assetFilename: "t.mov", sync: nil); recorded += 1
            case .moveCamera(let to, _):
                XCTAssertTrue(p.progress(angle: angle).angleComplete)
                moves.append(to); angle = to          // the user confirms "Camera is ready"
            case .done: break loop
            }
        }
        XCTAssertEqual(recorded, 32)
        XCTAssertEqual(moves, angles.dropFirst().map(\.angleId))
        let pr = p.progress(angle: angles[3].angleId)
        XCTAssertEqual(pr.cellsRecorded, 32); XCTAssertEqual(pr.angleIndex, 4); XCTAssertEqual(pr.angleSongsDone, 8)
        // a skipped cell on an earlier setup is offered last, after the later setups
        var q = try ProductionStore.create(name: "Gap")
        let s2 = try (1...2).map { try q.addSong("S\($0)") }
        let a2 = try (1...2).map { try q.addAngle("A\($0)") }
        try q.addTake(song: s2[0].songId, angle: a2[0].angleId, assetFilename: "t.mov", sync: nil)
        XCTAssertEqual(q.nextStep(currentAngle: a2[0].angleId), .record(song: s2[1].songId, angle: a2[0].angleId))
        try q.addTake(song: s2[0].songId, angle: a2[1].angleId, assetFilename: "t.mov", sync: nil)
        try q.addTake(song: s2[1].songId, angle: a2[1].angleId, assetFilename: "t.mov", sync: nil)
        XCTAssertEqual(q.nextStep(currentAngle: a2[1].angleId), .moveCamera(toAngle: a2[0].angleId, song: s2[1].songId))
        _ = songs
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

    // Labels as text recognition read them in the live capture run (2026-12-02, screen points): the old rule named the
    // Program tab click "Markers" and a Timeline click "History".
    func testPanelLocator() {
        let seqs = ["Nest Live Test - Nested Sequence 05", "Nest Live Test"]
        XCTAssertEqual(PanelLocator.panelName(forLabel: "Program: N t Live Test", sequenceNames: seqs), "Program")
        XCTAssertEqual(PanelLocator.panelName(forLabel: "Nest Live Test - Nested Sequence 05", sequenceNames: seqs), "Timeline")
        XCTAssertEqual(PanelLocator.panelName(forLabel: "N st Live Test - Nest", sequenceNames: seqs), "Timeline")
        XCTAssertNil(PanelLocator.panelName(forLabel: "HEY", sequenceNames: seqs))
        XCTAssertNil(PanelLocator.panelName(forLabel: "Something else entirely", sequenceNames: seqs))
        let labels: [(String, CGRect)] = [
            ("Markers", CGRect(x: 40, y: 82, width: 50, height: 12)),
            ("Program", CGRect(x: 340, y: 82, width: 150, height: 12)),
            ("History", CGRect(x: 180, y: 503, width: 45, height: 12)),
            ("Graphics Templates", CGRect(x: 58, y: 503, width: 110, height: 12)),
            ("Timeline", CGRect(x: 400, y: 503, width: 210, height: 12)),
        ]
        XCTAssertEqual(PanelLocator.panel(at: CGPoint(x: 435, y: 89), labels: labels), "Program")   // on the tab itself
        XCTAssertEqual(PanelLocator.panel(at: CGPoint(x: 785, y: 686), labels: labels), "Timeline")
        XCTAssertEqual(PanelLocator.panel(at: CGPoint(x: 120, y: 650), labels: labels), "Graphics Templates")
        XCTAssertNil(PanelLocator.panel(at: CGPoint(x: 20, y: 40), labels: labels))
        // second live run: the Source and Effect Controls tabs read as one line; the click was on Effect Controls
        let row = PanelLocator.labels(text: "Source: (no clips) Effect Controls", rect: CGRect(x: 30, y: 75, width: 210, height: 12),
                                      sequenceNames: seqs)
        XCTAssertEqual(row.map(\.0), ["Source", "Effect Controls"])
        XCTAssertEqual(PanelLocator.panel(at: CGPoint(x: 196, y: 81), labels: row), "Effect Controls")
        XCTAssertEqual(PanelLocator.labels(text: "Nest Live Test - Nested Sequence 05", rect: .zero, sequenceNames: seqs).map(\.0), ["Timeline"])
        XCTAssertEqual(PanelLocator.labels(text: "Context menu", rect: .zero, sequenceNames: seqs).count, 0)
        // third live run: what text recognition really read along that row (the hovered tab split in two)
        let read: [(String, CGRect)] = [("t: short", CGRect(x: 0, y: 75, width: 30, height: 12)),
                                        ("Source: (no clips)", CGRect(x: 47, y: 75, width: 95, height: 12)),
                                        ("Effect", CGRect(x: 163, y: 75, width: 30, height: 12)),
                                        ("ntrols", CGRect(x: 204, y: 75, width: 30, height: 12)),
                                        ("Program: Nest Live Test", CGRect(x: 340, y: 75, width: 120, height: 12))]
        let joined = PanelLocator.joinRows(read)
        XCTAssertTrue(joined.contains { $0.0 == "Effect ntrols" })
        let tabs = joined.flatMap { PanelLocator.labels(text: $0.0, rect: $0.1, sequenceNames: seqs) }
        XCTAssertEqual(tabs.map(\.0), ["Source", "Effect Controls", "Program"])
        XCTAssertEqual(PanelLocator.panel(at: CGPoint(x: 196, y: 81), labels: tabs), "Effect Controls")
        XCTAssertEqual(PanelLocator.panel(at: CGPoint(x: 100, y: 81), labels: tabs), "Source")
        XCTAssertEqual(PanelLocator.labels(text: "Effects", rect: .zero, sequenceNames: []).map(\.0), ["Effects"])
        XCTAssertEqual(PanelLocator.labels(text: "Effect", rect: .zero, sequenceNames: []).count, 0)
    }

    func testMaskTracking() throws {
        XCTAssertEqual(MaskTracking.buttonIndex("both"), 2)
        XCTAssertEqual(MaskTracking.buttonIndex("Forward"), 3)
        XCTAssertNil(MaskTracking.buttonIndex("sideways"))
        // A Tracker row at 2 px/pt: ◀| is a bar + gap + triangle, then ◀, ◀▶, ▶, |▶, 🔧 about 20 pt apart.
        var ink = [Bool](repeating: false, count: 360)
        for r in [10...12, 15...26, 54...66, 92...112, 138...150, 176...179, 182...193, 218...236] { for i in r { ink[i] = true } }
        ink[300] = true   // a speck
        let spans = MaskTracking.iconSpans(ink: ink, mergeGap: 6, minWidth: 3)
        XCTAssertEqual(spans.count, 6)
        let c = try XCTUnwrap(MaskTracking.buttonCenters(spans, minStep: 24, maxStep: 64))
        XCTAssertEqual(c[2], 102)   // ◀▶
        XCTAssertNil(MaskTracking.buttonCenters(Array(spans.prefix(4)), minStep: 24, maxStep: 64))
        XCTAssertEqual(MaskTracking.masksFolder(projectPath: "/a/b/short2_1 (copy)_1.prproj"), "/a/b/short2_1 (copy)_1 Masks")
        XCTAssertTrue(MaskTracking.isTrackingData(bytes: 4_323_916, seedBytes: 72_180))
        XCTAssertFalse(MaskTracking.isTrackingData(bytes: 101_452, seedBytes: 72_180))
        // An outline drawn as a white rectangle border on a dark frame.
        let w = 100, h = 200
        var px = [UInt8](repeating: 20, count: w * h * 4)
        for y in 50...150 { for x in 30...60 where y == 50 || y == 150 || x == 30 || x == 60 { for k in 0..<3 { px[(y * w + x) * 4 + k] = 250 } } }
        let box = try XCTUnwrap(MaskTracking.outlineBox(rgba: px, width: w, height: h))
        XCTAssertEqual(box.x, 0.3, accuracy: 0.02); XCTAssertEqual(box.maxY, 0.75, accuracy: 0.02)
        XCTAssertEqual(MaskTracking.onPersonShare(outline: box, person: UIRect(x: 0.25, y: 0.2, width: 0.4, height: 0.7)), 1, accuracy: 0.01)
        XCTAssertEqual(MaskTracking.onPersonShare(outline: box, person: UIRect(x: 0.7, y: 0, width: 0.3, height: 1)), 0)
        XCTAssertEqual(UIAssistRequest(requestId: "r", action: .objectMask, sequenceId: "a", referenceSequenceId: "b", slotId: "s",
                                       atSec: 0, trackIndex: 0, frameWidth: 1080, frameHeight: 1920).refusalReason(), nil)
        var bad = UIAssistRequest(requestId: "r", action: .objectMask, sequenceId: "a", referenceSequenceId: "b", slotId: "s",
                                  atSec: 0, trackIndex: 0, frameWidth: 1080, frameHeight: 1920)
        bad.tracking = "up"
        XCTAssertEqual(bad.refusalReason(), "unknown tracking direction")
    }

    func testReviewDecisionsItem() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("rd-\(UUID().uuidString)")
        let store = ReviewStore(root: root)
        try store.prepare()
        // as the panel writes it (plain JSON)
        try Data(#"{"itemId":"r1","kind":"review_decisions","title":"What I learned","createdAt":"2026-12-03T05:00:00Z","entries":[{"id":"c","kind":"Cut","title":"Close starts at 10.00s","video":"dec-m100.mp4","targetVideo":"dec-t116.mp4","targetLabel":"Song Two","hint":"Earlier you said it is your style (2 of 2)."},{"id":"w","kind":"Cut","title":"Wide","approved":true}]}"#.utf8)
            .write(to: store.items.appendingPathComponent("r1.json"))
        let it = try XCTUnwrap(store.item("r1"))
        XCTAssertEqual(it.kind, .reviewDecisions)
        XCTAssertEqual(it.mediaNames, ["dec-m100.mp4", "dec-t116.mp4"])
        XCTAssertEqual(it.entries?.first?.hint, "Earlier you said it is your style (2 of 2).")   // kept for the phone
        try Data([1]).write(to: store.media.appendingPathComponent("dec-t116.mp4"))
        XCTAssertNotNil(store.mediaFile(itemId: "r1", name: "dec-t116.mp4"))
        let now = "2026-12-03T06:00:00Z"
        XCTAssertEqual(try store.record(ReviewAnswer(itemId: "r1", choice: "save", answeredAt: now)).reason, "mark at least one decision")
        XCTAssertFalse(try store.record(ReviewAnswer(itemId: "r1", choice: "save", answeredAt: now, verdicts: ["zz": true])).ok)
        XCTAssertTrue(try store.record(ReviewAnswer(itemId: "r1", choice: "save", answeredAt: now, verdicts: ["c": true, "w": false])).ok)
    }

    func testFootageReviewItem() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("fr-\(UUID().uuidString)")
        let store = ReviewStore(root: root)
        try store.prepare()
        // as the panel writes it (backend job review_footage → entries)
        try Data(#"{"itemId":"f1","kind":"footage_review","title":"Footage check","createdAt":"2026-12-04T05:00:00Z","entries":[{"id":"t1:soft_focus:3.2","kind":"Focus · Technical","title":"Soft focus 0:03.2–0:06.0","context":"Wide · Song 1 · take 1 · 0:03.2–0:06.0","video":"fr-t1-soft_focus-3.2.mp4"},{"id":"s1:same_shot_size","kind":"Shot variety · Suggestion","title":"Every angle is a medium shot","hint":"You marked framing findings like this “not an issue” 3 times."}]}"#.utf8)
            .write(to: store.items.appendingPathComponent("f1.json"))
        let it = try XCTUnwrap(store.item("f1"))
        XCTAssertEqual(it.kind, .footageReview)
        XCTAssertEqual(it.choices, ["save", "skip"])
        XCTAssertEqual(it.mediaNames, ["fr-t1-soft_focus-3.2.mp4"])
        let now = "2026-12-04T06:00:00Z"
        XCTAssertEqual(try store.record(ReviewAnswer(itemId: "f1", choice: "save", answeredAt: now)).reason, "mark at least one finding")
        XCTAssertEqual(try store.record(ReviewAnswer(itemId: "f1", choice: "save", answeredAt: now, verdicts: ["zz": true])).reason,
                       "answer for a finding that is not in this question")
        XCTAssertTrue(try store.record(ReviewAnswer(itemId: "f1", choice: "save", answeredAt: now,
                                                    verdicts: ["t1:soft_focus:3.2": true, "s1:same_shot_size": false])).ok)
    }

    func testCompareItem() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("cmp-\(UUID().uuidString)")
        let store = ReviewStore(root: root)
        try store.prepare()
        try Data(#"{"itemId":"m1","kind":"compare","title":"Strict or Adaptive?","createdAt":"2026-12-03T05:00:00Z","entries":[{"id":"adaptive","kind":"Adaptive","title":"Follows this song","video":"mode-a.mp4"},{"id":"strict","kind":"Strict","title":"Same cut times","video":"mode-s.mp4"}]}"#.utf8)
            .write(to: store.items.appendingPathComponent("m1.json"))
        let it = try XCTUnwrap(store.item("m1"))
        XCTAssertEqual(it.kind, .compare)
        XCTAssertEqual(it.choices, ["option:adaptive", "option:strict", "skip"])
        XCTAssertEqual(it.mediaNames, ["mode-a.mp4", "mode-s.mp4"])
        let now = "2026-12-03T06:00:00Z"
        XCTAssertFalse(try store.record(ReviewAnswer(itemId: "m1", choice: "option:fast", answeredAt: now)).ok)
        XCTAssertTrue(try store.record(ReviewAnswer(itemId: "m1", choice: "option:strict", answeredAt: now)).ok)
    }

    func testCompareWithYourMaster() throws {
        // "What you did" is shown next to the readings, but it is not one of the answers
        let it = try JSONDecoder().decode(ReviewItem.self, from: Data(#"{"itemId":"q1","kind":"compare","title":"Drums or beat?","createdAt":"2026-12-09T05:00:00Z","entries":[{"id":"master","kind":"What you did","title":"Your master","video":"m.mp4"},{"id":"hit","kind":"To the drums","title":"x","video":"h.mp4"},{"id":"beat","kind":"To the beat","title":"y","video":"b.mp4"}]}"#.utf8))
        XCTAssertEqual(it.choices, ["option:hit", "option:beat", "skip"])
        XCTAssertEqual(it.mediaNames, ["m.mp4", "h.mp4", "b.mp4"])
    }

    func testWatchProgress() throws {
        let json = #"{"itemId":"watch-r1","kind":"watch_progress","title":"movinoug so far","createdAt":"2026-12-12T00:00:00Z","state":"open","video":"watch-r1.mp4"}"#
        let it = try JSONDecoder().decode(ReviewItem.self, from: Data(json.utf8))
        XCTAssertEqual(it.choices, ["resume", "fix"])
        let at = "2026-12-12T00:00:01Z"
        XCTAssertNil(ReviewAnswer(itemId: "watch-r1", choice: "resume", answeredAt: at).refusalReason(for: it))
        XCTAssertEqual(ReviewAnswer(itemId: "watch-r1", choice: "fix", answeredAt: at).refusalReason(for: it), "say what's wrong")
        XCTAssertEqual(WatchTimelineRequest(requestId: "r1", at: at).itemId, it.itemId)
        let info = LiveFrameInfo(at: at, width: 1, height: 1, premiere: true, status: "Paused", running: true, areas: [:],
                                 sequences: [LiveSequence(sequenceId: "s", name: "movinoug - StyleCut")], paused: true,
                                 reply: LiveReply(at: at, note: "n", reply: "Retyping COUCH."))
        let (back, jpg) = try XCTUnwrap(LiveFrame.decode(LiveFrame.encode(info, Data([1, 2]))))
        XCTAssertEqual(back, info); XCTAssertEqual(jpg, Data([1, 2]))
    }

    func testLikeThis() throws {
        let json = #"{"itemId":"like-1","kind":"like_this","title":"Like this?","createdAt":"2026-12-12T00:00:00Z","state":"open","entries":[{"id":"master","kind":"Your edit","title":"t","video":"like-master.mp4"},{"id":"yours","kind":"Like this?","title":"t","video":"like-2.mp4"}]}"#
        let it = try JSONDecoder().decode(ReviewItem.self, from: Data(json.utf8))
        XCTAssertEqual(it.kind, .likeThis)
        XCTAssertEqual(it.choices, ["approve", "fix", "skip"])
        XCTAssertEqual(it.mediaNames, ["like-master.mp4", "like-2.mp4"])
        let at = "2026-12-12T00:00:01Z"
        XCTAssertNil(ReviewAnswer(itemId: "like-1", choice: "approve", answeredAt: at).refusalReason(for: it))
        XCTAssertEqual(ReviewAnswer(itemId: "like-1", choice: "fix", note: " ", answeredAt: at).refusalReason(for: it), "say what to fix")
        XCTAssertNil(ReviewAnswer(itemId: "like-1", choice: "fix", note: "impact one beat later", answeredAt: at).refusalReason(for: it))
    }

    func testPlaceOnSong() throws {
        // "Where do you want it?": the song clip is one of the item's media; taps snap to the beat (+ the master's offset)
        let it = try JSONDecoder().decode(ReviewItem.self, from: Data(#"{"itemId":"place-1","kind":"place_on_song","title":"Where do you want the impact?","createdAt":"2026-12-11T05:00:00Z","timeline":{"audio":"place-a.mp4","fromSec":16,"toSec":29,"beats":[18.0,18.4,18.8],"mode":"points","marks":[{"t":18.393}],"snapOffsetSec":-0.007}}"#.utf8))
        XCTAssertEqual(it.choices, ["save", "skip"])
        XCTAssertEqual(it.mediaNames, ["place-a.mp4"])
        let tl = try XCTUnwrap(it.timeline)
        XCTAssertEqual(tl.snapped(18.75), 18.793, accuracy: 1e-9)
        XCTAssertEqual(tl.snapped(25.0), 25.0)              // no beat near: kept as tapped
        let now = "2026-12-11T06:00:00Z"
        XCTAssertNotNil(ReviewAnswer(itemId: "place-1", choice: "save", answeredAt: now).refusalReason(for: it))
        XCTAssertNotNil(ReviewAnswer(itemId: "place-1", choice: "save", answeredAt: now, times: [40]).refusalReason(for: it))
        XCTAssertNil(ReviewAnswer(itemId: "place-1", choice: "save", answeredAt: now, times: [18.793, 20.0]).refusalReason(for: it))
        XCTAssertNil(ReviewAnswer(itemId: "place-1", choice: "save", answeredAt: now, times: []).refusalReason(for: it))   // none at all
        var words = it; words.timeline?.mode = "words"
        XCTAssertNotNil(ReviewAnswer(itemId: "place-1", choice: "save", answeredAt: now, times: [18]).refusalReason(for: words))
        XCTAssertNil(ReviewAnswer(itemId: "place-1", choice: "save", answeredAt: now,
                                  words: [PickedWord(start: 18.0, text: "YEAH", on: true)]).refusalReason(for: words))
    }

    func testFixLyricLine() throws {
        // "Is this what you sing?": the heard words come pre-filled; a fix needs the typed words
        let it = try JSONDecoder().decode(ReviewItem.self, from: Data(#"{"itemId":"lyric-1","kind":"fix_text","title":"Is this what you sing?","createdAt":"2026-12-09T05:00:00Z","video":"l.mp4","options":["get me any courage"]}"#.utf8))
        XCTAssertEqual(it.choices, ["approve", "fix", "skip"])
        let now = "2026-12-09T05:01:00Z"
        XCTAssertNotNil(ReviewAnswer(itemId: "lyric-1", choice: "fix", note: "  ", answeredAt: now).refusalReason(for: it))
        XCTAssertNil(ReviewAnswer(itemId: "lyric-1", choice: "fix", note: "get me in the cards", answeredAt: now).refusalReason(for: it))
        XCTAssertNil(ReviewAnswer(itemId: "lyric-1", choice: "approve", answeredAt: now).refusalReason(for: it))
    }

    func testReviewStore() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("rv-\(UUID().uuidString)")
        let store = ReviewStore(root: root)
        try store.prepare()
        func put(_ it: ReviewItem) throws { try JSONEncoder().encode(it).write(to: store.items.appendingPathComponent(it.itemId + ".json")) }
        // the panel writes plain JSON (missing optional fields)
        try Data(#"{"itemId":"a1","kind":"tap_subject","title":"Tap the performer","createdAt":"2026-12-03T01:00:00Z","image":"a1.jpg"}"#.utf8)
            .write(to: store.items.appendingPathComponent("a1.json"))
        try put(ReviewItem(itemId: "b2", kind: .choose, title: "Which take?", createdAt: "2026-12-03T02:00:00Z", options: ["Wide", "Close"]))
        try put(ReviewItem(itemId: "c3", kind: .confirm, title: "Old", createdAt: "2026-12-03T00:00:00Z", state: "withdrawn"))
        try Data("{not json".utf8).write(to: store.items.appendingPathComponent("d4.json"))
        XCTAssertEqual(store.openItems().map(\.itemId), ["b2", "a1"])
        let now = "2026-12-03T03:00:00Z"
        XCTAssertFalse(try store.record(ReviewAnswer(itemId: "a1", choice: "point", answeredAt: now)).ok)   // no point
        XCTAssertFalse(try store.record(ReviewAnswer(itemId: "a1", choice: "point", point: UIPoint(x: 1.2, y: 0.5), answeredAt: now)).ok)
        XCTAssertFalse(try store.record(ReviewAnswer(itemId: "b2", choice: "option:Medium", answeredAt: now)).ok)
        XCTAssertFalse(try store.record(ReviewAnswer(itemId: "c3", choice: "approve", answeredAt: now)).ok)   // withdrawn
        XCTAssertFalse(try store.record(ReviewAnswer(itemId: "zz", choice: "skip", answeredAt: now)).ok)
        XCTAssertTrue(try store.record(ReviewAnswer(itemId: "a1", choice: "point", point: UIPoint(x: 0.8, y: 0.6), answeredAt: now)).ok)
        XCTAssertEqual(try store.record(ReviewAnswer(itemId: "a1", choice: "skip", answeredAt: now)).reason, "already answered")
        XCTAssertTrue(try store.record(ReviewAnswer(itemId: "b2", choice: "option:Close", answeredAt: now)).ok)
        XCTAssertEqual(store.openItems().map(\.itemId), [])
        // media only by the names an item gives, never a path
        try Data([1, 2, 3]).write(to: store.media.appendingPathComponent("a1.jpg"))
        XCTAssertNotNil(store.mediaFile(itemId: "a1", name: "a1.jpg"))
        XCTAssertNil(store.mediaFile(itemId: "a1", name: "../items/a1.json"))
        XCTAssertNil(store.mediaFile(itemId: "a1", name: "other.jpg"))
        XCTAssertNil(store.item("../x"))
        let frame = ReviewMediaFrame.encode(ReviewMediaRequest(itemId: "a1", name: "a1.jpg"), Data([9, 8, 7]))
        let back = try XCTUnwrap(ReviewMediaFrame.decode(frame))
        XCTAssertEqual(back.0.name, "a1.jpg"); XCTAssertEqual(back.1, Data([9, 8, 7]))
        XCTAssertEqual(WireType.reviewAnswerAck.rawValue, 16)
    }

    func testReplaySafety() throws {
        func req(_ steps: [ReplayStep]) -> UIAssistRequest {
            UIAssistRequest(requestId: "r", action: .replay, sequenceId: "gen", referenceSequenceId: "ref", slotId: "s", atSec: 1,
                            trackIndex: 0, frameWidth: 1080, frameHeight: 1920, steps: steps)
        }
        XCTAssertNil(req([ReplayStep(do: "menu", path: ["Clip", "Enable"]), ReplayStep(do: "key", keys: "cmd+z"),
                          ReplayStep(do: "click", text: "Opacity", panel: "Effect Controls"),
                          ReplayStep(do: "click", panel: "Program", monitorNorm: [0.4, 0.3])]).refusalReason())
        XCTAssertNotNil(req([]).refusalReason())
        XCTAssertNotNil(req([ReplayStep(do: "key", keys: "escape")]).refusalReason())
        XCTAssertNotNil(req([ReplayStep(do: "menu", path: ["File", "Close Project"])]).refusalReason())
        XCTAssertNotNil(req([ReplayStep(do: "menu", path: ["File", "Export", "Media..."])]).refusalReason())
        XCTAssertNotNil(req([ReplayStep(do: "click", panel: "Timeline")]).refusalReason())
        XCTAssertNotNil(req([ReplayStep(do: "type", text: "a\nb")]).refusalReason())
        var bad = ReplayStep(do: "click", text: "x", panel: "Timeline"); bad.replayable = false
        XCTAssertNotNil(req([bad]).refusalReason())
        var r = req([ReplayStep(do: "menu", path: ["Clip", "Enable"])]); r.referenceSequenceId = "gen"
        XCTAssertEqual(r.refusalReason(), "target is the reference sequence")
        // the backend's JSON decodes (null `at` entries, extra fields ignored)
        let json = #"{"do":"click","panel":"Program","clicks":1,"mods":[],"at":[520,null],"monitorNorm":[0.4,0.3]}"#
        XCTAssertEqual(try JSONDecoder().decode(ReplayStep.self, from: Data(json.utf8)).monitorNorm, [0.4, 0.3])
    }

    func testSongClipStaysInsideTheSong() throws {
        var p = try ProductionStore.create(name: "Clip")
        let song = try p.addSong("One")
        p.manifest.songs[0].durationSec = 120
        try p.setSongClip(song.songId, start: 45, end: 90)
        XCTAssertEqual(p.manifest.songs[0].recordStartSec, 45)
        XCTAssertEqual(p.manifest.songs[0].recordEndSec, 90)
        try p.setSongClip(song.songId, start: 100, end: 100.2)   // too short: at least a second
        XCTAssertEqual(p.manifest.songs[0].recordStartSec, 100)
        XCTAssertEqual(p.manifest.songs[0].recordEndSec, 101)
        try p.setSongClip(song.songId, start: 0, end: 120)       // whole song = no clip
        XCTAssertNil(p.manifest.songs[0].recordStartSec)
        XCTAssertNil(p.manifest.songs[0].recordEndSec)
        // older manifests without the fields still decode
        let data = try JSONEncoder.stylecut.encode(p.manifest)
        XCTAssertFalse(String(decoding: data, as: UTF8.self).contains("recordStartSec\":0"))
        XCTAssertNoThrow(try JSONDecoder().decode(ProductionManifest.self, from: data))
    }
}

final class MonitorFindTests: XCTestCase {
    func testFindsAPortraitPictureInAWidePanelEvenWithDarkEdges() {
        let w = 400, h = 300
        var px = [UInt8](repeating: 0, count: w * h * 4)
        func set(_ x: Int, _ y: Int, _ c: (UInt8, UInt8, UInt8)) { let i = (y * w + x) * 4; px[i] = c.0; px[i + 1] = c.1; px[i + 2] = c.2; px[i + 3] = 255 }
        for y in 0..<h { for x in 0..<w { set(x, y, (30, 30, 30)) } }
        // picture 9:16 at x 158..242 (84 wide), y 50..199 (150 high); its left 10 px are as dark as the panel
        for y in 50..<200 { for x in 158..<242 { set(x, y, x < 168 ? (30, 30, 30) : (20, 40, UInt8(100 + (x + y) % 50))) } }
        let b = MonitorFind.picture(rgba: px, width: w, height: h, left: 0, top: 10, right: 399, bottom: 260, aspect: 9.0 / 16.0)
        XCTAssertNotNil(b)
        XCTAssertEqual(b!.h, 150, accuracy: 2)
        XCTAssertEqual(b!.w, 150 * 9.0 / 16.0, accuracy: 2)
        XCTAssertEqual(b!.y, 50, accuracy: 2)
    }

    func testNothingDrawnIsNil() {
        let px = [UInt8](repeating: 30, count: 100 * 100 * 4)
        XCTAssertNil(MonitorFind.picture(rgba: px, width: 100, height: 100, left: 0, top: 0, right: 99, bottom: 99, aspect: nil))
    }
}

final class LiveTests: XCTestCase {
    func testLiveFrameRoundTrip() throws {
        let info = LiveFrameInfo(at: "2026-12-11T06:00:00Z", width: 1100, height: 650, premiere: true, status: "Step 3 of 56",
                                 running: true, areas: LiveFrame.areas(monitor: UIRect(x: 0.42, y: 0.08, width: 0.12, height: 0.36)))
        let (back, jpeg) = try XCTUnwrap(LiveFrame.decode(LiveFrame.encode(info, Data([1, 2, 3]))))
        XCTAssertEqual(back, info)
        XCTAssertEqual(jpeg, Data([1, 2, 3]))
        XCTAssertEqual(back.areas["monitor"]?.x, 0.42)
        XCTAssertNotNil(back.areas["timeline"])
        // a calibration outside the window is not used
        XCTAssertEqual(LiveFrame.areas(monitor: UIRect(x: 0.9, y: 0.1, width: 0.5, height: 0.5))["monitor"]?.x, 0.30)
    }

    func testShoutNeedsWords() {
        XCTAssertNotNil(Shout(note: "  ", at: "x").refusalReason)
        XCTAssertNil(Shout(note: "Wrong word on screen", at: "x").refusalReason)
    }
}

final class APNsTests: XCTestCase {
    func testKeyIdFromAppleFilename() {
        XCTAssertEqual(APNs.keyId(fromFilename: "AuthKey_ABC123DEFG.p8"), "ABC123DEFG")
        XCTAssertNil(APNs.keyId(fromFilename: "AuthKey_short.p8"))
        XCTAssertNil(APNs.keyId(fromFilename: "notes.txt"))
    }

    func testJWTIsSignedES256AndVerifies() throws {
        let key = P256.Signing.PrivateKey()
        let jwt = try APNs.jwt(keyPEM: key.pemRepresentation, keyId: "ABC123DEFG", teamId: "TEAM123456", issuedAt: Date(timeIntervalSince1970: 1_800_000_000))
        let parts = jwt.split(separator: ".").map(String.init)
        XCTAssertEqual(parts.count, 3)
        func dec(_ s: String) -> Data {
            var t = s.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
            while t.count % 4 != 0 { t += "=" }
            return Data(base64Encoded: t)!
        }
        let header = try JSONSerialization.jsonObject(with: dec(parts[0])) as! [String: Any]
        XCTAssertEqual(header["alg"] as? String, "ES256"); XCTAssertEqual(header["kid"] as? String, "ABC123DEFG")
        let claims = try JSONSerialization.jsonObject(with: dec(parts[1])) as! [String: Any]
        XCTAssertEqual(claims["iss"] as? String, "TEAM123456"); XCTAssertEqual(claims["iat"] as? Int, 1_800_000_000)
        let sig = try P256.Signing.ECDSASignature(rawRepresentation: dec(parts[2]))
        XCTAssertTrue(key.publicKey.isValidSignature(sig, for: Data((parts[0] + "." + parts[1]).utf8)))
    }

    func testPushOnlyWhenTheAppIsNotOnScreen() {
        XCTAssertFalse(APNs.shouldPush(newItemIds: ["a"], phoneOnScreen: true))
        XCTAssertTrue(APNs.shouldPush(newItemIds: ["a"], phoneOnScreen: false))
        XCTAssertFalse(APNs.shouldPush(newItemIds: [], phoneOnScreen: false))
    }

    func testPayloadCarriesNoQuestionText() throws {
        let p = try JSONSerialization.jsonObject(with: APNs.payload(newQuestions: 2, itemId: "x1")) as! [String: Any]
        XCTAssertEqual(p["reviewItemId"] as? String, "x1")
        let alert = (p["aps"] as! [String: Any])["alert"] as! [String: String]
        XCTAssertEqual(alert["body"], "Premiere has 2 questions for you.")
        XCTAssertEqual(APNs.url(token: "ab", sandbox: true).host, "api.sandbox.push.apple.com")
    }
}

final class ComputerOpTests: XCTestCase {
    func testClaudesKeysAreMappedAndUnsafeOnesRefused() {
        XCTAssertEqual(ComputerOp.normalizeKeys("super+z"), "cmd+z")
        XCTAssertEqual(ComputerOp.normalizeKeys("Page_Down"), "pagedown")
        XCTAssertEqual(ComputerOp.normalizeKeys("Return"), "return")
        XCTAssertNil(ComputerOp(name: "key", text: "Return").refusalReason())
        XCTAssertNil(ComputerOp(name: "key", text: "Tab", repeat: 3).refusalReason())
        for k in ["Escape", "esc", "super+q", "cmd+w", "cmd+s", "ctrl+Escape", "super+Tab"] {
            XCTAssertNotNil(ComputerOp(name: "key", text: k).refusalReason(), k)
        }
    }

    func testTypingClickingAndUnknownActions() {
        XCTAssertNil(ComputerOp(name: "type", text: "Why can't I get a clue?").refusalReason())
        XCTAssertNotNil(ComputerOp(name: "type", text: "two\nlines").refusalReason())
        XCTAssertNil(ComputerOp(name: "left_click", coordinate: [100, 200]).refusalReason())
        XCTAssertNil(ComputerOp(name: "left_click", coordinate: [100, 200], text: "shift").refusalReason())
        XCTAssertNotNil(ComputerOp(name: "left_click_drag", coordinate: [1, 2]).refusalReason())
        XCTAssertNotNil(ComputerOp(name: "hold_key", text: "a", duration: 5).refusalReason())
        XCTAssertNotNil(ComputerOp(name: "zoom", region: [10, 10, 5, 5]).refusalReason())
    }

    func testAComputerRequestIsCheckedOpByOp() throws {
        let json = #"{"requestId":"r","action":"computer","sequenceId":"a","referenceSequenceId":"b","slotId":"s","atSec":0,"trackIndex":0,"frameWidth":1080,"frameHeight":1920,"ops":[{"name":"screenshot"},{"name":"key","text":"Escape"}]}"#
        let req = try JSONDecoder().decode(UIAssistRequest.self, from: Data(json.utf8))
        XCTAssertEqual(req.ops?.count, 2)
        XCTAssertEqual(req.refusalReason(), "key Escape is never pressed")
        var ok = req; ok.ops = [ComputerOp(name: "screenshot")]
        XCTAssertNil(ok.refusalReason())
        ok.sequenceId = "b"
        XCTAssertNotNil(ok.refusalReason())
    }
}
