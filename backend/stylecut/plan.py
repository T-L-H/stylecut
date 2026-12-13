"""Generation planning: turn Blueprint + target song analysis + mapping into a
fully resolved GenerationPlan the Premiere panel executes literally.

Time mapping (reference song time -> target song time), in priority order:
  1. section: the slot's section label + occurrence exists in the target song
     (e.g. 2nd chorus -> 2nd chorus); position inside the section by beats
  2. beat: same global beat index in the target song (keeps the rhythm)
  3. scale: no beat grid -> proportional scaling of song time (low confidence)
Times before the song starts (lead-in) are kept absolute.

Replication modes (decisions.py): "adaptive" (default) maps cuts as above; "strict" keeps every cut at the same
song time as the master (only the footage becomes the target song's takes), trims at the end of the target song and
never fills extra sections. Per-decision overrides choose the mode for cuts separately.
Each placement records the method and a confidence. Nothing is invented: target
sections with no reference counterpart are reported, or (opt-in) filled by
repeating the reference slots of the same label, which is reported too.
"""
from __future__ import annotations

from .production import Production
from . import lyrics as lyr
from .timing import beat_to_time, find_occurrence, snap, time_to_beat
from .util import new_id
from .decisions import resolve_modes
from . import anchors as anc_mod

TICKS_PER_SECOND = 254016000000
from . import impacts

_ORDER = {"high": 0, "medium": 1, "low": 2, "manual_review": 3}


def _worst(*c: str) -> str:
    return max(c, key=lambda x: _ORDER[x])


def map_song_time(ref: dict | None, tgt: dict | None, anchor: dict) -> tuple[float, str, str]:
    """Return (target_song_sec, method, confidence)."""
    s = anchor["songSec"]
    if s < 0:
        return s, "absolute_lead_in", "high"
    if ref and tgt:
        label, occ = anchor.get("sectionLabel"), anchor.get("sectionOccurrence")
        if label and occ is not None and anchor.get("beatInSection") is not None:
            i, sec = find_occurrence(tgt, label, occ)
            if sec is None and any(x.get("label") for x in tgt.get("sections") or []):
                # the target has its own labelled sections but not this one (e.g. no second verse): following the
                # song's sections means there is no place for it; a beat-count guess would land in another section
                return None, "no_counterpart", "manual_review"
            if sec is not None:
                start_beat = time_to_beat(tgt, sec["startSec"])
                t = beat_to_time(tgt, start_beat + anchor["beatInSection"])
                conf = "high" if sec.get("labelSource") == "user" else "medium"
                if t > sec["endSec"] + 1e-3:
                    return sec["endSec"], "section_clamped", "low"
                return t, "section", conf
        if anchor.get("globalBeat") is not None and ref.get("beatTimes") and tgt.get("beatTimes"):
            return beat_to_time(tgt, anchor["globalBeat"]), "beat", "medium"
    if ref and tgt and ref.get("durationSec"):
        return s * tgt["durationSec"] / ref["durationSec"], "scale", "low"
    return s, "absolute", "low"



def song_start_point(song: dict) -> float | None:
    """Where this song's made sequence starts in the song: the creator's chosen start ("startAtSec"), else the start
    of the part they recorded on the phone ("recordStartSec"/"recordEndSec", Kit ProductionStore; a part that starts
    at 0 stores no start). Live finding (2026-12-12, Full Test): with only a recorded part, clips were matched by
    section across the whole song, the two songs shared no section names, and song 2 came out empty. The footage only
    covers the recorded part, so that part is where the song starts. None = no start point (match by sections)."""
    if song.get("startAtSec") is not None:
        return float(song["startAtSec"])
    if song.get("recordStartSec") is not None or song.get("recordEndSec") is not None:
        return float(song.get("recordStartSec") or 0.0)
    return None

