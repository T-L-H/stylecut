import SwiftUI
import AVKit
import UserNotifications
import StyleCutKit

/// Questions from Premiere (sent by StyleCut Bridge): confirm a result, tap the performer, pick an option, or watch a
/// finished edit. The answer goes back to the Mac, where the Premiere panel acts on it.

enum ReviewRoute: Hashable { case list, item(String) }

/// The top of the Productions screen: the Mac link and the open questions.
struct ReviewEntrySection: View {
    @ObservedObject var client: TransferClient
    @State private var live = false
    var body: some View {
        Section {
            NavigationLink(value: ReviewRoute.list) {
                HStack {
                    Label("Questions from Premiere", systemImage: "questionmark.bubble")
                    Spacer()
                    if ReviewGroups(client.reviewItems).current > 0 {
                        Text("\(ReviewGroups(client.reviewItems).current)").font(.caption.bold()).padding(.horizontal, 8).padding(.vertical, 2)
                            .background(Capsule().fill(.orange))
                    }
                }
            }
            if client.connected {
                Button { live = true } label: { Label("Watch Premiere live", systemImage: "rectangle.on.rectangle.angled") }
            }
        } footer: {
            Text(client.isPaired ? (client.connected ? "Connected to \(client.macName ?? "your Mac")" : client.status)
                                 : "Pair with your Mac (Mac section above) to get questions here.")
        }
        .fullScreenCover(isPresented: $live) { LiveView(client: client) }
    }
}

/// The phone's questions sorted for the list: approvals of finished edits first, then questions from the last day,
/// then the rest (folded away).
struct ReviewGroups {
    var approvals: [ReviewItem] = [], recent: [ReviewItem] = [], older: [ReviewItem] = []
    /// What the Questions badge counts: older questions are folded away, so they don't count.
    var current: Int { approvals.count + recent.count }
    init(_ items: [ReviewItem], now: Date = Date()) {
        let iso = ISO8601DateFormatter(), frac = ISO8601DateFormatter()
        frac.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let cutoff = now.addingTimeInterval(-86_400)
        for it in items where it.itemId.hasPrefix("walkthrough-") == false && it.itemId.hasPrefix("e2e-") == false {
            let at = frac.date(from: it.createdAt) ?? iso.date(from: it.createdAt) ?? now
            if it.kind == .watchEdit && at >= cutoff { approvals.append(it) }
            else if at >= cutoff { recent.append(it) }
            else { older.append(it) }
        }
    }
}

struct ReviewListView: View {
    @ObservedObject var client: TransferClient
    @State private var notificationsAllowed: Bool?
    @State private var showOlder = false

    func rows(_ items: [ReviewItem]) -> some View {
        ForEach(items) { it in
            NavigationLink(value: ReviewRoute.item(it.itemId)) { ReviewRow(client: client, item: it) }
        }
    }
    var body: some View {
        List {
            if notificationsAllowed == false || notificationsAllowed == nil {
                Section {
                    Button("Notify me when Premiere asks something") {
                        Task {
                            notificationsAllowed = (try? await UNUserNotificationCenter.current()
                                .requestAuthorization(options: [.alert, .sound, .badge])) ?? false
                        }
                    }
                } footer: { Text("You get a notification when StyleCut isn't open, sent from your Mac through Apple. While StyleCut is open, questions just show here.") }
            }
            if client.reviewItems.isEmpty {
                ContentUnavailableView("No questions", systemImage: "checkmark.circle",
                                       description: Text(client.connected ? "Premiere has nothing to ask right now." : client.status))
            }
            let g = ReviewGroups(client.reviewItems)
            if !g.approvals.isEmpty {
                Section("Ready to approve") { rows(g.approvals) }
            }
            if !g.recent.isEmpty {
                Section(g.approvals.isEmpty ? "" : "Questions") { rows(g.recent) }
            }
            if !g.older.isEmpty {
                // live Full Test (2026-12-12): 71 questions from earlier runs buried the one approval that mattered
                Section {
                    DisclosureGroup("Older questions (\(g.older.count))", isExpanded: $showOlder) { rows(g.older) }
                } footer: { Text("Asked more than a day ago. Premiere may not need them any more.") }
            }
        }
        .navigationTitle("Questions")
        .task {
            let s = await UNUserNotificationCenter.current().notificationSettings()
            notificationsAllowed = s.authorizationStatus == .authorized || s.authorizationStatus == .provisional
        }
    }
}

