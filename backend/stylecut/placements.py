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


def save_words(prod_dir: Path | str, song_id: str, words: list[dict]) -> dict:
    """words: [{start, text, on}] — the song's words as the creator left them; the ticked ones are shown."""
    picked = [{"start": round(float(w["start"]), 4), "text": str(w.get("text") or "").strip()}
              for w in words if w.get("on") and str(w.get("text") or "").strip()]
    picked.sort(key=lambda w: w["start"])
    doc = load(prod_dir, song_id)
    doc["words"] = {"picked": picked, "answeredAt": now_iso()}
    atomic_write_json(path(prod_dir, song_id), doc)
    return doc["words"]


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
