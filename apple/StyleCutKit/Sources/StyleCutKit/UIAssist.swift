import Foundation

/// UI assist (docs/PLAN.md phase 16): the pure, testable part — geometry and messages.
/// Screen capture, on-device text recognition and CGEvent clicks live in the Bridge.

public struct UIRect: Codable, Equatable, Sendable {
    public var x: Double, y: Double, width: Double, height: Double
    public init(x: Double, y: Double, width: Double, height: Double) { self.x = x; self.y = y; self.width = width; self.height = height }
    public var maxX: Double { x + width }
    public var maxY: Double { y + height }
    public func contains(_ p: UIPoint) -> Bool { p.x >= x && p.x <= maxX && p.y >= y && p.y <= maxY }
}

public struct UIPoint: Codable, Equatable, Sendable {
    public var x: Double, y: Double
    public init(x: Double, y: Double) { self.x = x; self.y = y }
}

public enum ProgramMonitorGeometry {
    /// The rectangle where the sequence frame is drawn inside the Program Monitor's view (aspect fit,
    /// i.e. monitor zoom "Fit"), in screen points.
    public static func videoRect(in view: UIRect, frameWidth: Double, frameHeight: Double) -> UIRect {
        let s = min(view.width / frameWidth, view.height / frameHeight)
        let w = frameWidth * s, h = frameHeight * s
        return UIRect(x: view.x + (view.width - w) / 2, y: view.y + (view.height - h) / 2, width: w, height: h)
    }

    /// Where a point of the source clip appears in the sequence frame (pixels), given Premiere Motion
    /// values: scale in percent of source size, position = media centre in frame pixels.
    public static func framePoint(sourceNorm: UIPoint, sourceWidth: Double, sourceHeight: Double,
                                  scalePercent: Double, positionPx: UIPoint) -> UIPoint {
        let s = scalePercent / 100
        return UIPoint(x: positionPx.x + (sourceNorm.x - 0.5) * sourceWidth * s,
                       y: positionPx.y + (sourceNorm.y - 0.5) * sourceHeight * s)
    }

    /// Screen point to click for the subject, or nil when the subject is outside the visible frame
    /// (cropped by reframing) — the caller must then stop and report instead of clicking.
    public static func subjectScreenPoint(subjectNorm: UIPoint, sourceWidth: Double, sourceHeight: Double,
                                          scalePercent: Double, positionPx: UIPoint,
                                          frameWidth: Double, frameHeight: Double, monitorView: UIRect) -> UIPoint? {
        let f = framePoint(sourceNorm: subjectNorm, sourceWidth: sourceWidth, sourceHeight: sourceHeight,
                           scalePercent: scalePercent, positionPx: positionPx)
        guard f.x >= 0, f.y >= 0, f.x <= frameWidth, f.y <= frameHeight else { return nil }
        let r = videoRect(in: monitorView, frameWidth: frameWidth, frameHeight: frameHeight)
        return UIPoint(x: r.x + f.x / frameWidth * r.width, y: r.y + f.y / frameHeight * r.height)
    }
}

/// Panel → Bridge request, written to <root>/.backend/uiassist/inbox/<requestId>.json.
public struct UIAssistRequest: Codable, Equatable, Sendable {
    public enum Action: String, Codable, Sendable { case objectMask = "object_mask", setSpeed = "set_speed", setText = "set_text", replay }
    public var requestId: String
    public var action: Action
    public var sequenceId: String           // the generated sequence; must never be the reference
    public var referenceSequenceId: String  // asserted different before acting
    public var slotId: String
    public var atSec: Double                // playhead is placed here by the panel before the request
    public var trackIndex: Int
    public var subject: UIPoint?            // normalised in the source clip (object_mask)
    public var sourceWidth: Double?
    public var sourceHeight: Double?
    public var scalePercent: Double?
    public var positionPx: UIPoint?
    public var frameWidth: Double
    public var frameHeight: Double
    public var speed: Double?               // set_speed
    /// set_text: the new words for the Type-tool graphic the panel selected; nil or "" = only measure the word's box.
    public var text: String?
    /// replay: the recipe's steps, recorded in the master edit (phase 19).
    public var steps: [ReplayStep]?
    /// The generated sequence's name: the Bridge focuses its Timeline through Window › Timelines › <name> (Shift+3
    /// cycles through open sequences: live 27.0 it switched to another project's sequence).
    public var sequenceName: String?

