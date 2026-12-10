"""Impacts: the creator's hits that come back every few bars (a swoosh, a shaking copy of the word) and where they go in
another song.

Live finding (2026-12-10, short2 -> movinoug): the creator's impacts sat on every bar start of RockWitU (1.84, 5.40,
8.95 s into the edit), not on every kick: the loudest kicks (6.95, 10.51) had none. Copying their times, or looking
for a kick under a word, left the new song's impacts off the beat. Here the rule is read from the master — "on the bar
start, every N bars, this far from it" — and the new song gets an impact on each of its own bar starts at the same
spacing. How many impacts there are follows the new song (the editor's rule: build each song from scratch).

The spacing is kept in time, not in bar count, when the two songs were measured at different tempo octaves (RockWitU
reads 67.6 BPM, movinoug 155): N is a power-of-two number of the new song's bars, the one closest to the master's
spacing in seconds.
"""
from __future__ import annotations

import math

TOL = 0.075            # on the bar start within ~2 frames
MIN_IMPACTS = 2


def bar_starts(music: dict | None, around: tuple[float, float] | None = None) -> list[float]:
    """Every bar start of the song: the beats at the downbeat phase that matches most measured downbeats (a regular
    grid even where the downbeat detector skipped a bar). around: (t0, t1) — the phase is read from the downbeats
    near this stretch (live, movinoug: the beat tracker drops a beat at 31 s, so the phase of the whole song is not
    the phase of the edit)."""
    beats = list((music or {}).get("beatTimes") or [])
    bpb = int((music or {}).get("beatsPerBar") or 4)
    downs = list((music or {}).get("downbeatTimes") or [])
    if around and downs and len(beats) >= 2:
        pad = 4 * bpb * (beats[-1] - beats[0]) / (len(beats) - 1)
        near = [d for d in downs if around[0] - pad <= d <= around[1] + pad]
        downs = near or downs
    if len(beats) < bpb or not downs:
        return []

    def score(p):
        return sum(1 for i in range(p, len(beats), bpb) if any(abs(beats[i] - d) < 1e-2 for d in downs))
    phase = max(range(bpb), key=score)
    return beats[phase::bpb]


def _bar_len(bars: list[float]) -> float:
    d = sorted(b - a for a, b in zip(bars, bars[1:]))
    return d[len(d) // 2] if d else 0.0


def learn(times: list[float], music: dict | None) -> dict | None:
    """times: song seconds of the master's impacts (edges of the edit left out). Returns the bar rule
    {everyBars, periodSec, offsetSec, evidence} when every impact sits on a bar start, else None."""
    ts = sorted(times)
    bars = bar_starts(music, (ts[0], ts[-1]) if ts else None)
    if len(ts) < MIN_IMPACTS or len(bars) < 2:
        return None
    idx, offs = [], []
    for t in ts:
        j = min(range(len(bars)), key=lambda k: abs(bars[k] - t))
        if abs(bars[j] - t) > TOL:
            return None
        idx.append(j)
        offs.append(t - bars[j])
    steps = sorted(b - a for a, b in zip(idx, idx[1:]))
    every = steps[len(steps) // 2]
    if every <= 0:
        return None
    # each step is a whole number of the spacing (a skipped impact is fine, an impact between two is not)
    if any(s % every for s in steps):
        return None
    offs.sort()
    bl = _bar_len(bars)
    return {"grid": "bar", "everyBars": every, "periodSec": round(every * bl, 4), "offsetSec": round(offs[len(offs) // 2], 4),
            "evidence": f"{len(ts)} impacts, each on a bar start (every {every} bar{'s' if every > 1 else ''})"}


def place(rule: dict, music: dict | None, mapped: list[float], t0: float, t1: float, keep_clear: float = 0.0) -> list[float]:
    """Song seconds of this song's impacts between t0 and t1 under the master's bar rule. mapped: where the song
    mapping put the master's impacts (picks which bars, when the spacing is more than one bar). keep_clear: no impact
    this close to t0 or t1 (the edit's own start and end have their own layers)."""
    bars = bar_starts(music, (t0, t1))
    if not rule or len(bars) < 2:
        return []
    bl = _bar_len(bars)
    k = 1
    if bl > 0 and rule.get("periodSec"):
        # power-of-two number of bars closest (in ratio) to the master's spacing in seconds
        k = 2 ** max(0, round(math.log2(rule["periodSec"] / bl)))
    off = float(rule.get("offsetSec") or 0.0)
    lo, hi = t0 + keep_clear, t1 - keep_clear

    def series(q):
        return [b + off for b in bars[q::k] if lo - 1e-6 <= b + off < hi]
    best, best_cost = [], None
    for q in range(k):
        s = series(q)
        if not s:
            continue
        cost = sum(min(abs(x - m) for x in s) for m in mapped) if mapped else 0.0
        if best_cost is None or cost < best_cost - 1e-9:
            best, best_cost = s, cost
    return [round(x, 4) for x in best]
