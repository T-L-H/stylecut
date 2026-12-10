"""Rhythm: beats, downbeats and drum hits, precise enough to anchor edits to (docs/EDIT_REPLICATION_OPTIONS.md).

These are measurements of the song. They are used to find the creator's own reference points ("this cut is 2 frames
after the snare") and the same point in another song. They never move or correct the creator's edits: the creator's
offset from an anchor is kept exactly, even when it is "off".

Sources, best first; the analysis records which one was used:
  beats / downbeats   Beat This! (CPJKU, a local model), cleaned of stray beats, shifted onto the drums as a whole and
                      smoothed (align_grid); else librosa (music.py)
  drums / vocals      the creator's own stems (Songs/<song>/Audio/Stems/*drum*, *vocal*); else Demucs htdemucs (local);
                      else none, and hits come from the percussive part of the full mix (lower confidence)

Live findings (2026-12-09, the creator's songs "back to u" and "movinoug"):
  * where the drums are steady, Beat This! beats sit within ~10 ms of the drum hits, while librosa's grid sat half a beat
    off (between the hits) in parts of "back to u";
  * in sparse parts (intro, builds) Beat This! adds stray beats 0.1 s apart and leaves gaps: clean_beats() fixes both;
  * Demucs fails on Apple's GPU (MPS: "Output channels > 65536") and runs on the CPU at ~0.3x real time;
  * python.org's Python has no CA certificates, so model downloads use the system trust store (truststore).
Nothing leaves the Mac except the one-time model downloads.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

SR = 22050
HIT_HOP = 64                      # 2.9 ms at 22050 Hz: hit times precise to well under a video frame
SNAP_TOLERANCE_SEC = 0.07         # a beat moves to a drum hit at most this far away
STEM_NAMES = ("drums", "vocals")
_MODELS: dict = {}


def models_enabled() -> bool:
    """The test suite (and anyone without the optional packages) runs with the local models off."""
    return os.environ.get("STYLECUT_AUDIO_MODELS", "1") != "0"


def available() -> dict:
    out = {}
    for mod, key in (("beat_this", "beatThis"), ("demucs", "demucs"), ("torch", "torch")):
        try:
            __import__(mod)
            out[key] = True
        except Exception:
            out[key] = False
    return out


def _trust_system_certificates() -> None:
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:
        pass


def _device() -> str:
    import torch
    return "mps" if torch.backends.mps.is_available() else "cpu"


# ------------------------------------------------------------------ beats

def model_beats(y: np.ndarray, sr: int = SR) -> tuple[np.ndarray, np.ndarray]:
    """Raw Beat This! beats and downbeats (seconds)."""
    if "beat_this" not in _MODELS:
        _trust_system_certificates()
        from beat_this.inference import Audio2Beats
        try:
            _MODELS["beat_this"] = Audio2Beats(checkpoint_path="final0", device=_device())
        except Exception:
            _MODELS["beat_this"] = Audio2Beats(checkpoint_path="final0", device="cpu")
    beats, downs = _MODELS["beat_this"](np.ascontiguousarray(y, dtype=np.float32), sr)
    return np.asarray(beats, dtype=float), np.asarray(downs, dtype=float)


def main_period(beats) -> float:
    """The song's beat period: the most common beat interval (a histogram peak, so stray short intervals and gaps from
    missed beats don't pull it to double or half time). Live finding: a local median halved "movinoug" to 86 bpm."""
    iv = np.diff(np.sort(np.asarray(beats, dtype=float)))
    iv = iv[(iv > 0.2) & (iv < 1.5)]
    if len(iv) == 0:
        return 0.5
    hist, edges = np.histogram(iv, bins=np.arange(0.2, 1.5 + 0.01, 0.01))
    k = int(np.argmax(np.convolve(hist, np.ones(3), mode="same")))
    centre = (edges[k] + edges[k + 1]) / 2
    near = iv[np.abs(iv - centre) < 0.12 * centre]
    return float(np.median(near)) if len(near) else float(centre)


