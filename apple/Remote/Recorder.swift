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

    func start(to url: URL) throws {
        try? FileManager.default.removeItem(at: url)
        let w = try AVAssetWriter(outputURL: url, fileType: .mov)
        let vs = videoOut.recommendedVideoSettingsForAssetWriter(writingTo: .mov)
        let v = AVAssetWriterInput(mediaType: .video, outputSettings: vs)
        v.expectsMediaDataInRealTime = true
        let a = AVAssetWriterInput(mediaType: .audio, outputSettings: audioOut.recommendedAudioSettingsForAssetWriter(writingTo: .mov))
        a.expectsMediaDataInRealTime = true
        guard w.canAdd(v), w.canAdd(a) else { throw RecorderError.cannotWrite("inputs rejected") }
        w.add(v); w.add(a)
        queue.sync {
            writer = w; vIn = v; aIn = a; startPTS = nil; firstFrameHostTime = nil; outputURL = url
            stopping = false; recording = true
        }
    }

    func stop(_ done: @escaping (Result<URL, Error>) -> Void) {
        queue.async {
            guard self.recording, let w = self.writer else { return done(.failure(RecorderError.cannotWrite("not recording"))) }
            self.recording = false
            self.stopping = true
            guard w.status == .writing else { return done(.failure(RecorderError.cannotWrite(w.error?.localizedDescription ?? "no frames"))) }
            self.vIn?.markAsFinished(); self.aIn?.markAsFinished()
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
