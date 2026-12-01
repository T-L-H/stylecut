import Foundation
import StyleCutKit

/// Owns every Production.json under <root>/Productions. All writes are serialised through this actor
/// and merged at the JSON level, so fields written by the backend or the Premiere panel survive.
actor ManifestStore {
    let root: URL
    init(root: URL) { self.root = root }

    var productionsDir: URL { root.appendingPathComponent("Productions", isDirectory: true) }

    func folder(for productionId: String) throws -> URL? {
        let fm = FileManager.default
        guard let dirs = try? fm.contentsOfDirectory(at: productionsDir, includingPropertiesForKeys: nil) else { return nil }
        for d in dirs {
            let f = d.appendingPathComponent("Production.json")
            guard let data = try? Data(contentsOf: f), let v = try? JSONDecoder().decode(JSONValue.self, from: data) else { continue }
            if v["production"]?["productionId"]?.stringValue == productionId { return d }
        }
        return nil
    }

    func load(_ productionId: String) throws -> (URL, JSONValue)? {
        guard let dir = try folder(for: productionId) else { return nil }
        let data = try Data(contentsOf: dir.appendingPathComponent("Production.json"))
        return (dir, try JSONDecoder().decode(JSONValue.self, from: data))
    }

    /// Merge a device manifest; creates the production folder on first contact.
    func mergeFromDevice(_ phone: JSONValue) throws -> (URL, ProductionManifest) {
        guard let pid = phone["production"]?["productionId"]?.stringValue else { throw BridgeError.badManifest }
        var dir: URL
        var mac: JSONValue? = nil
        if let loaded = try load(pid) { dir = loaded.0; mac = loaded.1 }
        else {
            let name = phone["production"]?["folderName"]?.stringValue ?? Slug.make(phone["production"]?["name"]?.stringValue ?? "Production", fallback: "Production")
            let taken = Set((try? FileManager.default.contentsOfDirectory(atPath: productionsDir.path)) ?? [])
            dir = productionsDir.appendingPathComponent(Slug.unique(name, taken: taken), isDirectory: true)
        }
        let merged = ManifestMerge.merge(mac: mac, phone: phone)
        try write(merged, to: dir)
        return (dir, try merged.decode(ProductionManifest.self))
    }

    /// Record a verified asset: path, hash, size, media info. Only Mac-owned fields are touched.
    func markVerified(productionId: String, assetId: String, relativePath: String, sha256: String, byteSize: Int,
                      media: [String: JSONValue]) throws {
        guard let loaded = try load(productionId) else { throw BridgeError.unknownProduction }
        let dir = loaded.0
        var v = loaded.1
        var assets = v["assets"]?.arrayValue ?? []
        guard let i = assets.firstIndex(where: { $0["assetId"]?.stringValue == assetId }) else { throw BridgeError.unknownAsset }
        assets[i]["relativePath"] = .string(relativePath)
        assets[i]["sha256"] = .string(sha256)
        assets[i]["byteSize"] = .number(Double(byteSize))
        assets[i]["transferState"] = .string("verified")
        for (k, val) in media { assets[i][k] = val }
        v["assets"] = .array(assets)
        v["production"]?["updatedAt"] = .string(ISO8601.now())
        try write(v, to: dir)
    }

    func existingAsset(withHash sha: String, productionId: String) throws -> String? {
        guard let doc = try load(productionId)?.1 else { return nil }
        return doc["assets"]?.arrayValue?.first(where: { $0["sha256"]?.stringValue == sha && $0["transferState"]?.stringValue == "verified" })?["relativePath"]?.stringValue
    }

    func allProductions() -> [(URL, ProductionManifest)] {
        let fm = FileManager.default
        guard let dirs = try? fm.contentsOfDirectory(at: productionsDir, includingPropertiesForKeys: nil) else { return [] }
        return dirs.compactMap { d in
            guard let data = try? Data(contentsOf: d.appendingPathComponent("Production.json")),
                  let m = try? JSONDecoder().decode(ProductionManifest.self, from: data) else { return nil }
            return (d, m)
        }
    }

    private func write(_ v: JSONValue, to dir: URL) throws {
        try atomicWrite(JSONEncoder.stylecut.encode(v), to: dir.appendingPathComponent("Production.json"))
    }
}

enum BridgeError: LocalizedError {
    case badManifest, unknownProduction, unknownAsset, hashMismatch, notPaired, io(String)
    var errorDescription: String? {
        switch self {
        case .badManifest: return "Device sent an invalid production manifest."
        case .unknownProduction: return "Unknown production (send the manifest first)."
        case .unknownAsset: return "Asset is not in the production manifest."
        case .hashMismatch: return "File failed SHA-256 verification."
        case .notPaired: return "Device is not paired."
        case .io(let s): return s
        }
    }
}
