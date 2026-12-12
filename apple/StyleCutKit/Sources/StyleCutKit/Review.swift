import Foundation

/// Phone review loop (docs/PROTOCOL.md §4): the Premiere panel asks, the iPhone answers, through StyleCut Bridge.
/// Files under <root>/.backend/review/: the panel writes items/<itemId>.json (and media/<itemId>.jpg|.mp4 or asks the
/// Bridge for a frame), the Bridge sends open items to paired phones and writes answers/<itemId>.json, the panel acts
/// on answers. Nothing here edits Premiere.
public struct ReviewItem: Codable, Equatable, Sendable, Identifiable {
    public enum Kind: String, Codable, Sendable {
        case confirm            // "does this look right?" — approve / reject (+ note) / skip
        case tapSubject = "tap_subject"   // tap the performer on the frame (masks the Bridge could not place)
        case choose             // pick one of `options`
        case watchEdit = "watch_edit"     // watch a finished edit — approve export / ask for changes (+ note)
        case reviewDecisions = "review_decisions"   // "what I learned": my style / not my style per decision, with clips
        case compare            // watch two or more previews (`entries`), pick one: option:<entry id> (an entry "master" is
                                // the creator's own edit, shown for comparison, not a choice)
        case footageReview = "footage_review"   // footage check: per finding "useful" / "not an issue for me", with clips
        case fixText = "fix_text"         // "is this what you sing?": approve, or fix with the right words in `note`
                                          // (`options[0]` is the text StyleCut heard, shown pre-filled)
        case placeOnSong = "place_on_song"   // "where do you want it?" on the song's `timeline`: tap the places for an
                                             // impact (answer `times`) or tick and fix the words (answer `words`)
        case watchProgress = "watch_progress"   // the timeline so far (`video`, exported by Premiere): "resume" or
                                                // "fix" with what's wrong in `note`
        case likeThis = "like_this"          // "like this?": a rough sketch with the creator's choices (`entries`: their
                                             // master "master" and StyleCut's "yours"); approve, or fix with a `note`
    }
    public var id: String { itemId }
    public var itemId: String
    public var kind: Kind
    public var title: String
    public var detail: String?
    public var createdAt: String            // ISO-8601
    public var sequenceName: String?
    public var productionName: String?
    /// File names inside review/media/ (no paths): a frame image and/or a preview video.
    public var image: String?
    public var video: String?
    public var options: [String]?
    /// "open" until answered; the panel sets "withdrawn" when the question no longer applies.
    public var state: String?
    /// Opaque context for the panel (slot, sequence, clip, frame time); the phone ignores it.
    public var context: JSONValue?
    /// review_decisions: one entry per decision from the master edit.
    public var entries: [ReviewEntry]?
    /// place_on_song: the part of the song the edit uses, its beats and what StyleCut proposes.
    public var timeline: SongTimeline?
    /// Which part of Premiere the question is about ("timeline", "monitor", "panel", "effects"): the live mirror on the
    /// phone lights it up while the question is shown.
    public var focus: String?

    public init(itemId: String, kind: Kind, title: String, detail: String? = nil, createdAt: String,
                sequenceName: String? = nil, productionName: String? = nil, image: String? = nil, video: String? = nil,
                options: [String]? = nil, state: String? = "open", context: JSONValue? = nil, entries: [ReviewEntry]? = nil,
                timeline: SongTimeline? = nil) {
        self.itemId = itemId; self.kind = kind; self.title = title; self.detail = detail; self.createdAt = createdAt
        self.sequenceName = sequenceName; self.productionName = productionName; self.image = image; self.video = video
        self.options = options; self.state = state; self.context = context; self.entries = entries; self.timeline = timeline
    }

    /// Every media file name this item may ask the Mac for.
    public var mediaNames: [String] {
        [image, video, timeline?.audio].compactMap { $0 } + (entries ?? []).flatMap { [$0.video, $0.targetVideo].compactMap { $0 } }
    }

