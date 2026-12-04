import SwiftUI
import StyleCutKit

/// "What I learned" on the phone: every decision StyleCut read from the master edit. Tap one to watch that moment in
/// the master (and in a generated song, when there is one) and say whether it's your style. Answers are sent together;
/// anything left open comes back as a new question.
/// The same screen shows the "Footage check" (`footage_review`): what the Mac measured in the takes, each finding
/// with a clip, answered "Useful" / "Not an issue for me". It is advice only; nothing is rejected or changed.
struct ReviewWords {
    let title, intro, yes, no, yesNow, noNow, clipCaption, emptyButton, what: String
    static func of(_ item: ReviewItem) -> ReviewWords {
        item.kind == .footageReview
            ? ReviewWords(title: "Footage check",
                          intro: "What the Mac measured in your takes: focus, exposure, light, blur, shake, faces and framing. “Technical” means it can be measured; “Suggestion” is taste, yours to decide. Nothing is rejected or changed: you choose your takes. Your answers only change what it points out next time.",
                          yes: "Useful", no: "Not an issue for me", yesNow: "You said: useful", noNow: "You said: not an issue",
                          clipCaption: "This moment in the take (a second either side).",
                          emptyButton: "Mark findings to send", what: "finding")
            : ReviewWords(title: "What I learned",
                          intro: "These are choices StyleCut read from your master edit. Tap one to watch it, then say whether it's your style. Only “My style” choices are reused as your style; “Not my style” is left out of the songs StyleCut makes.",
                          yes: "My style", no: "Not my style", yesNow: "Currently: my style", noNow: "Currently: not my style",
                          clipCaption: "This moment in your master edit (a couple of seconds either side).",
                          emptyButton: "Mark decisions to send", what: "decision")
    }
}

struct DecisionsReviewView: View {
    @ObservedObject var client: TransferClient
    let item: ReviewItem
    @Environment(\.dismiss) private var dismiss
    @State private var verdicts: [String: Bool] = [:]
    @State private var open: ReviewEntry?
    @State private var sending = false
    @State private var error: String?

    var entries: [ReviewEntry] { item.entries ?? [] }
    var groups: [(String, [ReviewEntry])] {
        var order: [String] = []
        var by: [String: [ReviewEntry]] = [:]
        for e in entries { if by[e.kind] == nil { order.append(e.kind) }; by[e.kind, default: []].append(e) }
        return order.map { ($0, by[$0] ?? []) }
    }
    func state(_ e: ReviewEntry) -> Bool? { verdicts[e.id] ?? e.approved }

    var body: some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 6) {
                    Text(ReviewWords.of(item).intro)
                        .font(.subheadline).foregroundStyle(.secondary)
                    Text("\(verdicts.count) answered here · \(entries.filter { $0.approved == nil && verdicts[$0.id] == nil }.count) left")
                        .font(.caption).monospacedDigit()
                }
            }
            ForEach(groups, id: \.0) { kind, list in
                Section(kind) {
                    ForEach(list) { e in
                        Button { open = e } label: { row(e) }.foregroundStyle(.primary)
                    }
                }
            }
        }
        .navigationTitle(ReviewWords.of(item).title).navigationBarTitleDisplayMode(.inline)
        .safeAreaInset(edge: .bottom) {
            VStack(spacing: 6) {
                if let error { Text(error).font(.caption).foregroundStyle(Theme.rec) }
                Button(verdicts.isEmpty ? ReviewWords.of(item).emptyButton : "Send \(verdicts.count) answer\(verdicts.count == 1 ? "" : "s") to the Mac") { send() }
                    .buttonStyle(PrimaryButtonStyle()).disabled(verdicts.isEmpty || sending).opacity(verdicts.isEmpty ? 0.5 : 1)
            }.padding(.horizontal).padding(.vertical, 8).background(.bar)
        }
        .sheet(item: $open) { e in
            NavigationStack {
                DecisionDetail(client: client, item: item, entry: e, verdict: state(e)) { v in
                    verdicts[e.id] = v
                    open = next(after: e)
                }
            }
            .presentationDetents([.large])
        }
    }

    func row(_ e: ReviewEntry) -> some View {
        HStack(spacing: 10) {
            Image(systemName: state(e) == true ? "checkmark.circle.fill" : state(e) == false ? "xmark.circle.fill" : "circle")
                .foregroundStyle(state(e) == true ? Theme.ok : state(e) == false ? Theme.rec : Theme.muted)
            VStack(alignment: .leading, spacing: 2) {
                Text(e.title).font(.callout).lineLimit(2)
                if let c = e.context { Text(c).font(.caption).foregroundStyle(.secondary) }
                if let h = e.hint { Label(h, systemImage: "arrow.uturn.backward").font(.caption).foregroundStyle(Theme.accent) }
            }
            Spacer()
            if e.video != nil { Image(systemName: "play.circle").foregroundStyle(Theme.accent) }
        }
    }

    /// The next decision still without an answer, so the user can go through them one after another.
    func next(after e: ReviewEntry) -> ReviewEntry? {
        guard let i = entries.firstIndex(of: e) else { return nil }
        return entries[(i + 1)...].first { state($0) == nil }
    }

    func send() {
        sending = true; error = nil
        let a = ReviewAnswer(itemId: item.itemId, choice: "save", answeredAt: ISO8601DateFormatter().string(from: Date()),
                             verdicts: verdicts)
        Task {
            let ack = await client.answer(a)
            sending = false
            if ack.ok { dismiss() } else { error = ack.reason ?? "The Mac did not take the answers." }
        }
    }
}

