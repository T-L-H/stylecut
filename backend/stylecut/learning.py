"""Learning Session analysis: editing history, experiments, retained vs abandoned.

Inputs (written by the Premiere panel, append-only JSONL + snapshot files):
  * raw listener events (observationSource="premiere_event"): what Premiere told us
  * ProjectSnapshots taken at start/interval/after events/bookmarks/stop
  * bookmarks (observationSource="manual_annotation")
  * optional visual observations (observationSource="visual_capture")

Outputs:
  * history: one chronological list mixing observed events and snapshot-inferred
    changes, each labelled with its source and confidence
  * experiments: per-clip groups of effect/parameter work with a status computed
    against the FINAL snapshot (the final reference edit has priority)

Premiere 2026 UXP exposes no undo/redo events, so a reversal is reported as
"removed" or "values_restored" with cause unknown; it is never claimed to be an Undo.
"""
from __future__ import annotations

import copy
from collections import defaultdict

from .snapshot import assign_refs, components_by_key, diff_snapshots, param_state_equal, _clips
from .util import new_id, parse_iso

DEFAULT_GROUP_GAP_SEC = 180.0


def analyze_session(session: dict, snapshots: list[dict], events: list[dict] | None = None,
                    bookmarks: list[dict] | None = None, *, sequence_id: str | None = None,
                    group_gap_sec: float = DEFAULT_GROUP_GAP_SEC) -> dict:
    events = events or []
    bookmarks = bookmarks or []
    snaps = sorted((copy.deepcopy(s) for s in snapshots), key=lambda s: parse_iso(s["timestamp"]))
    if not snaps:
        return {"history": [], "experiments": [], "summary": {"snapshots": 0}, "warnings": ["No snapshots recorded."]}
    sid = session["sessionId"]
    seq_id = sequence_id or session.get("referenceSequenceId")
    for s in snaps[0].get("sequences", []):
        assign_refs(s)

    # 1. diff consecutive snapshots (refs flow forward through `match`); edits inside sequences nested in the
    #    reference (the creator nests everything to zoom the whole thing) count as edits of the reference

    inferred: list[dict] = []
    mask_events: list[dict] = []
    for prev, cur in zip(snaps, snaps[1:]):
        step = []
        for ch in diff_snapshots(prev, cur):
            if seq_id and ch.get("sequenceId") not in (_tree_ids(prev, seq_id) | _tree_ids(cur, seq_id) | {None}):
                continue
            ev = _as_event(ch, sid, cur)
            inferred.append(ev)
            step.append(ev)
        if any(e["eventType"] == "diff.object_mask_presence_changed" and e["afterState"] is True for e in step):
            mask_events.append(_attribute_object_mask(step, _seq(cur, seq_id), cur, bookmarks))
    first = snaps[0]
    final = snaps[-1]
    final_seq = _seq(final, seq_id)
    first_seq = _seq(first, seq_id)
    final_view, first_view = _with_nests(final, seq_id), _with_nests(first, seq_id)

    # 2. experiments
    experiments = build_experiments(sid, inferred, first_view, final_view, group_gap_sec)
    exp_of_event = {eid: e["experimentId"] for e in experiments for eid in e["operations"]}

    # 3. history: merge sources, annotate retained/abandoned through experiment status
    status_of = {e["experimentId"]: e["experimentStatus"] for e in experiments}
    history = []
    for ev in events:
        history.append({**ev, "observationSource": ev.get("observationSource", "premiere_event"),
                        "retainedInFinal": None})
    for ev in inferred:
        exp = exp_of_event.get(ev["eventId"])
        ev["experimentId"] = exp
        ev["retainedInFinal"] = _retained_flag(ev, final_view, status_of.get(exp))
        history.append(ev)
    snaps_by_id = {s["snapshotId"]: s for s in snaps}
    for b in bookmarks:
        clip_id = b.get("clipId") or _resolve_locator(b, snaps_by_id.get(b.get("snapshotId")), seq_id)
        history.append({"eventId": b["bookmarkId"], "sessionId": sid, "timestamp": b["timestamp"],
                        "eventType": "bookmark", "sequenceId": b.get("sequenceId"), "clipId": clip_id,
                        "observationSource": "manual_annotation", "confidence": "high", "completeness": "complete",
                        "detail": b.get("note", ""), "category": b.get("category"), "retainedInFinal": None})
    history.sort(key=lambda e: parse_iso(e["timestamp"]))

    warnings = []
    gaps = _snapshot_gaps(snaps)
    if gaps:
        warnings.append(f"{len(gaps)} gap(s) longer than 10 minutes between snapshots; changes inside a gap "
                        "are collapsed into one net change and intermediate experiments are invisible.")
    if any(s.get("completeness", {}).get("errors") for s in snaps):
        warnings.append("Some snapshots were incomplete (read errors); affected properties are omitted.")
    if final_seq and final_seq.get("hasObjectMask"):
        warnings.append("The final sequence contains Object Mask(s). Premiere's UXP API reports only presence "
                        "(ObjectMaskUtils.hasObjectMask); mask shapes, the masked clip and refinement history "
                        "cannot be read or reproduced and must be recreated manually.")
    masked_refs = _masked_clips(mask_events, final_seq)
    if final_seq and final_seq.get("hasObjectMask") and not masked_refs:
        warnings.append("An Object Mask exists but StyleCut could not tell which clip has it. Bookmark the clip "
                        "(category: masking) next time, or mark it in the Blueprint.")
    counts = defaultdict(int)
    for e in experiments:
        counts[e["experimentStatus"]] += 1
    return {
        "sessionId": sid,
        "sequenceId": seq_id,
        "history": history,
        "experiments": experiments,
        "finalSnapshotId": final["snapshotId"],
        "finalSequence": final_seq,
        "objectMaskEvents": mask_events,
        "objectMaskedClips": masked_refs,
        # in-memory only (not written): the snapshots with clip refs, for linking recordings to clips
        "snapshotsWithRefs": snaps,
        "summary": {"snapshots": len(snaps), "observedEvents": len(events), "inferredChanges": len(inferred),
                    "bookmarks": len(bookmarks), "experiments": dict(counts)},
        "warnings": warnings,
    }


