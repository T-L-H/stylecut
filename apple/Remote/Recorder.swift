import AVFoundation
import UIKit
import StyleCutKit

/// Camera + microphone capture written with AVAssetWriter so the exact presentation time of the first
/// written video frame is known on the host clock (recordingStartHostTime).
final class Recorder: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate, AVCaptureAudioDataOutputSampleBufferDelegate {
    let session = AVCaptureSession()
    private let videoOut = AVCaptureVideoDataOutput()
    private let audioOut = AVCaptureAudioDataOutput()
    private let queue = DispatchQueue(label: "stylecut.capture")
    private var writer: AVAssetWriter?
    private var vIn: AVAssetWriterInput?
    private var aIn: AVAssetWriterInput?
    /// Second audio track: the song exactly as the app played it (digital copy of its own output, not the mic).
    private var songIn: AVAssetWriterInput?
    private var songFormat: CMAudioFormatDescription?
    /// Seconds added to each song buffer's host time so the track sits where the performer heard it (output latency).
    private var songShiftSec: Double = 0
    private(set) var songFirstHostTime: Double?
    private(set) var songBuffersWritten = 0
    private var startPTS: CMTime?
    private var recording = false
    private var stopping = false
    private(set) var firstFrameHostTime: Double?
    private(set) var frameRate: Double = 30
    private var finish: ((Result<URL, Error>) -> Void)?
    private var outputURL: URL?

    enum RecorderError: LocalizedError { case noCamera, noMic, cannotWrite(String)
        var errorDescription: String? {
            switch self { case .noCamera: return "No camera available."; case .noMic: return "No microphone available."
            case .cannotWrite(let s): return "Cannot write video: \(s)" }
        }
    }

