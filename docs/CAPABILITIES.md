# Capability & Feasibility Report

Status legend (spec §9.4): **1** fully supported · **2** partially supported · **3** detectable but not
reproducible · **4** not exposed through UXP · **5** requires an integration · **6** requires manual annotation.
"Verified" means read from an authoritative source listed below; **"Live"** means it must still be
confirmed in a running Premiere (checklist: [VALIDATION.md](VALIDATION.md)).

**Sources**
- `@adobe/premierepro@27.0.0` TypeScript declarations (npm) — the authoritative list of classes/methods.
- Adobe UXP docs (developer.adobe.com/premiere-pro/uxp, sources in github.com/AdobeDocs/uxp-premiere-pro):
  manifest v5 permissions, `require('fs')`, `fetch`, `WebSocket`.
- AdobeDocs/uxp-premiere-pro-samples (`premiere-api` sample: transactions, events, effects, sequence editor).

---

## 1. Premiere Pro UXP (target: Premiere Pro 2026)

| Capability | API (verified names) | Status | Notes |
|---|---|---|---|
| Panel plugin, manifest v5 | `manifest.json` `host.app = "premierepro"` | 1 | Samples state min 25.1; StyleCut sets 25.6 — **Live**: confirm on your build |
| Active project / sequences | `Project.getActiveProject()`, `getActiveSequence()`, `getSequences()`, `getSequence(Guid)` | 1 | |
| Undoable edits | `project.lockedAccess(cb)` + `project.executeTransaction(compound => compound.addAction(a), label)` | 1 | All StyleCut writes go through this |
| Import media | `project.importFiles(paths, suppressUI, targetBin, asNumberedStills)` | 1 | |
| Bins | `FolderItem.createBinAction(name, makeUnique)`, `getItems()`, `createMoveItemAction` | 1 | |
| Media path / relink | `ClipProjectItem.getMediaFilePath()`, `isOffline()`, `canChangeMediaPath()`, `changeMediaFilePath()` | 1 | |
| Project item identity | `ProjectItem.getId()` | 2 | Stable within a project — **Live**: confirm it survives save/reopen |
| Persistent StyleCut tags | `Properties.getProperties(project|sequence)` → `createSetValueAction(name, value, PERSISTENT)` | 1 | Used to mark reference / generated sequences |
| Project-item metadata | `Metadata.getProjectMetadata / createSetProjectMetadataAction / getXMPMetadata` | 2 | Not used yet (string format undocumented in types); StyleCut keeps its own `PremiereItems.json` map |
| Create sequence | `createSequence`, `createSequenceWithPresetPath`, `createSequenceFromMedia`, `Sequence.createCloneAction()` | 1 | Generator clones the reference (same settings/tracks), then empties the clone |
| Sequence settings / aspect ratio | `getSettings()` → `SequenceSettings.setVideoFrameRect(RectF)` → `createSetSettingsAction` | 1 | **Live**: confirm frame change applies to a clone |
| Frame size / timebase | `getFrameSize()`, `getTimebase()` | 1 | |
| Tracks | `getVideoTrackCount/getVideoTrack`, `getAudioTrack…`, `track.getTrackItems(TrackItemType, includeEmpty)` | 1 | |
| Clip timing | `getStartTime/getEndTime/getInPoint/getOutPoint`, `createSetStart/End/In/OutPointAction`, `createMoveAction` | 1 | |
| Clip speed | `getSpeed()`, `isSpeedReversed()` | **3** | No setter → speed changes are reported for manual work |
| Disable / name | `createSetDisabledAction`, `createSetNameAction` | 1 | |
| Adjustment layers | `isAdjustmentLayer()` | 2 | Detectable; reused via the same project item |
| Place clips | `SequenceEditor.getEditor(seq).createOverwriteItemAction(projectItem, time, vIdx, aIdx)`, `createInsertProjectItemAction`, `createCloneTrackItemAction`, `createRemoveItemsAction` | 1 | **Live**: whether a negative audio index skips linked audio (StyleCut currently routes camera audio to one muted extra track) |
| Source range for placement | `ClipProjectItem.createSetInOutPointsAction` then overwrite, then `createClearInOutPointsAction` | 2 | **Live**: confirm overwrite honours item in/out |
| Effect stack read | `getComponentChain()` → `getComponentCount/getComponentAtIndex` → `Component.getMatchName/getDisplayName/getParamCount/getParam` | 1 | |
| Param values | `ComponentParam.getStartValue()`, `getValueAtTime(t)`, `isTimeVarying()` | 2 | Values of complex params (paths, masks, plugin blobs) may be unreadable → recorded as `readable:false` |
| Keyframes | `getKeyframeListAsTickTimes`, `getKeyframePtr`, `Keyframe.value/position`, `getTemporalInterpolationMode`, `createAddKeyframeAction`, `createRemoveKeyframe(Range)Action`, `createSetInterpolationAtKeyframeAction`, `createSetTimeVaryingAction` | 1 | **Live**: whether keyframe times are sequence- or media-relative (generator handles both) |
| Add effects | `VideoFilterFactory.createComponent(matchName)`, `getMatchNames()`; `AudioFilterFactory.createComponentByDisplayName(name, item)` | 1 (video) / 2 (audio) | Audio effects only by display name |
| Add/remove/reorder effects | `createAppendComponentAction`, `createInsertComponentAction`, `createRemoveComponentAction` | 1 | |
| Third-party effects | Same component APIs | 2 | Present + match name readable; private parameters may be unreadable |
| Transitions: add/remove | `TransitionFactory.createVideoTransition(matchName)`, `VideoClipTrackItem.createAddVideoTransitionAction(t, AddTransitionOptions)`, `createRemoveVideoTransitionAction` | 1 (video) | No audio-transition API |
| Transitions: read | `track.getTrackItems(TrackItemType.TRANSITION, …)` → `getMatchName/getStartTime/getEndTime` | 2 | Settings (alignment, custom params) not readable — **Live**: confirm match names come back |
| Text layers (Essential Graphics / MOGRT) | `ComponentParam.getStartValue()` → `MogrtText.getText()/setText()/isUniformStyling()`, set via `createSetValueAction(param.createKeyframe(mogrtText))` | 2 | `setText` collapses mixed styling to one run (StyleCut warns). **Live**: confirm Essential Graphics text exposes a MogrtText param |
| Song transcription (lyrics timing) | `Transcript.transcribeClipProjectItem(clip, {language})`, `hasTranscript`, `exportToJSON` | 2 | On-device speech-to-text; singing is less accurate than speech. **Live**: export JSON schema (parser is tolerant) |
| Markers | `Markers.getMarkers(seq)` → `getMarkers()`, `createAddMarkerAction`, `Marker.getName/getStart/getDuration/getComments/getColorIndex` | 1 | |
| Player position / selection | `getPlayerPosition()`, `getSelection()` → `getTrackItems()` | 1 | Used for bookmarks |
| Scene edit detection | `SequenceUtils.performSceneEditDetectionOnSelection` | 1 | Not used yet |
| **Object Mask** | `ObjectMaskUtils.hasObjectMask(projectOrSequence) → boolean` | **3** | Presence only. See §2 |
| Filesystem | `require('fs')` (`readFile/writeFile/open/write/close/rename/mkdir{recursive}/readdir/lstat`), schemes `file:`, `plugin-data:` | 1 | Needs `"localFileSystem": "fullAccess"` (user consents at install) |
| Network to local backend | `fetch` / `WebSocket` with manifest `network.domains` | 3 (macOS) | **Confirmed live (Premiere 27, macOS):** `http://127.0.0.1` is blocked; Adobe's network guide states Premiere disallows `http://` on macOS. The panel uses the backend file queue on macOS (0.1 s polling). HTTPS to localhost would need a locally trusted certificate (not set up) |
| Launch the Python backend from the panel | `launchProcess` permission (schemes/extensions only) | 4 | Cannot start arbitrary processes → the Mac Bridge launches the backend |