def _attribute_object_mask(step: list[dict], seq: dict | None, snap: dict, bookmarks: list[dict]) -> dict:
    """Which clip received the Object Mask that appeared in this snapshot step?

    The API only reports presence, so evidence is ranked and labelled:
      1. clips whose effect stack changed in the same step         -> medium
      2. clips selected when the snapshot was taken                  -> low
      3. a "masking" bookmark within 2 minutes that names a clip     -> low
    """
    changed = sorted({e["clipId"] for e in step if e.get("clipId") and e["eventType"] in (
        "diff.effect_added", "diff.param_changed", "diff.keyframes_changed", "diff.effects_reordered")})
    if len(changed) == 1:
        return {"snapshotId": snap["snapshotId"], "timestamp": snap["timestamp"], "clipRef": changed[0],
                "evidence": "effect stack changed in the same step", "confidence": "medium", "candidates": changed}
    selected = []
    if seq:
        for loc in seq.get("selection") or []:
            for c in _clips(seq):
                if c["trackKind"] == loc.get("trackKind") and c["trackIndex"] == loc.get("trackIndex") \
                        and str(c["startTicks"]) == str(loc.get("startTicks")):
                    selected.append(c.get("ref"))
    pool = [r for r in selected if not changed or r in changed] or selected
    if len(pool) == 1:
        return {"snapshotId": snap["snapshotId"], "timestamp": snap["timestamp"], "clipRef": pool[0],
                "evidence": "clip selected when the mask appeared", "confidence": "low", "candidates": changed or selected}
    t = parse_iso(snap["timestamp"])
    for b in bookmarks:
        if b.get("category") == "masking" and abs((parse_iso(b["timestamp"]) - t).total_seconds()) <= 120:
            ref = b.get("clipId") or _resolve_locator(b, {"sequences": [seq]} if seq else None, seq.get("sequenceId") if seq else None)
            if ref:
                return {"snapshotId": snap["snapshotId"], "timestamp": snap["timestamp"], "clipRef": ref,
                        "evidence": "masking bookmark", "confidence": "low", "candidates": [ref]}
    return {"snapshotId": snap["snapshotId"], "timestamp": snap["timestamp"], "clipRef": None,
            "evidence": "ambiguous" if (changed or selected) else "no evidence", "confidence": "manual_review",
            "candidates": changed or selected}


