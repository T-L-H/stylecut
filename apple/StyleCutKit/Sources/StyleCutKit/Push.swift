import Foundation
import CryptoKit

/// Phone → Bridge: where to send Apple push notifications, and whether StyleCut is on screen right now.
/// The Bridge pushes a question only while the app is not open (closed, in the background or the phone locked).
public struct PushRegistration: Codable, Sendable {
    public var deviceToken: String?
    public var foreground: Bool
    /// Debug builds get their pushes from Apple's sandbox server.
    public var sandbox: Bool
    public init(deviceToken: String?, foreground: Bool, sandbox: Bool) {
        self.deviceToken = deviceToken; self.foreground = foreground; self.sandbox = sandbox
    }
}

/// Bridge → phone: true when the Bridge can send Apple pushes (it has an APNs key), so the phone leaves the
/// notifying to it and posts no local notification of its own (no doubles).
public struct PushRegistrationAck: Codable, Sendable {
    public var pushReady: Bool
    public init(pushReady: Bool) { self.pushReady = pushReady }
}

/// Apple push (APNs) with a token-based key: the .p8 file downloaded from developer.apple.com › Keys.
public enum APNs {
    public static let topic = "com.stylecut.remote"

    /// "AuthKey_ABC123DEFG.p8" → "ABC123DEFG" (Apple names the download after the key id).
    public static func keyId(fromFilename name: String) -> String? {
        guard name.hasPrefix("AuthKey_"), name.hasSuffix(".p8") else { return nil }
        let id = String(name.dropFirst("AuthKey_".count).dropLast(".p8".count))
        return id.count == 10 && id.allSatisfy({ $0.isLetter || $0.isNumber }) ? id : nil
    }

    static func b64url(_ d: Data) -> String {
        d.base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    /// The provider token (ES256 JWT); Apple accepts one for up to an hour.
    public static func jwt(keyPEM: String, keyId: String, teamId: String, issuedAt: Date) throws -> String {
        let key = try P256.Signing.PrivateKey(pemRepresentation: keyPEM)
        let header = b64url(try JSONSerialization.data(withJSONObject: ["alg": "ES256", "kid": keyId], options: .sortedKeys))
        let claims = b64url(try JSONSerialization.data(withJSONObject: ["iss": teamId, "iat": Int(issuedAt.timeIntervalSince1970)],
                                                       options: .sortedKeys))
        let input = header + "." + claims
        let sig = try key.signature(for: Data(input.utf8)).rawRepresentation
        return input + "." + b64url(sig)
    }

    public static func url(token: String, sandbox: Bool) -> URL {
        URL(string: "https://\(sandbox ? "api.sandbox.push.apple.com" : "api.push.apple.com")/3/device/\(token)")!
    }

    /// The alert. Only generic words and the question's id go through Apple: the question itself stays on the Mac
    /// and the phone, and the app shows it when the notification is tapped.
    public static func payload(newQuestions n: Int, itemId: String) -> Data {
        let body = n == 1 ? "Premiere has a question for you." : "Premiere has \(n) questions for you."
        let obj: [String: Any] = ["aps": ["alert": ["title": "StyleCut", "body": body], "sound": "default"], "reviewItemId": itemId]
        return (try? JSONSerialization.data(withJSONObject: obj, options: .sortedKeys)) ?? Data()
    }

    /// Whom to push for questions that appeared since the last look: nobody while a phone has StyleCut on screen
    /// (it shows the question itself), else every registered phone.
    public static func shouldPush(newItemIds: [String], phoneOnScreen: Bool) -> Bool {
        !newItemIds.isEmpty && !phoneOnScreen
    }
}