def build_plan(blueprint: dict, mapping: dict, production: Production, target_song_id: str,
               ref_music: dict | None, tgt_music: dict | None, *, aspect_ratio: dict | None = None,
               fps: float | None = None, fill_unmatched_sections: bool = False, name_suffix: str = "",
               tgt_lyrics: dict | None = None, mode: str | None = None, decision_modes: dict | None = None,
               rejected: dict | None = None, anchors: dict | None = None, word_choices: dict | None = None,
               user_placements: dict | None = None, moves: dict | None = None, ref_moves: dict | None = None) -> dict:
    """rejected: decisions.rejections(record) — what the user marked "not my style" is left out or flagged.
    anchors: anchors.slot_anchors(record) — in Adaptive, each cut / text edge lands at the creator's exact offset from
    the same kind of drum hit or beat in this song (anchors.py). Strict and fixed slots keep their times.
    word_choices: {slotId: {"wordStart", "wordCount"}} — which words of this song's line a "some words" text shows,
    as the creator answered on the phone (otherwise the same position in the line as in the master).
    moves / ref_moves: {takeId: the performer's movements in song seconds} for this song's takes / the master's
    (movement.in_song). An edit anchored to a movement looks for it in the take it shows (text: in any take of
    this song); keyframes timed to a movement inside a clip follow it too (anchors.move_warp)."""
    target = production.song(target_song_id)
    # blueprints learned before lyric_siblings existed: the same rule when planning
    from .blueprint import lyric_siblings
    blueprint = {**blueprint, "slots": [dict(x) for x in blueprint["slots"]]}
    lyric_siblings(blueprint["slots"])
    rej_slots = (rejected or {}).get("slots") or {}
    modes = resolve_modes(mode, decision_modes)
    strict_cuts = modes["cut"] == "strict"
    if strict_cuts:
        fill_unmatched_sections = False
    fps = fps or blueprint.get("fps")
    entries = {e["slotId"]: e for e in mapping["entries"]}
    lead = blueprint.get("songStartSec", 0.0)
    # The creator chose where this song starts (song "startAtSec"): the master's song time moves over by the same
    # offset (the master's own song in-point lands there) instead of following sections; Adaptive still lands each
    # cut and word on this song's own hits and beats (anchors) from there.
    start_at = song_start_point(target)
    if start_at is not None:
        fill_unmatched_sections = False
        shift = float(start_at) - float(blueprint.get("songInSec") or 0.0)

        def map_time(ref, tgt, anchor):
            # one offset for everything, lead-in included: the made sequence is the master's stretch of song, moved
            return anchor["songSec"] + shift, "song_start_offset", "high"
    else:
        map_time = map_song_time
    # sequence time of song time 0 in the made sequence. Live finding (2026-12-09, short2 benchmark): with a start
    # point the song plays from there at the master's song start, so song time startAtSec sits where the master's
    # song in-point sat (not 16 s into the sequence).
    seq0 = lead - (float(start_at) if start_at is not None else 0.0)
    warnings: list[str] = []
    placements = []

    def _map_end(start_anchor, end_anchor):
        """A clip that ends on the first beat of a later section ends where its own section ends in this song, even
        when the song continues with a different section (or has no such section)."""
        te = map_time(ref_music, tgt_music, end_anchor)
        if start_at is not None:
            return te
        sl, so = start_anchor.get("sectionLabel"), start_anchor.get("sectionOccurrence")
        crosses = (end_anchor.get("sectionLabel"), end_anchor.get("sectionOccurrence")) != (sl, so)
        at_start = end_anchor.get("beatInSection") is not None and abs(end_anchor["beatInSection"]) < 1e-3
        if tgt_music and sl and so is not None and crosses and (at_start or te[0] is None):
            _, sec = find_occurrence(tgt_music, sl, so)
            if sec is not None and (te[0] is None or abs(te[0] - sec["endSec"]) > 1e-3):
                return sec["endSec"], "section_end", "high" if sec.get("labelSource") == "user" else "medium"
        if te[0] is None:   # spans into a section this song does not have: stop at the song's end of the clip's section
            return (tgt_music or {}).get("durationSec") or 0.0, "no_counterpart", "manual_review"
        return te

    def place(slot, start_anchor, end_anchor, extra_warn=None, forced=None):
        e = entries.get(slot["slotId"])
        if e is None or e["status"] in ("missing", "excluded"):
            if e and e["status"] == "missing":
                warnings.append(f"Slot {slot.get('name') or slot['slotId']}: {e['reason']}")
            return None
        ts, m1, c1 = map_time(ref_music, tgt_music, start_anchor) if not forced else forced[0]
        label = slot.get("name") or slot["slotId"]
        if ts is None:
            sec = start_anchor.get("sectionLabel")
            warnings.append(f"{label} at {start_anchor['absSec']:.1f}s in the master: this song has no "
                            f"{_ordinal(start_anchor.get('sectionOccurrence'))}{sec}, so it is left out (Strict keeps the master's times).")
            return None
        te, m2, c2 = _map_end(start_anchor, end_anchor) if not forced else forced[1]
        w = list(extra_warn or [])
        anc = (anchors or {}).get(slot["slotId"]) if not forced else None
        if slot["role"] == "text":
            here_moves = [m for ms in (moves or {}).values() for m in ms]
        else:
            here_moves = (moves or {}).get(e.get("takeId")) or []
        if anc and tgt_music:
            ts2, how, note = anc_mod.place(ts, anc.get("start"), tgt_music, moves=here_moves)
            if how:
                ts, m1 = ts2, how
            if note:
                w.append(note)
            if slot["role"] == "text" and anc.get("end"):
                te2, how2, note2 = anc_mod.place(te, anc.get("end"), tgt_music, moves=here_moves)
                # live (short2): a 0.23 s word whose start follows a kick and end a beat collapsed to one frame in
                # movinoug (no kick there, so both edges found the same beat). An end that leaves less than half the
                # master's length is not used: the word keeps the master's length from its start.
                ref_len_ = end_anchor["absSec"] - start_anchor["absSec"]
                if how2 and te2 - ts >= max(1.0 / fps if fps else 0.01, 0.5 * ref_len_):
                    te, m2 = te2, how2
                if note2 and note2 != note:
                    w.append(note2)
            if te - ts < (1.0 / fps if fps else 0.01):
                te = ts + (end_anchor["absSec"] - start_anchor["absSec"])
        seq_s, seq_e = snap(ts + seq0, fps), snap(te + seq0, fps)
        if tgt_music and te > tgt_music["durationSec"] + 0.5 and slot["role"] != "song_audio":
            w.append("extends past the end of the target song")
        if seq_e - seq_s < (1.0 / fps if fps else 0.01):
            warnings.append(f"{label} at {start_anchor['absSec']:.1f}s in the master: no room for it in this song's "
                            f"{start_anchor.get('sectionLabel') or 'timing'} (it is shorter), so it is left out.")
            return None
        conf = _worst(c1, c2, e["confidence"])
        # source in point
        src_in = slot.get("sourceInSec") or 0.0
        # a clip the creator swapped for this song's own footage plays in sync with the song (placements.reuse_*)
        if slot["sourceTiming"] == "song_locked" or e.get("songLocked"):
            if slot["role"] == "song_audio":
                src_in = max(0.0, ts) if ts >= 0 else 0.0
            else:
                take = production.take(e["takeId"]) if e.get("takeId") else None
                from .movement import sync_offset  # applied offset, else the phone's scheduled song start
                off = sync_offset(take)
                if off is None:
                    w.append("no sync offset for target take; source in copied from reference")
                    conf = "manual_review"
                else:
                    src_in = ts - off + (slot.get("slipSec") or 0.0)
                    if src_in < 0:
                        w.append(f"take starts {-src_in:.2f}s too late for this position; source in clamped to 0")
                        src_in = 0.0
                        conf = _worst(conf, "low")
                    # takes may cover only part of the song (the user picked a clip to record)
                    asset = production.asset_or_none((take or {}).get("assetId")) if take else None
                    take_len = (asset or {}).get("durationSec")
                    if take_len and src_in + (te - ts) > take_len + 0.1:
                        w.append(f"take ends {src_in + (te - ts) - take_len:.2f}s before this clip does (it covers the song "
                                 f"from {max(0.0, off):.1f}s to {off + take_len:.1f}s); record that part or shorten the clip")
                        conf = _worst(conf, "low")
        text = None
        if slot["role"] == "text" and slot.get("text") and slot["text"].get("readable") is False:
            # Words unreadable (Type-tool text, live 27.0): keep the layer from the clone, retimed, words unchanged.
            note = "text not readable through Premiere's API; layer kept with its original words, check them"
            w.append(note)
            conf = _worst(conf, "low")
            # where it sits in each song: the panel reads the master's words on screen (StyleCut Bridge) and asks
            # master_word for this song's words at this point
            text = {"text": None, "kind": "unreadable", "original": None, "note": note,
                    "refSongSec": start_anchor.get("songSec"), "songSec": ts, "songEndSec": te}
        elif slot["role"] == "text" and slot.get("text"):
            role = slot["text"]
            wc = (word_choices or {}).get(slot["slotId"])
            if wc and role.get("kind") == "lyric_words":
                role = {**role, "wordStart": int(wc["wordStart"]), "wordCount": int(wc["wordCount"]), "fromEnd": 10 ** 6}
            rep = lyr.replacement(role, ts, tgt_lyrics, target["name"], window=(ts, te))
            if wc and role is not slot["text"]:
                rep["note"] = f"{rep['note']} (your pick on the phone)"
            if rep["confidence"] == "manual_review" and not rep["text"]:
                warnings.append(f"Text '{slot['text']['original']}' at {seq_s:.1f}s dropped: {rep['note']}.")
                return None
            # lyric-synced in the reference -> follow the target's sung timing, when it is sung near this spot. Live
            # (short2): a word sung 4 s earlier in the line landed before the edit's start (Premiere: "Invalid
            # parameter"); such a word stays at its beat-anchored time.
            if "start" in rep and abs(rep["start"] - ts) <= 1.0 and rep["start"] + seq0 >= 0:
                seq_s, seq_e = snap(rep["start"] + seq0, fps), snap(rep["end"] + seq0, fps)
            elif "start" in rep:
                w.append("sung too far from this spot in the new song; kept at its beat")
            conf = _worst(conf, rep["confidence"])
            if not slot["text"].get("uniformStyling", True):
                w.append("text layer had mixed styling; replacing the words applies one style to all of them")
            if rep["confidence"] == "manual_review":
                w.append(rep["note"])
            text = {"text": rep["text"], "kind": slot["text"]["kind"], "original": slot["text"]["original"],
                    "note": rep["note"]}
        asset = production.asset_or_none(e.get("assetId"))
        ref_len = end_anchor["absSec"] - start_anchor["absSec"]
        out = {
            "slotId": slot["slotId"], "name": slot.get("name"), "role": slot["role"],
            "sequenceId": slot.get("sequenceId") or blueprint.get("referenceSequenceId"),
            "nestedSequenceId": slot.get("nestedSequenceId"),
            "trackKind": slot["trackKind"], "trackIndex": slot["trackIndex"],
            "assetId": e.get("assetId"), "takeId": e.get("takeId"),
            "mediaPath": asset.get("relativePath") if asset else None,
            "reuseProjectItemId": e.get("reuseProjectItemId"),
            "startSec": round(seq_s, 6), "endSec": round(seq_e, 6), "sourceInSec": round(src_in, 6),
            "speed": slot.get("speed"), "disabled": slot.get("disabled"),
            "refStartSec": start_anchor["absSec"], "refEndSec": end_anchor["absSec"],
            "refSourceInSec": slot.get("sourceInSec"),
            "components": slot.get("components") or [],
            "timeScale": round((seq_e - seq_s) / ref_len, 6) if ref_len > 0 else 1.0,
            **({"timeWarp": tw} if (tw := (anc_mod.time_warp(ref_music, tgt_music, start_anchor["songSec"], end_anchor["songSec"],
                                                             seq_s - seq0, seq_e - seq0)
                                           if not forced and slot.get("speed") in (None, 1, 1.0) and start_anchor["songSec"] >= 0
                                           and any(c.get("keyframes") or any(pp.get("keyframes") for pp in c.get("params") or [])
                                                   for c in slot.get("components") or []) else None)) else {}),
            "text": text,
            "uiAssist": ([{"action": "object_mask", "clipConfidence": slot["objectMask"]["confidence"],
                           "evidence": slot["objectMask"]["evidence"],
                           **({"tracking": slot["objectMask"]["tracking"]} if slot["objectMask"].get("tracking") else {}),
                           **({"assignTo": slot["objectMask"]["assignTo"]} if slot["objectMask"].get("assignTo") else {})}]
                         if slot.get("objectMask") else [])
                        + [{"action": "replay", "recipeId": r["recipeId"], "label": r["label"], "steps": r["steps"],
                            "expect": r["expect"]} for r in slot.get("recipes") or []],
            "mappingMethod": m1 if m1 == m2 else f"{m1}/{m2}",
            "confidence": conf, "warnings": w,
        }
        # keyframes the creator timed to a movement inside this clip (a zoom on a clap) follow that movement
        if not forced and ref_moves and here_moves and slot["role"] != "text" and slot.get("speed") in (None, 1, 1.0):
            kf = [float(k["ticks"]) / TICKS_PER_SECOND - (slot.get("sourceInSec") or 0.0)
                  for c in slot.get("components") or [] for pp in (c.get("params") or [c])
                  for k in (pp.get("keyframes") or []) if k.get("ticks") is not None]
            if kf and start_anchor["songSec"] >= 0:
                tw2, notes = anc_mod.move_warp(ref_moves.get(slot.get("sourceTakeId")), here_moves, kf,
                                               start_anchor["songSec"], end_anchor["songSec"], seq_s - seq0, seq_e - seq0,
                                               base=out.get("timeWarp"))
                if tw2 and tw2 != out.get("timeWarp"):
                    out["timeWarp"] = tw2
                    out["movementKeyframes"] = True
                out["warnings"] += notes
        return out

    tgt_len = (tgt_music or {}).get("durationSec")
    for slot in blueprint["slots"]:
        fixed = (slot.get("reuse") or {}).get("timing") == "fixed"
        if fixed:
            # "Same position": keep the reference's sequence time (e.g. an intro at 0:00).
            p = place(slot, slot["start"], slot["end"],
                      forced=((slot["start"]["songSec"], "fixed", "high"), (slot["end"]["songSec"], "fixed", "high")))
        elif strict_cuts:
            # Strict: the master's own song times; trimmed (never stretched) at the end of the target song.
            s0, s1 = slot["start"]["songSec"], slot["end"]["songSec"]
            if start_at is not None and s0 >= 0:
                s0, s1 = s0 + shift, s1 + shift
            if tgt_len is not None and s0 >= tgt_len:
                warnings.append(f"Slot {slot.get('name') or slot['slotId']} is after the end of this song (strict mode); left out.")
                p = None
            else:
                trimmed = tgt_len is not None and s1 > tgt_len and slot["role"] != "song_audio"
                e1 = min(s1, tgt_len) if tgt_len is not None else s1
                p = place(slot, slot["start"], slot["end"], ["trimmed at the end of the song (strict mode)"] if trimmed else None,
                          forced=((s0, "strict", "high"), (e1, "strict", "high")))
        else:
            p = place(slot, slot["start"], slot["end"])
        if p and rej_slots.get(slot["slotId"]):
            p = _apply_rejections(p, rej_slots[slot["slotId"]], warnings)
        if p:
            p["decisionModes"] = {"cut": "fixed" if fixed else modes["cut"]}
            placements.append(p)

    _whole_edit(placements, blueprint, fps)
    _close_gaps(placements, blueprint, fps, warnings)

    if strict_cuts and tgt_len and ref_music and ref_music.get("durationSec") and tgt_len > ref_music["durationSec"] + 0.5:
        warnings.append(f"This song is {tgt_len - ref_music['durationSec']:.1f}s longer than the master; strict mode leaves "
                        "the end uncovered (Adaptive follows the song's own sections).")
    # target sections without reference counterpart
    # (with a start point the made edit is the master's stretch of this song only: the rest is not missing)
    if tgt_music and ref_music and not strict_cuts and start_at is None:
        ref_labels = {}
        for i, s in enumerate(ref_music.get("sections") or []):
            if s.get("label"):
                ref_labels.setdefault(s["label"], []).append(i)
        for i, sec in enumerate(tgt_music.get("sections") or []):
            covered = any(p["trackKind"] == "video" and p["startSec"] - lead < sec["endSec"] - 0.25
                          and p["endSec"] - lead > sec["startSec"] + 0.25 for p in placements)
            if covered:
                continue
            label = sec.get("label")
            if fill_unmatched_sections and label in ref_labels:
                src_idx = ref_labels[label][-1]
                src = ref_music["sections"][src_idx]
                src_start_beat = time_to_beat(ref_music, src["startSec"])
                tgt_start_beat = time_to_beat(tgt_music, sec["startSec"])
                for slot in blueprint["slots"]:
                    if slot["role"] == "song_audio" or slot["start"].get("sectionIndex") != src_idx:
                        continue
                    bs = time_to_beat(ref_music, slot["start"]["songSec"]) - src_start_beat
                    be = time_to_beat(ref_music, slot["end"]["songSec"]) - src_start_beat
                    ts = beat_to_time(tgt_music, tgt_start_beat + bs)
                    te = min(beat_to_time(tgt_music, tgt_start_beat + be), sec["endSec"])
                    p = place({**slot, "slotId": f"{slot['slotId']}~{i}"}, slot["start"], slot["end"],
                              [f"repeated from reference {label} to fill target section {i}"],
                              forced=((ts, "repeat_section", "medium"), (te, "repeat_section", "medium")))
                    if p and rej_slots.get(slot["slotId"]):
                        p = _apply_rejections(p, rej_slots[slot["slotId"]], warnings)
                    if p:
                        p["slotId"] = f"{slot['slotId']}~{i}"
                        placements.append(p)
                warnings.append(f"Target section {i} ({label}) had no reference counterpart; filled by repeating "
                                f"the reference's last '{label}'. Review it.")
            else:
                warnings.append(f"Target section {i} ({label or sec.get('cluster')}, "
                                f"{sec['startSec']:.1f}-{sec['endSec']:.1f}s) has no reference counterpart and is not covered.")
    if not strict_cuts and target_song_id != blueprint.get("referenceSongId"):
        _impact_sounds(placements, blueprint, ref_music, tgt_music, seq0, fps, warnings, user_placements)
    transitions = _transitions(blueprint, ref_music, tgt_music, seq0, fps, map_time)
    rej_tr = (rejected or {}).get("transitions") or []
    if rej_tr:
        keep = []
        for t, src in zip(transitions, blueprint.get("transitions") or []):
            at = ((src.get("cut") or src.get("start") or {}).get("absSec"))
            if any((n is None or n in (src.get("name"), src.get("matchName"))) and a is not None and at is not None
                   and abs(a - at) < 0.02 for n, a in rej_tr):
                warnings.append(f"Left out the {t.get('name') or 'transition'} at {t['atSec']:.1f}s: you marked it not your style.")
            else:
                keep.append(t)
        transitions = keep
    nests = _to_nest_time(placements, blueprint, warnings, transitions)
    n_masks = sum(1 for p in placements if p.get("uiAssist"))
    if n_masks:
        warnings.append(f"{n_masks} clip(s) need an Object Mask on the performer: applied by UI assist when "
                        "available, otherwise add it by hand (listed in the generation report).")
    confidence = max((p["confidence"] for p in placements), key=lambda c: _ORDER[c], default="manual_review")
    ar = aspect_ratio or production.doc["production"].get("defaultAspectRatio")
    return {
        "planId": new_id(), "blueprintId": blueprint["blueprintId"], "blueprintVersion": blueprint["version"],
        "mode": modes["mode"], "decisionModes": {"cut": modes["cut"]},
        "targetSongId": target_song_id,
        "sequenceName": f"{target['name']} - StyleCut{name_suffix}",
        "aspectRatio": ar, "fps": fps,
        "referenceFrame": {"width": blueprint.get("frameWidth"), "height": blueprint.get("frameHeight")},
        "trackCounts": blueprint.get("trackCounts"),
        "referenceSequenceId": blueprint.get("referenceSequenceId"),
        "nests": nests,
        "placements": sorted(placements, key=lambda p: (p["trackKind"], p["trackIndex"], p["startSec"])),
        "transitions": transitions,
        "warnings": warnings, "confidence": confidence,
    }