    func configure(position: AVCaptureDevice.Position, width: Int, height: Int, fps: Double) throws {
        #if targetEnvironment(simulator)
        if SimCamera.available { frameRate = 30; return }   // the simulator has no camera: see SimCamera
        #endif
        session.beginConfiguration()
        defer { session.commitConfiguration() }
        session.automaticallyConfiguresApplicationAudioSession = false   // AudioSessionManager owns it
        session.usesApplicationAudioSession = true
        session.inputs.forEach { session.removeInput($0) }
        session.outputs.forEach { session.removeOutput($0) }
        session.sessionPreset = .inputPriority
        guard let cam = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: position) else { throw RecorderError.noCamera }
        try selectFormat(cam, width: width, height: height, fps: fps)
        session.addInput(try AVCaptureDeviceInput(device: cam))
        guard let mic = AVCaptureDevice.default(for: .audio) else { throw RecorderError.noMic }
        session.addInput(try AVCaptureDeviceInput(device: mic))
        videoOut.alwaysDiscardsLateVideoFrames = false
        videoOut.setSampleBufferDelegate(self, queue: queue)
        audioOut.setSampleBufferDelegate(self, queue: queue)
        session.addOutput(videoOut)
        session.addOutput(audioOut)
        if let c = videoOut.connection(with: .video), c.isVideoRotationAngleSupported(90) { c.videoRotationAngle = 90 }
    }

    /// Picks a format with the requested size and frame rate; falls back to the closest one.
    private func selectFormat(_ cam: AVCaptureDevice, width: Int, height: Int, fps: Double) throws {
        let want = (max(width, height), min(width, height))
        let candidates = cam.formats.filter { f in
            let d = CMVideoFormatDescriptionGetDimensions(f.formatDescription)
            return Int(d.width) == want.0 && Int(d.height) == want.1 && f.videoSupportedFrameRateRanges.contains { $0.maxFrameRate >= fps }
        }
        try cam.lockForConfiguration()
        defer { cam.unlockForConfiguration() }
        if let f = candidates.first {
            cam.activeFormat = f
            let dur = CMTime(value: 1, timescale: CMTimeScale(fps.rounded()))
            cam.activeVideoMinFrameDuration = dur
            cam.activeVideoMaxFrameDuration = dur   // constant frame rate
            frameRate = fps
        } else {
            frameRate = 1 / CMTimeGetSeconds(cam.activeVideoMinFrameDuration)
        }
    }

    /// `songFormat`: the format the app plays in (adds the "Song" track); nil = performance only.
    func start(to url: URL, songFormat fmt: AVAudioFormat? = nil, songShiftSec shift: Double = 0) throws {
        #if targetEnvironment(simulator)
        if SimCamera.available {
            outputURL = url; recording = true; firstFrameHostTime = HostClock.now() + 0.033
            return
        }
        #endif
        try? FileManager.default.removeItem(at: url)
        let w = try AVAssetWriter(outputURL: url, fileType: .mov)
        let vs = videoOut.recommendedVideoSettingsForAssetWriter(writingTo: .mov)
        let v = AVAssetWriterInput(mediaType: .video, outputSettings: vs)
        v.expectsMediaDataInRealTime = true
        let a = AVAssetWriterInput(mediaType: .audio, outputSettings: audioOut.recommendedAudioSettingsForAssetWriter(writingTo: .mov))
        a.expectsMediaDataInRealTime = true
        a.metadata = [Self.trackName("iPhone mic")]
        guard w.canAdd(v), w.canAdd(a) else { throw RecorderError.cannotWrite("inputs rejected") }
        w.add(v); w.add(a)
        var s: AVAssetWriterInput?
        if let fmt {
            let ch = min(2, Int(fmt.channelCount))
            let si = AVAssetWriterInput(mediaType: .audio, outputSettings: [
                AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: fmt.sampleRate,
                AVNumberOfChannelsKey: ch, AVEncoderBitRateKey: ch == 1 ? 128_000 : 256_000])
            si.expectsMediaDataInRealTime = true
            si.metadata = [Self.trackName("Song")]
            if w.canAdd(si) { w.add(si); s = si }
        }
        queue.sync {
            writer = w; vIn = v; aIn = a; songIn = s; startPTS = nil; firstFrameHostTime = nil; outputURL = url
            songFormat = nil; songShiftSec = shift; songFirstHostTime = nil; songBuffersWritten = 0
            stopping = false; recording = true
        }
    }

    private static func trackName(_ name: String) -> AVMetadataItem {
        let m = AVMutableMetadataItem()
        m.identifier = .quickTimeUserDataTrackName
        m.value = name as NSString
        return m
    }

    /// Called from the song player's output tap (render thread): copies the buffer and appends it on the capture queue,
    /// timed on the capture clock so it lines up with the video.
    func appendSong(_ buf: AVAudioPCMBuffer, hostTime: UInt64) {
        guard let sb = makeSampleBuffer(buf, hostTime: hostTime) else { return }
        let hostSec = AVAudioTime.seconds(forHostTime: hostTime) + songShiftSec
        queue.async {
            guard self.recording, let si = self.songIn, let s = self.startPTS, self.writer?.status == .writing else { return }
            guard CMSampleBufferGetPresentationTimeStamp(sb) >= s else { return }
            if si.isReadyForMoreMediaData, si.append(sb) {
                if self.songFirstHostTime == nil { self.songFirstHostTime = hostSec }
                self.songBuffersWritten += 1
            }
        }
    }

    private func makeSampleBuffer(_ buf: AVAudioPCMBuffer, hostTime: UInt64) -> CMSampleBuffer? {
        let fmt = buf.format
        let n = CMItemCount(buf.frameLength)
        guard n > 0 else { return nil }
        if songFormat == nil {
            var d: CMAudioFormatDescription?
            CMAudioFormatDescriptionCreate(allocator: kCFAllocatorDefault, asbd: fmt.streamDescription, layoutSize: 0, layout: nil,
                                           magicCookieSize: 0, magicCookie: nil, extensions: nil, formatDescriptionOut: &d)
            songFormat = d
        }
        guard let desc = songFormat else { return nil }
        // host time → capture clock (the clock the video and mic timestamps use)
        let shiftTicks = Int64(AVAudioTime.hostTime(forSeconds: abs(songShiftSec))) * (songShiftSec < 0 ? -1 : 1)
        var pts = CMClockMakeHostTimeFromSystemUnits(UInt64(max(0, Int64(hostTime) + shiftTicks)))
        if let clock = session.synchronizationClock {
            pts = CMSyncConvertTime(pts, from: CMClockGetHostTimeClock(), to: clock)
        }
        var timing = CMSampleTimingInfo(duration: CMTime(value: 1, timescale: CMTimeScale(fmt.sampleRate)),
                                        presentationTimeStamp: pts, decodeTimeStamp: .invalid)
        var sb: CMSampleBuffer?
        guard CMSampleBufferCreate(allocator: kCFAllocatorDefault, dataBuffer: nil, dataReady: false, makeDataReadyCallback: nil,
                                   refcon: nil, formatDescription: desc, sampleCount: n, sampleTimingEntryCount: 1,
                                   sampleTimingArray: &timing, sampleSizeEntryCount: 0, sampleSizeArray: nil,
                                   sampleBufferOut: &sb) == noErr, let out = sb else { return nil }
        guard CMSampleBufferSetDataBufferFromAudioBufferList(out, blockBufferAllocator: kCFAllocatorDefault,
                                                             blockBufferMemoryAllocator: kCFAllocatorDefault, flags: 0,
                                                             bufferList: buf.audioBufferList) == noErr else { return nil }
        return out
    }

    func stop(_ done: @escaping (Result<URL, Error>) -> Void) {
        #if targetEnvironment(simulator)
        if SimCamera.available, recording, let url = outputURL, let t0 = firstFrameHostTime {
            recording = false
            let seconds = max(1, HostClock.now() - t0)
            Task { done(await SimCamera.write(seconds: seconds, to: url)) }
            return
        }
        #endif
        queue.async {
            guard self.recording, let w = self.writer else { return done(.failure(RecorderError.cannotWrite("not recording"))) }
            self.recording = false
            self.stopping = true
            guard w.status == .writing else { return done(.failure(RecorderError.cannotWrite(w.error?.localizedDescription ?? "no frames"))) }
            self.vIn?.markAsFinished(); self.aIn?.markAsFinished(); self.songIn?.markAsFinished()
            w.finishWriting { done(w.status == .completed ? .success(self.outputURL!) : .failure(w.error ?? RecorderError.cannotWrite("finish failed"))) }
        }
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sb: CMSampleBuffer, from connection: AVCaptureConnection) {
        guard recording, let w = writer else { return }
        let pts = CMSampleBufferGetPresentationTimeStamp(sb)
        if output === videoOut {
            if startPTS == nil {
                guard w.startWriting() else { return }
                w.startSession(atSourceTime: pts)
                startPTS = pts
                if let clock = session.synchronizationClock { firstFrameHostTime = HostClock.seconds(pts, from: clock) }
            }
            if vIn?.isReadyForMoreMediaData == true { vIn?.append(sb) }
        } else if output === audioOut, let s = startPTS, pts >= s {
            if aIn?.isReadyForMoreMediaData == true { aIn?.append(sb) }
        }
    }
}

