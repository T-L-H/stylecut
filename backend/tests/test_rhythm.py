"""rhythm.py: drum hits precise to a few ms, stray-beat cleanup, beats snapped to hits, and the fallbacks."""
import os
from pathlib import Path

import numpy as np
import pytest

from stylecut import music, rhythm

SR = 22050


def _burst(kind, rng):
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    if kind == "kick":
        return 0.9 * np.exp(-t * 30) * np.sin(2 * np.pi * (90 - 40 * t / t[-1]) * t)
    noise = rng.normal(0, 1, n)
    if kind == "snare":
        import scipy.signal as ss
        b, a = ss.butter(2, [250, 2000], btype="band", fs=SR)
        return 0.6 * np.exp(-t * 25) * ss.lfilter(b, a, noise)
    import scipy.signal as ss
    b, a = ss.butter(4, 6000, btype="high", fs=SR)
    return 0.3 * np.exp(-t * 60) * ss.lfilter(b, a, noise)


def drum_track(events, dur=8.0, seed=0):
    rng = np.random.default_rng(seed)
    y = np.zeros(int(dur * SR))
    for t, kind in events:
        s = _burst(kind, rng)
        i = int(round(t * SR))
        y[i:i + len(s)] += s[: len(y) - i]
    return (y + rng.normal(0, 1e-4, len(y))).astype(np.float32)


def test_drum_hits_are_found_within_a_few_ms_and_told_apart():
    events = []
    for k in range(12):                      # 120 bpm: kick on 1 and 3, snare on 2 and 4, hats on the off-beats
        t = 0.5 + k * 0.5
        events.append((t, "kick" if k % 2 == 0 else "snare"))
        events.append((t + 0.25, "hat"))
    hits = rhythm.drum_hits(drum_track(events))
    found = np.array([h["t"] for h in hits])
    errs, kinds_ok = [], 0
    for t, kind in events:
        i = int(np.argmin(np.abs(found - t)))
        errs.append(abs(found[i] - t))
        kinds_ok += hits[i]["kind"] == kind
    assert max(errs) < 0.012 and np.median(errs) < 0.006          # well under one video frame (33 ms)
    assert kinds_ok >= 0.9 * len(events)
    assert len(hits) <= len(events) + 2                           # no flood of false hits
    strong = [h for h in hits if h["kind"] != "hat"]
    assert min(h["strength"] for h in strong) > max(h["strength"] for h in hits if h["kind"] == "hat") * 0.5


def test_stray_beats_are_removed_and_gaps_filled():
    grid = list(np.arange(0, 20, 0.4))
    raw = grid[:10] + [grid[9] + 0.1] + grid[10:20] + grid[23:]    # a stray beat 0.1 s after one, then 3 beats missing
    clean, rep = rhythm.clean_beats(raw)
    assert rep["removed"] == 1 and rep["filled"] == 3
    assert len(clean) == len(grid) and np.max(np.abs(clean - np.array(grid))) < 1e-6


def test_beats_snap_to_the_drum_hit_but_stay_put_without_one():
    beats = np.arange(1, 9) * 0.5
    hits = [{"t": round(b + 0.03, 4), "kind": "kick", "strength": 0.9} for b in beats[:6]]
    snapped, rep = rhythm.snap_to_hits(beats, hits)
    assert rep["snapped"] == 6 and np.allclose(snapped[:6], beats[:6] + 0.03)
    assert np.allclose(snapped[6:], beats[6:])                    # no hit nearby: unchanged
    weak = [{"t": 1.03, "kind": "hat", "strength": 0.05}]
    assert rhythm.snap_to_hits(beats, weak)[1]["snapped"] == 0    # too weak to trust


def test_downbeats_follow_the_cleaned_beats():
    beats = np.arange(0, 16) * 0.5
    d = rhythm.clean_downbeats([0.01, 2.0, 2.1, 4.02, 6.5], beats)
    assert list(d) == [0.0, 2.0, 4.0, 6.5]                         # 2.1: a second downbeat in the same bar is dropped


def test_music_analysis_uses_the_given_beats_and_keeps_the_hits(song120):
    beats = list(np.arange(0.0, 40.0, 0.5))
    rh = {"beatTimes": beats, "downbeatTimes": beats[::4], "beatSource": "Beat This! (cleaned, aligned to the drum hits)",
          "hits": [{"t": 0.5, "kind": "kick", "strength": 1.0}], "hitSource": "drum stem (your stems)",
          "stemsSource": "your stems", "notes": []}
    a = music.analyze(song120, SR, rhythm=rh)
    assert a["beatTimes"] == [round(b, 4) for b in beats] and a["downbeatConfidence"] == "high"
    assert abs(a["tempoBpm"] - 120) < 0.5 and a["beatSource"].startswith("Beat This")
    assert a["hits"] and a["analysisVersion"] == music.ANALYSIS_VERSION
    a0 = music.analyze(song120, SR)
    assert a0["beatSource"] == "librosa" and a0["hits"] == []