def _local_period(b: np.ndarray, i: int, P: float, half: int = 16) -> float:
    """The period around beat i: intervals within ±25 % of the song's period, else the song's period."""
    iv = np.diff(b)
    w = iv[max(0, i - half):min(len(iv), i + half)]
    w = w[np.abs(w - P) < 0.25 * P]
    return float(np.median(w)) if len(w) >= 3 else P


def clean_beats(beats, min_ratio: float = 0.6, max_ratio: float = 1.6) -> tuple[np.ndarray, dict]:
    """Remove stray beats (closer than min_ratio of the local period to the previous one: the one nearer the expected
    position stays) and fill gaps longer than max_ratio periods with evenly spaced beats. Returns (beats, report)."""
    b = np.sort(np.asarray(beats, dtype=float))
    if len(b) < 4:
        return b, {"removed": 0, "filled": 0, "filledTimes": []}
    P = main_period(b)
    kept = [b[0]]
    removed = 0
    for i in range(1, len(b)):
        period = _local_period(b, i, P)
        if b[i] - kept[-1] < min_ratio * period:
            removed += 1
            if len(kept) >= 2:
                expected = kept[-2] + period
                if abs(b[i] - expected) < abs(kept[-1] - expected):
                    kept[-1] = b[i]
            continue
        kept.append(b[i])
    kept = np.array(kept)
    out, filled = [kept[0]], []
    for i in range(1, len(kept)):
        period = _local_period(kept, i, P)
        gap = kept[i] - kept[i - 1]
        n = int(round(gap / period))
        if gap > max_ratio * period and n >= 2:
            for k in range(1, n):
                t = kept[i - 1] + gap * k / n
                out.append(t)
                filled.append(round(float(t), 4))
        out.append(kept[i])
    return np.array(out), {"removed": removed, "filled": len(filled), "filledTimes": filled}


