# Implementation Plan, Risk Register, Testing Strategy

## Phase status

| # | Phase | Status | Where |
|---|---|---|---|
| 1 | Technical validation (desk research) | **Done** (API facts from official declarations/docs) | `docs/CAPABILITIES.md` |
| 1b | Technical validation (live, on Mac) | **Next** | `docs/VALIDATION.md` |
| 2 | Shared data model | **Done** | `schemas/`, `backend/stylecut/production.py` |
| 3 | iPhone app | **Builds in CI**; device testing next — verify audio routing first (risk R1) | `apple/Remote`, `apple/StyleCutKit` |
| 4 | Mac Bridge | **Builds in CI**; not run yet | `apple/Bridge` |
| 5 | Premiere foundation (panel, import, bins, identity) | **Built**, fake-tested | `premiere/` |
| 6 | Learning Session foundation | **Built**, fake-tested | `premiere/src/learning.js`, `backend/stylecut/learning.py` |
| 7 | Specialized tools investigation | Desk-done; live probe in VALIDATION §C | |
| 8 | Experiment tracking | **Done** (backend), tested | `backend/stylecut/learning.py` |
| 9 | Technique library | **Done** (backend + panel UI) | `techniques.py`, panel "Techniques" |
| 10 | Reference analysis, Blueprint, Style Profile | **Done** | `blueprint.py` |
| 11 | Footage mapping | **Done** | `mapping.py`, panel "Mapping" |
| 12 | Music & performance analysis | **Done** (synthetic tests) — validate on real songs/takes | `music.py`, `sync.py` |
| 13 | Timeline generation | **Built**, fake-tested | `premiere/src/generator.js`, `plan.py` |
| 14 | Batch generation | **Built** (sequential, cancellable, per-song report) | panel "Replicate" |
| 19 | **Teach once, replicate the session** (user's essential workflow, 2026-12-02; top priority) | **Started**: session capture in the Bridge (step 1) | see section below |
| 15 | End-to-end with real media | Pending hardware | |
| 16 | UI assist (Object Mask + speed via on-screen automation) | **Built**: attribution (backend, tested), geometry + messages (StyleCutKit, tested in CI), Bridge runner + settings (builds in CI), panel round trip with API verification (tested vs fake Bridge). **Not run against real Premiere** — VALIDATION §G | `StyleCutKit/UIAssist.swift`, `apple/Bridge/UIAssist/`, `premiere/src/uiassist.js` |
| 17 | Advanced Beat Editing Intelligence | **Planned** (future update; not started). Extends existing systems, no rebuild — see section below | `music.py`, `blueprint.py`, `plan.py`, `learning.py`, `techniques.py` |
| 18 | Next-sprint enhancements (correction learning, footage intelligence, comparison, confidence, multiple profiles, QC, preview, history, non-destructive organisation) | **Planned** — backlog below, extends existing systems | see section below |

## Recommended order on the Mac (laptop session)

1. Run backend tests, run `npm test` in `premiere/`.
2. Work through `docs/VALIDATION.md` A–F with real Premiere; fix discrepancies; write `VALIDATION_RESULTS.md`.
3. **iOS audio-routing prototype** (R1): a 1-screen app that plays a local file through AirPods with
   `.playAndRecord + .allowBluetoothA2DP` while recording video+mic with `AVAssetWriter`; log route and
   host times. Verify mic = built-in, output = AirPods, sync offset matches `sync_take`.
4. StyleCut Bridge: listener + pairing + transfer + manifest merge (spec in `PROTOCOL.md`); launch backend.
5. StyleCut Remote: production/matrix UI, recorder from the prototype, transfer queue, AirDrop export.
6. Full end-to-end with a real 2-song × 2-angle production.
7. UI assist (phase 16 below), developed with Claude driving Premiere via computer use in the laptop session.

## Phase 19 — Teach once, replicate the session (top priority, 2026-12-02)

**The user's workflow (the product):**
1. **Import** only the first song's takes from the phone.
2. **Edit one video** the user's way (effects, clips, pictures, keying, Lumetri, nests…) while StyleCut captures
   everything, and **mark what is reused** in every video (intro, certain effects, overlays).
3. **Replicate:** StyleCut builds every other song/take from that session unattended. Questions go to the iPhone as
   notifications (approve / choose / skip), so nobody babysits.
4. **Review on the phone:** watch each finished edit, ask for changes per edit.
5. **Approve export:** each edit is exported to a folder on the Mac.

Every session is unique (chroma key, Lumetri to help the key, flattening, masks), so StyleCut learns from *this*
session's master edit, never from a library of past clips, and never generates content.

**Capture everything the editor did (Learning Session v2).** Three streams on one clock (wall time, same Mac):
| Stream | Source | Tells |
|---|---|---|
| Project snapshots + Premiere events | panel (exists) | **what** changed, exactly (clips, effects, params, keyframes, nests) |
| Screen video of Premiere's windows | Bridge, ScreenCaptureKit (`SCStream` + `SCRecordingOutput`), Premiere windows only, ~10 fps | what the editor saw; frames for steps the API cannot read (masks, brush, baked renders) |
| Input log: clicks, drags, scrolls, keys, with the UI element under the pointer (Accessibility: role, title — menu items, buttons, panel names) and the frontmost window | Bridge, global event monitors, **only while Premiere is frontmost** | **how**: which tool, menu, shortcut, where |
Plus the saved project file at the end (transitions, mask ownership).

Then, per change seen in the snapshots, StyleCut finds the input/video around it ("how") and classifies it:
- **API-repeatable** (most): rebuilt through the API with the user's exact settings.
- **UI-only** (Object Mask, speed, Type-tool words, tracked masks…): the recorded click sequence becomes a Bridge
  recipe; known recipes are built in, unknown ones are replayed from the recording (or by Claude computer use, opt-in),
  each followed by a screen/API check.
- **Not visible in the file** (render-and-replace, baked effects): flagged, with the recorded steps before it.

**Simple panel (minimal buttons):** one screen per stage — *Import first song* · *Start teaching* (records) ·
*Mark reused* (select clips/bin, or "everything in the StyleCut Reuse bin") · *Replicate session* · status. Everything
else (diagnostics, techniques, mapping…) moves behind "Advanced".

**Build order:** (1) Bridge session capture (video + input log + AX element), started/stopped with the Learning
Session — **done**; (2) backend alignment: each snapshot diff ↔ the input and frames around it, an
"actions" timeline per session — **done**; (3) recipes from recordings for UI-only steps + replay with verification —
**done** (menu/shortcut/typing/label-click/picture-click steps; verified live with a clip label; see below);
(4) simple panel flow + reuse marking; (5) phone approvals/notifications (PLAN #11) and review → export (#10).

**Recipes (step 3, `backend/stylecut/recipes.py`):** each linked or UI-only group of actions becomes a recipe —
`api` (the generator rebuilds it from the snapshot values), `builtin` (Object Mask, Speed/Duration, Type-tool words:
StyleCut's own verified Bridge actions) or `replay` (anything else done only through Premiere's UI). Undone work is
marked abandoned (Undo pops the last recipe). The clip a UI-only recipe was done to comes from the panel's 1 s
selection check (27.0 sends no SELECTION_CHANGED) or a Timeline click on a uniquely named clip. Replay recipes ride
blueprint slot → plan placement → generator `uiAssist` (`action: "replay"`) → panel `replayStep` → Bridge `replay`.
Checks: an API-visible recipe must change the clip's track again; a UI-only one must have run every step and changed
the screen, then the user confirms it on the phone (`review: true`). Never replayed: Esc, quit/close/save/export,
drags (rebuilt from the values they set), clicks on no label outside the picture.
Object Mask tracking (done 2026-12-02 night): after making a mask the Bridge clicks the Tracker row's ◀ / ◀▶ / ▶
button of the newest mask (found by its icons right of the "Tracker" word), waits out Premiere's "Tracking…" window
(never Stop), and calls it tracked only when a new tracking-data file appears in "<project> Masks/" (far larger than
the seed mask). While it tracks it compares the mask's white dotted outline with the person Vision finds; verified =
tracked + outline on a *detected person*; outline only on the foreground subject, or not measured → phone review.
The direction is learned: the recorder names which Tracker button a click hit, the recipe is `builtin object_mask`
with `tracking`, and blueprint → plan → generator pass it on (else the user's habit; else "both" when the saved
reference mask is tracked, read from its Tracker value + .prmf sizes).
Phone review loop (done 2026-12-02 late, docs/PROTOCOL.md §4): the panel asks the iPhone through the Bridge —
confirm a result, tap the performer, pick an option, watch an edit. Masks the Bridge cannot place or verify become a
tap_subject question with the Program Monitor frame (or a confirm with the mask picture); a tapped point re-makes the
mask at that point and tracks it. Remote app: "Questions from Premiere" list with badge, item screen (picture/video,
tap marker, note, buttons), local notifications, `stylecut://pair` link.
Done 2026-12-03 (night): song track in takes (PROTOCOL §5); watch and approve → export to `<production>/Exports`
(PROTOCOL §4); guided angle-first shoot (setup N of M, progress, "move the camera" step).
Next: live checks of the export API and of 2-track takes in the generator (see VALIDATION_RESULTS, 2026-12-03);
real-iPhone pass; push notifications (APNs key from the user); then docs/REQUIREMENTS_2026-12.md in its order —
replication modes (Strict / Adaptive / variations) and the Creative Decision Record first.

## Phase 16 — UI assist: reproduce what the API cannot (Object Mask, speed)

**Why:** Premiere's UXP API can only *detect* an Object Mask (`hasObjectMask`) and cannot *set* clip speed.
Adobe documents Object Mask as "one click on the subject in the Program Monitor, then Track", so a
targeted, screen-reading automation can reproduce it. Blind record-and-replay of clicks is rejected:
positions break when panels move, footage differs per song, and it would replay abandoned experiments.

**Approach (in priority order):**
1. **Local screen reading — default, built into the Bridge.** Screenshot Premiere's window
   (ScreenCaptureKit), locate targets with Apple's on-device Vision framework (text recognition for panel
   tabs and buttons such as "Program" and "Track"; image matching for icons), and post clicks/keys with
   `CGEvent` (needs macOS Accessibility permission). No cloud, no per-run cost, deterministic.
2. **Claude computer use — optional, off by default.** For when local reading cannot find a target or the
   subject is ambiguous. Explicit opt-in in Bridge settings, clearly labelled as a cloud AI service with
   per-run cost (spec requires no mandatory cloud AI).
3. **Claude computer use in laptop sessions — development tool only.** Used to build, debug and validate
   phases 1–2 and the `docs/VALIDATION.md` checklist; not a product feature.

**Object Mask flow (per generated clip that needs a mask):**
1. Panel: generation plan marks clips needing a mask (from the Learning Session, see "Learning" below);
   the panel moves the playhead to the clip and selects it through the API, then asks the Bridge to act
   (file/HTTP message via the backend).
2. Bridge: bring Premiere to the front; find the Program Monitor's video area on screen (handle
   letterboxing and monitor zoom); select the Object Mask tool via its keyboard shortcut.
