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


def refine_tempo(tempo: float, beat_times: np.ndarray) -> float:
    """librosa's global tempo is quantised to its tempogram bins (live validation: 117.45 for a 120 bpm song,
    143.56 for 140). When the tracked beats are steady, the slope of beat time vs. beat index is far more precise."""
    if len(beat_times) < 8:
        return tempo
    ibi = np.diff(beat_times)
    med = float(np.median(ibi))
    if med <= 0:
        return tempo
    steady = np.abs(ibi - med) < 0.15 * med
    if steady.mean() < 0.8:
        return tempo
    # cumulative beat index allows for the odd skipped beat (gap ≈ 2× median)
    idx = np.concatenate([[0], np.cumsum(np.maximum(1, np.round(ibi / med)))])
    slope = float(np.polyfit(idx, beat_times, 1)[0])
    refined = 60.0 / slope if slope > 0 else tempo
    return refined if abs(refined - tempo) / tempo < 0.08 else tempo


ANALYSIS_VERSION = 2   # 2: Beat This! beats snapped to drum hits, drum hits, stems (rhythm.py)


def analyze(y: np.ndarray, sr: int = DEFAULT_SR, *, beats_per_bar: int = 4, n_sections: int | None = None,
            progress=None, rhythm: dict | None = None) -> dict:
    """`rhythm`: rhythm.analyze() output. Its beats and downbeats replace librosa's when present; its drum hits are
    kept as `hits`. Sections are always computed here, on whichever beats are used."""
    if y.ndim > 1:
        y = librosa.to_mono(y)
    duration = len(y) / sr
    _p(progress, 0.05)

    onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=HOP)
    rhythm = rhythm or {}
    given = rhythm.get("beatTimes")
    if given is not None and len(given) >= 8:
        beat_times = np.asarray(given, dtype=float)
        beat_times = beat_times[(beat_times >= 0) & (beat_times < len(y) / sr)]
        beat_frames = librosa.time_to_frames(beat_times, sr=sr, hop_length=HOP)
        tempo = refine_tempo(60.0 / float(np.median(np.diff(beat_times))), beat_times)
        beat_source = rhythm.get("beatSource") or "model"
    else:
        tempo, beat_frames = librosa.beat.beat_track(onset_envelope=onset_env, sr=sr, hop_length=HOP, units="frames")
        tempo = float(np.atleast_1d(tempo)[0])
        beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=HOP)
        tempo = refine_tempo(tempo, beat_times)
        beat_source = "librosa"
    _p(progress, 0.35)

    onsets = librosa.onset.onset_detect(onset_envelope=onset_env, sr=sr, hop_length=HOP, units="time", backtrack=False)
    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]

    given_db = rhythm.get("downbeatTimes")
    if beat_source != "librosa" and given_db is not None and len(given_db) >= 2:
        downbeats, db_conf = np.asarray(given_db, dtype=float), "high"
    else:
        downbeats, db_conf = estimate_downbeats(y, sr, beat_frames, onset_env, beats_per_bar)
    _p(progress, 0.55)

    sections = segment(y, sr, beat_frames, rms, n_sections=n_sections, downbeats=downbeats)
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
        "analysisVersion": ANALYSIS_VERSION,
        "beatSource": beat_source,
        "hits": rhythm.get("hits") or [],
        "hitSource": rhythm.get("hitSource"),
        "stemsSource": rhythm.get("stemsSource"),
        "beatCleaning": rhythm.get("beatCleaning"),
        "notes": rhythm.get("notes") or [],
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


