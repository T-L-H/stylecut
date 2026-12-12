import AppKit
import Foundation
import ScreenCaptureKit
import StyleCutKit

/// The live mirror (StyleCutKit Live.swift): while a phone watches, a picture of Premiere's main window about twice a
/// second, with the run's progress. Only Premiere Pro's own window (never the Beta, never the rest of the screen), and
/// only while someone is watching. "Something's wrong" from the phone is written for the supervisor
/// (<root>/.backend/supervisor/shouts/<id>.json + the picture the editor saw).
@MainActor
final class LiveMirror {
    unowned let service: BridgeService
    private var watchers: [ObjectIdentifier: PeerSession] = [:]
    private var timer: Timer?
    private var capturing = false
    private(set) var lastJPEG: Data?
    private(set) var lastAt: String?

    init(service: BridgeService) { self.service = service }

    func set(_ s: PeerSession, on: Bool) {
        if on { watchers[ObjectIdentifier(s)] = s } else { watchers[ObjectIdentifier(s)] = nil }
        if watchers.isEmpty { timer?.invalidate(); timer = nil; return }
        if timer == nil {
            service.note("Live mirror: a phone is watching")
            timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
                Task { @MainActor in await self?.tick() }
            }
            Task { await tick() }
        }
    }

    func ended(_ s: PeerSession) { set(s, on: false) }

    private func tick() async {
        guard !capturing, !watchers.isEmpty else { return }
        capturing = true
        defer { capturing = false }
        let (status, running) = runStatus()
        let at = ISO8601DateFormatter().string(from: Date())
        let (seqs, paused, reply) = extras()
        var info = LiveFrameInfo(at: at, width: 0, height: 0, premiere: false, status: status, running: running, areas: [:],
                                 sequences: seqs, paused: paused, reply: reply)
        var jpeg = Data()
        if let (img, frame) = await Self.capturePremiere(), let data = Self.jpeg(img) {
            info.width = img.width; info.height = img.height; info.premiere = true
            info.areas = LiveFrame.areas(monitor: Self.normalised(UIAssistRunner.loadMonitorRect(), in: frame))
            jpeg = data
            lastJPEG = data; lastAt = at
        }
        let payload = LiveFrame.encode(info, jpeg)
        for s in watchers.values { s.connection.sendMessage(.liveFrame, payload) }
    }

    /// "Step 12 of 56 · set text" from the panel's run journal (uiassist/run.json).
    private func runStatus() -> (String?, Bool) {
        let url = service.store.root.appendingPathComponent(".backend/uiassist/run.json")
        guard let d = try? Data(contentsOf: url), let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return (nil, false) }
        let state = j["state"] as? String ?? ""
        let running = state == "running"
        let step = j["step"] as? Int, steps = j["steps"] as? Int
        let action = (j["action"] as? String)?.replacingOccurrences(of: "_", with: " ")
        if running, (j["paused"] as? Bool) == true {
            return ("Paused · " + ((j["pauseNote"] as? String) ?? "watching the timeline"), true)
        }
        if running, let step, let steps {
            return ("Step \(min(step + 1, steps)) of \(steps)" + (action.map { " · \($0)" } ?? ""), true)
        }
        return (state.isEmpty ? nil : "Run \(state)", false)
    }

    /// Premiere Pro's largest window, even when another app covers it or it is on another Space.
    static func capturePremiere() async -> (CGImage, CGRect)? {
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
            let wins = content.windows.filter { w in
                guard let id = w.owningApplication?.bundleIdentifier, id.hasPrefix("com.adobe.PremierePro."),
                      !id.lowercased().contains("beta") else { return false }
                return w.windowLayer == 0 && w.frame.width > 500 && w.frame.height > 300
            }
            guard let win = wins.max(by: { $0.frame.width * $0.frame.height < $1.frame.width * $1.frame.height }) else { return nil }
            let cfg = SCStreamConfiguration()
            let w = min(1280.0, win.frame.width * 2)
            cfg.width = Int(w)
            cfg.height = Int(w * win.frame.height / win.frame.width)
            cfg.showsCursor = true      // the editor sees where StyleCut is clicking
            let img = try await SCScreenshotManager.captureImage(contentFilter: SCContentFilter(desktopIndependentWindow: win), configuration: cfg)
            return (img, win.frame)
        } catch { return nil }
    }

    static func jpeg(_ img: CGImage, quality: Double = 0.55) -> Data? {
        NSBitmapImageRep(cgImage: img).representation(using: .jpeg, properties: [.compressionFactor: quality])
    }

    /// A screen rect (points, top-left origin) as 0…1 of the window's picture.
    static func normalised(_ r: UIRect?, in frame: CGRect) -> UIRect? {
        guard let r, frame.width > 0, frame.height > 0 else { return nil }
        return UIRect(x: (r.x - frame.minX) / frame.width, y: (r.y - frame.minY) / frame.height,
                      width: r.width / frame.width, height: r.height / frame.height)
    }

    /// The editor's "something's wrong": a file for the supervisor, with the last picture sent.
    /// "Watch timeline": the panel picks it up between two steps (premiere/src/watchTimeline.js).
    func watch(_ r: WatchTimelineRequest) -> WatchTimelineAck {
        let dir = service.store.root.appendingPathComponent(".backend/watch/requests", isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let data = try JSONEncoder().encode(r)
            let tmp = dir.appendingPathComponent(".\(r.requestId).tmp")
            try data.write(to: tmp)
            try FileManager.default.moveItem(at: tmp, to: dir.appendingPathComponent("\(r.requestId).json"))
            service.note("Live mirror: the editor wants to watch the timeline")
            return WatchTimelineAck(requestId: r.requestId, ok: true)
        } catch {
            return WatchTimelineAck(requestId: r.requestId, ok: false, reason: error.localizedDescription)
        }
    }

    /// The run's timelines and pause from run.json; StyleCut's last reply when it is under 2 minutes old.
    private func extras() -> ([LiveSequence]?, Bool, LiveReply?) {
        let root = service.store.root
        var seqs: [LiveSequence]? = nil, paused = false
        if let d = try? Data(contentsOf: root.appendingPathComponent(".backend/uiassist/run.json")),
           let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] {
            paused = (j["paused"] as? Bool) == true && (j["state"] as? String) == "running"
            seqs = (j["sequences"] as? [[String: Any]])?.compactMap { e in
                guard let id = e["sequenceId"] as? String, let n = e["name"] as? String else { return nil }
                return LiveSequence(sequenceId: id, name: n)
            }
        }
        var reply: LiveReply? = nil
        if let d = try? Data(contentsOf: root.appendingPathComponent(".backend/supervisor/replies/latest.json")),
           let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
           let at = j["at"] as? String, let text = j["reply"] as? String, !text.isEmpty {
            let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
            let when = f.date(from: at) ?? ISO8601DateFormatter().date(from: at)
            if let w = when, Date().timeIntervalSince(w) < 120 { reply = LiveReply(at: at, note: j["note"] as? String, reply: text) }
        }
        return (seqs, paused, reply)
    }

    func record(_ shout: Shout) -> ShoutAck {
        if let why = shout.refusalReason { return ShoutAck(shoutId: shout.shoutId, ok: false, reason: why) }
        let dir = service.store.root.appendingPathComponent(".backend/supervisor/shouts", isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            var doc: [String: Any] = ["shoutId": shout.shoutId, "note": shout.note, "at": shout.at,
                                      "deviceId": shout.deviceId ?? "", "frameAt": shout.frameAt ?? lastAt ?? ""]
            if let j = lastJPEG {
                let img = dir.appendingPathComponent("\(shout.shoutId).jpg")
                try j.write(to: img, options: .atomic)
                doc["image"] = img.path
            }
            let data = try JSONSerialization.data(withJSONObject: doc)
            let tmp = dir.appendingPathComponent(".\(shout.shoutId).tmp")
            try data.write(to: tmp)
            try FileManager.default.moveItem(at: tmp, to: dir.appendingPathComponent("\(shout.shoutId).json"))
            service.note("Live mirror: the editor says “\(shout.note)”")
            return ShoutAck(shoutId: shout.shoutId, ok: true)
        } catch {
            return ShoutAck(shoutId: shout.shoutId, ok: false, reason: error.localizedDescription)
        }
    }
}