#if targetEnvironment(simulator)
/// Test-only stand-in for the camera in the iOS Simulator (it has none): a take is cut from real footage placed in the
/// app's Documents/SimCamera folder (one file per camera angle, used in turn), as long as the take ran, with its mic
/// track. Song timing still comes from the real scheduled playback clocks. Never built for a real iPhone.
enum SimCamera {
    static var folder: URL { FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("SimCamera") }
    static var sources: [URL] {
        ((try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? [])
            .filter { ["mov", "mp4", "m4v"].contains($0.pathExtension.lowercased()) }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
    }
    static var available: Bool { !sources.isEmpty }

    static func write(seconds: Double, to url: URL) async -> Result<URL, Error> {
        let all = sources
        guard !all.isEmpty else { return .failure(Recorder.RecorderError.noCamera) }
        let n = UserDefaults.standard.integer(forKey: "simCameraNext")
        UserDefaults.standard.set(n + 1, forKey: "simCameraNext")
        let asset = AVURLAsset(url: all[n % all.count])
        let total = (try? await asset.load(.duration)).map(CMTimeGetSeconds) ?? seconds
        let range = CMTimeRange(start: .zero, duration: CMTime(seconds: min(seconds, max(1, total)), preferredTimescale: 600))
        guard let ex = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetPassthrough) else {
            return .failure(Recorder.RecorderError.cannotWrite("no export session"))
        }
        try? FileManager.default.removeItem(at: url)
        ex.timeRange = range
        ex.outputURL = url
        ex.outputFileType = .mov
        await ex.export()
        return ex.status == .completed ? .success(url) : .failure(ex.error ?? Recorder.RecorderError.cannotWrite("export failed"))
    }
}
#endif
