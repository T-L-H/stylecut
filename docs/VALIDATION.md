# Live Validation Checklist (Premiere Pro + Mac)

Everything in `premiere/` is written against the verified 27.0 API declarations and passes an
end-to-end test against an in-memory fake (`premiere/test/`). The fake is **not** evidence of real
behaviour. Work through this list on the Mac with real Premiere and record results in
`docs/VALIDATION_RESULTS.md` (create it). Fix code where reality differs.

## Setup

1. Install: Premiere Pro 2026, **UXP Developer Tool (UDT)**, Python 3.11+, FFmpeg (`brew install ffmpeg`).
2. Premiere → Settings → Plugins → **Enable developer mode**, restart Premiere.
3. Backend: `cd backend && python3 -m venv ../.venv && source ../.venv/bin/activate && pip install -e '.[test]' && pytest -q`
4. `stylecut-backend serve` (leave running). Creates `~/StyleCut/.backend/server.json`.
5. UDT → Add Plugin → select `premiere/manifest.json` → Load. Open Window → UXP Plugins → StyleCut.
6. Make a test production without the iPhone app:
   `python premiere/test/make_production.py ~/StyleCut/Productions/Test` (creates empty media files;
   replace them with real clips/WAVs of the same names, keeping paths).

## A. Panel loads and permissions

- [ ] Panel opens; no console errors in UDT → Debug.
- [ ] `require("./src/…")` resolves from `main.js` at plugin root (if not, adjust paths).
- [ ] Install prompt asks for full file-system access.
- [ ] Diagnostics → **Test Backend** says `http`. If it says `file`, localhost is blocked: record it; the
      file queue works but is slower.
- [ ] Diagnostics → **Probe Premiere Capabilities**: copy the JSON into VALIDATION_RESULTS.md.

## B. Import

- [ ] Production → Open… picks the folder; matrix shows songs × angles.
- [ ] Import creates `StyleCut/<Production>/Songs/<Song>/<Angle>`, `Shared/…` bins with the right files.
- [ ] Running Import again imports nothing new.
- [ ] Move a file inside the production folder, update `relativePath`, **Relink Moved Files** relinks it.

## C. Snapshot reading (most important)

Build a small reference: 4–5 clips, one with Gaussian Blur + keyframed Scale, one cross dissolve, a marker.
Use the UDT console:
```js
const P = require("./src/ppro"); const {takeSnapshot} = require("./src/snapshot");
const p = await P.project(); const s = await p.getActiveSequence();
JSON.stringify(await takeSnapshot([s]), null, 1)
```
- [ ] Clip start/end/in/out are correct (compare with timecodes).
- [ ] Component chain lists Motion, Opacity (record their **match names**), and the Blur.
- [ ] Param values come back for numbers, points (Position), colors; note any `readable:false`.
- [ ] Keyframes: list of ticks + values. **Are keyframe ticks sequence-relative or media-relative?** (record)
- [ ] Transitions: does `getTrackItems(TRANSITION)` return the cross dissolve with a match name?
- [ ] `hasObjectMask` is `false`, then `true` after adding an Object Mask to a clip.
- [ ] Add a pen mask on Opacity: what params/values appear? (record)
- [ ] Time a snapshot of a 3-minute edit (~60 clips). If > 2 s, consider reading params only for
      clips whose chain changed (optimisation in `snapshot.js`).

## D. Learning Session

- [ ] Reference → choose song → **Use Active Sequence as Reference**.
- [ ] Learning → Start: red "● Learning" indicator; `Metadata/LearningSessions/<id>/session.json` exists.
- [ ] Add an effect: `events.jsonl` gets `VideoTrackEvent.TRACK_CHANGED` and/or `EFFECT_DROP_COMPLETE`;
      a new snapshot appears ~1.5 s later. **Record which events fire for: add effect, change param,
      remove effect, move clip, trim, Undo.**
- [ ] Pause → edits produce no events. Resume works.
- [ ] Bookmark writes `bookmarks.jsonl`.
- [ ] Close the panel mid-session, reopen: toast says session recovered; Resume continues.
- [ ] Stop → History shows the spec scenario correctly (effect tried & removed = "not in final").
- [ ] Premiere editing never feels blocked (snapshots are async; watch for UI hitching).

## E. Analysis

- [ ] Music → Analyze All; tempo plausible (check half/double), sections sensible; correct a label.
- [ ] Sync → Sync All on real iPhone takes: offsets match what you see on the timeline.
- [ ] Analyze → Blueprint lists every clip with the right role; Object Mask listed as unsupported.
- [ ] Style shows metrics; Techniques lists the effect chains you kept, not the ones you removed.

## F. Generation (the reference must never change)

- [ ] Before: duplicate the project file as a backup.
- [ ] Replicate → Review Plans → Generate for one song.
- [ ] A new sequence "<Song> - StyleCut" exists; the reference is identical (compare snapshot JSON).
- [ ] Clips are on the right tracks/times; lip-sync is correct in the chorus.
- [ ] Effects and keyframes are rebuilt and editable; transitions present.
- [ ] Clone + empty: no stray clips left from the reference.
- [ ] Overwrite: does the take's camera audio land on the muted extra track? Try `aIdx = -1` in
      `generator.js` to see if Premiere skips linked audio; prefer that if it works.
- [ ] Aspect ratio 16:9 from a 9:16 reference: frame changes; transforms flagged for review.
- [ ] Undo (Cmd-Z) removes generation steps one transaction at a time.

## G. UI assist (Object Mask) — the assumptions to confirm

- [ ] Which keyboard shortcut selects the Object Mask tool on your build (Keyboard Shortcuts dialog)? Enter it in
      Bridge → UI Assist.
- [ ] Calibrate with the Program Monitor zoom at **Fit**; a test click at the subject lands on the performer.
- [ ] After the click, what starts tracking? Is there a visible "Track" text label the on-device text recognition
      can find? If not, note the control and adapt `UIAssistRunner.objectMask`.
- [ ] Does adding an Object Mask change anything readable in the clip's snapshot (a component or param)? This
      decides how strong the panel's verification is (`premiere/src/uiassist.js`).
- [ ] Learning: does `hasObjectMask` flip in the same snapshot step as the clip's component change? Check that
      the Blueprint marks the right clip (`objectMask` on the slot).
- [ ] Esc stops the assist; with the reference sequence active the request is refused.
- [ ] Speed: Cmd-R opens Speed/Duration and the typed value is applied (verify with `getSpeed()`).

## H. Lyric text

- [ ] Make a text layer with the Type tool / Essential Graphics. Does its snapshot show a param value
      `{"__text": ..., "uniform": true}`? (If not, note the component/param and adapt `normalizeValue`.)
- [ ] Music → Lyrics → "Time from Premiere transcript" on a real song: save the raw export
      (`Transcript.exportToJSON`) to `docs/samples/` — the parser in `backend/stylecut/lyrics.py` guesses its shape.
- [ ] How many lyric lines come back `low` confidence on a sung track? Fix a few by editing the lyrics or
      importing an `.lrc`; consider a per-line nudge UI if needed.
- [ ] Generate: lyric layers show the target song's line at its sung time, title layers show the new title,
      fonts/animations/effects are identical, the reference text is unchanged.
- [ ] A layer with mixed styling (one word coloured): confirm the warning and what `setText` does.
- [ ] Repeated chorus with "Fill extra sections": duplicated text layers land correctly without overwriting.
