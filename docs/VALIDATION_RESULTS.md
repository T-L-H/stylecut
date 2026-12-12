# Live Validation Results

> **Resolved (2026-12-02, ~05:00):** the macOS pop-up after rebuilding StyleCut Bridge was allowed by the user; the
> Object Mask live test continued (see "Object Masks through the Bridge").

> **Resolved (09:18):** the Keychain prompt was answered by hand; the rebuilt Bridge started the backend with the
> tempo fix. Section D followed.

## Progress and Takes in plain words; calibration takes kept apart and measured (2026-12-03)

Walkthrough step 8: “I have no idea what I’m looking at or what it means.” Progress was a grid of “—”, numbers and
coloured cells; Takes was a list of raw states (“recorded”, “verified”) with hidden swipe actions.
- Progress is now “4 of 6 recorded”, one line on what that means, then a checklist per camera setup (the order
  you shoot in): ✓ Song 1, “1 take · your pick chosen · on the Mac”, or ○ Song 2 with a Record button that jumps
  to the Record tab on that song and setup.
- Takes starts with one line on what it is for; each take says “Kept / Your pick / Set aside / Check this one” and
  “On the Mac / Waiting to send”. Tapping a take opens it: watch it, “Make this my pick for <setup>”, “Set aside
  (don't use)”, “Also use in other songs…”, with one sentence on what a pick is.
- Found while doing this: a calibration take was filed as a take of the current song (status needs_review), so the
  song counted as recorded and showed as “needs review”. Calibration takes (notes contain “calibration”) are now
  left out of song progress on the phone (Kit cellStatus) and the Mac (Production.takes_for), and listed apart
  under “Headphone delay checks”. Test: test_calibration_take_is_not_a_song_take.
- Also found: nothing ever ran the measurement. The Bridge now queues calibrate_from_take (backend file queue)
  when a calibration take is verified; the result goes to Metadata/Calibration.json per output route.
Checked Progress, the Record jump, Takes and a take's screen in the simulator.

## Calibration take explained on the phone (2026-12-03)

Walkthrough step 7 came back “Not right: This was so confusing, it just had clicks”. The menu item started clicks
straight away with nothing on screen, and the take never stopped by itself, so nothing was kept or sent.
Now “…” → “Measure headphone delay…” first shows what it is for and three steps (headphones in, a click every
second for 20 s, clap on each click) with one Start button. While it records, a large “Clap on each click” panel
shows a circle that flashes with each click and the seconds left; it stops by itself after the last click. The
review screen says what to listen for, and after Keep a note says it was sent. The Mac side (calibration.py) is
unchanged. Checked the intro screen in the simulator (no camera there); the clap panel needs the real iPhone.

## Part to record: picked like Instagram (2026-12-03)

The old start/end sliders were replaced. “Part to record…” now shows the song's waveform under a fixed box:
drag the song left or right to choose where the part starts, tap 15s / 30s / 45s / 1 min / Whole for its length,
or drag the tabs on the box's edges: the left tab moves the start (the end stays), the right tab moves the end.
The box sits in the middle so the song shows on both sides, and the part in the box loops while you choose. The time
above reads e.g. “0:21 – 0:51, 30 seconds of 1:32”. Done saves the start and end the recorder already uses.

Checked in the simulator: the waveform loads at once, dragging moved the part to 0:21–0:51 and played from there,
15s shortened it to 0:21–0:36. Not yet tried on the real iPhone. After the user's first try: added the left tab (it only had a right one); checked
in the simulator that dragging it moved the part to 0:05–0:30 with the end held.

## Bridge ignored every click: UI Assist's always-on Esc watcher (2026-12-03, fixed)

- Symptom: the Bridge window ignored all clicks, even its close button, while every other app worked. Restarting it
  did not help, and neither did opening it from Finder.
- Measured: a click logger inside the Bridge showed no mouse events at all, and the app never saw itself become
  inactive. Its main thread was idle. A one-button test app built the same way counted clicks, both the user's and
  synthetic ones.
- Bisected by starting the Bridge with one part off at a time and posting a click: only UI Assist mattered, and
  within it only the global Esc key monitor installed at launch. With it on, macOS delivered no input to the
  Bridge's window.
- Fix: the Esc watcher is on only while the Bridge is acting in Premiere (`UIAssistRunner.handle`). Esc still stops
  UI Assist during those steps. Checked: with every part on, a click reaches the Bridge.
- Session capture adds a global input monitor while a learning session records. Watch for the same symptom there.
- Earlier the same day, the lunch-time "can't click" was partly the computer-use overlay; this was the remaining cause.

## Takes hold only your footage; the song is placed from the phone's clock (2026-12-03)

- You saw takes in Photos playing the song: each take had a second audio track with the app's own song playback.
  New takes hold only the camera and the iPhone mic. That is what goes to Photos and to the Mac.
- Sync data travels with each take (in the production's metadata, not inside the video): the song starts exactly
  at a scheduled time on the iPhone's clock, and the phone records that time, the first video frame's time, the
  part of the song it started from and the headphone delay iPhone reports. The Mac places the song from these
  (`scheduledPlayback`), just as precisely as the song track did. Manual offsets still win; interruptions are
  flagged. Older takes with a song track still sync from it.
- If the song plays through the iPhone speaker instead of AirPods, the mic still hears it in the room; use AirPods
  for clean footage audio.
- Tests: backend 76 (new: placing from the scheduled song start), panel 15, Kit 22. Installed on the iPhone; not
  yet recorded with it.

## Walkthrough steps pinned on the phone (2026-12-03)

- The current walkthrough step shows as a card at the top of every StyleCut Remote screen (Productions, a production's
  Record/Progress/Takes/Mac tabs), with Looks right / Not right (note) / Skip right on it. Hide folds it to one line;
  a new step unfolds it again. It sits above the navigation bar, so the back button stays reachable.
- The Bridge now resends a question when its wording changes (not only when a new one appears), so a reworded step
  reaches the phone without restarting anything.
- Checked in the simulator: card on Productions and on Sim Shoot's Record tab, Hide/Show, note box and Cancel. No
  answer was sent from the simulator. Not yet on the real iPhone (needs plugging in to install).

## Bridge window fits (2026-12-03)

Pair iPhone: the code was drawn at full size and the page did not scroll, so the top and bottom (Connected, Revoke)
were cut off; it now scales with the window inside a scroll view. UI Assist and Backend used the default macOS form
style, which does not scroll; now grouped (scrolls). Backend page: it never refreshed (nested ObservableObject), so it
said "Stopped" and showed an old "Address already in use" while the backend ran; it has its own view now, clears old
output on Start and explains a port clash. Checked on screen after relaunch (the pairing code only at 10 % scale).
The Bridge now runs the backend again (the hand-started one was stopped).

## Phone: sending without waiting, and after locking (2026-12-03, before the real-iPhone test)

Found while preparing the walkthrough: with the phone already connected, nothing was sent until the next connection
or "Send to Mac now" (a new take, a new production, a reference photo all waited). Now every saved change starts a
send (one pass at a time; changes during a pass get one more pass). When the phone locks the app asks iOS for its
extra time (about 30 s), so a take keeps sending and a question can still raise a notification; on reopening it sends
what is left (the Mac keeps the chunks it has). Notifications on a phone locked for longer, or with the app closed,
need Apple push (APNs key not set up); walkthrough steps 5, 9 and 10 now say so and test what works today.
Checked: simulator, a new production reached the Mac within a second with no reconnect; Remote builds for a real
iPhone (unsigned). Not checkable in the simulator: the time after locking (walkthrough steps 5 and 9–10).

## Preview export, live in Premiere Pro 27.0 (2026-12-03, ~08:15–08:35)

UDT console was still connected (StyleCut, Premiere v27.0.0 Debug, project = the test copy). Sequence used:
"Nest Live Test · Nested Sequence 05" (2160x3840, 13 s; a test sequence, not a reference).

| What | Result |
|---|---|
| Export API (`EncoderManager.getManager`, `exportSequence`, `ExportType.IMMEDIATELY`, `isAMEInstalled` true) | as the code assumes |
| Old "preview" preset (`Proxy/02_H.264 MP4`) | **bug:** fixed 1280x720, so the vertical edit was squeezed sideways. Previews now export with Match Source (the edit's own shape) and the backend's new `shrink_preview` job makes the phone copy (long side 1280): live result 720x1280, 13 s, 0.55 MB, picture correct |
| "Finished" detection | **bug:** Premiere pauses for up to ~4 s while writing (12 MB, then nothing, then more), and no `EVENT_RENDER_*` event fired on either the static or the manager listener. The old rule (two equal sizes 1 s apart) handed over an unfinished movie ("moov atom not found"). Now finished = the backend can read it (`media_ready`, ffprobe), or, without a backend, no growth for 10 s; `shrink_preview` also waits for a readable file. Live: 13 s of 4K took ~33–45 s to export |
| Backend | the backend server had been running since 2026-12-01, so jobs added since (mode_previews, decision_previews hints, editor_profile…) were unknown to it live; restarted 08:31 with the current code |

Mistake during this run (no harm): one click used coordinates from a half-size screenshot, brought Premiere to the
front, and a console line was typed into Premiere as shortcuts. History showed no new step (still 64 undos ending in
"Add Keyframes"); playback ran to the end of the open sequence and the active tool changed. Since then all console
input goes to the UDT window itself (accessibility), never by screen position.

## 8 songs × 4 camera setups (2026-12-03)

`premiere/test/scale.test.js` (fake Premiere + real backend): master once, 7 songs made in Adaptive and planned in Strict.
Checked: only each song's own takes, every cut on that song's beats, the "not my style" blur never comes back,
Song Seven's missing Top setup reported (never filled from another song), the master unchanged, ≤ 25 transactions per
song, profile sees the verdicts. **It found and fixed three real bugs:**
- Adaptive placed clips from a section the target song does not have (Song Three: a bridge instead of a second verse)
  by beat count, on top of the chorus; they are now left out with a plain reason ("this song has no second verse").
- A clip trimmed to zero length was still placed, and Premiere refused it (generation stopped); now dropped and reported.
- The style profile missed a production kept outside `<root>/Productions`; the open production is now always included.

## Strict or Adaptive on the phone (2026-12-03)

| What | Where it ran | Result |
|---|---|---|
| Rough cut from a plan (top visible clip, gaps black, song audio, unreadable files drawn black) | `tests/test_draft.py` with real ffmpeg | works |
| `mode_previews`: one song planned both ways, same window (just before the first chorus), no plan saved | `test_generation.py` | works |
| Panel "Compare modes on my phone" → `compare` item → answer sets the mode; master and sequences untouched | `test/panel.test.js` (fake Premiere) | works |
| Phone: Adaptive / Strict switch, clip plays, "Use Strict" → `{"choice":"option:strict"}` on the Mac | simulator + rebuilt Bridge (stand-in clips; test item removed) | works |
| On real footage | — | **not yet run** |

## Your style across productions; "not my style" left out (2026-12-03)

| What | Where it ran | Result |
|---|---|---|
| Profile from ✓/✕ verdicts only, confidence + "why", per production until "Use everywhere", Forget, history versions, phone notes kept as notes | `tests/test_preferences.py` (3) | works |
| Hints in another production (panel row + phone entry); a hint never approves | unit + browser preview; Kit test keeps `hint` through the Bridge | works (the Bridge was rebuilt and restarted 2026-12-03 07:47, so it passes `hint` now) |
| Plan leaves out rejected look/text/mask/transition, keeps and flags rejected cuts/camera setups | `test_generation.py` | works; **not yet run live** |
| Transition decisions now carry their time and section (they had none before, so they had no preview clip) | unit | fixed |

## "What I learned" on the phone, with clip previews (2026-12-03)

| What | Where it ran | Result |
|---|---|---|
| Backend `decision_previews`: one clip per decision moment from the master (and the same moment in a generated song), 640 px high, H.264 + AAC | real ffmpeg on a test video (`test_reasoning.py`) | works |
| Panel → item → phone answer → `approve_decision` per verdict → item closed, open decisions re-asked | `test/panel.test.js` with fake Premiere | works |
| Phone: list grouped by kind, tap → clip plays, "Your master" / "Song 2" switch, My style / Not my style, jumps to the next open decision, "Send N answers to the Mac" | iPhone 16 Pro simulator + live Bridge | works; the answer file `{"verdicts":{"sim-c1":true,"sim-s1":false}}` arrived on the Mac (test item removed afterwards) |
| Master/song preview export from Premiere (`exporter` "preview" preset) | live, Premiere 27.0 | works after two fixes (shape kept, finished = readable); see "Preview export, live" |

## Simple home, tutorials and "Studio dark" style (2026-12-03)

| What | Where it ran | Result |
|---|---|---|
| Panel home: four steps (footage → teach → make the other songs → approve on the phone), one main button each; all 15 tools under "Advanced tools" | browser preview `premiere/dev/preview.html` (stubbed Premiere) + `test/guide.test.js` | looks and behaves as designed; **not yet loaded in Premiere 27.0** |
| Panel Tutorial button + first-run walkthrough (7 pages) | browser preview | works |
| "Make N songs" = plan + generate every other song in one press; warnings listed under "Check these" | unit (guide) only | **not yet run live** (uses the same plan/generate code as the tested buttons) |
| Phone: first-launch tutorial (6 pages, "?" button on Productions), welcome card when there are no productions, "Songs & setups" first when a production is empty | iPhone 16 Pro simulator | works |
| Phone Record screen: setup card over the camera, progress, big record button, song/setup pickers, "…" for next-missing and calibration | simulator (no camera) | layout checked; recording needs a real iPhone |

Style tokens: `premiere/styles.css` (:root) and `apple/Remote/Theme.swift`. Keep the two tutorials
(`premiere/src/tutorial.js`, `apple/Remote/TutorialView.swift`) telling the same story.

## Summary of this session (computer use, Premiere Pro 27.0)

**Passed:** B (earlier) · reference edit "Song A Master" built (1080x1920 30p, 39 s) · Reference set · .lrc import for
both songs · Analyze All · Sync All Takes (all −2.002 s, high, signal and metadata agree) · C snapshot reading
(times, chain, params, keyframes, marker, Object Mask presence).

**Failed or limited (live API facts):** overwrite ignored in/out set in the same transaction · UXP `<select>` reads
`undefined` · keyframe ticks are media-relative · transitions unreadable (`getTrackItems(TRANSITION)` throws or
returns empty fields) · Type-tool Source Text unreadable (null) · Object Mask presence only, not tied to a clip ·
27.0 has no mask buttons under Opacity · librosa tempo quantised (117.45 for 120) · demo sections: boundaries right,
intro missed, chorus/verse swapped (equal loudness in synthetic audio) · Bridge hung at 130 % CPU after backend Stop.

**Changed (all pushed to main):** `generator.placeRange()` (in/out in own transaction + verify/correct) ·
`render()` keeps form values, `fieldValue()` for selects, props coerced to strings · `keyframeTime()` media-relative ·
snapshot reports unreadable Source Text and transitions · tempo refined from the beat grid (now 120.00 / 140.00) ·
one label correction no longer marks every section "yours" · Bridge pipe EOF loop fixed · dev helper
`premiere/dev/build_reference.js`. Backend tests 38/38, panel test pass after every change.

**D (later in the session):** PASS after three panel fixes (see D below).

**E (later):** PASS. **F (later):** PASS on the 4th run, after five generator fixes (see F).
**H:** partial. Text is readable from Essential Graphics templates, but writing new words did not apply on 27.0
(StyleCut now verifies and flags it); Type-tool text is unreadable. **G:** the parts that don't need the Bridge are
checked; the live Bridge run needs you (permissions, shortcut, calibration).

**Generation reliability (evening):** solved. See "Generation reliability" below. A phased generator runs a
261-placement stress edit in 3.1 s with nothing failed and exact lip-sync.

**Example project (evening):** analyzed read-only. One take, three levels of nests with Object Masks,
Type-tool words, Premiere Composer effects (all built from Adobe's own effects, all readable), sound effects. See
"Example project short2_1".

**Not done yet:** G live run through the Bridge; the real-iPhone pass; F's 16:9 and Undo checks; H's generation with a
template title (blocked by the write problem) and "Fill extra sections"; relink (B); 3-minute snapshot timing;
move/trim events (D).

**Ready for you (handover):**
1. **Bridge + backend:** the backend currently runs from a Claude shell (the Bridge window sat on another Space).
   Stop it (`pkill -f "stylecut-backend serve"`), rebuild and reopen the Bridge
   (`cd apple && xcodebuild -project StyleCut.xcodeproj -scheme StyleCutBridge -configuration Debug -derivedDataPath build
   CODE_SIGN_IDENTITY=- build`, then open `apple/build/Build/Products/Debug/StyleCutBridge.app`), answer the Keychain
   prompt, and Start the backend in the Backend tab.
2. **G:** Premiere › Keyboard Shortcuts → give "Object Mask Tool" a shortcut; Bridge › UI Assist → grant Accessibility
   and Screen Recording when macOS asks, enter the shortcut, calibrate the Program Monitor at Fit. Then Claude runs §G.
3. **Real-iPhone pass (agreed 2026-12-01):** signing is set up (team 469VLNP4K9 in `apple/project.yml`, Remote only;
   one Apple Development certificate on this Mac). Connect the phone (Developer Mode on) and record takes by hand
   (phone in hand, AirPods in: risk R1). Claude builds/installs from the command line, drives StyleCut Remote through
   **iPhone Mirroring** (setup, matrix, pairing, transfers) and runs B–H in Premiere on the real takes. Recording and
   AirPods playback can't be done through mirroring.

Machine: MacBook Pro (Apple Silicon), macOS, Xcode 16.2. Premiere Pro **2027 (27.0.0)**, UXP 9.4.0, UXP Developer Tools 2.4.0.

## A. Panel loads and permissions — PASS (with one finding)

- Panel loads from `main.js` at plugin root; `require("./src/…")` resolves. (2026-12-01)
- Capability probe: every probed API present (Project, SequenceEditor, VideoFilterFactory, TransitionFactory,
  Markers, Metadata, Properties, ObjectMaskUtils, EventManager incl. global listeners, AddTransitionOptions).
  Event groups match the 27.0 declarations.
- **Finding:** `fetch("http://127.0.0.1:47820")` is blocked. Adobe's UXP network guide: Premiere disallows
  `http://` on macOS. → The panel uses the backend file queue on macOS (0.1 s polling). Works.
- Premiere Pro 2025 (25.3.0) is too old for the panel; Premiere Pro (Beta) 26.2.0 also loaded it.

## B. Import — PASS

- Demo production (`tools/make_demo_production.py`): Open → matrix correct (2 songs × 2 angles, preferred takes, 1 shared).
- Import Production: **Imported 7, already present 0, missing 0, errors 0**. `Metadata/PremiereItems.json` maps all
  7 asset ids to Premiere project item ids.
- Re-import: **0 new, 7 already present** (panel-diagnostics `lastImport.skipped` = all 7 ids). No duplicates.
- Bin structure — PASS, read from Premiere's auto-save written after the import (08:24 local):
  `StyleCut → Demo → {Reference Sequences, Generated Sequences, Songs, Shared}`;
  `Songs → Demo Song A / Demo Song B → {Audio, Wide, Close}`, one clip in each (`Demo_Song_X.wav`,
  `Demo_Song_X_Wide_T1.mov`, `Demo_Song_X_Close_T1.mov`); `Shared → intro → City_Intro.mov`.
- Relink: not yet tested.

## Reference edit "Song A Master" (2026-12-01, local session with computer use)

Built with `premiere/dev/build_reference.js` from the UXP console (dev-only helper), text layer by hand:
`createSequenceFromMedia` with City Intro → 1080x1920, 30p, placed in `Reference Sequences`. V1: City Intro 0–2 s,
then Wide/Close alternating every 4 s from 2 s to 38.5 s (take ends at 38.5 s), source = sequence time (song time + 2 s
pre-roll). A1: Demo_Song_A.wav 2–39 s. A2: camera audio of the takes. Gaussian Blur (match name
**`AE.ADBE Gaussian Blur 2`**, Blurriness 25) on Close 6–10 s. V2: Type-tool graphic "WE RUN THROUGH THE CITY LIGHTS"
starting at 6 s (default duration). Sequence 00:00:39:00.

**Finding (fixed, open question 2):** `createOverwriteItemAction` created in the *same* transaction as
`ClipProjectItem.createSetInOutPointsAction` ignores the new in/out: every clip was placed from source 0 at full
length (the last take ran to 1:16:15; all track-item in points read 0). Setting the in/out in its **own transaction
first** works: every placement then verified (in point = requested source time, end = start + duration). This was
also the generator's pattern, so generated sequences would have had broken lip-sync.
→ `generator.placeRange()` sets in/out in a separate transaction, overwrites, verifies the placed item, and corrects
in point / end on the track item if needed (method reported; "unverified" becomes a plan warning).

**Finding (fixed):** Reference → "Use Active Sequence as Reference" failed with `Illegal Parameter type`.
`task()` re-renders before running, which replaced the form, and in UXP a `<select>` without a `selected` option
reports `value === undefined`, `selectedIndex === -1`, so `Properties.createSetValueAction("stylecut.songId", undefined)`
threw. → `render()` now carries form values across renders and marks the first option selected; selects are read via
`fieldValue()`; property values are coerced to strings. After the fix: "Current: Song A Master for Demo Song A".

## Panel steps before C–H

- Reference: "Use Active Sequence as Reference" → `Current: Song A Master for Demo Song A`
  (after the `<select>` fix above). Sequence property `stylecut.role = reference` reads back.
- Lyrics: "Import .lrc…" for both songs (macOS Open dialog) → "4 lyric lines imported" each, all `high`.
- Analyze All Songs: see E. Sync All Takes: see E.

## C. Snapshot reading — PASS with findings

Snapshots taken from the UDT console with `takeSnapshot([activeSequence])`, written to
`<root>/.backend/snapshot-*.json`. Keyframes, transition, marker and masks were tested on **"C Test"**, a clone of
the reference (`createCloneAction`), so "Song A Master" stayed untouched.

- **Clip start/end/in/out:** correct for all 13 video items and 11 audio items (e.g. Close 6–10 s, in 6 out 10;
  song 2–39 s, in 0 out 37). The Type-tool graphic reads start 6, end 11 (default 5 s), **in 3600 / out 3605**: graphics
  media starts at 01:00:00:00.
- **Component chain** (order as returned): video `AE.ADBE Opacity` ("Opacity": Opacity, Blend Mode ×2), then
  `AE.ADBE Motion` ("Motion": Position, Scale, Scale Width, uniform flag, Rotation, Anchor Point, Anti-flicker,
  Crop L/T/R/B). Gaussian Blur is **`AE.ADBE Gaussian Blur 2`** (display "Gaussian Blur (Legacy)"; Blurriness 25,
  Blur Dimensions 0, a bool). Audio clips: `Internal Volume Mono`. Graphic: `AE.ADBE Graphic Group` ("Vector Motion")
  + `AE.ADBE Text` ("Text").
- **Param values:** numbers, bools and points read; Position/Anchor are **normalised** ([0.5, 0.5]); no
  `readable:false` except below. No colour param in this edit.
- **Keyframes:** Scale keyframes added by hand on the graphic (sequence 7 s = 100 %, 9 s = 150 %) read back as ticks
  **3601 s and 3603 s → media-relative** (in point 3600 + offset). Interpolation 0. Open question 1 answered.
  → `generator.keyframeTime()` now always maps media time to media time (the old "inside the clip's sequence range
  means sequence time" guess would misfire for every take here, because in point = start).
- **Transitions:** `getTrackItems(TRANSITION)` is unreliable: called directly from the console it threw
  `Cannot convert undefined or null to object` with a transition on V1; inside a snapshot it returned one item
  whose match name, name, start and end are all unreadable. Track items have no transition getter
  (`createAdd/RemoveVideoTransitionAction` only). Open question 5: **no**. → the snapshot now lists such tracks
  under `completeness.unreadable` ("recreate by hand") instead of silently returning nothing.
- **Marker** (M at 6 s): reads `startTicks` = 6 s, duration 0, empty name/comment, colour 0.
- **Object Mask:** `hasObjectMask(sequence)` and `hasObjectMask(project)` were `false`, then `true` after adding an
  Object Mask with the toolbar Object Mask tool on C Test. The clip's component chain and params did **not** change,
  so the mask cannot be attributed to a clip from the API. In 27.0 masks live in a new "Unassigned Masks" group in
  Effect Controls (Tracker row, Sharpness, Feather, Opacity, Expansion, Inverted, Blend Mode "Add"); Opacity no longer
  shows mask buttons. First use shows a one-time "Object Mask Data Storage" notice (masks stored in a folder next to
  the project file).
- **Pen mask on Opacity:** not possible as described: 27.0 has no mask buttons under Opacity; other mask tools are
  on the Object Mask tool's long-press menu. Not tested further.
- **Text layer:** Source Text is **not readable** (see H).
- **Speed:** 43 ms for the 13-clip reference (≈3 ms/clip → ≈0.2 s estimated for 60 clips); 39 ms for C Test, but
  **645 ms once the sequence contained an Object Mask and a transition**. A real 3-minute edit was not timed.

## D. Learning Session — PASS after fixes

The recorder watches the reference sequence, and "Song A Master" must not be edited, so for D the reference was
pointed at **C Test** (the clone) and switched back to "Song A Master" afterwards (Current: Song A Master for Demo
Song A). Session `02317263-…` (14 snapshots, 18 events, 1 bookmark).

- **Finding (fixed):** the Learning tab hung the panel: `render()` → `renderIndicator()` → `render()` … stack overflow
  (196 errors), so Start never ran. → `onSessionChange()` re-renders; `renderIndicator()` only toggles the indicator.
- **Start:** red "● Learning" indicator and "● Recording"; `session.json` + `snapshots/00001-session_start.json`.
- **Finding (fixed): no events or bookmarks were ever written.** `events.jsonl` stayed 0 bytes. UXP has **no
  `TextEncoder`**, and `fs.write` needs an **`ArrayBuffer`** and a **numeric position ≥ −1** (`null` is rejected; −1
  appends). → `storage.utf8()` + `fs.write(fd, buf, 0, n, -1)`. The test `fs` shim now enforces these rules (the old
  code makes the panel test hang), and listener write errors are logged instead of swallowed.
- **Events per action** (each also triggers an event snapshot ~1.5 s later):
  | Action | Events |
  |---|---|
  | add effect (drag from Effects panel) | `VideoTrackEvent.TRACK_CHANGED`, `VideoTrackEvent.INFO_CHANGED`, `ProjectEvent.DIRTY`, `OperationCompleteEvent.EFFECT_DROP_COMPLETE` |
  | change param (Effect Controls) | `TRACK_CHANGED`, `INFO_CHANGED`, `DIRTY` |
  | remove effect | `TRACK_CHANGED`, `INFO_CHANGED`, `DIRTY` |
  | Undo / Redo | `TRACK_CHANGED`, `INFO_CHANGED`, `DIRTY`, the same as an edit; the snapshot diff shows the reverted value |
  | move clip, trim | not tested |
- **Pause:** an edit while paused (Amount 40→45) wrote no event and no snapshot. **Resume** works; the paused edit
  then appears in the first diff after resume (14:31:48), so nothing is lost but its time is the resume time.
- **Bookmark:** `bookmarks.jsonl` has the note, category `technique`, playhead, snapshot id and clip locators
  (V1 + A2 Wide take at 10 s). Minor: the note text stays in the field after "Bookmarked".
- **Close/reopen mid-session:** reloading the plugin in UDT → toast "Recovered an interrupted Learning Session",
  status `interrupted`; Resume continued the same session.
- **Stop → History** matches the spec scenario: Directional Blur `effect_added` + Amount 35→60 → **not in final**;
  `effect_removed` Directional Blur; Gaussian Blur `effect_added` → **kept**; Amount 20→40→20→40 not in final,
  40→45 kept. Experiments: **abandoned** (Directional Blur), **partially_retained** (Gaussian Blur). Warnings say the
  Object Mask exists but its clip is unknown.
- **Finding (fixed):** history also listed changes to effects' **unnamed internal params** (displayName `""`,
  values such as 107058 → 261302) on every edit. → the snapshot diff ignores params named `""` (not `" "`, which
  is Motion's uniform-scale checkbox). Re-analysis: 21 → 12 inferred changes, all real edits.
- New-style effect match names: Directional Blur `AE.Impact_Directional_Blur_FX`, Gaussian Blur
  `AE.Impact_Blur_FX` (Amount and Thickness move together with "Uniform Blur"); legacy Gaussian Blur is
  `AE.ADBE Gaussian Blur 2`.
- Editing never felt blocked; snapshots of C Test took well under a second.
- Note: "Song A Master" now has no Learning Session attached (switching the reference clears `sessionId`), so E's
  Techniques will come from the final snapshot only.
- Gap: `premiere/main.js` (all UI code) has no automated test; both UI bugs above would have been caught by one.

## E. Analysis — partial

- **Music → Analyze All** (backend before the tempo fix): Song A **117.454 BPM** (truth 120), Song B **143.555 BPM**
  (truth 140); candidates half/double listed. Beats and downbeats are accurate (Song A downbeats 2.02, 4.02, 6.01, …
  every ~2.0 s; downbeat confidence high).
  **Finding (fixed):** the reported tempo is librosa's bin-quantised global tempo. → `music.refine_tempo()` fits the
  beat grid: **120.002 / 140.003** on the same files (needs the backend restarted; see the note at the top).
- **Sections:** Song A 0–12.03 / 12.03–20.02 / 20.02–28.03 / 28.03–37 (truth: intro 0–4, verse 4–12, chorus 12–20,
  verse 20–28, chorus 28–36); Song B boundaries 13.75 / 20.6 / 27.45 (truth 13.71 / 20.57 / 27.43). Boundaries right;
  the 2-bar intro is below the 16-beat minimum section and merges into the first verse; labels chorus/verse are
  **swapped** in both songs, because the synthetic demo gives every section the same loudness and the heuristic picks the
  loudest repeated cluster as chorus. A limit of the test material, not changed. Real songs needed.
- **Correct a label:** Song A 0–12 s chorus → verse saved. **Finding (fixed):** every section then showed "yours".
  `apply_corrections` overwrote each section's `labelSource`; it now keeps the source the panel sends (test added).
- **Sync → Sync All Takes:** all four takes **−2.002 s**, `signal_analysis`, confidence high, "signal and metadata agree
  within 2 ms". Matches the 2.0 s pre-roll on the timeline.
- Blueprint / Style / Techniques: not yet run.

### E, continued (backend with the tempo fix)

- Re-analyze: Song A **120.0 BPM** (alt 60/240), Song B **140.0 BPM** (alt 70/280). The Song A label correction
  survived re-analysis (`manualCorrections` re-applied).
- Labels corrected by hand to the true structure for both songs: verse / chorus / verse / chorus.
- **Finding (fixed):** the panel could not scroll, so Song B's sections were unreachable even with the panel
  maximized. UXP panels don't scroll `<body>`; `#view` is now the scroll container (flex column, `overflow-y: auto`).
- **Analyze Reference** ("Song A Master", no session): Editing Blueprint v1, **23 clips, 0 transitions**. Roles: song
  audio (A1), 10 performance clips alternating Wide/Close (angles right), 10 camera-audio clips (A2, performance),
  City Intro = `shared`, graphic = `unmapped`. Unsupported list: `Text.Source Text` with the new reason. Slot timing
  checks out: Close 6–10 s ↔ song 4–8 s, `song_locked`, slip 0.0, `sourceInSec` 6.0. No Object Mask (correct for this
  sequence).
- **Style:** average shot 3.5 s, median 4.0 s, 16.9 cuts/min, 100 % on the beat, rapid cuts 0.091 (the 0.5 s tail),
  0 transitions, 0 speed changes, Wide 5 / Close 5, shot length by section unknown 2.0 s (intro) / verse 4.0 s /
  chorus 3.13 s.
- **Techniques:** "Gaussian Blur (Legacy)" fully reproducible (1 clip); "Vector Motion + Text" partial (Source Text
  not reproducible). Nothing from D's Directional Blur (that session belongs to C Test).
- Sync: see above (−2.002 s ×4).

## F. Generation — PASS (4th run) after five fixes

- Backup: saved, then copied to `~/Documents/Adobe/Premiere Pro/27.0/Test Project (backup before StyleCut generate
  2026-12-01).prproj`.
- Replicate → Review Plans (Demo Song B, same aspect): **23 clips**, mapping mapped 21 / shared 1 / manual 1 (graphic)
  / needsReview 1, confidence `manual_review`. Placements use **Song B's** Wide/Close takes and WAV, retimed to
  140 BPM (4 s shots → 3.43 s), source = song time + 2 s (lip-sync), Gaussian Blur carried to the matching Close
  slot, graphic moved to 5.4–9.67 s. Oddities to look at: one 6.9 s Close shot (12.23–19.13 s) spans Song B's longer
  first section; song audio ends at 37.10 s although Song B is 35.29 s long (37.29 s expected).
  The plan card shows the mapping summary as raw JSON (cosmetic).
- **Generate → failed:** "The script object is no longer valid." in `emptySequence`. The clone
  "Demo Song B - StyleCut" was created (at the project root, not in Generated Sequences) but not emptied.
  Cause: the `TrackItemSelection` given to `createEmptySelection`'s callback is valid only inside that
  (synchronous) callback; the generator kept it and used it afterwards. Verified live on the leftover clone: filling
  it and executing `createRemoveItemsAction` inside the callback removes the items.
  → `ppro.removeItems()` does this, used for emptying the clone and removing unused text layers; the fake now
  invalidates the selection after the callback (old code fails the test).
- **Re-runs (afternoon):** each run's half-built clone was deleted (`Project.deleteSequence`) before the next.
  - Run 2: 13 of 23 placed. **Finding (fixed):** the in-point correction created `createSetInPointAction` outside
    `lockedAccess` → "Requires locked access". Failed placements now record a stack location; the fake now requires
    locked access for every `create…Action`.
  - Run 2 snapshot: placed clips were **one frame early** (source 5.4 s → 5.367 s). `TickTime.createWithSeconds(5.4)`
    lands a hair under frame 162 and Premiere floors it. **Fixed:** `P.secs()` builds whole ticks; verification
    tolerance is half a frame of the sequence timebase (was ½ frame at 120 fps).
  - Run 2 also put each take's camera audio **twice**: on A2 (the plan's own audio slots, audible) and on an extra
    muted A4. **Fixed:** video placements send their audio to the plan's audio slot for the same take/time when there is
    one; audio slots are placed before video slots (an audio slot also lays its video on V1 and must not replace a
    video slot with rebuilt effects).
  - The Type-tool graphic failed ("no media for slot"): unreadable text made it an ordinary clip. **Fixed:** a clip
    with `AE.ADBE Text` / `AE.ADBE Graphic Group` but unreadable words is a text slot of kind `unreadable`; the plan
    keeps it from the clone, retimed, words unchanged, flagged low confidence (backend change; backend restarted).
  - Run 3: 22 of 23; the graphic ended at 3648.5 s and then failed with "Invalid parameter". **Finding (fixed):**
    **`createMoveAction` moves by an offset**, not to a time (6 + 3637.1 park + 5.4 place = 3648.5). Park and place
    now compute deltas; the fake moves relatively. Also, after an in-point correction the start had shifted by a frame
    (setting the in point trims the head), leaving one-frame gaps; the start is now moved back by the drift.
  - **Run 4: status `succeeded`, 23/23 placed.** Verified by snapshot against the plan: every clip's start/end/in
    within half a frame, **no gaps**, V1 intro + 10 Song B takes alternating Wide/Close, **Gaussian Blur
    (`AE.ADBE Gaussian Blur 2`) rebuilt on the Close 5.4–8.8 s clip** as in the reference, graphic on V2 at 5.4–9.67 s
    (words unchanged; warning "shorter than in the reference"), Demo_Song_B.wav on A1 at 2 s, camera audio only on A2
    (no extra track), lip-sync: source in = Song B time + 2 s pre-roll. Sequence 1080x1920; properties
    `stylecut.role=generated`, `planId`, `referenceSequenceId`.
- **Reference unchanged: PASS.** "Song A Master" snapshot after all runs equals the baseline taken right after
  building it, except the selection and the new `readable`/`unreadableReason` flags written by today's snapshot code.
- Clone + empty: no stray reference clips. Effects are normal, editable components.
- Not yet checked: aspect 16:9 from 9:16; Undo step by step; transitions (none in this reference; and unreadable on
  27.0, so they cannot be reproduced from a snapshot); negative audio index (not needed now: camera audio follows
  the plan's audio slots).
- Open: the generated sequence lands at the project root, not in `Generated Sequences` (Phase 18 #9).

## H. Lyric text — PARTIAL (two API limits found)

- **Type-tool text:** not readable (see C). Now kept as a text layer of kind `unreadable`, moved to its new time with
  its words unchanged, and flagged for review (works in F run 4).
- **Essential Graphics template (MOGRT)** ("Scene 08" from Graphics Templates, dragged onto C Test V3): component
  **`AE.ADBE Capsule`**. Each editable text is its own param, named after its current words; `getStartValue()` returns
  a `MogrtText` ("0:30", "\"Mountain Peak\"", "Ethan Storm", "03:22"). `getText()`, `isUniformStyling()` (true),
  `getFontName()` ("Inter-SemiBold"), `getFontSize()`, `isFontNameEditable()` and a local `setText()` work, so the
  snapshot shape `{"__text": …, "uniform": true}` is right for templates.
- **Writing text did not apply on 27.0.** `setText()` + `createSetValueAction(createKeyframe(mogrtText))` inside a
  locked transaction, exactly as Adobe's `uxp-premiere-pro-samples` (`keyframe.ts`, `setMogrtTextParamDetails`) does,
  returned `true`, but Properties › Templates still showed the old words, and reading that param afterwards threw
  "MogrtText is encoded in a format that is not supported by this version of the API". Same with and without the
  second `true` argument. Only one template was tried; others may behave differently.
  → Generator: picks the param whose words equal the reference's (templates have several), writes, then **verifies by
  reading back**; if the words didn't change it reports "type them in by hand" instead of claiming success. The snapshot
  survives the unreadable state (`__textUnreadable`). Blueprint treats `AE.ADBE Capsule` as a text layer.
- **Further attempts (afternoon):** a freshly constructed `new MogrtText()` + `setText` + `createKeyframe` +
  `createSetValueAction(kf, true)` (declared in `@adobe/premierepro@27.0.0`: "Construct a MogrtText with a single empty
  text run") also returned `true` and also left the template showing its old words. Premiere's own installed
  **Basic Title.mogrt**, inserted with `SequenceEditor.insertMogrtFromPath`, arrives as a native **"Graphic"** whose
  words are not exposed as `MogrtText` at all (like Type-tool text). So on 27.0: native titles and Type-tool text cannot
  be read or written through the API; After Effects–made templates (`AE.ADBE Capsule`) can be read but not written.
  **Planned solution:** do text replacement through the UI assist. The Bridge already has on-device text recognition:
  select the layer (panel), find the old words in Properties › Templates (or the Program Monitor text), click the field,
  select all, type the new words, Return, and **verify on screen** that the new words now show. Built after §G works
  live, since it needs the same Accessibility/Screen Recording permissions.
- **"Time from Premiere transcript"** (the panel's `songTranscriptJSON`): transcription ran and `exportToJSON`
  returned `{"language":"und-zz","segments":[],"speakers":[]}` for the demo song (synthetic tones, no vocals). Saved
  as `docs/samples/transcript-demo-song-a.json`; the parser handles it.
  **Finding (fixed):** with pasted lyrics, an empty transcript would have replaced the good `.lrc` timing with guesses.
  `set_lyrics` now refuses and keeps the existing lyrics (test added). A real sung track is needed for the shape with
  words and for confidence counts.
- Not tested: low-confidence counts, mixed-styling `setText` (Adobe's sample says it collapses to one run), and
  "Fill extra sections" with duplicated text layers (blocked by the write problem; no repeated sections to fill here).

## G. UI assist — PASS live (evening run), after Bridge fixes

**Live run (with the user):** Object Mask shortcut **Ctrl+R** assigned in Premiere; Bridge › UI Assist: Accessibility
and Screen Recording granted, shortcut `ctrl+r`, Program Monitor calibrated at Fit (159×283 pt at 466,136). Requests
were written to `<root>/.backend/uiassist/inbox` exactly as the panel writes them, against C Test:
- **Refusal:** a request whose target is the reference → `refused: "target is the reference sequence"`.
- **Object Mask:** `needs_user: "Object Mask created at the subject; start tracking with the ▶ …"`, click at
  (545.5, 263.4) = calibrated centre, 45 % height; Premiere showed **"Object Mask (01) - Smooth"** on the V1 clip at
  31 s, on the subject. Took four fixes (below).
- **Speed:** `done: "speed entered"`; API `getSpeed()` = **0.75** on the 30–34 s clip.
- **Esc** anywhere switched the assist off (`uiAssistEnabled` 1 → 0, status "Stopped (Esc)").
- Not done: the panel-driven round trip (`Run UI Assist` after Generate) — needs a reference whose mask is attributed
  to a clip (bookmark with category "masking" during a Learning Session).

**Bridge findings (all fixed, rebuilt, committed):**
1. Ad-hoc signing gave every build a new identity: the Keychain prompt came back on every launch and the
   Accessibility grant didn't apply. → Bridge is signed with the developer team (469VLNP4K9); after one "Always Allow"
   and one re-grant, rebuilds kept both (verified: no prompt, Accessibility still granted).
2. The pairing secret was read from the Keychain twice at launch (two prompts); the window then never became active
   (clicks ignored for the user too). → read once. After the fix the window activates normally.
3. Permission labels never refreshed. → re-checked on every poll; Screen Recording status + Grant button added;
   a missing Screen Recording permission is reported as such (was "Program Monitor not visible").
4. The click after Ctrl+R arrived as a **Ctrl-click** (Premiere opened its context menu). → synthetic events carry no
   modifier flags; shortcuts release their modifiers.
5. A click arriving together with the pointer move is ignored by the Object Mask tool. → approach + **1.5 s hover**
   before the click; mask then created.
6. Cmd-R with the Program Monitor focused toggles its **rulers**, not Speed/Duration. → the Bridge presses
   **Clip › Speed/Duration…** through the menu bar (Accessibility), with Shift-3 (focus Timelines) + Cmd-R as fallback;
   digit key codes added.

### Earlier checks without the Bridge

- **Object Mask tool shortcut:** Premiere › Keyboard Shortcuts › "Object Mask": **"Object Mask Tool" has no shortcut
  by default.** You assign it (StyleCut doesn't change Premiere settings); the Bridge message now says so.
- **What starts tracking:** clicking the subject with the Object Mask tool **creates "Object Mask (01) - Smooth" at
  once** under Effect Controls › Unassigned Masks. Tracking uses **icon-only** buttons on the "Tracker" row; there is
  **no "Track" text button**. The first mask in a project shows an "Object Mask Data Storage" notice with OK.
  **Finding (fixed):** the runner clicked any text containing "track", which on 27.0 is the "Tracker" label, and then
  reported "tracking started". It now dismisses the storage notice, never claims tracking, and returns `needs_user`
  ("start tracking with the ▶ on the Tracker row"). Compile-checked only; the running Bridge was not replaced
  (that would trigger the Keychain prompt).
- **Readable change after a mask:** none in the clip's components or params; only `hasObjectMask` flips (C). The panel
  already handles this honestly: the first mask verifies by the flip, later masks stay "unverified".
- **Learning:** `hasObjectMask` flips in the snapshot after the mask; warnings say the clip can't be identified (D).
- **Speed:** Cmd-R opens "Clip speed / duration" with Speed selected; typing 50 + Return applied it (tooltip "× 50%");
  `getSpeed()` returns **0.5**; the clip kept its 10–14 s slot. Matches the runner's `setSpeed()`.
- Needs you: Accessibility/Screen Recording permission, the shortcut, calibration at Fit, a test click on the
  performer, Esc to stop, refusal on the reference sequence.

## Reused items (new, 2026-12-01 afternoon)

User suggestion: before analysis, StyleCut asks which clips on the reference timeline are reused in every song (an
intro, an overlay, a logo). Built: Reference tab → "Reused in every song": select clips in the reference timeline →
**Mark Selected Clips as Reused** (or **Nothing is reused**); per clip choose **same position** (e.g. an intro at 0:00)
or **follow the music**. Analyze refuses to run until this is confirmed. Backend: marked clips get role `reused`,
mapping reuses the same project item in every song with high confidence (never "manual review"), the plan keeps the
reference time for "same position" and uses the normal beat/section anchoring for "follow the music"; marked text
layers keep their words. Test added (overlay following the chorus, stamp fixed over the intro). **Not yet tried live**
(the running backend predates it; restart it from the Bridge first).

## Generation reliability — SOLVED (2026-12-01 evening): phased generator, stress-tested at 261 placements

**Symptom.** After the first successful run, generations crawled for 10+ minutes or failed: Premiere answered "The
script object is no longer valid." even for freshly fetched objects, recovering after 15 s–2 min (once only after a
restart).

**What it actually was** (measured in the UDT console, Song A Master never edited):
- **Premiere returns the same wrapper object for an item on every lookup** (`pi === pi2`, `cast(pi) === cast(pi2)`),
  so "fetching fresh" never gives a new object. The earlier fresh-lookup changes could not help.
- **Refusals are Premiere being busy, per item, not dead objects.** The same held wrapper is refused and then accepted
  again (53 s later in one test). After placing 260 subclips, 10 of 26 clips refused an effect append while the other
  16 accepted it.
- **Many small transactions with pauses between them cause it; compound transactions don't.** 200 back-to-back in/out
  transactions with no pause: fine. The same with 20 ms pauses: refused after 10 cycles, then 53 s busy. The old
  generator issued ~100 transactions in 238 ms with awaits between them, and failed there.
- **Walking the bins between edits makes it worse.** in/out cycles with a bin walk per lookup failed after 2–19
  cycles; with the wrapper kept from one walk: 60/60.
- **Batched work is fast and clean.** 10 subclips in one transaction took 6 ms, 10 overwrites 7 ms (exact positions,
  durations and in points), 10 param writes 1 ms.
- **Filing many new project items keeps Premiere busy for minutes.** Moving 260 subclips into a bin made a following
  effect step wait about 2 minutes (under 1 s without the move), and the next generation's copy of the reference
  waited about 3.5 minutes.
- **Other 27.0 facts found on the way:**
  - Right after a big transaction, `getTrackItems` can return `null` entries.
  - A subclip that asks for audio from a clip without audio (City_Intro) "succeeds" but creates nothing.
  - `createSetEndAction` made in the same compound as the move is checked against the old (parked) start, and
    fails with "Invalid parameter."
  - Tagging a sequence right after a 279-clip edit was refused for over a minute.

**The generator now** (`premiere/src/generator.js`):
- **Phases, one transaction each:**
  1. cut source ranges as subclips
  2. place all clips
  3. check and correct
  4. add effects
  5. write effect settings
  6. set interpolation
  7. text layers: park, copy, move, set length, replace words
  8. transitions
  9. file the subclips

  The editor gets about 15 undo steps instead of hundreds.
- **Source ranges are cut as subclips** (soft boundaries: they stay extendable and their in points read in take time)
  instead of editing each take's own in/out. Subclips are filed into `StyleCut/Generated/<sequence>` at the very end.
- **Bins are walked a fixed number of times per run** (at the start, then to find the new subclips), never per clip.
- **`batchEdit`:**
  - A refused entry is set aside; the rest go through in the same transaction, and only the refused ones are
    retried with back-off (up to ~4 min).
  - If Premiere rejects the whole compound, the entries are redone one by one, so one bad setting doesn't cost the
    rest.
  - A phase that still fails is reported, and the run continues.
- **Panel:** shows each step under the progress bar, and "Premiere is busy; waiting (N s)…" while it waits.
- The sequence is tagged right after it is copied. Null entries in track item lists count as "busy" and are retried.
- **Tests:** the fake can now model every wrapper going stale after every transaction (strict mode, worst case), and
  the test asserts no wrapper is used after a transaction. Subclips, item moves and the 27.0 quirks above are in the
  fake. Tests also assert a fixed number of bin walks and at most 25 transactions per generation. The old generator
  fails the strict test; the new one passes.

**Live results (Premiere 27.0, Demo production):**

| Run | Placements | Time | Failed | Refusals | Notes |
|---|---|---|---|---|---|
| Demo Song B via the panel | 23 | ~7 s | 0 | 0 | 22 clips exact (start, end, in point), blur on the 5.4 s clip, text 5.40–9.67 s, 22 subclips filed |
| Stress (cut every 8 frames, Wide/Close + camera audio, blur on every 5th) | 261 | **3.1 s** | 0 | 2 (1 s) | V1 130, A2 129, no gaps, lip-sync offset 0 on every clip, 26/26 blurs, 260 subclips filed |
| Stress, earlier code (filing first) | 261 | 125 s | 0 | 15 | effects waited ~2 min for busy clips |

The "Stress C" sequence is left in Test Project to look at (260 subclips in `StyleCut/Generated/Stress C`).

**Still open:**
- **Regenerating with the same sequence name** keeps the earlier run's subclips in the same bin. Cleanup on regenerate
  is a follow-up.
- **Running several songs in a row:** the next song's copy may wait while Premiere files the previous song's
  subclips. That is handled by the waits, but it is slow; filing once at the end of a batch would avoid it.

## Example project "short2_1" (the user's real style) — read-only snapshot, 2026-12-01 evening

Opened a **copy** in Premiere 27.0. Premiere converted it to `short2_1 (StyleCut 27.0 copy)_1.prproj`; the original is
untouched. Snapshot via `premiere/dev/snapshot_dump.js`: 4 sequences in 255 ms, 0 read errors.

**What the edit is:**
- **Footage:** ONE continuous take (IMG_4955.MOV, 2160x3840, 59.94 fps), not a multi-cut. The style lives in the
  layers on top of it. Song: RockWitU.m4a on A4. The sequence is 13 s.
- **Nests, three levels deep:**
  - IMG_4955 → Nested Sequence 06 → (Nest 05 on V1, Nest 03 on V5); Nest 05 → (Nest 03 on V1, IMG_4955.MOV on V2
    and V4); Nest 03 → IMG_4955.MOV.
  - The take appears three times with Lumetri Color.
  - **Object Masks exist in Nest 05 and 06.** This is the subject-cutout layering (person on top, words behind).
  - Keyframed Motion Scale on the nest clips (the zoom punches).
- **Words (V2):** 18 Type-tool graphics (Text + Vector Motion). 11 transitions on that track are unreadable (known
  27.0 limit). Rhythm: four quick words of ~0.23 s (14 frames), then one held word of 1.5–2.6 s, repeating about
  every 3.5 s.
- **"Mister Horse" effects:** these are **Premiere Composer** presets: adjustment-layer Graphics, plus a
  `.aegraphic` template "Map - Digital 1 v2". They are built only from Adobe's own effects:
  - Transform, Mirror, Lens Distortion, Alpha Adjust, Color Emboss (Legacy), Tint and Shape
  - Transform, Mirror and Lens Distortion are keyframed

  Every one of their settings is readable. **No third-party plugin effects**, so StyleCut can recreate all of these
  by match name. Timing: hits on V5/V7 at 1.83, 5.37 and 8.94 s (the same ~3.5 s phrase), plus intro/outro pieces.
- **Sound effects (Premiere Composer audio):** Soft Glitchy Hiss ×2 on A2 and Swoosh ×4 on A3. The swooshes are at
  **speed 0.6**, which the API can't set (flagged).
- **Readability overall:** every effect setting is readable except the Type-tool Source Text (50 values). Keyframed:
  Transform 18, Mirror 16, Lens Distortion 8, Motion Scale 2, plus volume.

**What StyleCut needs for this style (new work):**
1. **Nested sequences:** copy the nest tree for each new song (copy each nest, then point the copies at each other
   and at the new song's take), not just the top sequence. Today a copied top sequence would still reference the
   original nests.
2. **Object Mask inside nests:** the cutout lives in Nest 05/06. The UI assist must open the copied nest and mask
   the person there.
3. **Word graphics:**
   - New lyric words for Type-tool text (not writable through the API: Bridge typing, or templates).
   - Fit each word to the reference size (scale/crop, measured on screen).
   - Recreate the 11 unreadable transitions by hand or with a default.
4. **Phrase-locked timing:** the word groups and Premiere Composer hits follow ~3.5 s phrases. The planner should
   anchor them to the new song's phrases (the existing beat/section anchoring, with the "reused, follow the music"
   role).
5. **Speed 0.6 on the swooshes:** not settable through the API. Report it, or keep the original clip if it is
   reused.
6. **59.94 fps, 4K vertical:** the generator's frame math already uses the sequence timebase. Confirm live.

### Nested-sequence support — built and run live on the example copy (2026-12-01 night)

**API facts (live, 27.0):**
- `ClipProjectItem.isSequence()` and `getSequence()` identify a nest clip.
- A copied sequence keeps its clips, effects and Object Masks, but **its nest clips still show the original nested
  sequences** (they must be relinked).
- A sequence item can be placed with `createOverwriteItemAction`, and in/out set on a (new) copied sequence item is
  honoured.
- An index past the last track creates **one** new track at index = current count.
- Audio effects created by display name can come back with a different match name (Internal Treble Mono vs
  Stereo).

**What StyleCut does now:**
- **Snapshot:** reads nested sequences (`includeNests`) and records `nestedSequenceId`.
- **Blueprint:** nest clips become role `nest`; nest contents become slots tagged with their sequence and timed in
  song time through the nest offsets.
- **Plan:** puts nest contents back in each nest's time and lists the nests to copy, deepest first.
- **Generator:**
  - Copies the reference and every nest, building children first.
  - Places each parent's nest clips from the copied child (range set on the copy, one batch per round). The unwanted
    picture or sound of a sound-only or picture-only use is removed.
  - Rebuilds nest clips' effects (zoom keyframes) like any clip.
  - Subclip names carry their sequence (two nests cutting the same take collided before).
  - A missing clip no longer stops a sequence's effects.
- **UI assist:** entries carry their sequence, and every reference sequence is refused.

**Live run on the example copy (same edit regenerated through the real backend):**
- 3 nests (Nest 03 used twice); 56/56 placed, 0 failed, **0.66 s**.
- Every clip in Nests 03, 05 and 06 and in the main sequence matches the original: start, end, in point, the
  sound-only 0.15 s use of Nest 03, graphics, sound effects and song.
- Only expected notes remain: speed 0.6 on the 4 swooshes (API), 11 unreadable word transitions (API), and take
  camera sound on the muted extra track.

**Open:** the copies have **no Object Mask**. The mask sat on the reference clip, which is replaced, and for a new song
it must be redone on the new take anyway. Premiere reports only *that* a nest has a mask, not on which clip, so the
UI assist has no clip to click. Next: let the user mark the masked clip(s) in the panel (like reused items), then the
Bridge masks them in the copied nest.

### Transitions and Object Masks from the saved project file (2026-12-01 night)

The API can't list transitions or say which clip has an Object Mask; the saved `.prproj` (gzip XML) holds both.
`backend/stylecut/prproj.py` reads it, read only.
- **Transitions:** each one's match name, start/end, cut (start + Alignment), and whether it has clips on both sides.
- **Object Masks:** an `AE.ADBE AEMask2` component whose second "Tracker" parameter (ParameterID 24) holds tracking
  data. Drawn shape masks (the Premiere Composer graphics have 8) leave it empty.
- **Ids:** a Sequence's ObjectUID equals the API's sequence id.

The panel passes `proj.path` to the analysis. Only the last saved state is read; the blueprint warns about this.

**On the example:**
- 11 transitions on the main sequence's V2 (Mettle VR Mobius Zoom ×7, VR Spherical Blur ×4).
- Object Masks on Nest 05 V1 (the Nest 03 clip) and V4 (the take), and on Nest 06 V5 (Nest 03). This corrects an
  earlier hand trace.

**Generator:** adds each transition at its cut, with the original length, `setTransitionAlignment` (fraction before
the cut) and `setForceSingleSided` where needed. The Mettle transitions are available to scripts.
`TransitionFactory.getVideoTransitionMatchNames()` lists 106 transitions.

**Live, regenerating the example on the copy, then saving the copy and reading it back:**
- **11/11 transitions** recreated with the right type at the exact cut, no duplicates; **7/11 identical** (cut,
  length, alignment).
- 4 cuts (0.701, 4.604, 7.44, 11.51 s) came back with alignment 0 (the whole transition after the cut), 2 of them
  slightly shorter (0.267 vs 0.3, 0.317 vs 0.334 s). The clips' in/out points are identical to the original, and
  adding the transitions one per transaction gave the same result. This looks like Premiere refusing the requested
  alignment for lack of frames on the outgoing side of those copied graphics. **Open:** check the copies' graphic
  media length, or keep the copy's own transitions when a layer doesn't move.
- **Fixed (2026-12-02, 05:35):** `transition_handles_probe.js` showed the generated clips at those cuts identical to
  the reference (same times and source in/out), and every incoming graphic starts at source 3599.975 s, the start of
  its media: no frames before the in point, so a transition added through the API cannot be centred and Premiere
  puts it after the cut. The reference's own transitions were made before that. The copy already has them, but the
  generator moved every kept text layer aside ("park text") and back, which drops them, then added them again. Now a
  text layer used once at the same time and length stays in place, and a transition whose clips all stayed is kept
  instead of added again (`transitionsKept` in the result). Live on the test copy: 56 placed, 0 added, 11 kept; the
  saved file shows the new sequence's 11 transitions **identical** to IMG_4955's (start, length, alignment).
- **Object Masks:** 3 UI-assist steps, each pointing at the right clip in the right copied nest.

### Speed through the Bridge (2026-12-01 night) — works mechanically; one bug open

- **Fixed — safety bug in the Bridge.** It detected the Speed/Duration dialog by the word "Speed" anywhere on screen,
  matched text in another app, and typed "60.00" + Return into that app (the Claude chat). Nothing in Premiere
  changed. The Bridge now:
  - brings Premiere to the front through Accessibility (`AXFrontmost`; `activate()` from the background Bridge was
    ignored);
  - finds Premiere's own "Clip speed / duration" window through Accessibility;
  - types only when Premiere is frontmost and that dialog is its focused window;
  - the Object Mask step also requires Premiere in front.

  Premiere's dialog field and buttons are not exposed to Accessibility, so the value is typed.
- **Fixed — wrong sequence in the Timeline.** The panel now opens the generated sequence (`proj.openSequence`)
  before each step and refuses to act if another sequence is in front.
- **Solved (2026-12-02 early):** the swoosh file is only **0.181 s** long, but the reference plays it at 60 % for
  0.434 s, so that clip runs past the end of its media. Asking a subclip for 0.26 s made Premiere compute the speed
  from the real 0.181 s (42 %).
  - The generator now cuts a slowed clip no longer than its media (`ClipProjectItem.getMedia().duration`).
  - The Bridge sets the speed; the panel stretches the clip to its planned end and verifies speed and length.
  - The first step after opening a sequence found Clip › Speed/Duration greyed out because keyboard focus wasn't in
    the Timeline. The Bridge now focuses it with Shift+3 (only while Premiere is in front) and retries; the panel
    re-selects once.
  - **Live: all 4 swooshes verified at 0.600, ending at 0.467 / 2.302 / 5.838 / 9.408 s, exactly as planned.**
- *(earlier)* **Live:** the 4 swooshes got "Change Clip Speed" and end exactly where planned, but they play at **42 %**
  (Premiere's own dialog) instead of 60 %. Typing 60 into the dialog shows 18 frames, so the subclip's source span is
  ~0.18 s instead of 0.26 s. **Open:** find why the audio-only subclip is cut short. The subclip's in/out read as
  −400000 s through `ClipProjectItem.getInPoint/OutPoint`, so check the subclip times for audio-only media, or cut
  speed clips with in/out instead of a subclip. The panel's API check correctly reports these 4 as unverified.
- **Esc stops the Bridge's UI Assist** (by design). Pressing Esc for any reason while it is on switches it off.

## Apps: StyleCut Bridge

- **Finding (fixed):** Bridge → Backend → **Stop** ended the backend, but the Bridge kept showing "Running", stopped
  answering accessibility and used **~130 % CPU**. The stdout pipe's `readabilityHandler` fired forever on EOF (empty
  `availableData`). → `BackendLauncher` clears the handler on EOF and on termination. Rebuilt (Debug, ad-hoc) —
  BUILD SUCCEEDED; relaunch triggered the Keychain prompt in the note above.

## Backend / apps on the Mac

- Backend: 37/37 pytest pass (needed `pytest<9`: pytest 9.2 crashes on Python 3.10.0).
- Panel test (`npm test`, Node 26): pass.
- StyleCut Bridge builds (Xcode 16.2) and runs ad-hoc signed; launches the backend.


### Object Masks through the Bridge (2026-12-02, 03:55–05:35) — mask creation works; wrong object on dark footage

Test copy only (`short2_1 (StyleCut 27.0 copy)_1`), three steps: copied Nested Sequence 05 V1 and V4, copied
Nested Sequence 06 V5.

- **Reference untouched:** the saved copy has exactly the same mask components in the original nests as the 03:31
  autosave from before any Object Mask run.
- **Where to click — fixed:** Vision's person rectangles found nobody in Nested Sequence 05 (dark, blue-lit, the
  performer half out of frame at the right edge; body-pose and face detection also found nothing). The Bridge now
  falls back to Vision's foreground subject mask (`VNGenerateForegroundInstanceMaskRequest`), which found him.
  Calibration is stored as JSON in `programMonitorRect` (now 168×298 at 493,114).
- **Mask creation — works once, not reliably:** one Bridge click on the Nested Sequence 06 copy created
  "Object Mask (01)" under Effect Controls › Unassigned Masks ("Create mask" in History), and the saved file shows it
  on **Nest Live Test · Nested Sequence 06** (the copy). But the mask appeared only ~10–20 s later, apparently after
  the next real mouse action. In full runs the panel moved on and saved first, so no mask was created; later runs that
  waited 20 s created none at all.
- **Changes:** the Bridge counts "Object Mask (NN)" labels on screen before the click and waits up to 20 s for a new
  one, moving the pointer below the monitor after 4 s; it reports `maskSeen` (new `UIAssistResult.maskSeen` in
  StyleCutKit). The panel marks the step verified only with `maskSeen` (the API's `hasObjectMask` is per sequence and
  a copied nest already reports the reference's). When no person is found or no mask appears, it retries at 50 / 25 /
  75 / 90 % of the clip (`setPlayerPosition` works: the playhead moved to 6.5 s). Bridge mouse down/up now carry a
  click count of 1 from a HID-state event source. That last build was not tested: the pop-up above blocked it.
- **Next:** after the pop-up, run one step (`require('./dev/fresh_uiassist.js').run('object_mask',{only:[2]})`),
  watch History for "Create mask". If the click still only previews, try a second click or a real double-click, or
  commit with Return.
- **Dev helpers:** `premiere/dev/fresh_uiassist.js` loads `src/uiassist.js` fresh from disk (UXP has no
  `require.cache`); `premiere/dev/transition_handles_probe.js` (read-only) compares clips around the 4 misaligned
  transition cuts in the reference IMG_4955 and the generated sequence. Not run yet.
**05:00–05:35 follow-up (after the pop-up was allowed):**

- **Root cause of "the click does nothing":** Premiere 27.0's Object Mask tool analyses the clip under a *hovering*
  pointer for several seconds (~5–12 s) before a click can create anything; clicks before that are ignored, and the
  red preview does not always show. Moving away cancels the analysis.
- **Fix (Bridge):** focus the Program panel by clicking its tab label, press the shortcut, hover on the subject with a
  1-pt jiggle every 0.7 s (up to 8 s, clicking early when the monitor turns red), click, then look for a new
  "Object Mask (NN)" label for 6 s; up to 3 rounds. The "Object Mask Data Storage" notice is dismissed with OK.
- **Results:** Nested Sequence 06 copy V5: mask created after 3 clicks at the 50 % frame; the saved copy shows it on
  **Nest Live Test · Nested Sequence 06**, and the original nests keep exactly their earlier mask components.
  Nested Sequence 05 copy V1: mask created after 3 clicks at the 90 % frame (`maskSeen: true`), **but on the lit
  couch, not the performer**: no person was detected and the foreground fallback picked the largest object. Undone
  with Cmd+Z (test copy). Nested Sequence 05 copy V4: no mask at any frame (very dark footage).
- **Change:** a mask made at a foreground object that is not a detected person is now reported as "foreground object
  (no person detected; check it is the performer)", and the panel marks that step **unverified** instead of
  verified. Only masks at a Vision-detected person count as verified. (Built; not re-run live.)
- **Still manual:** starting the tracker (icon-only ▶ on the Tracker row), and dark shots where Vision sees no person.

### Type-tool words: new words typed by the Bridge, fitted to the reference size (2026-12-02 evening) — works

Test copy only, generated sequence "Nest Live Test" (aaa59fdd), word graphics on V2.

**API facts (live 27.0):** a Type-tool word clip is named "Graphic" and its component "Text" (the words are not in
either); Effect Controls › Source Text shows only the font. The Text component has its own Transform (Position,
Scale 112.5, Horizontal Scale, Anchor Point at the text origin; the words are centre-aligned), which the API can set.

**Found by hand:**
- With the other tracks visible, every Program Monitor click landed on the full-frame Mister Horse adjustment layer
  above the words (it even has a hidden text layer). Hiding the other video tracks (`track.setMute(true)`, "Disable
  Track Output") makes the word the only thing that can be clicked, and the only thing drawn, on black.
- Type tool (T) + triple-click selects the whole word (Cmd+A did not: "OYESK"); typing replaces it in the same font
  and style. Clicking the "Effect Controls" tab label ends the edit ("Edit Parameter" in History); clicking the
  Program tab label does not (V then typed a "v").

**Built:**
- Generator: a Type-tool layer whose words the API cannot write becomes a UI-assist step `set_text` (new and
  original words, the layer's time and track) instead of a failure.
- Bridge `set_text`: measures the word's box (bright pixels in the Program Monitor), focuses the Program panel,
  T, triple-click on the word, types, clicks the Effect Controls label, V, reads the words back on screen (Vision).
  With `text` empty it only measures. Refuses multi-line or long text.
- Panel: hides the other video tracks (restored afterwards, also on errors), deselects, asks the Bridge to type,
  measures the new word (a box counts only when two measurements agree), sets the Text layer's Scale (and
  Horizontal Scale) so the word fills the reference box without overflowing it (`min(width ratio, height ratio)`),
  up to 3 rounds, and marks the step verified when the words were read back and the size is within ±4 %.
  Animated text scale is left to the user. `StyleCutKit.WordFit` holds the box and factor maths (tested).

**Live:**
- OK → YES (first version, one measurement): typed and read back, but the fit used a box measured before
  Premiere had drawn the new word, so YES came out 109 % × 69 % of OK's box. Led to the stable-measurement rule.
- **Break → HEY: verified.** Typed and read back on screen; text scale 112.5 → 144.4; HEY fills Break's height
  exactly (100 %) and 83 % of its width (Break ran to the frame edge, so its box is the frame's width).
- A mistake of mine: one console read-back was typed while Premiere was in front (the measurement had fronted it);
  its letters switched tools and Return started a preview render, which I cancelled. History showed no edits.

**Open:** run it from the panel's own "Run UI Assist" on a real new song; decide per style whether width or height
is the constant (today: whichever binds first); the OCR read-back may fail on very stylised fonts (then unverified).

### Learning Session capture: screen + input (2026-12-02 night) — works

Phase 19 step 1 (docs/PLAN.md). The Bridge records Premiere's windows and the editor's input while a Learning Session
runs; the panel's session starts/pauses/resumes/stops it.

- **Live (scratch folder, test copy open):** `screen-001.mov` H.264 1512×982 (points), 185 frames in 18.6 s
  (~10 fps), 830 KB; `input.jsonl` logged every click with time, position, video time and window (the test copy).
  Menu-bar clicks are named exactly; Premiere's panels are opaque to Accessibility (read them from the video later).
- **Fixed:** the screen video found no Premiere at first: Premiere 27 is "Adobe Premiere" (com.adobe.PremierePro.27);
  windows are now matched by process. The click that brings Premiere forward is now logged too.
- **Safety fix (UI assist too):** "find Premiere" matched any bundle id starting with `com.adobe.PremierePro`, which
  includes **Premiere Pro (Beta)** (`com.adobe.PremiereProBeta.26`, where the user's original short2_1 is open).
  It had picked 27.0 only because it was listed first. Now only `com.adobe.PremierePro.<n>` without "beta".
- No macOS permission prompt appeared (Screen Recording was already granted). macOS 15 may ask again monthly.
- **Next:** run a real Learning Session from the panel (after a plugin reload) and build step 2: line each snapshot
  diff up with the clicks/keys and video frames around it.

### Linking clicks to changes (phase 19 step 2, 2026-12-02 night) — works live (after 3 fixes)

- Backend `stylecut/capture.py` (run by `analyze_session` when a session has `capture/`): turns the Bridge's input
  log into named actions — menu paths ("Clip › Speed/Duration..."), Premiere tools and default shortcuts (T = Type
  tool, Cmd+Z = Undo …), typed text, clicks/drags with the panel and nearby text, navigation (play, J/K/L) kept apart —
  and links each snapshot change to the actions that made it: the last editing actions before the first Premiere
  event in that snapshot window (confidence high), else before the snapshot (medium), with the video span to look at.
  Editing actions with no change the API saw are listed as `unexplained` (UI-only work such as Object Mask, typing
  into Type-tool text, menu dialogs). Written to `analysis.json` › `capture` and each change's `how`.
- Bridge: at each click it reads the screen text (Vision, fast) and logs the Premiere panel (nearest known tab label
  above-left) and the text under/next to the pointer as a `click_context` row joined by `cid`.
- Tests: `tests/test_capture.py` (synthetic session: Effects-panel drag → effect added, Timeline drag → trim, menu,
  Type tool + typed word unexplained, navigation ignored, torn lines, contexts joined).
- **Live run stopped before it began:** a Premiere window titled "short2_1" (not the test copy) came to the front
  and the UDT console had "or" typed in it, so I touched nothing. Next: run `premiere/dev/capture_session.js` on the
  generated test sequence, make a few edits, stop, analyse.
- **Live run (user's go-ahead), test copy › generated "Nest Live Test" (aaa59fdd), session 69b5303e:** selected word
  clips on V2, Clip › Enable (6 clips switched off), Cmd+Z. 4 snapshots, 19 input rows, a 140 s video (4.9 MB).
  - Clip › Enable → the 6 `clip_enabled_changed` changes: **linked, confidence high**, video span 17.9–38.4 s.
  - Undo → the 6 changes back: **not linked** — Premiere's track event was logged 20 ms *before* the Bridge logged
    the key. Fixed: actions up to 0.5 s after the first event still count (`event_lag_sec`).
  - Opening the Clip menu was its own "Clip" action ("Clip → Clip › Enable"). Fixed: a menu bar opener followed by
    an item under it is one action.
  - Panel names were wrong: the Program tab click said "Markers", a Timeline click said "History" (the rule ignored
    the tab under the pointer, and a Timeline tab shows the sequence's name, not "Timeline"). Fixed in StyleCutKit
    `PanelLocator`: the label at or above the click counts; labels that read like one of the project's sequence names
    (sent by the panel with the capture command, tolerant of OCR slips such as "N t Live Test") are the Timeline;
    one OCR line holding several tabs is split; pieces of one tab split by the hover underline are joined and long
    names matched with a few letters' slack (live: "Effect" + "ntrols" → Effect Controls). Menu clicks no longer
    read the screen (the menu names itself). `click_context` now also logs the raw tab-row text (`tabRow`).
  - Re-runs: session 8a93b2bb (Program tab → **Program**, empty Timeline track → **Timeline**); session 0c83296d gave
    the real OCR row for the Effect Controls tab, now a unit test (`testPanelLocator`). No edits were made in either.
  - Limit: in a tab group the rule names the tab nearest left of the click, not necessarily the active one (Source
    vs Effect Controls share a group); `near` text and the video settle it.

### Recipes from the recording + replay (phase 19 step 3, 2026-12-02 night) — works live (UI-only label recipe)

- **Recorded** (test copy › "Nest Live Test", session 848c66d9): select YES on V2 → Edit › Label › Forest → Clip ›
  Enable → Cmd+Z. Analysis gave: one `replay` recipe "Edit › Label › Forest" (the clip label is invisible to the
  API), the Enable as an `api` recipe marked **abandoned** by the Undo, and the Undo itself.
- Fixed on the way (all from this run):
  - "Edit › Label" (opening the submenu) was its own action: menu openers of any depth now fold into the item.
  - A `keyframes_changed` on another clip "explained" the label: one snapshot had failed to read a keyframe
    ("Illegal Parameter type"), so it looked deleted and re-added. The panel now retries the read and flags the
    param (`keyframesIncomplete`); the backend skips such params (also from older snapshots' read errors).
  - The recipe had no target: Premiere 27.0 sends **no SELECTION_CHANGED** event, and Type-tool clips are all named
    "Graphic" (the Timeline shows their words). The panel now checks the selection every second while recording
    (`panel.selection_changed`; kept out of the click↔change timing). Live re-check (session 4220609e): clicking YES
    logged V2 @ 271188294464 ticks — the YES clip in the snapshot.
- **Replayed** on HEY (another clip of the generated sequence) with `premiere/dev/replay_recipe.js`:
  1. Bridge replayed the menu path, History showed "Change Clip(s) Label Color", but **HEY kept its colour**: the
     panel's API selection does not give the Timeline keyboard focus, so the label went elsewhere. The Bridge's
     screen check correctly said "the screen did not change".
  2. With Shift+3 to focus the Timeline first: **Shift+3 moved the Timeline to another open sequence** ("Song A
     Master" of my own dev "Test Project", not the user's) and the replay stopped before doing anything (0 steps;
     History unchanged). Shift+3 is now never used (also removed from the Speed/Duration fallback).
  3. Focus through **Window › Timelines › <exact sequence name>** (the panel sends the name; the panel also checks
     the same sequence is still in front after a replay): **HEY turned Forest green**, result "replayed Edit › Label
     › Forest; the screen changed — confirm on the phone" (status unverified + review, as designed for UI-only work).
  - Screen check now counts changed cells of a 320×200 colour grid (the 96×60 grey average missed a label colour).
    Limit: any change counts (e.g. a new History row), so it is a hint; the phone review is the check.
- Cleanup: the three label changes undone in the copy (History back to "Enable Track Output"); the Enable had been
  undone during the recording. Nothing was changed in Test Project or the user's original.
- Tests: backend `test_capture.py` (recipe kinds, undo, targets from selection, unsafe/drag steps, the live session's
  shape incl. the unread keyframe), StyleCutKit `testReplaySafety` (Esc, close/save/export menus, label-less clicks,
  reference target refused).

### Object Mask tracking (2026-12-02 night) — tracking works live; making masks on dark NS05 frames does not

- **Where Premiere keeps it** (test copy, read only): an Object Mask's Tracker param (ParameterID 24) holds a base64
  flatbuffer of UUIDs — 1 = untracked; 3 = the mask's id, its seed (single-frame mask, `<uuid>.prmf`, 3–100 KB) and the
  tracking data (`<uuid>.prmf`, 2–6 MB for a 13 s clip) in "<project name> Masks/" next to the .prproj. The data file
  is written when tracking ends, before any save — so the Bridge can check it at once. Premiere writes each mask as
  two AEMask2 components with the same value (the user's masks too). The reader now reports `tracked`,
  `trackDataBytes`, `maskComponents` per masked clip: the reference NS05 V1 / V4 and NS06 V5 are all tracked.
- **Tracker row** (Effect Controls › Object Mask (NN)): ◀| ◀ ◀▶ ▶ |▶ 🔧 icon buttons, ~20 pt apart, no text, no
  tooltip seen. ◀▶ opens a modal "Tracking…" window (progress, "N secs remaining", ~6 fps, Stop); 13 s took ~2.5 min.
  The Program Monitor follows the frames being tracked with the mask's red tint and white dotted outline.
- **Live, generated "Nest Live Test · Nested Sequence 05"** (`premiere/dev/track_mask.js`):
  - V4 clip ("…Nested Sequence 05 · 002 IMG_4955.MOV"): 1st frame no mask (dark), 2nd frame **mask made, Tracker ◀▶
    found and clicked, tracked both ways in 142 s, new 2.27 MB data file seen** (seed 22.5 KB). One mask on the clip
    (History: one "Create mask", "Add Keyframes"); the saved copy reads it as tracked like the reference's V4 (2.31 MB).
    Outline check gave nothing on that run (outline measured at ¼ px/pt: too few pixels for a performer half out of
    frame) → panel result tracked + unverified + review, as designed. Fixed: measured at 1 px/pt; on a full-density
    capture of the tracked frame the outline box (0.68–0.97 × 0.49–0.85) matched the foreground subject (0.67–0.97 ×
    0.49–0.85). No person rectangle is found on this dark performer, and the red overlay can pull the "foreground
    subject" to itself, so such a measure only sends it to review; verified needs a detected person.
  - V1 clip (the nest "Nested Sequence 03"): no mask on any of the 5 frames tried — the performer is dark and half out
    of frame at the right edge; Premiere's Object Mask tool showed **no preview** where the Bridge hovered. Open: the
    phone tap-the-person fallback (the user marks the frame/point) is the way for such footage.
  - Twice, the 4th–5th tries said "Program Monitor not visible" while the Program tab was plainly on screen. Now the
    panel tries the next frame on that too, and the Bridge saves what it saw (.backend/uiassist/debug/<request>.png).
- Learned from recordings: a click on a Tracker icon is logged with `tracker` (which button); it becomes a `builtin
  object_mask` recipe carrying `tracking` (never a replay step). Tests: backend (reader on a tracked/untracked mask,
  seed-size rule, blueprint/plan direction, Tracker click → recipe), StyleCutKit `testMaskTracking`.
- Left in the copy (generated sequences only): the tracked masks on "Nest Live Test · Nested Sequence 05" V4 and
  "…06" (copy saved). Nothing in the reference sequences, Test Project or the user's original was touched.

### Phone review loop (2026-12-02 late) — round trip works in the simulator

- Paired the iPhone 16 Pro simulator with the running Bridge through the debug path (Bridge runs `xcrun simctl
  openurl booted <pairing url>`; the secret never left the Bridge). The phone showed "Connected to MacBook Pro (2)".
- Wrote a test `tap_subject` item with a frame JPEG into `.backend/review/`: within 2 s the badge showed 1, the list
  row showed the thumbnail fetched over `reviewMedia`, the item screen showed the frame; tapping the face put the
  marker there and enabled "Use this point". The Bridge wrote `answers/simtest1.json` with `choice:"point"`,
  `point:{x:0.389,y:0.438}` and the device id, acked, and the question left the phone's list. The test item was
  then closed (`state: handled`) so the panel would not act on it.
- Panel side covered by `premiere/test/panel.test.js` (fake Bridge): mask failure → tap_subject asked → point
  answered → request carries `clickNorm` + tracking → confirm asked → approve → outcome recorded; each answer once.
- Not yet run live: tap-the-performer through Premiere on NS05 V1 (the dark nested clip), and a real iPhone.
- Bridge window clicks from the computer-use tools did not register (both modes); the debug pair button also has a
  file trigger (`.backend/dev/pair-simulator`, DEBUG builds only).

### Phone app night (2026-12-03, 00:00–01:00) — what ran where

| Piece | Unit / fake Premiere | Simulator | Live Premiere | Real iPhone |
|---|---|---|---|---|
| Song track in takes (phone writes its own playback as track 2) | backend: sync from the song track with a silent mic, calibration applied (−3.25 s ± 30 ms) | builds; no camera in the simulator, so no take recorded | — | **not yet** (needs a take with AirPods) |
| Watch and approve (preview → phone → export) | panel test: reference refused, preview made, "changes" note kept, approve → `Exports/…mp4`, second approval → " (2)" | preview MP4 played on the phone; "Needs changes" with a note → `answers/simtest2.json` | **not yet** — the UXP console had lost its connection (see below) | — |
| Guided angle-first shoot | StyleCutKit: 8 songs × 4 angles walk, never switches setup by itself; skipped cell offered last | Record tab showed "Setup 2 of 2 · Side Close-up · 1/3 songs on this setup · 4/6 overall" (test production written into the simulator) | — | not yet |

**Open live checks (for the next session with Premiere):**
1. ~~`EncoderManager.exportSequence` in Premiere 27.0~~ — done 2026-12-03, see "Preview export, live". Was: run `__dev('export_probe').api()` then
   `__dev('export_probe').run("<generated sequence>", "preview")` in the UXP console (project copy only). The export
   code assumes `getManager()` / `exportSequence(seq, ExportType.IMMEDIATELY, out, preset, true)`.
2. A Remote take with two audio tracks placed by the generator: the generator now mutes *every* audio track added
   for camera audio (2026-12-03), but where the reference kept a take's own audio in a slot, the second track may
   land on the track below that slot — check live and decide (mute it, or place only the mic channel).
3. UXP Developer Tools: the console window showed "(no item selected)" and ignored input at 00:13; its main window was
   minimised and could not be restored from the background. Reopen UDT and press Debug on StyleCut before live runs.

## Phone recording: selfie camera, countdown, keep or retake; delete a production (2026-12-03)

From the real iPhone test, step 3 ("Not right"): the Record screen has a flip button (top right) for the selfie camera,
a countdown before the song starts (timer button on the camera view: Off, 3, 5 or 10 s; default 3, with a tap each second; tapping
record again cancels it), and after each take a full-screen player with **Retake** (deletes it, same song and setup,
counts down again) or **Keep** (saved, sent to the Mac, next song). Nothing is sent until Keep. Productions can be
deleted on the phone (swipe or long-press, with a confirmation); copies in Photos and on the Mac stay. The walkthrough
reads the newest "iPhone Test" production so starting over works. Built, installed and launched on the iPhone 15 Pro
Max; the walkthrough's steps 4–5 and both tutorials mention the new controls.

Also fixed: the exporter reported the size from before the backend's readiness check (a flaky panel test, 1 in 3 runs);
it now re-reads the size once the movie is ready.

Follow-up (user: switching tabs is annoying, keep it streamlined): the Songs & setups tab is gone. The Record tab does
it all: before anything exists it shows "Add songs" and "Add a camera setup" right there; while recording, the song
and setup pickers end with "Add songs…" / "Add setup…", ⋯ → "Edit songs & setups" opens the full list (rename,
reorder, reference photo, notes) as a sheet, and the camera view carries the countdown (tap to cycle Off/3/5/10 s),
quality (720/HD/4K, frame rate) and selfie flip. Tabs left: Record, Progress, Takes, Mac.

Part of a song (user: "a lot of times you don't need to play the whole song"): each song can have a part to record
(song name → "Part to record…": start and end sliders, Listen, Whole song). Recording plays from the start of that part
and stops by itself at its end (or at the end of the song when no part is set). Stored as `recordStartSec`/
`recordEndSec` on the song (schema and StyleCutKit; older manifests still decode). The Mac needed no change to line
such takes up (the device clocks and song-track match already work from any song position); the take's length is now
saved during sync, and the plan warns, with lower confidence, wherever a clip runs past the part that was recorded.
Tests: Kit `testSongClipStaysInsideTheSong`, backend `test_a_take_of_only_part_of_the_song_is_flagged_where_it_runs_out`.

## "Bridge ignores clicks" was not the Bridge (2026-12-03)

While Claude held full-screen computer-use control, the Claude app kept an invisible full-screen window at layer 1000
over every app; real clicks and keys went nowhere (reproduced with a posted HID click on the Review row: nothing; the
same row selected through Accessibility switched pages normally). Releasing the control removed the window. No Bridge
change. Rule kept in memory: release full-screen control before the user touches the Mac.

Phone, checked on the simulator: the first-run Record page adds a setup in place; the camera controls fit in the setup
card; "Part to record…" opens the sheet. Fixed: songs without a saved length (older imports) now get it from the audio
file when productions load (otherwise the sliders spanned 1 s and takes never stopped at the song's end); "Part to
record…" is hidden for songs with no audio; "1 setups" → "1 setup"; the first-run rows read as plain text once done.

## B-roll (no music) and Re-record (2026-12-03)

- **B-roll:** the song menu on Record has "B-roll (no music)". The chip then reads "B-roll" and the headphone warning is hidden. Record counts down and films with no music until you stop it. Keep saves the clip as shared footage, category `broll`, for any song. It goes to the Camera Roll and the Mac like a take, and the Organizer files it in `Shared/broll`. B-roll never counts toward song progress. Picking a song leaves b-roll mode.
- **Takes:** a "B-roll" section lists each clip and whether it is on the Mac. Tap one to watch it.
- **Re-record:** the take screen has "Re-record". It opens Record with that take's song and setup for a new take; the old take stays until you set it aside.
- **Checked:**
  - Simulator: the menu, the chip, the warning hidden in b-roll, and Re-record jumping to Song 3 / Front Wide.
  - Tests: backend 77, panel 15, Kit 22 all pass.
  - Not yet checked on the real phone: filming b-roll (the simulator has no camera).

## Full-screen video and the note keyboard (2026-12-03)

- **Full screen:** the video preview (walkthrough steps, Takes, take review) now uses Apple's standard player, which has a full-screen button. In full screen the video can turn sideways; the rest of the app stays portrait.
  - Checked in the simulator on step 12: full screen opens and turns to landscape.
- **Keyboard:** note boxes now close with Return (it no longer adds a new line), with a Done button above the keyboard, or by scrolling.
  - "Tap outside to close" was tried and dropped, because it blocked the player's full-screen button.
- **Notifications while the app is open (2026-12-03):** no banner or sound. The question shows in the app instead (the walkthrough card or the Questions badge). With the phone locked or the app in the background, notifications still show as before.

## New-production questions (2026-12-03)

Asked for at the end of the iPhone walkthrough (step 15). Tapping **+** now asks one question per page, then sets the production up from the answers. It only asks; it never decides anything for you.

1. Project name.
2. How many camera angles (1–8), with a name for each. Suggested names are Wide, Close, Side…
3. Will this have b-roll? Yes or No.
   - Yes adds a "B-roll" card on Progress, with a Record button that opens the camera in b-roll mode.
   - The Record tab opens even before any songs are added.
4. Which songs: pick audio files from Files.
5. Which part of each song: whole song, or "Pick part" (the same part picker as on Record).

- **Leaving early:** "Finish later" keeps whatever has been answered so far.
- **Checked in the simulator:** pages 1–4 and "Skip for now". The production opened with 3 setups and the b-roll card. Record from the b-roll card opened in b-roll mode. The test production was deleted afterward.
- **Not checked yet:** importing songs and page 5 (the simulator has no audio files in Files).
- **Tests:** backend 77, panel 15, Kit 22 all pass.

## Tap outside closes the keyboard (2026-12-03)

- The phone app now closes the keyboard when you tap anywhere outside a text box, on every screen and sheet. Before, this only worked in some places.
- How: one app-wide tap watcher on each window. It ignores taps on text boxes, so moving between boxes still works, and it doesn't swallow the tap, so buttons and the video player still respond.
- Simulator check, with the on-screen keyboard showing:
  - New production → name: keyboard closed.
  - Edit songs & setups → "New angle name": keyboard closed.
  - Edit songs & setups → filming notes: keyboard closed.
  - The B-roll video's full-screen button still works.
- Tests: backend 77 passed, panel 15 passed, Kit 22 passed.

## Premiere panel: no more tab wall (2026-12-03)

- The panel always opens on Home: four steps, with only the current step's button showing.
- The 17 "Advanced tools" tabs are now one small "More tools" menu at the bottom, grouped into Footage, Your master, What it learned, Other songs and Help, with "‹ Home" beside it.
- Text that pointed at tabs ("the Reference tab", "the Learning tab") now points at Home. The tutorial page says "More tools".
- Premiere was still running an older load of the panel (tabs, no Home). It was reloaded with UXP Developer Tools "Load & Watch", so later edits show up by themselves.
- Checked in the browser preview: switching tools and going back to Home both work. Tests: backend 77, panel 15, Kit 22, all passing.

## Premiere panel asks which production (2026-12-03)

- Step 1 starts by asking "Which production?". It lists every production StyleCut Bridge has received from the phone, newest first. Each row shows the name, the counts (songs, camera angles, takes, b-roll) and the date, so productions with the same name can be told apart. Empty ones aren't listed.
- The list refreshes every 5 seconds while it's showing, so a production you just made on the phone appears without reopening the panel.
- Tap a row to open that production. "Choose a folder…" is still there as a fallback.
- Once a production is open, step 1 has "Switch production", which brings the list back with a "Keep <name>" button.
- Checked in the browser preview: the list showed 2 productions with the empty one hidden; picking one moved on to Import; Switch and Keep both worked. Premiere picked up the new version on its own through Load & Watch.
- Tests: panel 18 (new: productions list, picker steps), backend 77, Kit 22.

## Footage check (2026-12-04)

- New backend job `review_footage` measures each take 4 times a second: sharpness of the face (or the whole picture), brightness, clipped and crushed areas, face position, frame-to-frame shift. It turns these into findings with a time range, the numbers, and "technical" or "suggestion".
- Run on the real iPhone_Test_4 production (5 takes, about 15 s): 10 technical findings and 5 suggestions. I checked frames by eye: the motion-blur moments are real. Fixed false findings found on the way: a plain wall called "soft", a chair read as a face, a wide shot whose face was too small at 360 px, and dark frames counted as soft.
- Premiere step 1 has "Check footage". It sends a "Footage check" item to the phone. Checked in the simulator: the list grouped by check, the intro, a finding with its clip, and "Useful" / "Not an issue for me". The item was left unanswered for you.
- Answers only change the order next time. A check you called "not an issue" 3+ times is listed last with the reason, never hidden. Production.json is never changed (tested).
- Tests: backend 86, panel 22, Kit 23.


## Beats and drum hits (2026-12-09)

This is step 1 of the replication plan (EDIT_REPLICATION_OPTIONS.md §6). Song analysis now has:
- beats and downbeats from **Beat This!**, a local model;
- drum and vocal **stems** from the creator's own `Audio/Stems/` folder, or else from **Demucs htdemucs** (local);
- **drum hits** found on the drum stem, each with a time (±3 ms), a kind (kick, snare or hat) and a strength.

New analysis fields: `beatSource`, `hits`, `hitSource`, `stemsSource`, `beatCleaning`, `notes` and `analysisVersion` (2). An analysis cached at version 1 is redone once. Everything falls back to librosa if the models aren't installed; this is the `audio-models` extra in pyproject.

These are measurements only. They find the creator's reference points. They never move or "fix" the creator's edits (the creator's rule, 2026-12-09).

Measured on the creator's two songs, using a copy of iPhone_Test_4. Each row asks: of the strong kick and snare hits that fall on a beat, how far is the nearest beat?

| Song | Old (librosa) | New |
|---|---|---|
| back to u (146 bpm) | median 35 ms off; 47 % within one frame; 14 % of hits sat half a beat off the grid | median 0 ms; **90 % within one frame**; 1 % half a beat off |
| movinoug (155 bpm) | median 33 ms; 50 % within one frame | median 0 ms; **89 % within one frame** |

Speed:
- First run: about 30 s per song. Demucs takes about 25–30 s on the CPU, Beat This! 1–3 s.
- After that the stems are cached (float16 .npy under `Metadata/Stems/<song>`): about 3 s.
- Cached analysis: instant.
- Model weights: Beat This! 80 MB, plus htdemucs (both one-time downloads).

Findings fixed along the way:
- Python from python.org had no CA certificates, so the model download failed. Downloads now use the system trust store (truststore).
- Demucs fails on Apple's GPU ("Output channels > 65536"), so it runs on the CPU.
- In sparse parts of the songs, Beat This! put stray beats 0.1 s apart (82 in "back to u", 44 in "movinoug") and left gaps. They are removed and filled, and the analysis note asks the creator to check the grid there.
- A local-median period halved "movinoug" to 86 bpm. The period now comes from the most common beat interval.
- Snapping each beat to its nearest hit bent the grid onto syncopated kicks in "movinoug". Instead, the whole grid is now shifted onto the drums (+44 ms in "back to u"), smoothed, and only snapped where a kick or snare is already within 25 ms.

Not done yet: per-song visible checks in the panel (hits on the timeline). Hits are not yet used by the generator; that is step 2/3, anchors.

## Anchors, word timing, AI layer (2026-12-09)

These are steps 2–6 of the replication plan. Tests: backend 105, panel 26, Kit 24, all passing. The Remote app builds.

**Anchors** (`anchors.py`). Each cut and text edge in the master is measured against the nearest drum hit and beat, and stored with the creator's exact offset. For example, `"says": "2 frames after the snare"`.

The edit-wide reading per kind:
- cuts on drum hits *between* beats → "drums";
- cuts on beats with *no* drum hit → "beat";
- otherwise the master can't tell, so StyleCut asks.

In Adaptive, each edge lands on the same kind of hit or beat in the new song at the same offset. The offset is never "corrected". Example from the end-to-end test: the master cuts 2 frames after a snare, and the target's snare plays 50 ms after its beat, so the cut lands 50 ms + 2 frames after the beat.

Keyframes inside a clip follow the beats (`timeWarp`). Strict and "same position" slots are unchanged.

**Phone questions** (non-blocking, sent after planning):
- "Are your cuts timed to the drums or to the beat?" is a compare question: What you did, To the drums, To the beat, each rendered for the part of the song where the readings differ most.
- "Which word gets the treatment?" is a choose question: the master's position in the line, or Claude's reading.
- Answers and typed notes are saved (`anchorRules` with source "you", `WordChoices/`, `Tips.jsonl`) and apply on the next Make again.

**Word timing**:
- Words snap to vocal onsets on the Demucs vocal stem, within 120 ms.
- Lines with no word times get one word per onset.
- On the creator's two songs there were about 1.6–1.9 vocal onsets per second.
- Not yet checked against real lyrics: neither test song has lyrics set.

**AI layer** (`reasoning.py`, Claude Sonnet 5.5):
- Uses structured JSON output.
- Only cited, in-range proposals are kept.
- Failures fall back to no AI.
- **Not yet run live**: it needs the creator's sign-in and `ai.json` switched on (see README / the session notes).

**Not done yet:**
- previews made in Premiere (scratch sequence + export);
- step 7, movement anchors (Apple Vision in the Bridge);
- step 8, several people;
- step 9, new tricks.

## Lyrics by ear and the short2 benchmark setup (2026-12-09)

- **Transcription on the Mac:** Whisper large-v3-turbo (mlx-whisper) on the Demucs vocal stem; nothing leaves the
  Mac. movinoug (93 s) took about 40 s, RockWitU about 45 s. Every word carries a probability; a line is "low" when
  a word is under 0.5 or the line averages under 0.7. RockWitU: 35 lines, 3 unsure. movinoug: 46 lines, 11 unsure. The
  creator's own lyrics and phone fixes are never replaced.
- **Phone:** new question kind `fix_text` ("Is this what you sing?"): a clip of the line, what StyleCut heard
  pre-filled, "That's right" or "Save my fix". The fix keeps the line's timing.
- **Benchmark production** `Benchmark short2` (tools/make_benchmark_production.py): master IMG_4955 (RockWitU, in at
  15.98 s); new song movinoug with `startAtSec` 16.0 (the creator's choice), same footage IMG_4955.MOV (hard links).
  The master's project items are linked to the RockWitU assets so its clips become performance and song slots.
  Lines inside movinoug 0:16–0:29: 3 high, 3 medium, 3 low (asked on the phone).
- **Live finding:** with the Test Project active, Make failed with a bare string from Premiere ("Sequence not found
  with the guid provided"), shown as "failed: undefined". The panel now says to open the project with the master.

### Live run on the short2 copy (2026-12-09 evening)

- Switch production → Benchmark short2, Import, master = IMG_4955 with RockWitU, "Nothing is reused", Learn:
  45 cuts, 51 looks, 38 text layers, 7 nests, 3 masks, 11 transitions; 4 footage clips song-locked, song in 15.98 s.
  Cut rule "beat" (7 of 7 cuts on a beat with no hit); text rule "beat", 61 of 76 text edges on neither.
- **Fixed:** switching productions kept the previous production's master ("Learned from Song A Master").
- Make 1 song: "movinoug - StyleCut" made (status partial: 3 text layers could not be moved, 7 UI-assist items).
  The 3 unsure movinoug lines (0:24–0:28) went to the phone as fix_text questions.
- **Fixed:** with a start point every clip sat 16 s late (song time startAtSec was put at sequence 0 + 16 s instead
  of where the master's song in-point sat); "not covered" warnings for the rest of the song are no longer given.
- **Words stay the master's:** the Type-tool and Premiere Composer text cannot be read through the API, so the made
  song keeps "HATE", "BREAK"… Next: read the master's words off the screen (Vision) and type the new song's words
  with the Bridge.
- **Premiere 2027 crashed** (21:30:37) on "Make again": EXC_BAD_ACCESS in
  `v8::Promise::Resolver::Resolve` ← `dvascripting::napi::AsyncScriptTaskQueue::ProcessPromiseQueue`, i.e. inside
  Premiere while resolving a UXP API promise. UXP Developer Tools had lost its session ("Not loaded") at the time.
  Unsaved changes in the test copy were lost; the original and Beta were not open in 2027.

### Overnight short2 → movinoug, words from scratch (2026-12-10)
- **Words drew only half the time:** a Graphic word moved with `createMoveAction` stays in the sequence but Premiere
  does not draw it; each word is now cloned straight to its time (08fd88e) and a word that did not land is cloned
  again on its own (49dc04e). Every made word draws (checked one by one in the Program Monitor).
- **UI Assist set every word's scale to 0:** after the panels were re-docked the Bridge's saved Program Monitor
  position was 330 pt off, so the "reference word" was a strip at the monitor's edge and the "new word" the whole
  monitor. Guards (e6fe242): no fit from a box that cannot be a word, at most ×3 per round, stop after 3 misses.
  Cause fixed (e7ff649): the Bridge finds the picture on screen at each run (Program tab label, timecode row, the
  picture between them, the sequence's aspect). Checked on the capture: (644, 114, 177×315) where the picture is.
- **Impacts off the beat (editor's review):** the master's swooshes and shaking word copies sat on every bar start of
  RockWitU (1.84, 5.40, 8.95 s), not on every kick. Now read as a bar rule and placed on movinoug's own bar starts at
  the master's spacing in time (every 2 of its bars): 2.53, 5.61, 8.68, 11.77 s, 4 impacts where the master has 3.
  Emphasis stacks show the word on screen at each copy's own time (the master's second copy shows the next word).
- **Background people (editor's review):** the Object Masks were not made. In Nested Sequence 05 the clip to mask is
  on V1 and V2 covers it entirely, so the Object Mask tool clicked a picture that was not the selected clip's. Only
  the clip's own track is now shown while it is masked (1b7a5dd).
- **Word size:** HOMELESS copied from the one-letter "U" layer had to shrink to a third of its height. A new word now
  uses the creator's layer for that place in the line with the closest word length (21f9a80).

### Run 4 (2026-12-10 morning): words centred, still frames, adjustment layers

Sequence ba3ff67f (75 placed, 0 failed). Fixes since run 2: a fitted word is moved back to the editor's word centre
(probe move measures how Text › Position moves it on screen); words are measured on a frame where they stand still;
the Bridge clicks once before the triple-click so the whole old word is replaced; layers that show nothing alone at
every point of their time (the creator's V5/V7 "Mister Horse Adjustment" impact layers, whose shake/mirrors act on
the word underneath) are left alone and no longer count as misses.

- Words: all 32 lyric words on the main word track were attempted (before: stopped after 5). The AI watcher judged
  29 done, 3 of them a little small (YOUR, DON'T, last YEAH); not done: RATHER at 1.67 (too big), STARVING and
  JUSTICE (their layers show nothing alone at the points checked).
- Object Masks: 1 of 3 made and tracked; the watcher could not confirm it is on the performer. The other two were
  clicked but Premiere did not commit a mask.
- Premiere 2027 crashed once between runs; the recovered project came back under a new project id, so the footage
  looked "not imported" until re-linked (now automatic, 6323f7c).

## Run 5 (2026-12-10 afternoon): Object Masks

- Cause of the masks not being made: Premiere ignores Object Mask clicks while it is still analysing the clip after
  the tool is switched on, and the Bridge's 1 pt pointer nudge during the hover kept it busy. Fixed: no nudge, the
  Program tab is clicked again after the shortcut, 5 click rounds (masks took 2–5 clicks).
- Wrong subject (the couch at 90 % of the clip): the Bridge now looks at 6 frames first and the mask is made on the
  frame where the person fills most of the picture.
- Result: 3 of 3 masks made and tracked both ways (run 4: 1 of 3). Two on a detected person (100 % of the outline
  on him while tracking); the IMG_4955 one on the performer half out of frame (Vision: foreground object), so it
  stays "check it" for the phone.
- Words unchanged from run 4: 29 judged done; RATHER (1.67) unclear; STARVING (1.97), JUSTICE (9.74), MISS (8.66)
  not visible alone. Speeds 5/5.
- Premiere crashed once on a panel reload (report not sent); the project reopened from Premiere's recovery copy.

## Runs 6–8 (2026-12-10 evening): every UI Assist step passes

- Run 6: STARVING fixed (a frame just before the word's end, outside its VR Spherical Blur transition). The
  fill-the-width rule made 4 words touch the frame edges (the word grows from its corner and ran off one side while
  scaling); now sized by letter height once its shape is known, with a 4 % margin.
- Run 7: all 32 words judged done and the right size (JUSTICE measured on its last frame: its transition covers the
  whole word). The IMG_4955 mask was on the performer but the watcher could not tell on the whole-window picture.
- Run 8 (sequence "movinoug - StyleCut", project saved 18:03): 32/32 words done, 3/3 masks verified (the third by
  the watcher on the Program Monitor close-up), 5/5 speeds, 16 adjustment layers left as the editor made them.
- Panel reloads in UXP Developer Tools crashed Premiere twice; Unload then Load does not.

## Runs 9–12 (2026-12-10 night): three people from one take, under the supervisor

- **Runs 9–10**: masks made and tracked. Moving a mask onto Opacity started minutes of background work in Premiere, and during it the Object Mask tool ignored clicks on other clips. Fix: the panel moves every mask onto Opacity after the last mask is made.
- **Run 11**: stalled. The Opacity-move request had no frame size, and that unreadable request blocked the Bridge's inbox. Fixes:
  - the panel now sends the frame size;
  - the Bridge answers an unreadable request as failed and moves on;
  - the new supervisor quarantines such requests.
- **Run 12** (56 steps, 02:38–03:43 UTC, supervisor watching the whole run):
  - **No crash.** The supervisor's AI looked at the screen about every 90 s and judged each slow step correctly.
  - **Supervisor bug:** its no-AI fallback still sent one needless phone question. Fixed: the fallback now speaks only when the AI is not answering.
  - **Masks 1–2:** made, tracked and verified. Mask 1 (Nested Sequence 05, V4) was moved onto Opacity.
  - **Mask 3 (Nested Sequence 06, V5):** made, but reported as not made.
    - Cause: Effect Controls still showed the previous clip's "Object Mask (01)", so the new "(01)" did not raise the label count.
    - Fix: the Bridge also accepts the mask's dotted outline appearing around the clicked point.
    - Because it was reported as not made, it was never moved onto Opacity. The uncut V5 layer covered the other two performers.
    - After a manual Bridge Opacity move, all three performers show at 5 s (`docs/run12-three-performers.jpg`).
  - **Speeds:** 5/5 verified.
  - **Words:** 48 typed and centred.
    - 11 verified.
    - 21 unverified only because the on-screen text reader could not read the stylised font; the AI watcher read each word correctly.
    - 16 are adjustment layers, which show nothing on their own.

### Run 13 (2026-12-11, 03:55–04:58 UTC, 56 steps, supervisor watching)

- **Masks:** all three made and tracked by themselves. The outline check caught the Nested Sequence 06 V5 mask that run 12 missed.
- **Opacity moves:** Nested Sequence 05 V4 was moved onto Opacity. Nested Sequence 06 V5 was not.
  - Cause: after the first drag, the mouse pointer rested on the "fx Opacity" label and hid it from the text reader, so the next read found no rows and the step gave up.
  - Fixes:
    - the Bridge parks the pointer off the labels before reading;
    - it re-reads Effect Controls for a while;
    - it gives Premiere 4 s between up to 4 drags.
  - The panel now waits 180 s for that answer; this takes effect after the panel is reloaded.
  - Re-sending the same move to the fixed Bridge worked on the first try. All three performers show at 5 s (`docs/run13-three-performers.jpg`).
- **Speeds:** 5/5. **Words:** same as run 12 (11 verified; the rest are font-reader misses or adjustment layers).
- **No crash.** The supervisor sent 3 phone questions, all about adjustment-layer steps that show no single word.

## Run 14 (2026-12-11), stopped early

- Mask 1 (Nested Sequence 05 V4) made, tracked, moved onto Opacity. Masks 2 and 3 (the Nested Sequence 03 copies on
  NS05 V1 and NS06 V5) not made: 40 clicks over 12 minutes, the Object Mask tool never showed its preview and made
  nothing. The same clips were masked in run 13. Premiere had been running for 16 hours (2 GB).
- The run went on into the word steps; it was cancelled at step 45 of 56 (no Cancel exists in the panel: the
  remaining Bridge requests were answered "cancelled").
- Fix: the panel now stops right after the mask steps when any mask was not made or not moved onto Opacity, and
  skips the rest for the next run (a failed run now costs ~15 minutes, not an hour).
- Still open: why Premiere's mask tool stopped responding after the first mask (next: restart Premiere before the
  run, then probe a mask on NS05 V1 alone).
- Why the supervisor did not stop it: it diagnosed the failed mask within 90 s and asked on the phone twice (16:26,
  16:36), but it had no way to stop a run, did not know masks are the point of the edit, and had no rule for an
  unanswered question. A "Stop the run" phone answer only rewrote run.json, which the panel never reads.
- Fix: one shared stop (panel Stop button, phone answer, supervisor `stop_run`) through uiassist/control.json.

## Run 15 (2026-12-11), on a freshly restarted Premiere

- Mask 1 made and tracked. Mask 2 (NS05 V1, nest of Nested Sequence 03) not made again; the supervisor stopped the
  run itself 2.5 minutes later (stop_run), so the 16-hour Premiere uptime was not the cause.
- Probe after the stop: the Object Mask tool's red preview of the performer was on screen, and one click made
  "Object Mask (01)" at once (undone). The clip can be masked; Premiere's analysis of a nest just takes minutes, while
  the Bridge clicked every 8 s and gave up after ~70 s (and each retry at another frame started the analysis over).
- Fix: the Bridge holds still and clicks when the preview shows (a click anyway every 45 s without it), for up to
  4 minutes; the panel waits 4 minutes longer for a mask step.

## Run 16 (2026-12-11)

- All three masks made by the Bridge (the 4-minute analysis wait worked: masks 1 and 2 at the first request).
- Premiere crashed while tracking mask 3. The supervisor reopened the project, loaded and docked the panel, and the run
  carried on by itself (first live crash recovery): mask 3 made again, tracked and moved onto Opacity.
- Bug: masks 1 and 2 were made before the crash but are moved onto Opacity only after the last mask; the resumed pass
  moved only mask 3. Run stopped at step 7 through control.json (the shared stop, first live use).
- Fix: a mask already made on its clip is never made again; masks made earlier and not yet on Opacity are moved with
  this pass's masks (or first, when none is left to make); the early stop checks them too.

## Run 17 (2026-12-11): three performers, hands-off

- Masks 1–3 made and tracked by the Bridge at the first request each (1, 4 and 1 clicks); NS05 V4 and NS06 V5 moved
  onto Opacity (as in the master; NS05 V1's mask stays unassigned there too); speeds 5/5. No manual step.
- Three performers at ~4.6 s (docs/run17-three-performers.jpg).
- Premiere crashed during the word steps (step 14); the supervisor reopened it and the run carried on by itself.
- The supervisor then stopped the run at step 22 over a question about hidden tracks during word steps (normal) that
  went unanswered for 5 minutes, while the run was advancing. Fix: it stops alone only on a mask step or when the run
  has not moved to a new step for 5 minutes; told that word steps hide the other tracks on purpose.
- Carried on (Home › Carry on, after a panel reload): the 34 word steps left ran in 29 minutes with no crash, no stop
  and no question. Run 17 complete: masks 3/3, speeds 5/5, words 11 verified, 37 unverified (typed but the stylised
  font is not read back: 20; adjustment layers with no word of their own: 16; one not typed because Premiere lost
  focus). Size outliers to check: "THAN" 265 % wide, "YEAH" 164 % / 147 %, "AND" 122 % tall.

## Run 18 (2026-12-11): stopped at a blown-up word

- Masks 3/3 and speeds 5/5 again with no help (second run in a row).
- Word 12 (ROCK → RATHER): the clip crops the word, so growing it never made what shows wider; the fitting rounds
  kept growing it until only "TH" showed. The watcher saw it ("does not read as RATHER") and retried, but the retry
  grew it again from the blown-up size. Stopped by Claude after the editor saw it.
- Fixes: a size round counts only if the word on screen changed by at least half of what was asked (else the last
  size that responded is put back and fitting stops); size never past 4x or under 1/4 of the editor's; a retry starts
  from the editor's own size and place; a word still wrong after the retry is left at the editor's size with the new
  text; the watcher is told a word it cannot read whole is too big.

## Run 19 (2026-12-11): stopped at the first mask

- The editor saw a word turn into "ROCVK" and the Type tool was on as run 19 began. Cause: when run 18 was stopped,
  the panel stopped waiting for the Bridge's word step in progress and put the hidden tracks back while the Bridge was
  still clicking and typing; its clicks and its closing "v" (Selection tool) landed in another word.
- Fixes: on a stop the panel withdraws a request the Bridge has not taken and waits for one it is doing; the Bridge
  never acts on a request written before the last stop (control.json stopAt). The Carry on card is offered only for
  the song's newest sequence.

## Run 20 (2026-12-11): Premiere crashed at word 48, carry-on failed

- Premiere 2027 crashed at step 48 of 56. The supervisor reopened the project, but UXP Developer Tools (connected to
  Premiere Beta too) loaded the panel into Beta (host 26.2.0), so the run never carried on; the supervisor stopped it.
- The word and speed steps never saved the project or the resume point: the last save was 56 min before the crash, so
  the words since were lost and the resume point was past its 45 min window.
- Fixes: save and checkpoint after every step; a run carries on only in the Premiere version it started in (Beta
  never acts on it); after a crash the supervisor reloads the panel until it answers from Premiere 27 (3 tries); a
  supervisor stop keeps the last saved place as the stopped run for Carry on.

## Run 21 (2026-12-11): complete, hands-off, 76 min

- All 56 steps, no stop, no crash, no question. Masks 3/3 and speeds 5/5 (fourth run in a row); words: 16 adjustment
  layers with no word of their own, the rest typed and checked by the watcher.
- Checked in Premiere: 4 words the watcher saw cut off twice (HOMELESS, SLEEPING, CALLING, HAPPENS) were put back at
  the editor's size, which for a longer word is still too big: HOMELESS showed "OMELES", SLEEPING clipped both sides.
  Measured through the frame's edges such a word looks as wide as the frame, so the fit thought it was done.
- Fix: while a word touches a side of the frame it is made smaller in steps (measured each time), then centred.
- YEAH at 12.8 s looks split ("YEA" / "H"): it is the creator's glitch at the end (the whole frame is sliced).

## Run 22 (2026-12-11): complete, hands-off, 77 min, every word whole

- All 56 steps, no stop, no crash, no question; 75 clips placed, 0 failed. Masks 3/3, speeds 5/5 (fifth run in a row).
- 15 words ran off a side of the frame and were made smaller until whole (HOMELESS, SLEEPING, CALLING, HAPPENS, RATHER,
  COUCHES, EATING, CARDS, YOU, DON'T among them). Checked each in Premiere: every word shows whole and centred, and
  the three performers show in every shot checked.
- 42 of 56 steps are "unverified" only because the stylised font cannot be read back from the screen; the watcher
  still judged each one from the picture.

## "Where do you want it?" on the phone (2026-12-11, after run 22)

- New phone question kind `place_on_song`. For each new song the phone gets the song's stretch (a clip to play), its
  beats and StyleCut's proposal:
  - impacts (the shaking word copies, the swoosh on the bar starts): tap the timeline or tap "Here!" in time with the
    music; each tap lands on the nearest beat plus the master's small offset (phone shows it, the Mac snaps again);
    "Keep yours" approves the proposal;
  - words: every sung word in the edit's part, the proposed ones ticked; tick/untick, fix the text, play each word.
- Answers are saved per song (Metadata/Placements/<songId>.json) and used by the next Make: exactly the picked words
  (with the creator's text), impacts and sounds only where tapped. They only choose where the creator's own layers go.
- Checked live on movinoug in the simulator through the Bridge: both questions arrived with the song playable, a tap
  at 16.6 s landed on a beat, an answer reached the Mac. In a plan built with picks and taps: only the picked words,
  the impact and the swooshes at the tapped beats.

## Watch Premiere live on the phone (2026-12-11)

- **Live mirror:** the phone's "Watch Premiere live" turns the app sideways and fills the screen with Premiere. The Bridge captures only Premiere's main window (never Beta), sends about 2 frames a second, and only while a phone is watching. The top bar shows LIVE and the run's status (for example "Run done", or "Step N of M · action").
- **Questions over the mirror:** a drawer on the right lists the open questions. Tapping one opens it on the right while Premiere keeps playing behind it. The part of Premiere a question is about is lit up and the rest is dimmed: a placement question lights up the timeline, and the mask and word questions light up the monitor.
- **Placements:** you can drag places along the song strip and they snap to the beat when you let go. In the words list you can retype a word I heard wrong, and the fix goes into the song's lyrics. "Add a word I missed" puts a new word into the nearest line.
- **"Something's wrong":** the shout reaches the Mac together with the picture you saw. The supervisor notes it and learns a lesson from it. Checked live in the simulator: "Wrong word on screen" was noted at step 56, with no run active. During a run, a shout containing "stop" stops the run. Any other shout gets an AI look at the picture, which then fixes, skips or asks.
- **Old questions clear themselves:** after run 22 there were 94 open questions on the phone. Mask questions from earlier runs are now withdrawn when a new run starts, and the supervisor withdraws its own questions once their run is over. 35 went right away, leaving 59.

## "Like this?" sketches and clip-reuse questions (2026-12-12)

- **"Like this?":** after you answer a "where do you want it?" question, the phone gets a rough sketch of the new song's part next to your master drawn the same way. Both are made in about 6 s with no Premiere and no generated video. The sketch shows only what the plan holds:
  - the cuts;
  - the words on screen;
  - the shaking word hits;
  - labels for the impact sounds.
  Masks, fonts and effects are left to Premiere. The phone opens on the new sketch, and one tap shows your edit.
- **Fix with a note:** the note goes to the AI. It may only move, add or remove the impacts you used and choose or spell the words. Live with Claude on the benchmark:
  - "move the shake one beat later" moved all 4 shake hits to 18.88, 21.97, 25.04 and 28.13 s and sent a new sketch ("Like this now?").
  - "show RATHER too and move the shake one beat later" found RATHER already shown and only moved the hits. Only real changes are saved.
  - "add a glow on every word and a zoom transition" was refused: those are new effects your master doesn't use, and nothing changed.
  - Without the AI, the "where do you want it?" questions open again with your note on them.
  The test answers were removed afterwards, so the benchmark has no saved places.
- **Fixed along the way:** the AI's answer formats were refused by the API (400) because their objects weren't closed. Every schema is now closed before it is sent; this also affects the word-choice and supervisor calls. Re-asking a question under the same id (for example after "Decide later") no longer picks up its old answer.
- **"Use this clip again?":** for each video clip your master uses that isn't from the shoot (a Snapchat clip, b-roll), each new song asks: use the same clip, use this song's footage there (in sync with the song), or leave it out. The phone plays the clip. Answers become footage-mapping overrides for the next Make. Stills, sounds and performance clips aren't asked about. The benchmark master has no such clip, so the phone screen was checked with a TEST question, which was withdrawn afterwards.

## "Watch timeline" and typed "Something's wrong" fixes (2026-12-12)

Asked for: a phone button that pauses the work and plays the timeline being worked on (any of the run's timelines),
and a "Something's wrong" where the editor types what's wrong and the AI fixes it.

- **Watch timeline** (live view): the phone sends `watchTimeline`; the Bridge writes `.backend/watch/requests/<id>.json`.
  During a run the panel pauses at the next step boundary (never mid-click; run.json `paused`, the phone shows
  "RUN PAUSED", the supervisor does not call it a stall), exports the picked timeline with Premiere's own encoder and
  asks a `watch_progress` question with the video. "Looks good, keep going" resumes; a typed note becomes fixes. With
  no run on it works the same without the pause (the last run's timeline). With more than one timeline (the run's
  sequence and its nests, listed in run.json `sequences` and sent with each live frame) the phone asks which one.
- **Typed fixes** (backend `fixes.py`): the AI reads the note, the picture the editor saw and the run's steps and may
  only pick: retype a word, put a word back at the editor's size, redo a step, move impacts/words (placement_fix),
  skip, restart the Bridge, stop. Never a new effect, and never a mask already made (a second mask). The supervisor
  does skip/restart/stop; word and step fixes go to the panel (`uiassist/fixes/<id>.json`), which redoes those steps
  before the run ends, or after a run in a short pass of only those steps. What StyleCut says back shows on the phone.
- Live (Anthropic, run 22's steps): "HOMELESS should say HOMIES" → retype step 11; "RATHER is too big and cut off" →
  both RATHERs back at the editor's size; "add a glow" → refused (new effect); "the second mask is on the couch" →
  refused (mask already made), with what to do in Premiere.
- Simulator: Watch timeline reached the Mac and the video question opened on its own; a typed shout went phone →
  supervisor → AI → fix file, and the reply showed on the live view. The Premiere panel must be reloaded to serve
  watch requests and make the fixes (the running panel has the old code).