/// One decision: the moment in the master, the same moment in a generated song, and the two answers.
struct DecisionDetail: View {
    @ObservedObject var client: TransferClient
    let item: ReviewItem
    let entry: ReviewEntry
    let verdict: Bool?
    let answer: (Bool) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var showing = 0      // 0 master, 1 generated song

    var name: String? { showing == 1 ? entry.targetVideo : entry.video }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text(entry.kind.uppercased()).font(.caption.weight(.semibold)).foregroundStyle(Theme.accent)
                Text(entry.title).font(.title3.weight(.semibold))
                if let c = entry.context { Text(c).font(.subheadline).foregroundStyle(.secondary) }
                if let h = entry.hint {
                    Label(h, systemImage: "arrow.uturn.backward").font(.footnote).foregroundStyle(Theme.accent)
                }
                if entry.targetVideo != nil {
                    Picker("Show", selection: $showing) {
                        Text("Your master").tag(0)
                        Text(entry.targetLabel ?? "New song").tag(1)
                    }.pickerStyle(.segmented)
                }
                Group {
                    if let n = name, let url = client.media(item, n) {
                        PreviewPlayer(url: url).id(url)
                    } else if name != nil {
                        ProgressView("Loading the clip from the Mac…").frame(maxWidth: .infinity, minHeight: 220)
                    } else {
                        Label("No clip for this one", systemImage: "film").foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, minHeight: 120)
                    }
                }
                Text(showing == 1 ? "How StyleCut carried this into \(entry.targetLabel ?? "the new song")."
                                  : ReviewWords.of(item).clipCaption)
                    .font(.caption).foregroundStyle(.secondary)
                VStack(spacing: 10) {
                    Button { answer(true) } label: { Label(ReviewWords.of(item).yes, systemImage: "checkmark") }
                        .buttonStyle(PrimaryButtonStyle())
                    Button { answer(false) } label: {
                        Label(ReviewWords.of(item).no, systemImage: "xmark").frame(maxWidth: .infinity).padding(.vertical, 8)
                    }.buttonStyle(.bordered).tint(Theme.rec)
                    if let v = verdict {
                        Text(v ? ReviewWords.of(item).yesNow : ReviewWords.of(item).noNow).font(.caption).foregroundStyle(.secondary)
                    }
                }.padding(.top, 4)
            }.padding()
        }
        .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Close") { dismiss() } } }
        .onAppear { client.requestMedia(item, entry.video); client.requestMedia(item, entry.targetVideo) }
        .onChange(of: entry) { _, e in client.requestMedia(item, e.video); client.requestMedia(item, e.targetVideo) }
    }
}