def impact_key(group: str) -> str:
    """The key a sound impact's phone answer is stored under (placements.py)."""
    return f"sound:{group}"


def _impact_sounds(placements: list[dict], blueprint: dict, ref_music: dict | None, tgt_music: dict | None,
                   seq0: float, fps: float | None, warnings: list[str], user_placements: dict | None = None) -> None:
    """Sound effects the creator put on the bar starts (impacts.py) go on this song's bar starts, as many as it has.

    Live (short2 -> movinoug, 2026-12-10): the master's swooshes sat on every bar start of RockWitU; kept at the
    master's times they played off the beat of movinoug. Each sound (same project item) is read on its own; the ones
    within half a bar of the edit's start or end stay where they are (how the edit opens and closes)."""
    if not ref_music or not tgt_music:
        return
    top = blueprint.get("referenceSequenceId")
    slots = {s["slotId"]: s for s in blueprint["slots"]}
    master_end = max((s["end"]["absSec"] for s in blueprint["slots"] if (s.get("end") or {}).get("absSec") is not None), default=0.0)
    bl = impacts._bar_len(impacts.bar_starts(ref_music))
    half = 0.5 * bl if bl > 0 else 1.0
    edit_t0 = min((p["startSec"] for p in placements), default=0.0) - seq0
    edit_t1 = max((p["endSec"] for p in placements), default=0.0) - seq0
    groups: dict[str, list[dict]] = {}
    for p in placements:
        sl = slots.get(p["slotId"])
        if (p["role"] != "unmapped" or p["trackKind"] != "audio" or sl is None or (p.get("sequenceId") or top) != top
                or sl["start"].get("songSec") is None):
            continue
        if sl["start"]["absSec"] < half or sl["start"]["absSec"] > master_end - half:
            continue
        groups.setdefault(p.get("reuseProjectItemId") or p.get("assetId") or p.get("name") or p["slotId"], []).append(p)
    for key, ps in groups.items():
        rule = impacts.learn([slots[p["slotId"]]["start"]["songSec"] for p in ps], ref_music)
        if not rule:
            continue
        ps.sort(key=lambda p: p["startSec"])
        mapped = [p["startSec"] - seq0 for p in ps]
        dur = ps[0]["endSec"] - ps[0]["startSec"]
        tapped = ((user_placements or {}).get("impacts") or {}).get(impact_key(key))
        if tapped and tapped.get("times") is not None:
            grid = [t for t in tapped["times"] if edit_t0 - 1e-6 <= t <= edit_t1 - dur]
        else:
            grid = impacts.place(rule, tgt_music, mapped, edit_t0 + half, edit_t1 - dur)
        if not grid and not tapped:
            continue
        tpl = ps[0]
        for p in ps:
            placements.remove(p)
        for n, t in enumerate(grid):
            s0 = snap(t + seq0, fps)
            placements.append({**tpl, "slotId": tpl["slotId"] if n == 0 else f"{tpl['slotId']}~{n}",
                               "startSec": round(s0, 6), "endSec": round(s0 + dur, 6),
                               "mappingMethod": "impact_tapped" if tapped else "impact_bar_start",
                               "impactKey": impact_key(key), "impactOffsetSec": rule.get("offsetSec", 0.0), "warnings": list(tpl.get("warnings") or [])})
        if tapped:
            warnings.append(f"{tpl.get('name') or 'Sound'}: placed where you tapped on the phone, on the beat "
                            f"({', '.join(f'{t + seq0:.2f}' for t in grid) or 'none'} s).")
            continue
        warnings.append(f"{tpl.get('name') or 'Sound'}: {rule['evidence']} in the master; placed on this song's "
                        f"{len(grid)} bar start{'s' if len(grid) != 1 else ''} ({', '.join(f'{t + seq0:.2f}' for t in grid)} s).")


