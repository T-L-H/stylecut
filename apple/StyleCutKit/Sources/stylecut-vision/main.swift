// stylecut-vision: what the performer's body, hands and face do in a recorded take, measured with Apple Vision on
// this Mac (no network, no cost). backend/stylecut/movement.py turns these tracks into movements (point, clap, turn,
// step in, smile…) and ties them to the song.
//
//   stylecut-vision <video> [--fps 15] [--max-seconds 600]   -> JSON on stdout
//
// Points are normalized to the upright picture (the phone's rotation applied), origin top-left, y down.
#if os(macOS)
import AVFoundation
import CoreGraphics
import Foundation
import ImageIO
import Vision

struct Args {
    var path = ""
    var fps = 15.0
    var maxSeconds = 600.0
}

func parseArgs() -> Args {
    var a = Args()
    var it = CommandLine.arguments.dropFirst().makeIterator()
    while let x = it.next() {
        switch x {
        case "--fps": a.fps = Double(it.next() ?? "") ?? a.fps
        case "--max-seconds": a.maxSeconds = Double(it.next() ?? "") ?? a.maxSeconds
        default: a.path = x
        }
    }
    return a
}

func fail(_ msg: String) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(1)
}

/// The phone records sideways pixels plus a rotation; Vision needs to know which way is up.
func orientation(_ t: CGAffineTransform) -> CGImagePropertyOrientation {
    switch (t.a, t.b, t.c, t.d) {
    case (0, 1, -1, 0): return .right
    case (0, -1, 1, 0): return .left
    case (-1, 0, 0, -1): return .down
    default: return .up
    }
}

func r4(_ v: Double) -> Double { (v * 10_000).rounded() / 10_000 }

/// Vision: origin bottom-left, y up. Ours: top-left, y down.
func pt(_ p: CGPoint) -> [Double] { [r4(Double(p.x)), r4(1 - Double(p.y))] }

let bodyJoints: [(VNHumanBodyPoseObservation.JointName, String)] = [
    (.nose, "nose"), (.neck, "neck"), (.leftEye, "lEye"), (.rightEye, "rEye"), (.leftEar, "lEar"), (.rightEar, "rEar"),
    (.leftShoulder, "lShoulder"), (.rightShoulder, "rShoulder"), (.leftElbow, "lElbow"), (.rightElbow, "rElbow"),
    (.leftWrist, "lWrist"), (.rightWrist, "rWrist"), (.root, "root"), (.leftHip, "lHip"), (.rightHip, "rHip"),
    (.leftKnee, "lKnee"), (.rightKnee, "rKnee"), (.leftAnkle, "lAnkle"), (.rightAnkle, "rAnkle"),
]

let handJoints: [(VNHumanHandPoseObservation.JointName, String)] = [
    (.wrist, "wrist"),
    (.thumbCMC, "thumbCMC"), (.thumbMP, "thumbMP"), (.thumbTip, "thumbTip"),
    (.indexMCP, "indexMCP"), (.indexPIP, "indexPIP"), (.indexTip, "indexTip"),
    (.middleMCP, "middleMCP"), (.middlePIP, "middlePIP"), (.middleTip, "middleTip"),
    (.ringMCP, "ringMCP"), (.ringPIP, "ringPIP"), (.ringTip, "ringTip"),
    (.littleMCP, "littleMCP"), (.littlePIP, "littlePIP"), (.littleTip, "littleTip"),
]

func body(_ o: VNHumanBodyPoseObservation) -> [String: [Double]] {
    var out: [String: [Double]] = [:]
    guard let pts = try? o.recognizedPoints(.all) else { return out }
    for (j, name) in bodyJoints {
        if let p = pts[j], p.confidence > 0.1 { out[name] = pt(p.location) + [r4(Double(p.confidence))] }
    }
    return out
}

func hand(_ o: VNHumanHandPoseObservation) -> [String: Any] {
    var joints: [String: [Double]] = [:]
    if let pts = try? o.recognizedPoints(.all) {
        for (j, name) in handJoints {
            if let p = pts[j], p.confidence > 0.2 { joints[name] = pt(p.location) + [r4(Double(p.confidence))] }
        }
    }
    let side: String
    switch o.chirality { case .left: side = "left"; case .right: side = "right"; default: side = "unknown" }
    return ["side": side, "joints": joints]
}

