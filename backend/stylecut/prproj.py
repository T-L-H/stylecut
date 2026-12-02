"""Read what Premiere's scripting API hides, straight from the saved project file (read only).

Live findings (Premiere 27.0): the API cannot list transitions (getTrackItems(TRANSITION) throws or returns empty
fields) and reports Object Masks only as "this sequence has one". The .prproj file (gzip-compressed XML) has both:

- every transition as a VideoTransitionTrackItem / AudioTransitionTrackItem with its match name, start/end ticks
  (sequence time), Alignment (ticks from the transition start to the cut) and whether it has clips on both sides;
- every mask as an AE.ADBE AEMask2 component in a clip's effect chain. An Object Mask is the one whose second
  "Tracker" parameter (ParameterID 24) holds tracking data; drawn shape masks (e.g. in Premiere Composer graphics)
  leave it empty.

Objects reference each other by ObjectID/ObjectUID; a Sequence's ObjectUID is the id the API reports.
Only what was last SAVED is in the file.
"""
from __future__ import annotations

import gzip
import os
import xml.etree.ElementTree as ET
from collections import defaultdict

OBJECT_MASK = "AE.ADBE AEMask2"


class _Doc:
    def __init__(self, root: ET.Element):
        self.byid: dict[str, ET.Element] = {}
        for el in root:
            oid = el.get("ObjectID") or el.get("ObjectUID")
            if oid:
                self.byid[oid] = el
        self.refby: dict[str, set[str]] = defaultdict(set)
        for oid, el in self.byid.items():
            for c in el.iter():
                r = c.get("ObjectRef") or c.get("ObjectURef")
                if r:
                    self.refby[r].add(oid)
        self.root = root

    def up(self, oid: str, tags: tuple[str, ...], limit: int = 14) -> str | None:
        """Nearest object of one of `tags` that (indirectly) references `oid`."""
        seen, frontier = {oid}, [oid]
        for _ in range(limit):
            nxt = []
            for o in frontier:
                for p in self.refby.get(o, ()):
                    if p in seen or p not in self.byid:
                        continue
                    if self.byid[p].tag in tags:
                        return p
                    seen.add(p)
                    nxt.append(p)
            frontier = nxt
            if not frontier:
                return None
        return None

    def ref(self, el: ET.Element | None) -> ET.Element | None:
        if el is None:
            return None
        r = el.get("ObjectRef") or el.get("ObjectURef")
        return self.byid.get(r) if r else None


def _int(text: str | None, default: int = 0) -> int:
    try:
        return int(text) if text not in (None, "") else default
    except ValueError:
        return default


def _track_index(doc: _Doc, track_id: str) -> int | None:
    t = doc.byid.get(track_id)
    v = t.findtext("ClipTrack/Track/Index") if t is not None else None
    return _int(v) if v is not None else None


def _is_object_mask(doc: _Doc, comp: ET.Element) -> bool:
    params = comp.find("Component/Params")
    for p in params if params is not None else []:
        el = doc.ref(p)
        if el is not None and el.findtext("ParameterID") == "24" and el.findtext("Name") == "Tracker":
            return bool((el.findtext("StartKeyframeValue") or "").strip())
    return False


def read_project(path: str | os.PathLike) -> dict:
    """{"path", "savedAt", "sequences": {sequenceId: {"name", "transitions": [...], "objectMaskClips": [...]}}}"""
    with open(path, "rb") as f:
        data = f.read()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    doc = _Doc(ET.fromstring(data))
    seqs: dict[str, dict] = {}
    for oid, el in doc.byid.items():
        if el.tag == "Sequence":
            seqs[oid] = {"name": el.findtext("Name"), "transitions": [], "objectMaskClips": []}

    for oid, el in doc.byid.items():
        if el.tag in ("VideoTransitionTrackItem", "AudioTransitionTrackItem"):
            kind = "video" if el.tag.startswith("Video") else "audio"
            tt = el.find("TransitionTrackItem")
            if tt is None:
                continue
            track = doc.up(oid, ("VideoClipTrack",) if kind == "video" else ("AudioClipTrack",))
            seq = doc.up(track, ("Sequence",)) if track else None
            if seq not in seqs:
                continue
            start, end = _int(tt.findtext("TrackItem/Start")), _int(tt.findtext("TrackItem/End"))
            seqs[seq]["transitions"].append({
                "trackKind": kind, "trackIndex": _track_index(doc, track),
                "startTicks": str(start), "endTicks": str(end),
                "alignmentTicks": str(_int(tt.findtext("Alignment"))),
                "cutTicks": str(start + _int(tt.findtext("Alignment"))),
                "matchName": tt.findtext("MatchName"), "name": tt.findtext("DisplayName"),
                "hasIncomingClip": tt.findtext("HasIncomingClip") == "true",
                "hasOutgoingClip": tt.findtext("HasOutgoingClip") == "true",
            })
        elif el.tag == "VideoFilterComponent" and el.findtext("MatchName") == OBJECT_MASK and _is_object_mask(doc, el):
            clip = doc.up(oid, ("VideoClipTrackItem",))
            track = doc.up(clip, ("VideoClipTrack",)) if clip else None
            seq = doc.up(track, ("Sequence",)) if track else None
            if seq not in seqs:
                continue
            ti = doc.byid[clip].find("ClipTrackItem/TrackItem")
            loc = {"trackKind": "video", "trackIndex": _track_index(doc, track),
                   "startTicks": str(_int(ti.findtext("Start") if ti is not None else None)),
                   "endTicks": str(_int(ti.findtext("End") if ti is not None else None))}
            if loc not in seqs[seq]["objectMaskClips"]:
                seqs[seq]["objectMaskClips"].append(loc)
    for s in seqs.values():
        s["transitions"].sort(key=lambda t: (t["trackKind"], t["trackIndex"] or 0, int(t["startTicks"])))
    return {"path": str(path), "savedAt": os.path.getmtime(path), "sequences": seqs}
