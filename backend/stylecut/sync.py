"""Performance synchronisation: where does the song sit inside a take?

Convention: offsetSec = song position (seconds) at video time 0.
  song_time = video_time + offsetSec

Two independent estimates are combined, never silently:
  1. metadata_offset(): from the iPhone's host-clock timestamps and the audio
     route's reported output latency (+ optional calibration).
  2. estimate_offset(): correlation of onset envelopes between the original
     digital song and the take's microphone audio. With AirPods the mic usually
     hears the performer, not the music, so this may be weak; confidence says so.

decide() picks what to apply and flags anything that needs human review.
"""
from __future__ import annotations

import librosa
import numpy as np
from scipy import signal

SR = 22050
HOP = 256  # ~11.6 ms resolution before sub-frame interpolation


def _envelope(y: np.ndarray, sr: int = SR) -> np.ndarray:
    env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=HOP, aggregate=np.median)
    env = np.log1p(env * 10)
    env = env - scipy_median(env)
    std = env.std()
    return env / std if std > 0 else env


def scipy_median(x: np.ndarray) -> float:
    return float(np.median(x)) if len(x) else 0.0


def _xcorr(song_env: np.ndarray, mic_env: np.ndarray):
    c = signal.correlate(song_env, mic_env, mode="full", method="fft")
    lags = signal.correlation_lags(len(song_env), len(mic_env), mode="full")
    # normalise by overlap length so partial overlaps are not favoured/penalised
    overlap = np.array([max(1, min(len(song_env), len(mic_env) + l) - max(0, l)) for l in lags], dtype=float)
    return c / overlap, lags


def _peak(c: np.ndarray, lags: np.ndarray, mask: np.ndarray | None = None):
    cc = np.where(mask, c, -np.inf) if mask is not None else c
    i = int(np.argmax(cc))
    # parabolic sub-frame interpolation
    frac = 0.0
    if 0 < i < len(c) - 1 and np.isfinite(cc[i - 1]) and np.isfinite(cc[i + 1]):
        a, b, d = c[i - 1], c[i], c[i + 1]
        den = a - 2 * b + d
        if den != 0:
            frac = 0.5 * (a - d) / den
    valid = cc[np.isfinite(cc)]
    excl = np.ones_like(cc, dtype=bool)
    excl[max(0, i - 4): i + 5] = False
    rest = cc[excl & np.isfinite(cc)]
    second = float(rest.max()) if rest.size else 0.0
    z = (float(cc[i]) - float(valid.mean())) / (float(valid.std()) + 1e-9)
    ratio = float(cc[i]) / second if second > 0 else float("inf")
    return (lags[i] + frac) * HOP / SR, z, ratio


def _grade(z: float, ratio: float) -> str:
    if z > 12 and ratio > 1.5:
        return "high"
    if z > 7 and ratio > 1.2:
        return "medium"
    if z > 4:
        return "low"
    return "manual_review"


def estimate_offset(song: np.ndarray, mic: np.ndarray, sr: int = SR, *, prior_offset: float | None = None,
                    search_radius: float | None = None, window_sec: float = 30.0, window_hop_sec: float = 15.0) -> dict:
    """Correlate envelopes. Returns a SyncEstimate dict (see schema)."""
    if sr != SR:
        song = librosa.resample(song, orig_sr=sr, target_sr=SR)
        mic = librosa.resample(mic, orig_sr=sr, target_sr=SR)
    se, me = _envelope(song), _envelope(mic)
    c, lags = _xcorr(se, me)
    lag_sec = lags * HOP / SR
    mask = None
    if prior_offset is not None and search_radius is not None:
        mask = np.abs(lag_sec - prior_offset) <= search_radius
        if not mask.any():
            mask = None
    offset, z, ratio = _peak(c, lags, mask)
    conf = _grade(z, ratio)
    warnings = []
    if conf in ("low", "manual_review"):
        warnings.append("Weak correlation: the microphone may not have picked up the music (AirPods). "
                        "Use metadata or manual sync.")

    # windowed analysis for drift / discontinuities
    windows = []
    wlen, whop = int(window_sec * SR / HOP), int(window_hop_sec * SR / HOP)
    if len(me) > wlen * 1.5:
        for start in range(0, len(me) - wlen + 1, whop):
            seg = me[start:start + wlen]
            cw, lw = _xcorr(se, seg)
            lws = lw * HOP / SR - start * HOP / SR  # convert to offset relative to video time 0
            wmask = np.abs(lws - offset) <= 0.5
            if not wmask.any():
                continue
            o, wz, wr = _peak(cw, lw, wmask)
            windows.append({"videoTimeSec": round((start + wlen / 2) * HOP / SR, 3),
                            "offsetSec": round(o - start * HOP / SR, 4),
                            "confidence": _grade(wz, wr), "z": round(wz, 2)})
    drift_ppm, discontinuities = None, []
    good = [w for w in windows if w["confidence"] in ("high", "medium")]
    if len(good) >= 3:
        t = np.array([w["videoTimeSec"] for w in good])
        o = np.array([w["offsetSec"] for w in good])
        slope, _ = np.polyfit(t, o, 1)
        drift_ppm = round(float(slope) * 1e6, 1)
        if abs(drift_ppm) > 200:
            warnings.append(f"Audio drift of {drift_ppm} ppm detected between song and recording.")
        for a, b in zip(good, good[1:]):
            if abs(b["offsetSec"] - a["offsetSec"]) > 0.08:
                discontinuities.append({"between": [a["videoTimeSec"], b["videoTimeSec"]],
                                        "jumpSec": round(b["offsetSec"] - a["offsetSec"], 4)})
        if discontinuities:
            warnings.append("Sudden offset change detected (interruption or missing segment).")
    return {
        "offsetSec": round(float(offset), 4),
        "confidence": conf,
        "score": round(float(z), 3),
        "peakRatio": round(float(ratio), 3) if np.isfinite(ratio) else 999.0,
        "method": "onset-envelope cross-correlation" + (" (metadata-constrained)" if mask is not None else ""),
        "driftPpm": drift_ppm,
        "windows": windows,
        "discontinuities": discontinuities,
        "warnings": warnings,
    }


