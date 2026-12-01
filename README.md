# StyleCut

Local-first production and editing automation for creators who make several promo videos for
different songs with the same look. Film every song angle by angle on the iPhone, let the Mac
organise the footage, cut **one** reference edit in Premiere Pro, and StyleCut reproduces your actual
editing decisions — timed to each new song's music and lip-synced to its takes — as new, fully
editable Premiere sequences.

No generative AI. No cloud. Deterministic, transparent, and it never touches your reference edit.

| Part | Folder | Status |
|---|---|---|
| Shared data model (JSON Schema) | `schemas/` | ✅ |
| Processing backend (Python: music, sync, editing analysis, planning, job server) | `backend/` | ✅ tested |
| Premiere Pro 2026 panel (UXP) | `premiere/` | ✅ built, fake-tested · live validation pending |
| StyleCut Remote (iPhone) | `apple/Remote` | ✅ builds in CI · device testing pending |
| StyleCut Bridge (Mac) | `apple/Bridge` | ✅ builds in CI · not run yet |

Start here: **[HANDOFF.md](HANDOFF.md)** · [Architecture](docs/ARCHITECTURE.md) ·
[Capabilities & limits](docs/CAPABILITIES.md) · [Protocols](docs/PROTOCOL.md) ·
[Live validation](docs/VALIDATION.md) · [Plan & risks](docs/PLAN.md)

## Quick start (Mac)

```bash
brew install ffmpeg
python3 -m venv .venv && source .venv/bin/activate
pip install -e 'backend[test]'
(cd backend && pytest -q)            # backend tests
(cd premiere && npm test)            # panel logic vs. Premiere fake + backend
stylecut-backend serve               # local job server for the panel
```

Load `premiere/manifest.json` with Adobe's UXP Developer Tool (Premiere: Settings → Plugins → Enable
developer mode).

## What StyleCut cannot do (by Premiere's API, not by choice)

- Read or recreate **Object Mask** shapes/tracking (it can only tell that one exists).
- See undo/redo, which tool you used, or other extensions' internals.
- Set clip **speed**, or copy transition settings beyond type and duration.

These are reported wherever they matter instead of being silently skipped.
