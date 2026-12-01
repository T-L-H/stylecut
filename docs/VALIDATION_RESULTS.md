# Live Validation Results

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

## Backend / apps on the Mac

- Backend: 37/37 pytest pass (needed `pytest<9`: pytest 9.2 crashes on Python 3.10.0).
- Panel test (`npm test`, Node 26): pass.
- StyleCut Bridge builds (Xcode 16.2) and runs ad-hoc signed; launches the backend.
