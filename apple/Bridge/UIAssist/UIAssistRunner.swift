import Foundation
import AppKit
import Vision
import ScreenCaptureKit
import ApplicationServices
import StyleCutKit

/// UI assist runner (docs/PLAN.md phase 16). Reads requests from <root>/.backend/uiassist/inbox, acts on
/// Premiere's on-screen UI, writes results to outbox. The panel verifies every result through the API.
///
/// Deliberately conservative: anything it cannot see or is unsure about returns `needs_user` instead of
/// guessing. Things that vary by Premiere version/setup are user settings, not assumptions:
///   - Object Mask tool keyboard shortcut (`objectMaskShortcut`)
///   - Program Monitor video area (calibrated once by clicking its top-left and bottom-right corners)
@MainActor
final class UIAssistRunner: ObservableObject {
    @Published var enabled = UserDefaults.standard.bool(forKey: "uiAssistEnabled") { didSet { UserDefaults.standard.set(enabled, forKey: "uiAssistEnabled") } }
    @Published var objectMaskShortcut = UserDefaults.standard.string(forKey: "objectMaskShortcut") ?? "" {
        didSet { UserDefaults.standard.set(objectMaskShortcut, forKey: "objectMaskShortcut") }
    }
    @Published var monitorView: UIRect? = UIAssistRunner.loadMonitorRect()
    @Published var status = "Idle"
    @Published var calibrating = false

    private let root: URL
    private var timer: Timer?
    private var calibrationClicks: [UIPoint] = []
    private var calibrationMonitor: Any?

    init(root: URL) { self.root = root }

    var inbox: URL { root.appendingPathComponent(".backend/uiassist/inbox") }
    var outbox: URL { root.appendingPathComponent(".backend/uiassist/outbox") }

    /// The calibrated Program Monitor view of a capture as a JPEG in .backend/review/media/<name>.jpg; returns the file name.
    func saveMonitorJPEG(_ shot: Shot, view: UIRect, name: String) -> String? {
        guard let img = Self.crop(shot, to: view) else { return nil }
        let store = ReviewStore(root: root)
        try? store.prepare()
        let file = name + ".jpg"
        guard let dest = CGImageDestinationCreateWithURL(store.media.appendingPathComponent(file) as CFURL, "public.jpeg" as CFString, 1, nil)
        else { return nil }
        CGImageDestinationAddImage(dest, img, [kCGImageDestinationLossyCompressionQuality: 0.8] as CFDictionary)
        return CGImageDestinationFinalize(dest) ? file : nil
    }