3. Click the subject at the position from `video.analyze` (face → motion → default), converted from
   normalised frame coordinates to screen coordinates.
4. Click/press Track; wait for tracking to finish (progress indicator disappears or a timeout).
5. **Verify through the API:** `ObjectMaskUtils.hasObjectMask(sequence)` must become true, and a fresh
   snapshot must show the clip's components changed. If not: undo, stop, report "do this one manually".
6. Report each clip as automated / failed / skipped in the generation report.

**Speed flow:** select the clip via the API → Speed/Duration shortcut (Cmd-R) → read the dialog with
on-device text recognition → type the value → confirm → verify with `getSpeed()`.

**Learning:** during a Learning Session the Bridge logs (with screen-recording + accessibility consent)
clicks inside the Program Monitor and the active tool, joined with the panel's selected clip and playhead
at that moment. This fills the API gap "which clip got the Object Mask, and on what", and lets the
Blueprint mark mask slots. Logged only while a session is recording; local files only.

**Safety rules:** never act on the reference sequence (assert sequence id before every step); stop on any
unexpected dialog or unrecognised screen; the user is told to keep hands off while it runs and can abort
with Esc; every step is a normal Premiere edit and can be undone.

**Acceptance:** on a 2-song test, Object Masks are applied to the right clips on the performer, verified via
`hasObjectMask`; deliberately moved/resized panels still work; failures are reported, never silent.

