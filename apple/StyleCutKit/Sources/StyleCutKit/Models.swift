import Foundation

// Swift mirror of schemas/stylecut.schema.json (v1). Optional fields stay optional so documents
// written by other components decode. Persist with ManifestMerge to keep unknown fields.

public struct AspectRatio: Codable, Hashable, Sendable {
    public var width: Int
    public var height: Int
    public init(width: Int, height: Int) { self.width = width; self.height = height }
}

public struct Production: Codable, Hashable, Sendable {
    public var productionId: String
    public var name: String
    public var createdAt: String
    public var updatedAt: String
    public var defaultAspectRatio: AspectRatio?
    public var notes: String?
    public var folderName: String?
}

public struct Song: Codable, Hashable, Identifiable, Sendable {
    public var id: String { songId }
    public var songId: String
    public var name: String
    public var folderName: String?
    public var originalFilename: String?
    public var audioAssetId: String?
    public var durationSec: Double?
    public var sampleRate: Int?
    public var channelCount: Int?
    public var bpm: Double?
    public var musicalKey: String?
    public var notes: String?
    public var referenceStatus: String?
    public var replicationStatus: String?
    /// The part of the song to record (seconds in the song file); nil = from the start / to the end.
    public var recordStartSec: Double? = nil
    public var recordEndSec: Double? = nil
    /// Where a made song starts in this song (seconds); nil = follow the song's sections. Kept when the phone saves.
    public var startAtSec: Double? = nil
}

public struct CameraSettings: Codable, Hashable, Sendable {
    public var position: String?
    public var lens: String?
    public var width: Int?
    public var height: Int?
    public var frameRate: Double?
    public init(position: String? = nil, lens: String? = nil, width: Int? = nil, height: Int? = nil, frameRate: Double? = nil) {
        self.position = position; self.lens = lens; self.width = width; self.height = height; self.frameRate = frameRate
    }
}

public struct CameraAngle: Codable, Hashable, Identifiable, Sendable {
    public var id: String { angleId }
    public var angleId: String
    public var name: String
    public var folderName: String?
    public var description: String?
    public var referenceImageAssetId: String?
    public var filmingInstructions: String?
    public var cameraSettings: CameraSettings?
}

public struct AudioRouteInfo: Codable, Hashable, Sendable {
    public var outputPortType: String?
    public var outputPortName: String?
    public var inputPortType: String?
    public var outputLatencySec: Double?
    public var ioBufferDurationSec: Double?
    public var isBluetooth: Bool?
    public init(outputPortType: String? = nil, outputPortName: String? = nil, inputPortType: String? = nil,
                outputLatencySec: Double? = nil, ioBufferDurationSec: Double? = nil, isBluetooth: Bool? = nil) {
        self.outputPortType = outputPortType; self.outputPortName = outputPortName; self.inputPortType = inputPortType
        self.outputLatencySec = outputLatencySec; self.ioBufferDurationSec = ioBufferDurationSec; self.isBluetooth = isBluetooth
    }
}

public struct SyncInterruption: Codable, Hashable, Sendable {
    public var kind: String   // interruption_began | interruption_ended | route_change | media_services_reset | playback_stalled
    public var hostTime: Double
    public var detail: String?
    public init(kind: String, hostTime: Double, detail: String? = nil) { self.kind = kind; self.hostTime = hostTime; self.detail = detail }
}

/// Raw device clocks for one take (see docs/CAPABILITIES.md §4). Host times are seconds on the mach host clock.
public struct SyncMetadata: Codable, Hashable, Sendable {
    public var clock: String? = "mach_host_seconds"
    public var wallClockAtRecordingStart: String?
    public var playbackScheduledHostTime: Double?
    public var playbackStartSongPositionSec: Double?
    public var recordingStartHostTime: Double?
    public var recordingStopHostTime: Double?
    public var playbackStopHostTime: Double?
    /// The take's second audio track ("Song"): the app's own playback, copied digitally and placed `songTrackShiftSec`
    /// (the reported output latency) after it left the engine. nil = no song track.
    public var songTrackShiftSec: Double?
    public var songTrackFirstHostTime: Double?
    public var songTrackBuffers: Int?
    /// true: the app started the song exactly at `playbackScheduledHostTime` (sample-accurate scheduled playback), so
    /// the clocks alone place the song in the take; the file carries only camera and mic (no song track).
    public var scheduledPlayback: Bool?
    public var audioRoute: AudioRouteInfo?
    public var frameRate: Double?
    public var interruptions: [SyncInterruption]?
    public var calibrationLatencySec: Double?
    public var manualOffsetSec: Double?
    public var appliedOffsetSec: Double?
    public var appliedSource: String?
    public init() {}
}

public struct Take: Codable, Hashable, Identifiable, Sendable {
    public var id: String { takeId }
    public var takeId: String
    public var songId: String
    public var angleId: String
    public var takeNumber: Int
    public var recordedAt: String
    public var assetId: String?
    public var status: String   // recording | recorded | needs_review | preferred | rejected
    public var notes: String?
    public var sync: SyncMetadata?
    /// A clap-along recording for measuring headphone delay, not a performance of the song.
    public var isCalibration: Bool { (notes ?? "").lowercased().contains("calibration") }
}

public struct VideoInfo: Codable, Hashable, Sendable {
    public var width: Int?
    public var height: Int?
    public var frameRate: Double?
    public var codec: String?
    public var variableFrameRate: Bool?
}

public struct AudioInfo: Codable, Hashable, Sendable {
    public var sampleRate: Int?
    public var channelCount: Int?
    public var codec: String?
}

public struct MediaAsset: Codable, Hashable, Identifiable, Sendable {
    public var id: String { assetId }
    public var assetId: String
    public var kind: String          // performance | shared | song_audio | reference_image | other
    public var category: String?
    public var originalFilename: String
    public var relativePath: String?
    public var sha256: String?
    public var byteSize: Int?
    public var durationSec: Double?
    public var video: VideoInfo?
    public var audio: AudioInfo?
    public var sharedSongIds: [String]?
    public var allowCrossSongReuse: Bool?
    public var photosLocalIdentifier: String?
    public var sourceDeviceId: String?
    public var transferState: String?
    public var premiereProjectItemIds: [String]?
    public var createdAt: String?
}

public struct RecordingSession: Codable, Hashable, Sendable {
    public var recordingSessionId: String
    public var angleId: String?
    public var startedAt: String
    public var endedAt: String?
    public var takeIds: [String]?
    public var deviceId: String?
}

public struct ProductionManifest: Codable, Hashable, Sendable {
    public var schemaVersion: Int
    public var production: Production
    public var songs: [Song]
    public var angles: [CameraAngle]
    public var takes: [Take]
    public var assets: [MediaAsset]
    public var recordingSessions: [RecordingSession]?
}

public enum TransferState: String, Codable, Sendable {
    case queued, transferring, paused, verifying, verified, failed, duplicate
}

public struct TransferJob: Codable, Hashable, Identifiable, Sendable {
    public var id: String { transferId }
    public var transferId: String
    public var assetId: String
    public var deviceId: String?
    public var state: TransferState
    public var byteSize: Int
    public var sha256: String
    public var chunkSize: Int
    public var receivedChunks: [Int]?
    public var attempts: Int?
    public var error: String?
    public var updatedAt: String?
}