    /// Saves a screen capture next to the results for diagnosis (.backend/uiassist/debug/<name>.png); returns its path.
    func saveDebug(_ image: CGImage, name: String) -> String? {
        let dir = root.appendingPathComponent(".backend/uiassist/debug")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let url = dir.appendingPathComponent(name + ".png")
        guard let dest = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil) else { return nil }
        CGImageDestinationAddImage(dest, image, nil)
        return CGImageDestinationFinalize(dest) ? url.path : nil
    }

    private var escMonitor: Any?
    /// Esc anywhere aborts: the assist is switched off until the user enables it again. Watched only while the Bridge
    /// is acting in Premiere: a global key monitor left on all the time stopped macOS from delivering any clicks or
    /// key presses to the Bridge's own window (live 2026-12-03: the whole window, even its close button, ignored clicks).
    private func watchEsc(_ on: Bool) {
        if let m = escMonitor { NSEvent.removeMonitor(m); escMonitor = nil }
        guard on else { return }
        escMonitor = NSEvent.addGlobalMonitorForEvents(matching: .keyDown) { [weak self] e in
            if e.keyCode == 53 { Task { @MainActor in self?.enabled = false; self?.status = "Stopped (Esc)" } }
        }
    }
    /// True while the Bridge itself clicks/types in Premiere: the session capture must not log those as the editor's.
    static var acting = false

    func start() {
        try? FileManager.default.createDirectory(at: inbox, withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: outbox, withIntermediateDirectories: true)
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in Task { @MainActor in await self?.poll() } }
        heartbeatTimer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in Task { @MainActor in await self?.heartbeat() } }
    }

    // MARK: heartbeat for the supervisor (docs/SUPERVISOR.md)

    /// The request being handled now (nil when idle): the supervisor tells "working on a slow step" from "stuck".
    private var current: (requestId: String, action: String, slotId: String, since: Date)?
    private var heartbeatTimer: Timer?
    private var lastLiveShot = Date.distantPast
    var uiassistDir: URL { root.appendingPathComponent(".backend/uiassist") }

    /// Every 2 s: .backend/uiassist/bridge.json says the Bridge is alive and what it is doing. While a run is on
    /// (a request queued or handled, or the panel's run.json changed in the last 10 min) it also saves the whole screen
    /// to live/screen.jpg every 20 s, so the supervisor sees what a person watching would see.
    private func heartbeat() async {
        let fm = FileManager.default
        let queued = ((try? fm.contentsOfDirectory(at: inbox, includingPropertiesForKeys: nil)) ?? []).filter { $0.pathExtension == "json" }
        let iso = ISO8601DateFormatter()
        var hb: [String: Any] = [
            "pid": Int(ProcessInfo.processInfo.processIdentifier), "at": iso.string(from: Date()), "enabled": enabled,
            "calibrating": calibrating, "accessibility": accessibilityGranted, "screenRecording": screenRecordingGranted,
            "frontApp": NSWorkspace.shared.frontmostApplication?.localizedName ?? "", "status": status,
            "queued": queued.map { $0.lastPathComponent }.sorted(),
        ]
        if let c = current {
            hb["acting"] = ["requestId": c.requestId, "action": c.action, "slotId": c.slotId, "since": iso.string(from: c.since)]
        }
        let runFile = uiassistDir.appendingPathComponent("run.json")
        let runChanged = (try? fm.attributesOfItem(atPath: runFile.path)[.modificationDate] as? Date) ?? .distantPast
        let runOn = current != nil || !queued.isEmpty || Date().timeIntervalSince(runChanged) < 600
        if runOn, screenRecordingGranted, Date().timeIntervalSince(lastLiveShot) >= 20, let shot = await captureScreen() {
            lastLiveShot = Date()
            let dir = uiassistDir.appendingPathComponent("live")
            try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
            if saveLiveJPEG(shot.image, to: dir.appendingPathComponent("screen.jpg")) { hb["screenAt"] = iso.string(from: lastLiveShot) }
        }
        if let d = try? JSONSerialization.data(withJSONObject: hb, options: [.sortedKeys]) {
            try? d.write(to: uiassistDir.appendingPathComponent("bridge.json"), options: .atomic)
        }
        if current == nil { await runMaintenance() }
    }

    // MARK: crash recovery jobs for the supervisor (docs/SUPERVISOR.md)

    /// The supervisor writes .backend/uiassist/maintenance/<id>.json {"id", "action"}; the Bridge answers in
    /// <id>.result.json {"id", "ok", "detail"}. Actions: dismiss_crash_report, dismiss_startup_dialogs, load_panel,
    /// dock_panel. Only these buttons are ever pressed: "Don't Send" (Adobe's crash reporter: reports are never sent),
    /// "Ignore" (macOS's "quit unexpectedly"), "OK" (Premiere's notices), "Load" (UXP Developer Tools).
    private func runMaintenance() async {
        let dir = uiassistDir.appendingPathComponent("maintenance")
        let fm = FileManager.default
        guard let f = ((try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? [])
            .filter({ $0.pathExtension == "json" && !$0.lastPathComponent.hasSuffix(".result.json") })
            .sorted(by: { $0.lastPathComponent < $1.lastPathComponent }).first else { return }
        let obj = (try? JSONSerialization.jsonObject(with: Data(contentsOf: f))) as? [String: Any] ?? [:]
        try? fm.removeItem(at: f)
        let id = obj["id"] as? String ?? f.deletingPathExtension().lastPathComponent
        let action = obj["action"] as? String ?? ""
        current = (id, "maintenance:" + action, "", Date())
        Self.acting = true
        defer { current = nil; Self.acting = false }
        var ok = false, detail = ""
        switch action {
        case "dismiss_crash_report": (ok, detail) = dismissCrashReports()
        case "dismiss_startup_dialogs": (ok, detail) = dismissStartupDialogs()
        case "load_panel": (ok, detail) = await loadPanel()
        case "dock_panel": (ok, detail) = await dockPanel()
        default: detail = "unknown action \(action)"
        }
        status = "recovery \(action): \(ok ? "done" : "not done") — \(detail)"
        let out: [String: Any] = ["id": id, "action": action, "ok": ok, "detail": detail]
        if let d = try? JSONSerialization.data(withJSONObject: out) {
            try? d.write(to: dir.appendingPathComponent("\(id).result.json"), options: .atomic)
        }
    }

    private static func norm(_ s: String) -> String { s.replacingOccurrences(of: "\u{2019}", with: "'").lowercased() }

    /// Presses the first button titled one of `names` in any window of `app`; returns what was pressed and the titles seen.
    private static func pressAny(_ names: [String], in app: NSRunningApplication, depth: Int = 10) -> (pressed: String?, seen: [String]) {
        let ax = AXUIElementCreateApplication(app.processIdentifier)
        var seen: [String] = []
        for w in (Input.attr(ax, kAXWindowsAttribute as String) as? [AXUIElement]) ?? [] {
            for b in Input.descendants(of: w, role: kAXButtonRole as String, depth: depth) {
                let t = Input.title(b)
                if !t.isEmpty { seen.append(t) }
                if names.map(norm).contains(norm(t)), AXUIElementPerformAction(b, kAXPressAction as CFString) == .success {
                    return (t, seen)
                }
            }
        }
        return (nil, seen)
    }

    private func dismissCrashReports() -> (Bool, String) {
        var done: [String] = []
        for app in NSWorkspace.shared.runningApplications {
            let id = app.bundleIdentifier ?? "", name = app.localizedName ?? ""
            let path = app.bundleURL?.path ?? ""
            // Adobe's crash dialog for Premiere Pro 2027 only (not the Beta's, not Adobe's windowless crash helpers)
            if path.hasSuffix("Adobe Premiere Pro 2027.app/Contents/AdobeCrashReport.app") || path.hasSuffix("Adobe Crash Reporter.app") {
                let r = Self.pressAny(["Don't Send", "Don't send"], in: app)
                done.append("\(name): \(r.pressed ?? "no Don't Send button (saw \(r.seen.joined(separator: ", ")))")")
            } else if id == "com.apple.ProblemReporter" || id == "com.apple.CrashReporter" {
                // macOS's "quit unexpectedly": "Ignore", or "OK" (live: Hide Details, OK, Reopen); never "Report…"
                let r = Self.pressAny(["Ignore", "OK"], in: app)
                done.append("\(name): \(r.pressed ?? "no Ignore/OK button (saw \(r.seen.joined(separator: ", ")))")")
            }
        }
        return (!done.isEmpty && !done.contains { $0.contains(": no ") }, done.isEmpty ? "no crash reporter open" : done.joined(separator: "; "))
    }

    private func dismissStartupDialogs() -> (Bool, String) {
        guard let app = premiereApp() else { return (false, "Premiere is not running") }
        var pressed: [String] = []
        for _ in 0..<4 {
            let r = Self.pressAny(["OK"], in: app)
            guard let p = r.pressed else { break }
            pressed.append(p)
        }
        return (true, pressed.isEmpty ? "no notice open" : "pressed \(pressed.joined(separator: ", "))")
    }

    private func loadPanel() async -> (Bool, String) {
        let bid = "com.adobe.uxp.devtools.app"
        var app = NSWorkspace.shared.runningApplications.first { $0.bundleIdentifier == bid }
        if app == nil, let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bid) {
            _ = try? await NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration())
            for _ in 0..<20 where app == nil {
                try? await Task.sleep(nanoseconds: 500_000_000)
                app = NSWorkspace.shared.runningApplications.first { $0.bundleIdentifier == bid }
            }
            try? await Task.sleep(nanoseconds: 4_000_000_000)
        }
        guard let udt = app else { return (false, "UXP Developer Tools is not installed") }
        // an Electron app: its controls reach Accessibility only once asked for (AXManualAccessibility), and deep
        let udtAX = AXUIElementCreateApplication(udt.processIdentifier)
        AXUIElementSetAttributeValue(udtAX, "AXManualAccessibility" as CFString, kCFBooleanTrue)
        AXUIElementSetAttributeValue(udtAX, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
        try? await Task.sleep(nanoseconds: 1_500_000_000)
        var lastSeen: [String] = []
        for _ in 0..<10 {
            let r = Self.pressAny(["Load"], in: udt, depth: 30)
            lastSeen = r.seen
            if r.pressed != nil {
                try? await Task.sleep(nanoseconds: 6_000_000_000)
                return (true, "pressed Load in UXP Developer Tools")
            }
            if r.seen.contains("Unload") { return (true, "the panel is already loaded") }
            try? await Task.sleep(nanoseconds: 1_000_000_000)
        }
        let wins = (Input.attr(udtAX, kAXWindowsAttribute as String) as? [AXUIElement])?.count ?? -1
        return (false, "no Load button in UXP Developer Tools (\(wins) window(s); saw \(lastSeen.prefix(12).joined(separator: ", ")))")
    }

    /// A freshly loaded panel floats over Effect Controls (where masks are moved onto Opacity): dock it as a tab next
    /// to Properties, as the editor's layout has it. Found by reading the screen; nothing is dragged if it is docked.
    private func dockPanel() async -> (Bool, String) {
        guard let app = premiereApp() else { return (false, "Premiere is not running") }
        guard await Input.bringToFront(app) else { return (false, "Premiere did not come to the front") }
        try? await Task.sleep(nanoseconds: 600_000_000)
        guard let shot = await captureScreen() else { return (false, "no screen capture") }
        let texts = Self.allText(in: shot)
        guard let props = texts.filter({ $0.text.hasPrefix("Properties") && $0.rect.minY < shot.frame.height / 2 }).min(by: { $0.rect.minY < $1.rect.minY }) else {
            return (false, "the Properties panel is not on screen (read: \(texts.prefix(25).map { $0.text }.joined(separator: " | ")))")
        }
        let tabs = texts.filter { $0.text.hasPrefix("StyleCut") && $0.rect.minY < shot.frame.height / 2 }
        // Docked: the panel's own "StyleCut" heading sits in the Properties column, just under its tab (live: the small
        // underlined tab itself is not read, the bold heading is)
        let inColumn = { (t: (text: String, rect: CGRect)) in abs(t.rect.minX - props.rect.minX) < 60 && t.rect.minY - props.rect.minY > 0 && t.rect.minY - props.rect.minY < 120 }
        if tabs.contains(where: inColumn) {
            return (true, "already docked next to Properties")
        }
        guard let tab = tabs.min(by: { $0.rect.minY < $1.rect.minY }) else { return (false, "the StyleCut panel is not on screen") }
        let to = UIPoint(x: props.rect.minX + 200, y: props.rect.midY + 250)
        Input.drag(from: UIPoint(x: tab.rect.midX, y: tab.rect.midY), to: to)
        // live: Premiere redraws its panels for a moment after the drop; look a few times
        for _ in 0..<4 {
            try? await Task.sleep(nanoseconds: 1_500_000_000)
            guard let after = await captureScreen() else { continue }
            if Self.allText(in: after).filter({ $0.text.hasPrefix("StyleCut") })
                .contains(where: inColumn) {
                return (true, "docked next to Properties")
            }
        }
        let r = { (c: CGRect) in "(\(Int(c.minX)),\(Int(c.minY)) \(Int(c.width))×\(Int(c.height)))" }
        return (false, "dragged the panel but it is not docked next to Properties (Properties \(r(props.rect)); StyleCut texts: \(tabs.map { "\($0.text) \(r($0.rect))" }.joined(separator: ", ")))")
    }

    /// The screen at most 1600 px wide as a JPEG (enough to read Premiere's panels; small enough to send to the AI).
    private func saveLiveJPEG(_ image: CGImage, to url: URL) -> Bool {
        let w = min(1600, image.width), h = image.height * w / max(1, image.width)
        guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return false }
        ctx.interpolationQuality = .high
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
        guard let small = ctx.makeImage(),
              let dest = CGImageDestinationCreateWithURL(url as CFURL, "public.jpeg" as CFString, 1, nil) else { return false }
        CGImageDestinationAddImage(dest, small, [kCGImageDestinationLossyCompressionQuality: 0.7] as CFDictionary)
        return CGImageDestinationFinalize(dest)
    }

    // MARK: permissions

    var hasAccessibility: Bool { AXIsProcessTrusted() }

    func requestAccessibility() {
        let opts = [kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String: true] as CFDictionary
        _ = AXIsProcessTrustedWithOptions(opts)
    }

    // MARK: calibration — the user clicks the Program Monitor video's top-left, then bottom-right corner

    func beginCalibration() {
        calibrationClicks = []
        calibrating = true
        status = "Click the TOP-LEFT corner of the video in Premiere's Program Monitor…"
        calibrationMonitor = NSEvent.addGlobalMonitorForEvents(matching: .leftMouseDown) { [weak self] _ in
            let p = NSEvent.mouseLocation   // bottom-left origin, points
            Task { @MainActor in self?.calibrationClick(UIPoint(x: p.x, y: p.y)) }
        }
    }

    private func calibrationClick(_ p: UIPoint) {
        calibrationClicks.append(p)
        if calibrationClicks.count == 1 { status = "Now click the BOTTOM-RIGHT corner of the video…"; return }
        if let m = calibrationMonitor { NSEvent.removeMonitor(m) }
        calibrating = false
        let a = calibrationClicks[0], b = calibrationClicks[1]
        // store in top-left-origin screen coordinates (CGEvent space)
        let h = NSScreen.screens.first?.frame.height ?? 0
        let rect = UIRect(x: min(a.x, b.x), y: h - max(a.y, b.y), width: abs(b.x - a.x), height: abs(b.y - a.y))
        monitorView = rect
        if let d = try? JSONEncoder().encode(rect) { UserDefaults.standard.set(d, forKey: "programMonitorRect") }
        status = "Program Monitor calibrated (\(Int(rect.width))×\(Int(rect.height)))."
    }

    static func loadMonitorRect() -> UIRect? {
        guard let d = UserDefaults.standard.data(forKey: "programMonitorRect") else { return nil }
        return try? JSONDecoder().decode(UIRect.self, from: d)
    }

    // MARK: request loop

    // Re-checked on every poll so the UI updates as soon as the user grants a permission (live: the label stayed
    // "not granted" until the view happened to redraw).
    @Published var accessibilityGranted = AXIsProcessTrusted()
    @Published var screenRecordingGranted = CGPreflightScreenCaptureAccess()

    private func poll() async {
        let ax = AXIsProcessTrusted(), sr = CGPreflightScreenCaptureAccess()
        if ax != accessibilityGranted { accessibilityGranted = ax }
        if sr != screenRecordingGranted { screenRecordingGranted = sr }
        guard enabled, !calibrating, current == nil else { return }
        let files = (try? FileManager.default.contentsOfDirectory(at: inbox, includingPropertiesForKeys: nil))?
            .filter { $0.pathExtension == "json" }.sorted { $0.lastPathComponent < $1.lastPathComponent } ?? []
        guard let f = files.first, let data = try? Data(contentsOf: f) else { return }
        let req: UIAssistRequest
        do { req = try JSONDecoder().decode(UIAssistRequest.self, from: data) } catch {
            // Live run 11: one request the Bridge could not read (a missing field) stayed first in the inbox and every
            // request after it waited forever. Answer it as failed (when its id can be read) and move on.
            try? FileManager.default.removeItem(at: f)
            if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any], let id = obj["requestId"] as? String {
                let r = UIAssistResult(requestId: id, status: .failed, detail: "StyleCut Bridge could not read this request: \(error)")
                if let d = try? JSONEncoder().encode(r) { try? d.write(to: outbox.appendingPathComponent("\(id).json"), options: .atomic) }
            }
            status = "unreadable request skipped: \(f.lastPathComponent)"
            return
        }
        // Run 19 (ROCVK): a request written before the run was stopped must never be acted on: the panel has moved on
        // (tracks shown again), so its clicks would land in other words. Answered as cancelled, untouched.
        if let stoppedAt = Self.stopTime(uiassistDir),
           let made = (try? f.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate, made <= stoppedAt {
            try? FileManager.default.removeItem(at: f)
            let r = UIAssistResult(requestId: req.requestId, status: .failed, detail: "cancelled: the run was stopped before this step started")
            if let d = try? JSONEncoder().encode(r) { try? d.write(to: outbox.appendingPathComponent("\(req.requestId).json"), options: .atomic) }
            status = "skipped a request from a stopped run"
            return
        }
        // A copy for the supervisor: if this request is lost (Bridge restarted or crashed mid-step) it can queue it again.
        let taken = uiassistDir.appendingPathComponent("taken")
        try? FileManager.default.createDirectory(at: taken, withIntermediateDirectories: true)
        try? data.write(to: taken.appendingPathComponent(f.lastPathComponent), options: .atomic)
        try? FileManager.default.removeItem(at: f)
        current = (req.requestId, req.action.rawValue, req.slotId, Date())
        let result = await handle(req)
        current = nil
        if let d = try? JSONEncoder().encode(result) {
            try? d.write(to: outbox.appendingPathComponent("\(req.requestId).json"), options: .atomic)
        }
        status = "\(req.action.rawValue) \(req.slotId): \(result.status.rawValue) — \(result.detail)"
    }

    /// When the run was last stopped (control.json: the panel's Stop, the phone or the supervisor), if it was.
    static func stopTime(_ dir: URL) -> Date? {
        guard let d = try? Data(contentsOf: dir.appendingPathComponent("control.json")),
              let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
              (o["stop"] as? Bool) == true, let at = o["stopAt"] as? String else { return nil }
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let t = f.date(from: at) { return t }
        f.formatOptions = [.withInternetDateTime]
        return f.date(from: at.replacingOccurrences(of: #"\.\d+"#, with: "", options: .regularExpression)) ?? f.date(from: at + "Z")
    }

    private func handle(_ req: UIAssistRequest) async -> UIAssistResult {
        Self.acting = true
        watchEsc(true)
        defer { Self.acting = false; watchEsc(false) }
        if let why = req.refusalReason() { return .init(requestId: req.requestId, status: .refused, detail: why) }
        guard hasAccessibility else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Grant Accessibility permission to StyleCut Bridge")
        }
        guard let app = premiereApp() else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere Pro is not running")
        }
        app.activate()
        try? await Task.sleep(nanoseconds: 400_000_000)
        // Live (short2, 2026-12-09): another app came to the front while a speed step typed, the dialog stayed open,
        // and as a modal it made every later step fail. A dialog left open is closed (Cancel: no change) first.
        if Input.window(of: app, titleContaining: "speed") != nil {
            if await !closeSpeedDialog(app) {
                return .init(requestId: req.requestId, status: .needsUser,
                             detail: "Premiere's Speed/Duration dialog is open and could not be closed: press Cancel in it")
            }
        }
        if req.action == .objectMask || req.action == .setText, Date().timeIntervalSince(monitorFoundAt) > 20,
           let found = await locateMonitor(aspect: req.frameWidth > 0 && req.frameHeight > 0 ? req.frameWidth / req.frameHeight : nil) {
            monitorView = found
            monitorFoundAt = Date()
            if let d = try? JSONEncoder().encode(found) { UserDefaults.standard.set(d, forKey: "programMonitorRect") }
        }
        var r: UIAssistResult
        switch req.action {
        case .objectMask: r = await objectMask(req)
        case .setSpeed: r = await setSpeed(req)
        case .setText: r = await setText(req)
        case .replay: r = await replay(req)
        case .computer:
            r = await computer(req, app: app)
            r.frontApp = NSWorkspace.shared.frontmostApplication?.localizedName
            return r
        }
        r.frontApp = NSWorkspace.shared.frontmostApplication?.localizedName
        r.monitor = monitorView
        r.afterImage = await watcherCapture(app, name: req.requestId)
        return r
    }

    // ---- computer: Claude's own clicks for a step (backend stepagent.py drives the computer toolset) ----

    /// The whole display at one pixel per screen point, so Claude's coordinates are screen points as they are.
    private func pointShot(name: String, region: [Double]? = nil) async -> String? {
        guard let shot = await captureScreen() else { return nil }
        var img = shot.image
        var w = Int(shot.frame.width), h = Int(shot.frame.height)
        if let r = region, r.count == 4 {
            let sx = Double(img.width) / shot.frame.width, sy = Double(img.height) / shot.frame.height
            let box = CGRect(x: r[0] * sx, y: r[1] * sy, width: (r[2] - r[0]) * sx, height: (r[3] - r[1]) * sy)
            guard let c = img.cropping(to: box.integral) else { return nil }
            img = c
            // a zoom comes back sharp: up to 1400 px on its long edge
            let f = min(1400.0 / Double(max(c.width, c.height)), 4.0)
            w = Int(Double(c.width) * f); h = Int(Double(c.height) * f)
        }
        guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return nil }
        ctx.interpolationQuality = .high
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: w, height: h))
        return ctx.makeImage().flatMap { saveDebug($0, name: name) }
    }

    private func computer(_ req: UIAssistRequest, app: NSRunningApplication) async -> UIAssistResult {
        var out: [String] = []
        let ops = req.ops ?? []
        for (i, op) in ops.enumerated() {
            let p = op.coordinate.map { UIPoint(x: $0[0], y: $0[1]) }
            func mods(_ m: String?) -> CGEventFlags {
                var f = CGEventFlags()
                for k in (m ?? "").lowercased().split(separator: "+") {
                    switch k { case "shift": f.insert(.maskShift); case "ctrl": f.insert(.maskControl)
                    case "alt": f.insert(.maskAlternate); case "super", "cmd": f.insert(.maskCommand); default: break }
                }
                return f
            }
            let needsFront = !["screenshot", "zoom", "cursor_position", "wait"].contains(op.name)
            if needsFront && !Input.isFrontmost(app) {
                if await !Input.bringToFront(app) || !Input.isFrontmost(app) {
                    out.append("error:Premiere Pro is not in front (\(NSWorkspace.shared.frontmostApplication?.localizedName ?? "?") is); nothing was clicked")
                    break
                }
                try? await Task.sleep(nanoseconds: 300_000_000)
            }
            switch op.name {
            case "screenshot", "zoom":
                try? await Task.sleep(nanoseconds: 250_000_000)
                guard let path = await pointShot(name: "\(req.requestId)-\(i)", region: op.name == "zoom" ? op.region : nil) else {
                    out.append("error:could not take a screenshot (Screen Recording permission?)"); break
                }
                out.append("image:" + path)
                continue
            case "left_click", "right_click":
                let at = p ?? Input.cursor()
                let f = mods(op.text)
                if op.name == "left_click" && f.isEmpty { Input.click(at: at) } else { Input.clickWith(at: at, flags: f, right: op.name == "right_click") }
            case "double_click": Input.multiClick(at: p ?? Input.cursor(), count: 2)
            case "triple_click": Input.multiClick(at: p ?? Input.cursor(), count: 3)
            case "left_click_drag":
                if let a = op.startCoordinate, let b = op.coordinate { Input.drag(from: UIPoint(x: a[0], y: a[1]), to: UIPoint(x: b[0], y: b[1])) }
            case "mouse_move": if let p { Input.hover(at: p) }
            case "left_mouse_down": Input.button(down: true, at: Input.cursor())
            case "left_mouse_up": Input.button(down: false, at: Input.cursor())
            case "cursor_position":
                let c = Input.cursor(); out.append("X=\(Int(c.x)), Y=\(Int(c.y))"); continue
            case "scroll":
                if let p { Input.move(to: p); usleep(80_000) }
                Input.scroll(direction: op.scrollDirection ?? "down", amount: max(1, min(op.scrollAmount ?? 3, 30)), flags: mods(op.text))
            case "type": Input.typeText(op.text ?? "")
            case "key":
                let spec = ComputerOp.normalizeKeys(op.text ?? "")
                guard let last = spec.split(separator: "+").last, Input.keyCodes[String(last)] != nil else {
                    out.append("error:unknown key \(op.text ?? "")"); break
                }
                for _ in 0..<max(1, min(op.repeat ?? 1, 30)) { Input.pressShortcut(spec); usleep(60_000) }
            case "wait":
                try? await Task.sleep(nanoseconds: UInt64(max(0, min(op.duration ?? 1, 30)) * 1_000_000_000))
            default:
                out.append("error:\(op.name) is not used"); break
            }
            if out.count > i { break }   // an error was recorded for this op
            out.append("OK")
            try? await Task.sleep(nanoseconds: 350_000_000)   // let Premiere draw before the next action
        }
        let failed = out.last?.hasPrefix("error:") ?? false
        var r = UIAssistResult(requestId: req.requestId, status: failed ? .failed : .done,
                               detail: failed ? String(out.last!.dropFirst(6)) : "did \(out.count) action(s)")
        r.opResults = out
        return r
    }

    /// Premiere's window as it looks right after a step (what the watcher is shown), scaled to at most 1400 px wide.
    /// Only the area of Premiere's window is kept; if another app covers it, that is what the picture shows.
    private func watcherCapture(_ app: NSRunningApplication, name: String) async -> String? {
        guard let shot = await captureScreen() else { return nil }
        let win = Input.focusedWindow(of: app).flatMap { Input.frame(of: $0) }
        let area = win.map { UIRect(x: $0.minX, y: $0.minY, width: $0.width, height: $0.height) }
            ?? UIRect(x: shot.frame.minX, y: shot.frame.minY, width: shot.frame.width, height: shot.frame.height)
        guard let img = Self.crop(shot, to: area) else { return nil }
        let scale = min(1.0, 1400.0 / Double(img.width))
        let w = Int(Double(img.width) * scale), h = Int(Double(img.height) * scale)
        guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return nil }
        ctx.interpolationQuality = .high
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: w, height: h))
        return ctx.makeImage().flatMap { saveDebug($0, name: name + "-after") }
    }

    // Never Premiere Pro (Beta): its bundle id also starts with "com.adobe.PremierePro", and the user keeps original
    // projects open there (live 2026-12-02: both were running; the first match had been 27.0 by luck).
    private func premiereApp() -> NSRunningApplication? { SessionCapture.premiere() }

    private var monitorFoundAt = Date.distantPast

    /// The Program Monitor's picture, found on screen: its tab label ("Program…"), its timecode row below, and the
    /// picture between them (MonitorFind). Live 2026-12-10: after re-docking the panels the saved calibration was
    /// 330 pt off; every mask click missed and every word was sized from the wrong boxes. nil: keep the saved one.
    private func locateMonitor(aspect: Double?) async -> UIRect? {
        let screen = NSScreen.screens.first?.frame ?? .zero
        // the pointer on a label hides letters from text recognition (live: "Prog|am"); the menu bar hides nothing
        Input.move(to: UIPoint(x: screen.width / 2, y: 8))
        try? await Task.sleep(nanoseconds: 300_000_000)
        guard let shot = await captureScreen() else { return nil }
        let texts = Self.allText(in: shot)
        guard let tab = texts.first(where: { $0.text.hasPrefix("Program") || $0.text.hasPrefix("Prog") })?.rect else { return nil }
        let tc = #"\d{2}[:;]\d{2}[:;]\d{2}[:;]\d{2}"#
        let isTC = { (t: String) in t.range(of: tc, options: .regularExpression) != nil }
        guard let row = texts.filter({ isTC($0.text) && $0.rect.minY > tab.maxY && $0.rect.minX > tab.minX - 60 && $0.rect.minX < tab.minX + 250 })
            .min(by: { $0.rect.minY < $1.rect.minY })?.rect else { return nil }
        let right = texts.filter { isTC($0.text) && abs($0.rect.midY - row.midY) < 8 && $0.rect.minX > row.maxX }.map { $0.rect.maxX }.max()
        guard let right else { return nil }
        let img = shot.image, s = Double(img.width) / shot.frame.width
        let w = img.width, h = img.height
        var px = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: w, height: h))
        guard let b = MonitorFind.picture(rgba: px, width: w, height: h,
                                          left: Int((row.minX - 20) * s), top: Int((tab.maxY + 6) * s),
                                          right: Int((right + 20) * s), bottom: Int((row.minY - 6) * s), aspect: aspect) else { return nil }
        return UIRect(x: (b.x / s).rounded(), y: (b.y / s).rounded(), width: (b.w / s).rounded(), height: (b.h / s).rounded())
    }

    private func objectMask(_ req: UIAssistRequest) async -> UIAssistResult {
        guard let view = monitorView else { return .init(requestId: req.requestId, status: .needsUser, detail: "Calibrate the Program Monitor first") }
        guard !objectMaskShortcut.isEmpty else {
            // Live 27.0: "Object Mask Tool" has no default shortcut (Premiere › Keyboard Shortcuts).
            return .init(requestId: req.requestId, status: .needsUser,
                         detail: "Assign a shortcut to \"Object Mask Tool\" in Premiere › Keyboard Shortcuts (none by default), then enter it in Bridge › UI Assist")
        }
        // Keys and clicks go to whatever app is in front: only act when it is Premiere.
        guard let app = premiereApp(), await Input.bringToFront(app) else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere was not in front, so nothing was clicked")
        }
        try? await Task.sleep(nanoseconds: 400_000_000)   // let the Program Monitor redraw the frame at the playhead
        // Only move the selected clip's newest mask onto Opacity (the panel does this after every mask is made:
        // live 27.0, run 10, the move starts minutes of background work during which the Object Mask tool ignores
        // clicks on other clips).
        if req.assignOnly == true {
            let a = await assignNewestMaskToOpacity(app: app)
            var r = UIAssistResult(requestId: req.requestId, status: a.ok ? .done : .needsUser, detail: a.detail)
            r.maskAssigned = a.ok
            return r
        }
        // Make sure the Program panel is visible before clicking into it.
        guard let firstShot = await captureScreen() else {
            // Live: without Screen Recording permission the capture fails; say so instead of "not visible".
            return .init(requestId: req.requestId, status: .needsUser,
                         detail: "Allow Screen Recording for StyleCut Bridge (System Settings › Privacy & Security › Screen & System Audio Recording), then retry")
        }
        // Live: one capture right after bringing Premiere forward missed the "Program" label; look again briefly.
        var shot = firstShot
        var programTabFound = Self.findText(in: shot.image, matching: { $0.hasPrefix("Program") || $0.hasPrefix("Prog") })
        for _ in 0..<3 where programTabFound == nil {
            try? await Task.sleep(nanoseconds: 800_000_000)
            if let again = await captureScreen() { shot = again; programTabFound = Self.findText(in: shot.image, matching: { $0.hasPrefix("Program") || $0.hasPrefix("Prog") }) }
        }
        guard let programTab = programTabFound else {
            // live (NS05 V1/V4, 4th–5th tries): the tab was plainly on screen yet not read; keep what was seen
            let png = saveDebug(shot.image, name: req.requestId)
            return .init(requestId: req.requestId, status: .needsUser, detail: "Program Monitor not visible on screen" + (png.map { " (capture: \($0))" } ?? ""))
        }
        // Live 27.0: the panel had just put the Timeline in focus, and a click into the Program Monitor of a panel that
        // is not in focus only focuses it: the Object Mask tool previewed the person but made no mask (the very next
        // click did). Focus the Program panel first by clicking its tab label (left part, away from its ≡ menu).
        let tabPoint = shot.toScreen(CGRect(x: programTab.minX + programTab.width * 0.1, y: programTab.minY,
                                            width: 0, height: programTab.height))
        Input.click(at: tabPoint)
        try? await Task.sleep(nanoseconds: 400_000_000)
        // Where to click: the person Vision finds in the Program Monitor on the frame being shown (the exact frame,
        // after every nest, scale and position); else the backend's estimate from the footage (median over the take).
        // The user's tap on the phone (on this same frame) wins over any detection.
        let tapped = req.clickNorm.map { UIPoint(x: view.x + $0.x * view.width, y: view.y + $0.y * view.height) }
        let found = tapped == nil ? Self.personPoint(in: shot, monitor: view) : nil
        var point: UIPoint? = tapped ?? found?.point
        // Live (NS05 copy, 90 % frame): the foreground fallback picked the lit couch, not the dark performer, and the
        // mask went on the couch. So a mask made there is reported as made on a non-person, for the user to check.
        var how = tapped != nil ? "point tapped on the phone"
            : found?.isPerson == false ? "foreground object (no person detected; check it is the performer)"
                                       : "person detected in the Program Monitor"
        if point == nil, let subj = req.subject, let sw = req.sourceWidth, let sh = req.sourceHeight {
            point = ProgramMonitorGeometry.subjectScreenPoint(
                subjectNorm: subj, sourceWidth: sw, sourceHeight: sh, scalePercent: req.scalePercent ?? 100,
                positionPx: req.positionPx ?? UIPoint(x: req.frameWidth / 2, y: req.frameHeight / 2),
                frameWidth: req.frameWidth, frameHeight: req.frameHeight, monitorView: view)
            how = "estimated subject position (no person detected on screen)"
        }
        if req.lookOnly == true {
            // Only looking: the panel is choosing the frame to mask on. Nothing is pressed or clicked.
            var r = UIAssistResult(requestId: req.requestId, status: .done,
                                   detail: found.map { $0.isPerson ? "person detected" : "foreground object (no person detected)" } ?? "no subject found",
                                   onPersonDetected: found?.isPerson)
            r.subjectShare = found?.share ?? 0
            return r
        }
        // The clean frame, for the phone to show if the mask cannot be made here.
        let cleanFrame = saveMonitorJPEG(shot, view: view, name: "frame-" + req.requestId)
        guard let point else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "no person found in the Program Monitor and no subject estimate",
                         frameImage: cleanFrame)
        }
        // Live 2026-12-12: the StyleCut panel shares a tab group with Effect Controls. With StyleCut in front the new
        // "Object Mask (01)" never showed, the Bridge clicked 8× (a second mask landed on the door) and reported no
        // mask. Bring Effect Controls to the front first (its tab label); the Program tab is clicked again below.
        if let again = await showEffectControls(app: app, shot: shot) { shot = again }
        // Effect Controls lists each mask as "Object Mask (01)", "(02)", …: count them now to see a new one appear.
        let masksBefore = Self.countText(in: shot.image, matching: Self.isMaskLabel)
        Input.pressShortcut(objectMaskShortcut)
        try? await Task.sleep(nanoseconds: 300_000_000)
        // Live 27.0 (NS05 V1, 2026-12-10): when the shortcut switched from the Selection tool to the Object Mask tool,
        // every click on the frame was ignored; when the tool was already on (after a click on the Program tab), the
        // first click made the mask. So the Program tab is clicked again after the shortcut, before the hover.
        if Input.isFrontmost(app) {
            Input.click(at: tabPoint)
            try? await Task.sleep(nanoseconds: 400_000_000)
        }
        guard Input.isFrontmost(app) else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere lost focus, so nothing was clicked")
        }
        // Live 27.0 (short2_1 copy): the tool first analyses the clip under a hovering pointer; a click before that
        // creates nothing, a click after it creates the mask at once ("Create mask" in History, "Object Mask (01)"
        // under Effect Controls › Unassigned Masks). The analysis took ~5-12 s and its red preview did not always
        // show, so: hover (clicking as soon as the preview shows, else after 8 s), then look for the new mask label;
        // up to 3 rounds, staying on the subject (moving away cancelled it).
        let baseline = Self.monitorPixels(in: shot, monitor: view)
        // Run 12 (NS06 V5, right after a mask on NS05 V1): Effect Controls still showed the previous clip's
        // "Object Mask (01)" when the count was taken, so the new clip's own "(01)" did not raise it and a mask that
        // was made was reported as not made. Second cue: the mask's white dotted outline appears around the point.
        let whiteBefore = Self.whiteInMonitor(shot, monitor: view).count
        let clickNorm = UIPoint(x: (point.x - view.x) / view.width, y: (point.y - view.y) / view.height)
        func dismissStorageNotice(_ s: Shot) -> Bool {
            guard Self.findText(in: s.image, matching: { $0.contains("Object Mask Data Storage") }) != nil,
                  let ok = Self.findText(in: s.image, matching: { $0.trimmingCharacters(in: .whitespaces) == "OK" }),
                  Input.isFrontmost(app) else { return false }
            Input.click(at: s.toScreen(ok))
            return true
        }
        var seen = false, clicks = 0, previewSeen = false
        Input.hover(at: point)
        // Run 14/15 (NS05 V1 and NS06 V5, nests of Nested Sequence 03): the analysis of a nest took minutes. The
        // Bridge clicked every 8 s and gave up after ~70 s, 8 times over, and never made the mask; a few minutes after
        // the run had stopped the red preview was there and one click made the mask at once. So: hold still on the
        // subject and click when the preview shows; only every 45 s without it, a click anyway (some clips never
        // showed the preview, run 13); give the analysis up to 4 minutes.
        let started = Date()
        var lastClick = Date.distantPast
        func checkMade() async -> Bool {
            let clickedAt = Date()
            while Date().timeIntervalSince(clickedAt) < 6 {
                try? await Task.sleep(nanoseconds: 1_000_000_000)
                guard let s = await captureScreen() else { continue }
                if dismissStorageNotice(s) { continue }
                let labels = Self.countText(in: s.image, matching: Self.isMaskLabel)
                if labels > masksBefore { return true }
                if labels >= 1 {
                    let white = Self.whiteInMonitor(s, monitor: view)
                    if white.count >= whiteBefore + 40, let box = white.box,
                       clickNorm.x >= box.x - 0.05, clickNorm.x <= box.x + box.width + 0.05,
                       clickNorm.y >= box.y - 0.05, clickNorm.y <= box.y + box.height + 0.05 { return true }
                }
            }
            return false
        }
        while Date().timeIntervalSince(started) < Self.maskAnalysisMaxSec && clicks < 8 {
            try? await Task.sleep(nanoseconds: 700_000_000)
            guard Input.isFrontmost(app) else {
                return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere lost focus, so nothing more was clicked",
                             clickedAt: clicks > 0 ? point : nil, maskSeen: false)
            }
            guard let s = await captureScreen() else { continue }
            if dismissStorageNotice(s) { continue }
            let preview = Self.redShift(from: baseline, to: Self.monitorPixels(in: s, monitor: view)) > 0.02
            if preview { previewSeen = true }
            let sinceClick = Date().timeIntervalSince(lastClick)
            let blind = !preview && Date().timeIntervalSince(started) >= Self.blindClickSec && sinceClick >= Self.blindClickSec
            guard (preview && sinceClick >= 6) || blind else { continue }
            if preview { try? await Task.sleep(nanoseconds: 800_000_000) }   // the preview finishes drawing
            Input.click(at: point)
            clicks += 1
            lastClick = Date()
            if await checkMade() { seen = true; break }
        }
        // Tracking is started from the icon-only buttons on the "Tracker" row; there is no "Track" text button, and
        // clicking the "Tracker" label does nothing. So never report tracking as started; hand it to the user.
        guard seen else {
            return .init(requestId: req.requestId, status: .needsUser,
                         detail: "clicked the \(how) \(clicks)× (preview \(previewSeen ? "seen" : "not seen")) but no new Object Mask appeared in Effect Controls",
                         clickedAt: point, maskSeen: false, frameImage: cleanFrame)
        }
        guard let direction = req.tracking else {
            let a = req.assignTo == "opacity" ? await assignNewestMaskToOpacity(app: app) : nil
            var r = UIAssistResult(requestId: req.requestId, status: .needsUser,
                         detail: "Object Mask created at the \(how) after \(clicks) click(s) (seen in Effect Controls); start tracking with the ▶ button on the Tracker row" + (a.map { "; " + $0.detail } ?? ""),
                         clickedAt: point, maskSeen: true)
            r.maskAssigned = a?.ok
            return r
        }
        let t = await trackNewestMask(req, direction: direction, app: app, view: view)
        // The editor's mask acts on Opacity (cuts the clip out to the performer, so the copies below show through):
        // move it there from Unassigned Masks, where a new mask lands and masks nothing.
        let a = req.assignTo == "opacity" ? await assignNewestMaskToOpacity(app: app) : nil
        let made = "Object Mask created at the \(how) after \(clicks) click(s); "
        // the mask as it sits now (red tint + outline), for the user to judge on the phone
        let maskFrame = await captureScreen().flatMap { saveMonitorJPEG($0, view: view, name: "mask-" + req.requestId) }
        var r = UIAssistResult(requestId: req.requestId, status: t.tracked && a?.ok != false ? .done : .needsUser,
                     detail: made + t.detail + (a.map { "; " + $0.detail } ?? ""),
                     clickedAt: point, maskSeen: true, tracked: t.tracked, trackSec: t.sec, trackDataBytes: t.bytes, onPersonShare: t.share,
                     onPersonDetected: t.byPerson, frameImage: maskFrame)
        r.maskAssigned = a?.ok
        return r
    }

    /// Drags the newest "Object Mask (NN)" row in Effect Controls onto the clip's Opacity effect row (live 27.0,
    /// 2026-12-10: the mask then sits under "fx Opacity" and the clip is cut out to it, as in the editor's short2).
    /// Rows are found by their text; the Opacity effect row is the "Opacity" label in line with the "Motion" effect
    /// row (the mask's and the effect's own Opacity parameters are indented further). Checked after the drop.
    /// Clicks the "Effect Controls" tab so its rows are on screen (the StyleCut panel shares its tab group);
    /// returns a fresh capture after the click, nil when the tab was not found.
    private func showEffectControls(app: NSRunningApplication, shot: Shot? = nil) async -> Shot? {
        // Live 2026-12-12: another app (Claude) came in front after the step started; Effect Controls was then
        // looked for in that app's window. Bring Premiere back first, and capture afresh if it had to move.
        var current = Input.isFrontmost(app) ? shot : nil
        guard await Input.bringToFront(app) else { return nil }
        if current == nil { try? await Task.sleep(nanoseconds: 400_000_000); current = await captureScreen() }
        guard let s = current, Input.isFrontmost(app),
              let ec = Self.findText(in: s.image, matching: { $0.trimmingCharacters(in: .whitespaces).hasPrefix("Effect Controls") })
        else { return nil }
        Input.click(at: s.toScreen(CGRect(x: ec.minX + ec.width * 0.3, y: ec.minY, width: 0, height: ec.height)))
        try? await Task.sleep(nanoseconds: 700_000_000)
        return await captureScreen()
    }

    private func assignNewestMaskToOpacity(app: NSRunningApplication) async -> (ok: Bool, detail: String) {
        // Live 2026-12-12 (carry on after a stop): StyleCut was the front tab, so neither the mask nor Opacity was found.
        _ = await showEffectControls(app: app)
        func rows(_ shot: Shot) -> (mask: CGRect, opacity: CGRect)? {
            let lines = Self.allText(in: shot)
            // Live 27.0 OCR of the effect rows: "> fx Motion", "v fx Opacity" (disclosure arrow, fx badge, name); the
            // Opacity parameter under the effect reads "> Ô Opacity", the mask's own "Opacity" has no badge.
            func label(_ t: String) -> String {
                let words = t.split(separator: " ").map(String.init)
                return words.contains("fx") ? (words.last ?? "") : ""
            }
            guard let mask = lines.compactMap({ l -> (n: Int, rect: CGRect)? in
                      guard let r = l.text.range(of: #"Object Mask \((\d+)\)"#, options: .regularExpression) else { return nil }
                      return (Int(l.text[r].filter(\.isNumber)) ?? 0, l.rect) }).max(by: { $0.n < $1.n })?.rect,
                  let motion = lines.first(where: { label($0.text) == "Motion" })?.rect else { return nil }
            let opacity = lines.filter { label($0.text) == "Opacity" && $0.rect.minY > motion.minY && abs($0.rect.minX - motion.minX) < 8 }
                .min(by: { $0.rect.minY < $1.rect.minY })?.rect
            return opacity.map { (mask, $0) }
        }
        // Run 13 (NS06 V5, moved right after NS05 V4's mask): Premiere was still busy from the first move; one drag
        // did not take and the next read of Effect Controls found no rows, so the step gave up. Look again for a
        // while and give Premiere time between drags.
        // Run 13: after a drag the pointer rests on "fx Opacity" and hides it from the text reader, so every later
        // read failed. Park the pointer off the labels (in Effect Controls' own timeline, right of them) first.
        var park: UIPoint?
        var collapsed = false
        func readRows() async -> (mask: CGRect, opacity: CGRect)? {
            for i in 0..<6 {
                if i > 0 { try? await Task.sleep(nanoseconds: 1_500_000_000) }
                // before the rows are known: the right edge of the screen (Premiere's audio meters), off every label
                let fallback = NSScreen.main.map { UIPoint(x: $0.frame.width - 30, y: $0.frame.height / 2) }
                if let p = park ?? (i > 0 ? fallback : nil) { Input.hover(at: p); try? await Task.sleep(nanoseconds: 300_000_000) }
                guard await Input.bringToFront(app) else { continue }
                if let shot = await captureScreen(), let r = rows(shot) {
                    park = UIPoint(x: r.mask.maxX + 250, y: r.mask.minY - 30)
                    return r
                } else if !collapsed, let shot = await captureScreen(),
                          let motion = Self.allText(in: shot).first(where: { $0.text.split(separator: " ").contains("fx") && $0.text.hasSuffix("Motion") }) {
                    // Live 2026-12-12: Motion was twirled open (its parameters fill the panel) and the Opacity effect
                    // row sat below the bottom of Effect Controls. Twirl Motion closed (its arrow, left of "fx").
                    collapsed = true
                    let x = motion.text.hasPrefix("fx") ? motion.rect.minX - 12 : motion.rect.minX + 4
                    Input.click(at: UIPoint(x: x, y: motion.rect.midY))
                    try? await Task.sleep(nanoseconds: 600_000_000)
                }
            }
            return nil
        }
        for attempt in 1...4 {
            if attempt > 1 { try? await Task.sleep(nanoseconds: 4_000_000_000) }
            guard let r = await readRows() else {
                return (false, "could not find the mask and the Opacity effect in Effect Controls; drag the mask onto Opacity by hand")
            }
            if r.mask.minY > r.opacity.minY { return (true, "mask on Opacity" + (attempt > 1 ? " (dragged)" : " already")) }
            guard Input.isFrontmost(app) else { return (false, "Premiere lost focus, so the mask was not moved onto Opacity") }
            Input.drag(from: UIPoint(x: r.mask.midX, y: r.mask.midY), to: UIPoint(x: r.opacity.midX, y: r.opacity.midY))
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            if let after = await readRows(), after.mask.minY > after.opacity.minY {
                return (true, "mask dragged onto Opacity in Effect Controls (as in the master)" + (attempt > 1 ? " on try \(attempt)" : ""))
            }
        }
        return (false, "dragged the mask onto Opacity 4 times but it stayed under Unassigned Masks; drag it by hand")
    }

    /// Tracks the newest Object Mask with its Tracker row button and waits for Premiere to finish. Never presses Stop
    /// or Esc. Tracked = Premiere wrote a new tracking-data file (far larger than the seed mask) to "<project> Masks/".
    private func trackNewestMask(_ req: UIAssistRequest, direction: String, app: NSRunningApplication, view: UIRect) async
        -> (tracked: Bool, detail: String, sec: Double?, bytes: Int?, share: Double?, byPerson: Bool?) {
        _ = await showEffectControls(app: app)
        guard let index = MaskTracking.buttonIndex(direction) else { return (false, "unknown tracking direction", nil, nil, nil, nil) }
        guard let projectPath = req.projectPath else { return (false, "no project path to check the tracking data; track it with the Tracker row", nil, nil, nil, nil) }
        let folder = MaskTracking.masksFolder(projectPath: projectPath)
        let before = Self.maskFiles(folder)
        // The seed (single-frame) mask Premiere just wrote for the new mask: the newest file there.
        let seedBytes = before.values.max(by: { $0.date < $1.date })?.bytes
        guard let shot = await captureScreen() else { return (false, "screen capture failed", nil, nil, nil, nil) }
        guard let target = Self.trackerButton(in: shot, index: index) else {
            return (false, "could not find the Tracker buttons of the new mask in Effect Controls; track it with the Tracker row", nil, nil, nil, nil)
        }
        guard Input.isFrontmost(app) else { return (false, "Premiere lost focus, so tracking was not started", nil, nil, nil, nil) }
        Input.click(at: target, hoverSec: 0.4)
        let started = Date()
        // Wait for the "Tracking…" window (AX window title, else its "N secs remaining" text) to show and then close.
        var seenRunning = false, goneStreak = 0, personShares: [Double] = [], subjectShares: [Double] = [], noOutline = 0, noPerson = 0
        func tally(_ c: OutlineCheck) {
            switch c {
            case .share(let v, let isPerson): if isPerson { personShares.append(v) } else { subjectShares.append(v) }
            case .noOutline: noOutline += 1
            case .noPerson: noPerson += 1
            }
        }
        let limit = min(1800, max(180, (req.clipSec ?? 30) * 25))
        while Date().timeIntervalSince(started) < limit {
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            let s = await captureScreen()
            let running = Input.window(of: app, titleContaining: "Tracking") != nil
                || (s.map { Self.findText(in: $0.image, matching: { $0.contains("remaining") || $0.hasPrefix("Tracking") }) != nil } ?? false)
            if let s { tally(Self.outlineOnPerson(in: s, monitor: view)) }
            if running { seenRunning = true; goneStreak = 0; continue }
            goneStreak += 1
            // A very short clip can finish before the first look: then the new data file is the sign it ran.
            let newData = Self.newTrackingData(before: before, now: Self.maskFiles(folder), seedBytes: seedBytes)
            if (seenRunning && goneStreak >= 2) || (newData != nil && goneStreak >= 2) || (!seenRunning && Date().timeIntervalSince(started) > 20) { break }
        }
        let sec = Date().timeIntervalSince(started)
        try? await Task.sleep(nanoseconds: 1_500_000_000)
        if let s = await captureScreen() { tally(Self.outlineOnPerson(in: s, monitor: view)) }
        // measured against a detected person where Vision found one, else against the foreground subject
        let byPerson = !personShares.isEmpty
        let shares = byPerson ? personShares : subjectShares
        let share = shares.isEmpty ? nil : shares.sorted()[shares.count / 2]
        let looks = personShares.count + subjectShares.count + noOutline + noPerson
        let shareText = (share.map { String(format: "%.0f %% of the mask outline on the %@ (median of %d frames)", $0 * 100,
                                            byPerson ? "detected person" : "foreground subject (no person detected)", shares.count) }
                         ?? "mask outline not measured") + (noOutline + noPerson > 0 ? " [of \(looks) looks: no outline \(noOutline), no person \(noPerson)]" : "")
        let by: Bool? = share == nil ? nil : byPerson
        if sec >= limit { return (false, "tracking still running after \(Int(sec)) s; let it finish in Premiere", sec, nil, share, by) }
        guard let data = Self.newTrackingData(before: before, now: Self.maskFiles(folder), seedBytes: seedBytes) else {
            return (false, seenRunning ? "Premiere showed Tracking… but wrote no tracking data" : "clicked the Tracker \(direction) button but tracking did not start",
                    sec, nil, share, by)
        }
        return (true, String(format: "tracked %@ in %.0f s (%.1f MB of tracking data), %@", direction, sec, Double(data) / 1e6, shareText), sec, data, share, by)
    }

    static func maskFiles(_ folder: String) -> [String: (bytes: Int, date: Date)] {
        var out: [String: (bytes: Int, date: Date)] = [:]
        for name in (try? FileManager.default.contentsOfDirectory(atPath: folder)) ?? [] where name.hasSuffix(".prmf") {
            if let a = try? FileManager.default.attributesOfItem(atPath: folder + "/" + name) {
                out[name] = ((a[.size] as? NSNumber)?.intValue ?? 0, (a[.modificationDate] as? Date) ?? .distantPast)
            }
        }
        return out
    }

    static func newTrackingData(before: [String: (bytes: Int, date: Date)], now: [String: (bytes: Int, date: Date)], seedBytes: Int?) -> Int? {
        now.filter { before[$0.key] == nil || before[$0.key]!.date != $0.value.date }
            .map(\.value.bytes).filter { MaskTracking.isTrackingData(bytes: $0, seedBytes: seedBytes) }.max()
    }

    /// The screen point of the `index`-th Tracker button of the newest "Object Mask (NN)" in Effect Controls.
    static func trackerButton(in shot: Shot, index: Int) -> UIPoint? {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try? VNImageRequestHandler(cgImage: shot.image).perform([req])
        var masks: [(n: Int, box: CGRect)] = [], trackers: [CGRect] = []
        for obs in req.results ?? [] {
            guard let c = obs.topCandidates(1).first else { continue }
            if let r = c.string.range(of: #"Object Mask \((\d+)\)"#, options: .regularExpression) {
                let n = Int(c.string[r].filter(\.isNumber)) ?? 0
                masks.append((n, obs.boundingBox))
            }
            if let r = c.string.range(of: "Tracker"), let box = try? c.boundingBox(for: r)?.boundingBox { trackers.append(box) }
        }
        // Vision boxes: normalised, bottom-left origin. The newest mask's Tracker row is the first one below its label.
        let tracker: CGRect?
        if let newest = masks.max(by: { $0.n < $1.n }) {
            tracker = trackers.filter { $0.midY < newest.box.midY && newest.box.midY - $0.midY < 0.15 }
                .max(by: { $0.midY < $1.midY })
        } else { tracker = trackers.count == 1 ? trackers[0] : nil }
        guard let tb = tracker, let centers = trackerButtonCenters(image: shot.image, frame: shot.frame, wordBox: tb),
              index < centers.count else { return nil }
        return centers[index]
    }

    static let trackerButtonNames = ["frame_back", "backward", "both", "forward", "frame_forward", "settings"]

    /// The Tracker row's icon buttons right of the "Tracker" word (`wordBox`: Vision-normalised, bottom-left origin),
    /// as screen points left to right; nil when the row does not show evenly spaced icons there.
    static func trackerButtonCenters(image img: CGImage, frame: CGRect, wordBox tb: CGRect) -> [UIPoint]? {
        let W = img.width, H = img.height
        let ppt = Double(W) / frame.width   // pixels per point
        let y0 = Int((1 - tb.maxY) * Double(H)), y1 = Int((1 - tb.minY) * Double(H))
        let x0 = Int(tb.maxX * Double(W) + 4 * ppt), x1 = min(W, x0 + Int(220 * ppt))
        guard y1 > y0, x1 > x0, let row = img.cropping(to: CGRect(x: x0, y: y0, width: x1 - x0, height: y1 - y0)) else { return nil }
        let w = row.width, h = row.height
        var px = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        ctx.draw(row, in: CGRect(x: 0, y: 0, width: w, height: h))
        let ink = (0..<w).map { x in (0..<h).contains { y in
            let i = (y * w + x) * 4
            return (Int(px[i]) + Int(px[i + 1]) + Int(px[i + 2])) / 3 > 120
        } }
        let spans = MaskTracking.iconSpans(ink: ink, mergeGap: Int(3 * ppt), minWidth: Int(2 * ppt))
        // live: buttons ~20 pt apart
        guard let centers = MaskTracking.buttonCenters(spans, minStep: 12 * ppt, maxStep: 32 * ppt) else { return nil }
        return centers.prefix(6).map { UIPoint(x: frame.minX + (Double(x0) + $0) / ppt, y: frame.minY + (Double(y0 + y1) / 2) / ppt) }
    }

    /// Share of the mask's white dotted outline (its box) that lies on the person Vision finds in the Program Monitor
    /// (human rectangle, else the largest foreground subject); nil when either is not found.
    enum OutlineCheck { case share(Double, person: Bool), noOutline, noPerson }

    static func outlineOnPerson(in shot: Shot, monitor view: UIRect) -> OutlineCheck {
        guard let img = crop(shot, to: view) else { return .noOutline }
        // one pixel per point: the dotted outline is ~2 pt wide; at a quarter of that a performer half out of frame
        // left too few outline pixels (live, NS05 V4: nothing measured)
        let w = img.width / 2, h = img.height / 2
        var px = [UInt8](repeating: 0, count: w * h * 4)
        guard w > 10, h > 10, let ctx = CGContext(data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return .noOutline }
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: w, height: h))
        guard let outline = MaskTracking.outlineBox(rgba: px, width: w, height: h) else { return .noOutline }
        let req = VNDetectHumanRectanglesRequest()
        req.upperBodyOnly = false
        try? VNImageRequestHandler(cgImage: img).perform([req])
        var person: UIRect?, isPerson = true
        if let b = (req.results ?? []).max(by: { $0.boundingBox.width * $0.boundingBox.height < $1.boundingBox.width * $1.boundingBox.height })?.boundingBox {
            person = UIRect(x: b.minX, y: 1 - b.maxY, width: b.width, height: b.height)
        } else if let b = foregroundBox(in: img) { person = b; isPerson = false }
        guard var p = person else { return .noPerson }
        // the outline is drawn just outside the subject: give the person box a small margin
        p = UIRect(x: p.x - 0.03, y: p.y - 0.03, width: p.width + 0.06, height: p.height + 0.06)
        return .share(MaskTracking.onPersonShare(outline: outline, person: p), person: isPerson)
    }

    /// The box (normalised, top-left origin) of the largest foreground subject Vision separates from the background.
    static func foregroundBox(in img: CGImage) -> UIRect? {
        let req = VNGenerateForegroundInstanceMaskRequest()
        let handler = VNImageRequestHandler(cgImage: img)
        guard (try? handler.perform([req])) != nil, let obs = req.results?.first else { return nil }
        var best: (n: Int, box: UIRect)? = nil
        for inst in obs.allInstances {
            guard let buf = try? obs.generateScaledMaskForImage(forInstances: IndexSet(integer: inst), from: handler) else { continue }
            CVPixelBufferLockBaseAddress(buf, .readOnly)
            defer { CVPixelBufferUnlockBaseAddress(buf, .readOnly) }
            let w = CVPixelBufferGetWidth(buf), h = CVPixelBufferGetHeight(buf), row = CVPixelBufferGetBytesPerRow(buf) / 4
            guard let base = CVPixelBufferGetBaseAddress(buf)?.assumingMemoryBound(to: Float32.self) else { continue }
            var n = 0, minX = w, minY = h, maxX = 0, maxY = 0
            for y in stride(from: 0, to: h, by: 2) { for x in stride(from: 0, to: w, by: 2) where base[y * row + x] > 0.5 {
                n += 1; minX = min(minX, x); minY = min(minY, y); maxX = max(maxX, x); maxY = max(maxY, y)
            } }
            if n > (best?.n ?? 0), maxX > minX, maxY > minY {
                best = (n, UIRect(x: Double(minX) / Double(w), y: Double(minY) / Double(h),
                                  width: Double(maxX - minX) / Double(w), height: Double(maxY - minY) / Double(h)))
            }
        }
        return best?.box
    }

    /// Near-white pixels in the Program Monitor (at one pixel per point) and their box: the mask's dotted outline.
    static func whiteInMonitor(_ shot: Shot, monitor view: UIRect) -> (count: Int, box: UIRect?) {
        guard let img = crop(shot, to: view) else { return (0, nil) }
        let w = img.width / 2, h = img.height / 2
        var px = [UInt8](repeating: 0, count: max(w * h * 4, 0))
        guard w > 10, h > 10, let ctx = CGContext(data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return (0, nil) }
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: w, height: h))
        var n = 0
        for i in stride(from: 0, to: px.count, by: 4) where px[i] > 215 && px[i + 1] > 215 && px[i + 2] > 215 { n += 1 }
        return (n, MaskTracking.outlineBox(rgba: px, width: w, height: h))
    }

    /// The calibrated Program Monitor area of a screenshot, scaled to 60×100 RGBA.
    static func monitorPixels(in shot: Shot, monitor view: UIRect) -> [UInt8] {
        let scale = CGFloat(shot.image.width) / shot.frame.width
        let crop = CGRect(x: (view.x - shot.frame.minX) * scale, y: (view.y - shot.frame.minY) * scale,
                          width: view.width * scale, height: view.height * scale).integral
        var px = [UInt8](repeating: 0, count: 60 * 100 * 4)
        guard let img = shot.image.cropping(to: crop),
              let ctx = CGContext(data: &px, width: 60, height: 100, bitsPerComponent: 8, bytesPerRow: 240,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
        else { return px }
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: 60, height: 100))
        return px
    }

    /// Share of the monitor that turned markedly redder than in `base`: the Object Mask tool's red preview tint
    /// (live: 12 % of the frame for a seated performer, 0 % without the preview).
    /// How long the Object Mask tool may analyse a clip before the Bridge gives up, and how often it clicks without
    /// having seen the preview (run 15: a nest took minutes).
    static let maskAnalysisMaxSec: TimeInterval = 240
    static let blindClickSec: TimeInterval = 45

    static func redShift(from base: [UInt8], to now: [UInt8]) -> Double {
        guard base.count == now.count, !base.isEmpty else { return 0 }
        var n = 0
        for i in stride(from: 0, to: now.count, by: 4) {
            if (Int(now[i]) - Int(now[i + 2])) - (Int(base[i]) - Int(base[i + 2])) > 40 { n += 1 }
        }
        return Double(n) / Double(now.count / 4)
    }

    static func isMaskLabel(_ s: String) -> Bool { s.range(of: #"Object Mask \(\d+\)"#, options: .regularExpression) != nil }

    static func countText(in image: CGImage, matching: (String) -> Bool) -> Int {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try? VNImageRequestHandler(cgImage: image).perform([req])
        return (req.results ?? []).filter { $0.topCandidates(1).first.map { matching($0.string) } ?? false }.count
    }

    private func setSpeed(_ req: UIAssistRequest) async -> UIAssistResult {
        // Clip is selected by the panel, in the sequence it brought to the Timeline.
        guard let app = premiereApp() else { return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere Pro is not running") }
        // Premiere must be in front BEFORE the dialog opens, so the dialog gets the keyboard (live: activate() from
        // the background Bridge was ignored and the dialog opened behind another app's focus).
        guard await Input.bringToFront(app) else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Could not bring Premiere to the front; nothing was done")
        }
        // The menu item can still be greyed out for a moment after the panel selects the clip: retry briefly.
        var opened = Input.pressMenu(of: app, path: ["Clip", "Speed/Duration"])
        for attempt in 0..<4 where !opened {
            // Live: right after the panel opens a sequence, keyboard focus is not in the Timeline and Premiere greys
            // out Clip items. Focus the Timeline (Shift+3, "Timelines") — only while Premiere is in front.
            if attempt == 0, Input.isFrontmost(app) { _ = Self.focusTimeline(app, req.sequenceName) }
            try? await Task.sleep(nanoseconds: 400_000_000)
            opened = Input.pressMenu(of: app, path: ["Clip", "Speed/Duration"])
        }
        guard opened else {
            return .init(requestId: req.requestId, status: .needsUser,
                         detail: "Clip › Speed/Duration is not available (no clip selected in the Timeline)")
        }
        // Live finding: the dialog used to be detected by the word "Speed" anywhere on screen, which matched text in
        // another app; the value was then typed into that app. Premiere's own dialog is found through Accessibility.
        var dialog: AXUIElement?
        for _ in 0..<20 {
            dialog = Input.window(of: app, titleContaining: "speed")
            if dialog != nil { break }
            try? await Task.sleep(nanoseconds: 150_000_000)
        }
        guard let dlg = dialog else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Speed/Duration dialog did not appear")
        }
        let value = String(format: "%g", ((req.speed ?? 1) * 100 * 100).rounded() / 100)
        // 1. Accessibility only: set the Speed field (the first text field), read it back, press OK. No keyboard.
        if let field = Input.descendants(of: dlg, role: kAXTextFieldRole as String).first,
           AXUIElementSetAttributeValue(field, kAXValueAttribute as CFString, value as CFString) == .success,
           Double((Input.attr(field, kAXValueAttribute as String) as? String) ?? "") == Double(value),
           let ok = Input.descendants(of: dlg, role: kAXButtonRole as String).first(where: { Input.title($0) == "OK" }),
           AXUIElementPerformAction(ok, kAXPressAction as CFString) == .success {
            return .init(requestId: req.requestId, status: .done, detail: "speed \(value) % set (Accessibility)")
        }
        // 2. Keyboard (live 27.0: the dialog's field and buttons are not exposed to Accessibility), only into
        //    Premiere's dialog: Premiere frontmost and the dialog its focused window.
        _ = await Input.bringToFront(app)
        try? await Task.sleep(nanoseconds: 200_000_000)
        guard Input.isFrontmost(app), let focused = Input.focusedWindow(of: app),
              Input.title(focused).lowercased().contains("speed") else {
            Input.press(button: "Cancel", in: dlg)
            if Input.isFrontmost(app), let f = Input.focusedWindow(of: app), Input.title(f).lowercased().contains("speed") {
                Input.pressShortcut("escape")   // Esc closes Premiere's dialog without changes
            }
            return .init(requestId: req.requestId, status: .needsUser,
                         detail: "Premiere's dialog did not have the keyboard, so nothing was typed (close the Speed/Duration dialog if it is still open)")
        }
        Input.pressShortcut("cmd+a")
        Input.typeText(value)
        Input.pressShortcut("return")
        return .init(requestId: req.requestId, status: .done, detail: "speed \(value) % entered")
    }

    /// Close Premiere's Clip Speed/Duration dialog without changes: its buttons are not exposed to Accessibility, so
    /// the "Cancel" label is found on screen inside the dialog's frame and clicked (Premiere in front).
    private func closeSpeedDialog(_ app: NSRunningApplication) async -> Bool {
        for _ in 0..<3 {
            guard let dlg = Input.window(of: app, titleContaining: "speed") else { return true }
            Input.press(button: "Cancel", in: dlg)
            try? await Task.sleep(nanoseconds: 300_000_000)
            guard let still = Input.window(of: app, titleContaining: "speed") else { return true }
            guard await Input.bringToFront(app), let frame = Input.frame(of: still), let shot = await captureScreen() else { continue }
            let area = UIRect(x: frame.minX, y: frame.minY, width: frame.width, height: frame.height)
            if let img = Self.crop(shot, to: area), let box = Self.findText(in: img, matching: { $0.trimmingCharacters(in: .whitespaces) == "Cancel" }) {
                Input.click(at: UIPoint(x: area.x + box.midX * area.width, y: area.y + (1 - box.midY) * area.height))
                try? await Task.sleep(nanoseconds: 600_000_000)
            }
        }
        return Input.window(of: app, titleContaining: "speed") == nil
    }

    /// Type new words into the Type-tool graphic the panel selected (live 27.0, short2_1 copy). The panel first hides
    /// every other video track, so the word is the only thing drawn (on black) and the only thing a click can hit:
    /// with the adjustment layers visible, clicks in the Program Monitor picked the full-frame Mister Horse layer.
    /// Recipe found by hand: focus the Program panel (its tab label), T = Type tool, triple-click the word (selects
    /// it; Cmd+A did not), type, click the "Effect Controls" tab label (ends the edit; clicking the Program label did
    /// not, and V then typed a "v"), V = Selection tool. The word's box is measured before and after, for the fit.
    private func setText(_ req: UIAssistRequest) async -> UIAssistResult {
        guard let view = monitorView else { return .init(requestId: req.requestId, status: .needsUser, detail: "Calibrate the Program Monitor first") }
        guard let app = premiereApp(), await Input.bringToFront(app) else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Could not bring Premiere to the front; nothing was done")
        }
        // Live (short2): the pointer, left on the "Effect Controls" tab by the previous word's click, hid letters of
        // the label ("Eff|ct Controls") and the next word was not typed. Rest it just below the monitor's picture.
        Input.move(to: UIPoint(x: view.x + view.width / 2, y: view.y + view.height + 6))
        try? await Task.sleep(nanoseconds: 500_000_000)
        guard var shot = await captureScreen() else { return .init(requestId: req.requestId, status: .needsUser, detail: "screen capture failed") }
        // Live 2026-12-12: Premiere Composer words (motion graphics templates) took seconds to draw after the panel
        // moved the playhead; the monitor was still black at the first look. Look again for up to 8 s.
        var waited = 0
        while Self.brightBox(in: shot, monitor: view) == nil && waited < 16 {
            try? await Task.sleep(nanoseconds: 500_000_000); waited += 1
            if let again = await captureScreen() { shot = again }
        }
        guard let before = Self.brightBox(in: shot, monitor: view) else {
            let cap = Self.crop(shot, to: view).flatMap { saveDebug($0, name: req.requestId) } ?? "-"
            return .init(requestId: req.requestId, status: .needsUser, detail: "no word visible alone in the Program Monitor (are the other tracks hidden?) (capture: \(cap))")
        }
        let words = (req.text ?? "").trimmingCharacters(in: .whitespaces)
        if words.isEmpty {
            var r = UIAssistResult(requestId: req.requestId, status: .done, detail: "measured", boxBefore: before)
            let img = Self.crop(shot, to: view)
            r.textRead = img.flatMap { Self.readText(in: $0) }
            if r.textRead == nil, let img { r.detail = "measured; nothing readable (capture: \(saveDebug(img, name: req.requestId) ?? "-"))" }
            return r
        }
        // Live (short2): the labels were often missed: Vision groups words differently from frame to frame
        // ("Source: (no clips)  Effect Controls", "Program: movinoug - StyleCut ≡"). Match loosely, case-insensitive.
        // "Program:" (the tab reads "Program: <sequence>"); the highest match is the tab, never StyleCut's own messages
        // lower down, which also say "Program Monitor" and "Effect Controls".
        guard let program = Self.findLabel(in: shot.image, needle: "Program:") ?? Self.findLabel(in: shot.image, needle: "Program"),
              let effects = Self.findLabel(in: shot.image, needle: "Effect Controls") ?? Self.findLabel(in: shot.image, needle: "Controls") else {
            let cap = saveDebug(shot.image, name: req.requestId + "-labels") ?? "-"
            return .init(requestId: req.requestId, status: .needsUser, detail: "Program Monitor or Effect Controls tab not visible; nothing was typed (capture: \(cap))")
        }
        let programTab = shot.toScreen(CGRect(x: program.minX + program.width * 0.1, y: program.minY, width: 0, height: program.height))
        let effectsTab = shot.toScreen(CGRect(x: effects.minX + effects.width * 0.2, y: effects.minY, width: 0, height: effects.height))
        // Live (short2): a word with a glow measured the frame's full width; its middle was not on the letters, so the
        // triple-click missed and nothing was replaced. Click the middle of the words Vision found, when it found any.
        var centre = UIPoint(x: before.x + before.width / 2, y: before.y + before.height / 2)
        if let img = Self.crop(shot, to: view), let w = Self.readWords(in: img) {
            centre = UIPoint(x: view.x + w.box.midX * view.width, y: view.y + (1 - w.box.midY) * view.height)
        }
        Input.click(at: programTab)
        try? await Task.sleep(nanoseconds: 300_000_000)
        guard Input.isFrontmost(app) else { return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere lost focus; nothing was typed") }
        Input.pressShortcut("t")
        try? await Task.sleep(nanoseconds: 400_000_000)
        // Live (short2, HOMELESS into "DONT"): the three clicks arrived as the click that starts editing plus single
        // clicks, so the caret sat inside the old word and the new one was inserted ("DOHOMELESSNT"). One click starts
        // editing first; the triple-click that follows selects the whole line.
        Input.click(at: centre)
        try? await Task.sleep(nanoseconds: 600_000_000)
        guard Input.isFrontmost(app) else { return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere lost focus; nothing was typed") }
        Input.multiClick(at: centre, count: 3)
        try? await Task.sleep(nanoseconds: 700_000_000)
        guard Input.isFrontmost(app) else { return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere lost focus; nothing was typed") }
        Input.typeText(words)
        try? await Task.sleep(nanoseconds: 500_000_000)
        Input.click(at: effectsTab)            // ends the text edit
        try? await Task.sleep(nanoseconds: 600_000_000)
        Input.move(to: UIPoint(x: view.x + view.width / 2, y: view.y + view.height + 6))   // off the labels again
        if Input.isFrontmost(app) { Input.pressShortcut("v") }
        try? await Task.sleep(nanoseconds: 1_000_000_000)
        guard let after = await captureScreen() else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "typed \"\(words)\" but the screen could not be read back", clickedAt: centre, boxBefore: before)
        }
        let box = Self.brightBox(in: after, monitor: view)
        // Read the new words back inside the monitor (stylised fonts may not be readable: then the user checks).
        let want = words.lowercased().filter { !$0.isWhitespace }
        let seen = Self.crop(after, to: view).flatMap { img in
            Self.findText(in: img, matching: { $0.lowercased().filter { !$0.isWhitespace }.contains(want) })
        } != nil
        return .init(requestId: req.requestId, status: .done,
                     detail: "typed \"\(words)\"" + (seen ? " (read back on screen)" : " (not readable on screen; check it)"),
                     clickedAt: centre, boxBefore: before, boxAfter: box, textSeen: seen)
    }

    /// The calibrated Program Monitor area of a screenshot as its own image.
    /// Replay a recipe recorded in the master edit (phase 19 step 3) on the clip the panel selected. Every step is a
    /// semantic one (menu path, shortcut, typed text, a label found again on screen, a point of the Program Monitor's
    /// view); nothing is clicked at a remembered screen position. Premiere must be in front before each step; the
    /// replay stops at the first step it cannot do and says which. The panel checks the result through the API.
    private func replay(_ req: UIAssistRequest) async -> UIAssistResult {
        guard let app = premiereApp(), let steps = req.steps else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere Pro is not running")
        }
        guard await Input.bringToFront(app) else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Could not bring Premiere to the front; nothing was done")
        }
        // The panel selected the clip through the API, but keyboard focus stays where it was: live 27.0, a replayed
        // Edit › Label › Forest then labelled something else (History showed the change, the clip kept its colour).
        // Focus the generated sequence's Timeline first, as the user had the clip selected there.
        guard Self.focusTimeline(app, req.sequenceName) else {
            return .init(requestId: req.requestId, status: .needsUser,
                         detail: "Could not focus the Timeline of \(req.sequenceName ?? "the generated sequence") (Window › Timelines); nothing was done")
        }
        try? await Task.sleep(nanoseconds: 500_000_000)
        let before = await captureScreen()
        var done: [String] = []
        func stop(_ why: String) -> UIAssistResult {
            .init(requestId: req.requestId, status: .needsUser,
                  detail: "stopped at step \(done.count + 1) of \(steps.count): \(why)" + (done.isEmpty ? "" : " (done: \(done.joined(separator: ", ")))"),
                  stepsDone: done.count)
        }
        for st in steps {
            // Premiere (or a dialog of its own) must have the keyboard and mouse before anything is sent
            if !Input.isFrontmost(app) {
                guard await Input.bringToFront(app) else { return stop("Premiere was no longer in front") }
            }
            switch st.do {
            case "menu":
                let path = st.path ?? []
                var ok = Input.pressMenu(of: app, path: path)
                for attempt in 0..<4 where !ok {
                    // Clip items are greyed out until the Timeline has keyboard focus (same as Speed/Duration)
                    if attempt == 0, Input.isFrontmost(app) { _ = Self.focusTimeline(app, req.sequenceName) }
                    try? await Task.sleep(nanoseconds: 400_000_000)
                    ok = Input.pressMenu(of: app, path: path)
                }
                guard ok else { return stop("menu \(path.joined(separator: " › ")) is not available") }
                done.append(path.joined(separator: " › "))
            case "key":
                let k = (st.keys ?? "").lowercased()
                guard let last = k.split(separator: "+").last, Input.keyCodes[String(last)] != nil else { return stop("key \(k) is not supported") }
                Input.pressShortcut(k)
                done.append(k)
            case "type":
                Input.typeText(st.text ?? "")
                done.append("typed “\(st.text ?? "")”")
            case "click":
                guard let shot = await captureScreen(), let p = locate(st, in: shot) else {
                    return stop(st.monitorNorm != nil ? "the Program Monitor's position is not calibrated"
                                                      : "“\(st.text ?? "")” was not found in \(st.panel ?? "Premiere")")
                }
                if (st.clicks ?? 1) > 1 { Input.multiClick(at: p, count: st.clicks ?? 1) } else { Input.click(at: p, hoverSec: 0.3) }
                done.append("click \(st.text.map { "“\($0)”" } ?? "in the picture")" + (st.panel.map { " in \($0)" } ?? ""))
            default:
                return stop("step \(st.do) is not replayed")
            }
            try? await Task.sleep(nanoseconds: 700_000_000)
        }
        try? await Task.sleep(nanoseconds: 800_000_000)
        let after = await captureScreen()
        let changed = (before.flatMap { b in after.map { Self.changedCells(b.image, $0.image) } } ?? 0) >= 3
        return .init(requestId: req.requestId, status: .done, detail: "replayed \(done.joined(separator: " → "))",
                     stepsDone: done.count, screenChanged: changed)
    }

    /// Keyboard focus to the Timeline showing `name`, through Window › Timelines › <name> (exact title). Never
    /// Shift+3: pressed while a Timeline already has focus it moves to the next open sequence (live 27.0: to another
    /// project's reference). Without a name nothing is pressed and false is returned.
    static func focusTimeline(_ app: NSRunningApplication, _ name: String?) -> Bool {
        guard let name, !name.isEmpty, Input.isFrontmost(app) else { return false }
        return Input.pressMenu(of: app, path: ["Window", "Timelines", name], exactLast: true)
    }

    /// Where to click for a recorded click step: a point of the Program Monitor's view (fractions of the calibrated
    /// view), else the recorded label read again on screen, inside the recorded panel, nearest to where it was.
    func locate(_ st: ReplayStep, in shot: Shot) -> UIPoint? {
        if let m = st.monitorNorm, m.count == 2 {
            guard let v = Self.loadMonitorRect() else { return nil }
            return UIPoint(x: v.x + m[0] * v.width, y: v.y + m[1] * v.height)
        }
        guard let want = st.text.map(PanelLocator.normalized), !want.isEmpty else { return nil }
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try? VNImageRequestHandler(cgImage: shot.image).perform([req])
        let lines: [(String, CGRect)] = (req.results ?? []).compactMap { o in
            guard let t = o.topCandidates(1).first?.string else { return nil }
            let b = o.boundingBox
            return (t, CGRect(x: shot.frame.minX + b.minX * shot.frame.width, y: shot.frame.minY + (1 - b.maxY) * shot.frame.height,
                              width: b.width * shot.frame.width, height: b.height * shot.frame.height))
        }
        let labels = PanelLocator.joinRows(lines).flatMap { PanelLocator.labels(text: $0.0, rect: $0.1, sequenceNames: SessionCapture.sequenceNames) }
        let hits = lines.filter { l in
            let n = PanelLocator.normalized(l.0)
            guard !n.isEmpty, n == want || (want.count >= 4 && n.contains(want)) || (n.count >= 4 && want.contains(n)) else { return false }
            let c = CGPoint(x: l.1.midX, y: l.1.midY)
            return st.panel == nil || PanelLocator.panel(at: c, labels: labels) == st.panel
        }
        let hint = st.at.flatMap { a -> CGPoint? in
            guard a.count == 2, let x = a[0], let y = a[1] else { return nil }
            return CGPoint(x: x, y: y)
        }
        let best = hits.min { a, b in
            guard let h = hint else { return a.1.minY < b.1.minY }
            return hypot(a.1.midX - h.x, a.1.midY - h.y) < hypot(b.1.midX - h.x, b.1.midY - h.y)
        }
        return best.map { UIPoint(x: $0.1.midX, y: $0.1.midY) }
    }

    /// How many cells of a 320×200 colour grid differ clearly between two screenshots (a clip's label colour is a
    /// small change: the old 96×60 grey average missed it).
    static func changedCells(_ a: CGImage, _ b: CGImage) -> Int {
        let w = 320, h = 200
        func rgba(_ img: CGImage) -> [UInt8] {
            var px = [UInt8](repeating: 0, count: w * h * 4)
            guard let ctx = CGContext(data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                      space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return px }
            ctx.draw(img, in: CGRect(x: 0, y: 0, width: w, height: h))
            return px
        }
        let x = rgba(a), y = rgba(b)
        var n = 0
        for i in stride(from: 0, to: x.count, by: 4) {
            let d = abs(Int(x[i]) - Int(y[i])) + abs(Int(x[i + 1]) - Int(y[i + 1])) + abs(Int(x[i + 2]) - Int(y[i + 2]))
            if d > 60 { n += 1 }
        }
        return n
    }

    static func crop(_ shot: Shot, to view: UIRect) -> CGImage? {
        let scale = CGFloat(shot.image.width) / shot.frame.width
        return shot.image.cropping(to: CGRect(x: (view.x - shot.frame.minX) * scale, y: (view.y - shot.frame.minY) * scale,
                                              width: view.width * scale, height: view.height * scale).integral)
    }

    /// The box (screen points) of what is drawn in the Program Monitor when only one word is visible on black.
    static func brightBox(in shot: Shot, monitor view: UIRect) -> UIRect? {
        guard let img = crop(shot, to: view) else { return nil }
        let w = img.width, h = img.height
        var px = [UInt8](repeating: 0, count: w * h * 4)
        guard let ctx = CGContext(data: &px, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w * 4,
                                  space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: w, height: h))
        guard let n = WordFit.brightBox(rgba: px, width: w, height: h) else { return nil }
        return UIRect(x: view.x + n.x * view.width, y: view.y + n.y * view.height, width: n.width * view.width, height: n.height * view.height)
    }

    // MARK: screen reading (ScreenCaptureKit + on-device Vision text recognition)

    struct Shot {
        let image: CGImage
        let frame: CGRect   // display frame in points, top-left origin
        func toScreen(_ normBox: CGRect) -> UIPoint {
            // Vision boxes are normalised with a bottom-left origin
            UIPoint(x: frame.minX + normBox.midX * frame.width, y: frame.minY + (1 - normBox.midY) * frame.height)
        }
    }

    private func captureScreen() async -> Shot? {
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
            guard let display = content.displays.first else { return nil }
            let filter = SCContentFilter(display: display, excludingWindows: [])
            let cfg = SCStreamConfiguration()
            cfg.width = display.width * 2
            cfg.height = display.height * 2
            let img = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: cfg)
            return Shot(image: img, frame: CGRect(x: 0, y: 0, width: display.width, height: display.height))
        } catch { return nil }
    }

    /// The largest person Vision finds inside the calibrated Program Monitor area of a screenshot, as a screen point on
    /// the upper body (where Premiere's Object Mask tool picks the person rather than the background).
    static func personPoint(in shot: Shot, monitor view: UIRect) -> (point: UIPoint, isPerson: Bool, share: Double)? {
        let scale = CGFloat(shot.image.width) / shot.frame.width
        let crop = CGRect(x: (view.x - shot.frame.minX) * scale, y: (view.y - shot.frame.minY) * scale,
                          width: view.width * scale, height: view.height * scale).integral
        guard let img = shot.image.cropping(to: crop) else { return nil }
        let req = VNDetectHumanRectanglesRequest()
        req.upperBodyOnly = false
        try? VNImageRequestHandler(cgImage: img).perform([req])
        if let best = (req.results ?? []).max(by: { $0.boundingBox.width * $0.boundingBox.height < $1.boundingBox.width * $1.boundingBox.height }) {
            let b = best.boundingBox   // normalised, bottom-left origin
            return (UIPoint(x: view.x + b.midX * view.width, y: view.y + (1 - (b.minY + b.height * 0.62)) * view.height), true,
                    Double(b.width * b.height))
        }
        // Live (short2_1, Nested Sequence 05): a dark, blue-lit performer half out of frame at the right edge; the
        // human-rectangle, body-pose and face detectors found nothing, the foreground subject mask found him.
        guard let p = foregroundPoint(in: img) else { return nil }
        return (UIPoint(x: view.x + p.point.x * view.width, y: view.y + p.point.y * view.height), false, p.share)
    }

    /// The largest foreground subject Vision separates from the background, as a normalised top-left-origin point
    /// that lies ON the subject (its centroid, moved to the nearest subject pixel when the shape is hollow there).
    static func foregroundPoint(in img: CGImage) -> (point: CGPoint, share: Double)? {
        let req = VNGenerateForegroundInstanceMaskRequest()
        let handler = VNImageRequestHandler(cgImage: img)
        guard (try? handler.perform([req])) != nil, let obs = req.results?.first, !obs.allInstances.isEmpty else { return nil }
        var best: (area: Int, sx: Double, sy: Double, pts: [(Int, Int)], w: Int, h: Int)? = nil
        for inst in obs.allInstances {
            guard let buf = try? obs.generateScaledMaskForImage(forInstances: IndexSet(integer: inst), from: handler) else { continue }
            CVPixelBufferLockBaseAddress(buf, .readOnly)
            defer { CVPixelBufferUnlockBaseAddress(buf, .readOnly) }
            let w = CVPixelBufferGetWidth(buf), h = CVPixelBufferGetHeight(buf), row = CVPixelBufferGetBytesPerRow(buf) / 4
            guard let base = CVPixelBufferGetBaseAddress(buf)?.assumingMemoryBound(to: Float32.self) else { continue }
            var sx = 0.0, sy = 0.0, pts: [(Int, Int)] = []
            for y in stride(from: 0, to: h, by: 2) { for x in stride(from: 0, to: w, by: 2) where base[y * row + x] > 0.5 {
                sx += Double(x); sy += Double(y); pts.append((x, y))
            } }
            if pts.count > (best?.area ?? 0) { best = (pts.count, sx, sy, pts, w, h) }
        }
        // ignore specks: a subject must cover at least 1 % of the monitor
        guard let b = best, Double(b.area) / Double(b.w * b.h / 4) >= 0.01 else { return nil }
        let cx = b.sx / Double(b.area), cy = b.sy / Double(b.area)
        let on = b.pts.min(by: { pow(Double($0.0) - cx, 2) + pow(Double($0.1) - cy, 2) < pow(Double($1.0) - cx, 2) + pow(Double($1.1) - cy, 2) })!
        return (CGPoint(x: Double(on.0) / Double(b.w), y: Double(on.1) / Double(b.h)), Double(b.area) / Double(b.w * b.h / 4))
    }

    /// All words in the image, top to bottom, left to right (the word alone on black in the Program Monitor).
    // Live (short2): stylised, textured words came back with Vision's lowest confidence (0.3) or not at all in one
    // mode; only the word is on screen here, so every reading counts, and the fast mode is tried when accurate finds none.
    static func readText(in image: CGImage) -> String? { readWords(in: image)?.text }

    /// The word layer's words and their box (normalised, bottom-left origin). Live (short2): when the footage still
    /// showed behind a word, the small logo text on the performer's cap was read with it ("ml.tntist WIT U"); only
    /// lines at least half as tall as the tallest one count.
    static func readWords(in image: CGImage) -> (text: String, box: CGRect)? {
        for level in [VNRequestTextRecognitionLevel.accurate, .fast] {
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = level
            req.usesLanguageCorrection = false
            req.minimumTextHeight = 0
            try? VNImageRequestHandler(cgImage: image).perform([req])
            let all = req.results ?? []
            let tallest = all.map { $0.boundingBox.height }.max() ?? 0
            let obs = all.filter { $0.boundingBox.height >= tallest * 0.5 }
                .sorted { abs($0.boundingBox.midY - $1.boundingBox.midY) > 0.02 ? $0.boundingBox.midY > $1.boundingBox.midY
                                                                                  : $0.boundingBox.minX < $1.boundingBox.minX }
            let words = obs.compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
                .split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
            if !words.isEmpty { return (words, obs.map { $0.boundingBox }.reduce(obs[0].boundingBox) { $0.union($1) }) }
        }
        return nil
    }

    /// A panel tab label: accurate recognition first, then fast (small UI text is sometimes only found by one).
    /// The box of just these words (case-insensitive), even when Vision put them in one line with a neighbouring tab
    /// ("Source: (no clips)  Effect Controls"): clicking the line's start would have hit the other tab.
    static func findLabel(in image: CGImage, needle: String) -> CGRect? {
        for level in [VNRequestTextRecognitionLevel.accurate, .fast] {
            let req = VNRecognizeTextRequest()
            req.recognitionLevel = level
            req.usesLanguageCorrection = false
            try? VNImageRequestHandler(cgImage: image).perform([req])
            var best: CGRect?
            for obs in req.results ?? [] {
                guard let cand = obs.topCandidates(1).first,
                      let r = cand.string.range(of: needle, options: [.caseInsensitive]) else { continue }
                let box = (try? cand.boundingBox(for: r))??.boundingBox ?? obs.boundingBox
                if best == nil || box.midY > best!.midY { best = box }   // bottom-left origin: larger = higher
            }
            if let best { return best }
        }
        return nil
    }

    /// Every line of text on the screen with its box in screen points (top-left origin).
    static func allText(in shot: Shot) -> [(text: String, rect: CGRect)] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try? VNImageRequestHandler(cgImage: shot.image).perform([req])
        return (req.results ?? []).compactMap { obs in
            guard let c = obs.topCandidates(1).first else { return nil }
            let b = obs.boundingBox, f = shot.frame
            return (c.string, CGRect(x: f.minX + b.minX * f.width, y: f.minY + (1 - b.maxY) * f.height,
                                     width: b.width * f.width, height: b.height * f.height))
        }
    }

    static func findText(in image: CGImage, matching: (String) -> Bool) -> CGRect? {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        req.usesLanguageCorrection = false
        try? VNImageRequestHandler(cgImage: image).perform([req])
        for obs in req.results ?? [] {
            if let cand = obs.topCandidates(1).first, matching(cand.string) { return obs.boundingBox }
        }
        return nil
    }
}

