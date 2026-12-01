"""Local music analysis (librosa). Every automatic value is an estimate.

Produces tempo (+ half/double-time candidates), beats, estimated downbeats,
onsets, an RMS energy curve and repetition-based sections. Section labels
(intro/verse/chorus/...) are heuristics and are flagged as estimates; users can
override them with apply_corrections().
"""
from __future__ import annotations

import string

import librosa
import numpy as np
import scipy.ndimage

from . import SCHEMA_VERSION

DEFAULT_SR = 22050
HOP = 512


def analyze(y: np.ndarray, sr: int = DEFAULT_SR, *, beats_per_bar: int = 4, n_sections: int | None = None,
            progress=None) -> dict:
    if y.ndim > 1:
        y = librosa.to_mono(y)
    duration = len(y) / sr
    _p(progress, 0.05)

    onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=HOP)
    tempo, beat_frames = librosa.beat.beat_track(onset_envelope=onset_env, sr=sr, hop_length=HOP, units="frames")
    tempo = float(np.atleast_1d(tempo)[0])
    beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=HOP)
    _p(progress, 0.35)

    onsets = librosa.onset.onset_detect(onset_envelope=onset_env, sr=sr, hop_length=HOP, units="time", backtrack=False)
    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]

    downbeats, db_conf = estimate_downbeats(y, sr, beat_frames, onset_env, beats_per_bar)
    _p(progress, 0.55)

    sections = segment(y, sr, beat_frames, rms, n_sections=n_sections)
    _p(progress, 0.95)

    return {
        "schemaVersion": SCHEMA_VERSION,
        "durationSec": round(duration, 4),
        "sampleRate": sr,
        "tempoBpm": round(tempo, 3),
        "tempoCandidates": [
            {"bpm": round(tempo, 3), "relation": "detected"},
            {"bpm": round(tempo / 2, 3), "relation": "half_time"},
            {"bpm": round(tempo * 2, 3), "relation": "double_time"},
        ],
        "beatTimes": [round(float(t), 4) for t in beat_times],
        "beatsPerBar": beats_per_bar,
        "downbeatTimes": [round(float(t), 4) for t in downbeats],
        "downbeatConfidence": db_conf,
        "onsetTimes": [round(float(t), 4) for t in onsets],
        "energy": {"hopSec": HOP / sr, "rms": [round(float(v), 5) for v in rms[:: max(1, len(rms) // 2000)]]},
        "sections": sections,
        "manualCorrections": {},
        "estimates": True,
    }


def estimate_downbeats(y, sr, beat_frames, onset_env, beats_per_bar: int):
    """Choose the bar phase whose beats carry the most low-frequency + onset energy.

    Returns (times, confidence). Confidence reflects how clearly one phase wins;
    it is an estimate, not ground truth.
    """
    if len(beat_frames) < beats_per_bar * 2:
        return np.array([]), "low"
    S = np.abs(librosa.stft(y, hop_length=HOP, n_fft=2048))
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    low = S[freqs < 150].sum(axis=0)
    low = low / (low.max() + 1e-9)
    onset = onset_env / (onset_env.max() + 1e-9)
    bf = np.clip(beat_frames, 0, len(low) - 1)
    strength = low[bf] + 0.5 * onset[np.clip(beat_frames, 0, len(onset) - 1)]
    scores = np.array([strength[p::beats_per_bar].mean() for p in range(beats_per_bar)])
    order = np.sort(scores)[::-1]
    phase = int(np.argmax(scores))
    margin = (order[0] - order[1]) / (order[0] + 1e-9)
    conf = "high" if margin > 0.25 else "medium" if margin > 0.1 else "low"
    times = librosa.frames_to_time(beat_frames[phase::beats_per_bar], sr=sr, hop_length=HOP)
    return times, conf


def segment(y, sr, beat_frames, rms, *, n_sections: int | None = None) -> list[dict]:
    """Repetition-aware segmentation on beat-synchronous chroma + MFCC features."""
    duration = len(y) / sr
    if len(beat_frames) < 16:
        return [{"startSec": 0.0, "endSec": round(duration, 4), "cluster": "A", "label": None,
                 "labelSource": "estimate", "meanEnergy": float(np.mean(rms))}]
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=HOP)
    mfcc = librosa.feature.mfcc(y=y, sr=sr, hop_length=HOP, n_mfcc=13)
    feats = np.vstack([librosa.util.normalize(chroma, axis=0), librosa.util.normalize(mfcc, axis=1)])
    sync = librosa.util.sync(feats, beat_frames, aggregate=np.median)
    if n_sections is None:
        n_sections = int(np.clip(round(duration / 20.0), 2, 12))
    n_sections = min(n_sections, sync.shape[1] - 1)
    bounds_beats = librosa.segment.agglomerative(sync, n_sections)
    beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=HOP)
    # bound indices refer to beat-synchronous columns; column 0 starts at 0s
    col_times = np.concatenate([[0.0], beat_times])
    starts = sorted(set(float(col_times[min(b, len(col_times) - 1)]) for b in bounds_beats))
    starts = [s for s in starts if s < duration - 1.0]
    if not starts or starts[0] > 0:
        starts = [0.0] + starts
    ends = starts[1:] + [duration]

    # per-section mean feature for repetition clustering
    sec_feats, energies = [], []
    rms_t = librosa.frames_to_time(np.arange(len(rms)), sr=sr, hop_length=HOP)
    feat_t = librosa.frames_to_time(np.arange(feats.shape[1]), sr=sr, hop_length=HOP)
    for s, e in zip(starts, ends):
        m = (feat_t >= s) & (feat_t < e)
        sec_feats.append(feats[:, m].mean(axis=1) if m.any() else np.zeros(feats.shape[0]))
        mr = (rms_t >= s) & (rms_t < e)
        energies.append(float(rms[mr].mean()) if mr.any() else 0.0)
    clusters = _cluster(np.array(sec_feats))
    labels = _heuristic_labels(starts, ends, clusters, energies, duration)
    return [
        {"startSec": round(s, 4), "endSec": round(e, 4), "cluster": c, "label": l, "labelSource": "estimate",
         "meanEnergy": round(en, 6)}
        for s, e, c, l, en in zip(starts, ends, clusters, labels, energies)
    ]


def _cluster(X: np.ndarray, threshold: float = 0.08) -> list[str]:
    """Greedy cosine clustering: sections that sound alike share a letter."""
    letters = list(string.ascii_uppercase)
    centers: list[np.ndarray] = []
    out = []
    for x in X:
        xn = x / (np.linalg.norm(x) + 1e-9)
        best, best_d = None, 1.0
        for i, c in enumerate(centers):
            d = 1 - float(xn @ (c / (np.linalg.norm(c) + 1e-9)))
            if d < best_d:
                best, best_d = i, d
        if best is not None and best_d < threshold:
            out.append(letters[best % 26])
        else:
            centers.append(xn)
            out.append(letters[(len(centers) - 1) % 26])
    return out


def _heuristic_labels(starts, ends, clusters, energies, duration) -> list[str | None]:
    """Transparent rules; labels are estimates only.

    - chorus: the repeated cluster (>=2 occurrences) with the highest mean energy
    - verse: other repeated clusters
    - intro/outro: first/last section when it is not repeated and is short
    - bridge: a non-repeated section in the second half
    """
    n = len(starts)
    counts = {c: clusters.count(c) for c in set(clusters)}
    repeated = [c for c in counts if counts[c] >= 2]
    labels: list[str | None] = [None] * n
    if repeated:
        energy_by = {c: np.mean([e for e, cc in zip(energies, clusters) if cc == c]) for c in repeated}
        chorus = max(energy_by, key=energy_by.get)
        for i, c in enumerate(clusters):
            if c == chorus:
                labels[i] = "chorus"
            elif c in repeated:
                labels[i] = "verse"
    if n > 1 and counts[clusters[0]] == 1 and (ends[0] - starts[0]) < 0.2 * duration:
        labels[0] = "intro"
    if n > 2 and counts[clusters[-1]] == 1 and (ends[-1] - starts[-1]) < 0.2 * duration:
        labels[-1] = "outro"
    for i in range(n):
        if labels[i] is None and starts[i] > duration / 2 and counts[clusters[i]] == 1:
            labels[i] = "bridge"
    return labels


def apply_corrections(analysis: dict, corrections: dict) -> dict:
    """Apply user corrections. Supported keys:
    tempoBpm (float; rescales nothing, records choice), beatOffsetSec (shift all beats),
    downbeatPhase (int; re-pick downbeats from beats), sections (full replacement list).
    """
    a = dict(analysis)
    if "beatOffsetSec" in corrections:
        off = float(corrections["beatOffsetSec"])
        a["beatTimes"] = [round(t + off, 4) for t in a["beatTimes"]]
        a["downbeatTimes"] = [round(t + off, 4) for t in a["downbeatTimes"]]
    if "downbeatPhase" in corrections:
        p = int(corrections["downbeatPhase"]) % a["beatsPerBar"]
        a["downbeatTimes"] = a["beatTimes"][p:: a["beatsPerBar"]]
        a["downbeatConfidence"] = "high"
    if "tempoBpm" in corrections:
        a["tempoBpm"] = float(corrections["tempoBpm"])
    if "sections" in corrections:
        secs = []
        for s in corrections["sections"]:
            secs.append({**s, "labelSource": "user" if s.get("label") else s.get("labelSource", "estimate")})
        a["sections"] = secs
    a["manualCorrections"] = {**analysis.get("manualCorrections", {}), **corrections}
    return a


def _p(cb, v):
    if cb:
        cb(v)
