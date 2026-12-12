import AVFoundation
import StyleCutKit
import SwiftUI

/// "Where do you want it?" (review kind place_on_song). The song plays here; for an impact the creator taps the song's
/// timeline (or the big button, in time with the music) and each tap lands on the nearest beat; for the words they tick
/// the ones they want on screen and fix any StyleCut heard wrong. StyleCut's proposal is shown first, so "Keep yours"
/// is one tap.
struct PlacementView: View {
    @ObservedObject var client: TransferClient
    let item: ReviewItem
    @Environment(\.dismiss) private var dismiss

    @State private var points: [Double] = []
    @State private var words: [PickedWord] = []
    @State private var player: AVPlayer?
    @State private var now: Double = 0          // song seconds
    @State private var playing = false
    @State private var stopAt: Double?
    @State private var observer: Any?
    @State private var sending = false
    @State private var error: String?
    @State private var dragging: Int?        // the place being dragged (-1: the drag started on empty strip)

    private var tl: SongTimeline { item.timeline ?? SongTimeline(audio: nil, fromSec: 0, toSec: 1, beats: [], mode: "points", marks: []) }
    private var isWords: Bool { tl.mode == "words" }
    private let pxPerSec: CGFloat = 110

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text(item.title).font(.title3.bold())
                if let d = item.detail { Text(d).foregroundStyle(.secondary) }
                transport
                strip
                if isWords { wordList } else { pointControls }
                answerButtons
                if let e = error { Text(e).foregroundStyle(.red).font(.callout) }
            }.padding()
        }
        .scrollDismissesKeyboard(.interactively)
        .navigationTitle(item.sequenceName ?? "Where?")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            points = isWords ? [] : tl.marks.map(\.t)
            words = tl.marks.map { PickedWord(start: $0.t, text: $0.text ?? "", on: $0.on ?? false) }
            now = tl.fromSec
            client.requestMedia(item, tl.audio)
        }
        .onDisappear { player?.pause(); if let o = observer { player?.removeTimeObserver(o) } }
    }

    // MARK: playback

    private var audioURL: URL? { client.media(item, tl.audio) }

    @ViewBuilder private var transport: some View {
        HStack(spacing: 12) {
            Button { toggle() } label: {
                Image(systemName: playing ? "pause.circle.fill" : "play.circle.fill").font(.system(size: 40))
            }.disabled(audioURL == nil)
            VStack(alignment: .leading) {
                Text(String(format: "%.1f s", now)).font(.headline.monospacedDigit())
                Text(audioURL == nil ? "Loading the song from the Mac…" : "\(item.sequenceName ?? "Song") · \(String(format: "%.0f", tl.fromSec))–\(String(format: "%.0f", tl.toSec)) s")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
        }
    }

    private func ensurePlayer() -> AVPlayer? {
        if let p = player { return p }
        guard let u = audioURL else { return nil }
        try? AVAudioSession.sharedInstance().setCategory(.playback)
        let p = AVPlayer(url: u)
        observer = p.addPeriodicTimeObserver(forInterval: CMTime(value: 1, timescale: 30), queue: .main) { t in
            now = tl.fromSec + t.seconds
            if let s = stopAt, now >= s { p.pause(); playing = false; stopAt = nil }
            if now >= tl.toSec - 0.02 { playing = false }
        }
        player = p
        return p
    }

    private func toggle() {
        guard let p = ensurePlayer() else { return }
        if playing { p.pause(); playing = false; return }
        if now >= tl.toSec - 0.05 { seek(tl.fromSec) }
        stopAt = nil
        p.play(); playing = true
    }

    private func seek(_ songSec: Double) {
        let t = max(0, songSec - tl.fromSec)
        ensurePlayer()?.seek(to: CMTime(seconds: t, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
        now = songSec
    }

    private func playWord(_ w: PickedWord, end: Double?) {
        seek(max(tl.fromSec, w.start - 0.25))
        stopAt = (end ?? w.start + 0.4) + 0.25
        ensurePlayer()?.play(); playing = true
    }

    // MARK: timeline strip

    @ViewBuilder private var strip: some View {
        let dur = max(0.1, tl.toSec - tl.fromSec)
        if isWords {
            ScrollViewReader { proxy in
                ScrollView(.horizontal, showsIndicators: true) {
                    ZStack(alignment: .topLeading) {
                        // one invisible anchor per second, to follow the playhead
                        HStack(spacing: 0) {
                            ForEach(0..<Int(dur.rounded(.up)), id: \.self) { s in Color.clear.frame(width: pxPerSec, height: 1).id(s) }
                        }
                        canvas(pxPerSec)
                            .frame(width: CGFloat(dur) * pxPerSec, height: 90)
                            .gesture(SpatialTapGesture().onEnded { v in seek(tl.fromSec + Double(v.location.x / pxPerSec)) })
                    }
                }
                .frame(height: 96)
                .onChange(of: Int(now - tl.fromSec)) { _, s in if playing { withAnimation { proxy.scrollTo(s, anchor: .center) } } }
            }
            Text("Blue lines: the words you picked. Tap the strip to jump there.").font(.caption).foregroundStyle(.secondary)
        } else {
            // the whole stretch fits the width, so a place can be dragged along it (no scrolling to fight with)
            GeometryReader { g in
                let px = g.size.width / CGFloat(dur)
                canvas(px)
                    .gesture(DragGesture(minimumDistance: 0).onChanged { v in
                        let t = tl.fromSec + Double(v.location.x / px)
                        if dragging == nil {
                            let t0 = tl.fromSec + Double(v.startLocation.x / px)
                            dragging = points.indices.min(by: { abs(points[$0] - t0) < abs(points[$1] - t0) })
                                .flatMap { abs(points[$0] - t0) <= Double(16 / px) ? $0 : nil } ?? -1
                        }
                        if let i = dragging, i >= 0, abs(v.translation.width) > 4 {
                            points[i] = min(tl.toSec, max(tl.fromSec, t))
                        }
                    }.onEnded { v in
                        let moved = abs(v.translation.width) > 4
                        if let i = dragging, i >= 0, moved {
                            points[i] = tl.snapped(points[i]); points.sort()
                        } else if !moved {
                            tapPoint(tl.fromSec + Double(v.location.x / px))
                        }
                        dragging = nil
                    })
            }
            .frame(height: 90)
            Text("Tap the strip to add a place, drag a place to move it (it lands on the nearest beat, the grey ticks), tap a place to remove it.")
                .font(.caption).foregroundStyle(.secondary)
        }
    }

    private func canvas(_ px: CGFloat) -> some View {
        Canvas { ctx, size in
            for b in tl.beats {
                let x = CGFloat(b - tl.fromSec) * px
                ctx.fill(Path(CGRect(x: x - 0.5, y: size.height * 0.55, width: 1, height: size.height * 0.45)), with: .color(Theme.muted.opacity(0.7)))
            }
            if isWords {
                for w in words where w.on {
                    let x = CGFloat(w.start - tl.fromSec) * px
                    ctx.fill(Path(CGRect(x: x - 1, y: 4, width: 2, height: size.height * 0.5)), with: .color(Theme.accent))
                }
            } else {
                for p in points {
                    let x = CGFloat(p - tl.fromSec) * px
                    ctx.fill(Path(ellipseIn: CGRect(x: x - 9, y: 8, width: 18, height: 18)), with: .color(Theme.warn))
                    ctx.fill(Path(CGRect(x: x - 1, y: 26, width: 2, height: size.height - 26)), with: .color(Theme.warn))
                }
            }
            let ph = CGFloat(now - tl.fromSec) * px
            ctx.fill(Path(CGRect(x: ph - 1, y: 0, width: 2, height: size.height)), with: .color(.white))
        }
        .background(Theme.surface)
        .contentShape(Rectangle())
    }

    private func tapPoint(_ t: Double) {
        let s = tl.snapped(t)
        if let i = points.firstIndex(where: { abs($0 - s) < 0.12 }) { points.remove(at: i) } else { points.append(s); points.sort() }
    }

    // MARK: impact

    @ViewBuilder private var pointControls: some View {
        VStack(spacing: 10) {
            Button { tapPoint(now) } label: {
                Label("Here!", systemImage: "hand.tap.fill").frame(maxWidth: .infinity).padding(.vertical, 10)
            }
            .buttonStyle(.bordered).tint(Theme.warn).disabled(!playing)
            Text(playing ? "Tap “Here!” in time with the music where you want it." : "Play the song, then tap “Here!” where you want it.")
                .font(.caption).foregroundStyle(.secondary)
            HStack {
                Text("\(points.count) place\(points.count == 1 ? "" : "s"): " + points.map { String(format: "%.2f", $0) }.joined(separator: ", "))
                    .font(.callout.monospacedDigit())
                Spacer()
                Button("Clear") { points = [] }.disabled(points.isEmpty)
                Button("Mine") { points = tl.marks.map(\.t) }
            }
        }
    }

    // MARK: words

    @ViewBuilder private var wordList: some View {
        let ends = Dictionary(tl.marks.map { ($0.t, $0.end) }, uniquingKeysWith: { a, _ in a })
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("\(words.filter(\.on).count) of \(words.count) words on screen").font(.headline)
                Spacer()
                Button("None") { for i in words.indices { words[i].on = false } }
            }
            Text("Retype any word I heard wrong — it's fixed in the song's lyrics too.").font(.caption).foregroundStyle(.secondary)
            Button { addWord() } label: {
                Label(String(format: "Add a word I missed at %.1f s", tl.snapped(now)), systemImage: "plus.circle")
            }.buttonStyle(.bordered)
            ForEach(words.indices, id: \.self) { i in
                HStack(spacing: 10) {
                    Button { words[i].on.toggle() } label: {
                        Image(systemName: words[i].on ? "checkmark.square.fill" : "square").font(.title3)
                            .foregroundStyle(words[i].on ? Theme.accent : Theme.muted)
                    }.buttonStyle(.plain)
                    Text(String(format: "%.1f", words[i].start)).font(.caption.monospacedDigit()).foregroundStyle(.secondary).frame(width: 36)
                    TextField("word", text: $words[i].text).textFieldStyle(.roundedBorder)
                        .textInputAutocapitalization(.characters).autocorrectionDisabled()
                    Button { playWord(words[i], end: ends[words[i].start] ?? nil) } label: { Image(systemName: "speaker.wave.2") }
                        .buttonStyle(.borderless).disabled(audioURL == nil)
                }
            }
        }
    }

    /// A word StyleCut did not hear, at the playhead (on the beat when one is that close; play and pause where it's
    /// sung, then add it). It starts ticked, with an empty box to type it in.
    private func addWord() {
        let t = (tl.snapped(now) - now).magnitude <= 0.12 ? tl.snapped(now) : now
        let w = PickedWord(start: (t * 100).rounded() / 100, text: "", on: true, added: true)
        words.append(w)
        words.sort { $0.start < $1.start }
    }

    // MARK: answer

    @ViewBuilder private var answerButtons: some View {
        VStack(spacing: 10) {
            if isWords {
                button("Use these \(words.filter(\.on).count) words", prominent: true,
                       enabled: words.contains(where: \.on) && !words.contains(where: { $0.added == true && $0.on && $0.text.trimmingCharacters(in: .whitespaces).isEmpty })) { send("save") }
            } else {
                let changed = points != tl.marks.map(\.t)
                button(changed ? "Use my \(points.count) place\(points.count == 1 ? "" : "s")" : "Keep yours (\(points.count))", prominent: true) { send("save") }
            }
            button("Decide later", subtle: true) { send("skip") }
        }.disabled(sending)
    }

    @ViewBuilder private func button(_ title: String, prominent: Bool = false, subtle: Bool = false, enabled: Bool = true,
                                     _ action: @escaping () -> Void) -> some View {
        let b = Button(action: action) { Text(title).frame(maxWidth: .infinity).padding(.vertical, 4) }.disabled(!enabled)
        if prominent { b.buttonStyle(.borderedProminent) } else if subtle { b.buttonStyle(.borderless) } else { b.buttonStyle(.bordered) }
    }

    private func send(_ choice: String) {
        sending = true; error = nil
        player?.pause(); playing = false
        let a = ReviewAnswer(itemId: item.itemId, choice: choice, answeredAt: ISO8601DateFormatter().string(from: Date()),
                             times: choice == "save" && !isWords ? points : nil,
                             words: choice == "save" && isWords ? words : nil)
        Task {
            let ack = await client.answer(a)
            sending = false
            if ack.ok { dismiss() } else { error = ack.reason ?? "The Mac did not take the answer." }
        }
    }
}