    /// The answers this kind accepts.
    public var choices: [String] {
        switch kind {
        case .confirm: return ["approve", "reject", "skip"]
        case .tapSubject: return ["point", "skip"]
        case .choose: return (options ?? []).map { "option:" + $0 } + ["skip"]
        case .watchEdit: return ["approve", "changes"]
        case .reviewDecisions, .footageReview: return ["save", "skip"]
        case .compare: return (entries ?? []).filter { $0.id != "master" }.map { "option:" + $0.id } + ["skip"]
        case .fixText: return ["approve", "fix", "skip"]
        case .placeOnSong: return ["save", "skip"]
        case .likeThis: return ["approve", "fix", "skip"]
        case .watchProgress: return ["resume", "fix"]
        }
    }
}

/// place_on_song: a stretch of the new song (song seconds) with its beats and StyleCut's proposal.
public struct SongTimeline: Codable, Equatable, Sendable {
    public struct Mark: Codable, Equatable, Sendable {
        public var t: Double                // song seconds
        public var end: Double?             // words: when the word ends
        public var text: String?            // words: the word (as it would show)
        public var on: Bool?                // words: proposed for the screen
        public init(t: Double, end: Double? = nil, text: String? = nil, on: Bool? = nil) {
            self.t = t; self.end = end; self.text = text; self.on = on
        }
    }
    public var audio: String?               // review/media/ clip of this stretch of the song (starts at fromSec)
    public var fromSec: Double
    public var toSec: Double
    public var beats: [Double]
    public var mode: String                 // "points" (an impact) | "words"
    public var marks: [Mark]
    public var snapOffsetSec: Double?       // the master's offset from the beat (taps snap to beat + offset)
    public init(audio: String?, fromSec: Double, toSec: Double, beats: [Double], mode: String, marks: [Mark],
                snapOffsetSec: Double? = nil) {
        self.audio = audio; self.fromSec = fromSec; self.toSec = toSec; self.beats = beats; self.mode = mode
        self.marks = marks; self.snapOffsetSec = snapOffsetSec
    }

    /// Where a tap lands: the nearest beat (plus the master's offset); the Mac snaps again with the same rule.
    public func snapped(_ t: Double) -> Double {
        let off = snapOffsetSec ?? 0
        guard let b = beats.min(by: { abs($0 + off - t) < abs($1 + off - t) }) else { return t }
        return abs(b + off - t) <= 0.35 ? b + off : t
    }
}

/// place_on_song (words): one sung word as the creator left it.
public struct PickedWord: Codable, Equatable, Sendable {
    public var start: Double
    public var text: String
    public var on: Bool
    /// a word the creator added (StyleCut did not hear it): it joins the song's lyrics too
    public var added: Bool?
    public init(start: Double, text: String, on: Bool, added: Bool? = nil) {
        self.start = start; self.text = text; self.on = on; self.added = added
    }
}

/// One decision StyleCut observed in the master edit, with a clip of that moment (and the same moment in a generated
/// song when there is one), so the user can see what it would carry over before saying yes.
public struct ReviewEntry: Codable, Equatable, Sendable, Identifiable {
    public var id: String                   // decisionId
    public var kind: String                 // "Cut", "Camera setup", "Effects and speed"…
    public var title: String                // what was observed
    public var context: String?             // "chorus · beat 0.0 · on the beat"
    public var video: String?               // clip of the master (review/media/)
    public var targetVideo: String?         // same moment in a generated song
    public var targetLabel: String?         // that song's name
    public var approved: Bool?              // current answer on the Mac
    public var hint: String?                // what the user said about the same pattern in another production
    public init(id: String, kind: String, title: String, context: String? = nil, video: String? = nil,
                targetVideo: String? = nil, targetLabel: String? = nil, approved: Bool? = nil, hint: String? = nil) {
        self.id = id; self.kind = kind; self.title = title; self.context = context; self.video = video
        self.targetVideo = targetVideo; self.targetLabel = targetLabel; self.approved = approved; self.hint = hint
    }
}