/// Synthetic input via CGEvent (requires Accessibility permission). Coordinates: top-left origin, points.
enum Input {
    // Live finding: after the Ctrl+R shortcut the next synthetic click inherited the Control flag and Premiere
    // opened its context menu instead of placing the Object Mask. Every event now carries explicit (empty) flags,
    // with a short pause so the modifier release settles first.
    // hoverSec: time to rest the pointer on the spot before clicking. Live finding: Premiere's Object Mask tool
    // detects the object under a hovering pointer; a click that arrives together with the move is ignored.
    static func click(at p: UIPoint, hoverSec: Double = 0) {
        let pt = CGPoint(x: p.x, y: p.y)
        usleep(150_000)
        // Live 27.0 (short2_1 copy): the Object Mask tool showed its red preview but never committed the mask on our
        // click; mouse down/up now carry a click count of 1, as a real click does, from a HID-state event source.
        let src = CGEventSource(stateID: .combinedSessionState)
        func post(_ type: CGEventType, _ at: CGPoint) {
            let e = CGEvent(mouseEventSource: src, mouseType: type, mouseCursorPosition: at, mouseButton: .left)
            e?.flags = []
            if type == .leftMouseDown || type == .leftMouseUp { e?.setIntegerValueField(.mouseEventClickState, value: 1) }
            // A real press has pressure 1.0; synthetic events default to 0, which a brush-like tool can ignore.
            if type == .leftMouseDown { e?.setDoubleValueField(.mouseEventPressure, value: 1.0) }
            e?.post(tap: .cghidEventTap)
        }
        if hoverSec > 0 {
            // A small approach so the app sees real movement over the frame, then rest on the target.
            for d in stride(from: 12.0, through: 0.0, by: -3.0) { post(.mouseMoved, CGPoint(x: pt.x - d, y: pt.y - d)); usleep(30_000) }
            usleep(useconds_t(hoverSec * 1_000_000))
        } else {
            post(.mouseMoved, pt)
        }
        post(.mouseMoved, pt)
        usleep(60_000)
        post(.leftMouseDown, pt)
        usleep(160_000)
        post(.leftMouseUp, pt)
        usleep(80_000)
        post(.mouseMoved, CGPoint(x: pt.x + 1, y: pt.y))
    }

