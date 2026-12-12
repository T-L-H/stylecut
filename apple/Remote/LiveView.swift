import StyleCutKit
import SwiftUI
import UIKit

/// The live mirror, sideways (the editor: "for the phone app, to mirror premiere it likely needs designed
/// horizontally"). Premiere's window fills the screen while StyleCut works; Premiere's questions slide in from the
/// right and light up the part of Premiere they are about; "Something's wrong" tells the supervisor on the Mac, with
/// the picture the editor saw.
struct LiveView: View {
    @ObservedObject var client: TransferClient
    var initialItem: String? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var openItem: String?
    @State private var drawer = true
    @State private var shouting = false
    @State private var picking = false
    @State private var waitingFor: String?      // "watch-<id>": open it when the video arrives
    @State private var watchError: String?
    @State private var pulse = false
    @State private var now = Date()
    private let tick = Timer.publish(every: 1, on: .main, in: .common).autoconnect()

    /// The question being looked at (open in the side panel), else the newest one.
    private var focusItem: ReviewItem? {
        if let id = openItem, let it = client.reviewItems.first(where: { $0.itemId == id }) { return it }
        return drawer ? client.reviewItems.first(where: { $0.focus != nil }) : nil
    }

    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .topLeading) {
                Color.black.ignoresSafeArea()
                mirror(in: geo.size)
                topBar.padding(.leading, 12).padding(.top, 8)
                VStack(alignment: .leading, spacing: 8) {
                    Spacer()
                    if let r = client.liveInfo?.reply { replyBanner(r) }
                    if let w = watchError { Text(w).font(.caption).padding(8).background(Capsule().fill(.black.opacity(0.7))) }
                    HStack(spacing: 8) { shoutButton; watchButton }
                }
                .frame(maxWidth: min(520, geo.size.width * 0.6), alignment: .leading)
                .padding(.leading, 12).padding(.bottom, 10)
                HStack(spacing: 0) {
                    Spacer()
                    if let id = openItem {
                        questionPanel(id).frame(width: min(420, geo.size.width * 0.5))
                            .transition(.move(edge: .trailing))
                    } else if drawer {
                        questionDrawer.frame(width: min(300, geo.size.width * 0.36))
                            .transition(.move(edge: .trailing))
                    }
                }
            }
        }
        .preferredColorScheme(.dark)
        .statusBarHidden()
        .persistentSystemOverlays(.hidden)
        .animation(.easeOut(duration: 0.2), value: openItem)
        .animation(.easeOut(duration: 0.2), value: drawer)
        .onAppear {
            OrientationLock.live = true
            rotate(.landscapeRight)
            if let i = initialItem { openItem = i }
            client.watchLive(true)
            withAnimation(.easeInOut(duration: 0.9).repeatForever(autoreverses: true)) { pulse = true }
        }
        .onDisappear {
            client.watchLive(false)
            OrientationLock.live = false
            rotate(.portrait)
        }
        .onReceive(tick) { now = $0 }
        // a new question while watching: show it in the drawer (its part of Premiere lights up)
        .onChange(of: client.reviewItems.first?.itemId) { _, id in if id != nil && openItem == nil { drawer = true } }
        .sheet(isPresented: $shouting) { ShoutSheet(client: client) }
        // the timeline's video is ready: open it
        .onChange(of: client.reviewItems.map(\.itemId)) { _, ids in
            if let w = waitingFor, ids.contains(w) { openItem = w; waitingFor = nil }
        }
        .confirmationDialog("Which timeline?", isPresented: $picking, titleVisibility: .visible) {
            ForEach(client.liveInfo?.sequences ?? []) { s in Button(s.name) { watch(s.sequenceId) } }
        } message: { Text("The run pauses while Premiere makes a video of it.") }
    }

    private func rotate(_ o: UIInterfaceOrientationMask) {
        guard let scene = UIApplication.shared.connectedScenes.first as? UIWindowScene else { return }
        scene.requestGeometryUpdate(.iOS(interfaceOrientations: o)) { _ in }
        scene.keyWindow?.rootViewController?.setNeedsUpdateOfSupportedInterfaceOrientations()
    }

    // MARK: the picture

    @ViewBuilder private func mirror(in size: CGSize) -> some View {
        if let img = client.liveImage {
            let fit = fitted(img.size, in: size)
            ZStack(alignment: .topLeading) {
                Image(uiImage: img).resizable().interpolation(.medium).frame(width: fit.width, height: fit.height)
                if let it = focusItem, let key = it.focus, let r = client.liveInfo?.areas[key] {
                    highlight(r, in: fit.size, label: label(key))
                }
            }
            .frame(width: fit.width, height: fit.height)
            .position(x: fit.midX, y: fit.midY)
        } else {
            VStack(spacing: 10) {
                ProgressView()
                Text(client.liveInfo?.premiere == false ? "Premiere isn't open on the Mac." :
                        client.connected ? "Waiting for Premiere's picture…" : "Not connected to the Mac.")
                    .foregroundStyle(.secondary)
            }.frame(width: size.width, height: size.height)
        }
    }

    private func fitted(_ img: CGSize, in box: CGSize) -> CGRect {
        guard img.width > 0, img.height > 0 else { return CGRect(origin: .zero, size: box) }
        let s = min(box.width / img.width, box.height / img.height)
        let w = img.width * s, h = img.height * s
        return CGRect(x: (box.width - w) / 2, y: (box.height - h) / 2, width: w, height: h)
    }

    /// The part of Premiere the question is about: everything else dims, the part glows.
    @ViewBuilder private func highlight(_ r: UIRect, in size: CGSize, label: String) -> some View {
        let rect = CGRect(x: r.x * size.width, y: r.y * size.height, width: r.width * size.width, height: r.height * size.height)
        ZStack(alignment: .topLeading) {
            Path { p in p.addRect(CGRect(origin: .zero, size: size)); p.addRoundedRect(in: rect, cornerSize: CGSize(width: 8, height: 8)) }
                .fill(Color.black.opacity(0.45), style: FillStyle(eoFill: true))
            RoundedRectangle(cornerRadius: 8).stroke(Theme.warn, lineWidth: pulse ? 4 : 2)
                .shadow(color: Theme.warn.opacity(0.9), radius: pulse ? 12 : 4)
                .frame(width: rect.width, height: rect.height).offset(x: rect.minX, y: rect.minY)
            Text(label).font(.caption.bold()).padding(.horizontal, 8).padding(.vertical, 3)
                .background(Capsule().fill(Theme.warn)).foregroundStyle(.black)
                .offset(x: rect.minX + 6, y: max(0, rect.minY - 22))
        }
        .allowsHitTesting(false)
    }

    private func label(_ key: String) -> String {
        ["timeline": "This is about the timeline", "monitor": "This is about the picture",
         "panel": "This is about the StyleCut panel", "effects": "This is about Effect Controls"][key] ?? key
    }

    // MARK: chrome

    private var fresh: Bool { (client.liveReceivedAt.map { now.timeIntervalSince($0) } ?? 99) < 3 }

    @ViewBuilder private var topBar: some View {
        HStack(spacing: 8) {
            Button { dismiss() } label: { Image(systemName: "xmark").font(.headline).padding(8) }
                .background(Circle().fill(.black.opacity(0.6)))
            HStack(spacing: 6) {
                Circle().fill(fresh ? Theme.rec : Theme.muted).frame(width: 8, height: 8)
                Text(client.liveInfo?.paused == true ? "RUN PAUSED" : fresh ? "LIVE" : "PAUSED").font(.caption.bold())
                if let s = client.liveInfo?.status { Text("· \(s)").font(.caption) }
            }
            .padding(.horizontal, 10).padding(.vertical, 6).background(Capsule().fill(.black.opacity(0.6)))
            if !drawer && openItem == nil {
                Button { drawer = true } label: {
                    Label("\(client.reviewItems.count)", systemImage: "questionmark.bubble").font(.caption.bold())
                        .padding(.horizontal, 10).padding(.vertical, 6)
                }
                .background(Capsule().fill(client.reviewItems.isEmpty ? Color.black.opacity(0.6) : Color.orange))
            }
        }
    }

    @ViewBuilder private var shoutButton: some View {
        Button { shouting = true } label: {
            Label("Something's wrong", systemImage: "exclamationmark.bubble.fill").font(.callout.bold())
                .padding(.horizontal, 14).padding(.vertical, 10)
        }
        .background(Capsule().fill(Theme.rec)).foregroundStyle(.white)
        .disabled(!client.connected)
    }

    @ViewBuilder private var watchButton: some View {
        Button {
            let seqs = client.liveInfo?.sequences ?? []
            if seqs.count > 1 { picking = true } else { watch(seqs.first?.sequenceId) }
        } label: {
            Group {
                if waitingFor != nil {
                    HStack(spacing: 6) { ProgressView().tint(.white); Text("Making the video…") }
                } else {
                    Label("Watch timeline", systemImage: "play.tv.fill")
                }
            }
            .font(.callout.bold()).padding(.horizontal, 14).padding(.vertical, 10)
        }
        .background(Capsule().fill(Theme.accent)).foregroundStyle(.white)
        .disabled(!client.connected || waitingFor != nil)
    }

    private func watch(_ sequenceId: String?) {
        watchError = nil
        Task {
            let (r, ack) = await client.watchTimeline(sequenceId)
            if ack.ok { waitingFor = r.itemId } else { watchError = ack.reason ?? "The Mac did not get it." }
        }
    }

    /// What StyleCut said back (to "Something's wrong" or a fix).
    @ViewBuilder private func replyBanner(_ r: LiveReply) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "sparkles").foregroundStyle(Theme.accent)
            VStack(alignment: .leading, spacing: 2) {
                if let n = r.note, !n.isEmpty { Text("You: \(n)").font(.caption2).foregroundStyle(.secondary).lineLimit(1) }
                Text(r.reply).font(.caption).lineLimit(3)
            }
        }
        .padding(10).background(RoundedRectangle(cornerRadius: 10).fill(.black.opacity(0.75)))
    }

    // MARK: questions

    @ViewBuilder private var questionDrawer: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(client.reviewItems.isEmpty ? "No questions" : "Questions (\(client.reviewItems.count))").font(.headline)
                Spacer()
                Button { drawer = false } label: { Image(systemName: "chevron.right.2") }
            }
            if client.reviewItems.isEmpty {
                Text("When StyleCut needs you, the question shows here and lights up what it's about.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            ScrollView {
                VStack(spacing: 6) {
                    ForEach(client.reviewItems) { it in
                        Button { openItem = it.itemId } label: {
                            HStack(alignment: .top, spacing: 8) {
                                Image(systemName: it.focus == nil ? "questionmark.circle" : "scope").foregroundStyle(Theme.warn)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(it.title).font(.subheadline.weight(.semibold)).multilineTextAlignment(.leading)
                                    if let s = it.sequenceName { Text(s).font(.caption2).foregroundStyle(.secondary) }
                                }
                                Spacer(minLength: 0)
                            }
                            .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                            .background(RoundedRectangle(cornerRadius: 8).fill(Theme.surface2))
                        }.buttonStyle(.plain)
                    }
                }
            }
        }
        .padding(10)
        .background(.ultraThinMaterial)
    }

    @ViewBuilder private func questionPanel(_ id: String) -> some View {
        NavigationStack {
            ReviewItemView(client: client, itemId: id)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        Button { openItem = nil } label: { Label("Premiere", systemImage: "chevron.left") }
                    }
                }
        }
        .background(Theme.bg)
        // answered (the item leaves the list): back to Premiere
        .onChange(of: client.reviewItems.contains(where: { $0.itemId == id })) { _, still in if !still { openItem = nil } }
    }
}