struct ReviewRow: View {
    @ObservedObject var client: TransferClient
    let item: ReviewItem
    var body: some View {
        HStack(spacing: 12) {
            Group {
                if let u = client.media(item, item.image), let img = UIImage(contentsOfFile: u.path) {
                    Image(uiImage: img).resizable().scaledToFill()
                } else {
                    Image(systemName: icon).font(.title2).foregroundStyle(.secondary)
                }
            }
            .frame(width: 44, height: 60).clipShape(RoundedRectangle(cornerRadius: 6)).background(Color.black.opacity(0.3))
            VStack(alignment: .leading, spacing: 2) {
                Text(item.title).font(.headline).lineLimit(2)
                // which shoot and which edit/song (live Full Test: dozens of "Is this what you sing?" rows looked alike)
                let sub = [item.productionName, item.sequenceName].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
                if !sub.isEmpty { Text(sub).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
            }
        }
    }
    var icon: String {
        switch item.kind { case .confirm: "checkmark.seal"; case .tapSubject: "hand.tap"; case .choose: "list.bullet"; case .watchEdit: "play.rectangle"; case .reviewDecisions: "sparkles.rectangle.stack"; case .compare: "rectangle.split.2x1"; case .footageReview: "eye"; case .fixText: "text.bubble"; case .placeOnSong: "waveform.badge.plus"; case .likeThis: "hand.thumbsup"; case .watchProgress: "play.tv" }
    }
}

struct ReviewItemView: View {
    @ObservedObject var client: TransferClient
    let itemId: String
    @Environment(\.dismiss) private var dismiss
    @State private var tap: CGPoint?          // 0…1 in the picture
    @State private var note = ""
    @State private var sending = false
    @State private var error: String?
    @State private var done = false
    @State private var showing = 0     // compare: which preview

    var item: ReviewItem? { client.reviewItems.first { $0.itemId == itemId } }

    var body: some View {
        if let it = item, it.kind == .reviewDecisions || it.kind == .footageReview {
            DecisionsReviewView(client: client, item: it)
        } else if let it = item, it.kind == .placeOnSong {
            PlacementView(client: client, item: it)
        } else {
            questionBody
        }
    }

    var questionBody: some View {
        ScrollView {
            if let it = item {
                VStack(alignment: .leading, spacing: 16) {
                    Text(it.title).font(.title3.bold())
                    if let d = it.detail { Text(d).foregroundStyle(.secondary) }
                    media(it)
                    if it.kind == .fixText {
                        Text("What do you sing here?").font(.headline)
                        TextField("The words of this line", text: $note, axis: .vertical)
                            .textFieldStyle(.roundedBorder).lineLimit(1...4).dismissableKeyboard(text: $note)
                            .onAppear { if note.isEmpty { note = it.options?.first ?? "" } }
                    }
                    if it.kind == .watchProgress {
                        TextField("Something's wrong? Type it and StyleCut fixes it", text: $note, axis: .vertical)
                            .textFieldStyle(.roundedBorder).lineLimit(1...4).dismissableKeyboard(text: $note)
                    }
                    if it.kind == .likeThis {
                        TextField("What should change? Where things go or which words; nothing new is added", text: $note, axis: .vertical)
                            .textFieldStyle(.roundedBorder).lineLimit(1...4).dismissableKeyboard(text: $note)
                    }
                    if it.kind == .confirm || it.kind == .watchEdit {
                        TextField(it.kind == .watchEdit ? "What should change? (needed for Needs changes)" : "Note (optional)", text: $note, axis: .vertical)
                            .textFieldStyle(.roundedBorder).lineLimit(1...4).dismissableKeyboard(text: $note)
                    }
                    buttons(it)
                    if let e = error { Text(e).foregroundStyle(.red).font(.callout) }
                }.padding()
            } else if done {
                ContentUnavailableView("Answered", systemImage: "checkmark.circle.fill", description: Text("Sent to your Mac."))
            } else {
                ContentUnavailableView("Already answered", systemImage: "checkmark.circle", description: Text("This question is no longer open."))
            }
        }
        .scrollDismissesKeyboard(.interactively)
        .onAppear {
            if let it = item, it.kind == .compare || it.kind == .likeThis { for e in it.entries ?? [] { client.requestMedia(it, e.video) } }
            // "like this?": StyleCut's sketch first, the creator's master one tap away
            if let it = item, it.kind == .likeThis, let i = (it.entries ?? []).firstIndex(where: { $0.id == "yours" }) { showing = i }
        }
        .navigationTitle(item.map { $0.sequenceName ?? "Question" } ?? "Question")
        .navigationBarTitleDisplayMode(.inline)
    }