def _ordinal(n) -> str:
    return {0: "", 1: "second ", 2: "third ", 3: "fourth "}.get(n, f"{(n or 0) + 1}th ") if n is not None else ""


def _whole_edit(placements: list[dict], blueprint: dict, fps: float | None) -> None:
    """A clip that runs the master's whole edit (a background under everything) runs the whole made edit too, not from
    the beat nearest its start. Live 2026-12-12 (Effects_Test, back to u): the reused background was moved 4.2 s in,
    so the first seconds showed the dancers on black."""
    frame = 1.0 / fps if fps else 0.04
    by_seq: dict = {}
    for sl in blueprint.get("slots") or []:
        k = sl.get("sequenceId")
        e = by_seq.setdefault(k, [None, None])
        a, b = sl["start"]["absSec"], sl["end"]["absSec"]
        e[0] = a if e[0] is None else min(e[0], a)
        e[1] = b if e[1] is None else max(e[1], b)
    made: dict = {}
    for p in placements:
        if p.get("role") == "performance" and p.get("trackKind") == "video":
            e = made.setdefault(p.get("sequenceId"), [p["startSec"], p["endSec"]])
            e[0], e[1] = min(e[0], p["startSec"]), max(e[1], p["endSec"])
    for p in placements:
        if p.get("trackKind") != "video" or p.get("role") not in ("reused", "shared", "unmapped", "adjustment_layer"):
            continue
        ref, span = by_seq.get(p.get("sequenceId")), made.get(p.get("sequenceId"))
        if not ref or not span or p["refStartSec"] > ref[0] + frame or p["refEndSec"] < ref[1] - frame:
            continue
        if abs(p["startSec"] - span[0]) > frame or abs(p["endSec"] - span[1]) > frame:
            moved = p["startSec"] - span[0]
            p["sourceInSec"] = round(max(0.0, (p.get("sourceInSec") or 0.0) - max(0.0, moved)), 6)
            p["startSec"], p["endSec"] = span[0], span[1]
            p["mappingMethod"] = "whole_edit"
            p.setdefault("warnings", []).append("runs the whole edit, like in the master")