def _masked_clips(mask_events: list[dict], final_seq: dict | None) -> list[dict]:
    """Attributed masks whose clip still exists in a final sequence that still has an Object Mask."""
    if not final_seq or not final_seq.get("hasObjectMask"):
        return []
    final_refs = {c.get("ref") for c in _clips(final_seq)}
    out, seen = [], set()
    for e in mask_events:
        if e["clipRef"] and e["clipRef"] in final_refs and e["clipRef"] not in seen:
            seen.add(e["clipRef"])
            out.append({"clipRef": e["clipRef"], "confidence": e["confidence"], "evidence": e["evidence"]})
    return out


def _resolve_locator(bookmark: dict, snap: dict | None, seq_id: str | None) -> str | None:
    """Map the panel's selection locator (video track index + start ticks) to a StyleCut clip ref."""
    locs = bookmark.get("clipLocators") or []
    seq = _seq(snap, seq_id) if snap else None
    if not locs or not seq:
        return None
    loc = locs[0]
    for c in _clips(seq):
        if c["trackKind"] == "video" and c["trackIndex"] == loc.get("trackIndex") and str(c["startTicks"]) == str(loc.get("startTicks")):
            return c.get("ref")
    return None


def _tree_ids(snap: dict, seq_id: str | None) -> set[str]:
    """The reference and every sequence nested in it (at any depth) that this snapshot holds."""
    by_id = {s["sequenceId"]: s for s in snap.get("sequences", [])}
    out, todo = set(), [seq_id] if seq_id else []
    while todo:
        sid = todo.pop()
        if sid in out:
            continue
        out.add(sid)
        todo.extend(c["nestedSequenceId"] for c in _clips(by_id.get(sid) or {}) if c.get("nestedSequenceId"))
    return out


def _with_nests(snap: dict, seq_id: str | None) -> dict | None:
    """The reference with its nested sequences' tracks appended (same clip objects), for clip lookups by ref."""
    top = _seq(snap, seq_id)
    if not top:
        return top
    by_id = {s["sequenceId"]: s for s in snap.get("sequences", [])}
    view = {**top, "videoTracks": list(top.get("videoTracks", [])), "audioTracks": list(top.get("audioTracks", []))}
    for sid in _tree_ids(snap, top["sequenceId"]) - {top["sequenceId"]}:
        if sid in by_id:
            view["videoTracks"] += by_id[sid].get("videoTracks", [])
            view["audioTracks"] += by_id[sid].get("audioTracks", [])
    return view


def _seq(snap: dict, seq_id: str | None) -> dict | None:
    seqs = snap.get("sequences", [])
    if seq_id:
        return next((s for s in seqs if s["sequenceId"] == seq_id), None)
    return seqs[0] if seqs else None


def _as_event(ch: dict, session_id: str, snap: dict) -> dict:
    return {
        "eventId": new_id(), "sessionId": session_id, "timestamp": snap["timestamp"],
        "eventType": f"diff.{ch['type']}", "sequenceId": ch.get("sequenceId"), "clipId": ch.get("clipRef"),
        "trackId": f"{ch.get('trackKind')}:{ch.get('trackIndex')}" if ch.get("trackKind") else None,
        "beforeState": ch.get("before"), "afterState": ch.get("after"),
        "observationSource": "snapshot_diff", "confidence": ch.get("confidence", "medium"),
        "completeness": ch.get("completeness", "complete"), "snapshotId": snap["snapshotId"],
        "effectKey": ch.get("effectKey"), "paramIndex": ch.get("paramIndex"), "paramName": ch.get("paramName"),
        "detail": ch.get("note", ""),
    }