    @ViewBuilder func media(_ it: ReviewItem) -> some View {
        if it.kind == .compare || it.kind == .likeThis, let es = it.entries, !es.isEmpty {
            let e = es[min(showing, es.count - 1)]
            Picker("Show", selection: $showing) {
                ForEach(Array(es.enumerated()), id: \.offset) { i, x in Text(x.kind).tag(i) }
            }.pickerStyle(.segmented)
            if let u = client.media(it, e.video) {
                PreviewPlayer(url: u).id(u)
            } else {
                ProgressView("Loading from the Mac…").frame(maxWidth: .infinity, minHeight: 200)
            }
            Text(e.title).font(.headline)
            if let c = e.context { Text(c).font(.caption).foregroundStyle(.secondary) }
        } else if let v = client.media(it, it.video) {
            PreviewPlayer(url: v)
        } else if let u = client.media(it, it.image), let img = UIImage(contentsOfFile: u.path) {
            if it.kind == .tapSubject {
                TapPicture(image: img, tap: $tap)
                Text(tap == nil ? "Tap the performer in the picture." : "Tap again to move the point.").font(.callout)
            } else {
                Image(uiImage: img).resizable().scaledToFit().frame(maxHeight: 520).frame(maxWidth: .infinity)
            }
        } else if it.image != nil || it.video != nil {
            ProgressView("Loading from the Mac…").frame(maxWidth: .infinity, minHeight: 200)
        }
    }

    @ViewBuilder func buttons(_ it: ReviewItem) -> some View {
        VStack(spacing: 10) {
            switch it.kind {
            case .confirm:
                answerButton("Looks right", "approve", prominent: true)
                answerButton("Not right", "reject")
                answerButton("Skip for now", "skip", subtle: true)
            case .tapSubject:
                answerButton("Use this point", "point", prominent: true, enabled: tap != nil)
                answerButton("Skip this mask", "skip", subtle: true)
            case .choose:
                ForEach(it.options ?? [], id: \.self) { o in answerButton(o, "option:" + o, prominent: true) }
                answerButton("Skip", "skip", subtle: true)
            case .watchEdit:
                answerButton("Approve export", "approve", prominent: true)
                answerButton("Needs changes", "changes", enabled: !note.trimmingCharacters(in: .whitespaces).isEmpty)
            case .reviewDecisions, .footageReview, .placeOnSong:
                EmptyView()
            case .fixText:
                let heard = it.options?.first ?? ""
                let typed = note.trimmingCharacters(in: .whitespacesAndNewlines)
                if typed == heard.trimmingCharacters(in: .whitespacesAndNewlines) {
                    answerButton("That's right", "approve", prominent: true)
                } else {
                    answerButton("Save my fix", "fix", prominent: true, enabled: !typed.isEmpty)
                }
                answerButton("Skip for now", "skip", subtle: true)
            case .watchProgress:
                if !note.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    answerButton("Fix this", "fix", prominent: true)
                } else {
                    answerButton("Looks good, keep going", "resume", prominent: true)
                }
            case .likeThis:
                let typed = !note.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                if typed {
                    answerButton("Fix this", "fix", prominent: true)
                } else {
                    answerButton("Looks right", "approve", prominent: true)
                }
                answerButton("Decide later", "skip", subtle: true)
            case .compare:
                // an entry with id "master" is the creator's own edit, shown for comparison only (nothing to pick)
                ForEach(Array((it.entries ?? []).enumerated()).filter { $0.element.id != "master" }, id: \.offset) { i, e in
                    answerButton("Use \(e.kind)", "option:" + e.id, prominent: i == showing)
                }
                answerButton("Decide later", "skip", subtle: true)
            }
        }.disabled(sending)
    }

