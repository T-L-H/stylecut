# StyleCut — Handoff Notes

_Living document, updated at every milestone. Read this first when continuing on the Mac._

## TL;DR for the laptop session

1. `git clone https://github.com/T-L-H/stylecut && cd stylecut`
2. Backend: `brew install ffmpeg && python3 -m venv .venv && source .venv/bin/activate && pip install -e 'backend[test]' && (cd backend && pytest -q)` → expect all tests to pass.
3. Panel logic: `cd premiere && npm test` (uses `../.venv/bin/python`) → expect 1 passing end-to-end test.
4. **Live Premiere validation:** follow `docs/VALIDATION.md` A–F, record results in `docs/VALIDATION_RESULTS.md`,
   fix code where reality differs from the assumptions marked **Live** in `docs/CAPABILITIES.md`.
5. **Apple apps:** `brew install xcodegen && cd apple && xcodegen && open StyleCut.xcodeproj`, set your signing
   team. Both apps already build in CI; next is running them: AirPods routing on a real iPhone (risk R1),
   then pairing + transfer + resume.
6. **UI assist (phase 16 in `docs/PLAN.md`):** built end to end but never run against real Premiere. In the
   Bridge → UI Assist tab: grant Accessibility, set the Object Mask tool shortcut, calibrate the Program
   Monitor, enable. In the panel after generating: "Run UI Assist". Work through `docs/VALIDATION.md` §G
   (ideally with Claude driving via computer use). Claude computer use as an in-product fallback: not built.

## CI

`.github/workflows/ci.yml` runs on every push: backend pytest + panel test (Linux), StyleCutKit `swift test`,
and unsigned builds of both apps (macOS). macOS minutes on a private repo count 10× against the free quota.

## Mac setup notes

- On the user's Mac the repo lives at `~/stylecut`. macOS file systems are case-insensitive, so the StyleCut data
  root `~/StyleCut` is the **same folder**: productions (`Productions/`) and `.backend/` live inside the repo
  folder. Both are git-ignored. Moving the data root elsewhere is fine (`--root` / Bridge settings / panel
  Diagnostics) but must be the same in all three.
- `~/stylecut/.claude/settings.local.json` (user-created, git-ignored) pre-approves read-only git, tests, builds,
  `stylecut.cli run` jobs, `ffprobe`, `ls`, `cat`, `pgrep` for cloud sessions.
- Use Premiere Pro **2027 (27.0.0)**; 2025 (25.3) is too old. Panel loads via UXP Developer Tools 2.4.
- Backend transport from the panel is currently the file queue (UXP blocked `http://127.0.0.1:47820`).
- Bridge: build with `cd apple && xcodebuild -project StyleCut.xcodeproj -scheme StyleCutBridge -configuration Debug
  -derivedDataPath build -allowProvisioningUpdates build`; it is signed with the developer team, so Keychain approval and
  Accessibility/Screen Recording survive rebuilds. If its window ignores clicks, quit and relaunch it.
- Premiere 27.0 refuses items it is busy with ("The script object is no longer valid.") and accepts the same wrapper
  again later; it returns the same wrapper for an item on every lookup. The generator therefore works in phases of one
  transaction each, cuts source ranges as subclips, walks the bins a fixed number of times, and retries only the busy
  items (VALIDATION_RESULTS "Generation reliability"). Keep that shape when adding generator steps: read, then one
  compound transaction; never one transaction per clip. Stress: 261 placements in 3.1 s.
- Live validation state, findings and the resume list: `docs/VALIDATION_RESULTS.md` (top).

## Next session: start here (agreed 2026-12-01)

1. **Example project "short2_1"** (open in Premiere Pro Beta, media relinked by the user). Copy the `.prproj` file
   (never open the original in 27.0: it may be converted, or refuse if the Beta is newer), open the copy in Premiere
   Pro 27.0, load StyleCut, and take a read-only snapshot. What it contains so far:
   - **"Nested Sequence 06"** on V1 holds the real cuts, with keyframed Scale zooms. **New requirement:** analyze and
     rebuild nested sequences.
   - **Mister Horse (Animation Composer) adjustment layers** on V5–V7, short hits on the beat. A third-party
     plugin: test whether its effect and settings can be read and recreated.
   - **Type-tool word graphics** ("OK", "Break", …) with a textured fill, the Exclusion blend mode, Vector Motion
     and Time Remapping. The words can't be read or written through the API; decide between templates and the
     Bridge typing them. **Fit to size (user requirement):** in the example the words all line up in size, so a
     new, longer or shorter word must be scaled (Motion Scale) and/or cropped (Motion crop) to take the same space
     as the reference word. The API can't report text size: measure the reference and the new word's on-screen box
     from a captured frame (Bridge capture plus macOS text detection), set scale/crop to match the width, height or
     both (whichever the style keeps constant), check with a fresh capture, and flag any that are off for approval.
   - **Overlay and sound effects:** red overlay items on V3, sound-effect hits on A3 (use the reused role).
   - **Reference render:** short2.mp4 sits after the nest in the timeline.
2. **Remaining computer checks:**
   - F: 16:9 output and Undo
   - H: "Fill extra sections"
   - G: the round trip started from the panel
   - relinking media
   - snapshot timing on a 3-minute song
   - move/trim events
   - subclip cleanup when regenerating, and filing once at the end of a batch
3. **Then:** the real-iPhone pass, then remote approvals that work away from home (PLAN #11: iCloud database
   (CloudKit) plus push notifications by default, a Tailscale-style VPN as an option).

