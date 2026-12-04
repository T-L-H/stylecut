"""Performance synchronisation: where does the song sit inside a take?

Convention: offsetSec = song position (seconds) at video time 0.
  song_time = video_time + offsetSec

Two independent estimates are combined, never silently:
  1. metadata_offset(): from the iPhone's host-clock timestamps and the audio
     route's reported output latency (+ optional calibration).
  2. estimate_offset(): correlation of onset envelopes between the original
     digital song and the take's microphone audio. With AirPods the mic usually
     hears the performer, not the music, so this may be weak; confidence says so.

  New StyleCut Remote takes carry only camera and mic audio (that copy goes to Photos too) and set
  scheduledPlayback: the song starts sample-exactly at playbackScheduledHostTime, so metadata_offset() is
  applied directly, as precisely as the song track below.

  3. song_track_offset(): older StyleCut Remote takes carry a second audio track with the app's own playback (copied
     digitally, placed at the reported output latency). Correlating it with the song is near-exact; the only
     correction left is the measured (calibration) part of the headphone delay.

decide() picks what to apply and flags anything that needs human review.
"""
from __future__ import annotations

import librosa
import numpy as np
from scipy import signal

SR = 22050
HOP = 256  # ~11.6 ms resolution before sub-frame interpolation


N_MELS = 32


def _features(y: np.ndarray, sr: int = SR) -> np.ndarray:
    """Band-wise standardised log-mel spectrogram (bands x frames).

    Onset envelopes alone repeat every beat and cannot tell bars apart; pitch and
    timbre per band can. Each band is standardised so room EQ matters less.
    """
    S = librosa.feature.melspectrogram(y=y, sr=sr, hop_length=HOP, n_fft=2048, n_mels=N_MELS, fmax=8000)
    L = np.log1p(S * 100.0)
    L = L - L.mean(axis=1, keepdims=True)
    sd = L.std(axis=1, keepdims=True)
    return L / np.where(sd > 1e-9, sd, 1.0)


def _xcorr(song_f: np.ndarray, mic_f: np.ndarray, min_overlap: int | None = None):
    """Normalised cross-correlation coefficient for every lag (song[:, n+k] vs mic[:, n]),
    summed over bands. Exact per-lag overlap energies; lags with too little overlap are masked."""
    ls, lm = song_f.shape[1], mic_f.shape[1]
    c = np.zeros(ls + lm - 1)
    for band in range(song_f.shape[0]):
        c += signal.correlate(song_f[band], mic_f[band], mode="full", method="fft")
    lags = signal.correlation_lags(ls, lm, mode="full")
    cs_s = np.concatenate([[0.0], np.cumsum((song_f.astype(float) ** 2).sum(axis=0))])
    cs_m = np.concatenate([[0.0], np.cumsum((mic_f.astype(float) ** 2).sum(axis=0))])
    n_lo = np.maximum(0, -lags)
    n_hi = np.maximum(np.minimum(lm, ls - lags), n_lo)
    overlap = n_hi - n_lo
    e_m = cs_m[n_hi] - cs_m[n_lo]
    e_s = cs_s[n_hi + lags] - cs_s[n_lo + lags]
    r = c / np.sqrt(np.maximum(e_m * e_s, 1e-12))
    if min_overlap is None:
        min_overlap = int(min(10 * SR / HOP, 0.3 * min(ls, lm)))
    r[overlap < max(1, min_overlap)] = -np.inf
    return r, lags


def _peak(c: np.ndarray, lags: np.ndarray, mask: np.ndarray | None = None):
    cc = np.where(mask, c, -np.inf) if mask is not None else c
    i = int(np.argmax(cc))
    frac = 0.0
    if 0 < i < len(c) - 1 and np.isfinite(cc[i - 1]) and np.isfinite(cc[i + 1]):
        a, b, d = cc[i - 1], cc[i], cc[i + 1]
        den = a - 2 * b + d
        if den != 0:
            frac = float(np.clip(0.5 * (a - d) / den, -0.5, 0.5))
    excl = np.isfinite(cc).copy()
    excl[max(0, i - 8): i + 9] = False  # exclude the main lobe (~90 ms)
    second = float(cc[excl].max()) if excl.any() else 0.0
    r = float(cc[i])
    ratio = r / second if second > 1e-9 else 99.0
    return (lags[i] + frac) * HOP / SR, r, ratio


def _grade(r: float, ratio: float) -> str:
    if r > 0.3 and ratio > 1.3:
        return "high"
    if r > 0.15 and ratio > 1.1:
        return "medium"
    if r > 0.08:
        return "low"
    return "manual_review"


FINE_HOP = 32


def refine_offset(song: np.ndarray, mic: np.ndarray, coarse: float, radius: float = 0.05) -> float:
    """Refine a coarse offset with ~1.5 ms resolution using band-limited onset envelopes.

    Searches only +-radius around the coarse estimate, so periodic music cannot alias.
    Uses rising edges (onsets), which reverb tails do not shift.
    """
    def env(y):
        S = np.abs(librosa.stft(y, n_fft=512, hop_length=FINE_HOP))
        S = np.log1p(S[8:160] * 100)  # ~340 Hz - 6.9 kHz
        flux = np.maximum(0, np.diff(S, axis=1)).sum(axis=0)
        flux = flux - flux.mean()
        return flux / (flux.std() + 1e-9)
    es, em = env(song), env(mic)
    lag0 = int(round(coarse * SR / FINE_HOP))
    rad = int(radius * SR / FINE_HOP)
    best, best_v = lag0, -np.inf
    vals = {}
    for k in range(lag0 - rad, lag0 + rad + 1):
        lo, hi = max(0, -k), min(len(em), len(es) - k)
        if hi - lo < 100:
            continue
        v = float(np.dot(es[lo + k:hi + k], em[lo:hi]) / (hi - lo))
        vals[k] = v
        if v > best_v:
            best, best_v = k, v
    frac = 0.0
    if best - 1 in vals and best + 1 in vals:
        a, b, d = vals[best - 1], vals[best], vals[best + 1]
        den = a - 2 * b + d
        if den != 0:
            frac = float(np.clip(0.5 * (a - d) / den, -0.5, 0.5))
    return (best + frac) * FINE_HOP / SR if vals else coarse


