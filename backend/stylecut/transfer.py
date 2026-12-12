"""Transferable techniques: what the creator did, *where* they do it, and how to do the same in new material.

The blueprint already copies the master clip by clip, and recordings (recipes.py) say how each UI step was made. That
replays the master; it can't say where a technique belongs in a song with more choruses, other footage or another
project. Here every technique the creator used becomes:

  template   what to do, with the creator's exact values: an effect chain, keyframed transform (a zoom punch, a shake,
             a fade) with its keyframes in beats from the moment it starts (or seconds from the movement it was timed
             to), a speed change, or a recorded UI recipe (replayed by the StyleCut Bridge)
  examples   every place it was used in the master, each with its context: section and position in it, bar / beat /
             drum hit, sung line or word, the performer's movement (movement.py), camera setup, clip start
  rule       where it goes, read from the examples against every place it was NOT used (rule induction over those
             facts, at most two conditions): "on the first beat of each chorus, on the close angle". Each rule shows
             its evidence (k of n such places in your master), and how often the creator used it where it fits
             ("every 2nd", "about half").

What StyleCut may do with them (the creator's rule, docs/REQUIREMENTS_2026-12.md §1: learn how the creator edits,
never invent a style):
  * a technique only goes where its rule fits, at the creator's own rate, with the creator's own values;
  * a rule that the master shows clearly (2+ examples, all of them fit, most places that fit have it) is used in
    new songs of the same production; anything less (one example, a rule that fits only some examples) is a question
    on the phone first ("You used Black & White on the first beat of the chorus. Use it there in new songs?");
  * techniques go into the creator's library (~/StyleCut/Library) only as learned; other productions use one only
    once the creator has said yes to it.
Nothing here is generated: every value and every step is one the creator made.
"""
from __future__ import annotations

import itertools
import math
from pathlib import Path

from .util import atomic_write_json, new_id, now_iso, read_json, stable_hash

TICKS_PER_SECOND = 254016000000
TOL = 0.075                     # "on" a beat / hit / word within ~2 frames
MAX_CONDITIONS = 2
INTRINSIC = {"AE.ADBE Motion", "AE.ADBE Opacity", "AE.ADBE Time Remapping", "ADBE Motion", "ADBE Opacity"}
TEXT_PARTS = {"AE.ADBE Graphic Group", "AE.ADBE Text"}     # the words themselves: the lyric builder's job
LAYER_ROLES = ("text", "graphic", "adjustment_layer")

FACT_RANK = ["editStart", "editEnd", "move", "moveFamily", "lineStart", "word", "hit", "sectionStart", "lastInSection",
             "section", "barStart", "phrase", "angle", "beat", "clipStart", "role"]
FACT_LABELS = {
    "section": "in the {}", "sectionStart": "on the first beat of a section", "barStart": "on a bar start",
    "beat": "on a beat", "hit": "on a {}", "lineStart": "where a sung line starts", "word": "where a word starts",
    "move": "on {}", "moveFamily": "on a {} movement", "angle": "on the {} setup", "role": "on {} footage",
    "clipStart": "at a cut", "editStart": "at the start of the edit", "editEnd": "at the end of the edit", "lastInSection": "on the last bar of a section", "phrase": "on bar {} of the section",
}


# ------------------------------------------------------------------ facts about a moment