/// Face measures, all relative to the face box so they don't change when the performer steps closer.
func face(_ o: VNFaceObservation) -> [String: Any] {
    let b = o.boundingBox
    var f: [String: Any] = ["box": [r4(Double(b.minX)), r4(1 - Double(b.maxY)), r4(Double(b.width)), r4(Double(b.height))],
                            "conf": r4(Double(o.confidence))]
    if let y = o.yaw { f["yaw"] = r4(y.doubleValue) }
    if let r = o.roll { f["roll"] = r4(r.doubleValue) }
    if let p = o.pitch { f["pitch"] = r4(p.doubleValue) }
    guard let lm = o.landmarks else { return f }
    func pts(_ r: VNFaceLandmarkRegion2D?) -> [CGPoint] { r.map { Array($0.normalizedPoints) } ?? [] }
    func span(_ p: [CGPoint], _ k: KeyPath<CGPoint, CGFloat>) -> Double {
        guard let lo = p.map({ $0[keyPath: k] }).min(), let hi = p.map({ $0[keyPath: k] }).max() else { return 0 }
        return Double(hi - lo)
    }
    func meanY(_ p: [CGPoint]) -> Double { p.isEmpty ? 0 : p.map { Double($0.y) }.reduce(0, +) / Double(p.count) }
    let inner = pts(lm.innerLips), outer = pts(lm.outerLips)
    if !inner.isEmpty { f["mouthOpen"] = r4(span(inner, \.y)) }
    if outer.count >= 4 {
        f["mouthWidth"] = r4(span(outer, \.x))
        // corners above the middle of the lips = a smile (landmark y is up)
        let left = outer.min { $0.x < $1.x }!, right = outer.max { $0.x < $1.x }!
        f["smile"] = r4((Double(left.y) + Double(right.y)) / 2 - meanY(outer))
    }
    let le = pts(lm.leftEye), re = pts(lm.rightEye), lb = pts(lm.leftEyebrow), rb = pts(lm.rightEyebrow)
    if !le.isEmpty && !re.isEmpty {
        f["eyesOpen"] = r4((span(le, \.y) + span(re, \.y)) / 2)
        if !lb.isEmpty && !rb.isEmpty { f["brows"] = r4((meanY(lb) + meanY(rb)) / 2 - (meanY(le) + meanY(re)) / 2) }
    }
    return f
}

func run() {
    let a = parseArgs()
    guard !a.path.isEmpty else { fail("usage: stylecut-vision <video> [--fps 15] [--max-seconds 600]") }
    let asset = AVURLAsset(url: URL(fileURLWithPath: a.path))
    let sem = DispatchSemaphore(value: 0)
    var track: AVAssetTrack?
    var transform = CGAffineTransform.identity
    var natural = CGSize.zero
    Task {
        track = try? await asset.loadTracks(withMediaType: .video).first
        if let t = track {
            transform = (try? await t.load(.preferredTransform)) ?? .identity
            natural = (try? await t.load(.naturalSize)) ?? .zero
        }
        sem.signal()
    }
    sem.wait()
    guard let video = track, let reader = try? AVAssetReader(asset: asset) else { fail("cannot read video \(a.path)") }
    let out = AVAssetReaderTrackOutput(track: video, outputSettings: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA])
    out.alwaysCopiesSampleData = false
    reader.add(out)
    guard reader.startReading() else { fail("cannot decode video \(a.path)") }
    let orient = orientation(transform)
    let upright = (orient == .left || orient == .right) ? CGSize(width: natural.height, height: natural.width) : natural

    let bodyReq = VNDetectHumanBodyPoseRequest()
    let handReq = VNDetectHumanHandPoseRequest()
    handReq.maximumHandCount = 2
    let faceReq = VNDetectFaceLandmarksRequest()

    var samples: [[String: Any]] = []
    var next = 0.0
    let step = 1.0 / max(1.0, a.fps)
    while let sb = out.copyNextSampleBuffer() {
        let t = CMTimeGetSeconds(CMSampleBufferGetPresentationTimeStamp(sb))
        if t > a.maxSeconds { break }
        if t + 1e-3 < next { continue }
        next = t + step
        guard let px = CMSampleBufferGetImageBuffer(sb) else { continue }
        let h = VNImageRequestHandler(cvPixelBuffer: px, orientation: orient, options: [:])
        try? h.perform([bodyReq, handReq, faceReq])
        var s: [String: Any] = ["t": r4(t)]
        if let b = bodyReq.results?.max(by: { $0.confidence < $1.confidence }) {
            let j = body(b)
            if !j.isEmpty { s["body"] = j }
        }
        let hands = (handReq.results ?? []).map(hand).filter { !(($0["joints"] as? [String: [Double]]) ?? [:]).isEmpty }
        if !hands.isEmpty { s["hands"] = hands }
        // the biggest face is the performer
        if let f = faceReq.results?.max(by: { $0.boundingBox.width < $1.boundingBox.width }) { s["face"] = face(f) }
        samples.append(s)
    }
    let doc: [String: Any] = ["tool": "stylecut-vision", "version": 1, "path": a.path, "fps": a.fps,
                              "width": Double(upright.width.rounded()), "height": Double(upright.height.rounded()),
                              "samples": samples]
    guard let data = try? JSONSerialization.data(withJSONObject: doc, options: []) else { fail("cannot write JSON") }
    FileHandle.standardOutput.write(data)
}

run()
#else
print("stylecut-vision runs on macOS only")
#endif