def estimate_offset(song: np.ndarray, mic: np.ndarray, sr: int = SR, *, prior_offset: float | None = None,
                    search_radius: float | None = None, window_sec: float = 30.0, window_hop_sec: float = 15.0) -> dict:
    """Correlate envelopes. Returns a SyncEstimate dict (see schema)."""
    if sr != SR:
        song = librosa.resample(song, orig_sr=sr, target_sr=SR)
        mic = librosa.resample(mic, orig_sr=sr, target_sr=SR)
    se, me = _features(song), _features(mic)
    c, lags = _xcorr(se, me)
    lag_sec = lags * HOP / SR
    mask = None
    if prior_offset is not None and search_radius is not None:
        mask = np.abs(lag_sec - prior_offset) <= search_radius
        if not mask.any():
            mask = None
    offset, z, ratio = _peak(c, lags, mask)
    conf = _grade(z, ratio)
    coarse = offset
    offset = refine_offset(song, mic, coarse)
    warnings = []
    if conf in ("low", "manual_review"):
        warnings.append("Weak correlation: the microphone may not have picked up the music (AirPods). "
                        "Use metadata or manual sync.")

    # windowed analysis for drift / discontinuities
    windows = []
    wlen, whop = int(window_sec * SR / HOP), int(window_hop_sec * SR / HOP)
    if me.shape[1] > wlen * 1.5:
        for start in range(0, me.shape[1] - wlen + 1, whop):
            seg = me[:, start:start + wlen]
            cw, lw = _xcorr(se, seg, min_overlap=wlen // 2)
            lws = lw * HOP / SR - start * HOP / SR  # convert to offset relative to video time 0
            wmask = np.abs(lws - offset) <= 0.5
            if not wmask.any():
                continue
            o, wz, wr = _peak(cw, lw, wmask)
            windows.append({"videoTimeSec": round((start + wlen / 2) * HOP / SR, 3),
                            "offsetSec": round(o - start * HOP / SR, 4),
                            "confidence": _grade(wz, wr), "r": round(wz, 3)})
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
        "score": round(float(z), 3),  # normalised correlation coefficient
        "peakRatio": round(float(ratio), 3) if np.isfinite(ratio) else 999.0,
        "coarseOffsetSec": round(float(coarse), 4),
        "method": "log-mel cross-correlation + onset refinement" + (" (metadata-constrained)" if mask is not None else ""),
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


def song_track_offset(estimate: dict, sync: dict) -> float:
    """Offset from the take's song track: the track already includes the reported output latency, so only the
    calibration part is still missing (heard later → song position at video time 0 is smaller)."""
    return float(estimate["offsetSec"]) - float(sync.get("calibrationLatencySec") or 0.0)


def decide(sync: dict, estimate: dict | None, *, agree_tolerance: float = 0.06, song_track: dict | None = None) -> dict:
    """Choose the applied offset. Manual always wins; disagreement is flagged, not hidden.
    `song_track`: estimate from the take's own song track (preferred when it correlates)."""
    meta = metadata_offset(sync)
    if sync.get("manualOffsetSec") is None and song_track is not None and song_track["confidence"] in ("high", "medium"):
        off = song_track_offset(song_track, sync)
        interrupted = any(i.get("kind") in ("interruption_began", "route_change", "media_services_reset")
                          for i in sync.get("interruptions") or [])
        reasons = ["matched the take's own song track"]
        if meta is not None:
            reasons.append(f"device clocks differ by {abs(off - meta) * 1000:.0f} ms")
        if interrupted:
            reasons.append("recording had an interruption or route change")
        return {"appliedOffsetSec": round(off, 4), "appliedSource": "song_track",
                "confidence": "high" if not interrupted else "medium", "needsReview": interrupted,
                "metadataOffsetSec": meta, "reasons": reasons}
    if sync.get("manualOffsetSec") is None and meta is not None and sync.get("scheduledPlayback"):
        # Remote takes without a song track: the song started sample-exactly at its scheduled host time, so the
        # clocks are as exact as the song track was; only the unmeasured part of the headphone delay is left.
        interrupted = any(i.get("kind") in ("interruption_began", "route_change", "media_services_reset")
                          for i in sync.get("interruptions") or [])
        reasons = ["placed from the iPhone's scheduled song start"]
        if estimate is not None and estimate["confidence"] in ("high", "medium"):
            reasons.append(f"the mic's audio differs by {abs(estimate['offsetSec'] - meta) * 1000:.0f} ms")
        r = sync.get("audioRoute") or {}
        if r.get("isBluetooth") and sync.get("calibrationLatencySec") is None:
            reasons.append("Bluetooth delay as iPhone reports it (no clap calibration yet)")
        if interrupted:
            reasons.append("recording had an interruption or route change")
        return {"appliedOffsetSec": round(meta, 4), "appliedSource": "metadata",
                "confidence": "high" if not interrupted else "medium", "needsReview": interrupted,
                "metadataOffsetSec": meta, "reasons": reasons}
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
