import Foundation

/// Live mirror (the editor, 2026-12-11): "have the premiere app on the computer mirrored to the phone while the work is
/// being done so if something goes wrong, the user can kinda notice and shout it out ... the questions popped up and
/// actually did like a highlight or lit up what the question was about."
///
/// While a phone watches (LiveWatch on), the Bridge sends a picture of Premiere's main window about twice a second —
/// Premiere only, never the rest of the screen — with the run's progress and where Premiere's parts are in the
/// picture, so a question can light up the part it is about. "Something's wrong" (Shout) goes to the supervisor with
/// the picture the editor was looking at.

public struct LiveWatch: Codable, Equatable, Sendable {
    public var on: Bool
    public init(on: Bool) { self.on = on }
}

/// Bridge → phone, before the JPEG bytes (LiveFrame.encode). Rects are 0…1 of the picture, top-left origin.
public struct LiveFrameInfo: Codable, Equatable, Sendable {
    public var at: String                   // ISO-8601, when the picture was taken
    public var width: Int
    public var height: Int
    public var premiere: Bool               // false: no Premiere window to show (no image bytes)
    public var status: String?              // "Step 12 of 56 · word RATHER"
    public var running: Bool
    public var areas: [String: UIRect]      // "timeline", "monitor", "panel", "effects"
    /// The timelines the run works on (its sequence and the nested ones), for "Watch timeline".
    public var sequences: [LiveSequence]?
    /// The run is paused (the editor is watching the timeline).
    public var paused: Bool?
    /// What StyleCut last said back to the editor ("Something's wrong", a fix), shown for a while on the phone.
    public var reply: LiveReply?
    public init(at: String, width: Int, height: Int, premiere: Bool, status: String?, running: Bool, areas: [String: UIRect],
                sequences: [LiveSequence]? = nil, paused: Bool? = nil, reply: LiveReply? = nil) {
        self.at = at; self.width = width; self.height = height; self.premiere = premiere; self.status = status
        self.running = running; self.areas = areas; self.sequences = sequences; self.paused = paused; self.reply = reply
    }
}

public struct LiveSequence: Codable, Equatable, Sendable, Identifiable {
    public var sequenceId: String
    public var name: String
    public var id: String { sequenceId }
    public init(sequenceId: String, name: String) { self.sequenceId = sequenceId; self.name = name }
}

public struct LiveReply: Codable, Equatable, Sendable {
    public var at: String
    public var note: String?
    public var reply: String
    public init(at: String, note: String?, reply: String) { self.at = at; self.note = note; self.reply = reply }
}

/// Phone → Bridge: "Watch timeline" — the panel pauses the run at the next step, exports `sequenceId` (nil: the run's
/// own timeline) and asks a "watch_progress" question with the video (itemId "watch-<requestId>").
public struct WatchTimelineRequest: Codable, Equatable, Sendable {
    public var requestId: String
    public var sequenceId: String?
    public var at: String
    public var deviceId: String?
    public init(requestId: String = UUID().uuidString, sequenceId: String? = nil, at: String, deviceId: String? = nil) {
        self.requestId = requestId; self.sequenceId = sequenceId; self.at = at; self.deviceId = deviceId
    }
    public var itemId: String { "watch-\(requestId)" }
}

public struct WatchTimelineAck: Codable, Equatable, Sendable {
    public var requestId: String
    public var ok: Bool
    public var reason: String?
    public init(requestId: String, ok: Bool, reason: String? = nil) { self.requestId = requestId; self.ok = ok; self.reason = reason }
}

public enum LiveFrame {
    public static func encode(_ info: LiveFrameInfo, _ jpeg: Data) -> Data {
        let h = (try? JSONEncoder().encode(info)) ?? Data()
        var d = Data([UInt8(h.count >> 8 & 0xff), UInt8(h.count & 0xff)])
        d.append(h)
        d.append(jpeg)
        return d
    }

    public static func decode(_ d: Data) -> (LiveFrameInfo, Data)? {
        guard d.count >= 2 else { return nil }
        let b = [UInt8](d.prefix(2))
        let n = Int(b[0]) << 8 | Int(b[1])
        guard d.count >= 2 + n,
              let h = try? JSONDecoder().decode(LiveFrameInfo.self, from: d.subdata(in: d.startIndex + 2 ..< d.startIndex + 2 + n))
        else { return nil }
        return (h, d.subdata(in: d.startIndex + 2 + n ..< d.endIndex))
    }

    /// Where Premiere's parts sit in its main window, 0…1 (the editor's workspace: Effect Controls left, Program
    /// Monitor centre, the StyleCut panel right, the timeline along the bottom). `monitor`: the calibrated Program
    /// Monitor picture, when known, in the same 0…1 space.
    public static func areas(monitor: UIRect?) -> [String: UIRect] {
        var a: [String: UIRect] = [
            "effects": UIRect(x: 0.0, y: 0.04, width: 0.30, height: 0.55),
            "monitor": UIRect(x: 0.30, y: 0.04, width: 0.38, height: 0.55),
            "panel": UIRect(x: 0.68, y: 0.04, width: 0.32, height: 0.55),
            "timeline": UIRect(x: 0.27, y: 0.59, width: 0.65, height: 0.39),
        ]
        if let m = monitor, m.width > 0.02, m.height > 0.02, m.x >= 0, m.y >= 0, m.maxX <= 1, m.maxY <= 1 { a["monitor"] = m }
        return a
    }
}

/// Phone → Bridge: "something's wrong", with what the editor typed or picked.
public struct Shout: Codable, Equatable, Sendable {
    public var shoutId: String
    public var note: String
    public var at: String
    public var frameAt: String?             // the live picture the editor was looking at
    public var deviceId: String?
    public init(shoutId: String = UUID().uuidString, note: String, at: String, frameAt: String? = nil, deviceId: String? = nil) {
        self.shoutId = shoutId; self.note = note; self.at = at; self.frameAt = frameAt; self.deviceId = deviceId
    }
    public var refusalReason: String? {
        let n = note.trimmingCharacters(in: .whitespacesAndNewlines)
        if n.isEmpty { return "say what's wrong" }
        if n.count > 500 { return "keep it shorter" }
        return nil
    }
}

public struct ShoutAck: Codable, Equatable, Sendable {
    public var shoutId: String
    public var ok: Bool
    public var reason: String?
    public init(shoutId: String, ok: Bool, reason: String? = nil) { self.shoutId = shoutId; self.ok = ok; self.reason = reason }
}