### Events (complete list in 27.0)

| Group | Constants | Use in StyleCut |
|---|---|---|
| `ProjectEvent` | OPENED, CLOSED, DIRTY, ACTIVATED, PROJECT_ITEM_SELECTION_CHANGED | DIRTY → "something changed" trigger |
| `SequenceEvent` | ACTIVATED, CLOSED, SELECTION_CHANGED | selection context for history |
| `VideoTrackEvent` / `AudioTrackEvent` | TRACK_CHANGED, INFO_CHANGED, LOCK_CHANGED | TRACK_CHANGED fires for clip/effect/param changes on a track (per Adobe sample docs) → debounced snapshot |
| `OperationCompleteEvent` | CLIP_EXTEND_REACHED, EFFECT_DROP_COMPLETE, EFFECT_DRAG_OVER, EXPORT_MEDIA_COMPLETE, GENERATIVE_EXTEND_COMPLETE, IMPORT_MEDIA_COMPLETE | effect drops and imports logged as observed events |
| `SnapEvent` | KEYFRAME, RAZOR_PLAYHEAD, RAZOR_MARKER, TRACKITEM, GUIDES, PLAYHEAD_TRACKITEM | not used |
| Undo / redo | — | **4: not exposed** |
| Per-parameter change, effect added/removed (as typed events) | — | **4**: inferred by snapshot diffing |
| Active tool / panel focus | — | **4** (only `WorkspaceEvent.CHANGED` in samples, guarded) |

Event payloads are untyped objects (`name`, `id`, `state`, …); StyleCut logs only plain fields and
always takes a snapshot to find out what actually changed.

---

## 2. Object Mask feasibility (spec §9.4)

| Question | Answer | Status |
|---|---|---|
| Does a project/sequence contain an Object Mask? | `ObjectMaskUtils.hasObjectMask(seq)` | **3** |
| Which clip has it, mask identity | not exposed | **4** → 6 (bookmark the clip) |
| Mask parameters, shape, position, feather, expansion | not exposed as a typed API. May surface as params of an effect component; snapshots record every param and mark unreadable ones | **4** (2 if the live probe shows readable params) |
| Tracking data, refinement, brush strokes, creation history | not exposed | **4** |
| Selection results | not exposed | **4** |
| Visual context | optional macOS screen capture (Bridge, ScreenCaptureKit) | **5**, supplementary only |
| Traditional/effect masks (pen masks on Opacity or effects) | may appear as component params; values like paths may be unreadable | **2 → Live** |

