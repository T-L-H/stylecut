import numpy as np

from stylecut import music, sync
from conftest import SR, synth_song


def test_tempo_beats_downbeats(song120):
    a = music.analyze(song120, SR)
    bpm = a["tempoBpm"]
    assert min(abs(bpm - 120), abs(bpm - 60), abs(bpm - 240)) < 3, bpm
    beats = np.array(a["beatTimes"])
    period = np.median(np.diff(beats))
    assert abs(period - 0.5) < 0.03 or abs(period - 1.0) < 0.06
    # downbeats should land on bar starts (multiples of 2.0 s), within 60 ms
    db = np.array(a["downbeatTimes"])
    assert len(db) > 4
    assert np.median(np.abs(((db + 1.0) % 2.0) - 1.0)) < 0.06
    assert {c["relation"] for c in a["tempoCandidates"]} == {"detected", "half_time", "double_time"}
    assert a["estimates"] is True


def test_sections_repeat_structure():
    y = synth_song(120.0, sections=[(8, 300.0), (8, 900.0), (8, 300.0), (8, 900.0)])
    a = music.analyze(y, SR, n_sections=4)
    secs = a["sections"]
    assert len(secs) >= 3
    # sections starting near 0s and 32s should share a cluster (same timbre)
    def at(t):
        return next(s for s in secs if s["startSec"] - 1 <= t < s["endSec"])
    assert at(1)["cluster"] == at(33)["cluster"]
    assert at(17)["cluster"] == at(49)["cluster"]
    assert at(1)["cluster"] != at(17)["cluster"]


def test_corrections():
    a = {"beatTimes": [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0], "downbeatTimes": [0.5, 2.5], "beatsPerBar": 4,
         "manualCorrections": {}, "sections": []}
    b = music.apply_corrections(a, {"downbeatPhase": 1, "sections": [{"startSec": 0, "endSec": 4, "cluster": "A", "label": "chorus"}]})
    assert b["downbeatTimes"] == [1.0, 3.0]
    assert b["sections"][0]["labelSource"] == "user"


def _room(y, delay_sec, snr_db=25.0, seed=1):
    """Realistic phone-in-a-room capture: delay, ~0.4 s reverb tail, high-pass tilt, noise."""
    from scipy import signal as sg
    rng = np.random.default_rng(seed)
    pad = np.zeros(int(abs(delay_sec) * SR), dtype=np.float32)
    out = np.concatenate([pad, y]) if delay_sec > 0 else y[int(-delay_sec * SR):]
    n = int(0.4 * SR)
    ir = rng.normal(0, 1, n) * np.exp(-np.arange(n) / (0.07 * SR))
    ir[0] = 8.0  # direct path
    out = sg.fftconvolve(out, ir / np.abs(ir).sum() * 4)[: len(out)]
    b, a = sg.butter(2, 150 / (SR / 2), "highpass")  # phone mic loses low end
    out = sg.lfilter(b, a, out)
    p_sig = np.mean(out ** 2)
    out = out + rng.normal(0, np.sqrt(p_sig / 10 ** (snr_db / 10)), len(out))
    return out.astype(np.float32)


def test_offset_recording_started_before_song():
    song = synth_song(118.0, 24, seed=3)
    mic = _room(song, 2.37)  # song starts 2.37 s into the video -> offset -2.37
    est = sync.estimate_offset(song, mic, SR)
    assert abs(est["offsetSec"] - (-2.37)) < 0.02, est
    assert est["confidence"] in ("high", "medium")


def test_offset_recording_started_mid_song():
    song = synth_song(126.0, 24, seed=4)
    mic = _room(song, -5.1)  # video starts 5.1 s into the song
    est = sync.estimate_offset(song, mic, SR)
    assert abs(est["offsetSec"] - 5.1) < 0.02, est


def test_silent_mic_is_flagged():
    song = synth_song(120.0, 16, seed=5)
    mic = np.random.default_rng(0).normal(0, 0.02, len(song)).astype(np.float32)
    est = sync.estimate_offset(song, mic, SR)
    assert est["confidence"] in ("low", "manual_review")
    assert est["warnings"]


def test_decide_rules():
    meta = {"playbackScheduledHostTime": 100.0, "recordingStartHostTime": 99.0, "playbackStartSongPositionSec": 0.0,
            "audioRoute": {"outputLatencySec": 0.2, "isBluetooth": True}, "calibrationLatencySec": 0.0}
    assert abs(sync.metadata_offset(meta) - (-1.2)) < 1e-9
    good = {"offsetSec": -1.21, "confidence": "high"}
    d = sync.decide(meta, good)
    assert d["appliedSource"] == "signal_analysis" and not d["needsReview"]
    bad = {"offsetSec": -0.9, "confidence": "high"}
    d = sync.decide(meta, bad)
    assert d["appliedOffsetSec"] is None and d["needsReview"]  # disagreement is never silently applied
    d = sync.decide({**meta, "calibrationLatencySec": None}, None)
    assert d["appliedSource"] == "metadata" and d["confidence"] == "low" and d["needsReview"]
    d = sync.decide({**meta, "manualOffsetSec": -1.0}, bad)
    assert d["appliedSource"] == "manual" and d["appliedOffsetSec"] == -1.0


def test_remote_takes_without_a_song_track_are_placed_from_the_scheduled_song_start():
    """New Remote takes carry only camera + mic (what goes to Photos); the song started exactly at its scheduled
    host time, so the clocks are applied directly, even with uncalibrated AirPods and a mic that hears the room."""
    meta = {"playbackScheduledHostTime": 100.0, "recordingStartHostTime": 99.0, "playbackStartSongPositionSec": 30.0,
            "audioRoute": {"outputLatencySec": 0.2, "isBluetooth": True}, "scheduledPlayback": True}
    d = sync.decide(meta, None)
    assert d["appliedSource"] == "metadata" and d["confidence"] == "high" and not d["needsReview"], d
    assert abs(d["appliedOffsetSec"] - 28.8) < 1e-9          # part of the song: starts at 30 s, heard 1.2 s in
    d = sync.decide(meta, {"offsetSec": 28.5, "confidence": "medium"})   # mic picked up something else
    assert d["appliedOffsetSec"] == 28.8 and any("differs" in r for r in d["reasons"])
    d = sync.decide({**meta, "interruptions": [{"kind": "route_change"}]}, None)
    assert d["needsReview"] and d["confidence"] == "medium"
    d = sync.decide({**meta, "manualOffsetSec": 29.0}, None)
    assert d["appliedSource"] == "manual"


def test_correcting_one_label_keeps_other_sources():
    from stylecut.music import apply_corrections, refine_tempo
    import numpy as np
    a = {"sections": [{"startSec": 0, "endSec": 4, "label": "chorus", "labelSource": "estimate"},
                      {"startSec": 4, "endSec": 8, "label": "verse", "labelSource": "estimate"}]}
    secs = [dict(a["sections"][0], label="verse", labelSource="user"), a["sections"][1]]
    out = apply_corrections(a, {"sections": secs})
    assert [s["labelSource"] for s in out["sections"]] == ["user", "estimate"]
    # tempo from a steady, frame-quantised beat grid at 120 bpm (one skipped beat)
    beats = np.round(np.delete(np.arange(40) * 0.5 + 1.0, 17) / 0.0232) * 0.0232
    assert abs(refine_tempo(117.45, beats) - 120) < 0.3