def metadata_offset(sync: dict) -> float | None:
    """Song position at video time 0 from device clocks.

    audible_start = playbackScheduledHostTime + outputLatency + calibrationLatency
    offset = playbackStartSongPosition + (recordingStartHostTime - audible_start)
    """
    sched = sync.get("playbackScheduledHostTime")
    rec = sync.get("recordingStartHostTime")
    if sched is None or rec is None:
        return None
    route = sync.get("audioRoute") or {}
    latency = float(route.get("outputLatencySec") or 0.0) + float(sync.get("calibrationLatencySec") or 0.0)
    return float(sync.get("playbackStartSongPositionSec") or 0.0) + (rec - (sched + latency))


def decide(sync: dict, estimate: dict | None, *, agree_tolerance: float = 0.06) -> dict:
    """Choose the applied offset. Manual always wins; disagreement is flagged, not hidden."""
    meta = metadata_offset(sync)
    route = sync.get("audioRoute") or {}
    bluetooth_uncalibrated = bool(route.get("isBluetooth")) and sync.get("calibrationLatencySec") is None
    interrupted = any(i.get("kind") in ("interruption_began", "route_change", "media_services_reset")
                      for i in sync.get("interruptions") or [])
    reasons = []
    if sync.get("manualOffsetSec") is not None:
        return {"appliedOffsetSec": float(sync["manualOffsetSec"]), "appliedSource": "manual",
                "confidence": "high", "needsReview": False, "metadataOffsetSec": meta, "reasons": ["manual override"]}
    if interrupted:
        reasons.append("recording had an interruption or route change")
    sig_ok = estimate is not None and estimate["confidence"] in ("high", "medium")
    if sig_ok and meta is not None:
        diff = abs(estimate["offsetSec"] - meta)
        if diff <= agree_tolerance:
            return {"appliedOffsetSec": estimate["offsetSec"], "appliedSource": "signal_analysis",
                    "confidence": "high" if not interrupted else "medium", "needsReview": interrupted,
                    "metadataOffsetSec": meta, "reasons": reasons + [f"signal and metadata agree within {diff * 1000:.0f} ms"]}
        reasons.append(f"signal and metadata disagree by {diff * 1000:.0f} ms")
        return {"appliedOffsetSec": None, "appliedSource": "none", "confidence": "manual_review", "needsReview": True,
                "metadataOffsetSec": meta, "signalOffsetSec": estimate["offsetSec"], "reasons": reasons}
    if sig_ok:
        return {"appliedOffsetSec": estimate["offsetSec"], "appliedSource": "signal_analysis",
                "confidence": estimate["confidence"] if not interrupted else "low",
                "needsReview": interrupted or estimate["confidence"] != "high",
                "metadataOffsetSec": None, "reasons": reasons + ["no device metadata"]}
    if meta is not None:
        if bluetooth_uncalibrated:
            reasons.append("Bluetooth output latency not calibrated; reported latency may be inaccurate")
        conf = "medium" if not bluetooth_uncalibrated and not interrupted else "low"
        return {"appliedOffsetSec": meta, "appliedSource": "metadata", "confidence": conf,
                "needsReview": conf == "low",
                "metadataOffsetSec": meta, "reasons": reasons + ["signal correlation weak or unavailable"]}
    return {"appliedOffsetSec": None, "appliedSource": "none", "confidence": "manual_review", "needsReview": True,
            "metadataOffsetSec": None, "reasons": reasons + ["no usable signal or metadata"]}
