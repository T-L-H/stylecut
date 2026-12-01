import Foundation
import CryptoKit

public enum FileHash {
    /// Streaming SHA-256 (hex) so multi-GB takes never load into memory.
    public static func sha256(of url: URL, bufferSize: Int = 4 * 1024 * 1024, progress: ((Double) -> Void)? = nil) throws -> String {
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        let total = (try? FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int) ?? 0
        var hasher = SHA256()
        var done = 0
        while let data = try handle.read(upToCount: bufferSize), !data.isEmpty {
            hasher.update(data: data)
            done += data.count
            progress?(total > 0 ? Double(done) / Double(total) : 1)
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }
}

/// Pairing secret exchange via QR (docs/PROTOCOL.md §1 Pairing).
public struct PairingPayload: Equatable, Sendable {
    public var bridgeId: String
    public var secret: Data           // 32 random bytes
    public var hostName: String

    public init(bridgeId: String, secret: Data, hostName: String) { self.bridgeId = bridgeId; self.secret = secret; self.hostName = hostName }

    public static func generate(bridgeId: String, hostName: String) -> PairingPayload {
        PairingPayload(bridgeId: bridgeId, secret: SymmetricKey(size: .bits256).withUnsafeBytes { Data($0) }, hostName: hostName)
    }

    public var url: URL {
        var c = URLComponents()
        c.scheme = "stylecut"; c.host = "pair"
        c.queryItems = [.init(name: "v", value: "1"), .init(name: "bridge", value: bridgeId),
                        .init(name: "secret", value: secret.base64URLEncoded()), .init(name: "host", value: hostName)]
        return c.url!
    }

    public init?(url: URL) {
        guard url.scheme == "stylecut", url.host == "pair",
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems,
              items.first(where: { $0.name == "v" })?.value == "1",
              let b = items.first(where: { $0.name == "bridge" })?.value,
              let s = items.first(where: { $0.name == "secret" })?.value, let secret = Data(base64URLEncoded: s), secret.count == 32
        else { return nil }
        self.init(bridgeId: b, secret: secret, hostName: items.first(where: { $0.name == "host" })?.value ?? "Mac")
    }

    /// TLS pre-shared key: HKDF-SHA256(secret, salt: bridgeId, info: "stylecut-psk-v1"), 32 bytes.
    public var psk: SymmetricKey {
        HKDF<SHA256>.deriveKey(inputKeyMaterial: SymmetricKey(data: secret), salt: Data(bridgeId.utf8),
                               info: Data("stylecut-psk-v1".utf8), outputByteCount: 32)
    }
}

public extension Data {
    func base64URLEncoded() -> String {
        base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
    }
    init?(base64URLEncoded s: String) {
        var b = s.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        while b.count % 4 != 0 { b += "=" }
        self.init(base64Encoded: b)
    }
}