## Phase 17 (future) — Advanced Beat Editing Intelligence

_Requested 2026-12-01 as a note for a future update; not scheduled. Extend what exists; do not rebuild._

**Goal.** Learn *how this editor relates editing decisions to musical events*, not just BPM or the reference's
timestamps, and reproduce that relationship on a new song analysed on its own. Example: a flash on a snare hit in
the reference lands on the equivalent accent in the target song, not at the same time.

**What to learn** (from the final reference and the Learning Session):
- Which musical event each cut sits on: downbeat, beat, bar or phrase boundary, kick, snare, bass hit, other strong
  accents. Also where a cut sits on none of them.
- Which effects, transitions, flashes, zooms, glitches and keyframe animations are synced to which kind of event.
- Cut rate per section, and how pace changes through buildups, verses, choruses, breakdowns and outros.
- Intentional holds: strong events *without* a cut, held across bars/phrases.
- Signed timing offset: cutting slightly early or late, deliberate off-beat and syncopated cuts. Preserve these;
  never "correct" them onto the grid.
- Shot length relative to bars and phrases (e.g. "holds 2 bars in verses, 1 beat in the last chorus bar").

**Where it fits (what Version 2 already has):**
| Existing | Already there | Extension |
|---|---|---|
| `music.py` | beats, downbeats (+confidence), onsets, RMS energy, novelty sections, refined tempo, user corrections | an **event layer**: onset classification (kick / snare / bass / other accent via band energy + spectral shape), accent strength, phrase boundaries, buildup detection (energy/density slope); confidence per event; user add/move/delete of events, persisted like section corrections |
| `blueprint.py` slot anchors | `absSec`, `songSec`, section label/occurrence, `beatInSection`, `globalBeat` | per cut and per effect/keyframe: **nearest event type + signed offset (beats and ms)**, position in bar/phrase, "on event" / "hold" / "syncopated" |
| Style Profile | `cutsOnBeatShare`, shot length by section, cuts/min | event-type histogram per section, offset distribution, hold rate on strong accents, pace curve across sections |
| `learning.py` history/experiments | timed effect/param/keyframe changes, kept vs abandoned | link kept decisions to the event under the playhead or clip/keyframe time, so "tried a flash on snares, kept it on chorus snares only" is learnable |
| `techniques.py` | effect chains, reproducibility, approve/reject | **event-triggered techniques** (e.g. "flash on snare in chorus, 2 frames before") with confidence and approve/reject like today |
| `plan.py` anchor mapping | section + `beatInSection` → global beat → time-scale fallback | first try **event-equivalence**: same section role, same event type, nearest by bar position and strength; then the existing fallbacks. Report the method and confidence per placement |
| Panel Music / Mapping / Replicate | section label editing, plan review | show detected events with confidence on a song strip; manual event edits; per-placement "matched snare at 1:02.3 (medium)" with override |

