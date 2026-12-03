"""Creative Decision Record: what the user decided in the master edit, as observed facts.

Built from the Blueprint (the analysed reference sequence) with no AI. Every decision says what was observed, its
musical / lyric / footage context and where it came from. Nothing here is inferred intent: `inferredObjective` stays
None until a (future, optional) reasoning layer fills it, and `approved` stays None until the user approves or rejects
it. Only decisions with source "reference_edit" or "user" may ever become style preferences (docs/REQUIREMENTS_2026-12.md).

Decision kinds and how each replication mode treats them:
  cut       when a shot starts/ends.   strict: same song time as the master · adaptive: same section + beat in the target
  shot      which camera setup / clip. both modes: the same setup (target song's take)
  look      effects, colour, speed.    both modes: copied unchanged
  text      words on screen.           both modes: same style; lyric words follow the target song
  mask      Object Mask on the performer. both modes: reapplied (UI assist)
  transition                           both modes: same type; position follows the cut mode
"""
from __future__ import annotations

from .timing import beat_to_time, time_to_beat
from .util import new_id

MODES = ("strict", "adaptive")
DECISION_KINDS = ("cut", "shot", "look", "text", "mask", "transition")
# Premiere's built-in per-clip components (Motion, Opacity…) are always present, so they are not listed as a look
# decision here; changed Motion values are carried by the plan's components anyway.
_INTRINSIC = {"AE.ADBE Motion", "AE.ADBE Opacity", "AE.ADBE Time Remapping", "ADBE Motion", "ADBE Opacity"}


def _on_beat(music: dict | None, t: float, tol: float = 0.06) -> bool | None:
    if not music or not music.get("beatTimes"):
        return None
    b = time_to_beat(music, t)
    return abs(beat_to_time(music, round(b)) - t) <= tol


def _context(music: dict | None, anchor: dict) -> dict:
    ctx = {"songSec": anchor.get("songSec"), "section": anchor.get("sectionLabel") or anchor.get("sectionCluster"),
           "sectionOccurrence": anchor.get("sectionOccurrence"), "beatInSection": anchor.get("beatInSection"),
           "onBeat": _on_beat(music, anchor["songSec"]) if anchor.get("songSec") is not None and anchor["songSec"] >= 0 else None}
    return {k: v for k, v in ctx.items() if v is not None}


def _d(kind, slot, observed, context=None, **extra) -> dict:
    return {"decisionId": new_id(), "kind": kind, "slotId": slot["slotId"], "slotName": slot.get("name"),
            "observed": observed, "context": context or {}, "source": "reference_edit",
            "evidence": [{"sequenceId": slot.get("sequenceId"), "atSec": slot["start"]["absSec"]}],
            "certainty": "observed", "inferredObjective": None, "approved": None, **extra}


def record_from_blueprint(blueprint: dict, ref_music: dict | None, angle_names: dict | None = None) -> dict:
    angle_names = angle_names or {}
    out = []
    for slot in blueprint["slots"]:
        if slot["role"] == "song_audio":
            continue
        name = slot.get("name") or slot["slotId"]
        ctx = _context(ref_music, slot["start"])
        if slot["trackKind"] == "video":
            where = f"{ctx.get('section', 'song')}" + (f", beat {ctx['beatInSection']:.1f}" if "beatInSection" in ctx else "")
            out.append(_d("cut", slot, f"{name} starts at {slot['start']['absSec']:.2f}s ({where})"
                          + (" on the beat" if ctx.get("onBeat") else ""), ctx))
            what = (f"camera setup {angle_names.get(slot.get('angleId'), slot.get('angleId'))}" if slot["role"] == "performance"
                    else slot["role"].replace("_", " "))
            out.append(_d("shot", slot, f"{name}: {what}", ctx, angleId=slot.get("angleId"),
                          angleName=angle_names.get(slot.get("angleId")) if slot["role"] == "performance" else None,
                          role=slot["role"]))
        effects = [c.get("displayName") or c.get("matchName") for c in slot.get("components") or []
                   if c.get("matchName") not in _INTRINSIC and not str(c.get("matchName", "")).startswith("INTRINSIC.")]
        if effects or slot.get("speed") not in (None, 1, 1.0):
            parts = ([f"effects: {', '.join(effects)}"] if effects else []) + \
                    ([f"speed {round(slot['speed'] * 100)} %"] if slot.get("speed") not in (None, 1, 1.0) else [])
            out.append(_d("look", slot, f"{name}: " + "; ".join(parts), ctx, effects=effects,
                          speed=slot.get("speed") if slot.get("speed") not in (None, 1, 1.0) else None))
        if slot.get("text"):
            t = slot["text"]
            out.append(_d("text", slot, f"text “{t.get('original') or '?'}” ({t.get('kind', 'text').replace('_', ' ')})", ctx,
                          lyric=str(t.get("kind", "")).startswith("lyric")))
        if slot.get("objectMask"):
            out.append(_d("mask", slot, f"{name}: Object Mask on the performer", ctx,
                          evidenceDetail=slot["objectMask"].get("evidence")))
    for t in blueprint.get("transitions") or []:
        anchor = t.get("cut") or t.get("start") or {}
        at = anchor.get("absSec") if anchor else (t.get("atSec") if t.get("atSec") is not None else t.get("startSec"))
        out.append({"decisionId": new_id(), "kind": "transition", "slotId": None, "slotName": None,
                    "observed": f"{t.get('name') or t.get('matchName') or 'transition'}" + (f" at {at:.2f}s" if at is not None else ""),
                    "context": _context(ref_music, anchor) if anchor.get("songSec") is not None else {},
                    "source": "reference_edit", "evidence": [{"atSec": at}], "certainty": "observed",
                    "inferredObjective": None, "approved": None,
                    "transitionName": t.get("name") or t.get("matchName"), "matchName": t.get("matchName")})
    counts = {k: sum(1 for d in out if d["kind"] == k) for k in DECISION_KINDS}
    return {"recordId": new_id(), "blueprintId": blueprint.get("blueprintId"), "blueprintVersion": blueprint.get("version"),
            "referenceSequenceName": blueprint.get("referenceSequenceName"), "counts": counts, "decisions": out}


