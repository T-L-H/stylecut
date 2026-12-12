import Foundation
import StyleCutKit

/// Sends an Apple push for new phone questions while StyleCut is not open on the phone.
/// Setup: put the APNs key downloaded from developer.apple.com › Certificates, IDs & Profiles › Keys
/// ("AuthKey_XXXXXXXXXX.p8") in ~/StyleCut/.backend/push/. The key id comes from the file name; the team is the
/// app's own (project.yml), or "teamId" in push/apns.json.
@MainActor
final class PushNotifier {
    struct Device: Codable { var token: String; var sandbox: Bool }
    private let dir: URL
    private var devices: [String: Device]
    private var seen: Set<String>
    private var jwt: (token: String, at: Date)?
    private let note: (String) -> Void
    static let defaultTeamId = "469VLNP4K9"

    init(root: URL, note: @escaping (String) -> Void) {
        dir = root.appendingPathComponent(".backend/push", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        devices = (try? JSONDecoder().decode([String: Device].self, from: Data(contentsOf: dir.appendingPathComponent("devices.json")))) ?? [:]
        seen = Set((try? JSONDecoder().decode([String].self, from: Data(contentsOf: dir.appendingPathComponent("seen.json")))) ?? [])
        self.note = note
    }

    private var keyFile: URL? {
        (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil))?
            .first { APNs.keyId(fromFilename: $0.lastPathComponent) != nil }
    }
    var isReady: Bool { keyFile != nil }

    func register(deviceId: String, _ r: PushRegistration) {
        guard let t = r.deviceToken, !t.isEmpty, devices[deviceId]?.token != t || devices[deviceId]?.sandbox != r.sandbox else { return }
        devices[deviceId] = Device(token: t, sandbox: r.sandbox)
        save()
    }

    /// Called with every open question: pushes once for the ones not seen before, unless a phone shows StyleCut.
    func questionsChanged(_ items: [ReviewItem], phoneOnScreen: Bool) {
        let ids = items.map(\.itemId)
        let new = ids.filter { !seen.contains($0) }
        seen.formUnion(new)
        if !new.isEmpty { save() }
        guard APNs.shouldPush(newItemIds: new, phoneOnScreen: phoneOnScreen), !devices.isEmpty else { return }
        guard let keyFile, let keyId = APNs.keyId(fromFilename: keyFile.lastPathComponent),
              let pem = try? String(contentsOf: keyFile, encoding: .utf8) else { return }
        let team = ((try? JSONSerialization.jsonObject(with: Data(contentsOf: dir.appendingPathComponent("apns.json")))) as? [String: Any])?["teamId"] as? String
            ?? Self.defaultTeamId
        let token: String
        if let j = jwt, Date().timeIntervalSince(j.at) < 45 * 60 { token = j.token } else {
            do { token = try APNs.jwt(keyPEM: pem, keyId: keyId, teamId: team, issuedAt: Date()); jwt = (token, Date()) }
            catch { note("Push: the APNs key could not be read (\(error.localizedDescription))"); return }
        }
        let body = APNs.payload(newQuestions: new.count, itemId: new[0])
        for (deviceId, d) in devices {
            var req = URLRequest(url: APNs.url(token: d.token, sandbox: d.sandbox))
            req.httpMethod = "POST"
            req.httpBody = body
            req.setValue("bearer \(token)", forHTTPHeaderField: "authorization")
            req.setValue(APNs.topic, forHTTPHeaderField: "apns-topic")
            req.setValue("alert", forHTTPHeaderField: "apns-push-type")
            req.setValue("10", forHTTPHeaderField: "apns-priority")
            req.setValue("stylecut-questions", forHTTPHeaderField: "apns-collapse-id")
            Task { [weak self] in
                do {
                    let (data, resp) = try await URLSession.shared.data(for: req)
                    let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
                    await MainActor.run {
                        guard let self else { return }
                        if code == 200 { self.note("Push sent to the phone (\(new.count) new question(s))"); return }
                        let reason = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["reason"] as? String ?? "HTTP \(code)"
                        self.note("Push refused by Apple: \(reason)")
                        if code == 410 || reason == "BadDeviceToken" { self.devices[deviceId] = nil; self.save() }
                        if code == 403 { self.jwt = nil }
                    }
                } catch { await MainActor.run { self?.note("Push not sent: \(error.localizedDescription)") } }
            }
        }
    }

    private func save() {
        try? JSONEncoder().encode(devices).write(to: dir.appendingPathComponent("devices.json"), options: .atomic)
        try? JSONEncoder().encode(Array(seen.suffix(2000))).write(to: dir.appendingPathComponent("seen.json"), options: .atomic)
    }
}
