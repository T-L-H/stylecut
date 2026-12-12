"""Where the creator wants things in a new song, answered on the phone.

The editor (2026-12-11, after short2 took 22 runs): "say the AI sees an impact (like the screen shake in this edit) it
would be great to have the user be able to select what point in the song they would want that effect on the phone ...
Same thing for the lyrics ... I personally would have only had certain lyrics highlighted and not so many ... where
they can fix the lyrics, and select where (the beat detection would need to make sure it's lined up as well since the
user might be a bit off with where they click)."

So for each new song StyleCut proposes (the master's rules applied to this song) and asks:
- an impact (the shaking word copies, a swoosh on the bar starts): "tap where you want it" on the song's timeline;
  each tap is snapped to this song's nearest beat (taps are a little off), keeping the master's small offset from
  the beat;
- the words: every word sung in the part the edit uses, the proposed ones ticked; the creator ticks the ones they
  want on screen and fixes any that were heard wrong.

Answers live in <production>/Metadata/Placements/<songId>.json and replace the proposal on the next Make. They only
choose WHERE the creator's own effects and word layers go; nothing new is added (the artist-first rule).
"""
from __future__ import annotations

import re
from pathlib import Path

from .util import atomic_write_json, now_iso, read_json

SAME_TAP = 0.05        # two taps closer than this are one


def path(prod_dir: Path | str, song_id: str) -> Path:
    return Path(prod_dir) / "Metadata" / "Placements" / f"{song_id}.json"


def load(prod_dir: Path | str, song_id: str) -> dict:
    p = path(prod_dir, song_id)
    try:
        return read_json(p) if p.exists() else {}
    except Exception:  # noqa: BLE001
        return {}


