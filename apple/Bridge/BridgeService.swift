import Foundation
import Network
import CryptoKit
import StyleCutKit

/// Bonjour-advertised TLS-PSK listener. One PeerSession per connected iPhone.
@MainActor
final class BridgeService: ObservableObject {
    struct TransferRow: Identifiable { let id: String; var name: String; var progress: Double; var state: String }

    @Published var listening = false
    @Published var peers: [String] = []
    @Published var transfers: [String: TransferRow] = [:]
    @Published var log: [String] = []

    let store: ManifestStore
    let receiver: Receiver
    private var listener: NWListener?
    private var sessions: [ObjectIdentifier: PeerSession] = [:]
    let pairing: PairingPayload
    /// Questions from the Premiere panel for the phone (StyleCutKit Review.swift).
    let review: ReviewStore
    @Published var openReview: [ReviewItem] = []
    private var reviewTimer: Timer?
    private var reviewSignature = ""
    /// Premiere's window for phones that watch (LiveMirror.swift).
    lazy var live = LiveMirror(service: self)
    /// Apple push for questions while StyleCut is not open on the phone (PushNotifier.swift).
    private(set) lazy var push = PushNotifier(root: rootURL) { [weak self] in self?.note($0) }
    private let rootURL: URL

    init(root: URL, pairing: PairingPayload) {
        self.rootURL = root
        self.review = ReviewStore(root: root)
        self.store = ManifestStore(root: root)
        self.receiver = Receiver(store: store)
        self.pairing = pairing
        Task { await receiver.setProgressHandler { [weak self] id, p in
            Task { @MainActor in self?.transfers[id]?.progress = p }
        } }
    }

    func start() {
        do {
            let params = StyleCutNetwork.parameters(psk: pairing.psk, identity: pairing.bridgeId)
            let l = try NWListener(using: params)
            l.service = NWListener.Service(name: Host.current().localizedName ?? "StyleCut Bridge", type: StyleCutNetwork.serviceType,
                                           txtRecord: NWTXTRecord(["v": "1", "id": pairing.bridgeId]))
            l.stateUpdateHandler = { [weak self] state in
                Task { @MainActor in
                    self?.listening = (state == .ready)
                    if case .failed(let e) = state { self?.note("Listener failed: \(e)") }
                }
            }
            l.newConnectionHandler = { [weak self] conn in Task { @MainActor in self?.accept(conn) } }
            l.start(queue: .main)
            listener = l
        } catch { note("Could not start listener: \(error.localizedDescription)") }
        try? review.prepare()
        // The panel writes question files; look every 2 s and send the open ones to every paired phone on change.
        reviewTimer = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refreshReview() }
        }
        refreshReview()
    }

    func stop() { listener?.cancel(); listener = nil; listening = false; reviewTimer?.invalidate(); reviewTimer = nil }

    func refreshReview(force: Bool = false) {
        let items = review.openItems()
        // wording counts too: a question rewritten under the same id (e.g. a walkthrough step) must reach the phone
        let sig = items.map { "\($0.itemId):\($0.createdAt):\($0.title):\($0.detail ?? ""):\($0.image ?? ""):\($0.video ?? "")" }
            .joined(separator: ",")
        push.questionsChanged(items, phoneOnScreen: sessions.values.contains { $0.deviceId != nil && $0.onScreen })
        guard force || sig != reviewSignature else { return }
        if items.count > openReview.count { note("Review: \(items.count) open question(s) for the phone") }
        reviewSignature = sig
        openReview = items
        for s in sessions.values where s.deviceId != nil { s.sendReviewList(items) }
    }

    private func accept(_ conn: NWConnection) {
        let s = PeerSession(connection: conn, service: self)
        sessions[ObjectIdentifier(s)] = s
        s.start()
    }

    func ended(_ s: PeerSession) { live.ended(s); sessions[ObjectIdentifier(s)] = nil; peers = sessions.values.compactMap(\.deviceId) }
    func note(_ s: String) { log.insert("\(Date().formatted(date: .omitted, time: .standard))  \(s)", at: 0); if log.count > 300 { log.removeLast() } }
}

@MainActor
final class PeerSession {
    let connection: NWConnection
    unowned let service: BridgeService
    var deviceId: String?
    /// StyleCut is on the phone's screen (its last pushRegister); questions then show in the app, no push.
    var onScreen = false

    init(connection: NWConnection, service: BridgeService) { self.connection = connection; self.service = service }

    func sendReviewList(_ items: [ReviewItem]) {
        // the panel's context stays on the Mac
        connection.sendJSON(.reviewList, ReviewList(items: items.map { var i = $0; i.context = nil; return i }))
    }

    func start() {
        connection.stateUpdateHandler = { [weak self] state in
            Task { @MainActor in
                guard let self else { return }
                switch state {
                case .ready: self.receive()
                case .failed, .cancelled: self.service.ended(self)
                default: break
                }
            }
        }
        connection.start(queue: .main)
    }

