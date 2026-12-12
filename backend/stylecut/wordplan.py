"""Words from scratch: the creator's word rules, measured in the master and applied to a new song.

The editor asked (2026-12-09) for each song to be built from scratch: "depending on the beat, it might add more words
to the edit or less hits at different times". A copy of the master keeps the master's number of words; here the number
of words comes from the new song, the way the creator placed them follows the master.

Measured in the master (song seconds, every layer of the edit):
  * the main word track: the track whose layers show the sung words one after another (short2: V2, word by word);
    how many of the sung words it shows (coverage), each layer's start relative to the sung word, and its end (until
    the next word; at the end of a line, until the next line starts);
  * emphasis: layers on other tracks stacked on some words (short2: V5/V7 copies on the last word of each line, on the
    kick after the word starts): which words (by their place in the line) and the stack's shape relative to that kick;
  * fixed layers: words that are not sung (titles, tags): same place from the start of the edit.
Nothing is invented: a rule that the master does not show clearly comes back as a question for the creator.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter

from . import anchors, impacts, lyrics

# How editors shorten sung words on screen (short2: "WIT U", "OK" for "with you", "okay").
SHORTHAND = {"u": "you", "ur": "your", "wit": "with", "ok": "okay", "n": "and", "2": "to", "4": "for", "r": "are",
             "y": "why", "b": "be", "cuz": "because", "bc": "because", "tho": "though", "da": "the", "dat": "that",
             "wanna": "want", "gonna": "going", "luv": "love", "nite": "night", "thru": "through"}
FRAME = 1 / 30


def canon(w: str) -> str:
    w = lyrics.norm_word(w).replace("'", "")
    return SHORTHAND.get(w, w)


def same_word(a: str, b: str, fuzzy: bool = True) -> bool:
    a, b = canon(a), canon(b)
    return a == b or (fuzzy and min(len(a), len(b)) >= 4 and difflib.SequenceMatcher(a=a, b=b).ratio() >= 0.8)


def sung_words(lyr: dict | None, t0: float, t1: float) -> list[dict]:
    """The words sung between t0 and t1 (song seconds), in order: {text, start, end, line, pos, n, last, first}."""
    out = []
    for li, line in enumerate((lyr or {}).get("lines") or []):
        ws = line.get("words") or []
        for k, w in enumerate(ws):
            if t0 - 1e-6 <= w["start"] < t1:
                out.append({"text": w["text"], "start": w["start"], "end": w.get("end", w["start"] + 0.3), "line": li,
                            "pos": k, "n": len(ws), "last": k == len(ws) - 1, "first": k == 0})
    return out


def _match(layer: dict, sung: list[dict], tol: float = 1.5) -> int | None:
    """Index of the first sung word a layer's words show (nearest in time), or None."""
    tt = (layer.get("text") or "").split()
    if not tt:
        return None
    # exact words first (live short2: "HATE" matched "that" when close spellings counted as much as exact ones)
    for fuzzy in (False, True):
        best = None
        for i in range(len(sung) - len(tt) + 1):
            if all(same_word(a, sung[i + j]["text"], fuzzy) for j, a in enumerate(tt)):
                d = abs(sung[i]["start"] - layer["start"])
                if d <= tol and (best is None or d < best[0]):
                    best = (d, i)
        if best:
            return best[1]
    return None


def _median(xs: list[float], default: float = 0.0) -> float:
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else default


def _hit_in(music: dict | None, t0: float, t1: float, kind: str | None) -> float | None:
    """The first strong hit of this kind (any kick or snare when kind is None) between t0 and t1."""
    for h in anchors._hits(music):
        if t0 - FRAME <= h["t"] < t1 and (h["kind"] == kind if kind else h["kind"] != "hat"):
            return h["t"]
    return None


def _role(w: dict) -> str:
    return "line_last" if w["last"] else ("line_first" if w["first"] else "inside")