def _close_gaps(placements: list[dict], blueprint: dict, fps: float | None, warnings: list | None = None) -> None:
    """Clips that were butted together in the reference stay butted together after retiming."""
    by_slot = {s["slotId"]: s for s in blueprint["slots"]}
    frame = 1.0 / fps if fps else 0.01
    tracks: dict = {}
    for p in placements:
        tracks.setdefault((p.get("sequenceId"), p["trackKind"], p["trackIndex"]), []).append(p)
    for items in tracks.values():
        items.sort(key=lambda p: p["startSec"])
        for a, b in zip(items, items[1:]):
            ra, rb = by_slot.get(a["slotId"]), by_slot.get(b["slotId"])
            if not ra or not rb:
                continue
            contiguous = abs(ra["end"]["absSec"] - rb["start"]["absSec"]) <= frame * 1.01
            if contiguous and a["endSec"] != b["startSec"]:
                a["endSec"] = b["startSec"]
            elif a["endSec"] > b["startSec"]:
                a["endSec"] = b["startSec"]
                a["warnings"].append("trimmed to avoid overlapping the next clip after retiming")
    # a clip trimmed to nothing is not placed (Premiere refuses an end at or before the start)
    gone = [p for p in placements if p["endSec"] - p["startSec"] < frame * 0.99]
    for p in gone:
        placements.remove(p)
        if warnings is not None:
            warnings.append(f"{p.get('name') or p['slotId']}: no room left after following this song's timing; left out.")


