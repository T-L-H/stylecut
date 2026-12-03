import SwiftUI
import StyleCutKit

/// Settings and status for the optional UI assist (docs/PLAN.md phase 16).
struct UIAssistView: View {
    @ObservedObject var runner: UIAssistRunner
    @ObservedObject var capture: SessionCapture
    var body: some View {
        Form {
            Section {
                Toggle("Enable UI assist (Object Mask, speed)", isOn: $runner.enabled)
                Text("StyleCut clicks in Premiere only for steps its API cannot do. Keep hands off while it runs; press Esc to stop. "
                     + "Every step is a normal, undoable Premiere edit and is verified by the panel.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("Permissions") {
                HStack {
                    Text(runner.accessibilityGranted ? "Accessibility: granted" : "Accessibility: not granted")
                    if !runner.accessibilityGranted { Button("Grant…") { runner.requestAccessibility() } }
                }
                HStack {
                    Text(runner.screenRecordingGranted ? "Screen Recording: granted" : "Screen Recording: not granted")
                    if !runner.screenRecordingGranted { Button("Grant…") { _ = CGRequestScreenCaptureAccess() } }
                }
                Text("Screen Recording is requested the first time the assist reads the screen. Screenshots stay on this Mac.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("Premiere setup") {
                TextField("Object Mask tool shortcut (e.g. shift+o)", text: $runner.objectMaskShortcut)
                HStack {
                    Button(runner.calibrating ? "Calibrating…" : "Calibrate Program Monitor") { runner.beginCalibration() }
                        .disabled(runner.calibrating)
                    if let r = runner.monitorView { Text("\(Int(r.width))×\(Int(r.height)) at \(Int(r.x)),\(Int(r.y))").font(.caption) }
                }
                Text("Set the Program Monitor zoom to Fit. Recalibrate if you move or resize the panel.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Section("Status") { Text(runner.status).font(.caption.monospaced()) }
            Section("Learning Session capture") {
                Text("Records Premiere's windows and your clicks/keys (only while Premiere is in front) during a Learning Session.")
                    .font(.caption).foregroundStyle(.secondary)
                Text("\(capture.state) — \(capture.detail) · \(capture.eventCount) inputs").font(.caption.monospaced())
            }
        }.formStyle(.grouped)   // grouped forms scroll on macOS; the default style cropped the lower sections
    }
}