def learn(layers: list[dict], sung: list[dict], music: dict | None, edit_start: float,
          transitions: list[dict] | None = None) -> dict:
    """layers: every text layer of the master: {id, track, start, end, text (None when unreadable)}, song seconds.
    sung: sung_words() over the edit. transitions: the master's transitions {track, at (song s of the cut), name,
    matchName, durationSec, alignment, singleSided}. Returns the creator's word rules (with the evidence), or "ask"."""
    for ly in layers:
        ly["_m"] = _match(ly, sung)
    by_track = Counter(ly["track"] for ly in layers if ly["_m"] is not None)
    if not by_track or not sung:
        return {"rule": "ask", "why": "no on-screen word could be matched to a sung word", "fixed": _fixed(layers, set(), edit_start)}
    main_track = by_track.most_common(1)[0][0]
    main = sorted((ly for ly in layers if ly["track"] == main_track), key=lambda l: l["start"])
    covered = {ly["_m"] + j for ly in main if ly["_m"] is not None for j in range(len((ly["text"] or "").split()))}
    coverage = len(covered) / len(sung)
    offsets = [ly["start"] - sung[ly["_m"]]["start"] for ly in main if ly["_m"] is not None]
    gaps = [b["start"] - a["end"] for a, b in zip(main, main[1:])]
    contiguous = sum(1 for g in gaps if abs(g) <= 2 * FRAME) / len(gaps) if gaps else 0.0
    # emphasis: other tracks' layers that start while a main word is on screen. A stack starting on a drum hit is
    # placed on the same kind of hit in the new song (short2: the kick under the last word of a line).
    emph: dict[str, list] = {}
    used = {ly["id"] for ly in main}
    for ly in sorted((l for l in layers if l["track"] != main_track), key=lambda l: l["start"]):
        host = next((m for m in main if m["start"] - FRAME <= ly["start"] < m["end"] - FRAME and m["_m"] is not None), None)
        if host is None:
            continue
        if ly.get("text") and not same_word(ly["text"].split()[0], (host["text"] or "").split()[0]) \
                and ly["start"] < host["start"] + FRAME and ly["end"] - ly["start"] > host["end"] - host["start"] + FRAME:
            continue          # a different word laid over the main one for longer (a title, e.g. MAMA) stays fixed
        w = sung[host["_m"] + len((host["text"] or "").split()) - 1]
        stack = emph.setdefault(host["id"], [])
        if not stack:
            hit = anchors.measure(ly["start"], music).get("hit")
            first = {"base": hit["t"] if hit else host["start"], "from": "hit" if hit else "word",
                     "kind": hit["kind"] if hit else None}
        else:
            first = stack[0]["_first"]
        stack.append({"id": ly["id"], "track": ly["track"], "offset": round(ly["start"] - first["base"], 4),
                      "dur": round(ly["end"] - ly["start"], 4), "from": first["from"], "kind": first["kind"],
                      "role": _role(w), "_first": first})
        used.add(ly["id"])
    for stack in emph.values():
        for e in stack:
            e.pop("_first", None)
    roles = Counter(v[0]["role"] for v in emph.values())
    emph_roles = [r for r, n in roles.items() if n >= 2 or n / max(1, len(emph)) >= 0.5]
    patterns = {}
    for host_id, stack in emph.items():
        r = stack[0]["role"]
        if r in emph_roles and len(stack) > len(patterns.get(r, [])):
            patterns[r] = stack
    grid = _emphasis_grid([ly for ly in layers if any(e["id"] == ly["id"] for st in emph.values() for e in st)],
                          music, edit_start, max((ly["end"] for ly in layers), default=edit_start))
    durs = sorted(ly["end"] - ly["start"] for ly in main)
    min_dur = durs[max(0, len(durs) // 10)] if durs else 0.2
    rules = {
        "rule": "sung_words" if coverage >= 0.5 else "ask",
        "why": f"{len(covered)} of the {len(sung)} sung words are on screen, one after another on video track "
               f"{main_track + 1}; none stays less than {round(min_dur * 30)} frames",
        "minDurSec": round(min_dur, 4),
        "mainTrack": main_track, "coverage": round(coverage, 3),
        "offsetSec": round(_median(offsets), 4),
        "contiguous": round(contiguous, 3),
        "lineHoldSec": round(_median([ly["end"] - sung[ly["_m"]]["start"] for ly in main
                                      if ly["_m"] is not None and sung[ly["_m"] + len((ly["text"] or "").split()) - 1]["last"]], 0.0), 4),
        "allCaps": sum(1 for ly in main if (ly["text"] or "").isupper()) >= max(1, len([l for l in main if l["text"]])) / 2,
        "templates": [ly["id"] for ly in main],
        "templateText": {ly["id"]: ly["text"] for ly in main if ly.get("text")},
        # the creator's own layers for each kind of word (a line's last word often has its own look and hold)
        "templatesByRole": {r: ids for r in ("line_last", "inside", "line_first")
                            if (ids := [ly["id"] for ly in main if ly["_m"] is not None
                                        and _role(sung[ly["_m"] + len((ly["text"] or "").split()) - 1]) == r])},
        "emphasis": {r: patterns[r] for r in emph_roles if r in patterns},
        "emphasisEvidence": dict(roles),
        **({"emphasisGrid": grid} if grid else {}),
        "fixed": _fixed(layers, used, edit_start),
        "transitions": _learn_transitions(main, sung, [t for t in transitions or [] if t.get("track") == main_track]),
    }
    for ly in layers:
        ly.pop("_m", None)
    return rules


def _emphasis_grid(emph_layers: list[dict], music: dict | None, edit_start: float, edit_end: float) -> dict | None:
    """The emphasis stacks as impacts on the bar starts (impacts.py), when that is what the master shows.

    Live (short2 -> movinoug, 2026-12-10): the creator's stacks sat on every bar start of RockWitU, each one a shaking
    copy of whatever word was on screen and another a few frames later; read as "the kick under a line's last word"
    they landed off the beat in movinoug (no kick under most words). Returns {rule..., stack, edgeStack, masterTimes,
    masterEditStart} or None (then the per-word reading applies)."""
    if not emph_layers:
        return None
    bl = impacts._bar_len(impacts.bar_starts(music, (emph_layers[0]["start"], emph_layers[-1]["start"])))
    window = 0.5 * bl if bl > 0 else 1.0
    clusters: list[list[dict]] = []
    for ly in sorted(emph_layers, key=lambda l: (l["start"], l["track"])):
        # one stack: layers within a quarter bar of its first one (short2: two copies 0.27 s apart, 3.5 s per bar)
        if clusters and ly["start"] - clusters[-1][0]["start"] < 0.5 * window:
            clusters[-1].append(ly)
        else:
            clusters.append([ly])
    # Stacks within half a bar of the edit's start or end belong to how the edit opens and closes (short2: a glitch
    # MOGRT and a word copy in the last 0.4 s), not to the bar rule.
    edge = [c for c in clusters if c[0]["start"] < edit_start + window]
    tail = [c for c in clusters if c[0]["start"] > edit_end - window and c not in edge]
    inner = [c for c in clusters if c not in edge and c not in tail]
    rule = impacts.learn([c[0]["start"] for c in inner], music)
    if not rule:
        return None

    def shape(c, base):
        return [{"id": ly["id"], "track": ly["track"], "offset": round(ly["start"] - base, 4),
                 "dur": round(ly["end"] - ly["start"], 4), "text": ly.get("text")} for ly in c]
    return {**rule, "stack": shape(max(inner, key=len), max(inner, key=len)[0]["start"]),
            "edgeStack": shape(max(edge, key=len), edit_start) if edge else None,
            "endStack": [x for c in tail for x in shape(c, edit_end)] or None,
            "masterTimes": [round(c[0]["start"], 4) for c in inner], "masterEditStart": round(edit_start, 4)}


def _grid_events(grid: dict, words: list[dict], music: dict | None, edit_start: float, edit_end: float,
                 times: list[float] | None = None) -> list[dict]:
    """Emphasis copies on this song's bar starts (or where the creator tapped: times): each copy shows the word on
    screen at its own time."""
    def on_screen(t):
        return next((w for w in words if w["start"] - FRAME <= t < w["end"] - FRAME), None)

    def stack_at(base, stack, anchored):
        out = []
        for e in stack:
            s0 = base + e["offset"]
            w = on_screen(s0)
            if w is None or s0 >= edit_end - FRAME:
                continue
            out.append({"kind": "emphasis", "text": w["text"], "start": round(s0, 4),
                        "end": round(min(edit_end, s0 + e["dur"]), 4), "template": e["id"], "track": e["track"],
                        "sung": w.get("sung"), "anchoredTo": anchored})
        return out
    events = []
    span = lambda st: max((e["offset"] + e["dur"] for e in st), default=0.0)
    if grid.get("edgeStack"):
        events += stack_at(edit_start, grid["edgeStack"], "edit start")
    for e in grid.get("endStack") or []:
        # the closing layers keep their place from the end of the edit and what they showed
        s0 = edit_end + e["offset"]
        if s0 > edit_start:
            events.append({"kind": "fixed", "text": e.get("text"), "start": round(s0, 4),
                           "end": round(min(edit_end, s0 + e["dur"]), 4), "template": e["id"], "track": e["track"]})
    shift = edit_start - grid.get("masterEditStart", 0.0)
    lo = edit_start + (span(grid["edgeStack"]) if grid.get("edgeStack") else FRAME)
    hi = edit_end - max(min((e["dur"] for e in grid["stack"]), default=FRAME),
                        -min((e["offset"] for e in grid.get("endStack") or []), default=0.0))
    at = ([t for t in times if lo - 1e-6 <= t < hi] if times is not None
          else impacts.place(grid, music, [m + shift for m in grid.get("masterTimes") or []], lo, hi))
    for t in at:
        events += stack_at(t, grid["stack"], "bar start")
    return events


def _line_keys(idx: int, n: int) -> list[tuple]:
    """Where a word sits among the words shown for its line: counted from the end and from the start."""
    return [("end", n - 1 - idx), ("start", idx)]


def _learn_transitions(main: list[dict], sung: list[dict], transitions: list[dict]) -> dict:
    """Which cuts between words get a transition, by the incoming word's place in its line (short2: Spherical Blur
    into a line's last word, Mobius Zoom after the first word and into the second to last). A place counts when the
    creator used it in at least half the lines that have it (and at least twice)."""
    lines: dict[int, list[dict]] = {}
    for ly in main:
        if ly["_m"] is not None:
            lines.setdefault(sung[ly["_m"]]["line"], []).append(ly)
    pos = {}
    for ws in lines.values():
        ws.sort(key=lambda l: l["start"])
        for i, ly in enumerate(ws):
            pos[ly["id"]] = (i, len(ws))
    keyed = []   # (transition, its keys)
    for t in transitions:
        inc = min(main, key=lambda l: abs(l["start"] - t["at"]), default=None)
        if inc is None or abs(inc["start"] - t["at"]) > 2 * FRAME or inc["id"] not in pos:
            continue
        keyed.append((t, set(_line_keys(*pos[inc["id"]]))))
    # Greedy: the place that explains the most transitions first, then what is left (short2's lines all had 5 words,
    # so "into the last word" also read as "fifth word"; that mirror explains nothing more and is dropped).
    rules = {}
    left = list(keyed)
    while left:
        counts = Counter(k for _, ks in left for k in ks)
        # ties: the place nearer an edge of the line (the 2nd word rather than the 4th from the end), then the end
        k, c = max(counts.items(), key=lambda kv: (kv[1], -kv[0][1], kv[0][0] == "end"))
        eligible = sum(1 for ws in lines.values() if len(ws) >= 2 and k[1] < len(ws) and (len(ws) - 1 - k[1] if k[0] == "end" else k[1]) >= 1)
        if c < 2 or c < 0.5 * max(1, eligible):
            break
        ts = [t for t, ks in left if k in ks]
        look = Counter((t.get("name"), t.get("matchName"), round(t.get("durationSec") or 0, 3), t.get("alignment"),
                        bool(t.get("singleSided"))) for t in ts).most_common(1)[0][0]
        rules[f"{k[0]}{k[1]}"] = {"name": look[0], "matchName": look[1], "durationSec": look[2], "alignment": look[3],
                                  "singleSided": look[4], "count": c, "lines": eligible, "rank": len(rules)}
        left = [(t, ks) for t, ks in left if k not in ks]
    return rules


def _fixed(layers: list[dict], used: set, edit_start: float) -> list[dict]:
    """Layers that follow no sung word: they keep their place from the start of the edit."""
    return [{"id": ly["id"], "track": ly["track"], "fromEditStart": round(ly["start"] - edit_start, 4),
             "dur": round(ly["end"] - ly["start"], 4), "text": ly.get("text")} for ly in layers if ly["id"] not in used]


def plan(rules: dict, sung: list[dict], music: dict | None, edit_start: float, edit_end: float,
         picked: list[dict] | None = None, emphasis_times: list[float] | None = None) -> dict:
    """The new song's words: {events: [{text, start, end, template, track, kind}], questions}. Song seconds.
    picked: the words the creator chose on the phone (placements.py): exactly those are shown, with their text.
    emphasis_times: where the creator tapped for the impact (the emphasis stacks), instead of the bar rule."""
    events, questions, skipped, transitions_out = [], [], [], []
    if picked is not None:
        from .placements import picked_sung
        sung = [w for w in picked_sung(picked, sung) if edit_start - 1e-6 <= w["start"] < edit_end]
    if rules.get("rule") != "sung_words":
        questions.append({"topic": "words", "text": "How do you pick the words you put on screen?", "why": rules.get("why")})
    else:
        tpl = rules["templates"]
        caps = (lambda s: s.upper()) if rules.get("allCaps") else (lambda s: s)
        # A word sung sooner after another shown word than the creator's shortest word is not shown (short2: no word
        # stays under 7 frames).
        md = rules.get("minDurSec") or 0.0
        # Which words win when they are sung too close together: the last word of a line first, then the longer
        # word (short2: the creator dropped "that I", "if you're catch a" and kept MAKE, HATE, BREAK).
        order = sorted(range(len(sung)), key=lambda i: (not sung[i]["last"], -len(canon(sung[i]["text"])), i))
        keep = []
        for i in order:
            # the creator's own picks are all shown, however close together
            if picked is not None or all(abs(sung[i]["start"] - sung[j]["start"]) >= md - 1e-6 for j in keep):
                keep.append(i)
        keep.sort()
        shown = [sung[i] for i in keep]
        used_n: dict = {}
        for k, w in enumerate(shown):
            i = keep[k]
            sung_next = shown[k + 1] if k + 1 < len(shown) else None
            start = max(edit_start, w["start"] + rules["offsetSec"])
            nxt = sung_next["start"] + rules["offsetSec"] if sung_next else edit_end
            if w["last"] or sung_next is None:
                end = min(nxt, w["start"] + rules["lineHoldSec"]) if rules.get("lineHoldSec") else nxt
                end = min(end, edit_end)
            elif rules.get("contiguous", 0) >= 0.5:
                end = nxt
            else:
                end = w["end"] + rules["offsetSec"]
            if end - start < FRAME:
                continue
            text = caps(re.sub(r"[^\w']+$", "", w["text"]))
            by_role = rules.get("templatesByRole") or {}
            pool = by_role.get(_role(w)) or (by_role.get("inside") if _role(w) == "line_first" else None) or tpl
            # Of the creator's layers for this place in the line, the one whose word is closest in length (live,
            # short2 -> movinoug: HOMELESS copied from the one-letter "U" layer had to shrink to a third of its height
            # to fit the frame; the creator's own long words sit in layers already sized for them). Ties: least used.
            ttext = rules.get("templateText") or {}
            n_new = len(re.sub(r"[^\w]", "", text))
            def fit(t):
                o = ttext.get(t)
                return abs(len(re.sub(r"[^\w]", "", o)) - n_new) if o else 99
            pick = min(pool, key=lambda t: (fit(t), used_n.get(t, 0), pool.index(t)))
            used_n[pick] = used_n.get(pick, 0) + 1
            events.append({"kind": "word", "text": text, "start": round(start, 4), "end": round(end, 4),
                           "template": pick, "track": rules["mainTrack"], "sung": i})
            stack = None if rules.get("emphasisGrid") else (rules.get("emphasis") or {}).get(_role(w))
            if stack:
                st0 = stack[0]
                if st0["from"] == "hit":
                    base = _hit_in(music, start, end - min(e["dur"] for e in stack) + FRAME, st0["kind"])
                    if base is None:
                        skipped.append({"text": text, "why": f"no {st0['kind']} while the word is on screen"})
                        continue
                else:
                    base = start
                for e in stack:
                    s0 = base + e["offset"]
                    if s0 >= min(end, edit_end):
                        continue
                    events.append({"kind": "emphasis", "text": text, "start": round(s0, 4),
                                   "end": round(min(edit_end, s0 + e["dur"]), 4), "template": e["id"], "track": e["track"],
                                   "sung": i, "anchoredTo": st0["kind"] or "word"})
    if rules.get("rule") == "sung_words" and rules.get("emphasisGrid"):
        events += _grid_events(rules["emphasisGrid"], [e for e in events if e["kind"] == "word"], music, edit_start, edit_end,
                               times=emphasis_times)
    # transitions between the new words, by the same places in each line
    tr_rules = rules.get("transitions") or {}
    if tr_rules:
        order = sorted(tr_rules, key=lambda k: tr_rules[k].get("rank", 0))
        words_ev = [e for e in events if e["kind"] == "word"]
        by_line: dict[int, list[dict]] = {}
        for e in words_ev:
            by_line.setdefault(sung[e["sung"]]["line"], []).append(e)
        for ws in by_line.values():
            ws.sort(key=lambda e: e["start"])
            for i, e in enumerate(ws):
                if i == 0:
                    continue
                keys = {f"{a}{b}" for a, b in _line_keys(i, len(ws))}
                k = next((k for k in order if k in keys), None)
                if k:
                    r = tr_rules[k]
                    transitions_out.append({"at": e["start"], "track": rules["mainTrack"], "place": k,
                                            **{x: r[x] for x in ("name", "matchName", "durationSec", "alignment", "singleSided")}})
    for f in rules.get("fixed") or []:
        s0 = edit_start + f["fromEditStart"]
        if s0 < edit_end:
            events.append({"kind": "fixed", "text": f.get("text"), "start": round(s0, 4),
                           "end": round(min(edit_end, s0 + f["dur"]), 4), "template": f["id"], "track": f["track"]})
    events.sort(key=lambda e: (e["start"], e["track"]))
    return {"events": events, "questions": questions, "skipped": skipped, "transitions": transitions_out,
            "summary": {"words": sum(1 for e in events if e["kind"] == "word"),
                        "emphasis": sum(1 for e in events if e["kind"] == "emphasis"),
                        "fixed": sum(1 for e in events if e["kind"] == "fixed")}}
