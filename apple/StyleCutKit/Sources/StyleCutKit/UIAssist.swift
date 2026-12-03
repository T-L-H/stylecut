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
    public enum Action: String, Codable, Sendable { case objectMask = "object_mask", setSpeed = "set_speed", setText = "set_text" }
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

    public init(requestId: String, action: Action, sequenceId: String, referenceSequenceId: String, slotId: String,
                atSec: Double, trackIndex: Int, subject: UIPoint? = nil, sourceWidth: Double? = nil, sourceHeight: Double? = nil,
                scalePercent: Double? = nil, positionPx: UIPoint? = nil, frameWidth: Double, frameHeight: Double, speed: Double? = nil,
                text: String? = nil) {
        self.requestId = requestId; self.action = action; self.sequenceId = sequenceId
        self.referenceSequenceId = referenceSequenceId; self.slotId = slotId; self.atSec = atSec; self.trackIndex = trackIndex
        self.subject = subject; self.sourceWidth = sourceWidth; self.sourceHeight = sourceHeight; self.scalePercent = scalePercent
        self.positionPx = positionPx; self.frameWidth = frameWidth; self.frameHeight = frameHeight; self.speed = speed
        self.text = text
    }

    /// Safety checks before any click. Returns a reason to refuse, or nil.
    public func refusalReason() -> String? {
        if sequenceId == referenceSequenceId { return "target is the reference sequence" }
        // object_mask: the Bridge finds the person in the Program Monitor itself; `subject` is only a fallback.
        if action == .setSpeed && (speed ?? 0) <= 0 { return "invalid speed" }
        // set_text types into Premiere: one line of plain words only (a Return would end the edit elsewhere).
        if action == .setText, let t = text, t.contains(where: { $0.isNewline }) || t.count > 80 { return "text must be one short line" }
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
    public init(requestId: String, status: Status, detail: String, clickedAt: UIPoint? = nil, maskSeen: Bool? = nil,
                boxBefore: UIRect? = nil, boxAfter: UIRect? = nil, textSeen: Bool? = nil) {
        self.requestId = requestId; self.status = status; self.detail = detail; self.clickedAt = clickedAt; self.maskSeen = maskSeen
        self.boxBefore = boxBefore; self.boxAfter = boxAfter; self.textSeen = textSeen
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
