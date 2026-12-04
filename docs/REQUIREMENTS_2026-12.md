# StyleCut — product requirements added 2026-12-03 (from the user), with current status

The user wrote three briefs on 2026-12-03 (AI-assisted learning, multi-song production, creative-intent
preservation). This file keeps their requirements in condensed form next to what the code already does, so every
later session builds on them. Status words: **done** (in code and tested), **partial**, **missing**.
Live/physical-device status is always stated separately; a build is not a test.

## 0. Product philosophy (non-negotiable)

**The human is the artist and director; AI is an instrument.** StyleCut learns from the user's own edits and
reproduces/adapts *those* decisions. It never invents a visual identity, effects, transitions, motifs or lyric
emphasis the user did not establish; it never generates footage or images; unapproved AI suggestions are never
evidence of the user's style. Everything must keep working with AI turned off (deterministic automation,
manual editing, recording, transfer). Local-first; cloud models optional and replaceable.

## 1. AI-assisted learning (brief 1)

| Requirement | Status |
|---|---|
| Learning Session capture: screen video (ScreenCaptureKit ~10 fps), clicks/keys with UI element, OCR panel names, Program Monitor points, timeline snapshots | **done** (phase 19 step 1–2) |
| Link actions ↔ timeline changes; undo handling; recipes api / builtin / replay | **done** (step 2–3); grouping of multi-action edits **partial** |
| Safeguards: Premiere-only capture, own UIAssist not captured, no password fields, unsafe actions never replayed | **done** — keep them |
| **AI reasoning layer** that reads screen video + events + snapshots + footage and states objective, observed facts vs inferred intent, confidence | **partial 2026-12-03** — `backend/stylecut/reasoning.py` + job `interpret_master`: reads the Decision Record and the session's experiments, returns objective + inferences that must cite fact ids (uncited ones are dropped) + questions → `Metadata/Interpretation.json`; panel "AI reading (unconfirmed)" card. Not yet: screen video / footage frames as input; no live model run yet |
| Structured action plan (objective, targets, operations, controls, expected result, execution method, verification, confidence, prerequisites) validated before deterministic execution; ask the user when ambiguous/destructive | **partial** (plans exist for generation; no AI-produced plans) |
| Model abstraction layer (local models first, optional external, app works without any model) | **done 2026-12-03 (unit-tested)** — `<root>/.backend/ai.json`: `none` (default), `ollama` (127.0.0.1 only), `anthropic` (official SDK, only with `"allowExternal": true`; default model claude-opus-5-5, server-side refusal fallback on) |
| Persistent editing profile: preferences with evidence, context, confidence, version, corrections, rejected suggestions; explain "why" | **done 2026-12-03 (unit-tested)** — `backend/stylecut/preferences.py`, `<root>/Profile/EditorProfile.json` (versioned, history kept): patterns from the user's own ✓/✕ verdicts only (unreviewed decisions are not evidence), per-section counts, confidence, "why"; stays with its productions until the user picks "Use everywhere", then only adds hints; "Forget". Panel card "Your style across productions"; hints on the phone |
| Learning from corrections to generated sequences (context-scoped, never global by default) | **partial** — "Not my style" now leaves that look/text/mask/transition out of generated songs and flags a rejected cut or camera setup for a hand edit (nothing invented in its place); phone "Needs changes" notes are listed in the profile as notes, not rules. Not yet: reading the user's own fixes to a generated sequence |
| Recipes carry objective, inputs, footage conditions, reusability conditions, limitations | **partial** (exact params + steps; no objective/conditions) |
| Semantic UI recognition (AX + OCR + layout), no raw coordinates, safe stop on low confidence | **partial** (Tracker icons, panel tabs, menus by name; monitor points normalised) |
| Visual understanding per shot (shot type, lighting, subject, before/after) to decide whether a treatment fits | **partial** (video analysis, Vision person/subject; no "is this grade appropriate here") |
| Verification classes Verified / Likely / Unverified / Failed / Unsupported with evidence | **partial** (verified / unverified / review / failed exist) |
| Tests A–I of the brief (capture, correlation, recipes, UIAssist, AI reasoning, learning-over-time, end-to-end, Object Mask conditions, regression) | **partial** — backend 53, panel 3 (large), Kit 18; no AI tests yet |

## 2. Multi-song production, one reference → many (brief 2)