    @ViewBuilder func answerButton(_ title: String, _ choice: String, prominent: Bool = false, subtle: Bool = false, enabled: Bool = true) -> some View {
        let b = Button { send(choice) } label: { Text(title).frame(maxWidth: .infinity).padding(.vertical, 4) }
            .disabled(!enabled)
        if prominent { b.buttonStyle(.borderedProminent) } else if subtle { b.buttonStyle(.borderless) } else { b.buttonStyle(.bordered) }
    }

    func send(_ choice: String) {
        sending = true; error = nil
        let a = ReviewAnswer(itemId: itemId, choice: choice, point: choice == "point" ? tap.map { UIPoint(x: $0.x, y: $0.y) } : nil,
                             note: note.isEmpty ? nil : note, answeredAt: ISO8601DateFormatter().string(from: Date()))
        Task {
            let ack = await client.answer(a)
            sending = false
            if ack.ok { done = true; dismiss() } else { error = ack.reason ?? "The Mac did not take the answer." }
        }
    }
}

/// A finished-edit preview at its own shape, no taller than ~45% of the screen so the answer buttons stay on screen.
struct PreviewPlayer: View {
    let url: URL
    @State private var player: AVPlayer?
    @State private var aspect: CGFloat = 9 / 16
    var body: some View {
        FullScreenCapablePlayer(player: player)
            .aspectRatio(aspect, contentMode: .fit)
            .frame(maxWidth: .infinity, maxHeight: UIScreen.main.bounds.height * 0.45)
            .task(id: url) {
                let asset = AVURLAsset(url: url)
                if let t = try? await asset.loadTracks(withMediaType: .video).first,
                   let (size, tf) = try? await t.load(.naturalSize, .preferredTransform) {
                    let r = size.applying(tf)
                    if abs(r.height) > 0 { aspect = abs(r.width) / abs(r.height) }
                }
                player = AVPlayer(url: url)
            }
            .onDisappear { player?.pause() }
    }
}

enum Keyboard {
    static func hide() { UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil) }

    /// App-wide: a tap anywhere that isn't a text box closes the keyboard. The tap still reaches whatever was under it
    /// (buttons, the video player's full-screen button), because the recognizer never cancels or delays touches.
    static func installTapToDismiss() {
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes {
            for window in scene.windows where !(window.gestureRecognizers ?? []).contains(where: { $0.name == TapOutside.name }) {
                let tap = UITapGestureRecognizer(target: TapOutside.shared, action: #selector(TapOutside.tapped))
                tap.name = TapOutside.name
                tap.cancelsTouchesInView = false
                tap.delaysTouchesBegan = false
                tap.delaysTouchesEnded = false
                tap.delegate = TapOutside.shared
                window.addGestureRecognizer(tap)
            }
        }
    }

    private final class TapOutside: NSObject, UIGestureRecognizerDelegate {
        static let shared = TapOutside()
        static let name = "stylecut.tapOutsideKeyboard"
        @objc func tapped(_ g: UITapGestureRecognizer) { g.view?.endEditing(true) }
        func gestureRecognizer(_ g: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }
        func gestureRecognizer(_ g: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            var v = touch.view          // taps on (or inside) a text box keep the keyboard
            while let view = v {
                if view is UITextField || view is UITextView || view is UISearchBar { return false }
                v = view.superview
            }
            return true
        }
    }
}

extension View {
    /// A note box you can always get out of: Return closes the keyboard (no new lines), and a Done button sits above it.
    func dismissableKeyboard(text: Binding<String>) -> some View {
        self.submitLabel(.done)
            .onChange(of: text.wrappedValue) { _, v in
                if v.contains("\n") { text.wrappedValue = v.replacingOccurrences(of: "\n", with: " ").trimmingCharacters(in: .whitespaces); Keyboard.hide() }
            }
            .toolbar { ToolbarItemGroup(placement: .keyboard) { Spacer(); Button("Done") { Keyboard.hide() }.bold() } }
    }
}

