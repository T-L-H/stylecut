#if canImport(Network)
import Foundation
import Network
import CryptoKit

/// NWProtocolFramer for the StyleCut wire format (8-byte header: type, length; then payload).
/// Pattern follows Apple's "Building a custom peer-to-peer protocol" sample.
public final class StyleCutFramer: NWProtocolFramerImplementation {
    public static let definition = NWProtocolFramer.Definition(implementation: StyleCutFramer.self)
    public static var label: String { "StyleCut" }

    public required init(framer: NWProtocolFramer.Instance) {}
    public func start(framer: NWProtocolFramer.Instance) -> NWProtocolFramer.StartResult { .ready }
    public func wakeup(framer: NWProtocolFramer.Instance) {}
    public func stop(framer: NWProtocolFramer.Instance) -> Bool { true }
    public func cleanup(framer: NWProtocolFramer.Instance) {}

    public func handleOutput(framer: NWProtocolFramer.Instance, message: NWProtocolFramer.Message, messageLength: Int, isComplete: Bool) {
        let type = message.styleCutType
        var header = Data(capacity: 8)
        var t = type.rawValue.bigEndian, l = UInt32(messageLength).bigEndian
        withUnsafeBytes(of: &t) { header.append(contentsOf: $0) }
        withUnsafeBytes(of: &l) { header.append(contentsOf: $0) }
        framer.writeOutput(data: header)
        do { try framer.writeOutputNoCopy(length: messageLength) } catch {}
    }

    public func handleInput(framer: NWProtocolFramer.Instance) -> Int {
        while true {
            var parsed: (WireType?, Int)?
            let ok = framer.parseInput(minimumIncompleteLength: WireFraming.headerSize, maximumLength: WireFraming.headerSize) { buffer, _ in
                guard let buffer, buffer.count >= WireFraming.headerSize else { return 0 }
                parsed = WireFraming.parseHeader(Data(buffer))
                return WireFraming.headerSize
            }
            guard ok, let header = parsed else { return WireFraming.headerSize }
            let (type, length) = header
            let message = NWProtocolFramer.Message(styleCutType: type ?? .error)
            if !framer.deliverInputNoCopy(length: length, message: message, isComplete: true) { return 0 }
        }
    }
}

public extension NWProtocolFramer.Message {
    convenience init(styleCutType: WireType) {
        self.init(definition: StyleCutFramer.definition)
        self["StyleCutType"] = styleCutType
    }
    var styleCutType: WireType { (self["StyleCutType"] as? WireType) ?? .error }
}

public enum StyleCutNetwork {
    public static let serviceType = "_stylecut._tcp"

    /// TLS 1.2 PSK (TLS_PSK_WITH_AES_128_GCM_SHA256) with the pairing-derived key, plus the framer.
    /// Identity = bridgeId (one key per Bridge; re-pairing rotates it).
    public static func parameters(psk: SymmetricKey, identity: String) -> NWParameters {
        let tls = NWProtocolTLS.Options()
        let key = psk.withUnsafeBytes { DispatchData(bytes: $0) }
        let id = Data(identity.utf8).withUnsafeBytes { DispatchData(bytes: $0) }
        sec_protocol_options_add_pre_shared_key(tls.securityProtocolOptions, key as __DispatchData, id as __DispatchData)
        sec_protocol_options_append_tls_ciphersuite(tls.securityProtocolOptions,
                                                     tls_ciphersuite_t(rawValue: UInt16(TLS_PSK_WITH_AES_128_GCM_SHA256))!)
        sec_protocol_options_set_min_tls_protocol_version(tls.securityProtocolOptions, .TLSv12)
        sec_protocol_options_set_max_tls_protocol_version(tls.securityProtocolOptions, .TLSv12)
        let tcp = NWProtocolTCP.Options()
        tcp.enableKeepalive = true
        tcp.keepaliveIdle = 10
        let params = NWParameters(tls: tls, tcp: tcp)
        params.includePeerToPeer = true
        params.defaultProtocolStack.applicationProtocols.insert(NWProtocolFramer.Options(definition: StyleCutFramer.definition), at: 0)
        return params
    }
}

/// Typed send/receive helpers over an NWConnection using the StyleCut framer.
public extension NWConnection {
    func sendMessage(_ type: WireType, _ payload: Data, completion: @escaping (NWError?) -> Void = { _ in }) {
        let message = NWProtocolFramer.Message(styleCutType: type)
        let context = NWConnection.ContentContext(identifier: "\(type)", metadata: [message])
        send(content: payload, contentContext: context, isComplete: true, completion: .contentProcessed(completion))
    }

    func sendJSON<T: Encodable>(_ type: WireType, _ value: T, completion: @escaping (NWError?) -> Void = { _ in }) {
        do { sendMessage(type, try JSONEncoder().encode(value), completion: completion) }
        catch { completion(.posix(.EINVAL)) }
    }

    /// Receive the next framed message. Call again from the handler to keep reading.
    func receiveStyleCut(_ handler: @escaping (WireType?, Data?, NWError?) -> Void) {
        receiveMessage { content, context, _, error in
            let msg = context?.protocolMetadata(definition: StyleCutFramer.definition) as? NWProtocolFramer.Message
            handler(msg?.styleCutType, content, error)
        }
    }
}
#endif
