"""Anchors: what each of the creator's decisions is locked to, and the same point in another song.

docs/EDIT_REPLICATION_OPTIONS.md §2 and §6. For every cut and on-screen text in the master, StyleCut measures:
  hit        a drum hit (kick / snare / hat) and the creator's exact offset from it ("2 frames after the snare")
  beat       a beat or bar start (downbeat) and the exact offset from it
  lyric      the sung words (lyric text follows the target song's words; lyrics.py)
  free       nothing musical nearby (a picture or movement moment): placed by the song's sections and beats as before

Which reading is the creator's is decided for the whole edit, per kind of decision (cuts, text):
  * events on a drum hit that is NOT on a beat (syncopated) show the creator cuts to the drums;
  * events on a beat where there is NO drum hit show the creator cuts to the beat grid;
  * when the master can't tell them apart, StyleCut asks on the phone (with previews of both readings) and, until
    answered, keeps the beat grid (what it did before).

The creator's offset is always kept exactly. StyleCut never moves a cut onto the hit because it "should" be there:
if the creator was 2 frames late, the new song's cut is 2 frames late too (the creator's rule, 2026-12-09).
"""
from __future__ import annotations

import bisect

import numpy as np

from .timing import beat_to_time, time_to_beat

HIT_TOL = 0.075          # an event is "on" a hit within ~2 frames at 30 fps
BEAT_TOL = 0.075         # ... and "on" a beat within ~2 frames
MIN_STRENGTH = 0.3
KINDS = ("cut", "text")
RULES = ("hit", "beat")


def _hits(music: dict | None, min_strength: float = MIN_STRENGTH) -> list[dict]:
    return sorted((h for h in (music or {}).get("hits") or [] if h.get("strength", 0) >= min_strength),
                  key=lambda h: h["t"])


def _nearest(times: list[float], t: float) -> int | None:
    if not times:
        return None
    i = bisect.bisect_left(times, t)
    cand = [j for j in (i - 1, i) if 0 <= j < len(times)]
    return min(cand, key=lambda j: abs(times[j] - t))


def measure(t: float, music: dict | None) -> dict:
    """Candidates for one moment (song seconds): the nearest strong hit and the nearest beat, with exact offsets."""
    out = {"songSec": round(t, 4), "hit": None, "beat": None}
    if not music:
        return out
    hits = _hits(music)
    ht = [h["t"] for h in hits]
    j = _nearest(ht, t)
    if j is not None and abs(t - ht[j]) <= HIT_TOL:
        # prefer a kick or snare over a hat when both are close
        near = [h for h in hits if abs(h["t"] - t) <= HIT_TOL]
        best = min(near, key=lambda h: (h["kind"] == "hat", abs(h["t"] - t)))
        out["hit"] = {"kind": best["kind"], "t": best["t"], "offsetSec": round(t - best["t"], 4),
                      "strength": best["strength"]}
    beats = list(music.get("beatTimes") or [])
    k = _nearest(beats, t)
    if k is not None and abs(t - beats[k]) <= BEAT_TOL:
        downs = music.get("downbeatTimes") or []
        is_down = bool(downs) and min(abs(d - beats[k]) for d in downs) < 1e-3
        out["beat"] = {"kind": "downbeat" if is_down else "beat", "t": round(beats[k], 4),
                       "offsetSec": round(t - beats[k], 4), "index": k}
    return out


def _cls(m: dict) -> str:
    """both | hit_only | beat_only | free. A hit that is itself on the beat counts as both."""
    h, b = m["hit"], m["beat"]
    if h and b:
        return "both"
    if h:
        return "hit_only"
    if b:
        return "beat_only"
    return "free"


def find_rule(measures: list[dict]) -> dict:
    """Which reading fits the whole edit for one kind of decision. Returns {rule, source, evidence, counts}."""
    counts = {c: 0 for c in ("both", "hit_only", "beat_only", "free")}
    for m in measures:
        counts[_cls(m)] += 1
    h, b, both = counts["hit_only"], counts["beat_only"], counts["both"]
    if h >= 2 and h >= 2 * b:
        rule, source = "hit", "rule"
    elif (b >= 1 and h == 0) or (b >= 2 and b >= 2 * h):
        rule, source = "beat", "rule"
    elif h + b + both == 0:
        rule, source = "beat", "nothing musical"
    elif h + b == 0 and both < 2:
        rule, source = "beat", "too few to tell"     # live (Demo): one text layer is no reason to ask
    else:
        rule, source = "beat", "ask"      # the master can't tell; the beat grid is kept until the creator answers
    return {"rule": rule, "source": source, "counts": counts,
            "evidence": f"{h} on a drum hit between beats, {b} on a beat with no drum hit, {counts['both']} on both, "
                        f"{counts['free']} on neither"}