## Where things stand

| Area | State | Verified how |
|---|---|---|
| Shared data model (`schemas/stylecut.schema.json`) | Done (v1) | Validated in backend tests |
| Backend: production management | Done | pytest |
| Backend: music analysis (tempo, beats, downbeats, novelty-based sections, label corrections) | Done | pytest (synthetic audio) |
| Backend: performance sync (log-mel correlation + onset refinement, drift, discontinuities, metadata clocks, decision rules) | Done | pytest (simulated room audio, real AAC/MOV via FFmpeg) |
| Backend: snapshot matching/diff, Learning Session analysis, experiments | Done | pytest (incl. spec §9.7 scenario) |
| Backend: techniques, Blueprint, Style Profile, mapping, generation plan | Done | pytest (end-to-end retiming + lip-sync) |
| Backend: video analysis (scene cuts, black frames, decode errors, motion, subject via local face cascade/motion) + subject-aware reframing for other aspect ratios | Done | pytest (FFmpeg-generated clips); panel test generates a 16:9 version of a 9:16 reference |
| Backend: clap calibration of real headphone delay (per output route, auto-applied by sync) | Done | pytest (synthetic claps with human jitter) |
| Lyric text: LRC import, lyrics aligned to Premiere's on-device transcript, text-layer classification (lyric line / words / title / fixed), per-song replacement keeping all styling | Done (backend + panel) | pytest + panel test vs fake; **live**: VALIDATION §H |
| Backend: job server (HTTP 127.0.0.1 + token, file-queue fallback) | Done | pytest |
| Premiere panel: capability probe, snapshots, Learning Session recorder, import/bins/relink, generator, 15-section UI, reused-items step | Built, **validated live in Premiere 27.0 (2026-12-01)** | `docs/VALIDATION_RESULTS.md` (A–H, G live); `node --test` against a fake that now mimics the live 27.0 rules (locked access, selection lifetime, relative moves, UXP fs) |
| Swift package StyleCutKit (models, ProductionStore, ManifestMerge, wire protocol, TLS-PSK, ledger, pairing) + XCTests | Written | ✅ Compiles + XCTests pass on macOS in GitHub Actions (`.github/workflows/ci.yml`) |
| iOS app (StyleCut Remote): setup, matrix, angle-first recorder w/ AirPods + host-clock sync, takes, transfer client, AirDrop export | Written | ✅ Builds for iOS Simulator in CI (unsigned). Not run on a device yet: needs iPhone + AirPods (risk R1) |
| Mac app (StyleCut Bridge): pairing QR, TLS-PSK listener, resumable verified receiver, manifest owner, backend launcher, AirDrop import, UI assist | Runs; UI assist validated live | Team-signed (469VLNP4K9) so Keychain/permissions survive rebuilds; Object Mask + speed assist work live |

## Facts about Premiere's API that shape everything

Source: `@adobe/premierepro@27.0.0` type declarations + Adobe UXP docs. Details: `docs/CAPABILITIES.md`.

- **Object Mask:** only `ObjectMaskUtils.hasObjectMask(projectOrSequence)`. Shapes, clip, tracking,
  brush history are not exposed → presence-only + "recreate manually" reporting.
- **Events:** project DIRTY, sequence SELECTION_CHANGED, track TRACK_CHANGED/INFO/LOCK, EFFECT_DROP_COMPLETE,
  IMPORT_MEDIA_COMPLETE … **no undo/redo, no param-changed events** → Learning Session = events as triggers +
  snapshot diffing.
- **Track items have no persistent id** → backend matches clips across snapshots (`clip-xxxx` refs).
- **Speed has no setter**; transition settings can't be read → reported as manual work.
- Writes: overwrite/insert edits, in/out/start/end, append components by match name, set params and keyframes,
  add transitions by match name, markers, sequence clone, persistent Properties — all inside
  `lockedAccess` + `executeTransaction`.

## Deliberately not built yet

- In-product Claude computer-use fallback for the UI assist (opt-in; phase 16).

- Optional macOS screen capture during Learning Sessions (spec 9.8, supplementary): design in `docs/CAPABILITIES.md` §6.
- Background transfer continuation on iOS (`BGProcessingTask`); transfers resume when the app is foregrounded.
- Bridge UI to assign files from packages without a manifest (they are kept in `Unassigned/`).

## Open questions for live validation (most important first)

1. Do keyframe times come back sequence- or media-relative? (generator supports both)
2. Does `createOverwriteItemAction` honour the project item's in/out? Can a negative audio index skip camera audio?
3. Is `http://127.0.0.1:47820` reachable from UXP with the manifest's `network.domains`? (file queue otherwise)
4. Which effect/mask params are unreadable (`readable:false`) on real projects?
5. Does `getTrackItems(TRANSITION)` return transitions with match names?
6. Snapshot speed on a 3-minute, ~60-clip edit.

## Repo map

```
schemas/stylecut.schema.json   shared contract (all entities)
backend/stylecut/              production, music, sync, media, snapshot, learning, techniques,
                               blueprint, mapping, plan, timing, workflows, server, cli
backend/tests/                 pytest suite
premiere/                      UXP panel: manifest.json, index.html, styles.css, main.js, src/*.js
premiere/test/                 Premiere fake + end-to-end panel test
apple/                         StyleCutKit package, Remote (iOS), Bridge (macOS), project.yml (XcodeGen)
docs/                          ARCHITECTURE, CAPABILITIES, PROTOCOL, VALIDATION, PLAN
```
