import Foundation

/// Merge a phone manifest into the Mac's Production.json (docs/PROTOCOL.md §1 "Manifest merge").
/// Works on JSONValue trees so fields owned by the Mac/backend/panel are never lost.
public enum ManifestMerge {
    /// Fields the Mac side owns, per entity collection. Everything else comes from the phone.
    public static let macOwned: [String: Set<String>] = [
        "assets": ["relativePath", "sha256", "byteSize", "transferState", "video", "audio", "durationSec", "premiereProjectItemIds"],
        "songs": ["durationSec", "bpm", "referenceStatus", "replicationStatus"],
        "takes": [],
    ]
    /// Sub-fields of take.sync owned by the Mac (backend analysis + user corrections in Premiere).
    public static let macOwnedSync: Set<String> = ["measured", "songTrack", "metadataOffsetSec", "appliedOffsetSec", "appliedSource", "decision", "decidedAt", "manualOffsetSec"]

    static let idKey = ["songs": "songId", "angles": "angleId", "takes": "takeId", "assets": "assetId", "recordingSessions": "recordingSessionId"]

    public static func merge(mac: JSONValue?, phone: JSONValue) -> JSONValue {
        guard var result = mac, case .object = result else { return phone }
        result["schemaVersion"] = phone["schemaVersion"] ?? result["schemaVersion"]
        result["production"] = mergeObject(mac: result["production"], phone: phone["production"], owned: [])
        var detached = result["detached"]?.arrayValue ?? []
        for (collection, key) in idKey {
            let macItems = result[collection]?.arrayValue ?? []
            let phoneItems = phone[collection]?.arrayValue ?? []
            var byId: [String: JSONValue] = [:]
            for m in macItems { if let id = m[key]?.stringValue { byId[id] = m } }
            var out: [JSONValue] = []
            var seen = Set<String>()
            for p in phoneItems {                       // phone order is the display order
                guard let id = p[key]?.stringValue else { continue }
                seen.insert(id)
                var merged = mergeObject(mac: byId[id], phone: p, owned: macOwned[collection] ?? [])
                if collection == "takes" {
                    merged["sync"] = mergeObject(mac: byId[id]?["sync"], phone: p["sync"], owned: macOwnedSync)
                }
                out.append(merged)
            }
            for m in macItems {                          // never delete on the Mac
                guard let id = m[key]?.stringValue, !seen.contains(id) else { continue }
                if collection == "assets" { out.append(m) }   // assets are records of media on disk: keep in place
                else {
                    detached.append(.object(["kind": .string(collection), "entity": m, "at": .string(ISO8601.now()),
                                             "reason": .string("missing from device manifest")]))
                }
            }
            result[collection] = .array(out)
        }
        if !detached.isEmpty { result["detached"] = .array(detached) }
        return result
    }

    static func mergeObject(mac: JSONValue?, phone: JSONValue?, owned: Set<String>) -> JSONValue {
        guard let phone, case .object(let p) = phone else { return mac ?? .null }
        guard let mac, case .object(let m) = mac else { return phone }
        var out = m
        for (k, v) in p where !owned.contains(k) { out[k] = v }
        for k in owned { if let v = m[k], v != .null { out[k] = v } else if let v = p[k] { out[k] = v } }
        return .object(out)
    }
}