def _to_nest_time(placements: list[dict], blueprint: dict, warnings: list[str],
                  transitions: list[dict] | None = None) -> list[dict]:
    """Placements inside nested sequences were planned in top-sequence time like everything else. Convert them to their
    nest's own time: nest time = top time - (planned start of the clip showing the nest - its in point). Returns the
    nests to copy, deepest first (children are built before the parents that show them)."""
    top = blueprint.get("referenceSequenceId")
    offset = {top: 0.0}
    ref_offset = {n["sequenceId"]: n.get("offsetSec") or 0.0 for n in blueprint.get("nests") or []}
    out = []
    for n in sorted(blueprint.get("nests") or [], key=lambda n: n["depth"]):
        host = next((p for p in placements if p.get("nestedSequenceId") == n["sequenceId"]), None)
        if host is None or n.get("parentSequenceId") not in offset:
            warnings.append(f"Nested sequence '{n['name']}' is not shown in this song's plan; its contents are left out.")
            continue
        offset[n["sequenceId"]] = host["startSec"] - (host.get("sourceInSec") or 0.0)
        out.append({k: n[k] for k in ("sequenceId", "name", "parentSequenceId", "depth", "hasObjectMask")})
    kept = []
    for p in placements:
        sid = p.get("sequenceId") or top
        if sid not in offset:
            continue
        if sid != top:
            off = offset[sid]
            p["startSec"], p["endSec"] = round(p["startSec"] - off, 6), round(p["endSec"] - off, 6)
            ref_off = ref_offset.get(sid, 0.0)  # the reference times too, so the generator finds kept layers in the nest
            p["refStartSec"], p["refEndSec"] = round(p["refStartSec"] - ref_off, 6), round(p["refEndSec"] - ref_off, 6)
            if p["startSec"] < 0:
                p["warnings"].append("starts before its nested sequence; clipped to the nest's start")
                p["startSec"] = 0.0
        kept.append(p)
    placements[:] = kept
    if transitions is not None:
        keep_t = []
        for t in transitions:
            sid = t.get("sequenceId") or top
            if sid not in offset:
                continue
            t["atSec"] = round(t["atSec"] - offset[sid], 6)
            keep_t.append(t)
        transitions[:] = keep_t
    return sorted(out, key=lambda n: -n["depth"])