    public init(requestId: String, action: Action, sequenceId: String, referenceSequenceId: String, slotId: String,
                atSec: Double, trackIndex: Int, subject: UIPoint? = nil, sourceWidth: Double? = nil, sourceHeight: Double? = nil,
                scalePercent: Double? = nil, positionPx: UIPoint? = nil, frameWidth: Double, frameHeight: Double, speed: Double? = nil,
                text: String? = nil, steps: [ReplayStep]? = nil) {
        self.requestId = requestId; self.action = action; self.sequenceId = sequenceId
        self.referenceSequenceId = referenceSequenceId; self.slotId = slotId; self.atSec = atSec; self.trackIndex = trackIndex
        self.subject = subject; self.sourceWidth = sourceWidth; self.sourceHeight = sourceHeight; self.scalePercent = scalePercent
        self.positionPx = positionPx; self.frameWidth = frameWidth; self.frameHeight = frameHeight; self.speed = speed
        self.text = text; self.steps = steps
    }

    /// Safety checks before any click. Returns a reason to refuse, or nil.
    public func refusalReason() -> String? {
        if sequenceId == referenceSequenceId { return "target is the reference sequence" }
        // object_mask: the Bridge finds the person in the Program Monitor itself; `subject` is only a fallback.
        if action == .setSpeed && (speed ?? 0) <= 0 { return "invalid speed" }
        // set_text types into Premiere: one line of plain words only (a Return would end the edit elsewhere).
        if action == .setText, let t = text, t.contains(where: { $0.isNewline }) || t.count > 80 { return "text must be one short line" }
        if action == .replay {
            guard let steps, !steps.isEmpty else { return "no steps to replay" }
            if steps.count > 40 { return "too many steps" }
            if let why = steps.lazy.compactMap({ $0.refusalReason() }).first { return why }
        }
        return nil
    }
}

/// Bridge → panel result, written to <root>/.backend/uiassist/outbox/<requestId>.json.
/// `done` means the Bridge finished clicking; the panel still verifies through the API
/// (hasObjectMask / getSpeed) before reporting success.
public struct UIAssistResult: Codable, Equatable, Sendable {
    public enum Status: String, Codable, Sendable { case done, refused, failed, needsUser = "needs_user" }
    public var requestId: String
    public var status: Status
    public var detail: String
    public var clickedAt: UIPoint?
    /// Object Mask: a new mask label appeared in Effect Controls after the click (seen on screen by the Bridge).
    public var maskSeen: Bool?
    /// set_text: the word's on-screen box (screen points) before and after typing, measured while it is the only
    /// visible layer; the panel scales the new word to the old box. `textSeen`: the new words were read back on screen.
    public var boxBefore: UIRect?
    public var boxAfter: UIRect?
    public var textSeen: Bool?
    /// replay: how many steps were performed, and whether Premiere's window looked different afterwards.
    public var stepsDone: Int?
    public var screenChanged: Bool?
    public init(requestId: String, status: Status, detail: String, clickedAt: UIPoint? = nil, maskSeen: Bool? = nil,
                boxBefore: UIRect? = nil, boxAfter: UIRect? = nil, textSeen: Bool? = nil,
                stepsDone: Int? = nil, screenChanged: Bool? = nil) {
        self.requestId = requestId; self.status = status; self.detail = detail; self.clickedAt = clickedAt; self.maskSeen = maskSeen
        self.boxBefore = boxBefore; self.boxAfter = boxAfter; self.textSeen = textSeen
        self.stepsDone = stepsDone; self.screenChanged = screenChanged
    }
}