| Requirement | Status |
|---|---|
| Any number of songs and angles, rename, reorder, remove (confirm when takes exist), multiple takes, preferred/rejected | **done** (Remote Setup / Matrix / Footage) |
| Record angle by angle; "Next missing"; remaining count per angle | **done**; explicit "move the camera" step, per-angle progress and overall progress **done 2026-12-03** (see VALIDATION_RESULTS) |
| Stable ids through transfer (production/song/angle/take), resumable chunked TLS transfer, hash check, duplicate detection | **done** (simulator/unit; real iPhone pending) |
| Mac folder organisation by song/angle; Premiere bins | **done** (`Songs/<song>/<angle>/`, panel import into bins). Brief's example layout is angle-first (`Footage/Angle/Song`); current is song-first — **open question for the user** |
| One reference edit → separate editable generated sequences for the other songs; reference untouched | **done** (generator, many live runs) |
| Music-aware adaptation (beats, sections, vocals, energy), footage isolation per song | **done/partial** (beats/sections/lyrics; vocal activity partial) |
| Batch status per song (completed / needs review / failed / ready for export), batch export | **partial** — per-song "Send to phone to approve" → approved export to `<production>/Exports` **done 2026-12-03** (not yet live) |
| End-to-end test with ≥ 8 songs × 4 angles | **missing** (largest test: 2 songs × 2 angles) |

## 3. Creative-intent preservation and replication modes (brief 3)

| Requirement | Status |
|---|---|
| Modes **Strict / Adaptive (default) / User-directed variations**, per production or per song | Strict + Adaptive **done 2026-12-03** (backend `decisions.py`, `plan.build_plan(mode=…)`, panel picker on step 3; unit-tested, not yet live). Variations **missing** |
| Variations only derived from the reference, history, explicit instructions or approved techniques; each labelled with its source decision; explicit approval; rejections recorded | **missing** |
| Real previews of all three modes on the same target section, made with the real Premiere pipeline (no AI mock-ups), playable and comparable | **missing** — building blocks now exist: preview export + phone video player (2026-12-03) |
| Mix-and-match per decision (e.g. strict colour, adaptive shot choice) | **partial** — `decisionModes` per kind (only `cut` differs between modes today; shot/look/text/mask are copied in both); per-slot overrides in Mapping |
| Creative Decision Record (observed actions, timeline change, musical/lyric/footage context, inferred objective, confidence, examples, approved?) | **partial 2026-12-03** — `Metadata/DecisionRecord.json` from the blueprint: cut/shot/look/text/mask/transition with section, beat, on-beat, evidence; `inferredObjective` empty (no AI yet); `approve_decision` job keeps approvals across re-analysis; panel "What I learned" (✓ / ✕ / approve all) **done 2026-12-03** |
| Corrections take priority, scoped by context; only user-made or approved decisions become preferences | **partial** |

## 4. Footage review (brief 4, 2026-12-04)

| Requirement | Status |
|---|---|
| Measure focus, exposure, lighting, framing, motion blur, stability, subject visibility, shot variety | **done 2026-12-04** — `backend/stylecut/footage.py` (OpenCV, 4 samples/s): soft focus, under/over-exposed, clipped highlights, crushed shadows, backlit, flicker, shaky, motion blur, face hard to make out / cut off, head cut off, headroom, same shot size on every angle of a song |
| Specific timestamps and observable evidence | **done** — every finding has start/end seconds, the measured numbers (`evidence`) and a 1 s-either-side clip on the phone |
| Technical issues separated from creative suggestions | **done** — `nature: technical | suggestion`; headroom and shot variety are suggestions ("taste") |
| Never rejects footage, decides or edits | **done** — the job only writes `Metadata/FootageReview/`; `Production.json` and Premiere are untouched (tested) |
| Learns only from explicit feedback | **done** — phone "Useful" / "Not an issue for me" → `Profile/FootageReview.json`; a check answered "not an issue" 3+ times (more than "useful") is listed last with the reason; nothing is ever hidden |

## Suggested order (agreed priorities from brief 1 §14)

1. Learning Sessions reliable (grouping, correlation, replay verification) — mostly done; finish grouping.
2. Creative Decision Record + replication modes (Strict/Adaptive) on top of the existing blueprint/plan — no AI needed. **Built 2026-12-03** (approval UI and live run still open).
3. Model abstraction + AI session interpretation (observed vs inferred, confidence) — optional layer. **Built 2026-12-03** (text facts only; no live model run yet).
4. Persistent profile with evidence; corrections from generated sequences and phone notes. **Built 2026-12-03** (profile + rejections; reading hand fixes to generated sequences still open).
5. Mode previews (export short sections, compare on the phone/panel). **Built 2026-12-03**: rough cuts of one song in both modes rendered from the source files (no Premiere), compared on the phone; the answer sets the mode.
6. Large end-to-end test (8 × 4) and real-iPhone pass. **8 × 4 built 2026-12-03** (`premiere/test/scale.test.js`, fake Premiere + real backend); real-iPhone pass: guided walkthrough on the phone (`tools/iphone_walkthrough.py`).