def facts_at(t: float, ctx: dict, clip: dict | None = None) -> dict:
    """The facts at song time t that a rule may use. ctx: music, lyrics, moves (song seconds), clipStarts."""
    from .movement import FAMILY, at as move_at
    music = ctx.get("music") or {}
    f: dict = {}
    secs = music.get("sections") or []
    sec = next((s for s in secs if s["startSec"] - TOL <= t < s["endSec"] - TOL), None)
    if sec:
        f["section"] = sec.get("label") or sec.get("cluster")
        if abs(t - sec["startSec"]) <= TOL:
            f["sectionStart"] = True
    # bar starts as impacts.py reads them (a regular grid in the edit's own phase), cached per music doc
    if "_bars" not in ctx:
        from .impacts import bar_starts
        ctx["_bars"] = bar_starts(music, ctx.get("span"))
    downs = ctx["_bars"]
    beats = music.get("beatTimes") or []
    if any(abs(t - d) <= TOL for d in downs):
        f["barStart"] = True
        if sec:
            in_sec = [d for d in downs if sec["startSec"] - TOL <= d < sec["endSec"] - TOL]
            k = min(range(len(in_sec)), key=lambda i: abs(in_sec[i] - t)) if in_sec else None
            if k is not None:
                f["phrase"] = k % 4 + 1               # bar 1-4 of each 4-bar phrase
                if k == len(in_sec) - 1:
                    f["lastInSection"] = True
    if any(abs(t - b) <= TOL for b in beats):
        f["beat"] = True
    from .anchors import _hits
    near = [h for h in _hits(music) if abs(h["t"] - t) <= TOL and h["kind"] != "hat"]
    if near:
        f["hit"] = min(near, key=lambda h: abs(h["t"] - t))["kind"]
    for line in (ctx.get("lyrics") or {}).get("lines") or []:
        ws = line.get("words") or []
        if ws and abs(float(ws[0]["start"]) - t) <= TOL:
            f["lineStart"] = True
        if any(abs(float(w["start"]) - t) <= TOL for w in ws):
            f["word"] = True
    if ctx.get("moves"):
        mv = move_at(ctx["moves"], t)
        if mv:
            f["move"] = mv["type"]
            f["moveFamily"] = FAMILY.get(mv["type"], mv["type"])
    if any(abs(t - c) <= TOL for c in ctx.get("clipStarts") or []):
        f["clipStart"] = True
    if ctx.get("span"):
        if abs(t - ctx["span"][0]) <= TOL:
            f["editStart"] = True
        elif abs(t - ctx["span"][1]) <= TOL:
            f["editEnd"] = True
    if clip:
        if clip.get("angleName"):
            f["angle"] = clip["angleName"]
        if clip.get("role"):
            f["role"] = clip["role"]
    return f


def says(cond: tuple) -> str:
    k, v = cond
    tmpl = FACT_LABELS.get(k, k)
    if k == "move":
        from .movement import LABELS
        v = LABELS.get(v, v)
    return tmpl.format(v) if "{}" in tmpl else tmpl


def rule_says(conds) -> str:
    return " and ".join(says(c) for c in conds) if conds else "anywhere"


def _fits(f: dict, conds) -> bool:
    return all(f.get(k) == v for k, v in conds)


# ------------------------------------------------------------------ the rule

def find_rule(examples: list[dict], places: list[dict]) -> dict:
    """examples: facts where the creator used the technique; places: facts at every comparable place in the master
    (examples included). The fewest conditions that every example meets and that pick out the examples best."""
    n = len(examples)
    if not n:
        return {"conditions": [], "source": "no examples"}
    shared = set.intersection(*[set(e.items()) for e in examples])
    cands = [()]
    for k in range(1, MAX_CONDITIONS + 1):
        cands += list(itertools.combinations(sorted(shared, key=str), k))
    best = None
    for c in cands:
        fit = sum(1 for p in places if _fits(p, c))
        if fit == 0:
            continue
        precision = n / fit if fit >= n else 1.0
        # a shared fact beats "anywhere"; on a tie the more telling fact wins (the edit's start over "a beat")
        key = (precision, len(c) > 0, -len(c), -sum(FACT_RANK.index(k) if k in FACT_RANK else len(FACT_RANK) for k, _ in c))
        if best is None or key > best[0]:
            best = (key, c, fit)
    key, conds, fit = best
    precision = key[0]
    r = {"conditions": [list(x) for x in conds], "says": rule_says(conds), "examples": n, "fits": fit,
         "share": round(precision, 3),
         "evidence": f"used at {n} of the {fit} place{'s' if fit != 1 else ''} in your master that are {rule_says(conds)}"}
    if n == 1:
        r["source"] = "one example"
    elif precision >= 0.6:
        r["source"] = "clear"
    else:
        r["source"] = "only some"
    return r


