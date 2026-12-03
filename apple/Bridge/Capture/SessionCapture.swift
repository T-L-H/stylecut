import Foundation
import StyleCutKit
import AppKit
import ScreenCaptureKit
import AVFoundation
import ApplicationServices
import Vision

/// Learning Session capture (docs/PLAN.md phase 19): while the editor makes the master edit, record HOW they did it,
/// next to the panel's snapshots (WHAT changed):
///   - a screen video of Premiere's windows only (ScreenCaptureKit, ~10 fps, one file per recording segment);
///   - an input log: clicks, drags, scrolls, keys, each with the UI element under the pointer (Accessibility role,
///     title, description and its parents: menu items, buttons, panel names) — ONLY while Premiere is frontmost.
/// All times are wall-clock ISO-8601 with milliseconds, the same clock the panel's snapshots use.
///
/// Control: the panel writes commands to <root>/.backend/capture/inbox/<id>.json
///   {"command": "start"|"pause"|"resume"|"stop", "sessionId": "...", "dir": "<session folder>"}
/// and reads <root>/.backend/capture/status.json. Files land in <session folder>/capture/.
@MainActor
final class SessionCapture: ObservableObject {
    @Published var state = "idle"          // idle | recording | paused | error
    @Published var detail = ""
    @Published var eventCount = 0

    private let root: URL
    private var timer: Timer?
    private var monitors: [Any] = []
    private var activationObservers: [NSObjectProtocol] = []
    private var sessionId: String?
    private var outDir: URL?
    private var segment = 0
    private var segmentStart = Date()
    private var input: FileHandle?
    private var stream: SCStream?
    private var recording: AnyObject?      // SCRecordingOutput (macOS 15+)
    private var lastMoveLog = Date.distantPast

    init(root: URL) { self.root = root }

    var inbox: URL { root.appendingPathComponent(".backend/capture/inbox") }
    var statusFile: URL { root.appendingPathComponent(".backend/capture/status.json") }

