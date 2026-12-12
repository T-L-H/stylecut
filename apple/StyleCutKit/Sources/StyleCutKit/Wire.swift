import Foundation

/// Message types and payloads of the iPhone ⇄ Bridge protocol (docs/PROTOCOL.md §1).
public enum WireType: UInt32, Sendable {
    case hello = 1, manifest, manifestAck, offer, offerReply, chunk, chunkAck, complete, verified, error, ping
    // review loop (Review.swift): Bridge → phone list and media; phone → Bridge media request and answer
    case reviewList = 12, reviewMediaRequest, reviewMedia, reviewAnswer, reviewAnswerAck
    // live mirror (Live.swift): phone → Bridge watch on/off and "something's wrong"; Bridge → phone frames and ack
    case liveWatch = 17, liveFrame, shout, shoutAck, watchTimeline, watchTimelineAck
    // Apple push (Push.swift): phone → Bridge its push token and whether StyleCut is on screen; Bridge → phone ack
    case pushRegister = 23, pushRegisterAck
}

public let wireProtocolVersion = 1
public let defaultChunkSize = 4 * 1024 * 1024

public struct Hello: Codable, Sendable {
    public var protocolVersion: Int
    public var deviceId: String
    public var appVersion: String
    public var role: String
    public init(deviceId: String, appVersion: String, role: String) {
        self.protocolVersion = wireProtocolVersion; self.deviceId = deviceId; self.appVersion = appVersion; self.role = role
    }
}

public struct ManifestAck: Codable, Sendable {
    public var productionId: String
    public var merged: Bool
    public var assetsKnown: [String]
    public init(productionId: String, merged: Bool, assetsKnown: [String]) { self.productionId = productionId; self.merged = merged; self.assetsKnown = assetsKnown }
}

public struct Offer: Codable, Sendable {
    public var transferId: String
    public var assetId: String
    public var productionId: String
    public var sha256: String
    public var byteSize: Int
    public var chunkSize: Int
    public var originalFilename: String
    public init(transferId: String, assetId: String, productionId: String, sha256: String, byteSize: Int, chunkSize: Int, originalFilename: String) {
        self.transferId = transferId; self.assetId = assetId; self.productionId = productionId; self.sha256 = sha256
        self.byteSize = byteSize; self.chunkSize = chunkSize; self.originalFilename = originalFilename
    }
}

public struct OfferReply: Codable, Sendable {
    public enum Status: String, Codable, Sendable { case accept, duplicate, reject }
    public var transferId: String
    public var status: Status
    public var haveChunks: [Int]
    public var reason: String?
    public init(transferId: String, status: Status, haveChunks: [Int], reason: String? = nil) {
        self.transferId = transferId; self.status = status; self.haveChunks = haveChunks; self.reason = reason
    }
}

public struct ChunkAck: Codable, Sendable { public var transferId: String; public var index: Int
    public init(transferId: String, index: Int) { self.transferId = transferId; self.index = index } }
public struct Complete: Codable, Sendable { public var transferId: String
    public init(transferId: String) { self.transferId = transferId } }
public struct Verified: Codable, Sendable {
    public var transferId: String; public var ok: Bool; public var sha256: String?; public var relativePath: String?; public var error: String?
    public init(transferId: String, ok: Bool, sha256: String?, relativePath: String?, error: String?) {
        self.transferId = transferId; self.ok = ok; self.sha256 = sha256; self.relativePath = relativePath; self.error = error
    }
}
public struct WireError: Codable, Sendable { public var code: String; public var message: String; public var transferId: String?
    public init(code: String, message: String, transferId: String? = nil) { self.code = code; self.message = message; self.transferId = transferId } }

/// Binary chunk payload: 16-byte UUID · UInt32 index (big-endian) · bytes.
public struct ChunkFrame: Sendable {
    public var transferId: UUID
    public var index: UInt32
    public var bytes: Data

    public init(transferId: UUID, index: UInt32, bytes: Data) { self.transferId = transferId; self.index = index; self.bytes = bytes }

    public func encoded() -> Data {
        var d = Data(capacity: 20 + bytes.count)
        withUnsafeBytes(of: transferId.uuid) { d.append(contentsOf: $0) }
        var be = index.bigEndian
        withUnsafeBytes(of: &be) { d.append(contentsOf: $0) }
        d.append(bytes)
        return d
    }

    public static func decode(_ d: Data) -> ChunkFrame? {
        guard d.count >= 20 else { return nil }
        let u = [UInt8](d.prefix(16))
        let uuid = UUID(uuid: (u[0], u[1], u[2], u[3], u[4], u[5], u[6], u[7], u[8], u[9], u[10], u[11], u[12], u[13], u[14], u[15]))
        let idx = d.subdata(in: d.startIndex + 16 ..< d.startIndex + 20).reduce(UInt32(0)) { ($0 << 8) | UInt32($1) }
        return ChunkFrame(transferId: uuid, index: idx, bytes: d.subdata(in: d.startIndex + 20 ..< d.endIndex))
    }
}

/// 8-byte header framing (type, length), used by the NWProtocolFramer on both apps and by tests.
public enum WireFraming {
    public static let headerSize = 8

    public static func frame(_ type: WireType, _ payload: Data) -> Data {
        var d = Data(capacity: headerSize + payload.count)
        var t = type.rawValue.bigEndian, l = UInt32(payload.count).bigEndian
        withUnsafeBytes(of: &t) { d.append(contentsOf: $0) }
        withUnsafeBytes(of: &l) { d.append(contentsOf: $0) }
        d.append(payload)
        return d
    }

    public static func parseHeader(_ d: Data) -> (WireType?, Int)? {
        guard d.count >= headerSize else { return nil }
        let b = [UInt8](d.prefix(headerSize))
        let t = UInt32(b[0]) << 24 | UInt32(b[1]) << 16 | UInt32(b[2]) << 8 | UInt32(b[3])
        let l = UInt32(b[4]) << 24 | UInt32(b[5]) << 16 | UInt32(b[6]) << 8 | UInt32(b[7])
        return (WireType(rawValue: t), Int(l))
    }

    public static func json<T: Encodable>(_ type: WireType, _ value: T) throws -> Data {
        try frame(type, JSONEncoder().encode(value))
    }
}
