import Foundation
import Security
import CoreImage
import AppKit
import StyleCutKit

/// Pairing secret persisted in the login Keychain (never in plain files).
enum PairingKeychain {
    static let service = "com.stylecut.bridge.pairing"

    static func loadOrCreate() -> PairingPayload {
        if let p = load() { return p }
        let p = PairingPayload.generate(bridgeId: UUID().uuidString.lowercased(), hostName: Host.current().localizedName ?? "Mac")
        save(p)
        return p
    }

    static func load() -> PairingPayload? {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne]
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data,
              let s = String(data: data, encoding: .utf8), let url = URL(string: s) else { return nil }
        return PairingPayload(url: url)
    }

    static func save(_ p: PairingPayload) {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service]
        SecItemDelete(base as CFDictionary)
        var add = base
        add[kSecValueData as String] = Data(p.url.absoluteString.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        SecItemAdd(add as CFDictionary, nil)
    }

    /// Revokes every paired iPhone by rotating the secret (devices must scan the new QR code).
    static func rotate() -> PairingPayload {
        let p = PairingPayload.generate(bridgeId: UUID().uuidString.lowercased(), hostName: Host.current().localizedName ?? "Mac")
        save(p)
        return p
    }

    static func qrImage(for p: PairingPayload) -> NSImage? {
        guard let f = CIFilter(name: "CIQRCodeGenerator") else { return nil }
        f.setValue(Data(p.url.absoluteString.utf8), forKey: "inputMessage")
        f.setValue("M", forKey: "inputCorrectionLevel")
        guard let img = f.outputImage?.transformed(by: CGAffineTransform(scaleX: 8, y: 8)) else { return nil }
        let rep = NSCIImageRep(ciImage: img)
        let ns = NSImage(size: rep.size)
        ns.addRepresentation(rep)
        return ns
    }
}

/// Launches and supervises `stylecut-backend serve` (UXP cannot start processes itself).
@MainActor
final class BackendLauncher: ObservableObject {
    @Published var running = false
    @Published var lastOutput = ""
    private var process: Process?
    var executable: URL
    var root: URL

    init(executable: URL, root: URL) { self.executable = executable; self.root = root }

    func start() {
        guard process == nil else { return }
        guard FileManager.default.isExecutableFile(atPath: executable.path) else {
            lastOutput = "Backend not found at \(executable.path). Set the path in Settings (…/.venv/bin/stylecut-backend)."
            return
        }
        lastOutput = ""   // a new start: don't keep showing the previous run's error
        let p = Process()
        p.executableURL = executable
        p.arguments = ["serve", "--root", root.path]
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            // EOF: availableData is empty forever after the backend exits. Without this the handler fires in a
            // tight loop and floods the main actor (live finding: Bridge hung at 130 % CPU after Stop).
            if data.isEmpty { h.readabilityHandler = nil; return }
            let s = String(data: data, encoding: .utf8) ?? ""
            Task { @MainActor in self?.lastOutput = String(((self?.lastOutput ?? "") + s).suffix(4000)) }
        }
        p.terminationHandler = { [weak self] _ in
            pipe.fileHandleForReading.readabilityHandler = nil
            Task { @MainActor in self?.running = false; self?.process = nil }
        }
        do { try p.run(); process = p; running = true } catch { lastOutput = "Could not start backend: \(error.localizedDescription)" }
    }

    func stop() { process?.terminate(); process = nil; running = false }
}

/// AirDrop fallback: import a `.stylecutpkg` (zip: manifest.json + media/<assetId>.<ext>).
enum PackageImporter {
    struct Result { var imported: [String] = []; var failed: [(String, String)] = []; var unassigned: [String] = [] }

    static func importPackage(_ zip: URL, store: ManifestStore, receiverRoot: URL) async throws -> Result {
        let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("stylecutpkg-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmp) }
        let unzip = Process()
        unzip.executableURL = URL(fileURLWithPath: "/usr/bin/ditto")
        unzip.arguments = ["-x", "-k", zip.path, tmp.path]
        try unzip.run()
        unzip.waitUntilExit()
        guard unzip.terminationStatus == 0 else { throw BridgeError.io("Could not unzip package") }
        let pkgRoot = (try? FileManager.default.contentsOfDirectory(at: tmp, includingPropertiesForKeys: nil))?
            .first(where: { FileManager.default.fileExists(atPath: $0.appendingPathComponent("manifest.json").path) }) ?? tmp
        var result = Result()
        let mediaDir = pkgRoot.appendingPathComponent("media")
        let files = (try? FileManager.default.contentsOfDirectory(at: mediaDir, includingPropertiesForKeys: nil)) ?? []
        guard let data = try? Data(contentsOf: pkgRoot.appendingPathComponent("manifest.json")),
              let phone = try? JSONDecoder().decode(JSONValue.self, from: data) else {
            // No manifest: keep files for manual assignment
            let dest = receiverRoot.appendingPathComponent("Unassigned/\(zip.deletingPathExtension().lastPathComponent)")
            try FileManager.default.createDirectory(at: dest, withIntermediateDirectories: true)
            for f in files { try FileManager.default.copyItem(at: f, to: dest.appendingPathComponent(f.lastPathComponent)); result.unassigned.append(f.lastPathComponent) }
            return result
        }
        let (dir, manifest) = try await store.mergeFromDevice(phone)
        for f in files {
            let assetId = f.deletingPathExtension().lastPathComponent
            guard let asset = manifest.assets.first(where: { $0.assetId == assetId }) else { result.unassigned.append(f.lastPathComponent); continue }
            do {
                let sha = try FileHash.sha256(of: f)
                if let expected = asset.sha256, expected != sha { result.failed.append((f.lastPathComponent, "hash mismatch")); continue }
                let rel = "\(Organizer.destinationFolder(for: asset, in: manifest))/\(Organizer.fileName(for: asset, in: manifest))"
                let dest = dir.appendingPathComponent(rel)
                try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
                if !FileManager.default.fileExists(atPath: dest.path) { try FileManager.default.copyItem(at: f, to: dest) }
                let size = (try? FileManager.default.attributesOfItem(atPath: dest.path)[.size] as? Int) ?? 0
                try await store.markVerified(productionId: manifest.production.productionId, assetId: assetId, relativePath: rel,
                                             sha256: sha, byteSize: size, media: await MediaInfo.probe(dest))
                result.imported.append(rel)
            } catch { result.failed.append((f.lastPathComponent, error.localizedDescription)) }
        }
        return result
    }
}
