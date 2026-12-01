import numpy as np

from stylecut import calibration

SR = 22050


def clap(sr=SR, dur=0.04, seed=0):
    n = int(dur * sr)
    return np.random.default_rng(seed).normal(0, 0.8, n) * np.exp(-np.arange(n) / (0.006 * sr))


def test_clap_calibration_recovers_bluetooth_delay():
    true_total = 0.212          # real AirPods delay
    reported = 0.160            # what iOS reports
    sched, rec = 1001.0, 1000.0  # music scheduled 1 s after the first video frame
    rng = np.random.default_rng(3)
    y = rng.normal(0, 0.004, int(22 * SR)).astype(np.float32)
    # click k (song time k*1.0) is heard at host sched + k + true_total -> mic time sched + k + total - rec
    for k in range(0, 18):
        t = sched + k + true_total - rec + rng.normal(0, 0.006)   # human timing jitter
        i = int(t * SR)
        c = clap(seed=k)
        y[i:i + len(c)] += c.astype(np.float32)
    sync = {"playbackScheduledHostTime": sched, "recordingStartHostTime": rec, "playbackStartSongPositionSec": 0.0,
            "audioRoute": {"outputLatencySec": reported, "isBluetooth": True}}
    r = calibration.calibrate(y, sync)
    assert abs(r["totalLatencySec"] - true_total) < 0.012, r
    assert abs(r["calibrationLatencySec"] - (true_total - reported)) < 0.012
    assert r["confidence"] in ("high", "medium")


def test_too_few_claps():
    y = np.random.default_rng(0).normal(0, 0.004, 5 * SR).astype(np.float32)
    r = calibration.calibrate(y, {"playbackScheduledHostTime": 1.0, "recordingStartHostTime": 0.5,
                                  "audioRoute": {"outputLatencySec": 0.1}})
    assert r["confidence"] == "manual_review" and r["calibrationLatencySec"] is None