enum OrientationLock { static var fullScreenVideo = false; static var live = false }

/// Apple's standard player inline, with its full-screen button; full screen may rotate to landscape.
struct FullScreenCapablePlayer: UIViewControllerRepresentable {
    let player: AVPlayer?
    func makeUIViewController(context: Context) -> AVPlayerViewController {
        let vc = AVPlayerViewController()
        vc.delegate = context.coordinator
        vc.allowsPictureInPicturePlayback = false
        vc.player = player
        return vc
    }
    func updateUIViewController(_ vc: AVPlayerViewController, context: Context) {
        if vc.player !== player { vc.player = player }
    }
    func makeCoordinator() -> Coordinator { Coordinator() }
    final class Coordinator: NSObject, AVPlayerViewControllerDelegate {
        func playerViewController(_ vc: AVPlayerViewController,
                                  willBeginFullScreenPresentationWithAnimationCoordinator c: UIViewControllerTransitionCoordinator) {
            OrientationLock.fullScreenVideo = true
        }
        func playerViewController(_ vc: AVPlayerViewController,
                                  willEndFullScreenPresentationWithAnimationCoordinator c: UIViewControllerTransitionCoordinator) {
            c.animate(alongsideTransition: nil) { _ in
                OrientationLock.fullScreenVideo = false
                vc.view.window?.windowScene?.requestGeometryUpdate(.iOS(interfaceOrientations: .portrait))
                UIViewController.attemptRotationToDeviceOrientation()
            }
        }
    }
}

/// The frame, fitted to the width; a tap marks a point (0…1 of the picture, top-left origin).
struct TapPicture: View {
    let image: UIImage
    @Binding var tap: CGPoint?
    var body: some View {
        let aspect = image.size.width / max(1, image.size.height)
        GeometryReader { g in
            ZStack(alignment: .topLeading) {
                Image(uiImage: image).resizable().frame(width: g.size.width, height: g.size.height)
                if let t = tap {
                    Circle().stroke(.yellow, lineWidth: 3).frame(width: 34, height: 34)
                        .overlay(Circle().fill(.yellow).frame(width: 6, height: 6))
                        .position(x: t.x * g.size.width, y: t.y * g.size.height)
                }
            }
            .contentShape(Rectangle())
            .gesture(SpatialTapGesture().onEnded { e in
                tap = CGPoint(x: min(1, max(0, e.location.x / g.size.width)), y: min(1, max(0, e.location.y / g.size.height)))
            })
        }
        .aspectRatio(aspect, contentMode: .fit)
        .frame(maxHeight: 520)
        .frame(maxWidth: .infinity)
    }
}

/// The real-iPhone walkthrough's current step, pinned at the top of every screen: it opens by itself when a new step
/// arrives (instructions + answers right there) and folds into a slim bar while you do the step.
struct WalkthroughGuide: View {
    @ObservedObject var client: TransferClient
    @EnvironmentObject var model: RemoteModel
    @State private var expanded = true
    @State private var shownId: String?
    @State private var note = ""
    @State private var rejecting = false
    @State private var sending = false
    @State private var error: String?

    var step: ReviewItem? {
        // the Bridge keeps each item's context on the Mac, so walkthrough steps are known by their id
        client.reviewItems.filter { ($0.itemId.hasPrefix("walkthrough-") || $0.itemId.hasPrefix("e2e-")) && ($0.state ?? "open") == "open" }
            .sorted { $0.createdAt < $1.createdAt }.first
    }

