# Implementation Plan, Risk Register, Testing Strategy

## Phase status

| # | Phase | Status | Where |
|---|---|---|---|
| 1 | Technical validation (desk research) | **Done** (API facts from official declarations/docs) | `docs/CAPABILITIES.md` |
| 1b | Technical validation (live, on Mac) | **Next** | `docs/VALIDATION.md` |
| 2 | Shared data model | **Done** | `schemas/`, `backend/stylecut/production.py` |
| 3 | iPhone app | **Written, not compiled** — verify audio routing first (risk R1) | `apple/Remote`, `apple/StyleCutKit` |
| 4 | Mac Bridge | **Written, not compiled** | `apple/Bridge` |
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

## Recommended order on the Mac (laptop session)

1. Run backend tests, run `npm test` in `premiere/`.
2. Work through `docs/VALIDATION.md` A–F with real Premiere; fix discrepancies; write `VALIDATION_RESULTS.md`.
3. **iOS audio-routing prototype** (R1): a 1-screen app that plays a local file through AirPods with
   `.playAndRecord + .allowBluetoothA2DP` while recording video+mic with `AVAssetWriter`; log route and
   host times. Verify mic = built-in, output = AirPods, sync offset matches `sync_take`.
4. StyleCut Bridge: listener + pairing + transfer + manifest merge (spec in `PROTOCOL.md`); launch backend.
5. StyleCut Remote: production/matrix UI, recorder from the prototype, transfer queue, AirDrop export.
6. Full end-to-end with a real 2-song × 2-angle production.

## Risk register

| ID | Risk | Likelihood | Impact | Mitigation / status |
|---|---|---|---|---|
| R1 | iOS routes mic to AirPods (HFP) or drops A2DP when recording starts | Medium | High | Use `.allowBluetoothA2DP` only, configure session manually (`automaticallyConfiguresApplicationAudioSession=false`), prototype first; fallback: wired/USB-C earphones or speaker playback with lower volume |
| R2 | Reported Bluetooth output latency is inaccurate | High | Medium | Signal-based sync on mic audio (built, tested), calibration routine, manual offset; disagreements never auto-applied |
| R3 | Mic hears no music with AirPods → signal sync weak | High | Medium | Metadata clocks become primary; confidence shown; manual nudge in panel; optional "slate": play 1 s of the song through the phone speaker at take start |
| R4 | UXP blocks `http://127.0.0.1` | Medium | Low | File-queue fallback implemented |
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