def test_without_models_hits_come_from_the_mix_and_your_stems_win(tmp_path, song120):
    from stylecut import media
    rh = rhythm.analyze(song120, SR, None, None)
    assert rh["beatTimes"] is None and "full mix" in rh["hitSource"] and len(rh["hits"]) > 20
    audio = tmp_path / "Audio" / "song.wav"
    (audio.parent / "Stems").mkdir(parents=True)
    import soundfile  # noqa: F401  (librosa dependency)
    import soundfile as sf
    sf.write(audio, song120, SR)
    events = [(0.5 + k * 0.5, "kick") for k in range(10)]
    sf.write(audio.parent / "Stems" / "My Song - Drums.wav", drum_track(events), SR)
    rh2 = rhythm.analyze(song120, SR, audio, tmp_path / "cache", "x")
    assert rh2["stemsSource"] == "your stems" and rh2["hitSource"].startswith("drum stem")
    ts = np.array([h["t"] for h in rh2["hits"]])
    assert all(np.min(np.abs(ts - t)) < 0.012 for t, _ in events)


CKPT = Path.home() / ".cache" / "torch" / "hub" / "checkpoints" / "beat_this-final0.ckpt"


@pytest.mark.skipif(not CKPT.exists() or not rhythm.available().get("beatThis"), reason="Beat This! model not installed")
def test_beat_model_on_a_steady_song(monkeypatch, song120):
    """The real local model (no download: skipped unless its weights are already on this Mac)."""
    monkeypatch.setenv("STYLECUT_AUDIO_MODELS", "1")
    monkeypatch.setattr(rhythm, "available", lambda: {"beatThis": True, "demucs": False, "torch": True})
    rh = rhythm.analyze(song120, SR, None, None)
    assert rh["beatSource"].startswith("Beat This")
    b = np.asarray(rh["beatTimes"])
    assert abs(60 / np.median(np.diff(b)) - 120) < 1.0
    assert np.median(np.abs(((b - 0.0) / 0.5) - np.round(b / 0.5))) * 0.5 < 0.02   # on the 0.5 s grid


def test_words_line_up_with_the_singing():
    from stylecut import lyrics
    # a sung "syllable": a 300 Hz tone with a sharp start
    rng = np.random.default_rng(1)
    starts = [1.0, 1.45, 1.8, 2.6, 3.0]
    y = np.zeros(int(4.5 * SR))
    for s in starts:
        t = np.arange(int(0.3 * SR)) / SR
        i = int(s * SR)
        fade = np.minimum(1, (t[-1] - t) / 0.08)          # sung notes fade out, they don't stop dead
        y[i:i + len(t)] += 0.5 * np.sin(2 * np.pi * 300 * t) * np.minimum(1, t * 200) * np.exp(-t * 4) * fade
    y = (y + rng.normal(0, 1e-4, len(y))).astype(np.float32)
    on = rhythm.vocal_onsets(y)
    assert all(min(abs(o - s) for o in on) < 0.02 for s in starts)
    doc = {"lines": [{"start": 0.95, "end": 2.4, "text": "one two three", "words": []},
                     {"start": 2.5, "end": 4.0, "text": "four five",
                      "words": [{"text": "four", "start": 2.52, "end": None}, {"text": "five", "start": 3.09, "end": None}]}]}
    out = lyrics.refine_words(doc, on)
    w1 = out["lines"][0]["words"]
    assert [w["text"] for w in w1] == ["one", "two", "three"]
    assert all(abs(w["start"] - s) < 0.02 for w, s in zip(w1, starts[:3]))
    w2 = out["lines"][1]["words"]
    assert abs(w2[0]["start"] - 2.6) < 0.02 and abs(w2[1]["start"] - 3.0) < 0.02   # moved onto the singing
    assert all(w["end"] > w["start"] for l in out["lines"] for w in l["words"])
    assert out["wordTiming"]["placed"] == 3 and out["wordTiming"]["moved"] == 2
    assert doc["lines"][0]["words"] == []                                          # the input is not changed


def test_given_beats_outside_the_song_are_dropped(song120):
    beats = [-0.02] + list(np.arange(0.5, 40.0, 0.5))
    a = music.analyze(song120, SR, rhythm={"beatTimes": beats, "downbeatTimes": beats[1::4], "beatSource": "Beat This!"})
    assert min(a["beatTimes"]) >= 0 and a["sections"]
