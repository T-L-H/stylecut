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

    private var escMonitor: Any?

    func start() {
        // Esc anywhere aborts: the assist is switched off until the user enables it again.
        escMonitor = NSEvent.addGlobalMonitorForEvents(matching: .keyDown) { [weak self] e in
            if e.keyCode == 53 { Task { @MainActor in self?.enabled = false; self?.status = "Stopped (Esc)" } }
        }
        try? FileManager.default.createDirectory(at: inbox, withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: outbox, withIntermediateDirectories: true)
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in Task { @MainActor in await self?.poll() } }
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
        guard enabled, !calibrating else { return }
        let files = (try? FileManager.default.contentsOfDirectory(at: inbox, includingPropertiesForKeys: nil))?
            .filter { $0.pathExtension == "json" }.sorted { $0.lastPathComponent < $1.lastPathComponent } ?? []
        guard let f = files.first, let data = try? Data(contentsOf: f),
              let req = try? JSONDecoder().decode(UIAssistRequest.self, from: data) else { return }
        try? FileManager.default.removeItem(at: f)
        let result = await handle(req)
        if let d = try? JSONEncoder().encode(result) {
            try? d.write(to: outbox.appendingPathComponent("\(req.requestId).json"), options: .atomic)
        }
        status = "\(req.action.rawValue) \(req.slotId): \(result.status.rawValue) — \(result.detail)"
    }

    private func handle(_ req: UIAssistRequest) async -> UIAssistResult {
        if let why = req.refusalReason() { return .init(requestId: req.requestId, status: .refused, detail: why) }
        guard hasAccessibility else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Grant Accessibility permission to StyleCut Bridge")
        }
        guard let app = premiereApp() else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere Pro is not running")
        }
        app.activate()
        try? await Task.sleep(nanoseconds: 400_000_000)
        switch req.action {
        case .objectMask: return await objectMask(req)
        case .setSpeed: return await setSpeed(req)
        }
    }

    private func premiereApp() -> NSRunningApplication? {
        NSWorkspace.shared.runningApplications.first {
            ($0.bundleIdentifier ?? "").hasPrefix("com.adobe.PremierePro") || ($0.localizedName ?? "").contains("Premiere Pro")
        }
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
        // Make sure the Program panel is visible before clicking into it.
        guard let shot = await captureScreen() else {
            // Live: without Screen Recording permission the capture fails; say so instead of "not visible".
            return .init(requestId: req.requestId, status: .needsUser,
                         detail: "Allow Screen Recording for StyleCut Bridge (System Settings › Privacy & Security › Screen & System Audio Recording), then retry")
        }
        guard Self.findText(in: shot.image, matching: { $0.hasPrefix("Program") }) != nil else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Program Monitor not visible on screen")
        }
        // Where to click: the person Vision finds in the Program Monitor on the frame being shown (the exact frame,
        // after every nest, scale and position); else the backend's estimate from the footage (median over the take).
        var point: UIPoint? = Self.personPoint(in: shot, monitor: view)
        var how = "person (or foreground subject) detected in the Program Monitor"
        if point == nil, let subj = req.subject, let sw = req.sourceWidth, let sh = req.sourceHeight {
            point = ProgramMonitorGeometry.subjectScreenPoint(
                subjectNorm: subj, sourceWidth: sw, sourceHeight: sh, scalePercent: req.scalePercent ?? 100,
                positionPx: req.positionPx ?? UIPoint(x: req.frameWidth / 2, y: req.frameHeight / 2),
                frameWidth: req.frameWidth, frameHeight: req.frameHeight, monitorView: view)
            how = "estimated subject position (no person detected on screen)"
        }
        guard let point else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "no person found in the Program Monitor and no subject estimate")
        }
        // Effect Controls lists each mask as "Object Mask (01)", "(02)", …: count them now to see a new one appear.
        let masksBefore = Self.countText(in: shot.image, matching: Self.isMaskLabel)
        Input.pressShortcut(objectMaskShortcut)
        try? await Task.sleep(nanoseconds: 300_000_000)
        guard Input.isFrontmost(app) else {
            return .init(requestId: req.requestId, status: .needsUser, detail: "Premiere lost focus, so nothing was clicked")
        }
        Input.click(at: point, hoverSec: 1.5)
        try? await Task.sleep(nanoseconds: 1_500_000_000)  // selection preview
        // Live 27.0: the first Object Mask in a project shows an "Object Mask Data Storage" notice; dismiss it with OK.
        if let shot2 = await captureScreen(),
           Self.findText(in: shot2.image, matching: { $0.contains("Object Mask Data Storage") }) != nil,
           let ok = Self.findText(in: shot2.image, matching: { $0.trimmingCharacters(in: .whitespaces) == "OK" }) {
            Input.click(at: shot2.toScreen(ok))
            try? await Task.sleep(nanoseconds: 500_000_000)
        }
        // Live 27.0 (short2_1 copy): the mask is committed ("Create mask" in History, "Object Mask (01)" under Effect
        // Controls › Unassigned Masks) only some seconds after the click; when the panel moved on to the next clip at
        // once, no mask was ever created. Wait until a new mask label shows, resting the pointer just below the
        // Program Monitor after a few seconds (a pointer still hovering the frame kept the preview up).
        var seen = false
        let start = Date()
        var nudged = false
        while Date().timeIntervalSince(start) < 20 {
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            if let s = await captureScreen() {
                if Self.findText(in: s.image, matching: { $0.contains("Object Mask Data Storage") }) != nil,
                   let ok = Self.findText(in: s.image, matching: { $0.trimmingCharacters(in: .whitespaces) == "OK" }),
                   Input.isFrontmost(app) {
                    Input.click(at: s.toScreen(ok))
                    continue
                }
                if Self.countText(in: s.image, matching: Self.isMaskLabel) > masksBefore { seen = true; break }
            }
            if !nudged && Date().timeIntervalSince(start) > 4 && Input.isFrontmost(app) {
                Input.move(to: UIPoint(x: view.x + view.width / 2, y: view.y + view.height + 40))
                nudged = true
            }
        }
        // Tracking is started from the icon-only buttons on the "Tracker" row; there is no "Track" text button, and
        // clicking the "Tracker" label does nothing. So never report tracking as started; hand it to the user.
        guard seen else {
            return .init(requestId: req.requestId, status: .needsUser,
                         detail: "clicked the \(how) but no new Object Mask appeared in Effect Controls within 20 s",
                         clickedAt: point, maskSeen: false)
        }
        return .init(requestId: req.requestId, status: .needsUser,
                     detail: "Object Mask created at the \(how) (seen in Effect Controls); start tracking with the ▶ button on the Tracker row",
                     clickedAt: point, maskSeen: true)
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
            if attempt == 0, Input.isFrontmost(app) { Input.pressShortcut("shift+3") }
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
    static func personPoint(in shot: Shot, monitor view: UIRect) -> UIPoint? {
        let scale = CGFloat(shot.image.width) / shot.frame.width
        let crop = CGRect(x: (view.x - shot.frame.minX) * scale, y: (view.y - shot.frame.minY) * scale,
                          width: view.width * scale, height: view.height * scale).integral
        guard let img = shot.image.cropping(to: crop) else { return nil }
        let req = VNDetectHumanRectanglesRequest()
        req.upperBodyOnly = false
        try? VNImageRequestHandler(cgImage: img).perform([req])
        if let best = (req.results ?? []).max(by: { $0.boundingBox.width * $0.boundingBox.height < $1.boundingBox.width * $1.boundingBox.height }) {
            let b = best.boundingBox   // normalised, bottom-left origin
            return UIPoint(x: view.x + b.midX * view.width, y: view.y + (1 - (b.minY + b.height * 0.62)) * view.height)
        }
        // Live (short2_1, Nested Sequence 05): a dark, blue-lit performer half out of frame at the right edge; the
        // human-rectangle, body-pose and face detectors found nothing, the foreground subject mask found him.
        guard let p = foregroundPoint(in: img) else { return nil }
        return UIPoint(x: view.x + p.x * view.width, y: view.y + p.y * view.height)
    }

    /// The largest foreground subject Vision separates from the background, as a normalised top-left-origin point
    /// that lies ON the subject (its centroid, moved to the nearest subject pixel when the shape is hollow there).
    static func foregroundPoint(in img: CGImage) -> CGPoint? {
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
        return CGPoint(x: Double(on.0) / Double(b.w), y: Double(on.1) / Double(b.h))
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
        let src = CGEventSource(stateID: .hidSystemState)
        func post(_ type: CGEventType, _ at: CGPoint) {
            let e = CGEvent(mouseEventSource: src, mouseType: type, mouseCursorPosition: at, mouseButton: .left)
            e?.flags = []
            if type == .leftMouseDown || type == .leftMouseUp { e?.setIntegerValueField(.mouseEventClickState, value: 1) }
            e?.post(tap: .cghidEventTap)
        }
        if hoverSec > 0 {
            // A small approach so the app sees real movement over the frame, then rest on the target.
            for d in stride(from: 12.0, through: 0.0, by: -3.0) { post(.mouseMoved, CGPoint(x: pt.x - d, y: pt.y - d)); usleep(30_000) }
            usleep(useconds_t(hoverSec * 1_000_000))
        } else {
            post(.mouseMoved, pt)
        }
        post(.leftMouseDown, pt)
        usleep(90_000)
        post(.leftMouseUp, pt)
    }

    static func move(to p: UIPoint) {
        let e = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: CGPoint(x: p.x, y: p.y), mouseButton: .left)
        e?.flags = []
        e?.post(tap: .cghidEventTap)
    }

    /// "cmd+r", "shift+o", "return", "o" … (US layout virtual key codes)
    static func pressShortcut(_ spec: String) {
        let parts = spec.lowercased().split(separator: "+").map(String.init)
        var flags = CGEventFlags()
        for m in parts.dropLast() {
            switch m { case "cmd": flags.insert(.maskCommand); case "shift": flags.insert(.maskShift)
            case "alt", "opt": flags.insert(.maskAlternate); case "ctrl": flags.insert(.maskControl); default: break }
        }
        guard let key = parts.last, let code = keyCodes[key] else { return }
        for down in [true, false] {
            let e = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down)
            e?.flags = flags
            e?.post(tap: .cghidEventTap)
        }
        if !flags.isEmpty {
            // Release the modifiers explicitly so they don't stick to the next event.
            let release = CGEvent(keyboardEventSource: nil, virtualKey: 0x3B, keyDown: false)
            release?.type = .flagsChanged
            release?.flags = []
            release?.post(tap: .cghidEventTap)
        }
    }

    /// Press a menu-bar item of `app` by title path (prefix match, ignoring "..."/"…"). Needs Accessibility.
    static func pressMenu(of app: NSRunningApplication, path: [String]) -> Bool {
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
            guard let hit = level.first(where: { norm(title($0)).hasPrefix(norm(name)) }) else { return false }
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
        "1": 18, "2": 19, "3": 20, "4": 21, "5": 23, "6": 22, "7": 26, "8": 28, "9": 25, "0": 29,
    ]
}
