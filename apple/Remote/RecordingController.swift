import Foundation
import AVFoundation
import StyleCutKit

/// Runs one take: start camera writing, schedule the song, stop both, and assemble SyncMetadata from
/// the three clocks (scheduled playback, first video frame, route latency). Never assumes playback
/// command time equals audible time.
@MainActor
final class RecordingController: ObservableObject {
    enum Phase: Equatable { case idle, preparing, recording(started: Date), saving, failed(String) }
    @Published var phase: Phase = .idle
    @Published var songPositionSec: Double = 0

    let recorder = Recorder()
    let player = SongPlayer()
    private var timer: Timer?
    private var sync = SyncMetadata()

    func prepare(audio: AudioSessionManager, position: AVCaptureDevice.Position, width: Int, height: Int, fps: Double) {
        do {
            try audio.configure()
            try recorder.configure(position: position, width: width, height: height, fps: fps)
            if !recorder.session.isRunning {
                let s = recorder.session
                DispatchQueue.global(qos: .userInitiated).async { s.startRunning() }
            }
        } catch { phase = .failed(error.localizedDescription) }
    }

    private(set) var isCalibration = false

    func start(songURL: URL?, fromSec: Double, audio: AudioSessionManager, calibration: Bool = false) {
        do {
            phase = .preparing
            isCalibration = calibration
            _ = audio.drainEvents()
            if let songURL, !calibration { try player.load(songURL) }
            let url = FileManager.default.temporaryDirectory.appendingPathComponent("take-\(UUID().uuidString).mov")
            // Second audio track = what the app plays (song or clicks), copied digitally, never via a microphone;
            // shifted by the reported output latency so it sits where the performer heard it.
            let route = audio.routeInfo()
            let shift = route.outputLatencySec ?? 0
            let rec = recorder
            player.onOutput = { buf, host in rec.appendSong(buf, hostTime: host) }
            try recorder.start(to: url, songFormat: player.outputFormat, songShiftSec: shift)
            // Give the writer ~0.4 s to receive its first frame, then start the music on a scheduled host time.
            let scheduled = try (calibration ? player.playClicks(leadTime: 0.6) : player.play(fromSec: fromSec, leadTime: 0.6))
            sync = SyncMetadata()
            sync.wallClockAtRecordingStart = ISO8601.now()
            sync.playbackScheduledHostTime = scheduled
            sync.playbackStartSongPositionSec = player.startPositionSec
            sync.audioRoute = route
            sync.songTrackShiftSec = shift
            // calibrationLatencySec is filled on the Mac from a clap calibration of the same route
            phase = .recording(started: Date())
            timer = Timer.scheduledTimer(withTimeInterval: 0.1, repeats: true) { [weak self] _ in
                Task { @MainActor in
                    guard let self, let s = self.sync.playbackScheduledHostTime else { return }
                    self.songPositionSec = max(0, HostClock.now() - s) + self.player.startPositionSec
                }
            }
        } catch { phase = .failed(error.localizedDescription) }
    }

    /// Stops and returns (file, sync metadata); caller stores the take.
    func stop(audio: AudioSessionManager) async -> (URL, SyncMetadata)? {
        timer?.invalidate()
        phase = .saving
        sync.playbackStopHostTime = player.stop()
        let result: Result<URL, Error> = await withCheckedContinuation { c in recorder.stop { c.resume(returning: $0) } }
        player.onOutput = nil
        sync.recordingStartHostTime = recorder.firstFrameHostTime
        sync.songTrackFirstHostTime = recorder.songFirstHostTime
        sync.songTrackBuffers = recorder.songBuffersWritten
        if recorder.songBuffersWritten == 0 { sync.songTrackShiftSec = nil }
        sync.recordingStopHostTime = HostClock.now()
        sync.frameRate = recorder.frameRate
        sync.interruptions = audio.drainEvents()
        switch result {
        case .success(let url): phase = .idle; return (url, sync)
        case .failure(let e): phase = .failed(e.localizedDescription); return nil
        }
    }
}