    func start() {
        try? FileManager.default.createDirectory(at: inbox, withIntermediateDirectories: true)
        writeStatus()
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in Task { @MainActor in await self?.poll() } }
    }

    struct Command: Codable { var command: String; var sessionId: String?; var dir: String?; var sequenceNames: [String]? }

    private func poll() async {
        let files = (try? FileManager.default.contentsOfDirectory(at: inbox, includingPropertiesForKeys: nil))?
            .filter { $0.pathExtension == "json" }.sorted { $0.lastPathComponent < $1.lastPathComponent } ?? []
        for f in files {
            defer { try? FileManager.default.removeItem(at: f) }
            guard let d = try? Data(contentsOf: f), let c = try? JSONDecoder().decode(Command.self, from: d) else { continue }
            if let names = c.sequenceNames { Self.sequenceNames = names }
            switch c.command {
            case "start":
                guard let sid = c.sessionId, let dir = c.dir else { continue }
                await stopAll()
                sessionId = sid
                outDir = URL(fileURLWithPath: dir).appendingPathComponent("capture")
                // a session restarted after a panel reload keeps its earlier videos: number on from them
                segment = ((try? FileManager.default.contentsOfDirectory(atPath: outDir!.path)) ?? [])
                    .filter { $0.hasPrefix("screen-") && $0.hasSuffix(".mov") }.count
                await beginSegment()
            case "resume" where state == "paused": await beginSegment()
            case "pause" where state == "recording": await endSegment(); state = "paused"
            case "stop": await stopAll()
            default: break
            }
            writeStatus()
        }
    }

    // MARK: segments

    private func beginSegment() async {
        guard let outDir else { return }
        try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        segment += 1
        segmentStart = Date()
        let inputURL = outDir.appendingPathComponent("input.jsonl")
        if !FileManager.default.fileExists(atPath: inputURL.path) { FileManager.default.createFile(atPath: inputURL.path, contents: nil) }
        input = try? FileHandle(forWritingTo: inputURL)
        input?.seekToEndOfFile()
        let video = await startVideo(to: outDir.appendingPathComponent(String(format: "screen-%03d.mov", segment)))
        log(["type": "segment_start", "segment": segment, "video": video ?? NSNull(),
             "screen": screenInfo()])
        startInput()
        state = "recording"
        detail = video == nil ? "recording input only (no screen video: \(lastVideoError))" : "recording"
    }

    private func endSegment() async {
        stopInput()
        await stopVideo()
        log(["type": "segment_end", "segment": segment])
        try? input?.close()
        input = nil
    }

    private func stopAll() async {
        if state == "recording" { await endSegment() }
        if let outDir, let sessionId {
            let meta: [String: Any] = ["sessionId": sessionId, "segments": segment, "stoppedAt": Self.iso(Date()),
                                       "events": eventCount, "note": "input.jsonl + screen-NNN.mov; times are wall-clock ISO-8601"]
            if let d = try? JSONSerialization.data(withJSONObject: meta, options: [.prettyPrinted, .sortedKeys]) {
                try? d.write(to: outDir.appendingPathComponent("capture.json"))
            }
        }
        state = "idle"
        detail = sessionId.map { "stopped (session \($0.prefix(8)))" } ?? ""
    }

    // MARK: screen video (Premiere's windows only)

    private var lastVideoError = ""

    private func startVideo(to url: URL) async -> String? {
        guard #available(macOS 15.0, *) else { lastVideoError = "needs macOS 15"; return nil }
        guard CGPreflightScreenCaptureAccess() else { lastVideoError = "Screen Recording permission not granted"; return nil }
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
            guard let display = content.displays.first else { lastVideoError = "no display"; return nil }
            guard let pid = Self.premiere()?.processIdentifier else { lastVideoError = "Premiere Pro is not running"; return nil }
            // Matched by process (live 27.0: the app is "Adobe Premiere", com.adobe.PremierePro.27; never the Beta).
            let apps = content.applications.filter { $0.processID == pid }
            let windows = content.windows.filter { $0.owningApplication?.processID == pid }
            let filter: SCContentFilter
            if !apps.isEmpty { filter = SCContentFilter(display: display, including: apps, exceptingWindows: []) }
            else if !windows.isEmpty { filter = SCContentFilter(display: display, including: windows) }
            else { lastVideoError = "no Premiere windows found (\(content.applications.count) apps listed)"; return nil }
            let cfg = SCStreamConfiguration()
            cfg.width = display.width            // points, not Retina pixels: readable and small
            cfg.height = display.height
            cfg.minimumFrameInterval = CMTime(value: 1, timescale: 10)
            cfg.showsCursor = true
            cfg.capturesAudio = false
            let s = SCStream(filter: filter, configuration: cfg, delegate: nil)
            let rc = SCRecordingOutputConfiguration()
            rc.outputURL = url
            rc.outputFileType = .mov
            rc.videoCodecType = .h264
            let out = SCRecordingOutput(configuration: rc, delegate: RecordingDelegate.shared)
            try s.addRecordingOutput(out)
            try await s.startCapture()
            stream = s
            recording = out
            return url.lastPathComponent
        } catch {
            lastVideoError = error.localizedDescription
            return nil
        }
    }

    private func stopVideo() async {
        if let s = stream { try? await s.stopCapture() }
        stream = nil
        recording = nil
    }

    // MARK: input log (only while Premiere is frontmost)

    private func startInput() {
        stopInput()
        let mask: NSEvent.EventTypeMask = [.leftMouseDown, .leftMouseUp, .rightMouseDown, .otherMouseDown,
                                           .leftMouseDragged, .scrollWheel, .keyDown, .flagsChanged]
        if let m = NSEvent.addGlobalMonitorForEvents(matching: mask, handler: { [weak self] e in
            let snapshot = EventSnapshot(e)
            Task { @MainActor in self?.record(snapshot) }
        }) { monitors.append(m) }
        let nc = NSWorkspace.shared.notificationCenter
        for name in [NSWorkspace.didActivateApplicationNotification, NSWorkspace.didDeactivateApplicationNotification] {
            activationObservers.append(nc.addObserver(forName: name, object: nil, queue: .main) { [weak self] n in
                let app = n.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
                let active = name == NSWorkspace.didActivateApplicationNotification
                let isPremiere = Self.isPremiere(app)
                Task { @MainActor in if isPremiere { self?.log(["type": active ? "premiere_active" : "premiere_inactive"]) } }
            })
        }
    }

    private func stopInput() {
        for m in monitors { NSEvent.removeMonitor(m) }
        monitors = []
        for o in activationObservers { NSWorkspace.shared.notificationCenter.removeObserver(o) }
        activationObservers = []
    }

    /// The parts of an NSEvent we keep (NSEvent itself must not cross into the main-actor task).
    struct EventSnapshot: Sendable {
        let type: NSEvent.EventType
        let location: CGPoint       // bottom-left origin, points
        let clickCount: Int
        let keyCode: UInt16
        let characters: String?
        let flags: UInt
        let scrollX: Double, scrollY: Double
        init(_ e: NSEvent) {
            type = e.type
            location = NSEvent.mouseLocation
            clickCount = [.leftMouseDown, .leftMouseUp, .rightMouseDown, .otherMouseDown].contains(e.type) ? e.clickCount : 0
            keyCode = [.keyDown, .flagsChanged].contains(e.type) ? e.keyCode : 0
            characters = e.type == .keyDown ? e.charactersIgnoringModifiers : nil
            flags = e.modifierFlags.intersection(.deviceIndependentFlagsMask).rawValue
            scrollX = e.type == .scrollWheel ? Double(e.scrollingDeltaX) : 0
            scrollY = e.type == .scrollWheel ? Double(e.scrollingDeltaY) : 0
        }
    }

    private func record(_ e: EventSnapshot) {
        guard state == "recording", !UIAssistRunner.acting else { return }
        let h0 = NSScreen.screens.first?.frame.height ?? 0
        let at = CGPoint(x: e.location.x, y: h0 - e.location.y)
        // Live: the click that brings Premiere to the front arrives while another app is still frontmost; it counts
        // when the element under the pointer belongs to Premiere.
        let isClick = [.leftMouseDown, .rightMouseDown, .otherMouseDown, .leftMouseUp].contains(e.type)
        guard Self.isPremiere(NSWorkspace.shared.frontmostApplication) || (isClick && Self.pidAt(at) == Self.premiere()?.processIdentifier)
        else { return }
        // drags and scrolls: at most 10 per second
        if e.type == .leftMouseDragged || e.type == .scrollWheel {
            guard Date().timeIntervalSince(lastMoveLog) > 0.1 else { return }
            lastMoveLog = Date()
        }
        let h = NSScreen.screens.first?.frame.height ?? 0
        let pt = CGPoint(x: e.location.x, y: h - e.location.y)     // top-left origin, as CGEvent and the video
        var row: [String: Any] = ["type": Self.name(e.type), "x": round(pt.x), "y": round(pt.y), "mods": Self.mods(e.flags)]
        if e.clickCount > 0 { row["clicks"] = e.clickCount }
        if e.type == .scrollWheel { row["dx"] = e.scrollX; row["dy"] = e.scrollY }
        if e.type == .keyDown || e.type == .flagsChanged {
            row["keyCode"] = Int(e.keyCode)
            // never log what is typed into a password field
            if e.type == .keyDown, Self.focusedIsSecure() { row["key"] = "•" } else if let c = e.characters { row["key"] = c }
        }
        var clickId: String? = nil
        if [.leftMouseDown, .rightMouseDown, .otherMouseDown].contains(e.type) {
            row["element"] = Self.element(at: pt)
            // a click in the Program Monitor's view (calibrated in UI Assist): where in the picture, as fractions of
            // the view, so a recipe can click the same spot of the picture again whatever the screen layout
            if let v = UIAssistRunner.loadMonitorRect(), v.contains(UIPoint(x: pt.x, y: pt.y)) {
                row["monitorNorm"] = [(pt.x - v.x) / v.width, (pt.y - v.y) / v.height]
            }
            row["window"] = Self.focusedWindowTitle() ?? NSNull()
            clickId = UUID().uuidString
            row["cid"] = clickId
        }
        log(row)
        eventCount += 1
        // Premiere's panels are opaque to Accessibility (live: "AXUnknown TopLevelWindow"), so read the screen around
        // the click: the panel it is in (its tab label) and the text under/next to the pointer. Written as a separate
        // row, joined by `cid`, so logging never waits for text recognition.
        // a menu item names itself through Accessibility: no need to read the screen
        let isMenu = ((row["element"] as? [String: Any])?["role"] as? String)?.hasPrefix("AXMenu") ?? false
        if let cid = clickId, !isMenu {
            let seg = segment
            Task { @MainActor in
                guard let ctx = await Self.clickContext(at: pt) else { return }
                self.log(["type": "click_context", "cid": cid, "panel": ctx.panel ?? NSNull(), "near": ctx.near ?? NSNull(), "tabRow": ctx.tabRow, "tracker": ctx.tracker ?? NSNull(), "ofSeg": seg])
            }
        }
    }

    // MARK: Accessibility: what is under the pointer

    static func element(at p: CGPoint) -> [String: Any] {
        var el: AXUIElement?
        guard AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(p.x), Float(p.y), &el) == .success, let e = el else {
            return [:]
        }
        func s(_ x: AXUIElement, _ a: String) -> String? {
            var v: AnyObject?
            guard AXUIElementCopyAttributeValue(x, a as CFString, &v) == .success, let str = v as? String, !str.isEmpty else { return nil }
            return String(str.prefix(80))
        }
        var out: [String: Any] = [:]
        out["role"] = s(e, kAXRoleAttribute) ?? NSNull()
        out["title"] = s(e, kAXTitleAttribute) ?? NSNull()
        out["desc"] = s(e, kAXDescriptionAttribute) ?? NSNull()
        out["help"] = s(e, kAXHelpAttribute) ?? NSNull()
        // up to 4 ancestors' titles/roles: menu → menu bar item, button → panel …
        var path: [String] = []
        var cur = e
        for _ in 0..<4 {
            var parent: AnyObject?
            guard AXUIElementCopyAttributeValue(cur, kAXParentAttribute as CFString, &parent) == .success, let pe = parent else { break }
            let pel = pe as! AXUIElement
            path.append([s(pel, kAXRoleAttribute), s(pel, kAXTitleAttribute) ?? s(pel, kAXDescriptionAttribute)].compactMap { $0 }.joined(separator: ":"))
            cur = pel
        }
        out["ancestors"] = path
        return out
    }

    static func pidAt(_ p: CGPoint) -> pid_t? {
        var el: AXUIElement?
        guard AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(p.x), Float(p.y), &el) == .success, let e = el else { return nil }
        var pid: pid_t = 0
        return AXUIElementGetPid(e, &pid) == .success ? pid : nil
    }

    static func focusedWindowTitle() -> String? {
        guard let app = NSWorkspace.shared.frontmostApplication else { return nil }
        var w: AnyObject?
        guard AXUIElementCopyAttributeValue(AXUIElementCreateApplication(app.processIdentifier), kAXFocusedWindowAttribute as CFString, &w) == .success,
              let win = w else { return nil }
        var t: AnyObject?
        AXUIElementCopyAttributeValue(win as! AXUIElement, kAXTitleAttribute as CFString, &t)
        return t as? String
    }

    static func focusedIsSecure() -> Bool {
        var f: AnyObject?
        guard AXUIElementCopyAttributeValue(AXUIElementCreateSystemWide(), kAXFocusedUIElementAttribute as CFString, &f) == .success,
              let fe = f else { return false }
        var role: AnyObject?
        var sub: AnyObject?
        AXUIElementCopyAttributeValue(fe as! AXUIElement, kAXRoleAttribute as CFString, &role)
        AXUIElementCopyAttributeValue(fe as! AXUIElement, kAXSubroleAttribute as CFString, &sub)
        return (sub as? String) == (kAXSecureTextFieldSubrole as String) || (role as? String) == "AXSecureTextField"
    }

    // MARK: click context (on-device text recognition)

    /// The project's sequence names (sent by the panel with "start"): a Timeline panel's tab shows its sequence's name.
    static var sequenceNames: [String] = []

    struct ClickContext { var panel: String?; var near: String?; var tabRow: [String] = []; var tracker: String? = nil }

    static func clickContext(at p: CGPoint) async -> ClickContext? {
        guard let shot = await screen() else { return nil }
        let (img, frame) = shot
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .fast
        req.usesLanguageCorrection = false
        guard (try? VNImageRequestHandler(cgImage: img).perform([req])) != nil else { return nil }
        // text boxes in screen points, top-left origin
        let lines: [(String, CGRect)] = (req.results ?? []).compactMap { o in
            guard let s = o.topCandidates(1).first?.string else { return nil }
            let b = o.boundingBox
            return (s, CGRect(x: frame.minX + b.minX * frame.width, y: frame.minY + (1 - b.maxY) * frame.height,
                              width: b.width * frame.width, height: b.height * frame.height))
        }
        // the text under the pointer, else the closest one within 40 pt
        let near = lines.min { a, b in dist(p, a.1) < dist(p, b.1) }.flatMap { dist(p, $0.1) <= 40 ? String($0.0.prefix(60)) : nil }
        // the panel: the nearest known panel tab label above the click, starting left of it (tabs sit top-left)
        let labels = PanelLocator.joinRows(lines).flatMap { PanelLocator.labels(text: $0.0, rect: $0.1, sequenceNames: sequenceNames) }
        // the raw text of the nearest row of tab labels above the click (kept for diagnosing panel names)
        let above = lines.filter { $0.1.minY <= p.y && p.y - $0.1.maxY < 600 && abs($0.1.minX - p.x) < 500 }
        let rowY = above.filter { PanelLocator.labels(text: $0.0, rect: $0.1, sequenceNames: sequenceNames).count > 0 }.map(\.1.minY).max()
        let tabRow = rowY.map { y in above.filter { abs($0.1.minY - y) < 8 }.sorted { $0.1.minX < $1.1.minX }.map { String($0.0.prefix(60)) } } ?? []
        // A click on the Object Mask "Tracker" row's icon buttons (no text under them): which button it was.
        var tracker: String? = nil
        for o in req.results ?? [] {
            guard let c = o.topCandidates(1).first, let r = c.string.range(of: "Tracker"),
                  let wb = try? c.boundingBox(for: r)?.boundingBox else { continue }
            let midY = frame.minY + (1 - wb.midY) * frame.height, right = frame.minX + wb.maxX * frame.width
            guard abs(midY - p.y) < 10, p.x > right, p.x - right < 230,
                  let centers = UIAssistRunner.trackerButtonCenters(image: img, frame: frame, wordBox: wb) else { continue }
            if let i = centers.indices.min(by: { abs(centers[$0].x - p.x) < abs(centers[$1].x - p.x) }), abs(centers[i].x - p.x) < 12 {
                tracker = UIAssistRunner.trackerButtonNames[i]
            }
        }
        return ClickContext(panel: PanelLocator.panel(at: p, labels: labels), near: near, tabRow: tabRow, tracker: tracker)
    }

    static func dist(_ p: CGPoint, _ r: CGRect) -> CGFloat {
        let dx = max(r.minX - p.x, 0, p.x - r.maxX), dy = max(r.minY - p.y, 0, p.y - r.maxY)
        return (dx * dx + dy * dy).squareRoot()
    }

    static func screen() async -> (CGImage, CGRect)? {
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
            guard let display = content.displays.first else { return nil }
            let cfg = SCStreamConfiguration()
            cfg.width = display.width * 2
            cfg.height = display.height * 2
            let img = try await SCScreenshotManager.captureImage(contentFilter: SCContentFilter(display: display, excludingWindows: []), configuration: cfg)
            return (img, CGRect(x: 0, y: 0, width: display.width, height: display.height))
        } catch { return nil }
    }

    // MARK: helpers

    /// Premiere Pro itself (com.adobe.PremierePro.<version>), never Premiere Pro (Beta): the user keeps original
    /// projects open in the Beta, and nothing of StyleCut may act on or record it.
    static func isPremiere(_ app: NSRunningApplication?) -> Bool {
        guard let id = app?.bundleIdentifier, id.hasPrefix("com.adobe.PremierePro.") else { return false }
        return !id.lowercased().contains("beta")
    }

    static func premiere() -> NSRunningApplication? {
        NSWorkspace.shared.runningApplications.filter { isPremiere($0) }
            .max { ($0.bundleIdentifier ?? "") < ($1.bundleIdentifier ?? "") }
    }

    static func name(_ t: NSEvent.EventType) -> String {
        switch t {
        case .leftMouseDown: return "mouse_down"
        case .leftMouseUp: return "mouse_up"
        case .rightMouseDown: return "right_down"
        case .otherMouseDown: return "other_down"
        case .leftMouseDragged: return "drag"
        case .scrollWheel: return "scroll"
        case .keyDown: return "key"
        case .flagsChanged: return "modifiers"
        default: return "other"
        }
    }

    static func mods(_ raw: UInt) -> [String] {
        let f = NSEvent.ModifierFlags(rawValue: raw)
        var out: [String] = []
        if f.contains(.command) { out.append("cmd") }
        if f.contains(.shift) { out.append("shift") }
        if f.contains(.option) { out.append("opt") }
        if f.contains(.control) { out.append("ctrl") }
        return out
    }

    private func screenInfo() -> [String: Any] {
        let f = NSScreen.screens.first?.frame ?? .zero
        return ["width": f.width, "height": f.height, "scale": NSScreen.screens.first?.backingScaleFactor ?? 1]
    }

    private static let isoFormatter: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()
    static func iso(_ d: Date) -> String { isoFormatter.string(from: d) }

    private func log(_ row: [String: Any]) {
        var r = row
        let now = Date()
        r["t"] = Self.iso(now)
        r["seg"] = segment
        r["tSeg"] = (now.timeIntervalSince(segmentStart) * 1000).rounded() / 1000   // seconds into this segment's video
        guard let d = try? JSONSerialization.data(withJSONObject: r, options: [.sortedKeys]) else { return }
        input?.write(d + Data("\n".utf8))
    }

    private func writeStatus() {
        let s: [String: Any] = ["state": state, "detail": detail, "sessionId": sessionId ?? NSNull(), "events": eventCount,
                                "segment": segment, "updatedAt": Self.iso(Date())]
        if let d = try? JSONSerialization.data(withJSONObject: s, options: [.sortedKeys]) {
            try? FileManager.default.createDirectory(at: statusFile.deletingLastPathComponent(), withIntermediateDirectories: true)
            try? d.write(to: statusFile, options: .atomic)
        }
    }
}

@available(macOS 15.0, *)
final class RecordingDelegate: NSObject, SCRecordingOutputDelegate {
    static let shared = RecordingDelegate()
}