def clean_downbeats(downbeats, beats, tol: float = 0.05) -> np.ndarray:
    """Downbeats moved onto the cleaned beat they belong to; ones closer than 2.5 beats to the previous are dropped."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) == 0:
        return np.array([])
    out = []
    for d in np.sort(np.asarray(downbeats, dtype=float)):
        j = int(np.argmin(np.abs(beats - d)))
        if abs(beats[j] - d) > tol:
            continue
        if out and j - out[-1] < 2.5:
            continue
        out.append(j)
    return beats[out] if out else np.array([])


def snap_to_hits(beats, hits: list[dict], tol: float = SNAP_TOLERANCE_SEC, min_strength: float = 0.2) -> tuple[np.ndarray, dict]:
    """Move each beat onto the strongest drum hit within `tol` (the model's beats are on a 20 ms grid; hits are exact).
    A beat with no hit nearby stays where the model put it."""
    b = np.asarray(beats, dtype=float).copy()
    ht = np.array([h["t"] for h in hits if h["strength"] >= min_strength])
    hs = np.array([h["strength"] for h in hits if h["strength"] >= min_strength])
    shifts = []
    if len(ht):
        for i, t in enumerate(b):
            m = np.abs(ht - t) <= tol
            if m.any():
                cand = np.where(m)[0]
                best = cand[np.argmax(hs[cand] - np.abs(ht[cand] - t))]
                shifts.append(ht[best] - t)
                b[i] = ht[best]
    b = np.maximum.accumulate(b)   # never reorder beats
    sh = np.abs(np.array(shifts)) if shifts else np.array([0.0])
    return b, {"snapped": len(shifts), "of": len(b), "medianShiftMs": round(float(np.median(sh)) * 1000, 1),
               "maxShiftMs": round(float(sh.max()) * 1000, 1)}


def align_grid(beats, hits: list[dict], *, min_strength: float = 0.3, fine_tol: float = 0.025) -> tuple[np.ndarray, dict]:
    """Put the model's beat grid on the drums without bending it:
      1. shift the whole grid by the median offset of the strong kick/snare hits that sit near a beat (the model's
         beats lag the hits by tens of ms; live: ~46 ms on "back to u");
      2. smooth each beat onto a local straight line through its neighbours (the model works on a 20 ms grid);
      3. snap a beat only onto a kick/snare already within `fine_tol` of it.
    Syncopated hits (between beats) never pull a beat: live finding on "movinoug", where snapping each beat to its
    nearest hit within 70 ms bent the grid onto off-beat kicks."""
    b = np.asarray(beats, dtype=float).copy()
    strong = np.array(sorted(h["t"] for h in hits if h["strength"] >= min_strength and h["kind"] != "hat"))
    rep = {"shiftMs": 0.0, "smoothedMaxMs": 0.0, "snapped": 0, "of": len(b)}
    if len(b) < 8:
        return b, rep
    if len(strong) >= 8:
        d = []
        for t in b:
            j = int(np.argmin(np.abs(strong - t)))
            if abs(strong[j] - t) <= 0.08:
                d.append(strong[j] - t)
        if len(d) >= 8:
            shift = float(np.median(d))
            b = b + shift
            rep["shiftMs"] = round(shift * 1000, 1)
    sm = b.copy()
    idx = np.arange(len(b))
    for i in range(len(b)):
        lo, hi = max(0, i - 6), min(len(b), i + 7)
        k, t = idx[lo:hi], b[lo:hi]
        coef = np.polyfit(k, t, 1)
        resid = t - np.polyval(coef, k)
        ok = np.abs(resid) < 0.05          # a missed or extra beat in the window doesn't tilt the line
        if ok.sum() >= 4:
            coef = np.polyfit(k[ok], t[ok], 1)
        fit = float(np.polyval(coef, i))
        if abs(fit - b[i]) < 0.04:         # only smooth the model's small steps, never move a beat far
            sm[i] = fit
    rep["smoothedMaxMs"] = round(float(np.max(np.abs(sm - b))) * 1000, 1)
    b = sm
    if len(strong):
        for i, t in enumerate(b):
            j = int(np.argmin(np.abs(strong - t)))
            if abs(strong[j] - t) <= fine_tol:
                b[i] = strong[j]
                rep["snapped"] += 1
    return np.maximum.accumulate(b), rep


# ------------------------------------------------------------------ hits

_BANDS = {"kick": (30.0, 150.0), "snare": (150.0, 2500.0), "hat": (5000.0, 11000.0)}


def drum_hits(drums: np.ndarray, sr: int = SR, *, delta: float = 0.12, min_gap: float = 0.05) -> list[dict]:
    """Drum hits from a drum stem (or the percussive part of a mix): time (s, ±3 ms), kind (kick / snare / hat, an
    estimate from which frequency band jumps most) and strength 0..1 (1 = the song's strong hits)."""
    import librosa
    d = np.asarray(drums, dtype=np.float32)
    if len(d) < sr // 4 or float(np.max(np.abs(d))) < 1e-4:
        return []
    env = librosa.onset.onset_strength(y=d, sr=sr, hop_length=HIT_HOP, lag=1, max_size=3)
    frames = librosa.onset.onset_detect(onset_envelope=env, sr=sr, hop_length=HIT_HOP, units="frames",
                                        backtrack=False, delta=delta, wait=max(1, int(min_gap * sr / HIT_HOP)))
    if len(frames) == 0:
        return []
    S = np.abs(librosa.stft(d, n_fft=1024, hop_length=HIT_HOP)) ** 2
    freqs = librosa.fft_frequencies(sr=sr, n_fft=1024)
    band = {k: S[(freqs >= lo) & (freqs < hi)].sum(axis=0) for k, (lo, hi) in _BANDS.items()}
    rises = {}
    for k, e in band.items():
        r = []
        for f in frames:
            before = e[max(0, f - 8):max(1, f - 1)].mean()
            after = e[f:f + 6].mean() if f < len(e) else 0.0
            r.append(max(0.0, after - before))
        r = np.array(r)
        rises[k] = r / (np.percentile(r[r > 0], 75) + 1e-12) if (r > 0).any() else r
    ref = np.percentile(env[frames], 95) + 1e-9
    times = librosa.frames_to_time(frames, sr=sr, hop_length=HIT_HOP)
    out = []
    for i, (f, t) in enumerate(zip(frames, times)):
        kind = max(rises, key=lambda k: rises[k][i])
        out.append({"t": round(float(t), 4), "kind": kind, "strength": round(float(min(1.0, env[f] / ref)), 3)})
    return out


def percussive(y: np.ndarray) -> np.ndarray:
    import librosa
    return librosa.effects.percussive(np.asarray(y, dtype=np.float32))


def vocal_onsets(vocals: np.ndarray, sr: int = SR) -> list[float]:
    """Where the singer starts a sound, from the vocal stem (s, ±3 ms). Used for word-level lyric timing."""
    import librosa
    v = np.asarray(vocals, dtype=np.float32)
    if len(v) < sr // 4 or float(np.max(np.abs(v))) < 1e-4:
        return []
    env = librosa.onset.onset_strength(y=v, sr=sr, hop_length=HIT_HOP, lag=2, max_size=3)
    rms = librosa.feature.rms(y=v, frame_length=256, hop_length=HIT_HOP)[0]
    fr = librosa.onset.onset_detect(onset_envelope=env, sr=sr, hop_length=HIT_HOP, units="frames", backtrack=True,
                                    delta=0.08, wait=int(0.05 * sr / HIT_HOP))
    loud = np.percentile(rms[rms > 0], 20) if (rms > 0).any() else 0
    last = len(rms) - 1
    # a sound starting: loud enough (not a breath or bleed) and louder after than before (not a note ending)
    fr = [f for f in fr if rms[min(last, f + 6)] >= loud and rms[min(last, f + 6)] > 1.15 * rms[max(0, f - 3)]]
    return [round(float(t), 4) for t in librosa.frames_to_time(np.array(fr, dtype=int), sr=sr, hop_length=HIT_HOP)]


def cached_vocals(cache_dir) -> np.ndarray | None:
    p = Path(cache_dir) / "vocals.npy"
    return np.load(p).astype(np.float32) if p.exists() else None


# ------------------------------------------------------------------ stems

def find_user_stems(audio_path: Path) -> dict:
    """The creator's own exported stems: <song audio folder>/Stems/*drum*.(wav|aif|flac|mp3), *vocal*."""
    d = Path(audio_path).parent / "Stems"
    out = {}
    if d.is_dir():
        for p in sorted(d.iterdir()):
            n = p.name.lower()
            if p.suffix.lower() not in (".wav", ".aif", ".aiff", ".flac", ".mp3", ".m4a"):
                continue
            if "drum" in n and "drums" not in out:
                out["drums"] = p
            elif ("vocal" in n or "vox" in n) and "vocals" not in out:
                out["vocals"] = p
    return out


def separate(audio_path: Path) -> dict:
    """Demucs htdemucs on the CPU (it fails on Apple's GPU): {stem name: mono float32 at SR}."""
    import torch
    import librosa
    from . import media
    if "demucs" not in _MODELS:
        _trust_system_certificates()
        from demucs.pretrained import get_model
        m = get_model("htdemucs")
        m.eval()
        _MODELS["demucs"] = m
    m = _MODELS["demucs"]
    from demucs.apply import apply_model
    st = media.decode_audio(audio_path, sr=m.samplerate, mono=False)
    with torch.no_grad():
        out = apply_model(m, torch.from_numpy(np.ascontiguousarray(st))[None], device="cpu", progress=False,
                          split=True, overlap=0.25)[0]
    return {name: librosa.resample(out[m.sources.index(name)].mean(0).numpy(), orig_sr=m.samplerate, target_sr=SR)
            for name in STEM_NAMES}


def stems(audio_path: Path, cache_dir: Path, audio_sha: str) -> tuple[dict, str]:
    """({name: mono float32 at SR}, source) from the creator's stems, the cache, or Demucs. Cached as float16 .npy."""
    from . import media
    audio_path, cache_dir = Path(audio_path), Path(cache_dir)
    user = find_user_stems(audio_path)
    if user.get("drums"):
        return {k: media.decode_audio(p, sr=SR) for k, p in user.items()}, "your stems"
    meta = cache_dir / "stems.json"
    if meta.exists():
        try:
            m = json.loads(meta.read_text())
            if m.get("audioSha256") == audio_sha and all((cache_dir / f"{n}.npy").exists() for n in STEM_NAMES):
                return {n: np.load(cache_dir / f"{n}.npy").astype(np.float32) for n in STEM_NAMES}, m["source"]
        except Exception:
            pass
    sep = separate(audio_path)
    cache_dir.mkdir(parents=True, exist_ok=True)
    for n, v in sep.items():
        np.save(cache_dir / f"{n}.npy", v.astype(np.float16))
    meta.write_text(json.dumps({"audioSha256": audio_sha, "source": "Demucs htdemucs", "sampleRate": SR}))
    return sep, "Demucs htdemucs"


# ------------------------------------------------------------------ together

def analyze(y: np.ndarray, sr: int, audio_path: Path | None = None, cache_dir: Path | None = None,
            audio_sha: str | None = None, progress=None, cancel=None) -> dict:
    """Beats, downbeats and hits for music.analyze(). Every step falls back and says so in `notes`."""
    notes = []
    res = {"beatTimes": None, "downbeatTimes": None, "beatSource": "librosa", "hits": [], "hitSource": None,
           "stemsSource": None, "notes": notes}
    use = models_enabled()
    have = available() if use else {}
    drums = None
    if use and have.get("demucs") and audio_path is not None and cache_dir is not None:
        try:
            st, src = stems(audio_path, cache_dir, audio_sha or "")
            drums, res["stemsSource"] = st.get("drums"), src
        except Exception as e:  # noqa: BLE001
            notes.append(f"Stems not separated ({str(e)[:120]}); drum hits come from the full mix.")
    elif audio_path is not None and find_user_stems(Path(audio_path)).get("drums"):
        from . import media
        drums = media.decode_audio(find_user_stems(Path(audio_path))["drums"], sr=SR)
        res["stemsSource"] = "your stems"
    _p(progress, 0.6)
    if cancel is not None and cancel.is_set():
        return res
    if drums is not None:
        res["hits"], res["hitSource"] = drum_hits(drums, SR), f"drum stem ({res['stemsSource']})"
    else:
        res["hits"], res["hitSource"] = drum_hits(percussive(y), sr), "percussive part of the full mix (less precise)"
    _p(progress, 0.75)
    if use and have.get("beatThis"):
        try:
            b, d = model_beats(y, sr)
            cb, rep = clean_beats(b)
            shift = 0.0
            sb, al = align_grid(cb, res["hits"])
            shift = al["shiftMs"] / 1000.0
            # live finding (Demo Song B): shifting the grid onto the drums can move the first beat before 0 s
            dur = len(y) / sr
            sb = sb[(sb >= 0) & (sb < dur)]
            res["beatTimes"] = sb
            res["downbeatTimes"] = clean_downbeats(np.asarray(d) + shift, sb, tol=0.06)
            res["beatSource"] = "Beat This! (cleaned, aligned to the drum hits)"
            res["beatCleaning"] = {**rep, "align": al}
            if rep["removed"] or rep["filled"]:
                notes.append(f"{rep['removed']} stray beats removed and {rep['filled']} missing beats filled in "
                             "(sparse parts of the song); check the beat grid there.")
        except Exception as e:  # noqa: BLE001
            notes.append(f"Beat model not used ({str(e)[:120]}); librosa beats instead.")
    _p(progress, 0.85)
    return res


def _p(cb, v):
    if cb:
        cb(v)
