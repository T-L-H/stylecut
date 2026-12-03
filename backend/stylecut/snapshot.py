"""Project-state snapshot matching and diffing.

Premiere UXP exposes no persistent GUID for track items, and no events for
"effect added" / "parameter changed" (only VideoTrackEvent.TRACK_CHANGED etc.).
So the Learning Session takes snapshots of the readable project state and this
module infers what changed between them.

Everything produced here has observationSource="snapshot_diff". It is an
inference about state, not an observed user action: a removed effect may have
been deleted or undone, and the diff cannot tell which.
"""
from __future__ import annotations

import copy
import re
import itertools
import math
from typing import Any, Iterable

from .util import TICKS_PER_SECOND, new_id

_ref_counter = itertools.count(1)


def _t(v) -> int | None:
    return None if v is None else int(v)


def _clips(seq: dict) -> list[dict]:
    out = []
    for kind, tracks in (("video", seq.get("videoTracks", [])), ("audio", seq.get("audioTracks", []))):
        for tr in tracks:
            for c in tr.get("items", []):
                c.setdefault("trackKind", kind)
                c.setdefault("trackIndex", tr.get("index", 0))
                out.append(c)
    return out


def _media_key(c: dict) -> str:
    return c.get("projectItemId") or c.get("mediaPath") or f"name:{c.get('name')}"


def _source_range(c: dict) -> tuple[int, int]:
    i, o = _t(c.get("inTicks")), _t(c.get("outTicks"))
    if i is None or o is None:
        s, e = _t(c["startTicks"]), _t(c["endTicks"])
        return (s, e)
    return (min(i, o), max(i, o))


def _iou(a: tuple[int, int], b: tuple[int, int]) -> float:
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    union = max(a[1], b[1]) - min(a[0], b[0])
    return inter / union if union > 0 else (1.0 if a == b else 0.0)


def _exact(a: dict, b: dict) -> bool:
    return (a["trackKind"] == b["trackKind"] and a["trackIndex"] == b["trackIndex"]
            and _t(a["startTicks"]) == _t(b["startTicks"]) and _t(a["endTicks"]) == _t(b["endTicks"])
            and _t(a.get("inTicks")) == _t(b.get("inTicks")))


def new_ref() -> str:
    return f"clip-{new_id()[:8]}"


def assign_refs(seq: dict) -> dict:
    """Give every clip of a first snapshot a StyleCut ref."""
    for c in _clips(seq):
        if not c.get("ref"):
            c["ref"] = new_ref()
    return seq


def match(prev_seq: dict, cur_seq: dict) -> dict[str, tuple[str, str]]:
    """Carry refs from prev to cur. Returns {cur_ref: (prev_ref, certainty)}.

    certainty: "exact" (identical placement), "high" (same media, same track,
    overlapping source range), "medium" (same media, overlapping source, other track).
    """
    prev, cur = _clips(prev_seq), _clips(cur_seq)
    for c in prev:
        if not c.get("ref"):
            c["ref"] = new_ref()
    used_prev: set[int] = set()
    result: dict[str, tuple[str, str]] = {}
    pending = []
    for ci, c in enumerate(cur):
        for pi, p in enumerate(prev):
            if c["trackKind"] != p["trackKind"] or _media_key(c) != _media_key(p):
                continue
            if _exact(c, p):
                pending.append((0.0, ci, pi, "exact"))
                continue
            iou = _iou(_source_range(c), _source_range(p))
            if iou <= 0:
                continue
            same_track = c["trackIndex"] == p["trackIndex"]
            shift = abs(_t(c["startTicks"]) - _t(p["startTicks"])) / TICKS_PER_SECOND
            cost = (1 - iou) + (0 if same_track else 0.5) + min(shift, 60) / 600
            pending.append((cost, ci, pi, "high" if same_track else "medium"))
    pending.sort(key=lambda x: x[0])
    used_cur: set[int] = set()
    for cost, ci, pi, cert in pending:
        if ci in used_cur or pi in used_prev:
            continue
        used_cur.add(ci)
        used_prev.add(pi)
        cur[ci]["ref"] = prev[pi]["ref"]
        result[cur[ci]["ref"]] = (prev[pi]["ref"], cert)
    for ci, c in enumerate(cur):
        if ci not in used_cur:
            c["ref"] = new_ref()
    return result