    /// A double or triple click: down/up pairs with rising click counts, as a real multi-click sends them.
    static func multiClick(at p: UIPoint, count: Int) {
        let pt = CGPoint(x: p.x, y: p.y)
        let src = CGEventSource(stateID: .combinedSessionState)
        let move = CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: .left)
        move?.flags = []
        move?.post(tap: .cghidEventTap)
        usleep(120_000)
        for n in 1...max(1, count) {
            for type in [CGEventType.leftMouseDown, .leftMouseUp] {
                let e = CGEvent(mouseEventSource: src, mouseType: type, mouseCursorPosition: pt, mouseButton: .left)
                e?.flags = []
                e?.setIntegerValueField(.mouseEventClickState, value: Int64(n))
                if type == .leftMouseDown { e?.setDoubleValueField(.mouseEventPressure, value: 1.0) }
                e?.post(tap: .cghidEventTap)
                usleep(40_000)
            }
            usleep(60_000)
        }
    }

    /// Press, hold, move in small steps with the button down, rest over the target, release (a drag-and-drop between
    /// rows of Effect Controls).
    static func drag(from a: UIPoint, to b: UIPoint) {
        let src = CGEventSource(stateID: .combinedSessionState)
        func post(_ type: CGEventType, _ x: Double, _ y: Double) {
            let e = CGEvent(mouseEventSource: src, mouseType: type, mouseCursorPosition: CGPoint(x: x, y: y), mouseButton: .left)
            e?.flags = []
            if type == .leftMouseDown || type == .leftMouseUp { e?.setIntegerValueField(.mouseEventClickState, value: 1) }
            if type != .leftMouseUp { e?.setDoubleValueField(.mouseEventPressure, value: 1.0) }
            e?.post(tap: .cghidEventTap)
        }
        post(.mouseMoved, a.x, a.y); usleep(150_000)
        post(.leftMouseDown, a.x, a.y); usleep(300_000)
        let steps = 20
        for i in 1...steps {
            let f = Double(i) / Double(steps)
            post(.leftMouseDragged, a.x + (b.x - a.x) * f, a.y + (b.y - a.y) * f)
            usleep(30_000)
        }
        usleep(400_000)
        post(.leftMouseUp, b.x, b.y); usleep(100_000)
    }

    /// Approach the point with small moves and rest there (the Object Mask tool previews the object under a hovering
    /// pointer; a click that arrives together with the move is ignored).
    static func hover(at p: UIPoint) {
        for d in stride(from: 12.0, through: 0.0, by: -3.0) { move(to: UIPoint(x: p.x - d, y: p.y - d)); usleep(30_000) }
    }

    static func cursor() -> UIPoint {
        let l = CGEvent(source: nil)?.location ?? .zero   // top-left origin, screen points
        return UIPoint(x: l.x, y: l.y)
    }

    /// A click holding modifier keys (shift/cmd/...) or a right click.
    static func clickWith(at p: UIPoint, flags: CGEventFlags, right: Bool) {
        let pt = CGPoint(x: p.x, y: p.y)
        let src = CGEventSource(stateID: .combinedSessionState)
        let (down, up, btn): (CGEventType, CGEventType, CGMouseButton) = right ? (.rightMouseDown, .rightMouseUp, .right) : (.leftMouseDown, .leftMouseUp, .left)
        for (t, f) in [(CGEventType.mouseMoved, CGEventFlags()), (down, flags), (up, flags)] {
            let e = CGEvent(mouseEventSource: src, mouseType: t, mouseCursorPosition: pt, mouseButton: btn)
            e?.flags = f
            if t != .mouseMoved { e?.setIntegerValueField(.mouseEventClickState, value: 1) }
            e?.post(tap: .cghidEventTap)
            usleep(t == down ? 140_000 : 80_000)
        }
    }

    static func button(down: Bool, at p: UIPoint) {
        let e = CGEvent(mouseEventSource: CGEventSource(stateID: .combinedSessionState), mouseType: down ? .leftMouseDown : .leftMouseUp,
                        mouseCursorPosition: CGPoint(x: p.x, y: p.y), mouseButton: .left)
        e?.flags = []
        e?.setIntegerValueField(.mouseEventClickState, value: 1)
        e?.post(tap: .cghidEventTap)
    }

    static func scroll(direction: String, amount: Int, flags: CGEventFlags = []) {
        let (dy, dx): (Int32, Int32) = switch direction { case "up": (1, 0); case "left": (0, 1); case "right": (0, -1); default: (-1, 0) }
        for _ in 0..<amount {
            let e = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 2, wheel1: dy * 3, wheel2: dx * 3, wheel3: 0)
            e?.flags = flags
            e?.post(tap: .cghidEventTap)
            usleep(40_000)
        }
    }

    static func move(to p: UIPoint) {
        let e = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: CGPoint(x: p.x, y: p.y), mouseButton: .left)
        e?.flags = []
        e?.post(tap: .cghidEventTap)
    }

    /// "cmd+r", "shift+o", "return", "o" … (US layout virtual key codes)
    static func pressShortcut(_ spec: String) {
        let parts = spec.lowercased().split(separator: "+").map(String.init)
        // Live 27.0: "R with the Control flag" alone left Premiere believing Control was still held, so the Object
        // Mask click that followed only previewed (a real Ctrl+R then click made the mask at once). Press and release
        // each modifier key like a keyboard does, with matching flags on every event.
        let mods: [(name: String, code: CGKeyCode, flag: CGEventFlags)] = [
            ("ctrl", 0x3B, .maskControl), ("shift", 0x38, .maskShift), ("alt", 0x3A, .maskAlternate),
            ("opt", 0x3A, .maskAlternate), ("cmd", 0x37, .maskCommand)]
        let held = parts.dropLast().compactMap { m in mods.first { $0.name == m } }
        guard let key = parts.last, let code = keyCodes[key] else { return }
        let src = CGEventSource(stateID: .combinedSessionState)
        func post(_ c: CGKeyCode, _ down: Bool, _ f: CGEventFlags) {
            let e = CGEvent(keyboardEventSource: src, virtualKey: c, keyDown: down)
            e?.flags = f
            e?.post(tap: .cghidEventTap)
            usleep(20_000)
        }
        var flags = CGEventFlags()
        for m in held { flags.insert(m.flag); post(m.code, true, flags) }
        post(code, true, flags)
        post(code, false, flags)
        for m in held.reversed() { flags.remove(m.flag); post(m.code, false, flags) }
    }

    /// Press a menu-bar item of `app` by title path (prefix match, ignoring "..."/"…"). Needs Accessibility.
    static func pressMenu(of app: NSRunningApplication, path: [String], exactLast: Bool = false) -> Bool {
        func attr(_ e: AXUIElement, _ name: String) -> AnyObject? {
            var v: AnyObject?
            return AXUIElementCopyAttributeValue(e, name as CFString, &v) == .success ? v : nil
        }
        func children(_ e: AXUIElement) -> [AXUIElement] { (attr(e, kAXChildrenAttribute) as? [AXUIElement]) ?? [] }
        func title(_ e: AXUIElement) -> String { (attr(e, kAXTitleAttribute) as? String) ?? "" }
        let norm = { (t: String) in t.replacingOccurrences(of: "...", with: "").replacingOccurrences(of: "…", with: "") }
        guard let barObj = attr(AXUIElementCreateApplication(app.processIdentifier), kAXMenuBarAttribute) else { return false }
        var level: [AXUIElement] = children(barObj as! AXUIElement)
        var target: AXUIElement?
        for (i, name) in path.enumerated() {
            let exact = exactLast && i == path.count - 1
            guard let hit = level.first(where: { exact ? title($0) == name : norm(title($0)).hasPrefix(norm(name)) }) else { return false }
            if i == path.count - 1 { target = hit; break }
            level = children(hit).flatMap { children($0) }   // menu bar item -> AXMenu -> items
        }
        guard let t = target else { return false }
        if let enabled = attr(t, kAXEnabledAttribute) as? Bool, !enabled { return false }
        return AXUIElementPerformAction(t, kAXPressAction as CFString) == .success
    }

    // MARK: Accessibility helpers (Premiere's own windows and controls)

    static func attr(_ e: AXUIElement, _ name: String) -> AnyObject? {
        var v: AnyObject?
        return AXUIElementCopyAttributeValue(e, name as CFString, &v) == .success ? v : nil
    }
    static func title(_ e: AXUIElement) -> String { (attr(e, kAXTitleAttribute as String) as? String) ?? "" }
    static func isFrontmost(_ app: NSRunningApplication) -> Bool {
        NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier
    }
    /// Bring `app` to the front and confirm it. Through Accessibility (AXFrontmost), which works from a background
    /// app; NSRunningApplication.activate() alone was ignored live.
    @MainActor static func bringToFront(_ app: NSRunningApplication) async -> Bool {
        if isFrontmost(app) { return true }
        AXUIElementSetAttributeValue(AXUIElementCreateApplication(app.processIdentifier), kAXFrontmostAttribute as CFString, kCFBooleanTrue)
        app.activate()
        for _ in 0..<10 {
            if isFrontmost(app) { return true }
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        return isFrontmost(app)
    }
    static func window(of app: NSRunningApplication, titleContaining needle: String) -> AXUIElement? {
        let windows = (attr(AXUIElementCreateApplication(app.processIdentifier), kAXWindowsAttribute as String) as? [AXUIElement]) ?? []
        return windows.first { title($0).lowercased().contains(needle.lowercased()) }
    }
    /// A window's frame in screen points (top-left origin), from Accessibility.
    static func frame(of e: AXUIElement) -> CGRect? {
        guard let p = attr(e, kAXPositionAttribute as String), let z = attr(e, kAXSizeAttribute as String) else { return nil }
        var pt = CGPoint.zero, sz = CGSize.zero
        guard AXValueGetValue(p as! AXValue, .cgPoint, &pt), AXValueGetValue(z as! AXValue, .cgSize, &sz) else { return nil }
        return CGRect(origin: pt, size: sz)
    }

    static func focusedWindow(of app: NSRunningApplication) -> AXUIElement? {
        guard let w = attr(AXUIElementCreateApplication(app.processIdentifier), kAXFocusedWindowAttribute as String) else { return nil }
        return (w as! AXUIElement)
    }
    static func descendants(of e: AXUIElement, role: String, depth: Int = 8) -> [AXUIElement] {
        guard depth > 0 else { return [] }
        var out: [AXUIElement] = []
        for c in (attr(e, kAXChildrenAttribute as String) as? [AXUIElement]) ?? [] {
            if (attr(c, kAXRoleAttribute as String) as? String) == role { out.append(c) }
            out += descendants(of: c, role: role, depth: depth - 1)
        }
        return out
    }
    static func press(button name: String, in e: AXUIElement) {
        if let b = descendants(of: e, role: kAXButtonRole as String).first(where: { title($0) == name }) {
            AXUIElementPerformAction(b, kAXPressAction as CFString)
        }
    }

    static func typeText(_ s: String) {
        for ch in s.unicodeScalars {
            var u = UniChar(ch.value)
            for down in [true, false] {
                let e = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: down)
                e?.flags = []
                e?.keyboardSetUnicodeString(stringLength: 1, unicodeString: &u)
                e?.post(tap: .cghidEventTap)
            }
        }
    }

    static let keyCodes: [String: CGKeyCode] = [
        "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
        "e": 14, "r": 15, "y": 16, "t": 17, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45,
        "m": 46, "return": 36, "tab": 48, "space": 49, "escape": 53,
        "delete": 117, "backspace": 51, "pageup": 116, "pagedown": 121, "f1": 122, "f2": 120, "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119,
        "=": 24, "-": 27, ".": 47, ",": 43, "\\": 42, "/": 44, "[": 33, "]": 30, ";": 41, "'": 39,
        "1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22, "7": 26, "8": 28, "9": 25, "0": 29,
    ]
}
