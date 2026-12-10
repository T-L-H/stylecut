import os

import numpy as np
import pytest

# Local audio models (rhythm.py: Beat This!, Demucs) are off in tests unless a test turns them on itself.
os.environ.setdefault("STYLECUT_AUDIO_MODELS", "0")

SR = 22050


def tone_burst(freq, dur, sr=SR, amp=0.6):
    t = np.arange(int(dur * sr)) / sr
    env = np.exp(-t * 18)
    return amp * env * np.sin(2 * np.pi * freq * t)


def synth_song(bpm=120.0, bars=32, sr=SR, seed=0, sections=None):
    """Drum-like track: accented downbeat (low thump) every 4 beats, hats on beats.
    sections: list of (n_bars, timbre_freq) to create repeating structure."""
    rng = np.random.default_rng(seed)
    beat = 60.0 / bpm
    sections = sections or [(bars, 440.0)]
    total_bars = sum(n for n, _ in sections)
    y = np.zeros(int((total_bars * 4 * beat + 1.0) * sr), dtype=np.float32)
    bar_i = 0
    for n_bars, freq in sections:
        # per-section melody (same section timbre -> same melody, so repeats are real repeats)
        mel = np.random.default_rng(int(freq)).choice([1.0, 1.125, 1.25, 1.333, 1.5, 1.667], size=(n_bars, 4))
        for b in range(n_bars):
            for k in range(4):
                t0 = (bar_i * 4 + k) * beat
                i0 = int(t0 * sr)
                hit = tone_burst(60 if k == 0 else 2000, 0.15, sr, amp=0.9 if k == 0 else 0.3)
                y[i0:i0 + len(hit)] += hit[: len(y) - i0]
                pad = tone_burst(freq * mel[b, k], beat * 0.9, sr, amp=0.25)
                y[i0:i0 + len(pad)] += pad[: len(y) - i0]
            bar_i += 1
    y += rng.normal(0, 0.003, len(y)).astype(np.float32)
    return y.astype(np.float32)


@pytest.fixture
def song120():
    return synth_song(120.0, 24)
