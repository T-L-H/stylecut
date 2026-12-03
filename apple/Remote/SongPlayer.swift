import AVFoundation

/// Plays the original local song file with a precisely scheduled start (host time), so the
/// sync metadata knows when sample N left the device. Audible time additionally includes
/// output latency (Bluetooth), captured separately.
final class SongPlayer {
    private let engine = AVAudioEngine()
    private let node = AVAudioPlayerNode()
    private var file: AVAudioFile?
    private(set) var scheduledHostTime: Double?
    private(set) var startPositionSec: Double = 0
    /// What the app sends to the output (the song or calibration clicks), with the host time each buffer leaves the
    /// engine. Captured digitally — never through a microphone. Set before `play`; called on the render thread.
    var onOutput: ((AVAudioPCMBuffer, UInt64) -> Void)?
    private var tapped = false

    init() {
        engine.attach(node)
    }

    /// Taps the main mixer once the engine is configured, so every played buffer reaches `onOutput`.
    private func ensureTap() {
        guard !tapped else { return }
        let mixer = engine.mainMixerNode
        mixer.installTap(onBus: 0, bufferSize: 4096, format: mixer.outputFormat(forBus: 0)) { [weak self] buf, when in
            guard let self, let cb = self.onOutput, when.isHostTimeValid else { return }
            cb(buf, when.hostTime)
        }
        tapped = true
    }

    func load(_ url: URL) throws {
        let f = try AVAudioFile(forReading: url)
        file = f
        engine.disconnectNodeOutput(node)
        engine.connect(node, to: engine.mainMixerNode, format: f.processingFormat)
        engine.prepare()
    }

    /// The format the engine sends to the output (what the song track is written in).
    var outputFormat: AVAudioFormat { engine.mainMixerNode.outputFormat(forBus: 0) }

    var durationSec: Double {
        guard let f = file else { return 0 }
        return Double(f.length) / f.processingFormat.sampleRate
    }

    /// Schedules playback to begin `leadTime` seconds from now; returns the host time (s) of sample `fromSec`.
    @discardableResult
    func play(fromSec: Double = 0, leadTime: Double = 0.4) throws -> Double {
        guard let f = file else { throw NSError(domain: "StyleCut", code: 1, userInfo: [NSLocalizedDescriptionKey: "No song loaded"]) }
        ensureTap()
        if !engine.isRunning { try engine.start() }
        node.stop()
        let sr = f.processingFormat.sampleRate
        let startFrame = AVAudioFramePosition(max(0, fromSec) * sr)
        let frames = AVAudioFrameCount(max(0, f.length - startFrame))
        node.scheduleSegment(f, startingFrame: startFrame, frameCount: frames, at: nil)
        let host = mach_absolute_time() + AVAudioTime.hostTime(forSeconds: leadTime)
        node.play(at: AVAudioTime(hostTime: host))
        scheduledHostTime = AVAudioTime.seconds(forHostTime: host)
        startPositionSec = Double(startFrame) / sr
        return scheduledHostTime!
    }

    /// Calibration: a click every `period` seconds for `duration` seconds, scheduled like a song
    /// (click k at song time k*period). Clap along; the Mac measures the real headphone delay.
    @discardableResult
    func playClicks(duration: Double = 20, period: Double = 1.0, leadTime: Double = 0.4) throws -> Double {
        let format = AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 2)!
        let frames = AVAudioFrameCount(duration * format.sampleRate)
        guard let buf = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames) else { throw NSError(domain: "StyleCut", code: 3) }
        buf.frameLength = frames
        let clickLen = Int(0.015 * format.sampleRate)
        for ch in 0..<Int(format.channelCount) {
            let data = buf.floatChannelData![ch]
            for i in 0..<Int(frames) { data[i] = 0 }
            var t = 0.0
            while t < duration {
                let start = Int(t * format.sampleRate)
                for i in 0..<clickLen where start + i < Int(frames) {
                    data[start + i] = Float(sin(2 * Double.pi * 2000 * Double(i) / format.sampleRate) * exp(-Double(i) / Double(clickLen) * 4)) * 0.8
                }
                t += period
            }
        }
        engine.disconnectNodeOutput(node)
        engine.connect(node, to: engine.mainMixerNode, format: format)
        engine.prepare()
        ensureTap()
        if !engine.isRunning { try engine.start() }
        node.stop()
        node.scheduleBuffer(buf, at: nil)
        let host = mach_absolute_time() + AVAudioTime.hostTime(forSeconds: leadTime)
        node.play(at: AVAudioTime(hostTime: host))
        scheduledHostTime = AVAudioTime.seconds(forHostTime: host)
        startPositionSec = 0
        file = nil
        return scheduledHostTime!
    }

    func stop() -> Double {
        node.stop()
        return HostClock.now()
    }
}
