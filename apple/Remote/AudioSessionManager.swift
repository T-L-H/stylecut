import AVFoundation
import StyleCutKit

/// Configures the shared audio session for "song in AirPods, performance on the iPhone mic".
/// docs/CAPABILITIES.md §4 / risk R1: must be verified on hardware.
@MainActor
final class AudioSessionManager: ObservableObject {
    @Published var routeDescription = ""
    @Published var warnings: [String] = []
    @Published var isBluetoothOutput = false
    /// Interruptions/route changes with host times, drained into each take's SyncMetadata.
    private(set) var events: [SyncInterruption] = []
    private var observers: [NSObjectProtocol] = []

    func configure() throws {
        let s = AVAudioSession.sharedInstance()
        // A2DP only: high-quality output to AirPods. Deliberately NOT .allowBluetoothHFP / .allowBluetooth,
        // which would move the microphone to the AirPods at telephone quality.
        try s.setCategory(.playAndRecord, mode: .videoRecording, options: [.allowBluetoothA2DP])
        try s.setActive(true)
        if let mic = s.availableInputs?.first(where: { $0.portType == .builtInMic }) {
            try s.setPreferredInput(mic)
        }
        refreshRoute()
        observe()
    }

    func refreshRoute() {
        let s = AVAudioSession.sharedInstance()
        let out = s.currentRoute.outputs.first
        let inp = s.currentRoute.inputs.first
        isBluetoothOutput = out.map { [AVAudioSession.Port.bluetoothA2DP, .bluetoothLE, .bluetoothHFP].contains($0.portType) } ?? false
        routeDescription = "Out: \(out?.portName ?? "none") · In: \(inp?.portName ?? "none")"
        var w: [String] = []
        if !isBluetoothOutput { w.append("Song is not playing through Bluetooth headphones — the microphone will record the music from the speaker/earpiece.") }
        if inp?.portType != .builtInMic { w.append("Microphone is not the iPhone's built-in mic (\(inp?.portName ?? "none")).") }
        if out?.portType == .bluetoothHFP { w.append("Headphones are in call mode (HFP): audio quality is degraded.") }
        warnings = w
    }

    func routeInfo() -> AudioRouteInfo {
        let s = AVAudioSession.sharedInstance()
        let out = s.currentRoute.outputs.first
        return AudioRouteInfo(outputPortType: out?.portType.rawValue, outputPortName: out?.portName,
                              inputPortType: s.currentRoute.inputs.first?.portType.rawValue,
                              outputLatencySec: s.outputLatency, ioBufferDurationSec: s.ioBufferDuration,
                              isBluetooth: isBluetoothOutput)
    }

    func drainEvents() -> [SyncInterruption] { defer { events = [] }; return events }

    private func observe() {
        guard observers.isEmpty else { return }
        let nc = NotificationCenter.default
        observers.append(nc.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil, queue: .main) { [weak self] n in
            let reason = (n.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt).flatMap(AVAudioSession.RouteChangeReason.init(rawValue:))
            Task { @MainActor in
                self?.events.append(SyncInterruption(kind: "route_change", hostTime: HostClock.now(), detail: "\(reason.map { "\($0.rawValue)" } ?? "?")"))
                self?.refreshRoute()
            }
        })
        observers.append(nc.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] n in
            let type = (n.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt).flatMap(AVAudioSession.InterruptionType.init(rawValue:))
            Task { @MainActor in
                self?.events.append(SyncInterruption(kind: type == .began ? "interruption_began" : "interruption_ended", hostTime: HostClock.now()))
            }
        })
        observers.append(nc.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.events.append(SyncInterruption(kind: "media_services_reset", hostTime: HostClock.now())) }
        })
    }
}

/// One monotonic clock for every timestamp: mach host time in seconds.
enum HostClock {
    static func now() -> Double { AVAudioTime.seconds(forHostTime: mach_absolute_time()) }
    static func seconds(_ t: CMTime, from clock: CMClock) -> Double {
        CMTimeGetSeconds(CMSyncConvertTime(t, from: clock, to: CMClockGetHostTimeClock()))
    }
}