def every_nth(example_idx: list[int]) -> int | None:
    """The creator's rate among the places that fit: 1 = all, 2 = every 2nd… None when it's not regular."""
    if len(example_idx) < 2:
        return None
    steps = [b - a for a, b in zip(example_idx, example_idx[1:])]
    return steps[0] if all(s == steps[0] for s in steps) and steps[0] > 0 else None


# ------------------------------------------------------------------ what a technique is

def _beat_of(music: dict | None, t: float) -> float | None:
    from .timing import time_to_beat
    if not music or not music.get("beatTimes"):
        return None
    return time_to_beat(music, t)


def _intrinsic(blueprint: dict) -> set[str]:
    vids = [s for s in blueprint["slots"] if s["trackKind"] == "video" and s["role"] not in LAYER_ROLES]
    if len(vids) >= 2:
        sets = [set(c["matchName"] for c in s.get("components") or []) for s in vids]
        return set.intersection(*sets) | INTRINSIC
    return set(INTRINSIC)


def _kf_shape(param: dict, slot: dict, music, t0_song: float) -> dict | None:
    kfs = param.get("keyframes") or []
    if len(kfs) < 2:
        return None
    src_in = slot.get("sourceInSec") or 0.0
    s0 = slot["start"]["songSec"]
    out = []
    for k in kfs:
        clip_sec = float(k["ticks"]) / TICKS_PER_SECOND - src_in
        song = s0 + clip_sec
        b0, b = _beat_of(music, t0_song), _beat_of(music, song)
        out.append({"sec": round(song - t0_song, 4), "beats": round(b - b0, 3) if b0 is not None and b is not None else None,
                    "value": k.get("value"), "interpolation": k.get("interpolation")})
    return {"keyframes": out}


def _norm_values(kfs: list[dict]) -> list:
    out = []
    for k in kfs:
        v = k["value"]
        out.append([round(x, 2) for x in v] if isinstance(v, list) else round(v, 2) if isinstance(v, (int, float)) else v)
    return out


def extract(blueprint: dict, music: dict | None, *, recipes_by_slot: dict | None = None) -> list[dict]:
    """The techniques in a master, each with its template and the places it was used (song seconds)."""
    intrinsic = _intrinsic(blueprint)
    tech: dict[str, dict] = {}

    def add(key, kind, name, template, slot, t0, t1):
        e = tech.setdefault(key, {"key": key, "kind": kind, "name": name, "template": template, "uses": []})
        e["uses"].append({"slotId": slot["slotId"], "songSec": round(t0, 4), "songEndSec": round(t1, 4),
                          "clipStartSec": slot["start"]["songSec"], "angleId": slot.get("angleId"), "role": slot["role"],
                          "takeId": slot.get("sourceTakeId")})

    for s in blueprint["slots"]:
        if s["trackKind"] != "video" or s["role"] == "song_audio" or s["start"].get("songSec") is None:
            continue
        layer = s["role"] in LAYER_ROLES
        if s["start"]["songSec"] < 0:
            continue
        s0, s1 = s["start"]["songSec"], s["end"]["songSec"]
        # 1. effect chains (whole clip)
        chain = [c for c in sorted(s.get("components") or [], key=lambda c: c.get("index", 0))
                 if c["matchName"] not in intrinsic and c["matchName"] not in TEXT_PARTS]
        if chain:
            from .techniques import chain_signature
            sig = chain_signature(chain)
            name = " + ".join(c.get("displayName") or c["matchName"].replace("AE.ADBE ", "") for c in chain)
            if layer:
                name += " (layer)"
            add(f"chain:{sig}", "layer_chain" if layer else "effect_chain", name,
                {"components": chain, "span": "clip", "layer": layer}, s, s0, s1)
        # 2. keyframed transforms inside the clip (zoom punch, shake, fade…)
        for c in s.get("components") or []:
            for p in c.get("params") or []:
                kfs = p.get("keyframes") or []
                if len(kfs) < 2:
                    continue
                first = s0 + float(kfs[0]["ticks"]) / TICKS_PER_SECOND - (s.get("sourceInSec") or 0.0)
                shape = _kf_shape(p, s, music, first)
                if not shape:
                    continue
                vals = _norm_values(shape["keyframes"])
                beats = [k["beats"] for k in shape["keyframes"]]
                sig = stable_hash([c["matchName"], p.get("index"), vals, [round(b * 4) / 4 if b is not None else None for b in beats]])
                pname = p.get("displayName") or p.get("name") or f"parameter {p.get('index')}"
                label = f"{c.get('displayName') or c['matchName'].replace('AE.ADBE ', '')} {pname}: " + " → ".join(map(str, vals))
                last = first + shape["keyframes"][-1]["sec"]
                add(f"kf:{sig}", "keyframes", label + (" (layer)" if layer else ""),
                    {"matchName": c["matchName"], "displayName": c.get("displayName"), "paramIndex": p.get("index"),
                     "paramName": pname, "keyframes": shape["keyframes"], "layer": layer}, s, first, last)
        if layer:
            continue
        # 3. speed
        if s.get("speed") not in (None, 1, 1.0):
            add(f"speed:{round(float(s['speed']), 3)}", "speed", f"Speed {round(float(s['speed']) * 100)}%",
                {"speed": s["speed"]}, s, s0, s1)
        # 4. recorded UI work (recipes.py) done to this clip
        for r in (recipes_by_slot or {}).get(s["slotId"], s.get("recipes") or []):
            if r.get("abandoned") or not r.get("steps"):
                continue
            sig = stable_hash([st.get("kind") for st in r["steps"]] + [r.get("label")])
            add(f"recipe:{sig}", "recipe", r.get("label") or "recorded steps",
                {"recipeId": r.get("recipeId"), "steps": r["steps"], "expect": r.get("expect"), "builtin": r.get("builtin")},
                s, s0, s1)
    return list(tech.values())