_INTRINSIC_COMPONENTS = ("AE.ADBE Motion", "AE.ADBE Opacity", "AE.ADBE Time Remapping", "ADBE Motion", "ADBE Opacity")


def _apply_rejections(p: dict, kinds: set, warnings: list) -> dict | None:
    """Leave out what the user marked "not my style". Nothing is invented in its place: a rejected cut or camera
    setup keeps the clip but asks for a hand edit."""
    name = p.get("name") or p["slotId"]
    if "text" in kinds:
        warnings.append(f"Left out the text {name}: you marked it not your style.")
        return None
    if "look" in kinds:
        before = len(p["components"])
        p["components"] = [c for c in p["components"] if c.get("matchName") in _INTRINSIC_COMPONENTS
                           or str(c.get("matchName", "")).startswith("INTRINSIC.")]
        had_speed = p.get("speed") not in (None, 1, 1.0)
        p["speed"] = None
        if before != len(p["components"]) or had_speed:
            p["warnings"].append("effects and speed left out (you marked them not your style)")
    if "mask" in kinds:
        p["uiAssist"] = [a for a in p["uiAssist"] if a.get("action") != "object_mask"]
        p["warnings"].append("Object Mask left out (you marked it not your style)")
    for kind, what in (("cut", "this cut"), ("shot", "this camera setup")):
        if kind in kinds:
            p["warnings"].append(f"you marked {what} not your style; StyleCut kept it so you can change it by hand")
            p["confidence"] = "manual_review"
    p["rejectedKinds"] = sorted(kinds)
    return p


def _transitions(blueprint, ref_music, tgt_music, lead, fps, map_time=map_song_time) -> list[dict]:
    """Each transition follows its cut (the edit point between the two clips) to the target song and keeps its length
    and alignment. atSec is the cut in top-sequence time; nest transitions are converted with the placements."""
    out = []
    for t in blueprint.get("transitions") or []:
        anchor_t = t.get("cut") or t["start"]
        ts, m, c = map_time(ref_music, tgt_music, anchor_t)
        if ts is None:   # its section is not in this song: the clips there were left out, so is the transition
            continue
        out.append({"trackKind": t["trackKind"], "trackIndex": t["trackIndex"], "matchName": t.get("matchName"),
                    "name": t.get("name"), "sequenceId": t.get("sequenceId") or blueprint.get("referenceSequenceId"),
                    "atSec": round(snap(ts + lead, fps), 6), "isCut": t.get("cut") is not None,
                    "alignment": t.get("alignment"), "singleSided": bool(t.get("singleSided")),
                    "durationSec": t["durationSec"], "mappingMethod": m, "confidence": c})
    return out


