# StyleCut — Handoff Notes

_Living document. Updated at every milestone. Read this first when picking the project up on the Mac._

## Where things stand

| Area | State | Verified how |
|---|---|---|
| Shared data model (`schemas/stylecut.schema.json`) | Done (v1) | Validated by backend tests |
| Backend: production management (`backend/stylecut/production.py`) | Done | `pytest` |
| Backend: music analysis (tempo, beats, downbeats, sections) | Done | `pytest`, synthetic audio |
| Backend: performance sync (song ↔ take offset, drift, decision rules) | Done | `pytest`, simulated room audio |
| Backend: snapshot diff / Learning Session analysis / experiments | Done | `pytest` (synthetic sessions + end-to-end) |
| Backend: techniques, blueprint, style profile, mapping, generation plan | Done | `pytest` (synthetic sessions + end-to-end) |
| Backend: local job server (HTTP 127.0.0.1 + file-queue fallback) | Done | `pytest` (synthetic sessions + end-to-end) |
| Premiere UXP panel (`premiere/`) | Not started | Needs real Premiere |
| iOS app (StyleCut Remote) | Not started | Needs Xcode + iPhone |
| Mac app (StyleCut Bridge) | Not started | Needs Xcode |

## What was verified about Premiere's API (no guessing)

Source: the official TypeScript declarations `@adobe/premierepro@27.0.0` (npm), plus Adobe's
UXP manifest docs. Key facts that shape the design:

- **Object Mask:** the only API is `ObjectMaskUtils.hasObjectMask(projectOrSequence) → boolean`.
  Mask shape, which clip, tracking, and brush history are **not exposed**. StyleCut records presence
  only and tells the user masks must be recreated manually.
- **Events:** `ProjectEvent` (OPENED, CLOSED, DIRTY, ACTIVATED, PROJECT_ITEM_SELECTION_CHANGED),
  `SequenceEvent` (ACTIVATED, CLOSED, SELECTION_CHANGED), `VideoTrackEvent`/`AudioTrackEvent`
  (TRACK_CHANGED, INFO_CHANGED, LOCK_CHANGED), `OperationCompleteEvent` (EFFECT_DROP_COMPLETE,
  EFFECT_DRAG_OVER, IMPORT_MEDIA_COMPLETE, …). **No undo/redo events, no "parameter changed" event.**
  → Learning Session = listen to TRACK_CHANGED etc. as triggers, take project-state snapshots, diff them.
- **Track items have no persistent GUID.** StyleCut assigns its own clip refs by matching snapshots.
- **Readable per clip:** start/end/in/out, speed (read-only — there is no setter), disabled, adjustment-layer
  flag, project item, component chain → components (matchName, displayName) → params (value at time,
  keyframe times, interpolation).
- **Writable:** create sequence, overwrite/insert project item at time+track, set clip start/end/in/out,
  append/insert/remove components (`VideoFilterFactory.createComponent(matchName)`), set param values and
  keyframes, add/remove transitions (`TransitionFactory.createVideoTransition(matchName)`), markers,
  sequence clone (`Sequence.createCloneAction`), project/sequence `Properties` (persistent key/values),
  XMP/project metadata on project items. All edits go through
  `project.lockedAccess(() => project.executeTransaction(compound => …))`.
- **Transitions:** can be listed via `getTrackItems(TrackItemType.TRANSITION, …)` (to validate live:
  what fields they return) and added/removed, but their settings cannot be read.
- **Speed changes cannot be reproduced** (no setter) → reported as manual work.

## Run the backend (Mac)

```bash
brew install ffmpeg python@3.12
cd backend
python3 -m venv ../.venv && source ../.venv/bin/activate
pip install -e '.[test]'
pytest -q                       # all tests should pass
stylecut-backend serve          # 127.0.0.1:47820, writes ~/StyleCut/.backend/server.json
```

## Next steps (in order)

See `docs/PLAN.md` once written. Short version:
1. Finish backend tests for the editing-analysis pipeline.
2. Premiere UXP panel: capability probe → snapshot extractor → Learning Session recorder →
   import → generation executor. **Validate in real Premiere** with the checklist in `docs/VALIDATION.md`.
3. Mac Bridge + iOS Remote (Xcode). Transfer protocol spec in `docs/PROTOCOL.md`.
