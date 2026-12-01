"""Music-relative time conversions (beat index <-> seconds, section lookup)."""
from __future__ import annotations

import bisect

import numpy as np


def _beats(analysis: dict) -> np.ndarray:
    return np.asarray(analysis.get("beatTimes") or [], dtype=float)


def _period(analysis: dict) -> float:
    b = _beats(analysis)
    if len(b) >= 2:
        return float(np.median(np.diff(b)))
    bpm = analysis.get("tempoBpm") or 120.0
    return 60.0 / bpm


def time_to_beat(analysis: dict, t: float) -> float:
    """Fractional beat index (0 = first detected beat). Extrapolates with the median period."""
    b = _beats(analysis)
    if len(b) == 0:
        return t / _period(analysis)
    if t <= b[0]:
        return (t - b[0]) / _period(analysis)
    if t >= b[-1]:
        return (len(b) - 1) + (t - b[-1]) / _period(analysis)
    i = bisect.bisect_right(b, t) - 1
    return i + (t - b[i]) / (b[i + 1] - b[i])


def beat_to_time(analysis: dict, beat: float) -> float:
    b = _beats(analysis)
    if len(b) == 0:
        return beat * _period(analysis)
    if beat <= 0:
        return float(b[0] + beat * _period(analysis))
    if beat >= len(b) - 1:
        return float(b[-1] + (beat - (len(b) - 1)) * _period(analysis))
    i = int(np.floor(beat))
    return float(b[i] + (beat - i) * (b[i + 1] - b[i]))


def section_at(analysis: dict, t: float) -> tuple[int, dict] | tuple[None, None]:
    for i, s in enumerate(analysis.get("sections") or []):
        if s["startSec"] <= t < s["endSec"]:
            return i, s
    secs = analysis.get("sections") or []
    if secs and t >= secs[-1]["endSec"]:
        return len(secs) - 1, secs[-1]
    return None, None


def occurrence(analysis: dict, index: int, key: str = "label") -> int:
    secs = analysis.get("sections") or []
    val = secs[index].get(key)
    return sum(1 for s in secs[:index] if s.get(key) == val)


def find_occurrence(analysis: dict, value: str, n: int, key: str = "label") -> tuple[int, dict] | tuple[None, None]:
    k = -1
    for i, s in enumerate(analysis.get("sections") or []):
        if s.get(key) == value:
            k += 1
            if k == n:
                return i, s
    return None, None


def anchor(analysis: dict | None, song_t: float, seq_t: float) -> dict:
    """TimeAnchor for a timeline position whose song position is song_t."""
    a = {"absSec": round(seq_t, 6), "songSec": round(song_t, 6), "sectionIndex": None, "sectionCluster": None,
         "sectionLabel": None, "sectionOccurrence": None, "beatInSection": None, "globalBeat": None,
         "secondsFromEnd": None}
    if not analysis:
        return a
    a["globalBeat"] = round(time_to_beat(analysis, song_t), 5)
    a["secondsFromEnd"] = round(analysis["durationSec"] - song_t, 6)
    i, s = section_at(analysis, song_t)
    if s is not None:
        a["sectionIndex"] = i
        a["sectionCluster"] = s.get("cluster")
        a["sectionLabel"] = s.get("label")
        a["sectionOccurrence"] = occurrence(analysis, i) if s.get("label") else None
        a["beatInSection"] = round(a["globalBeat"] - time_to_beat(analysis, s["startSec"]), 5)
    return a


def snap(t: float, fps: float | None) -> float:
    if not fps:
        return t
    return round(t * fps) / fps