    var body: some View {
        if let s = step {
            VStack(alignment: .leading, spacing: 10) {
                Button { withAnimation(.snappy) { expanded.toggle() } } label: {
                    HStack(spacing: 8) {
                        Image(systemName: "list.bullet.clipboard").foregroundStyle(Theme.accent)
                        Text(s.title).font(.subheadline.weight(.semibold)).lineLimit(1)
                        Spacer()
                        Text(expanded ? "Hide" : "Show").font(.caption).foregroundStyle(.secondary)
                        Image(systemName: expanded ? "chevron.up" : "chevron.down").font(.caption).foregroundStyle(.secondary)
                    }
                }
                .buttonStyle(.plain)
                .accessibilityLabel(expanded ? "Hide step instructions" : "Show step instructions")
                if expanded {
                    detailText(s)
                    answers(s)
                    if let error { Text(error).font(.caption).foregroundStyle(Theme.rec) }
                }
            }
            .padding(12)
            .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.accent.opacity(0.5)))
            .padding(.horizontal, 10).padding(.bottom, 4)
            .onAppear { arrived(s) }
            .onChange(of: s.itemId) { _, _ in arrived(s) }
        }
    }

    private func detailText(_ s: ReviewItem) -> some View {
        Text(s.detail ?? "").font(.callout).fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func arrived(_ s: ReviewItem) {
        guard shownId != s.itemId else { return }
        shownId = s.itemId; expanded = true; note = ""; rejecting = false; error = nil
    }

    @ViewBuilder private func answers(_ s: ReviewItem) -> some View {
        if s.kind == .confirm {
            if rejecting {
                TextField("What was wrong?", text: $note, axis: .vertical).lineLimit(1...3).textFieldStyle(.roundedBorder)
                    .dismissableKeyboard(text: $note)
                HStack {
                    Button("Cancel") { rejecting = false; note = "" }.buttonStyle(.bordered)
                    Button("Send “Not right”") { send(s, "reject") }.buttonStyle(.borderedProminent).tint(Theme.rec)
                        .disabled(note.trimmingCharacters(in: .whitespaces).isEmpty)
                }.disabled(sending)
            } else {
                HStack {
                    Button("Looks right") { send(s, "approve") }.buttonStyle(.borderedProminent)
                    Button("Not right") { rejecting = true }.buttonStyle(.bordered)
                    Spacer()
                    Button("Skip") { send(s, "skip") }.buttonStyle(.borderless).font(.callout)
                }.disabled(sending)
            }
        } else {
            // pictures, videos and lists need the full question screen
            Button("Open this step") { model.openReviewItemId = s.itemId }.buttonStyle(.borderedProminent)
        }
    }

    private func send(_ s: ReviewItem, _ choice: String) {
        sending = true; error = nil
        let a = ReviewAnswer(itemId: s.itemId, choice: choice, note: note.isEmpty ? nil : note,
                             answeredAt: ISO8601DateFormatter().string(from: Date()))
        Task {
            let ack = await client.answer(a)
            sending = false
            if ack.ok { note = ""; rejecting = false; client.reviewItems.removeAll { $0.itemId == s.itemId } } else { error = ack.reason ?? "The Mac did not take the answer." }
        }
    }
}


/// Inside a production: a finished edit waiting for approval shows at the top of every tab (live Full Test,
/// 2026-12-12: the approval was only under Productions › Questions from Premiere, so it was easy to miss).
struct ApprovalBanner: View {
    @ObservedObject var client: TransferClient
    @EnvironmentObject var model: RemoteModel
    var body: some View {
        // only this production's edits (questions asked before they carried a production name show everywhere)
        let here = model.current?.manifest.production.name
        let waiting = ReviewGroups(client.reviewItems).approvals.filter { $0.productionName == nil || $0.productionName == here }
        if let first = waiting.first {
            Button { model.openReviewItemId = first.itemId } label: {
                HStack(spacing: 10) {
                    Image(systemName: "play.rectangle.fill").foregroundStyle(Theme.accent)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(waiting.count == 1 ? "An edit is ready to approve" : "\(waiting.count) edits are ready to approve")
                            .font(.subheadline.weight(.semibold))
                        Text(first.sequenceName ?? first.title).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    }
                    Spacer()
                    Text("Watch").font(.subheadline.weight(.semibold)).foregroundStyle(Theme.accent)
                }
                .padding(12)
                .background(Theme.surface2, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            }
            .buttonStyle(.plain)
            .padding(.horizontal).padding(.vertical, 6)
            .accessibilityHint("Opens the edit so you can approve it or say what should change")
        }
    }
}