def _final_clip(final_seq: dict | None, ref: str | None) -> dict | None:
    if not final_seq or not ref:
        return None
    return next((c for c in _clips(final_seq) if c.get("ref") == ref), None)


def _retained_flag(ev: dict, final_seq: dict | None, exp_status: str | None):
    t = ev["eventType"]
    clip = _final_clip(final_seq, ev.get("clipId"))
    if t == "diff.clip_removed":
        return False
    if t.startswith("diff.clip_"):
        return clip is not None
    if t in ("diff.effect_added", "diff.param_changed", "diff.keyframes_changed"):
        if clip is None:
            return False
        key = tuple(ev.get("effectKey") or ())
        comps = components_by_key(clip.get("components"))
        if key not in comps:
            return False
        if t == "diff.effect_added":
            return True
        prm = next((p for p in comps[key].get("params") or [] if p["index"] == ev.get("paramIndex")), None)
        return prm is not None and ev.get("afterState") is not None and param_state_equal(prm, ev["afterState"])
    if t == "diff.effect_removed":
        return None if clip is None else tuple(ev.get("effectKey") or ()) not in components_by_key(clip.get("components"))
    return None


# ------------------------------------------------------------------ experiments

def build_experiments(session_id: str, inferred: list[dict], first_seq: dict | None, final_seq: dict | None,
                      group_gap_sec: float) -> list[dict]:
    """Group effect/param work per clip into experiments separated by idle gaps."""
    relevant = [e for e in inferred if e["eventType"] in (
        "diff.effect_added", "diff.effect_removed", "diff.param_changed", "diff.keyframes_changed",
        "diff.effects_reordered", "diff.clip_added", "diff.clip_removed")]
    by_clip: dict[str, list[dict]] = defaultdict(list)
    for e in relevant:
        if e.get("clipId"):
            by_clip[e["clipId"]].append(e)
    experiments = []
    first_clips = {c.get("ref"): c for c in (_clips(first_seq) if first_seq else [])}
    for ref, evs in by_clip.items():
        evs.sort(key=lambda e: parse_iso(e["timestamp"]))
        groups, cur = [], [evs[0]]
        for e in evs[1:]:
            gap = (parse_iso(e["timestamp"]) - parse_iso(cur[-1]["timestamp"])).total_seconds()
            if gap > group_gap_sec:
                groups.append(cur)
                cur = [e]
            else:
                cur.append(e)
        groups.append(cur)
        for g in groups:
            # A lone clip_added with no effect work is ordinary timeline editing, not an experiment.
            if all(e["eventType"] in ("diff.clip_added",) for e in g):
                continue
            experiments.append(_experiment(session_id, ref, g, first_clips.get(ref), _final_clip(final_seq, ref)))
    # sequence-level Object Mask presence changes become presence-only experiments
    om = [e for e in inferred if e["eventType"] == "diff.object_mask_presence_changed"]
    if om:
        final_has = bool(final_seq and final_seq.get("hasObjectMask"))
        experiments.append({
            "experimentId": new_id(), "sessionId": session_id, "affectedClipIds": [],
            "startEventId": om[0]["eventId"], "endEventId": om[-1]["eventId"],
            "startedAt": om[0]["timestamp"], "endedAt": om[-1]["timestamp"],
            "operations": [e["eventId"] for e in om], "subject": "object_mask(presence only)",
            "beforeState": om[0]["beforeState"], "finalState": final_has,
            "experimentStatus": "retained" if final_has else "abandoned",
            "reversalCause": "not_applicable" if final_has else "unknown_inferred",
            "confidence": "low", "observationSource": "snapshot_diff",
            "notes": "Only sequence-level presence is observable; the masked clip and mask data are unknown.",
        })
    experiments.sort(key=lambda e: parse_iso(e["startedAt"]))
    return experiments


