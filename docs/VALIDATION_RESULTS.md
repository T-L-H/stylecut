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

## Backend / apps on the Mac

- Backend: 37/37 pytest pass (needed `pytest<9`: pytest 9.2 crashes on Python 3.10.0).
- Panel test (`npm test`, Node 26): pass.
- StyleCut Bridge builds (Xcode 16.2) and runs ad-hoc signed; launches the backend.