**What StyleCut does:** records presence changes as presence-only events ("Object Mask added/removed in
sequence"), lists Object Masks as *unsupported* in the Blueprint and every affected technique, and tells
the user plainly that masks must be recreated by hand in generated sequences. It never claims to have
captured or reproduced a mask.

---

## 3. Learning Session event-capture feasibility (spec §9)

| Goal | Mechanism | Fidelity |
|---|---|---|
| Effects applied / removed | snapshot diff (component chain per clip) + TRACK_CHANGED / EFFECT_DROP_COMPLETE triggers | Inferred, high confidence on state; the cause (delete vs undo) is unknown |
| Parameter changes | snapshot diff of readable params/keyframes | Inferred; intermediate values between two snapshots are not seen |
| Timeline edits (add/remove/move/trim/track change) | snapshot diff with StyleCut's own clip matching | Inferred; identity matching is heuristic when the same media is used repeatedly |
| Experiments vs final decisions | grouping per clip by idle gap; status computed against the final state | Inferred, labelled with confidence |
| Undo/redo | not exposed | Never claimed; reversals are reported as "removed" or "values restored" |
| Tools used (razor, pen, Object Mask brush…) | not exposed | Not captured (visual capture optional) |
| Third-party extension activity | not exposed | Only effects they leave in the timeline are seen |
| Bookmarks | panel button → note + snapshot + player position + selection | Direct user annotation |

Snapshot cadence: session start, every N s (default 30) **only if the state changed**, 1.5 s after the last
observed event, bookmarks, pause, stop. Snapshots are full readable state of the reference sequence only.

---

## 4. iOS camera, audio and AirPods feasibility (spec §5) — to prototype on device first

| Requirement | Approach | Risk |
|---|---|---|
| Play song through AirPods while recording with the iPhone mic | `AVAudioSession` category `.playAndRecord`, options `.allowBluetoothA2DP` (NOT the HFP option, which would move the mic to the AirPods at low quality), `AVCaptureSession.automaticallyConfiguresApplicationAudioSession = false` | **High** — must be verified on hardware that output stays on A2DP while input is the built-in mic |
| Know when the music was audible | `AVAudioEngine` + `AVAudioPlayerNode.play(at: AVAudioTime(hostTime:))` → exact scheduled host time; add `AVAudioSession.outputLatency` + optional measured calibration | Medium — reported Bluetooth latency is approximate; calibration routine + signal sync cover it |
| Know when video frame 0 was captured | `AVCaptureVideoDataOutput` + `AVAssetWriter`; first written sample's PTS converted to host time via `CMSyncConvertTime(pts, from: session.synchronizationClock, to: CMClockGetHostTimeClock())` | Low |
| Detect route changes / interruptions / AirPods disconnect | `AVAudioSession.routeChangeNotification`, `interruptionNotification`, `mediaServicesWereResetNotification` → logged in `SyncMetadata.interruptions` | Low |
| Capture physical AirPods output | **Not possible** and not attempted; the original digital file is the music reference | — |
| Save to Camera Roll | `PHPhotoLibrary.shared().performChanges { PHAssetCreationRequest… }` with add-only permission | Low |
| Protected streaming audio | Not supported; only local files imported by the user | — |

## 5. Local transfer (spec §6) — see [PROTOCOL.md](PROTOCOL.md)

Bonjour + Network framework with TLS 1.3 PSK derived from a pairing code; chunked, resumable,
SHA-256 verified. iOS suspends sockets in the background, so transfers resume when the app is active
(queue persisted on disk); a `BGProcessingTask` may continue them opportunistically.

## 6. macOS screen capture (spec §9.8)

**Built (phase 19, 2026-12-02):** `apple/Bridge/Capture/SessionCapture.swift`, started/paused/resumed/stopped by the
panel's Learning Session through `<root>/.backend/capture/inbox` (status in `.backend/capture/status.json`). Writes to
`<session>/capture/`: `screen-NNN.mov` (ScreenCaptureKit `SCStream` + `SCRecordingOutput`, Premiere 27's windows
only, matched by process, never the Beta; points resolution, 10 fps, H.264, ~2.6 MB/min) and `input.jsonl` (clicks,
drags, scrolls, keys, modifiers, with wall-clock time and the time into the segment's video; for clicks the
Accessibility element under the pointer and the focused window). Logged only while Premiere is frontmost (plus the
click that brings it forward); never while the Bridge itself is acting; keys typed into secure fields are masked.
Live: menu clicks are named (`AXMenuBarItem "Window"`); Premiere's panels are not exposed to Accessibility
(`AXUnknown "TopLevelWindow"`), so which panel/button was clicked must be read from the video frame around the click.
