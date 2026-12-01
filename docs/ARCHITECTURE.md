# StyleCut Architecture

## Components

| Component | Tech | Responsibilities | State |
|---|---|---|---|
| **StyleCut Remote** (iPhone) | Swift, SwiftUI, AVFoundation, Photos, Network | Productions, songs, angles, angle-first recording matrix, AirPods playback + camera/mic recording, sync metadata, takes, shared footage, Camera Roll, transfer queue | To build (Xcode) |
| **StyleCut Bridge** (Mac) | Swift, SwiftUI, Network, CryptoKit, ScreenCaptureKit | Pairing, receive/verify/resume transfers, file organisation, `Production.json` owner, AirDrop package import, launches the backend, optional screen capture | To build (Xcode) |
| **Processing backend** (Mac) | Python 3.11+, NumPy, SciPy, librosa, FFmpeg | Music analysis, performance sync, media probing/hashing, snapshot diffing, Learning Session analysis, techniques, Blueprint, Style Profile, footage mapping, generation planning | **Built + tested** (`backend/`) |
| **StyleCut panel** (Premiere) | UXP (JS/HTML/CSS), `premierepro` API | Import into bins, reference selection, Learning Session recorder, snapshots, history UI, analysis UI, techniques, mapping, sync review, plan review, sequence generation | **Built**, tested against a fake; live validation pending |
| **Shared schema** | JSON Schema 2020-12 | One contract for every document | **Built** (`schemas/stylecut.schema.json`) |

Why a Python backend: UXP cannot run Python or arbitrary binaries, and audio/DSP work belongs outside
Premiere's UI thread. The panel stays a thin, verifiable layer over Premiere's API; all decisions
(what maps where, at what time) are made by deterministic, unit-tested backend code and handed to the
panel as a fully resolved `GenerationPlan`.

## Data flow

```
Film (iPhone) ─▶ Transfer (Bridge) ─▶ Production folder ─▶ Import (panel)
                                                         │
          Learning Session: events + snapshots ──────────┤
                                                         ▼
     backend: analyze_session → experiments/history      │
     backend: analyze_music / sync_take                  │
     backend: analyze_reference → Blueprint + Techniques + Style Profile
     backend: plan_generation(target songs) → GenerationPlan (+ FootageMapping)
                                                         ▼
     panel: generate → clone reference settings, place clips, rebuild effects/keyframes/transitions
                     → new editable sequence; reference untouched; report
```

## Production folder

```
~/StyleCut/
  .backend/server.json, queue/
  Productions/<Production>/
    Production.json                  # ProductionManifest (Bridge writes; backend updates analysis fields)
    Songs/<Song>/Audio/…             # folder names fixed at creation; renames never move media
    Songs/<Song>/<Angle>/…           # takes
    Shared/<category>/…              # shared footage, stored once
    Angles/<Angle>/…                 # reference images
    Metadata/
      MusicAnalysis/<songId>.json
      LearningSessions/<sessionId>/{session.json, events.jsonl, bookmarks.jsonl, snapshots/, analysis.json}
      Sequences/<sequenceId>-final.json
      Blueprints/<blueprintId>/v<N>.json        # versioned
      StyleProfiles/<profileId>/v<N>.json       # versioned
      Techniques.json
      Plans/<planId>.json
      Generated/<planId>.json
      PremiereItems.json                        # projectGuid → assetId → Premiere projectItem id
      Reference.json                            # panel's reference selection
```

## Key design decisions

1. **Stable identity everywhere.** UUIDs for productions/songs/angles/takes/assets. Premiere track items have no
   persistent id, so the backend's snapshot matcher assigns `clip-xxxx` refs and carries them across snapshots.
2. **Observed vs inferred.** Every history entry carries `observationSource` (`premiere_event`, `snapshot_diff`,
   `manual_annotation`, `visual_capture`) and a confidence. The UI labels them differently.
3. **Final edit wins.** Status of every experiment is computed against the final reference state; abandoned
   effects never become techniques and are never reproduced.
4. **Music-relative timing.** Each clip is anchored to section label + occurrence + beat offset, global beat
   index, and absolute time. Retiming prefers section → beat → proportional scale, recorded per clip.
5. **Lip-sync by construction.** Performance clips are `song_locked`: source in = target song time − take offset
   (+ any deliberate slip the editor made in the reference).
6. **Performance footage never crosses songs** unless the asset is explicitly flagged *and* the user maps it.
7. **Reference protection.** The generator only ever calls `createCloneAction()` on the reference; all edits
   target the clone; the integration test diff-checks the reference before/after.
8. **Transparency over automation.** Unsupported properties (speed, masks, transition settings, unreadable
   params) are listed in the Blueprint, the plan review and the generation report.