def choose(m: dict, rule: str, lyric: bool = False) -> dict:
    """The anchor for one event under the edit's rule. Always keeps the creator's exact offset."""
    if lyric:
        return {"type": "lyric"}
    if rule == "hit" and m["hit"]:
        return {"type": "hit", "kind": m["hit"]["kind"], "offsetSec": m["hit"]["offsetSec"]}
    if m["beat"]:
        return {"type": m["beat"]["kind"], "offsetSec": m["beat"]["offsetSec"]}
    if rule == "beat" and m["hit"]:
        return {"type": "hit", "kind": m["hit"]["kind"], "offsetSec": m["hit"]["offsetSec"]}
    return {"type": "free"}


def describe(a: dict, fps: float | None = None) -> str:
    fps = fps or 30.0
    if a["type"] in ("hit", "beat", "downbeat"):
        what = {"hit": f"the {a.get('kind', 'drum')}", "beat": "the beat", "downbeat": "the bar start"}[a["type"]]
        fr = round(a["offsetSec"] * fps)
        if fr == 0:
            return f"on {what}"
        return f"{abs(fr)} frame{'s' if abs(fr) != 1 else ''} {'after' if fr > 0 else 'before'} {what}"
    return {"lyric": "with the sung words", "free": "not on a beat or drum hit"}.get(a["type"], a["type"])


# ------------------------------------------------------------------ the master

def _events(blueprint: dict) -> list[tuple[str, dict, str, dict]]:
    """(decision kind, slot, "start" | "end", anchor) for every cut and text edge in the master."""
    # Live finding (2026-12-09, short2): an edge at the very start or end of the master is not a cut or a timed word,
    # it is where the edit begins or ends; anchoring it to a beat left a gap at 0:00 in the made song.
    frame = 1.0 / (blueprint.get("fps") or 30.0)
    seq_end = max((x["end"]["absSec"] for x in blueprint["slots"] if (x.get("end") or {}).get("absSec") is not None), default=None)

    def edge(a):
        t = a.get("absSec")
        return t is not None and (t <= frame or (seq_end is not None and t >= seq_end - frame))

    out = []
    for s in blueprint["slots"]:
        if s["role"] == "song_audio" or s["start"].get("songSec") is None or s["start"]["songSec"] < 0:
            continue
        kind = "text" if s["role"] == "text" else ("cut" if s["trackKind"] == "video" else None)
        if not kind:
            continue
        if not edge(s["start"]):
            out.append((kind, s, "start", s["start"]))
        if kind == "text" and s.get("end") and not edge(s["end"]):
            out.append((kind, s, "end", s["end"]))
    return out


def annotate(record: dict, blueprint: dict, ref_music: dict | None, previous_rules: dict | None = None) -> dict:
    """Adds `anchor` (start/end) to the record's cut and text decisions and `anchorRules` to the record.
    previous_rules: the record's earlier anchorRules; a rule the creator chose ("source": "you") is kept."""
    fps = blueprint.get("fps")
    evs = _events(blueprint)
    measured = {}
    by_kind: dict[str, list] = {k: [] for k in KINDS}
    for kind, slot, edge, anc in evs:
        lyric = kind == "text" and str((slot.get("text") or {}).get("kind", "")).startswith("lyric")
        m = measure(anc["songSec"], ref_music)
        measured[(slot["slotId"], edge)] = (m, lyric)
        if not lyric:
            by_kind[kind].append(m)
    rules = {}
    for kind in KINDS:
        r = find_rule(by_kind[kind])
        old = (previous_rules or {}).get(kind) or {}
        if old.get("source") == "you" and old.get("rule") in RULES:
            r = {**r, "rule": old["rule"], "source": "you"}
        r["haveHits"] = bool(_hits(ref_music))
        if not r["haveHits"] and r["source"] in ("rule", "ask"):
            r["source"] = "no drum hits measured"
        rules[kind] = r
    record["anchorRules"] = rules
    for d in record["decisions"]:
        if d["kind"] not in KINDS or not d.get("slotId"):
            continue
        rule = rules[d["kind"]]["rule"]
        a = {}
        for edge in ("start", "end"):
            got = measured.get((d["slotId"], edge))
            if got:
                a[edge] = {**choose(got[0], rule, got[1]), "measured": got[0]}
                a[edge]["says"] = describe(a[edge], fps)
        if a:
            d["anchor"] = a
        else:
            d.pop("anchor", None)   # e.g. an edge that turned out to be the start of the edit
    return record