# ---------------------------------------------------------------- diffing

def _component_keys(components: list[dict]) -> list[tuple[str, int]]:
    seen: dict[str, int] = {}
    keys = []
    for comp in sorted(components or [], key=lambda c: c.get("index", 0)):
        n = seen.get(comp["matchName"], 0)
        seen[comp["matchName"]] = n + 1
        keys.append((comp["matchName"], n))
    return keys


def components_by_key(components: list[dict]) -> dict[tuple[str, int], dict]:
    comps = sorted(components or [], key=lambda c: c.get("index", 0))
    return dict(zip(_component_keys(comps), comps))


def values_equal(a: Any, b: Any, tol: float = 1e-4) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(values_equal(a[k], b[k], tol) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(values_equal(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=tol, abs_tol=tol)
    return a == b


def param_state_equal(a: dict, b: dict) -> bool:
    return (values_equal(a.get("value"), b.get("value")) and bool(a.get("timeVarying")) == bool(b.get("timeVarying"))
            and values_equal([(k.get("ticks"), k.get("value")) for k in a.get("keyframes") or []],
                             [(k.get("ticks"), k.get("value")) for k in b.get("keyframes") or []]))


def _change(kind: str, clip: dict | None, before=None, after=None, confidence="medium", completeness="complete",
            sequence_id=None, **extra) -> dict:
    ch = {"type": kind, "clipRef": clip.get("ref") if clip else None,
          "trackKind": clip.get("trackKind") if clip else None,
          "trackIndex": clip.get("trackIndex") if clip else None,
          "sequenceId": sequence_id, "before": before, "after": after,
          "confidence": confidence, "completeness": completeness, "observationSource": "snapshot_diff"}
    ch.update(extra)
    return ch


def _placement(c: dict) -> dict:
    return {k: c.get(k) for k in ("trackKind", "trackIndex", "startTicks", "endTicks", "inTicks", "outTicks",
                                  "speed", "disabled", "name", "projectItemId", "mediaPath")}


def diff_sequence(prev: dict, cur: dict, unread: set | frozenset = frozenset()) -> list[dict]:
    """Diff two states of the same sequence. Mutates cur by assigning refs."""
    sid = cur.get("sequenceId")
    matches = match(prev, cur)
    prev_by_ref = {c["ref"]: c for c in _clips(prev)}
    cur_clips = _clips(cur)
    changes: list[dict] = []
    matched_prev = {pr for pr, _ in matches.values()}
    conf_of = {cr: ("high" if cert in ("exact", "high") else "medium") for cr, (pr, cert) in matches.items()}

    for c in cur_clips:
        if c["ref"] not in matches:
            changes.append(_change("clip_added", c, after=_placement(c), sequence_id=sid, confidence="high"))
            for comp in c.get("components") or []:
                pass  # components of a newly added clip are part of its after-state
            continue
        p = prev_by_ref[matches[c["ref"]][0]]
        conf = conf_of[c["ref"]]
        if (p["trackKind"], p["trackIndex"]) != (c["trackKind"], c["trackIndex"]):
            changes.append(_change("clip_track_changed", c, p["trackIndex"], c["trackIndex"], conf, sequence_id=sid))
        ds, de = _t(c["startTicks"]) - _t(p["startTicks"]), _t(c["endTicks"]) - _t(p["endTicks"])
        di = (_t(c.get("inTicks")) or 0) - (_t(p.get("inTicks")) or 0)
        do = (_t(c.get("outTicks")) or 0) - (_t(p.get("outTicks")) or 0)
        if ds == de and ds != 0 and di == 0 and do == 0:
            changes.append(_change("clip_moved", c, _placement(p), _placement(c), conf, sequence_id=sid,
                                   deltaSec=ds / TICKS_PER_SECOND))
        else:
            if ds != 0 or di != 0:
                changes.append(_change("clip_trimmed_head", c, _placement(p), _placement(c), conf, sequence_id=sid))
            if de != 0 or do != 0:
                changes.append(_change("clip_trimmed_tail", c, _placement(p), _placement(c), conf, sequence_id=sid))
        for field, kind in (("speed", "clip_speed_changed"), ("disabled", "clip_enabled_changed"),
                            ("reversed", "clip_reverse_changed")):
            if not values_equal(p.get(field), c.get(field)):
                changes.append(_change(kind, c, p.get(field), c.get(field), conf, sequence_id=sid))
        changes.extend(diff_components(p, c, conf, sid, unread))

    for p in _clips(prev):
        if p["ref"] not in matched_prev:
            changes.append(_change("clip_removed", p, before=_placement(p), sequence_id=sid, confidence="high"))

    # transitions (per track)
    for kind in ("videoTracks", "audioTracks"):
        pt = {(t.get("index")): t for t in prev.get(kind, [])}
        for tr in cur.get(kind, []):
            before = {_tkey(x) for x in (pt.get(tr.get("index"), {}).get("transitions") or [])}
            after = {_tkey(x) for x in (tr.get("transitions") or [])}
            for k in after - before:
                changes.append(_change("transition_added", None, None, dict(k), "medium", sequence_id=sid,
                                       trackKind=kind[:5], trackIndex=tr.get("index")))
            for k in before - after:
                changes.append(_change("transition_removed", None, dict(k), None, "medium", sequence_id=sid,
                                       trackKind=kind[:5], trackIndex=tr.get("index")))
    # sequence-level
    for field in ("frameWidth", "frameHeight", "timebase"):
        if prev.get(field) != cur.get(field) and prev.get(field) is not None:
            changes.append(_change("sequence_settings_changed", None, {field: prev.get(field)}, {field: cur.get(field)},
                                   "high", sequence_id=sid))
    if prev.get("hasObjectMask") != cur.get("hasObjectMask") and cur.get("hasObjectMask") is not None:
        changes.append(_change("object_mask_presence_changed", None, prev.get("hasObjectMask"), cur.get("hasObjectMask"),
                               "high", "presence_only", sequence_id=sid,
                               note="ObjectMaskUtils.hasObjectMask only reports presence; mask shape, clip and history are not exposed."))
    pm = {_mkey(m) for m in prev.get("markers") or []}
    cm = {_mkey(m) for m in cur.get("markers") or []}
    for k in cm - pm:
        changes.append(_change("marker_added", None, None, dict(k), "high", sequence_id=sid))
    for k in pm - cm:
        changes.append(_change("marker_removed", None, dict(k), None, "high", sequence_id=sid))
    return changes


def _tkey(t: dict) -> tuple:
    return tuple(sorted({"matchName": t.get("matchName"), "name": t.get("name"),
                         "startTicks": str(t.get("startTicks")), "endTicks": str(t.get("endTicks"))}.items()))


def _mkey(m: dict) -> tuple:
    return tuple(sorted({"name": m.get("name"), "startTicks": str(m.get("startTicks")),
                         "comments": m.get("comments", "")}.items()))


def diff_components(p: dict, c: dict, conf: str, sid, unread: set | frozenset = frozenset()) -> list[dict]:
    out = []
    pk, ck = components_by_key(p.get("components")), components_by_key(c.get("components"))
    for key in ck.keys() - pk.keys():
        out.append(_change("effect_added", c, None, ck[key], conf, sequence_id=sid, effectKey=list(key)))
    for key in pk.keys() - ck.keys():
        out.append(_change("effect_removed", c, pk[key], None, conf, sequence_id=sid, effectKey=list(key)))
    common_prev = [k for k in _component_keys(sorted(p.get("components") or [], key=lambda x: x.get("index", 0))) if k in ck]
    common_cur = [k for k in _component_keys(sorted(c.get("components") or [], key=lambda x: x.get("index", 0))) if k in pk]
    if common_prev != common_cur:
        out.append(_change("effects_reordered", c, [list(k) for k in common_prev], [list(k) for k in common_cur], conf,
                           sequence_id=sid))
    for key in ck.keys() & pk.keys():
        pp = {x["index"]: x for x in pk[key].get("params") or []}
        for prm in ck[key].get("params") or []:
            before = pp.get(prm["index"])
            if before is None:
                continue
            if prm.get("readable") is False or before.get("readable") is False:
                continue
            # a keyframe could not be read in one of the two snapshots (live 27.0: "Illegal Parameter type" now and
            # then): its keyframe list is incomplete, not changed
            if prm.get("keyframesIncomplete") or before.get("keyframesIncomplete") or \
                    (c.get("trackKind"), c.get("trackIndex"), ck[key].get("index"), prm["index"]) in unread:
                continue
            # Live finding (27.0): effects carry unnamed internal params (displayName "") whose values change
            # with every edit (e.g. 107058 -> 261302); they are not user edits. (" " is a real checkbox.)
            if prm.get("displayName") == "" and before.get("displayName") == "":
                continue
            if not param_state_equal(before, prm):
                kf = not values_equal(before.get("keyframes") or [], prm.get("keyframes") or [])
                out.append(_change("keyframes_changed" if kf else "param_changed", c, before, prm, conf,
                                   sequence_id=sid, effectKey=list(key), paramIndex=prm["index"],
                                   paramName=prm.get("displayName")))
    return out


def _unread_keyframes(*snaps: dict) -> set:
    """(trackKind, trackIndex, component key, param index) whose keyframes a snapshot failed to read, from its read
    errors ("<sequence>: video4.c6.p0.keyframe: …"; snapshots taken before the panel flagged the param itself).
    The error names the track, not the clip: the param is skipped on every clip of that track for this pair."""
    out = set()
    for sn in snaps:
        for e in (sn.get("completeness") or {}).get("errors") or []:
            m = re.search(r"(video|audio)(\d+)\.c(\d+)\.p(\d+)\.keyframe\b", str(e))
            if m:
                out.add((m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4))))
    return out


