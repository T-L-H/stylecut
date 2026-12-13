"""Editing Blueprint + Style Profile from the final reference sequence.

The blueprint stores, for every clip of the reference edit, what role its media
plays (performance of angle X, shared asset Y, song audio, adjustment layer),
where it sits both absolutely and relative to the music, how its source timing
relates to the song (lip-sync lock), and its full readable effect stack.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from pathlib import PurePosixPath

from . import SCHEMA_VERSION
from .production import Production
from .snapshot import _clips
from .techniques import chain_of, chain_signature, intrinsic_match_names
from .timing import anchor
from . import lyrics as lyr
from .util import new_id, now_iso, ticks_to_sec

LOCK_TOLERANCE_SEC = 0.05


def resolve_asset(clip: dict, production: Production) -> dict | None:
    """Find the production asset behind a clip: explicit assetId, Premiere item id, then path suffix."""
    if clip.get("assetId"):
        return production.asset_or_none(clip["assetId"])
    pid = clip.get("projectItemId")
    if pid:
        for a in production.assets:
            if pid in (a.get("premiereProjectItemIds") or []):
                return a
    path = clip.get("mediaPath")
    if path:
        norm = path.replace("\\", "/")
        best = None
        for a in production.assets:
            rel = a.get("relativePath")
            if rel and norm.endswith("/" + rel.lstrip("/")):
                if best is None or len(rel) > len(best["relativePath"]):
                    best = a
        if best:
            return best
    return None


def _take_for_asset(production: Production, asset_id: str) -> dict | None:
    return next((t for t in production.takes if t.get("assetId") == asset_id), None)


def song_time_mapping(final_seq: dict, production: Production, song_id: str,
                      nested: dict[str, dict] | None = None) -> tuple[float, float, list[str]]:
    """Return (seq_start_of_song_audio, song_in_point, warnings): song_t = seq_t - start + in.
    The song may sit inside a nest (creators nest the whole edit to zoom it at the end): nest time t shows at
    top time t + (nest clip start - nest clip in)."""
    song = production.song(song_id)

    def find(seq: dict, off: float, seen: set) -> tuple[float, float] | None:
        for c in _clips(seq):
            if c["trackKind"] != "audio":
                continue
            a = resolve_asset(c, production)
            if a and a["assetId"] == song.get("audioAssetId"):
                return ticks_to_sec(c["startTicks"]) + off, ticks_to_sec(c.get("inTicks")) or 0.0
        for c in _clips(seq):
            nid = c.get("nestedSequenceId")
            if nid and nested and nid in nested and nid not in seen:
                hit = find(nested[nid], off + ticks_to_sec(c["startTicks"]) - (ticks_to_sec(c.get("inTicks")) or 0.0),
                           seen | {nid})
                if hit:
                    return hit
        return None

    hit = find(final_seq, 0.0, set())
    if hit:
        return hit[0], hit[1], []
    return 0.0, 0.0, ["Reference song audio clip not found on any audio track; assuming the song starts at "
                      "sequence time 0. Music-relative anchors may be wrong."]


def build_blueprint(final_seq: dict, production: Production, ref_song_id: str, music: dict | None, *,
                    previous: dict | None = None, explicit_intrinsic: list[str] | None = None,
                    masked_clips: list[dict] | None = None, ref_lyrics: dict | None = None,
                    recipes: list[dict] | None = None,
                    reused_items: list[dict] | None = None, nested: dict[str, dict] | None = None,
                    project_file: dict | None = None) -> dict:
    """reused_items: clips the user marked in the reference timeline as the same in every song (intro, overlay,
    logo): [{trackKind, trackIndex, startTicks, timing: "fixed" | "follow"}]. They keep their project item.

    nested: sequenceId -> sequence state for the reference's nested sequences (snapshot taken with includeNests).
    A clip showing a nested sequence becomes a "nest" slot, and the nested sequence's clips become slots too, tagged
    with their sequenceId and timed through the nest (top time = nest time + offset), so they are mapped and retimed
    like everything else; the generator copies the nest tree per song.

    project_file: prproj.read_project() of the saved project. Its transitions (type, cut, alignment, length) replace
    the API's unreadable ones, and its Object-Masked clips get the object_mask UI-assist step (live 27.0: the API
    only says *that* a sequence has a mask)."""
    masked = {m["clipRef"]: m for m in masked_clips or []}
    # UI-only work recorded in the Learning Session (phase 19): replayable recipes, by the clip they were done to
    replays: dict[str, list[dict]] = {}
    for r in recipes or []:
        if r.get("kind") == "replay" and r.get("replayable") and not r.get("abandoned"):
            for t in r.get("targets") or []:
                replays.setdefault(t["clipRef"], []).append(
                    {"recipeId": r["recipeId"], "label": r["label"], "steps": r["steps"], "expect": r["expect"]})
    # How the user tracked Object Masks in the master edit (the Tracker ◀ / ◀▶ / ▶ click): per clip, else their habit.
    tracked_by_ref: dict[str, str] = {}
    habit: str | None = None
    for r in recipes or []:
        if r.get("builtin") == "object_mask" and r.get("tracking") and not r.get("abandoned"):
            habit = r["tracking"]
            for t in r.get("targets") or []:
                tracked_by_ref[t["clipRef"]] = r["tracking"]
    warnings: list[str] = []
    unsupported: list[dict] = []
    song_start, song_in, w = song_time_mapping(final_seq, production, ref_song_id, nested)
    warnings += w
    if music is None:
        warnings.append("No music analysis for the reference song; slots have absolute timing only.")
    intrinsic = {k: intrinsic_match_names(final_seq, k, explicit_intrinsic) for k in ("video", "audio")}
    fps = _fps(final_seq)
    slots = []
    nests: list[dict] = []
    nested = nested or {}
    top_id = final_seq.get("sequenceId")
    pf = (project_file or {}).get("sequences") or {}
    tol = 0.5 / (fps or 30.0)

    def file_mask(seq_id: str | None, c: dict) -> dict | None:
        st = ticks_to_sec(c["startTicks"])
        if c["trackKind"] != "video":
            return None
        return next((m for m in (pf.get(seq_id) or {}).get("objectMaskClips") or []
                     if m.get("trackIndex") is not None and int(m["trackIndex"]) == int(c["trackIndex"])
                     and abs(ticks_to_sec(m["startTicks"]) - st) <= tol), None)

    def mask_slot(seq_id: str | None, c: dict) -> dict | None:
        ref, fm = c.get("ref"), file_mask(seq_id, c)
        if ref in masked:
            m = {"confidence": masked[ref]["confidence"], "evidence": masked[ref]["evidence"]}
        elif fm:
            m = {"confidence": "high", "evidence": "Object Mask found on this clip in the saved project file"}
        else:
            return None
        # Track it the way the user did: the direction recorded for this clip, else their habit; a mask the saved
        # project shows as tracked (tracking data present) but with no recorded click is tracked both ways.
        tracking = tracked_by_ref.get(ref) or habit or ("both" if fm and fm.get("tracked") else None)
        if tracking:
            m["tracking"] = tracking
        # The effect the editor attached the mask to (Opacity: the clip is cut out to the person); none = left under
        # Unassigned Masks, where it masks nothing, and the remake leaves it there too.
        if fm and "AE.ADBE Opacity" in (fm.get("assignedTo") or []):
            m["assignTo"] = "opacity"
        return m

    def add_slots(seq: dict, off: float, seq_id: str | None, depth: int) -> None:
        for c in sorted(_clips(seq), key=lambda c: (c["trackKind"], c["trackIndex"], int(c["startTicks"]))):
            start, end = ticks_to_sec(c["startTicks"]) + off, ticks_to_sec(c["endTicks"]) + off
            src_in = ticks_to_sec(c.get("inTicks"))
            asset = resolve_asset(c, production)
            role, angle_id, shared_id, take = "unmapped", None, None, None
            text_value = clip_text(c)
            graphic = text_value is None and is_graphic_text(c)
            nest_id = c.get("nestedSequenceId")
            if nest_id:
                role = "nest"
            elif text_value is not None or graphic:
                role = "text"
            elif c.get("isAdjustmentLayer"):
                role = "adjustment_layer"
            elif asset is None:
                role = "unmapped"
            elif asset["kind"] == "performance":
                take = _take_for_asset(production, asset["assetId"])
                role, angle_id = "performance", take["angleId"] if take else None
                if take and take["songId"] != ref_song_id:
                    warnings.append(f"Clip {c.get('name')} uses a take from another song in the reference edit.")
            elif asset["kind"] == "shared":
                role, shared_id = "shared", asset["assetId"]
            elif asset["kind"] == "song_audio":
                role = "song_audio"
            reuse = _reused_match(c, reused_items, fps=_fps(final_seq), seq_id=seq_id, top_id=top_id)
            if reuse is not None and role not in ("text", "nest"):
                role, angle_id, shared_id = "reused", None, None
            song_s, song_e = start - song_start + song_in, end - song_start + song_in
            timing, slip = "absolute", None
            speed = c.get("speed")
            if role == "performance" and take and src_in is not None:
                from .movement import sync_offset  # applied offset, else the phone's scheduled song start
                sync_off = sync_offset(take)
                if sync_off is None:
                    warnings.append(f"Take {take['takeId']} has no applied sync offset; slot keeps absolute source timing.")
                elif speed not in (None, 1, 1.0):
                    warnings.append(f"Clip {c.get('name')} has speed {speed}; lip-sync lock not applied.")
                else:
                    expected_in = song_s - sync_off  # video time = song time - offset
                    slip = src_in - expected_in
                    timing = "song_locked"
                    if abs(slip) <= LOCK_TOLERANCE_SEC:
                        slip = 0.0
            elif role == "song_audio":
                timing = "song_locked"
                slip = 0.0
            chain = chain_of(c, intrinsic[c["trackKind"]])
            for comp in c.get("components") or []:
                for p in comp.get("params") or []:
                    if p.get("readable") is False:
                        unsupported.append({"property": f"{comp.get('displayName') or comp['matchName']}.{p.get('displayName') or p['index']}",
                                            "reason": p.get("unreadableReason") or "parameter value not readable through UXP", "clipRef": c.get("ref")})
            slots.append({
                "slotId": c.get("ref") or new_id()[:8],
                "clipRef": c.get("ref"),
                "sequenceId": seq_id, "nestedSequenceId": nest_id,
                "name": c.get("name"),
                "trackKind": c["trackKind"], "trackIndex": c["trackIndex"],
                "role": role, "angleId": angle_id, "sharedAssetId": shared_id,
                "sourceAssetId": asset["assetId"] if asset else None,
                "sourceTakeId": take["takeId"] if take else None,
                "projectItemId": c.get("projectItemId"), "mediaPath": c.get("mediaPath"),
                "start": anchor(music, song_s, start), "end": anchor(music, song_e, end),
                "sourceInSec": src_in, "sourceTiming": timing, "slipSec": slip,
                "speed": speed, "disabled": c.get("disabled"),
                "components": c.get("components") or [],
                "techniqueSignature": chain_signature(chain) if chain else None,
                "text": (({"kind": "static", "original": text_value["text"], "uniformStyling": text_value.get("uniform", True)}
                          if reuse is not None else
                          dict(lyr.classify(text_value["text"], song_s, ref_lyrics, production.song(ref_song_id)["name"]),
                               uniformStyling=text_value.get("uniform", True))) if text_value is not None
                         else {"kind": "unreadable", "original": None, "readable": False, "uniformStyling": True} if graphic
                         else None),
                "reuse": ({"timing": reuse.get("timing") or "follow"} if reuse is not None else None),
                "recipes": replays.get(c.get("ref")) or [],
                "objectMask": mask_slot(seq_id, c),
            })
            if nest_id:
                child = nested.get(nest_id)
                if child is None:
                    warnings.append(f"Nested sequence '{c.get('name')}' was not in the snapshot; its contents are not rebuilt "
                                    "(take the reference snapshot again from the panel).")
                elif any(n["sequenceId"] == nest_id for n in nests):
                    warnings.append(f"Nested sequence '{child.get('name')}' is used more than once; StyleCut rebuilds it once "
                                    "and every use shows the same copy.")
                else:
                    # nest time t shows at parent time (clip start + t - clip in), i.e. top time t + child_off
                    child_off = start - (src_in or 0.0)
                    nests.append({"sequenceId": nest_id, "name": child.get("name"), "parentSequenceId": seq_id,
                                  "depth": depth + 1, "offsetSec": child_off,
                                  "hasObjectMask": bool(child.get("hasObjectMask")),
                                  "trackCounts": {"video": len(child.get("videoTracks", [])),
                                                  "audio": len(child.get("audioTracks", []))}})
                    for cc in _clips(child):
                        if not cc.get("ref"):
                            cc["ref"] = new_id()[:8]
                    add_slots(child, child_off, nest_id, depth + 1)

    add_slots(final_seq, 0.0, top_id, 0)
    lyric_siblings(slots)
    for n in nests:
        if n["hasObjectMask"] and not (pf.get(n["sequenceId"]) or {}).get("objectMaskClips"):
            unsupported.append({"property": "object_mask", "clipRef": None,
                                "reason": f"Object Mask inside nested sequence '{n['name']}' (presence only through the API). "
                                          "The copied nest keeps the reference's mask, but it follows the reference footage: "
                                          "redo it on the new take (UI assist or by hand)."})
    if final_seq.get("hasObjectMask") and not (pf.get(top_id) or {}).get("objectMaskClips"):
        if masked:
            for ref, m in masked.items():
                unsupported.append({"property": "object_mask", "clipRef": ref,
                                    "reason": f"Object Mask inferred on this clip ({m['evidence']}, {m['confidence']}); "
                                              "mask data is not exposed, so it is recreated by UI assist or by hand."})
        else:
            unsupported.append({"property": "object_mask", "clipRef": None,
                                "reason": "ObjectMaskUtils.hasObjectMask reports presence only and the clip could not be "
                                          "identified; masks must be recreated manually."})
    transitions = []
    seq_offsets = [(top_id, final_seq, 0.0)] + [(n["sequenceId"], nested.get(n["sequenceId"]), n["offsetSec"]) for n in nests]
    for seq_id, seq, off in seq_offsets:
        if seq is None:
            continue
        from_file = (pf.get(seq_id) or {}).get("transitions")
        if from_file is not None:
            items = [dict(t) for t in from_file]
        else:
            items = [dict(t, trackKind=kind[:5], trackIndex=tr.get("index"))
                     for kind in ("videoTracks", "audioTracks") for tr in seq.get(kind, []) for t in tr.get("transitions") or []]
        for t in items:
            s, e = ticks_to_sec(t.get("startTicks")) + off, ticks_to_sec(t.get("endTicks")) + off
            cut = ticks_to_sec(t["cutTicks"]) + off if t.get("cutTicks") is not None else None
            dur = e - s
            transitions.append({"trackKind": t["trackKind"], "trackIndex": t.get("trackIndex"), "sequenceId": seq_id,
                                "matchName": t.get("matchName"), "name": t.get("name"),
                                "start": anchor(music, s - song_start + song_in, s),
                                "end": anchor(music, e - song_start + song_in, e),
                                "cut": anchor(music, cut - song_start + song_in, cut) if cut is not None else None,
                                "alignment": round((cut - s) / dur, 4) if cut is not None and dur > 0 else None,
                                "singleSided": (not t.get("hasIncomingClip", True)) or (not t.get("hasOutgoingClip", True)),
                                "durationSec": dur, "source": "project_file" if from_file is not None else "api"})
    # Learning again takes a new snapshot, whose clip refs are new: a clip that is still there (same sequence, track,
    # times and name) keeps its previous slot id, so what is keyed by it survives (the words StyleCut Bridge read on
    # screen in MasterWords.json, phone answers). Live (short2, 2026-12-10): "Learn again" lost all 32 read words.
    if previous:
        def slot_key(x: dict) -> tuple:
            return (x.get("sequenceId"), x["trackKind"], x["trackIndex"], round(x["start"]["absSec"], 3),
                    round(x["end"]["absSec"], 3), x.get("name"))
        old_ids: dict[tuple, list[str]] = defaultdict(list)
        for x in previous.get("slots") or []:
            try:
                old_ids[slot_key(x)].append(x["slotId"])
            except (KeyError, TypeError):
                continue
        taken = set()
        for x in slots:
            ids = old_ids.get(slot_key(x))
            if ids and ids[0] not in taken:
                x["slotId"] = ids.pop(0)
                taken.add(x["slotId"])
    if pf:
        warnings.append("Transitions and Object Masks were read from the saved project file; save the project before "
                        "analysing so changes since the last save are included.")
    return {
        "schemaVersion": SCHEMA_VERSION,
        "blueprintId": (previous or {}).get("blueprintId", new_id()),
        "version": (previous or {}).get("version", 0) + 1,
        "createdAt": now_iso(),
        "referenceSequenceId": final_seq.get("sequenceId"),
        "referenceSequenceName": final_seq.get("name"),
        "referenceSongId": ref_song_id,
        "frameWidth": final_seq.get("frameWidth"), "frameHeight": final_seq.get("frameHeight"),
        "timebase": final_seq.get("timebase"), "fps": fps,
        "songStartSec": song_start, "songInSec": song_in,
        "trackCounts": {"video": len(final_seq.get("videoTracks", [])), "audio": len(final_seq.get("audioTracks", []))},
        "trackNames": {"video": [t.get("name") for t in final_seq.get("videoTracks", [])],
                       "audio": [t.get("name") for t in final_seq.get("audioTracks", [])]},
        "intrinsicComponents": {k: sorted(v) for k, v in intrinsic.items()},
        "slots": slots,
        "nests": sorted(nests, key=lambda n: -n["depth"]),
        "transitions": transitions,
        "markers": final_seq.get("markers") or [],
        "unsupported": unsupported,
        "warnings": warnings,
    }


def _reused_match(clip: dict, reused_items: list[dict] | None, *, fps: float | None,
                  seq_id: str | None = None, top_id: str | None = None) -> dict | None:
    """The user's "reused" mark for this clip: same sequence (the reference, or a nest the mark was made in),
    same track and the same start within half a frame."""
    if not reused_items:
        return None
    tol = 0.5 / (fps or 30.0)
    start = ticks_to_sec(clip["startTicks"])
    for r in reused_items:
        if (r.get("sequenceId") or top_id) != seq_id:
            continue
        if (r.get("trackKind") == clip["trackKind"] and int(r.get("trackIndex", -1)) == int(clip["trackIndex"])
                and abs(ticks_to_sec(r["startTicks"]) - start) <= tol):
            return r
    return None


GRAPHIC_TEXT_COMPONENTS = ("AE.ADBE Text", "AE.ADBE Graphic Group", "AE.ADBE Capsule")  # Capsule = Essential Graphics template (live 27.0)


def is_graphic_text(clip: dict) -> bool:
    """A Type-tool / Essential Graphics text clip whose words could not be read (live 27.0: Source Text is null)."""
    return any(comp.get("matchName") in GRAPHIC_TEXT_COMPONENTS for comp in clip.get("components") or [])


def clip_text(clip: dict) -> dict | None:
    """Text shown by a graphics clip: the first param whose snapshot value is a MOGRT text
    ({"__text": ..., "uniform": bool} as written by the panel)."""
    for comp in clip.get("components") or []:
        for p in comp.get("params") or []:
            v = p.get("value")
            if isinstance(v, dict) and "__text" in v:
                return {"text": v["__text"], "uniform": v.get("uniform", True), "component": comp.get("matchName"),
                        "paramIndex": p.get("index")}
    return None


def _fps(seq: dict) -> float | None:
    tb = seq.get("timebase")
    try:
        ticks_per_frame = int(tb)
        return 254_016_000_000 / ticks_per_frame if ticks_per_frame > 0 else None
    except (TypeError, ValueError):
        return None


def build_style_profile(blueprint: dict, music: dict | None, *, session_analysis: dict | None = None,
                        techniques: list[dict] | None = None, previous: dict | None = None) -> dict:
    """Descriptive statistics of the reference edit + categorised decisions. One reference = low generality."""
    video = [s for s in blueprint["slots"] if s["trackKind"] == "video" and s["role"] not in ("adjustment_layer",)]
    primary = [s for s in video if s["trackIndex"] == min((v["trackIndex"] for v in video), default=0)]
    durs = [s["end"]["absSec"] - s["start"]["absSec"] for s in primary]
    total = (max((s["end"]["absSec"] for s in blueprint["slots"]), default=0)
             - min((s["start"]["absSec"] for s in blueprint["slots"]), default=0))
    beat_period = 60.0 / music["tempoBpm"] if music and music.get("tempoBpm") else None
    roles = Counter(s["role"] for s in video)
    angles = Counter(s["angleId"] for s in video if s["role"] == "performance")
    cut_beats = [s["start"]["globalBeat"] for s in primary if s["start"].get("globalBeat") is not None]
    on_beat = [abs(b - round(b)) < 0.1 for b in cut_beats]
    by_section = defaultdict(list)
    for s in primary:
        lab = s["start"].get("sectionLabel") or s["start"].get("sectionCluster") or "unknown"
        by_section[lab].append(s["end"]["absSec"] - s["start"]["absSec"])
    metrics = {
        "videoClipCount": len(video),
        "primaryTrackClipCount": len(primary),
        "averageShotSec": round(statistics.mean(durs), 4) if durs else None,
        "medianShotSec": round(statistics.median(durs), 4) if durs else None,
        "shotSecStdev": round(statistics.pstdev(durs), 4) if len(durs) > 1 else None,
        "shotDurationHistogramBeats": _histogram([d / beat_period for d in durs]) if beat_period else None,
        "cutsPerMinute": round(len(primary) / (total / 60), 3) if total > 0 else None,
        "rapidCutShare": round(sum(d < 1.0 for d in durs) / len(durs), 3) if durs else None,
        "longShotShare": round(sum(d > 6.0 for d in durs) / len(durs), 3) if durs else None,
        "cutsOnBeatShare": round(sum(on_beat) / len(on_beat), 3) if on_beat else None,
        "angleDistribution": {k: v for k, v in angles.items()},
        "roleDistribution": dict(roles),
        "performanceToBrollRatio": round(roles.get("performance", 0) / max(1, roles.get("shared", 0)), 3),
        "transitionCount": len(blueprint.get("transitions") or []),
        "transitionTypes": dict(Counter(t.get("matchName") or t.get("name") for t in blueprint.get("transitions") or [])),
        "meanShotSecBySection": {k: round(statistics.mean(v), 4) for k, v in by_section.items()},
        "speedChanges": sum(1 for s in video if s.get("speed") not in (None, 1, 1.0)),
        "trackCounts": blueprint.get("trackCounts"),
    }
    reusable_ids = [t["techniqueId"] for t in techniques or []
                    if not t.get("rejected") and (t.get("userApproved") or t.get("establishedByFinal"))
                    and t["reproducibilityStatus"] in ("fully_reproducible", "partially_reproducible")]
    exps = (session_analysis or {}).get("experiments", [])
    return {
        "schemaVersion": SCHEMA_VERSION,
        "profileId": (previous or {}).get("profileId", new_id()),
        "version": (previous or {}).get("version", 0) + 1,
        "createdAt": now_iso(),
        "sourceBlueprintIds": [blueprint["blueprintId"]],
        "metrics": metrics,
        "confirmedDecisions": [{"slotId": s["slotId"], "role": s["role"], "angleId": s["angleId"],
                                "startSec": s["start"]["absSec"], "endSec": s["end"]["absSec"]} for s in blueprint["slots"]],
        "reusableTechniqueIds": reusable_ids,
        "musicRelativeDecisions": [{"slotId": s["slotId"], "sectionLabel": s["start"].get("sectionLabel"),
                                    "beatInSection": s["start"].get("beatInSection")}
                                   for s in primary if s["start"].get("sectionIndex") is not None],
        "abandonedExperimentIds": [e["experimentId"] for e in exps if e["experimentStatus"] in ("abandoned", "reverted")],
        "songSpecificDecisions": [{"slotId": s["slotId"], "reason": "non-zero lip-sync slip", "slipSec": s["slipSec"]}
                                  for s in blueprint["slots"] if s.get("slipSec")],
        "uncertain": [{"experimentId": e["experimentId"], "subject": e["subject"]} for e in exps
                      if e["experimentStatus"] == "uncertain"],
        "unsupported": blueprint.get("unsupported", []),
        "caveats": ["Derived from a single reference sequence; statistics describe that edit, not a general style.",
                    "Section labels and downbeats are estimates unless corrected by the user."],
    }


def _histogram(values: list[float]) -> dict:
    bins = [0.5, 1, 2, 4, 8, 16, 32]
    out = {}
    for v in values:
        label = next((f"<={b}" for b in bins if v <= b + 1e-6), ">32")
        out[label] = out.get(label, 0) + 1
    return out


def lyric_siblings(slots: list[dict]) -> int:
    """Text layers made from the same template on the same track as lyric lines are lyric lines too, even when the
    transcript did not match their words (the master's song heard differently, a line cut short). Live 2026-12-12
    (Effects_Test): 6 of the 9 "Overshoot Position" lines on V2 were taken as fixed titles and kept the master's words
    in the new songs. A layer the creator marked "same in every song" (reuse) stays as it is. Returns how many changed."""
    # The creator, 2026-12-12 (movinoug): "Just dance lyrics can be changed to the actual lyrics": the purple
    # "JUST DANCE!" layers (another template, same track as the lyric lines) are lyrics too. So a word layer on a
    # lyric track is a lyric line whatever its template.
    # A handle, link or credit (@artist, www.…) is never a lyric.
    lines = [x for x in slots if x["trackKind"] == "video" and (x.get("text") or {}).get("kind") == "lyric_line"]
    lyric = {(x.get("sequenceId"), x["trackIndex"], x.get("name")) for x in lines}
    track = {(x.get("sequenceId"), x["trackIndex"]) for x in lines}
    n = 0
    for x in slots:
        t = x.get("text") or {}
        words = (t.get("original") or "").strip()
        if (t.get("kind") == "static" and x.get("reuse") is None and x["trackKind"] == "video"
                and ((x.get("sequenceId"), x["trackIndex"], x.get("name")) in lyric
                     or ((x.get("sequenceId"), x["trackIndex"]) in track and words
                         and not re.match(r"^(@|#|www\.|https?:|©)", words, re.I)))):
            x["text"] = {**t, "kind": "lyric_line", "lyricSynced": False, "allCaps": (t.get("original") or "").isupper(),
                         "bySiblings": True}
            n += 1
    return n