def slot_anchors(record: dict | None) -> dict:
    """{slotId: {"start": anchor, "end": anchor}} for plan.build_plan."""
    out = {}
    for d in (record or {}).get("decisions", []):
        if d.get("anchor") and d.get("slotId") and d["kind"] in KINDS:
            out.setdefault(d["slotId"], {}).update({k: v for k, v in d["anchor"].items() if k in ("start", "end")})
    return out


def open_questions(record: dict | None, fps: float | None = None) -> list[dict]:
    """Anchor questions the creator should answer: one per kind whose rule is "ask"."""
    qs = []
    for kind, r in ((record or {}).get("anchorRules") or {}).items():
        if r.get("source") != "ask":
            continue
        qs.append({"questionId": f"anchor-{kind}", "kind": kind, "topic": "anchor",
                   "text": "Are your cuts timed to the drums or to the beat?" if kind == "cut"
                           else "Is your text timed to the drums or to the beat?",
                   "why": f"In your master: {r['evidence']}.",
                   "options": [{"id": "hit", "label": "To the drums", "detail": "Each one lands at the same distance "
                                "from the same drum hit (kick, snare…) in the new song."},
                               {"id": "beat", "label": "To the beat", "detail": "Each one lands at the same distance "
                                "from the same beat, whether or not a drum plays there."}]})
    return qs


# ------------------------------------------------------------------ the target song

def place(ts: float, anchor: dict | None, tgt: dict | None, *, window: float | None = None) -> tuple[float, str | None, str | None]:
    """The target time for an event that the song mapping put at `ts`, following its anchor. Returns
    (time, method, note). Nothing nearby to anchor to: `ts` unchanged."""
    if not anchor or not tgt or ts is None or anchor.get("type") not in ("hit", "beat", "downbeat"):
        return ts, None, None
    beats = list(tgt.get("beatTimes") or [])
    period = float(np.median(np.diff(beats))) if len(beats) >= 2 else 0.5
    win = window if window is not None else 0.5 * period
    off = float(anchor.get("offsetSec") or 0.0)
    if anchor["type"] == "hit":
        hits = _hits(tgt)
        # the same kind of hit within a beat (a snare comes every other beat); another kind only within half a beat
        same = [h for h in hits if h["kind"] == anchor.get("kind") and abs(h["t"] + off - ts) <= 2 * win]
        if same:
            h = min(same, key=lambda h: abs(h["t"] + off - ts))
            return h["t"] + off, f"anchor_{anchor['kind']}", None
        other = [h for h in hits if h["kind"] != "hat" and abs(h["t"] + off - ts) <= win]
        if other:
            h = min(other, key=lambda h: abs(h["t"] + off - ts))
            return h["t"] + off, f"anchor_{h['kind']}", (f"no {anchor.get('kind')} here in this song; "
                                                         f"used the {h['kind']} instead")
        # no drum here: fall back to the beat, with the same offset
        anchor = {"type": "beat", "offsetSec": off}
        note = f"no drum hit here in this song; kept your offset from the beat"
    else:
        note = None
    pool = beats
    if anchor["type"] == "downbeat" and tgt.get("downbeatTimes"):
        near = [d for d in tgt["downbeatTimes"] if abs(d + off - ts) <= win]
        pool = near or beats
    k = _nearest(pool, ts - off)
    if k is None or abs(pool[k] + off - ts) > win:
        return ts, None, note
    return pool[k] + off, f"anchor_{anchor['type']}", note


def time_warp(ref: dict | None, tgt: dict | None, ref_start: float, ref_end: float, tgt_start: float, tgt_end: float,
              min_diff: float = 1 / 60) -> list[list[float]] | None:
    """Clip-relative [refSec, targetSec] pairs that follow the beats, for keyframes inside a clip (generator.js).
    The master's beats inside the clip land on the target's beats at the same beat distance from the clip start.
    None when plain scaling is within `min_diff` everywhere (nothing to gain)."""
    if not ref or not tgt or not ref.get("beatTimes") or not tgt.get("beatTimes") or ref_end <= ref_start:
        return None
    L, T = ref_end - ref_start, tgt_end - tgt_start
    if T <= 0:
        return None
    rb0, tb0 = time_to_beat(ref, ref_start), time_to_beat(tgt, tgt_start)
    pts = [[0.0, 0.0]]
    for b in ref["beatTimes"]:
        if ref_start + 1e-3 < b < ref_end - 1e-3:
            tt = beat_to_time(tgt, tb0 + (time_to_beat(ref, b) - rb0)) - tgt_start
            if pts[-1][1] < tt < T:
                pts.append([round(b - ref_start, 4), round(tt, 4)])
    pts.append([round(L, 4), round(T, 4)])
    if max(abs(t - r * T / L) for r, t in pts) < min_diff:
        return None
    return pts