public struct ReviewAnswer: Codable, Equatable, Sendable {
    public var itemId: String
    public var choice: String               // one of ReviewItem.choices
    public var point: UIPoint?              // tap_subject: 0…1 in the item's image, top-left origin
    public var note: String?
    public var answeredAt: String
    public var deviceId: String?
    /// review_decisions: decisionId → true (my style) / false (not my style). Decisions left out keep their answer.
    /// footage_review: findingId → true (useful) / false (not an issue for me).
    public var verdicts: [String: Bool]?
    /// place_on_song (points): where the creator tapped, song seconds.
    public var times: [Double]?
    /// place_on_song (words): every word of the question, ticked or not, with the creator's text.
    public var words: [PickedWord]?
    public init(itemId: String, choice: String, point: UIPoint? = nil, note: String? = nil, answeredAt: String,
                deviceId: String? = nil, verdicts: [String: Bool]? = nil, times: [Double]? = nil, words: [PickedWord]? = nil) {
        self.itemId = itemId; self.choice = choice; self.point = point; self.note = note; self.answeredAt = answeredAt
        self.deviceId = deviceId; self.verdicts = verdicts; self.times = times; self.words = words
    }

    /// Why this answer cannot be accepted for `item`, or nil.
    public func refusalReason(for item: ReviewItem) -> String? {
        guard item.itemId == itemId else { return "answer for another item" }
        guard item.state == nil || item.state == "open" else { return "question is no longer open" }
        guard item.choices.contains(choice) else { return "\(choice) is not an answer to this question" }
        if choice == "point" {
            guard let p = point, (0...1).contains(p.x), (0...1).contains(p.y) else { return "tap a point on the picture" }
        }
        if let n = note, n.count > 1000 { return "note too long" }
        if choice == "fix", (note ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return item.kind == .likeThis ? "say what to fix" : item.kind == .watchProgress ? "say what's wrong" : "type the right words"
        }
        if choice == "save", item.kind == .placeOnSong {
            guard let tl = item.timeline else { return "this question has no timeline" }
            if tl.mode == "words" {
                guard let w = words, !w.isEmpty else { return "tick the words you want" }
                guard w.count <= 500, w.allSatisfy({ $0.text.count <= 60 }) else { return "too many words" }
            } else {
                guard let ts = times else { return "tap where you want it" }
                guard ts.count <= 200, ts.allSatisfy({ $0 >= tl.fromSec - 1 && $0 <= tl.toSec + 1 }) else { return "a tap is outside the song" }
            }
            return nil
        }
        if choice == "save" {
            let ids = Set((item.entries ?? []).map(\.id))
            let what = item.kind == .footageReview ? "finding" : "decision"
            guard let v = verdicts, !v.isEmpty else { return "mark at least one \(what)" }
            guard v.keys.allSatisfy(ids.contains) else { return "answer for a \(what) that is not in this question" }
        }
        return nil
    }
}

/// Bridge → phone: the open questions (newest first). Media is fetched separately.
public struct ReviewList: Codable, Equatable, Sendable {
    public var items: [ReviewItem]
    public init(items: [ReviewItem]) { self.items = items }
}

public struct ReviewMediaRequest: Codable, Equatable, Sendable {
    public var itemId: String
    public var name: String                 // ReviewItem.image or .video
    public init(itemId: String, name: String) { self.itemId = itemId; self.name = name }
}

public struct ReviewAnswerAck: Codable, Equatable, Sendable {
    public var itemId: String
    public var ok: Bool
    public var reason: String?
    public init(itemId: String, ok: Bool, reason: String? = nil) { self.itemId = itemId; self.ok = ok; self.reason = reason }
}