/// "Something's wrong": a few common ones to tap, or say it in your own words.
struct ShoutSheet: View {
    @ObservedObject var client: TransferClient
    @Environment(\.dismiss) private var dismiss
    @State private var note = ""
    @State private var sending = false
    @State private var error: String?
    private let quick = ["Wrong word on screen", "Word is cut off", "Mask is off the person", "Wrong clip", "It's stuck",
                         "Clicked the wrong thing", "Stop the run"]

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text("Type what you saw. The AI on your Mac reads it, looks at the same picture and fixes it: retypes a word, puts it back at your size, redoes a step or moves where things go. It never adds anything you didn't use.")
                        .font(.callout).foregroundStyle(.secondary)
                    FlowChips(items: quick, selected: note) { note = $0 }
                    TextField("Type what's wrong, e.g. \"COUCH should say COUCHES\"", text: $note, axis: .vertical)
                        .textFieldStyle(.roundedBorder).lineLimit(1...3)
                    if let e = error { Text(e).foregroundStyle(.red).font(.callout) }
                }.padding()
            }
            .navigationTitle("Something's wrong")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Send") { send() }.disabled(sending || note.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
    }

    private func send() {
        sending = true; error = nil
        Task {
            let ack = await client.shout(note.trimmingCharacters(in: .whitespacesAndNewlines))
            sending = false
            if ack.ok { dismiss() } else { error = ack.reason ?? "The Mac did not get it." }
        }
    }
}

/// Tappable chips that wrap onto the next line.
struct FlowChips: View {
    let items: [String]
    let selected: String
    let pick: (String) -> Void
    var body: some View {
        let cols = [GridItem(.adaptive(minimum: 150), spacing: 8)]
        LazyVGrid(columns: cols, alignment: .leading, spacing: 8) {
            ForEach(items, id: \.self) { s in
                Button { pick(s) } label: {
                    Text(s).font(.callout).frame(maxWidth: .infinity).padding(.vertical, 8)
                        .background(RoundedRectangle(cornerRadius: 8).fill(s == selected ? Theme.accent.opacity(0.35) : Theme.surface2))
                }.buttonStyle(.plain)
            }
        }
    }
}