def diff_snapshots(prev: dict, cur: dict) -> list[dict]:
    """Diff two ProjectSnapshots. Sequences are matched by Premiere sequence guid."""
    prev_seqs = {s["sequenceId"]: s for s in prev.get("sequences", [])}
    out = []
    unread = _unread_keyframes(prev, cur)
    for s in cur.get("sequences", []):
        if s["sequenceId"] in prev_seqs:
            out.extend(diff_sequence(prev_seqs[s["sequenceId"]], s, unread))
        else:
            assign_refs(s)
            out.append(_change("sequence_added", None, None, {"name": s.get("name")}, "high", sequence_id=s["sequenceId"]))
    cur_ids = {s["sequenceId"] for s in cur.get("sequences", [])}
    for sid, s in prev_seqs.items():
        if sid not in cur_ids:
            out.append(_change("sequence_removed_or_unread", None, {"name": s.get("name")}, None, "low",
                               "unknown", sequence_id=sid,
                               note="Sequence absent from snapshot: deleted, closed, or not captured."))
    return out


def chain_refs(snapshots: Iterable[dict]) -> list[dict]:
    """Assign refs across an ordered list of snapshots (deep-copied) and return them."""
    out = []
    prev = None
    for snap in snapshots:
        snap = copy.deepcopy(snap)
        if prev is None:
            for s in snap.get("sequences", []):
                assign_refs(s)
        else:
            prev_seqs = {s["sequenceId"]: s for s in prev.get("sequences", [])}
            for s in snap.get("sequences", []):
                if s["sequenceId"] in prev_seqs:
                    match(prev_seqs[s["sequenceId"]], s)
                else:
                    assign_refs(s)
        out.append(snap)
        prev = snap
    return out