/// Word fit (short2_1: every word takes the same space): the scale factor that makes a new word's box fill the
/// reference word's box without overflowing it, keeping its proportions.
public enum WordFit {
    public static func scaleFactor(reference: UIRect, new: UIRect) -> Double? {
        guard reference.width > 0, reference.height > 0, new.width > 0, new.height > 0 else { return nil }
        return min(reference.width / new.width, reference.height / new.height)
    }

    /// The box of the bright pixels (any channel above `threshold`) in an RGBA8 bitmap, normalised to 0…1 with a
    /// top-left origin; nil when nothing is bright or (almost) everything is, i.e. the word is not alone on black.
    public static func brightBox(rgba: [UInt8], width: Int, height: Int, threshold: UInt8 = 48) -> UIRect? {
        guard width > 0, height > 0, rgba.count >= width * height * 4 else { return nil }
        var minX = width, minY = height, maxX = -1, maxY = -1, count = 0
        for y in 0..<height { for x in 0..<width {
            let i = (y * width + x) * 4
            if rgba[i] > threshold || rgba[i + 1] > threshold || rgba[i + 2] > threshold {
                count += 1
                minX = min(minX, x); maxX = max(maxX, x); minY = min(minY, y); maxY = max(maxY, y)
            }
        } }
        guard maxX >= 0, Double(count) / Double(width * height) < 0.9 else { return nil }
        return UIRect(x: Double(minX) / Double(width), y: Double(minY) / Double(height),
                      width: Double(maxX - minX + 1) / Double(width), height: Double(maxY - minY + 1) / Double(height))
    }
}

/// One step of a recipe recorded in the master edit (backend `recipes.py`). Semantic, not a screen position:
/// a menu path, a shortcut, typed text, a click on a label found again on screen (in the named panel, nearest to
/// where it was), or a click at a point of the Program Monitor's picture (fractions of it).
public struct ReplayStep: Codable, Equatable, Sendable {
    public var `do`: String              // "menu" | "key" | "type" | "click"
    public var path: [String]?
    public var keys: String?
    public var text: String?
    public var panel: String?
    public var clicks: Int?
    public var mods: [String]?
    public var at: [Double?]?            // where it was clicked in the recording (a hint when the label appears twice)
    public var monitorNorm: [Double]?
    public var replayable: Bool?
    public var why: String?

    public init(do d: String, path: [String]? = nil, keys: String? = nil, text: String? = nil, panel: String? = nil,
                clicks: Int? = nil, mods: [String]? = nil, at: [Double?]? = nil, monitorNorm: [Double]? = nil) {
        self.do = d; self.path = path; self.keys = keys; self.text = text; self.panel = panel; self.clicks = clicks
        self.mods = mods; self.at = at; self.monitorNorm = monitorNorm
    }

    /// Keys a replay never sends: Esc switches the Bridge's UI assist off; the others close, quit, save or export.
    public static let unsafeKeys: Set<String> = ["escape", "cmd+q", "cmd+w", "cmd+m", "cmd+opt+escape", "cmd+shift+w", "cmd+s", "cmd+shift+s"]
    static let unsafeMenus = ["close", "quit", "export", "save", "revert", "exit", "workspaces"]

    public func refusalReason() -> String? {
        if replayable == false { return "step not replayable: \(why ?? self.do)" }
        switch self.do {
        case "menu":
            guard let p = path, p.count >= 2 else { return "menu step without a path" }
            if p.contains(where: { item in Self.unsafeMenus.contains { item.lowercased().hasPrefix($0) } }) { return "menu \(p.joined(separator: " › ")) is never replayed" }
        case "key":
            guard let k = keys?.lowercased(), !k.isEmpty else { return "key step without keys" }
            if Self.unsafeKeys.contains(k) { return "key \(k) is never replayed" }
        case "type":
            guard let t = text, !t.isEmpty, t.count <= 200, !t.contains(where: { $0.isNewline }) else { return "typed text must be one line" }
        case "click":
            if monitorNorm == nil && (text ?? "").isEmpty { return "click with no label or picture point" }
            if let m = monitorNorm, m.count != 2 || m.contains(where: { $0 < 0 || $0 > 1 }) { return "picture point outside the picture" }
        default:
            return "step \(self.do) is not replayed"
        }
        return nil
    }
}