/// Binary media payload: UInt16 (big-endian) header length · JSON ReviewMediaRequest · file bytes.
public enum ReviewMediaFrame {
    public static func encode(_ header: ReviewMediaRequest, _ bytes: Data) -> Data {
        let h = (try? JSONEncoder().encode(header)) ?? Data()
        var d = Data([UInt8(h.count >> 8 & 0xff), UInt8(h.count & 0xff)])
        d.append(h)
        d.append(bytes)
        return d
    }

    public static func decode(_ d: Data) -> (ReviewMediaRequest, Data)? {
        guard d.count >= 2 else { return nil }
        let b = [UInt8](d.prefix(2))
        let n = Int(b[0]) << 8 | Int(b[1])
        guard d.count >= 2 + n,
              let h = try? JSONDecoder().decode(ReviewMediaRequest.self, from: d.subdata(in: d.startIndex + 2 ..< d.startIndex + 2 + n))
        else { return nil }
        return (h, d.subdata(in: d.startIndex + 2 + n ..< d.endIndex))
    }
}

/// The review folder on the Mac (Bridge side; plain files, so the UXP panel can read and write it too).
public struct ReviewStore: Sendable {
    public let dir: URL
    public init(root: URL) { dir = root.appendingPathComponent(".backend/review", isDirectory: true) }

    public var items: URL { dir.appendingPathComponent("items", isDirectory: true) }
    public var answers: URL { dir.appendingPathComponent("answers", isDirectory: true) }
    public var media: URL { dir.appendingPathComponent("media", isDirectory: true) }

    public func prepare() throws {
        for d in [items, answers, media] { try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true) }
    }

    public func item(_ id: String) -> ReviewItem? {
        guard Self.isSafeName(id), let d = try? Data(contentsOf: items.appendingPathComponent(id + ".json")) else { return nil }
        return try? JSONDecoder().decode(ReviewItem.self, from: d)
    }

    public func isAnswered(_ id: String) -> Bool {
        FileManager.default.fileExists(atPath: answers.appendingPathComponent(id + ".json").path)
    }

    /// Open, unanswered items, newest first. Unreadable files are skipped (the panel may be mid-write).
    public func openItems() -> [ReviewItem] {
        let names = (try? FileManager.default.contentsOfDirectory(atPath: items.path)) ?? []
        return names.filter { $0.hasSuffix(".json") }
            .compactMap { item(String($0.dropLast(5))) }
            .filter { ($0.state == nil || $0.state == "open") && !isAnswered($0.itemId) }
            .sorted { $0.createdAt > $1.createdAt }
    }

    /// Records the phone's answer once; refuses answers to unknown, closed or already answered items.
    public func record(_ a: ReviewAnswer) throws -> ReviewAnswerAck {
        guard let it = item(a.itemId) else { return ReviewAnswerAck(itemId: a.itemId, ok: false, reason: "unknown question") }
        if isAnswered(a.itemId) { return ReviewAnswerAck(itemId: a.itemId, ok: false, reason: "already answered") }
        if let why = a.refusalReason(for: it) { return ReviewAnswerAck(itemId: a.itemId, ok: false, reason: why) }
        try prepare()
        try atomicWrite(JSONEncoder().encode(a), to: answers.appendingPathComponent(a.itemId + ".json"))
        return ReviewAnswerAck(itemId: a.itemId, ok: true)
    }

    /// A media file named by an item (never a path outside review/media/).
    public func mediaFile(itemId: String, name: String) -> URL? {
        guard let it = item(itemId), it.mediaNames.contains(name), Self.isSafeName(name) else { return nil }
        let u = media.appendingPathComponent(name)
        return FileManager.default.fileExists(atPath: u.path) ? u : nil
    }

    static func isSafeName(_ s: String) -> Bool {
        !s.isEmpty && s.count <= 128 && !s.contains("/") && !s.contains("..") && !s.hasPrefix(".")
    }
}