# ------------------------------------------------------------------ learning from a master

def _clip_starts(blueprint: dict) -> list[float]:
    return sorted({s["start"]["songSec"] for s in blueprint["slots"]
                   if s["trackKind"] == "video" and s["role"] not in ("text",) and (s["start"].get("songSec") or -1) > 0.05})


def _places(ctx: dict, t0: float, t1: float) -> list[float]:
    """Every comparable moment of a stretch of song: beats, cuts, word starts and movements."""
    music = ctx.get("music") or {}
    ts = list(music.get("beatTimes") or []) + list(ctx.get("clipStarts") or [])
    for line in (ctx.get("lyrics") or {}).get("lines") or []:
        ts += [float(w["start"]) for w in line.get("words") or []]
    ts += [m["songSec"] for m in ctx.get("moves") or []]
    ts += list(ctx.get("span") or [])
    out = []
    for t in sorted(x for x in ts if t0 - TOL <= x <= t1 + TOL):
        if not out or t - out[-1] > TOL:
            out.append(t)
    return out


def _clip_at(blueprint_or_plan_clips: list[dict], t: float) -> dict | None:
    under = [c for c in blueprint_or_plan_clips if c["start"] - TOL <= t < c["end"] - TOL]
    return max(under, key=lambda c: c.get("trackIndex", 0)) if under else None