def words_from_scratch(p: dict, blueprint: dict, words: dict) -> dict:
    """Replace the plan's word layers with the new song's own words (workflows._word_events): as many as this song
    calls for, each one a copy of the creator's layer the rules picked as its template (slotId "<template>~<n>" for
    a second use), at this song's times. Fixed layers keep their place and their words. Non-word placements stay."""
    if (words.get("rules") or {}).get("rule") != "sung_words":
        # a master with no words on screen has nothing to match (live Full Test, 2026-12-12: "no on-screen word could
        # be matched" was shown for an edit without any text)
        if not any(s.get("role") == "text" for s in blueprint.get("slots") or []):
            return p
        p["warnings"].append("Words: " + ((words.get("rules") or {}).get("why") or "rules unclear") +
                             "; the master's words were kept and retimed.")
        return p
    fps = p.get("fps")
    slots = {s["slotId"]: s for s in blueprint["slots"]}
    learned = set(words.get("layers") or [])
    master_words = {pl["slotId"]: pl for pl in p["placements"] if pl["role"] == "text"}
    out = [pl for pl in p["placements"] if not (pl["role"] == "text" and pl["slotId"].split("~")[0] in learned)]
    # the master's words are replaced: what retiming them said ("no room left") no longer applies
    stale = {f"{slots[i].get('name') or i}: no room left after following this song's timing; left out." for i in learned if i in slots}
    p["warnings"] = [w for w in p["warnings"] if w not in stale]
    uses: dict[str, int] = {}
    for e in words["events"]:
        slot = slots.get(e["template"])
        if slot is None:
            continue
        n = uses.get(e["template"], 0)
        uses[e["template"]] = n + 1
        s0, s1 = snap(max(0.0, e["seqStart"]), fps), snap(e["seqEnd"], fps)
        if s1 - s0 < 1e-6:
            continue
        t = slot.get("text") or {}
        orig = t.get("original")
        if e["kind"] == "fixed":
            text = {"text": orig, "kind": "static", "original": orig, "note": "kept as in the master"}
        else:
            text = {"text": e["text"], "kind": "lyric_words", "original": orig,
                    "note": "this song's sung word" + (" (stacked on the kick, as in the master)" if e["kind"] == "emphasis" else "")}
        ref_len = slot["end"]["absSec"] - slot["start"]["absSec"]
        base = master_words.get(e["template"]) or {}
        out.append({
            "slotId": e["template"] if n == 0 else f"{e['template']}~{n}", "name": slot.get("name"), "role": "text",
            "sequenceId": slot.get("sequenceId") or blueprint.get("referenceSequenceId"),
            "nestedSequenceId": slot.get("nestedSequenceId"),
            "trackKind": slot["trackKind"], "trackIndex": slot["trackIndex"],
            "assetId": None, "takeId": None, "mediaPath": None, "reuseProjectItemId": base.get("reuseProjectItemId"),
            "startSec": round(s0, 6), "endSec": round(s1, 6), "sourceInSec": base.get("sourceInSec", 0.0),
            "speed": slot.get("speed"), "disabled": slot.get("disabled"),
            "refStartSec": slot["start"]["absSec"], "refEndSec": slot["end"]["absSec"],
            "refSourceInSec": slot.get("sourceInSec"), "components": slot.get("components") or [],
            "timeScale": round((s1 - s0) / ref_len, 6) if ref_len > 0 else 1.0,
            "text": text, "uiAssist": [], "mappingMethod": f"words_from_scratch:{e['kind']}",
            "confidence": "medium", "warnings": [], "decisionModes": {"cut": "words_from_scratch"},
        })
    # The master's word-to-word transitions sat at the master's cuts; with new words they would join words that are
    # no longer next to each other (live short2: a transition from 0.48 s to 2.77 s hid every word in between).
    top = blueprint.get("referenceSequenceId")
    word_tracks = {(slots[i].get("sequenceId") or top, slots[i]["trackIndex"]) for i in learned
                   if i in slots and slots[i]["trackKind"] == "video"}
    before = len(p.get("transitions") or [])
    p["transitions"] = [t for t in p.get("transitions") or []
                        if not (t.get("trackKind") == "video" and (t.get("sequenceId") or top, t.get("trackIndex")) in word_tracks)]
    for t in words.get("transitions") or []:
        p["transitions"].append({"trackKind": "video", "trackIndex": t["track"], "matchName": t.get("matchName"),
                                 "name": t.get("name"), "sequenceId": top, "atSec": round(snap(t["seqSec"], fps), 6),
                                 "isCut": True, "alignment": t.get("alignment"), "singleSided": bool(t.get("singleSided")),
                                 "durationSec": t["durationSec"], "mappingMethod": f"words_from_scratch:{t['place']}",
                                 "confidence": "medium"})
    for sk in words.get("skipped") or []:
        p["warnings"].append(f"Word {sk['text']}: no emphasis copies ({sk['why']}).")
    sm = words.get("summary") or {}
    p["wordsFromScratch"] = {"words": sm.get("words"), "emphasis": sm.get("emphasis"), "fixed": sm.get("fixed"),
                             "masterWords": words.get("masterWords"), "songWords": words.get("songWords"),
                             "rules": {k: v for k, v in words["rules"].items() if k in ("why", "minDurSec", "lineHoldSec", "offsetSec", "mainTrack")}}
    p["placements"] = sorted(out, key=lambda q: (q["trackKind"], q["trackIndex"], q["startSec"]))
    return p
