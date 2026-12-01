# Live Validation Results

> **Session note (2026-12-01, cloud session):** this session had shell access to the Mac but **no computer-use
> (screen control) tools**, so it could not drive Premiere's UI. Section B was finished from the saved project
> file. The reference edit and sections C–H still need a session with computer use turned on.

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

## Backend / apps on the Mac

- Backend: 37/37 pytest pass (needed `pytest<9`: pytest 9.2 crashes on Python 3.10.0).
- Panel test (`npm test`, Node 26): pass.
- StyleCut Bridge builds (Xcode 16.2) and runs ad-hoc signed; launches the backend.