def learn(blueprint: dict, music: dict | None, lyrics: dict | None, moves: list[dict] | None, angle_names: dict,
          *, recipes_by_slot: dict | None = None, previous: dict | None = None) -> dict:
    """Learned techniques of one master: template, examples with their facts, rule, rate. `previous`: the last
    learned doc; the creator's answers (approved / rejected / their own rule) are kept per technique key."""
    ctx = {"music": music, "lyrics": lyrics, "moves": moves or [], "clipStarts": _clip_starts(blueprint)}
    clips = [{"start": s["start"]["songSec"], "end": s["end"]["songSec"], "trackIndex": s["trackIndex"],
              "role": s["role"], "angleName": angle_names.get(s.get("angleId"))}
             for s in blueprint["slots"] if s["trackKind"] == "video" and s["role"] not in LAYER_ROLES
             and s["start"].get("songSec") is not None]
    span = (min((c["start"] for c in clips), default=0.0), max((c["end"] for c in clips), default=0.0))
    ctx["span"] = span
    places = _places(ctx, *span)
    place_facts = [(t, facts_at(t, ctx, _clip_at(clips, t))) for t in places]
    prev = {t["key"]: t for t in (previous or {}).get("techniques") or []}
    out = []
    for tq in extract(blueprint, music, recipes_by_slot=recipes_by_slot):
        ex, moments = [], []
        for u in tq["uses"]:
            under = ({"role": u["role"], "angleName": angle_names.get(u.get("angleId"))}
                     if tq["kind"] in ("effect_chain", "speed", "recipe") else _clip_at(clips, u["songSec"]))
            f = facts_at(u["songSec"], ctx, under)
            u["facts"] = f
            # copies stacked at one moment (the same take layered three times) are one example
            if any(abs(u["songSec"] - m) <= TOL for m in moments):
                continue
            moments.append(u["songSec"])
            ex.append(f)
        # the edit's own first and last moment have their own opening / closing layers (impacts.py does the same):
        # they don't count against a rule the rest of the examples share
        edge = [abs(m - span[0]) <= TOL or abs(m - span[1]) <= TOL for m in moments]
        if any(edge) and not all(edge):
            tq["atEdges"] = [round(m, 3) for m, e in zip(moments, edge) if e]
            ex = [f for f, e in zip(ex, edge) if not e]
            moments = [m for m, e in zip(moments, edge) if not e]
        # the examples' own moments count as places too
        pf = list(place_facts)
        for m, f in zip(moments, ex):
            if not any(abs(t - m) <= TOL for t, _ in pf):
                pf.append((m, f))
        if tq["template"].get("span") == "clip" or tq["kind"] in ("speed", "recipe"):
            # whole-clip techniques can only go where a clip starts
            pf = [(t, f) for t, f in pf if f.get("clipStart") or any(abs(t - u["songSec"]) <= TOL for u in tq["uses"])]
            for (t, f) in pf:
                if any(abs(t - u["songSec"]) <= TOL for u in tq["uses"]):
                    f["clipStart"] = True
        rule = find_rule(ex, [f for _, f in pf])
        conds = [tuple(c) for c in rule["conditions"]]
        fitting = sorted(t for t, f in pf if _fits(f, conds))
        idx = [min(range(len(fitting)), key=lambda i: abs(fitting[i] - m)) for m in moments] if fitting else []
        rule["everyNth"] = every_nth(sorted(set(idx))) if rule.get("share", 1) < 1 else 1
        # timing inside: follow a movement when the technique starts on one, else the beat
        tq["timing"] = "move" if all(f.get("move") for f in ex) and ex else "beats"
        old = prev.get(tq["key"]) or {}
        if not rule.get("conditions"):
            rule["source"] = "no pattern"
            rule["evidence"] = f"used {len(moments)} time{'s' if len(moments) != 1 else ''}; nothing in common the music, words or moves show"
        tq["moments"] = [round(m, 3) for m in moments]
        tq["placedBy"] = ("impacts and lyrics" if tq["template"].get("layer") else "this module")
        status = old.get("status") or ("ready" if rule.get("source") == "clear" else "ask")
        if old.get("rule", {}).get("source") == "you":
            rule = old["rule"]
        out.append({"techniqueId": old.get("techniqueId") or new_id(), **tq, "rule": rule, "status": status,
                    **({"answeredAt": old["answeredAt"]} if old.get("answeredAt") else {})})
    link_follows(out)
    return {"schemaVersion": 1, "learnedAt": now_iso(), "blueprintId": blueprint.get("blueprintId"),
            "places": len(places), "techniques": out}


MAX_FOLLOW_SEC = 2.0


def _short(name: str, n: int = 40) -> str:
    return name if len(name) <= n else name[: n - 1] + "…"


