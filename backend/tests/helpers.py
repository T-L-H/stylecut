"""Builders for synthetic Premiere snapshots that follow the panel's snapshot format."""
import copy

from stylecut.util import new_id, sec_to_ticks


def param(i, value, name=None, keyframes=None):
    return {"index": i, "displayName": name or f"p{i}", "timeVarying": bool(keyframes), "value": value,
            "keyframes": keyframes or [], "readable": True}


MOTION = lambda scale=100.0: {"index": 0, "matchName": "INTRINSIC.Motion", "displayName": "Motion",
                              "params": [param(0, [0.5, 0.5], "Position"), param(1, scale, "Scale")]}
OPACITY = lambda: {"index": 1, "matchName": "INTRINSIC.Opacity", "displayName": "Opacity",
                   "params": [param(0, 100.0, "Opacity")]}


def effect(index, match, **params):
    return {"index": index, "matchName": match, "displayName": match.split(".")[-1],
            "params": [param(i, v, k) for i, (k, v) in enumerate(params.items())]}


def clip(track, start, end, src_in, media, *, kind="video", components=None, pid=None, name=None):
    comps = components if components is not None else ([MOTION(), OPACITY()] if kind == "video" else [])
    return {"trackKind": kind, "trackIndex": track, "name": name or media.split("/")[-1],
            "projectItemId": pid or f"pi:{media}", "mediaPath": media,
            "startTicks": sec_to_ticks(start), "endTicks": sec_to_ticks(end),
            "inTicks": sec_to_ticks(src_in), "outTicks": sec_to_ticks(src_in + (end - start)),
            "speed": 1.0, "disabled": False, "isAdjustmentLayer": False, "components": comps}


def sequence(seq_id, video_clips, audio_clips, *, has_mask=False, transitions=None):
    vt = {}
    for c in video_clips:
        vt.setdefault(c["trackIndex"], []).append(c)
    at = {}
    for c in audio_clips:
        at.setdefault(c["trackIndex"], []).append(c)
    return {"sequenceId": seq_id, "name": "Reference", "frameWidth": 1080, "frameHeight": 1920,
            "timebase": str(254016000000 // 30), "hasObjectMask": has_mask, "markers": [],
            "videoTracks": [{"index": i, "name": f"V{i+1}", "items": vt.get(i, []),
                             "transitions": (transitions or {}).get(i, [])} for i in range(max(vt) + 1 if vt else 1)],
            "audioTracks": [{"index": i, "name": f"A{i+1}", "items": at.get(i, []), "transitions": []}
                            for i in range(max(at) + 1 if at else 1)]}


def snapshot(ts, seqs, trigger="interval"):
    return {"snapshotId": new_id(), "sessionId": None, "timestamp": ts, "trigger": trigger,
            "projectGuid": "proj", "sequences": copy.deepcopy(seqs), "completeness": {"errors": [], "unreadable": []}}