def snap(t: float, music: dict | None, offset: float = 0.0) -> tuple[float, str]:
    """A tap (song seconds) on this song's nearest beat, plus the master's offset from the beat. Returns
    (time, how): how is "beat" when it moved onto a beat, "as tapped" when the song has no beats to snap to."""
    beats = list((music or {}).get("beatTimes") or [])
    if not beats:
        return round(t, 4), "as tapped"
    b = min(beats, key=lambda x: abs(x - (t - offset)))
    gaps = sorted(y - x for x, y in zip(beats, beats[1:]))
    half = 0.5 * gaps[len(gaps) // 2] if gaps else 0.25
    if abs(b + offset - t) > max(half, 0.25):   # far from any beat (a gap in the beat track): keep the tap
        return round(t, 4), "as tapped"
    return round(b + offset, 4), "beat"


def save_impact(prod_dir: Path | str, song_id: str, key: str, taps: list[float], music: dict | None,
                offset: float = 0.0, label: str | None = None) -> dict:
    """Store where the creator tapped for one impact (key: "emphasis" or "sound:<id>"), each tap on the beat."""
    snapped = sorted(snap(float(t), music, offset)[0] for t in taps)
    times: list[float] = []
    for t in snapped:
        if not times or t - times[-1] > SAME_TAP:
            times.append(t)
    doc = load(prod_dir, song_id)
    doc.setdefault("impacts", {})[key] = {"times": times, "taps": [round(float(t), 4) for t in taps],
                                          "label": label, "answeredAt": now_iso()}
    atomic_write_json(path(prod_dir, song_id), doc)
    return doc["impacts"][key]


def _canon(t: str) -> str:
    return re.sub(r"[^\w']+", "", str(t or "")).lower()


def fix_lyrics(prod_dir: Path | str, song_id: str, words: list[dict], tol: float = 0.05) -> dict:
    """The creator's corrections go into the song's lyrics (Metadata/Lyrics/<songId>.json), so every later edit and
    question uses the right words: a word they retyped gets their text, a word they added (not one StyleCut heard)
    joins the line it is sung in. Returns {fixed, added}."""
    lp = Path(prod_dir) / "Metadata" / "Lyrics" / f"{song_id}.json"
    if not lp.exists():
        return {"fixed": 0, "added": 0}
    doc = read_json(lp)
    lines = doc.get("lines") or []
    fixed = added = 0
    touched = set()
    for w in words:
        text = str(w.get("text") or "").strip()
        if not text:
            continue
        t = float(w["start"])
        hit = None
        for li, line in enumerate(lines):
            for k, x in enumerate(line.get("words") or []):
                if abs(x["start"] - t) <= tol:
                    hit = (li, k)
                    break
            if hit:
                break
        if hit:
            x = lines[hit[0]]["words"][hit[1]]
            if _canon(x["text"]) != _canon(text):
                x["heard"] = x.get("heard") or x["text"]
                x["text"] = text.lower() if text.isupper() and not x["text"].isupper() else text
                x["source"] = "user"
                touched.add(hit[0])
                fixed += 1
        elif w.get("added"):
            # the line it is sung in: the one whose span holds it, else the nearest
            def dist(line):
                ws = line.get("words") or []
                if not ws:
                    return 1e9
                a, b = ws[0]["start"], ws[-1].get("end", ws[-1]["start"] + 0.3)
                return 0.0 if a - 0.3 <= t <= b + 0.3 else min(abs(t - a), abs(t - b))
            if not lines:
                continue
            li = min(range(len(lines)), key=lambda i: dist(lines[i]))
            ws = lines[li].setdefault("words", [])
            ws.append({"text": text.lower() if text.isupper() else text, "start": round(t, 4), "end": round(t + 0.3, 4),
                       "source": "user"})
            ws.sort(key=lambda x: x["start"])
            touched.add(li)
            added += 1
    for li in touched:
        lines[li]["text"] = " ".join(x["text"] for x in lines[li]["words"])
        lines[li]["source"] = "user"
    if touched:
        atomic_write_json(lp, doc)
    return {"fixed": fixed, "added": added}


def save_words(prod_dir: Path | str, song_id: str, words: list[dict]) -> dict:
    """words: [{start, text, on, added?}] — the song's words as the creator left them; the ticked ones are shown.
    Retyped and added words also fix the song's lyrics (fix_lyrics)."""
    lyr = fix_lyrics(prod_dir, song_id, words)
    picked = [{"start": round(float(w["start"]), 4), "text": str(w.get("text") or "").strip()}
              for w in words if w.get("on") and str(w.get("text") or "").strip()]
    picked.sort(key=lambda w: w["start"])
    doc = load(prod_dir, song_id)
    doc["words"] = {"picked": picked, "answeredAt": now_iso()}
    atomic_write_json(path(prod_dir, song_id), doc)
    return {**doc["words"], "lyrics": lyr}


def picked_words(doc: dict | None) -> list[dict] | None:
    w = (doc or {}).get("words")
    return list(w["picked"]) if w and w.get("picked") is not None else None


def impact_times(doc: dict | None, key: str) -> list[float] | None:
    x = ((doc or {}).get("impacts") or {}).get(key)
    return list(x["times"]) if x and x.get("times") is not None else None


def picked_sung(picked: list[dict], sung: list[dict], tol: float = 0.15) -> list[dict]:
    """The creator's words as sung words (wordplan.sung_words shape): each one takes the timing and place in the line
    of the sung word it was picked from, with the creator's text."""
    out = []
    for p in picked:
        hit = min(sung, key=lambda w: abs(w["start"] - p["start"]), default=None)
        if hit is not None and abs(hit["start"] - p["start"]) <= tol:
            out.append({**hit, "text": p["text"]})
        else:   # not a word StyleCut heard: a word of its own, a line of its own
            out.append({"text": p["text"], "start": p["start"], "end": p["start"] + 0.3, "line": -1 - len(out),
                        "pos": 0, "n": 1, "last": True, "first": True})
    out.sort(key=lambda w: w["start"])
    return out


# --- Clip reuse: footage the master uses that is not from the shoot (a Snapchat clip, b-roll, a logo sting) ---------
# The creator says per song: use the same clip again, use this song's own footage instead (in sync with the song), or
# leave it out. Stored in Metadata/ClipReuse/<songId>.json as {slotId: {choice, takeId?}} and turned into footage
# mapping overrides (mapping.py); a slot with no answer keeps the reuse StyleCut does today.
STILL = {".png", ".jpg", ".jpeg", ".psd", ".ai", ".tif", ".tiff", ".gif", ".bmp", ".heic", ".svg"}


def reuse_path(prod_dir: Path | str, song_id: str) -> Path:
    return Path(prod_dir) / "Metadata" / "ClipReuse" / f"{song_id}.json"


def reuse_load(prod_dir: Path | str, song_id: str) -> dict:
    p = reuse_path(prod_dir, song_id)
    return read_json(p) if p.exists() else {}


def reuse_save(prod_dir: Path | str, song_id: str, slot_id: str, choice: str, take_id: str | None = None,
               name: str | None = None) -> dict:
    if choice not in ("same", "take", "exclude"):
        raise ValueError(f"unknown clip choice {choice!r}")
    if choice == "take" and not take_id:
        raise ValueError("choosing this song's footage needs a take")
    doc = reuse_load(prod_dir, song_id)
    doc[slot_id] = {"choice": choice, **({"takeId": take_id} if take_id else {}), **({"name": name} if name else {})}
    atomic_write_json(reuse_path(prod_dir, song_id), doc)
    return doc[slot_id]


def reuse_overrides(doc: dict) -> dict:
    """Mapping overrides from the creator's answers: leave out → excluded; this song's footage → that take, played in
    sync with the song (not from the old clip's in-point); the same clip → no override (reused as now)."""
    out = {}
    for sid, a in (doc or {}).items():
        if a.get("choice") == "exclude":
            out[sid] = {"exclude": True}
        elif a.get("choice") == "take" and a.get("takeId"):
            out[sid] = {"takeId": a["takeId"], "songLocked": True}
    return out


def reuse_slots(blueprint: dict) -> list[dict]:
    """The master's video clips that are not from the shoot and not stills: the ones worth asking about."""
    out = []
    for s in blueprint.get("slots") or []:
        if s.get("trackKind") != "video" or s.get("role") not in ("unmapped", "reused") or s.get("disabled"):
            continue
        mp = s.get("mediaPath")
        if mp and Path(mp).suffix.lower() in STILL:
            continue
        out.append(s)
    return out