**Principles.** Keep intentional decisions (holds, off-beat cuts) as first-class choices, not noise. Show
confidence for every detected event and every match. Let the user correct events and matches. Everything stays
alongside the Blueprint, Style Profile, Learning Session and Music Analysis, as added fields and versions with no
breaking schema changes.

**Known limits from live validation (Premiere 27.0)** that shape this: transitions cannot be read through the API
(type and position come back empty), so "transition on accent" can only be learned from bookmarks or hand-marked
slots. Keyframe times are media-relative, so map them through the clip's in point before relating them to song
time. Object Mask presence only. Speed has no setter. Real songs are needed for event-detection accuracy; the
synthetic demo gives every section the same loudness.

**First step when this starts:** inspect the current `music.py` / `blueprint.py` / `plan.py` outputs on a real
reference, measure how far plain beat/downbeat anchors already explain the cuts, and add only what the gap needs.

## Phase 18 (next sprint) — Enhancement backlog

_Requested 2026-12-01 for the next sprint; does not interrupt current validation. Inspect what exists first, reuse
data models and services, extend rather than rebuild. Priorities: reliability, non-destructive editing,
transparency, learning from the editor's actual decisions. Goal: StyleCut edits more like the user every time._

| # | Feature | Already in Version 2 | To add |
|---|---|---|---|
| 1 | **Correction learning** — learn from edits to generated sequences (moved cuts, removed effects, replaced shots, timing and zoom changes); spot repeated corrections; adapt the Style Profile; separate intentional from accidental changes | Learning Session recorder + snapshot diff + experiments (`learning.js`, `snapshot.py`, `learning.py`); generated sequences tagged `stylecut.role=generated` + `planId` | "Correction Session" = Learning Session on a generated sequence, diffed against its **plan** (not just the previous snapshot); correction records (slot, kind, before/after, kept?); aggregation across generations → Style Profile deltas with evidence counts; quick reverts and settled-but-reverted changes marked low weight (likely accidental) |
| 2 | **Footage intelligence** — shot type (close/wide), camera movement, motion intensity, subject position, scene changes; blurry/unusable/near-duplicate detection; prefer shots like the reference's; manual override; never auto-reuse song-specific performance footage across songs | `video.py`: scene cuts, black spans, decode errors, motion mean/p90, subject via face cascade/motion; `mapping.py` maps by song/angle/preferred take with user overrides; plan rule "target song's own takes" | shot-scale estimate (face height / frame), camera-move estimate (global motion), sharpness (Laplacian variance), perceptual hash for similarity; per-slot reference shot descriptor → rank candidate takes/segments; keep the song-specific rule as a hard constraint with an explicit warning |
| 3 | **Reference vs generated comparison** — clip choice, timing, effects, transitions, musical sync; reproduced vs missing/unsupported; where style deviated | Blueprint slots ↔ plan placements share `slotId`; generator report (placed / failed / unsupported / uiAssist); snapshot reader | compare view: snapshot the generated sequence, join to Blueprint by `slotId`, per-slot diff (angle, duration in beats, effect chain, params, section/beat anchor) + summary scores; transitions shown as "not readable" (27.0 API limit) |
| 4 | **Confidence-based editing** — confidence for footage matching, beat detection, musical-event matching, effect reproduction, Object Mask reproduction, timeline reconstruction; low confidence → flagged for review, never silent | per-placement `confidence` + method in `plan.py`, mapping confidence, downbeat confidence, plan `manual_review`, generator `unsupported` list | one confidence vocabulary across all of them; placement-verification result (`placeRange` method) feeds timeline confidence; review queue in the panel; generation can stop at a confidence threshold or mark clips (label colour / marker) for review |
| 5 | **Multiple style profiles** — e.g. Aggressive/Glitch, Cinematic, High Energy; each with its own patterns, techniques, rhythm and look; choose one when generating | Style Profile is versioned with a `profileId`; one Blueprint per reference; technique library | named profiles, each linked to one or more references/Blueprints and its own approved techniques; profile picker in Replicate; plan records `profileId` + version |
| 6 | **Automatic quality control** — black frames, missing media, timeline gaps, unexpected overlaps, audio clipping, sync problems, unintended repeats, failed effects, wrong aspect ratio; report | `video.py` black/decode checks on source media; generator report; snapshot of any sequence | post-generation QC pass: snapshot the generated sequence + checks (gaps/overlaps from item times, repeats by source range, missing media via `getMediaFilePath`, effect chain vs plan, frame size vs requested aspect, offset/lip-sync vs plan, audio peak via backend on the song + clip gains); report card per sequence, linked from Generated |
| 7 | **Generation preview** — clip order, angles, cut times, effects/transitions, beat sync, footage choices; approve or adjust before building | "Review Plans" step and plan JSON; Mapping view with per-slot take overrides | visual plan strip (song waveform + sections + beat grid + planned clips/effects) in the panel; edits write back to the plan (override, nudge to beat/event, drop effect) before Generate |
| 8 | **Generation history and improvement tracking** — which Profile and Blueprint each generation used, what the user changed, how later generations improved; compare generations | plans stored in `Metadata/Plans`, Blueprint/Profile versions, generated-sequence properties | generation records (plan, blueprint/profile versions, sequence id, QC report, correction summary); history view + generation-to-generation compare (reuses #3) |
| 9 | **Non-destructive generation and project organisation** — one project per production; reference untouched; separate editable sequence per song; never append onto the reference; never overwrite generated sequences; versions v1, v2, v3…; regenerate one song alone; bins such as Reference Edits / StyleCut Generated / Final Edits; record Blueprint + Profile per generation; optional master compilation with configurable gaps (default ≈5 s); deleting generated sequences never deletes footage or shared media | reference only cloned (`createCloneAction`), never written; bins `Reference Sequences` / `Generated Sequences` created at import; per-song generation; `<Song> - StyleCut` naming; properties `stylecut.role/planId/referenceSequenceId` | **live finding: the clone lands at the project root**, so move it into the generated bin; version suffix ` v<n>` from existing generated sequences (never reuse a name); bin names configurable (`Reference Edits`, `StyleCut Generated`, `Final Edits`); write Blueprint + Profile ids/versions to sequence properties; master compilation as a new sequence that nests (or copies) each generated song with a configurable gap; cleanup only ever removes sequences tagged `stylecut.role=generated`, never project items for media |
| 10 | **Batch export & custom export settings** — export each generated song as its own file plus an optional compilation (gap default 5 s); selected songs or the whole production; organised filenames (production + song); destination folder; per-export and overall progress; keep going when one fails; final report; retry failed exports; never overwrite without confirmation; never silently change settings or lower quality; full settings control (format, preset, resolution, frame rate, bitrate, hardware/software encoding, audio format/sample rate/bitrate, max render quality, max bit depth, range, captions, metadata); one preset for all with remembered defaults **and** per-song overrides; prefer Premiere's native Export UI if it can be opened, otherwise a StyleCut settings UI built on supported export functionality and presets | Generated sequences tagged `stylecut.role=generated` (selection list); per-song generation + report pattern (Replicate); live probe: `OperationCompleteEvent.EXPORT_MEDIA_COMPLETE` exists in 27.0; master compilation planned in #9; QC planned in #6 | **Investigate first (do not invent):** in the 27.0 `@adobe/premierepro` declarations and Adobe Media Encoder docs, check whether the native Export dialog can be opened from UXP; whether sequences can be exported directly and/or queued to Media Encoder (an encoder/export-manager API is expected but **not yet verified**); whether `.epr` presets can be loaded and reused, and which settings can be set without a preset; whether progress, completion and errors can be monitored (events); how per-export overrides work (likely one preset file per distinct setting set). Then: export queue model (song, sequence id, preset/overrides, path, status, error, retries); pre-export readiness check reusing QC (#6) and `completeness.unreadable`; filename template + collision check; settings UI that shows exactly what will be used; compilation via the #9 master sequence. Live validation section for export when built |
| 11 | **Remote monitoring & unattended production mode** — iPhone dashboard (production, songs, batch and per-song status, current operation, done/remaining/failed, ETA only when reliable, export progress, Mac + Premiere status, activity history); remote approvals with previews/alternatives (approve, reject, choose alternative, defer); remote controls (start, pause, resume, safe cancel, priorities, retry, approve, authorise exports, review videos); unattended mode that auto-handles high-confidence decisions, flags the rest, keeps working on other songs, runs QC, queues review and exports, notifies; notifications with preferences; secure access from cellular/other networks; reliable background processing and recovery; persistent, auditable job system integrated with Remote, Bridge, panel, production data, batch generation and export | **Remote ⇄ Bridge link:** QR/8-word pairing, secret in the Keychain, TLS-PSK, Bonjour discovery, framed JSON + chunk protocol with resumable transfers (`docs/PROTOCOL.md` §1) — **local network only**. **Jobs:** backend `JobManager` (queued/running/succeeded/failed/cancelled, progress, cancel) over HTTP + file queue — **in memory, lost on restart**. Panel batch generation is sequential and cancellable with a per-song report; Learning Session recovery after panel reload works live. Bridge launches/stops the backend (fixed today). Confidence/QC/export/organisation planned in #4/#6/#10/#9 | **Investigate first (do not overclaim):** (a) **who runs the work**: generation runs *inside the Premiere panel* (UXP); confirm whether panel timers/file-queue polling keep running when Premiere is in the background, hidden, or under App Nap, and how long; whether Premiere can be relaunched and the project + panel reopened automatically after a crash or restart (if not, say so and ask the user to reopen). (b) **sleep**: Bridge holds a power assertion only while jobs are active (lid-closed behaviour depends on power/display; document it). (c) **remote connectivity options**, with costs and privacy: user-run mesh VPN (e.g. Tailscale/WireGuard: no public exposure, free tier, third-party coordination server sees metadata only); a small relay (e.g. a hosted server or CloudKit: costs, sees encrypted messages only if end-to-end encrypted); no inbound port forwarding by default. Keep the existing pairing secret as the device identity and add per-action authorisation + session tokens; footage never leaves the Mac (previews are small, generated on demand, end-to-end encrypted). (d) **notifications**: APNs needs the developer team's key and something to send from; the Bridge can send to APNs directly (no relay) or use the relay from (c). Then build: a **persistent job/decision store** in the production folder (append-only log + state, survives crashes, auditable: who/what/when, local or remote), job states incl. `waiting_for_approval`/`paused`/`deferred`; panel and backend execute steps idempotently and checkpoint after each Premiere transaction (pause/cancel only between transactions, so sequences are never half-written silently); Bridge = hub that relays status/approvals between phone and panel; Remote dashboard + approvals + notifications; reconnect = resync from the store. **Object Mask approvals (user request 2026-12-01):** when the UI assist reaches an Object Mask, the Bridge grabs the Program Monitor frame, boxes the people Vision finds, and sends a small preview to the phone. The user taps who to mask (or "skip" / "do it later"); the Bridge clicks that person and sends back a confirmation frame with the mask, which the user approves or redoes. While waiting, generation keeps going on other clips and songs. Constraint: clicking and screen capture need a logged-in, unlocked Mac with Premiere in front, so unattended mode means "Mac left unlocked and awake" (state it, offer a dedicated Mac or user account, and dim the display) |

**Suggested order (dependencies):** 9 (organisation/versioning: everything else records against generations) →
4 (shared confidence model) → 6 (QC) and 3 (comparison), which share the snapshot-join code → 10 (batch export:
needs 9's compilation and 6's readiness check; its API investigation can start any time) → 7 (preview) →
8 (history) → 11 (remote/unattended: needs the persistent job store, 4's confidence for auto-decisions, 6, 9 and
10; its connectivity/background investigation can start early) → 2 (footage intelligence) → 5 (multiple profiles) → 1 (correction learning, needs 3 + 8 + many
generations). Phase 17 (beat intelligence) plugs into 4, 7 and 3.

## Risk register

| ID | Risk | Likelihood | Impact | Mitigation / status |
|---|---|---|---|---|
| R1 | iOS routes mic to AirPods (HFP) or drops A2DP when recording starts | Medium | High | Use `.allowBluetoothA2DP` only, configure session manually (`automaticallyConfiguresApplicationAudioSession=false`), prototype first; fallback: wired/USB-C earphones or speaker playback with lower volume |
| R2 | Reported Bluetooth output latency is inaccurate | High | Medium | Signal-based sync on mic audio (built, tested), calibration routine, manual offset; disagreements never auto-applied |
| R3 | Mic hears no music with AirPods → signal sync weak | High | Medium | Metadata clocks become primary; confidence shown; manual nudge in panel; optional "slate": play 1 s of the song through the phone speaker at take start |
| R4 | UXP blocks `http://127.0.0.1` | **Happened** (macOS) | Low | File queue is the macOS transport (0.1 s polling); optional HTTPS with a locally trusted cert later |
| R5 | Keyframe time base differs from assumption | Medium | Medium | Generator handles sequence- and media-relative times; confirm in VALIDATION §C |
| R6 | Overwrite edit ignores project-item in/out | Low | High | Validate §F; fallback: overwrite whole clip then `createSetInPointAction/createSetEndAction` on the track item |
| R7 | Clone+empty leaves reference effects on clone tracks (e.g. track-level effects) | Low | Medium | Validate §F; alternative: `createSequence` + preset |
| R8 | Snapshot of large sequences too slow | Medium | Medium | Measure §C; diff-only param reads; longer interval |
| R9 | Clip matching ambiguity (same media many times, razor splits) | Medium | Low | Cost-based matching on source overlap; splits show as add + trim; confidence labelled |
| R10 | Section labelling wrong on real songs | High | Medium | Labels are estimates, user corrections in panel (persisted across re-analysis); beat-mapping fallback |
| R11 | Object Mask / masks not reproducible | Certain | Medium | Documented; listed as unsupported; user recreates; bookmarks for context |
| R12 | Speed changes not reproducible (no setter) | Certain | Low | Reported per clip |
| R13 | iOS background suspension interrupts transfers | High | Low | Resumable chunked protocol, persisted queue |
| R14 | Premiere API changes between versions | Medium | Medium | Capability probe at session start; pinned `@adobe/premierepro` types; guarded calls |
| R15 | UI assist breaks after Premiere UI updates or misses the subject | Medium | Medium | Locate targets by text/icons, not coordinates; verify every step via the API; stop and report instead of guessing; optional Claude computer-use fallback |

## Testing strategy

| Layer | How | Status |
|---|---|---|
| Schema & production model | pytest: dynamic sizes (1×1 … 30×3), add/remove/rename/reorder, destructive-op confirmation, integrity, round-trip validation | ✅ |
| Music analysis | pytest on synthetic songs with known tempo/bars/structure | ✅ |
| Video analysis + reframing | pytest with FFmpeg-generated clips (black lead-in, cuts, moving subject); reframe geometry (cover, clamp, subject centring) | ✅ |
| Sync | pytest with simulated room capture (reverb, high-pass, noise), silent-mic case, decision rules | ✅ |
| Learning Session | pytest on synthetic snapshot sequences incl. the spec's experiment scenario | ✅ |
| Blueprint → mapping → plan | pytest: retiming to a different tempo/structure, lip-sync, shared reuse, missing footage, cross-song restriction | ✅ |
| Job server | pytest over HTTP + file queue with FFmpeg-encoded media | ✅ |
| Panel modules | `node --test premiere/test` against the in-memory Premiere fake + real backend | ✅ |
| Panel on real Premiere | `docs/VALIDATION.md` checklist | ⏳ Mac |
| iOS / Bridge | XCTest for model/protocol code; device tests for capture/routing; loopback transfer tests with fault injection (drop connection mid-chunk, corrupt chunk, duplicate offer) | ⏳ Mac |
| End-to-end | spec §26 final test with real songs | ⏳ |