def _experiment(session_id: str, ref: str, evs: list[dict], first_clip: dict | None, final_clip: dict | None) -> dict:
    subjects: dict[tuple, dict] = {}
    for e in evs:
        key = tuple(e.get("effectKey") or ("timeline", 0))
        s = subjects.setdefault(key, {"added": False, "removed": False, "changed": False, "before": None})
        if e["eventType"] == "diff.effect_added":
            s["added"] = True
            s["removed"] = False
        elif e["eventType"] == "diff.effect_removed":
            s["removed"] = True
            if s["before"] is None:
                s["before"] = e["beforeState"]
        elif e["eventType"] in ("diff.param_changed", "diff.keyframes_changed"):
            s["changed"] = True
            s.setdefault("paramBefore", {}).setdefault(e.get("paramIndex"), e["beforeState"])
    final_comps = components_by_key(final_clip.get("components")) if final_clip else {}
    statuses = []
    for key, s in subjects.items():
        if key == ("timeline", 0):
            continue
        if final_clip is None:
            statuses.append("abandoned")
        elif key in final_comps:
            if s["changed"] and not s["added"] and _params_restored(final_comps[key], s.get("paramBefore", {})):
                statuses.append("reverted")
            else:
                statuses.append("retained")
        else:
            statuses.append("abandoned")
    clip_removed = any(e["eventType"] == "diff.clip_removed" for e in evs) and final_clip is None
    if not statuses:
        status = "abandoned" if clip_removed else "uncertain"
    elif all(s == "retained" for s in statuses):
        status = "retained"
    elif all(s == "abandoned" for s in statuses):
        status = "abandoned"
    elif all(s == "reverted" for s in statuses):
        status = "reverted"
    elif any(s == "retained" for s in statuses):
        status = "partially_retained"
    else:
        status = "abandoned"
    cause = {"abandoned": "removed", "reverted": "values_restored"}.get(status, "not_applicable")
    named = [f"effect:{k[0]}" for k in subjects if k != ("timeline", 0)]
    return {
        "experimentId": new_id(), "sessionId": session_id, "affectedClipIds": [ref],
        "startEventId": evs[0]["eventId"], "endEventId": evs[-1]["eventId"],
        "startedAt": evs[0]["timestamp"], "endedAt": evs[-1]["timestamp"],
        "operations": [e["eventId"] for e in evs],
        "subject": ", ".join(named) or "clip",
        "subjectStatuses": {f"{k[0]}#{k[1]}": st for k, st in zip([k for k in subjects if k != ("timeline", 0)], statuses)},
        "beforeState": {"components": [c.get("matchName") for c in (first_clip or {}).get("components") or []]},
        "finalState": {"components": [c.get("matchName") for c in (final_clip or {}).get("components") or []]}
        if final_clip else None,
        "experimentStatus": status, "reversalCause": cause,
        "confidence": "medium", "observationSource": "snapshot_diff",
        "notes": "Inferred from snapshot differences. Whether a reversal came from Undo or a manual edit is unknown.",
    }


def _params_restored(final_comp: dict, param_before: dict) -> bool:
    final_params = {p["index"]: p for p in final_comp.get("params") or []}
    for idx, before in param_before.items():
        fp = final_params.get(idx)
        if fp is None or before is None or not param_state_equal(fp, before):
            return False
    return bool(param_before)


def _snapshot_gaps(snaps: list[dict], limit_sec: float = 600) -> list[tuple[str, str]]:
    out = []
    for a, b in zip(snaps, snaps[1:]):
        if (parse_iso(b["timestamp"]) - parse_iso(a["timestamp"])).total_seconds() > limit_sec:
            out.append((a["snapshotId"], b["snapshotId"]))
    return out