def rejections(record: dict | None) -> dict:
    """What the user marked "not my style": {"slots": {slotId: {kinds}}, "transitions": [(name, atSec)]}.
    The plan leaves these out (or flags them for a hand edit); it never invents a replacement."""
    slots: dict[str, set] = {}
    trans = []
    for d in (record or {}).get("decisions", []):
        if d.get("approved") is not False:
            continue
        if d["kind"] == "transition":
            trans.append((d.get("transitionName"), (d.get("evidence") or [{}])[0].get("atSec")))
        elif d.get("slotId"):
            slots.setdefault(d["slotId"], set()).add(d["kind"])
    return {"slots": slots, "transitions": trans}


def resolve_modes(mode: str | None, per_decision: dict | None) -> dict:
    """Mode for each decision kind. Only `cut` differs between strict and adaptive today."""
    mode = mode if mode in MODES else "adaptive"
    per = {k: v for k, v in (per_decision or {}).items() if k in DECISION_KINDS and v in MODES}
    return {"mode": mode, "cut": per.get("cut", mode)}


KIND_LABEL = {"cut": "Cut", "shot": "Camera setup", "look": "Effects and speed", "text": "Text", "mask": "Mask",
              "transition": "Transition"}


def preview_entries(record: dict, master_video: str | None, media_dir, *, target: dict | None = None,
                    before: float = 1.5, after: float = 2.5, limit: int = 60, cutter=None) -> list[dict]:
    """Phone review entries for the decisions still open (then the rest), each with a short clip of the master at that
    moment and, when a generated song is given ({"video", "songName", "placements": {slotId: startSec}}), the same
    moment in that song. One clip per moment is shared by the decisions there. Returns ReviewEntry dicts."""
    from pathlib import Path
    from . import media
    cutter = cutter or media.clip
    media_dir = Path(media_dir)
    order = sorted(record["decisions"], key=lambda d: (d.get("approved") is not None,
                                                       (d.get("evidence") or [{}])[0].get("atSec") or 0))
    made: dict[str, str | None] = {}
    entries = []

    def cut(video, key, at):
        if not video or at is None:
            return None
        if key not in made:
            name = f"dec-{key}.mp4"
            try:
                cutter(video, media_dir / name, max(0.0, at - before), before + after)
                made[key] = name
            except Exception:   # a clip we could not cut leaves the decision without a preview, never blocks it
                made[key] = None
        return made[key]

    for d in order[:limit]:
        at = (d.get("evidence") or [{}])[0].get("atSec")
        m_key = f"m{round(at * 10) if at is not None else 'x'}"
        e = {"id": d["decisionId"], "kind": KIND_LABEL.get(d["kind"], d["kind"]), "title": d["observed"],
             "context": " · ".join(x for x in [
                 (d.get("context") or {}).get("section"),
                 f"beat {d['context']['beatInSection']:.1f}" if (d.get("context") or {}).get("beatInSection") is not None else None,
                 "on the beat" if (d.get("context") or {}).get("onBeat") else None] if x) or None,
             "video": cut(master_video, m_key, at), "approved": d.get("approved")}
        if target and d.get("slotId") in (target.get("placements") or {}):
            t_at = target["placements"][d["slotId"]]
            e["targetVideo"] = cut(target.get("video"), f"t{round(t_at * 10)}", t_at)
            e["targetLabel"] = target.get("songName")
        entries.append(e)
    return entries