def link_follows(techs: list[dict]) -> None:
    """Relationships: a technique that always comes a fixed time after another one (the second hit of an impact
    0.27 s after the first, a lens bend inside its layer) is part of that one, wherever it goes. Only linked to a
    "root": a technique with its own clear rule (2+ uses, every place that fits has it)."""
    def all_moments(t):
        return sorted(set((t.get("moments") or []) + (t.get("atEdges") or [])))

    def is_root(t):
        r = t["rule"]
        return (r.get("source") == "clear" and r.get("share", 0) >= 1 and len(t.get("moments") or []) >= 2
                and not (t["kind"] == "keyframes" and t["template"].get("layer")))
    roots = [t for t in techs if is_root(t)]
    for b in techs:
        if b in roots:
            continue
        mb = all_moments(b)
        if len(mb) < 2:
            continue
        best = None
        for a in roots:
            ma = all_moments(a)
            deltas = []
            for m in mb:
                before = [m - x for x in ma if -1e-6 <= m - x <= MAX_FOLLOW_SEC]
                if not before:
                    break
                deltas.append(min(before))
            if len(deltas) != len(mb):
                continue
            d = sorted(deltas)[len(deltas) // 2]
            if max(abs(x - d) for x in deltas) > TOL:
                continue
            key = (-d, len(ma))
            if best is None or key > best[0]:
                best = (key, a, d)
        if not best:
            continue
        _, a, d = best
        n = len(mb)
        b["rule"] = {"conditions": [], "follows": a["key"], "offsetSec": round(d, 3),
                     "says": (f"with {_short(a['name'])}" if d <= TOL else f"{d:.2f} s after {_short(a['name'])}"),
                     "examples": n, "share": 1.0, "everyNth": 1,
                     "evidence": f"each of its {n} uses comes {d:.2f} s after {_short(a['name'])}", "source": "clear"}
        if b.get("status") == "ask":
            b["status"] = "ready"


# ------------------------------------------------------------------ applying to a new song

def choose_moments(tq: dict, ctx: dict, clips: list[dict], t0: float, t1: float,
                   by_key: dict | None = None, _depth: int = 0) -> list[tuple[float, dict]]:
    """Where a technique goes in a new song: every place its rule fits, at the creator's rate; a technique that
    follows another goes the same time after each of that one's places."""
    if tq["rule"].get("follows"):
        root = (by_key or {}).get(tq["rule"]["follows"])
        if not root or _depth > 3:
            return []
        off = float(tq["rule"].get("offsetSec") or 0.0)
        return [(round(t + off, 4), f) for t, f in choose_moments(root, ctx, clips, t0, t1, by_key, _depth + 1)
                if t + off < t1 + TOL]
    conds = [tuple(c) for c in tq["rule"].get("conditions") or []]
    if not conds:
        return []           # "anywhere" is never a rule StyleCut acts on
    fits = []
    for t in _places(ctx, t0, t1):
        f = facts_at(t, ctx, _clip_at(clips, t))
        if _fits(f, conds):
            fits.append((t, f))
    n = tq["rule"].get("everyNth") or 1
    if tq["rule"].get("share", 1) < 1 and not tq["rule"].get("everyNth"):
        # irregular: the creator's share of the places, spread evenly
        k = max(1, round(1 / max(tq["rule"]["share"], 1e-3)))
        n = k
    return fits[::n]


def _kf_at(tq: dict, moment: float, music: dict | None, clip_song_start: float) -> list[dict]:
    """The technique's keyframes for a moment, as seconds from the clip's start (generator.js: kf.clipSec)."""
    from .timing import beat_to_time
    out = []
    b0 = _beat_of(music, moment)
    for k in tq["template"]["keyframes"]:
        if tq.get("timing") != "move" and k.get("beats") is not None and b0 is not None:
            t = beat_to_time(music, b0 + k["beats"])
        else:
            t = moment + k["sec"]
        out.append({"clipSec": round(t - clip_song_start, 4), "value": k["value"], "interpolation": k.get("interpolation")})
    return out


def apply(plan_doc: dict, learned: list[dict], *, music: dict | None, lyrics: dict | None, moves: dict | None,
          angle_names: dict, take_angles: dict, seq0: float, allow=("ready", "approved")) -> dict:
    """Adds the creator's techniques to a new song's plan wherever their rules fit and the plan doesn't have them yet.
    Returns {"added": [...], "skipped": [...]} and writes the additions into the placements."""
    vids = [p for p in plan_doc["placements"] if p["trackKind"] == "video" and p["role"] not in ("text", "song_audio")
            and not p.get("nestedSequenceId")]
    clips = [{"start": p["startSec"] - seq0, "end": p["endSec"] - seq0, "trackIndex": p["trackIndex"], "role": p["role"],
              "angleName": angle_names.get(take_angles.get(p.get("takeId"))), "pl": p} for p in vids]
    all_moves = [m for ms in (moves or {}).values() for m in ms]
    ctx = {"music": music, "lyrics": lyrics, "moves": all_moves,
           "clipStarts": [c["start"] for c in clips if c["start"] > 0.05]}
    span = (min((c["start"] for c in clips), default=0.0), max((c["end"] for c in clips), default=0.0))
    ctx["span"] = span
    by_key = {t["key"]: t for t in learned}
    added, skipped = [], []
    for tq in learned:
        if tq["template"].get("layer"):
            continue              # graphic / text layers: placed by impacts.py and the lyric builder, not here
        if tq.get("status") not in allow:
            skipped.append({"technique": tq["name"], "why": {"ask": "waiting for your OK on the phone",
                                                              "rejected": "you said not to reuse it",
                                                              "master_only": "you said: only where your master has it"}
                            .get(tq.get("status"), tq.get("status"))})
            continue
        for t, f in choose_moments(tq, ctx, clips, *span, by_key=by_key):
            c = _clip_at(clips, t)
            if not c:
                continue
            pl = c["pl"]
            if any(x.get("key") == tq["key"] for x in pl.get("techniques") or []):
                continue
            if _has(pl, tq, t - c["start"]):
                continue          # the master's own copy already put it here
            why = f"your rule: {tq['rule']['says']} ({tq['rule']['evidence']})"
            if tq["kind"] == "effect_chain":
                if abs(t - c["start"]) > TOL:
                    continue
                for comp in tq["template"]["components"]:
                    pl.setdefault("components", []).append({**comp, "addedBy": tq["key"]})
            elif tq["kind"] == "keyframes":
                kfs = _kf_at(tq, t, music, c["start"])
                if kfs[-1]["clipSec"] > c["end"] - c["start"] + 1e-3 or kfs[0]["clipSec"] < -1e-3:
                    skipped.append({"technique": tq["name"], "at": round(t, 2), "why": "doesn't fit inside the clip there"})
                    continue
                _merge_keyframes(pl, tq, kfs)
            elif tq["kind"] == "speed":
                if abs(t - c["start"]) > TOL or pl.get("role") != "broll":
                    # a speed change on lip-synced footage would break the sync; only on footage without singing
                    skipped.append({"technique": tq["name"], "at": round(t, 2), "why": "speed changes only go on b-roll"})
                    continue
                pl["speed"] = tq["template"]["speed"]
            elif tq["kind"] == "recipe":
                if abs(t - c["start"]) > TOL:
                    continue
                pl.setdefault("uiAssist", []).append({"action": "replay", "recipeId": tq["template"].get("recipeId"),
                                                      "label": tq["name"], "steps": tq["template"]["steps"],
                                                      "expect": tq["template"].get("expect")})
            pl.setdefault("techniques", []).append({"key": tq["key"], "name": tq["name"], "songSec": round(t, 3), "why": why})
            pl.setdefault("warnings", []).append(f"added {tq['name']} at {t:.1f}s — {why}")
            added.append({"technique": tq["name"], "songSec": round(t, 3), "slotId": pl.get("slotId"), "why": why})
    return {"added": added, "skipped": skipped}


def _has(pl: dict, tq: dict, clip_sec: float) -> bool:
    if tq["kind"] == "effect_chain":
        names = [c["matchName"] for c in pl.get("components") or []]
        return all(c["matchName"] in names for c in tq["template"]["components"])
    if tq["kind"] == "keyframes":
        for c in pl.get("components") or []:
            if c["matchName"] == tq["template"]["matchName"]:
                for p in c.get("params") or []:
                    if p.get("index") == tq["template"]["paramIndex"] and len(p.get("keyframes") or []) >= 2:
                        return True
    if tq["kind"] == "recipe":
        return any(u.get("recipeId") == tq["template"].get("recipeId") for u in pl.get("uiAssist") or [])
    return False


def _merge_keyframes(pl: dict, tq: dict, kfs: list[dict]) -> None:
    """Keyframes go on the clip's own component of that kind (Motion, Opacity) when it has one."""
    tpl = tq["template"]
    comps = pl.setdefault("components", [])
    comp = next((c for c in comps if c["matchName"] == tpl["matchName"]), None)
    if comp is None:
        comp = {"matchName": tpl["matchName"], "displayName": tpl.get("displayName"), "params": [], "addedBy": tq["key"]}
        comps.append(comp)
    else:
        comp = {**comp, "params": [dict(p) for p in comp.get("params") or []]}
        comps[comps.index(next(c for c in comps if c["matchName"] == tpl["matchName"]))] = comp
    p = next((x for x in comp["params"] if x.get("index") == tpl["paramIndex"]), None)
    if p is None:
        p = {"index": tpl["paramIndex"], "displayName": tpl.get("paramName")}
        comp["params"].append(p)
    p["keyframes"] = kfs
    p["addedBy"] = tq["key"]


# ------------------------------------------------------------------ the library across productions

def library_dir(root: Path) -> Path:
    return root / "Library" / "Techniques"


def save_to_library(root: Path, production_name: str, learned: dict) -> int:
    """Each technique joins the creator's library (one file per technique key), with where it came from. A technique
    already there keeps its status; examples from this production are replaced."""
    d = library_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    n = 0
    for tq in learned.get("techniques") or []:
        path = d / f"{tq['key'].replace(':', '_')}.json"
        cur = read_json(path) if path.exists() else {"key": tq["key"], "kind": tq["kind"], "name": tq["name"],
                                                       "template": tq["template"], "status": "learned", "from": {}}
        cur["from"][production_name] = {"rule": tq["rule"], "examples": len(tq["uses"]), "timing": tq.get("timing"),
                                        "status": tq.get("status"), "updatedAt": now_iso()}
        if tq.get("status") == "approved":
            cur["status"] = "approved"
        elif tq.get("status") == "rejected" and cur.get("status") != "approved":
            cur["status"] = "rejected"
        atomic_write_json(path, cur)
        n += 1
    return n


def from_library(root: Path) -> list[dict]:
    """The creator's approved techniques from every production, each with its most-used rule."""
    d = library_dir(root)
    out = []
    for p in sorted(d.glob("*.json")) if d.exists() else []:
        doc = read_json(p)
        if doc.get("status") != "approved" or not doc.get("from"):
            continue
        prod, info = max(doc["from"].items(), key=lambda kv: kv[1].get("examples", 0))
        out.append({"key": doc["key"], "kind": doc["kind"], "name": doc["name"], "template": doc["template"],
                    "rule": info["rule"], "timing": info.get("timing", "beats"), "status": "approved",
                    "fromProduction": prod})
    return out


# ------------------------------------------------------------------ questions

def questions(learned: dict) -> list[dict]:
    """One phone question per technique whose rule the master can't settle."""
    qs = []
    for tq in learned.get("techniques") or []:
        if tq.get("status") != "ask" or not tq["rule"].get("conditions") or tq["template"].get("layer"):
            continue
        r = tq["rule"]
        where = r["says"]
        detail = (f"In your master you used it {r['evidence'].removeprefix('used ')}." if r.get("source") != "one example"
                  else f"You used it once, {where}.")
        qs.append({"questionId": f"technique-{stable_hash(tq['key'])[:10]}", "key": tq["key"],
                   "text": f"Use {tq['name']} {where} in new songs?", "why": detail,
                   "options": [{"id": "approved", "label": "Yes, there"},
                               {"id": "master_only", "label": "Only where my master has it"},
                               {"id": "rejected", "label": "Don't reuse it"}]})
    return qs
