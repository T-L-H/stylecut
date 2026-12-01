"""Clap calibration of the real playback delay (spec 5.4; risks R2/R3).

The performer listens to a steady click (default every 1.0 s) through the AirPods and claps on each
click. The phone records the claps with its built-in mic and stores the usual clocks. Because the
click times are known, each clap reveals the total delay between "sample scheduled" and "heard":

    song time of clap (from clocks, no latency) = click time + total latency

Total latency − the route's reported outputLatency = calibrationLatencySec, stored per output route
and applied by sync_take to takes recorded on the same route. A click period of 1 s keeps the
estimate unambiguous up to ±0.5 s. Human clapping is typically 10–50 ms early; a configurable
anticipation bias is added back (default 0, reported as a caveat).
"""
from __future__ import annotations

import librosa
import numpy as np

from .sync import metadata_offset

SR = 22050


def detect_claps(mic: np.ndarray, sr: int = SR, min_gap: float = 0.25) -> np.ndarray:
    """Clap onset times (s): strong broadband transients, at most one per min_gap.

    Peaks of the high-frequency onset envelope above 30 % of the loudest one, then each refined
    to the sample where the waveform energy rises (the clap's attack), not the envelope peak.
    """
    from scipy.signal import find_peaks
    hop = 64
    env = librosa.onset.onset_strength(y=mic, sr=sr, hop_length=hop, fmin=1000)
    if env.max() <= 0:
        return np.array([])
    peaks, _ = find_peaks(env, height=0.3 * env.max(), distance=max(1, int(min_gap * sr / hop)))
    out = []
    win = int(0.03 * sr)
    for p in peaks:
        c = int(p * hop)
        lo, hi = max(0, c - win), min(len(mic), c + win)
        seg = np.abs(mic[lo:hi])
        if seg.size == 0:
            continue
        # attack = first sample above 30 % of the local peak
        thr = 0.3 * seg.max()
        out.append((lo + int(np.argmax(seg >= thr))) / sr)
    return np.array(out)


def calibrate(mic: np.ndarray, sync: dict, *, click_period: float = 1.0, click_offset: float = 0.0,
              anticipation_bias: float = 0.0, sr: int = SR) -> dict:
    """Return {totalLatencySec, calibrationLatencySec, claps, spreadSec, confidence, caveats}."""
    sync0 = {**sync, "audioRoute": {**(sync.get("audioRoute") or {}), "outputLatencySec": 0.0}, "calibrationLatencySec": 0.0}
    base = metadata_offset(sync0)  # song position at video t=0 assuming zero latency
    if base is None:
        raise ValueError("Calibration take is missing playback/recording host times.")
    claps = detect_claps(mic, sr)
    if len(claps) < 6:
        return {"totalLatencySec": None, "calibrationLatencySec": None, "claps": len(claps), "confidence": "manual_review",
                "caveats": ["Fewer than 6 claps detected; clap louder on every click for 15–20 s."]}
    song_t = claps + base
    k = np.round((song_t - click_offset) / click_period)
    resid = song_t - (click_offset + k * click_period)        # in (-period/2, period/2]
    med = float(np.median(resid))
    mad = float(np.median(np.abs(resid - med)))
    inliers = np.abs(resid - med) <= max(0.03, 3 * mad)
    total = float(np.mean(resid[inliers])) + anticipation_bias
    spread = float(np.std(resid[inliers]))
    reported = float((sync.get("audioRoute") or {}).get("outputLatencySec") or 0.0)
    conf = "high" if inliers.sum() >= 10 and spread < 0.015 else "medium" if inliers.sum() >= 6 and spread < 0.035 else "low"
    caveats = ["Humans clap slightly ahead of the beat; the estimate may be 10–50 ms early unless anticipation bias is set."]
    if total < 0:
        caveats.append("Measured delay is negative: claps were early or the clocks are inconsistent; repeat calibration.")
    return {"totalLatencySec": round(total, 4), "reportedOutputLatencySec": round(reported, 4),
            "calibrationLatencySec": round(total - reported, 4), "claps": int(len(claps)), "inliers": int(inliers.sum()),
            "spreadSec": round(spread, 4), "confidence": conf, "caveats": caveats}
