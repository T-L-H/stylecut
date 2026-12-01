import Foundation

/// Receiver-side bookkeeping for one resumable transfer: which chunks are on disk.
/// Persisted next to the partial file so a restart (or a dropped Wi-Fi link) resumes.
public struct ChunkLedger: Codable, Equatable, Sendable {
    public var transferId: String
    public var assetId: String
    public var byteSize: Int
    public var chunkSize: Int
    public var sha256: String
    public var received: Set<Int>

    public init(offer: Offer) {
        transferId = offer.transferId; assetId = offer.assetId; byteSize = offer.byteSize
        chunkSize = offer.chunkSize; sha256 = offer.sha256; received = []
    }

    public var chunkCount: Int { byteSize == 0 ? 0 : (byteSize + chunkSize - 1) / chunkSize }
    public var isComplete: Bool { received.count == chunkCount }
    public var missing: [Int] { (0..<chunkCount).filter { !received.contains($0) } }
    public var progress: Double { chunkCount == 0 ? 1 : Double(received.count) / Double(chunkCount) }

    public func expectedLength(of index: Int) -> Int {
        guard index >= 0, index < chunkCount else { return -1 }
        return index == chunkCount - 1 ? byteSize - index * chunkSize : chunkSize
    }

    /// Validates and records a chunk; returns false for out-of-range or wrong-size chunks.
    public mutating func accept(index: Int, length: Int) -> Bool {
        guard expectedLength(of: index) == length else { return false }
        received.insert(index)
        return true
    }
}
