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

import base64
import gzip
import os
import re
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


def _tracker_value(doc: _Doc, comp: ET.Element) -> str:
    params = comp.find("Component/Params")
    for p in params if params is not None else []:
        el = doc.ref(p)
        if el is not None and el.findtext("ParameterID") == "24" and el.findtext("Name") == "Tracker":
            return (el.findtext("StartKeyframeValue") or "").strip()
    return ""


def _is_object_mask(doc: _Doc, comp: ET.Element) -> bool:
    return bool(_tracker_value(doc, comp))


_UUID = re.compile(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def mask_tracking(value: str, masks_dir: str | os.PathLike | None) -> dict:
    """What an Object Mask's Tracker value says about it (live 27.0). The value is a base64 flatbuffer of UUIDs: the
    mask's own id; once Premiere has the subject, the seed mask's; once tracked, the tracking data's. The seed and
    data live as <uuid>.prmf in "<project> Masks/" (live: seed 60–100 KB, data 2–6 MB for a 13 s clip)."""
    try:
        ids = [u.decode() for u in _UUID.findall(base64.b64decode(value))]
    except (ValueError, TypeError):
        ids = []

    def size(u: str) -> int | None:
        if not masks_dir:
            return None
        f = os.path.join(masks_dir, f"{u}.prmf")
        return os.path.getsize(f) if os.path.exists(f) else None

    seed = size(ids[1]) if len(ids) > 1 else None
    data = size(ids[2]) if len(ids) > 2 else None
    return {"uuids": len(ids), "seedBytes": seed, "trackDataBytes": data,
            # tracked = a third id whose data file is far larger than the seed (or the file cannot be checked)
            "tracked": len(ids) > 2 and (data is None and not masks_dir or
                                         data is not None and data >= 300_000 and (seed is None or data >= 4 * seed))}


def read_project(path: str | os.PathLike) -> dict:
    """{"path", "savedAt", "sequences": {sequenceId: {"name", "transitions": [...], "objectMaskClips": [...]}}}"""
    with open(path, "rb") as f:
        data = f.read()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    doc = _Doc(ET.fromstring(data))
    masks_dir = os.path.splitext(str(path))[0] + " Masks"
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
            tr = mask_tracking(_tracker_value(doc, el), masks_dir)
            # Where the mask acts: Premiere 27.0 keeps every mask in the clip's SelectionComponents ("Unassigned Masks",
            # masking nothing) and, once the editor attaches it to an effect (dragged onto Opacity: it cuts the
            # clip out), also as a SubComponent of that effect in the clip's Components (short2: NS05 V4, NS06 V5).
            owner = next((doc.byid[p] for p in doc.refby.get(oid, ()) if p in doc.byid
                          and doc.byid[p].tag == "VideoFilterComponent"), None)
            effect = owner.findtext("MatchName") if owner is not None and owner.findtext("MatchName") != OBJECT_MASK else None
            known = next((m for m in seqs[seq]["objectMaskClips"]
                          if all(m[k] == loc[k] for k in ("trackKind", "trackIndex", "startTicks", "endTicks"))), None)
            # Premiere 27.0 writes each Object Mask as two AEMask2 components with the same Tracker value (seen in
            # the user's own masks too): maskComponents counts components, not masks
            if known is None:
                seqs[seq]["objectMaskClips"].append(dict(loc, maskComponents=1, tracked=tr["tracked"], trackDataBytes=tr["trackDataBytes"],
                                                         assignedTo=[effect] if effect else []))
            else:
                known["maskComponents"] += 1
                if effect and effect not in known["assignedTo"]:
                    known["assignedTo"].append(effect)
                known["tracked"] = known["tracked"] or tr["tracked"]
                known["trackDataBytes"] = max([b for b in (known["trackDataBytes"], tr["trackDataBytes"]) if b] or [None])
    for s in seqs.values():
        s["transitions"].sort(key=lambda t: (t["trackKind"], t["trackIndex"] or 0, int(t["startTicks"])))
    return {"path": str(path), "savedAt": os.path.getmtime(path), "sequences": seqs}
