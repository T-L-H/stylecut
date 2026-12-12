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
    public enum Action: String, Codable, Sendable { case objectMask = "object_mask", setSpeed = "set_speed", setText = "set_text", replay, computer }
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
    /// object_mask: after the mask is made, track it with the Tracker row's button: "both" (◀▶), "forward" (▶),
    /// "backward" (◀), as in the master edit; nil = do not track. `projectPath` (the open .prproj) lets the Bridge see
    /// the tracking data Premiere writes to "<project> Masks/"; `clipSec` sizes the wait.
    public var tracking: String?
    public var projectPath: String?
    public var clipSec: Double?
    /// object_mask: "opacity" = after making (and tracking) the mask, drag it from Effect Controls › Unassigned Masks
    /// onto the clip's Opacity effect, as the editor did (it then cuts the clip out to the subject); nil = leave it.
    public var assignTo: String?
    /// object_mask: do not make a mask; only move the selected clip's newest mask onto `assignTo`.
    public var assignOnly: Bool?
    /// object_mask: where to click, as 0…1 of the calibrated Program Monitor view (the picture the phone showed,
    /// tapped by the user) — instead of looking for the person.
    public var clickNorm: UIPoint?
    /// object_mask: only look (no key, no click): report the person found on the frame being shown and how much of the
    /// picture they fill, so the panel can choose the frame to mask on, as an editor scrubs to where the subject is clear.
    public var lookOnly: Bool?
    /// computer: Claude's own clicks and keys for this step (the computer toolset's members), run in order on Premiere.
    public var ops: [ComputerOp]?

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
        if let t = tracking, MaskTracking.buttonIndex(t) == nil { return "unknown tracking direction" }
        if let p = clickNorm, !(0...1).contains(p.x) || !(0...1).contains(p.y) { return "tap point outside the picture" }
        if action == .computer {
            guard let ops, !ops.isEmpty else { return "no actions to do" }
            if ops.count > 30 { return "too many actions at once" }
            if let why = ops.lazy.compactMap({ $0.refusalReason() }).first { return why }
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
    /// set_text, measuring: the words read on screen (Apple Vision) while the word is the only visible layer. Premiere's
    /// API cannot read Type-tool text, so this is how StyleCut learns the master's words.
    public var textRead: String?
    /// Every step: a picture of Premiere's window right after the step (saved under .backend/uiassist/debug) and the
    /// app that was in front, for the watcher (an AI that checks steps the rules could not verify).
    public var afterImage: String?
    public var frontApp: String?
    /// The calibrated Program Monitor picture (screen points): set_text keeps a new word inside the frame.
    public var monitor: UIRect?
    /// replay: how many steps were performed, and whether Premiere's window looked different afterwards.
    public var stepsDone: Int?
    public var screenChanged: Bool?
    /// object_mask tracking: a new tracking-data file appeared in the project's Masks folder after the Tracker click;
    /// how long it ran; that file's size; the median share of the mask outline that lay on the detected person.
    public var tracked: Bool?
    public var trackSec: Double?
    public var trackDataBytes: Int?
    public var onPersonShare: Double?
    /// computer: one entry per op, in order: "OK", "image:<png path>", text (cursor_position), or "error:<why>";
    /// the Bridge stops at the first error.
    public var opResults: [String]?
    /// true: measured against Vision's person detection; false: only against the foreground subject (which the red
    /// mask overlay itself can pull towards it), so a person should confirm.
    public var onPersonDetected: Bool?
    /// object_mask: a JPEG of the Program Monitor view (file name in .backend/review/media/) — the clean frame when no
    /// mask could be made (for the phone's "tap the performer"), or the tracked mask when it needs the user's eye.
    public var frameImage: String?
    /// object_mask lookOnly: share of the picture the subject fills (0…1); with `onPersonDetected` telling whether
    /// Vision saw a person there or only a foreground object.
    public var subjectShare: Double?
    /// object_mask with `assignTo`: the mask was seen under that effect in Effect Controls after the drag.
    public var maskAssigned: Bool?
    public init(requestId: String, status: Status, detail: String, clickedAt: UIPoint? = nil, maskSeen: Bool? = nil,
                boxBefore: UIRect? = nil, boxAfter: UIRect? = nil, textSeen: Bool? = nil,
                stepsDone: Int? = nil, screenChanged: Bool? = nil,
                tracked: Bool? = nil, trackSec: Double? = nil, trackDataBytes: Int? = nil, onPersonShare: Double? = nil,
                onPersonDetected: Bool? = nil, frameImage: String? = nil) {
        self.requestId = requestId; self.status = status; self.detail = detail; self.clickedAt = clickedAt; self.maskSeen = maskSeen
        self.boxBefore = boxBefore; self.boxAfter = boxAfter; self.textSeen = textSeen
        self.stepsDone = stepsDone; self.screenChanged = screenChanged
        self.tracked = tracked; self.trackSec = trackSec; self.trackDataBytes = trackDataBytes; self.onPersonShare = onPersonShare
        self.onPersonDetected = onPersonDetected
        self.frameImage = frameImage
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

/// One action of Claude's computer toolset (screenshot, left_click, type, key, scroll, zoom, ...), as the backend's
/// step agent passes it on. Coordinates are screen points (the screenshots the Bridge returns are one pixel per point).
public struct ComputerOp: Codable, Equatable, Sendable {
    public var name: String
    public var coordinate: [Double]?
    public var startCoordinate: [Double]?
    public var text: String?
    public var scrollDirection: String?
    public var scrollAmount: Int?
    public var `repeat`: Int?
    public var duration: Double?
    public var region: [Double]?

    public init(name: String, coordinate: [Double]? = nil, startCoordinate: [Double]? = nil, text: String? = nil,
                scrollDirection: String? = nil, scrollAmount: Int? = nil, repeat r: Int? = nil, duration: Double? = nil,
                region: [Double]? = nil) {
        self.name = name; self.coordinate = coordinate; self.startCoordinate = startCoordinate; self.text = text
        self.scrollDirection = scrollDirection; self.scrollAmount = scrollAmount; self.repeat = r; self.duration = duration
        self.region = region
    }

    public static let members: Set<String> = ["screenshot", "zoom", "left_click", "right_click", "double_click", "triple_click",
                                              "left_click_drag", "mouse_move", "left_mouse_down", "left_mouse_up",
                                              "cursor_position", "scroll", "type", "key", "wait"]

    /// Claude names keys like xdotool ("Return", "ctrl+s", "super+z", "Page_Down"); the Bridge's shortcut names are
    /// "return", "cmd+z", "pagedown".
    public static func normalizeKeys(_ spec: String) -> String {
        let alias = ["super": "cmd", "command": "cmd", "meta": "cmd", "control": "ctrl", "option": "alt", "opt": "alt",
                     "enter": "return", "kp_enter": "return", "esc": "escape", "page_up": "pageup", "page_down": "pagedown",
                     "prior": "pageup", "next": "pagedown", "back_space": "backspace", "backspace": "backspace",
                     "minus": "-", "equal": "=", "period": ".", "comma": ",", "slash": "/", "space": "space"]
        return spec.lowercased().split(separator: "+").map { k in alias[String(k)] ?? String(k) }.joined(separator: "+")
    }

    public func refusalReason() -> String? {
        guard Self.members.contains(name) else { return "action \(name) is not used" }
        func point(_ p: [Double]?) -> Bool { p.map { $0.count == 2 && $0.allSatisfy { $0 >= 0 && $0 < 10000 } } ?? false }
        switch name {
        case "left_click", "right_click", "double_click", "triple_click", "scroll":
            if coordinate != nil && !point(coordinate) { return "\(name) outside the screen" }
            if let m = text, !m.isEmpty, m.lowercased().split(separator: "+").contains(where: { !["shift", "ctrl", "alt", "super", "cmd"].contains(String($0)) }) {
                return "\(name) with modifier \(m) is not used"
            }
        case "left_click_drag":
            if !point(coordinate) || !point(startCoordinate) { return "drag without a start and an end point" }
        case "mouse_move":
            if !point(coordinate) { return "mouse_move without a point" }
        case "zoom":
            guard let r = region, r.count == 4, r[2] > r[0], r[3] > r[1] else { return "zoom without a region" }
        case "type":
            guard let t = text, !t.isEmpty, t.count <= 300 else { return "type with no text or too much text" }
            if t.contains(where: { $0.isNewline }) { return "typed text must be one line (press Return with key)" }
        case "key":
            guard let k = text, !k.isEmpty else { return "key without a key" }
            let n = Self.normalizeKeys(k)
            // Esc switches the Bridge's UI assist off; the others close, quit, save, export or minimise.
            if n.split(separator: "+").contains("escape") || ReplayStep.unsafeKeys.contains(n)
                || ["cmd+e", "cmd+shift+e", "cmd+alt+escape", "cmd+h", "cmd+tab", "cmd+space", "cmd+n", "cmd+o"].contains(n) {
                return "key \(k) is never pressed"
            }
            if let r = `repeat`, r < 1 || r > 30 { return "key repeat out of range" }
        case "wait":
            if let d = duration, d < 0 || d > 30 { return "wait longer than 30 s" }
        default: break
        }
        return nil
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

/// Object Mask tracking (live 27.0): Effect Controls › Object Mask (NN) › "Tracker" row has six icon buttons,
/// left to right ◀| (one frame back), ◀ (track backward), ◀▶ (both ways), ▶ (forward), |▶ (one frame forward), 🔧.
/// While it tracks Premiere shows a modal "Tracking…" window; when it ends it writes the tracking data as a new
/// `<uuid>.prmf` in "<project name> Masks/" next to the .prproj (live: 4.3 MB for 13 s, the seed mask ~60–100 KB).
public enum MaskTracking {
    public static func buttonIndex(_ direction: String) -> Int? {
        ["backward": 1, "both": 2, "forward": 3][direction.lowercased()]
    }

    /// Icon spans along a row: runs of columns with ink, joining gaps of up to `mergeGap` columns (a ◀| icon is a
    /// bar and a triangle), dropping runs narrower than `minWidth`.
    public static func iconSpans(ink: [Bool], mergeGap: Int, minWidth: Int) -> [ClosedRange<Int>] {
        var runs: [ClosedRange<Int>] = []
        var start: Int? = nil
        for (i, on) in ink.enumerated() {
            if on, start == nil { start = i }
            if !on, let s = start { runs.append(s...(i - 1)); start = nil }
        }
        if let s = start { runs.append(s...(ink.count - 1)) }
        var merged: [ClosedRange<Int>] = []
        for r in runs {
            if let last = merged.last, r.lowerBound - last.upperBound - 1 <= mergeGap { merged[merged.count - 1] = last.lowerBound...r.upperBound }
            else { merged.append(r) }
        }
        return merged.filter { $0.count >= minWidth }
    }

    /// The Tracker buttons among the spans right of the "Tracker" label: at least five icons, evenly spaced
    /// (centres `minStep`…`maxStep` apart). Returns their centres, or nil when the row does not look like that.
    public static func buttonCenters(_ spans: [ClosedRange<Int>], minStep: Double, maxStep: Double) -> [Double]? {
        let c = spans.map { Double($0.lowerBound + $0.upperBound) / 2 }
        guard c.count >= 5 else { return nil }
        for i in 1..<5 { let d = c[i] - c[i - 1]; if d < minStep || d > maxStep { return nil } }
        return c
    }

    public static func masksFolder(projectPath: String) -> String {
        let url = URL(fileURLWithPath: projectPath)
        return url.deletingLastPathComponent().appendingPathComponent(url.deletingPathExtension().lastPathComponent + " Masks").path
    }

    /// A tracking-data file is far larger than a single-frame seed mask.
    public static func isTrackingData(bytes: Int, seedBytes: Int?) -> Bool {
        bytes >= 300_000 && (seedBytes.map { bytes >= 4 * $0 } ?? true)
    }

    /// Share of the mask outline's box that lies inside the person's box (both in the same coordinates).
    public static func onPersonShare(outline: UIRect, person: UIRect) -> Double {
        let w = min(outline.maxX, person.maxX) - max(outline.x, person.x)
        let h = min(outline.maxY, person.maxY) - max(outline.y, person.y)
        guard w > 0, h > 0, outline.width > 0, outline.height > 0 else { return 0 }
        return (w * h) / (outline.width * outline.height)
    }

    /// The box of the white dotted mask outline in an RGBA buffer, ignoring stray bright pixels (2nd–98th percentile),
    /// normalised 0…1 with a top-left origin; nil when there are too few outline pixels to be an outline.
    public static func outlineBox(rgba: [UInt8], width: Int, height: Int, minPixels: Int = 40) -> UIRect? {
        var xs: [Int] = [], ys: [Int] = []
        for y in 0..<height { for x in 0..<width {
            let i = (y * width + x) * 4
            if rgba[i] > 215 && rgba[i + 1] > 215 && rgba[i + 2] > 215 { xs.append(x); ys.append(y) }
        } }
        guard xs.count >= minPixels else { return nil }
        xs.sort(); ys.sort()
        let lo = xs.count / 50, hi = xs.count - 1 - xs.count / 50
        return UIRect(x: Double(xs[lo]) / Double(width), y: Double(ys[lo]) / Double(height),
                      width: Double(xs[hi] - xs[lo]) / Double(width), height: Double(ys[hi] - ys[lo]) / Double(height))
    }
}

/// Where the Program Monitor draws the picture, read from a screenshot (live 2026-12-10: after the panels were
/// re-docked the saved calibration pointed at the old place; masks were clicked off the picture and words were sized
/// from the wrong boxes). The caller gives the panel's inside (below its tab, above its timecode row) in pixels;
/// the picture is what differs from the panel's flat background there, fitted to the sequence's aspect ratio.
public enum MonitorFind {
    public struct Box: Equatable { public var x: Double, y: Double, w: Double, h: Double }

    /// rgba: top-left origin, 4 bytes per pixel. Returns the picture in pixels, or nil when nothing is drawn.
    public static func picture(rgba: [UInt8], width: Int, height: Int, left: Int, top: Int, right: Int, bottom: Int,
                               aspect: Double?) -> Box? {
        let l = max(0, left), t = max(0, top), r = min(width - 1, right), b = min(height - 1, bottom)
        guard r - l > 20, b - t > 20 else { return nil }
        func px(_ x: Int, _ y: Int) -> (Int, Int, Int) {
            let i = (y * width + x) * 4
            return (Int(rgba[i]), Int(rgba[i + 1]), Int(rgba[i + 2]))
        }
        // the background: the most common colour along the inside's top edge
        var counts: [Int: Int] = [:]
        for x in stride(from: l, through: r, by: 2) { let p = px(x, t + 1); counts[(p.0 << 16) | (p.1 << 8) | p.2, default: 0] += 1 }
        guard let bgKey = counts.max(by: { $0.value < $1.value })?.key else { return nil }
        let bg = ((bgKey >> 16) & 255, (bgKey >> 8) & 255, bgKey & 255)
        func isBg(_ x: Int, _ y: Int) -> Bool {
            let p = px(x, y)
            return abs(p.0 - bg.0) <= 6 && abs(p.1 - bg.1) <= 6 && abs(p.2 - bg.2) <= 6
        }
        // longest run of picture along a line, bridging short stretches that happen to match the background
        func run(_ n: Int, _ at: (Int) -> Bool) -> (Int, Int)? {
            let gap = max(3, n / 25)
            var best: (Int, Int)? = nil, s = -1, lastIn = -1
            for i in 0..<n {
                if !at(i) {
                    if s < 0 { s = i }
                    lastIn = i
                } else if s >= 0 && i - lastIn > gap {
                    if best == nil || lastIn - s > best!.1 - best!.0 { best = (s, lastIn) }
                    s = -1
                }
            }
            if s >= 0, best == nil || lastIn - s > best!.1 - best!.0 { best = (s, lastIn) }
            return best
        }
        var x0 = Int.max, x1 = Int.min, y0 = Int.max, y1 = Int.min
        for f in [0.3, 0.5, 0.7] {
            let y = t + Int(Double(b - t) * f)
            if let (a, c) = run(r - l + 1, { isBg(l + $0, y) }), c - a > 8 { x0 = min(x0, l + a); x1 = max(x1, l + c) }
        }
        guard x1 > x0 else { return nil }
        for f in [0.3, 0.5, 0.7] {
            let x = x0 + Int(Double(x1 - x0) * f)
            if let (a, c) = run(b - t + 1, { isBg(x, t + $0) }), c - a > 8 { y0 = min(y0, t + a); y1 = max(y1, t + c) }
        }
        guard y1 > y0 else { return nil }
        // the Program Monitor at "Fit" fills the panel's width or height; a smaller thing is not the frame (e.g. only
        // a word drawn while the frame itself is as dark as the panel)
        guard Double(x1 - x0) >= 0.5 * Double(r - l) || Double(y1 - y0) >= 0.5 * Double(b - t) else { return nil }
        var box = Box(x: Double(x0), y: Double(y0), w: Double(x1 - x0 + 1), h: Double(y1 - y0 + 1))
        if let a = aspect, a > 0 {
            // dark parts of the picture read as background and only ever shrink it: of the two aspect-correct boxes
            // around the same centre, keep the larger one that still fits inside the panel
            let cx = box.x + box.w / 2, cy = box.y + box.h / 2
            let byH = Box(x: cx - box.h * a / 2, y: box.y, w: box.h * a, h: box.h)
            let byW = Box(x: box.x, y: cy - box.w / a / 2, w: box.w, h: box.w / a)
            func fits(_ q: Box) -> Bool { q.x >= Double(l) - 2 && q.x + q.w <= Double(r) + 2 && q.y >= Double(t) - 2 && q.y + q.h <= Double(b) + 2 }
            let cands = [byH, byW].filter(fits).sorted { $0.w * $0.h > $1.w * $1.h }
            if let c = cands.first { box = c }
        }
        return box
    }
}