    private func receive() {
        connection.receiveStyleCut { [weak self] type, data, error in
            Task { @MainActor in
                guard let self else { return }
                if let error { self.service.note("Connection error: \(error)"); self.connection.cancel(); return }
                if let type, let data { await self.handle(type, data) }
                self.receive()
            }
        }
    }

    private func handle(_ type: WireType, _ data: Data) async {
        do {
            switch type {
            case .hello:
                let h = try JSONDecoder().decode(Hello.self, from: data)
                deviceId = h.deviceId
                service.peers = Array(Set(service.peers + [h.deviceId]))
                connection.sendJSON(.hello, Hello(deviceId: service.pairing.bridgeId, appVersion: "0.1", role: "bridge"))
                sendReviewList(service.openReview)
            case .manifest:
                let v = try JSONDecoder().decode(JSONValue.self, from: data)
                let (dir, m) = try await service.store.mergeFromDevice(v)
                service.note("Manifest merged: \(m.production.name) → \(dir.lastPathComponent)")
                let known = m.assets.filter { $0.transferState == "verified" }.map(\.assetId)
                connection.sendJSON(.manifestAck, ManifestAck(productionId: m.production.productionId, merged: true, assetsKnown: known))
            case .offer:
                let o = try JSONDecoder().decode(Offer.self, from: data)
                let reply = try await service.receiver.handleOffer(o)
                if reply.status == .accept {
                    service.transfers[o.transferId] = .init(id: o.transferId, name: o.originalFilename, progress: Double(reply.haveChunks.count) / Double(max(1, ChunkLedger(offer: o).chunkCount)), state: "receiving")
                }
                connection.sendJSON(.offerReply, reply)
            case .chunk:
                guard let f = ChunkFrame.decode(data) else { throw BridgeError.io("bad chunk frame") }
                if try await service.receiver.handleChunk(f), f.index % 16 == 15 {
                    connection.sendJSON(.chunkAck, ChunkAck(transferId: f.transferId.uuidString.lowercased(), index: Int(f.index)))
                }
            case .complete:
                let c = try JSONDecoder().decode(Complete.self, from: data)
                service.transfers[c.transferId]?.state = "verifying"
                let v = await service.receiver.handleComplete(c.transferId)
                service.transfers[c.transferId]?.state = v.ok ? "verified" : "failed: \(v.error ?? "")"
                service.note(v.ok ? "Verified \(v.relativePath ?? "")" : "Verification failed: \(v.error ?? "")")
                connection.sendJSON(.verified, v)
            case .ping:
                connection.sendMessage(.ping, Data("{}".utf8))
            case .reviewMediaRequest:
                let r = try JSONDecoder().decode(ReviewMediaRequest.self, from: data)
                guard let url = service.review.mediaFile(itemId: r.itemId, name: r.name) else {
                    connection.sendJSON(.error, WireError(code: "no_media", message: "no \(r.name) for this question")); return
                }
                let bytes = try Data(contentsOf: url, options: .mappedIfSafe)
                connection.sendMessage(.reviewMedia, ReviewMediaFrame.encode(r, bytes))
            case .liveWatch:
                let w = try JSONDecoder().decode(LiveWatch.self, from: data)
                guard deviceId != nil else { return }
                service.live.set(self, on: w.on)
            case .shout:
                var sh = try JSONDecoder().decode(Shout.self, from: data)
                sh.deviceId = deviceId
                connection.sendJSON(.shoutAck, service.live.record(sh))
            case .watchTimeline:
                guard deviceId != nil else { return }
                var r = try JSONDecoder().decode(WatchTimelineRequest.self, from: data)
                r.deviceId = deviceId
                connection.sendJSON(.watchTimelineAck, service.live.watch(r))
            case .pushRegister:
                let r = try JSONDecoder().decode(PushRegistration.self, from: data)
                guard let id = deviceId else { return }
                onScreen = r.foreground
                service.push.register(deviceId: id, r)
                connection.sendJSON(.pushRegisterAck, PushRegistrationAck(pushReady: service.push.isReady))
            case .reviewAnswer:
                let a = try JSONDecoder().decode(ReviewAnswer.self, from: data)
                var answer = a
                answer.deviceId = deviceId
                let ack = try service.review.record(answer)
                service.note(ack.ok ? "Review answered: \(a.choice) (\(a.itemId.prefix(8)))" : "Review answer refused: \(ack.reason ?? "")")
                connection.sendJSON(.reviewAnswerAck, ack)
                service.refreshReview(force: true)
            default:
                break
            }
        } catch {
            service.note("Error handling \(type): \(error.localizedDescription)")
            connection.sendJSON(.error, WireError(code: "bridge_error", message: error.localizedDescription))
        }
    }
}