def segment(y, sr, beat_frames, rms, *, n_sections: int | None = None, downbeats=None,
            min_section_beats: int = 16) -> list[dict]:
    """Structure analysis: checkerboard novelty on a beat-synchronous self-similarity
    matrix, boundaries snapped to downbeats, then repetition clustering.

    n_sections, when given, keeps the n-1 strongest boundaries.
    """
    duration = len(y) / sr
    beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=HOP)
    if len(beat_frames) < 2 * min_section_beats:
        return [{"startSec": 0.0, "endSec": round(duration, 4), "cluster": "A", "label": None,
                 "labelSource": "estimate", "meanEnergy": round(float(np.mean(rms)), 6)}]
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=HOP)
    mfcc = librosa.feature.mfcc(y=y, sr=sr, hop_length=HOP, n_mfcc=20)[1:]
    feats = np.vstack([chroma, mfcc])
    sync = librosa.util.sync(feats, beat_frames, aggregate=np.median)[:, 1:]  # column j = beat j
    Z = (sync - sync.mean(axis=1, keepdims=True)) / (sync.std(axis=1, keepdims=True) + 1e-9)
    Zn = Z / (np.linalg.norm(Z, axis=0, keepdims=True) + 1e-9)
    ssm = Zn.T @ Zn
    novelty = _checkerboard_novelty(ssm, min_section_beats // 2)
    peaks, props = scipy.signal.find_peaks(novelty, distance=min_section_beats, prominence=0.05 * (novelty.max() + 1e-9))
    if n_sections is not None and len(peaks) > n_sections - 1:
        keep = np.argsort(props["prominences"])[::-1][: max(0, n_sections - 1)]
        peaks = np.sort(peaks[keep])
    starts = [0.0] + [float(beat_times[min(p, len(beat_times) - 1)]) for p in peaks]
    if downbeats is not None and len(downbeats):
        db = np.asarray(downbeats)
        starts = [0.0] + [float(db[np.argmin(np.abs(db - t))]) for t in starts[1:]]
    starts = sorted(set(round(t, 4) for t in starts if t < duration - 1.0))
    ends = starts[1:] + [duration]

    beat_cols = np.arange(Z.shape[1])
    sec_feats, energies = [], []
    rms_t = librosa.frames_to_time(np.arange(len(rms)), sr=sr, hop_length=HOP)
    bt = beat_times[: Z.shape[1]]
    for s0, e0 in zip(starts, ends):
        m = (bt >= s0) & (bt < e0)
        sec_feats.append(Z[:, beat_cols[m]].mean(axis=1) if m.any() else np.zeros(Z.shape[0]))
        mr = (rms_t >= s0) & (rms_t < e0)
        energies.append(float(rms[mr].mean()) if mr.any() else 0.0)
    clusters = _cluster(np.array(sec_feats))
    # adjacent sections that sound alike are one section (spurious novelty peaks)
    ms, me, mc, men, mw = [], [], [], [], []
    for s0, e0, c, en in zip(starts, ends, clusters, energies):
        if mc and mc[-1] == c:
            w = e0 - s0
            men[-1] = (men[-1] * mw[-1] + en * w) / (mw[-1] + w)
            mw[-1] += w
            me[-1] = e0
        else:
            ms.append(s0); me.append(e0); mc.append(c); men.append(en); mw.append(e0 - s0)
    starts, ends, energies = ms, me, men
    clusters = _relabel(mc)
    labels = _heuristic_labels(starts, ends, clusters, energies, duration)
    return [
        {"startSec": round(s0, 4), "endSec": round(e0, 4), "cluster": c, "label": l, "labelSource": "estimate",
         "meanEnergy": round(en, 6)}
        for s0, e0, c, l, en in zip(starts, ends, clusters, labels, energies)
    ]


def _relabel(clusters: list[str]) -> list[str]:
    order: dict[str, str] = {}
    for c in clusters:
        order.setdefault(c, string.ascii_uppercase[len(order) % 26])
    return [order[c] for c in clusters]


def _checkerboard_novelty(ssm: np.ndarray, half: int) -> np.ndarray:
    """Foote novelty: correlate a Gaussian-tapered checkerboard kernel along the SSM diagonal."""
    n = ssm.shape[0]
    half = max(2, min(half, n // 4))
    idx = np.arange(-half, half)
    g = np.exp(-0.5 * ((idx + 0.5) / (half * 0.5)) ** 2)
    sign = np.sign(idx + 0.5)
    kernel = np.outer(g, g) * np.outer(sign, sign)
    pad = np.pad(ssm, half, mode="constant")
    nov = np.array([np.sum(pad[i:i + 2 * half, i:i + 2 * half] * kernel) for i in range(n)])
    nov[:half] = 0
    nov[n - half:] = 0
    return np.maximum(nov, 0)


def _cluster(X: np.ndarray, threshold: float = 0.5) -> list[str]:
    """Average-linkage clustering on cosine distance of standardised section means.
    Sections with the same letter sound alike."""
    from scipy.cluster.hierarchy import fcluster, linkage
    letters = string.ascii_uppercase
    if len(X) == 1:
        return ["A"]
    Xn = X / (np.linalg.norm(X, axis=1, keepdims=True) + 1e-9)
    ids = fcluster(linkage(Xn, method="average", metric="cosine"), t=threshold, criterion="distance")
    order: dict[int, str] = {}
    out = []
    for i in ids:  # letters in order of first appearance
        if i not in order:
            order[i] = letters[len(order) % 26]
        out.append(order[i])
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
            # keep the source the caller sent (the panel marks only the edited section "user"); a section without
            # one counts as user-labelled when it has a label (live finding: one correction marked all as "yours")
            src = s.get("labelSource") or ("user" if s.get("label") else "estimate")
            secs.append({**s, "labelSource": src})
        a["sections"] = secs
    a["manualCorrections"] = {**analysis.get("manualCorrections", {}), **corrections}
    return a


def _p(cb, v):
    if cb:
        cb(v)
