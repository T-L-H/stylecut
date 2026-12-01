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
| 15 | End-to-end with real media | Pending hardware | |
| 16 | UI assist (Object Mask + speed via on-screen automation) | **Built**: attribution (backend, tested), geometry + messages (StyleCutKit, tested in CI), Bridge runner + settings (builds in CI), panel round trip with API verification (tested vs fake Bridge). **Not run against real Premiere** — VALIDATION §G | `StyleCutKit/UIAssist.swift`, `apple/Bridge/UIAssist/`, `premiere/src/uiassist.js` |
| 17 | Advanced Beat Editing Intelligence | **Planned** (future update; not started). Extends existing systems, no rebuild — see section below | `music.py`, `blueprint.py`, `plan.py`, `learning.py`, `techniques.py` |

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
