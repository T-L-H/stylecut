from stylecut import impacts, wordplan


def _music(period, start, n, kick_off_bar=None):
    beats = [round(start + k * period, 4) for k in range(n)]
    hits = [{"t": t, "kind": "kick", "strength": 1.0} for t in (kick_off_bar or [])]
    return {"beatTimes": beats, "beatsPerBar": 4, "downbeatTimes": beats[0::4], "hits": hits}


# master: 67.6 BPM (0.889 s beats, 3.56 s bars); loud kicks between bar starts get no impact
REF = _music(0.889, 10.0, 40, kick_off_bar=[12.0, 15.5])
# new song: 155 BPM (0.387 s beats, 1.55 s bars), measured at the other tempo octave
TGT = _music(0.387, 20.0, 80)


def test_impacts_on_every_bar_start_are_a_bar_rule():
    times = [10.0 + 4 * 0.889 * k - 0.01 for k in (1, 2, 3)]
    r = impacts.learn(times, REF)
    assert r and r["everyBars"] == 1 and abs(r["offsetSec"] + 0.01) < 1e-3


def test_impacts_off_the_bar_start_are_not_a_bar_rule():
    assert impacts.learn([12.0, 15.5], REF) is None
    assert impacts.learn([10.0 + 3.556], REF) is None        # one impact is no rule


def test_the_new_song_gets_an_impact_on_its_bar_starts_at_the_masters_spacing():
    r = impacts.learn([10.0 + 4 * 0.889 * k for k in (1, 2, 3)], REF)
    got = impacts.place(r, TGT, [20.0 + 4 * 0.889 * k for k in (1, 2, 3)], 20.5, 33.0)
    bars = impacts.bar_starts(TGT)
    assert got and all(min(abs(g - b) for b in bars) < 1e-3 for g in got)
    # 3.56 s in the master -> every 2 bars (3.10 s) of the faster song, not every bar (1.55 s)
    assert all(abs((b - a) - 2 * 4 * 0.387) < 1e-3 for a, b in zip(got, got[1:]))
    assert len(got) == 4


def test_bar_phase_is_read_near_the_edit():
    m = _music(0.5, 0.0, 64)
    m["downbeatTimes"] = [0.0, 2.0, 4.0] + [24.5, 26.5, 28.5]      # the tracker dropped a beat at 20 s
    assert 24.5 in impacts.bar_starts(m, (24.0, 30.0)) and 24.0 not in impacts.bar_starts(m, (24.0, 30.0))


def test_emphasis_stacks_on_bar_starts_follow_the_new_songs_bars():
    bar = 4 * 0.889
    words = [("I", 10.0), ("rock", 10.9), ("with", 11.8), ("you", 12.7), ("okay", 13.6), ("make", 14.5), ("me", 15.4),
             ("hate", 16.3), ("you", 17.2), ("break", 18.1), ("it", 19.0), ("down", 19.9)]
    lyr = {"lines": [{"words": [{"text": t, "start": s, "end": s + 0.3} for t, s in words]}]}
    layers = [{"id": f"w{k}", "track": 1, "start": s, "end": (words[k + 1][1] if k + 1 < len(words) else 21.0),
               "text": t.upper()} for k, (t, s) in enumerate(words)]
    for k in (1, 2, 3):        # a copy on each bar start and another 0.27 s later, on two tracks
        b = 10.0 + k * bar
        layers += [{"id": f"a{k}", "track": 4, "start": b, "end": b + 0.27, "text": None},
                   {"id": f"b{k}", "track": 4, "start": b + 0.27, "end": b + 0.7, "text": None}]
    r = wordplan.learn(layers, wordplan.sung_words(lyr, 10, 21), REF, 10.0)
    assert r["emphasisGrid"]["everyBars"] == 1 and len(r["emphasisGrid"]["stack"]) == 2
    new = {"lines": [{"words": [{"text": f"w{k}", "start": 20.0 + 0.6 * k, "end": 20.3 + 0.6 * k} for k in range(18)]}]}
    out = wordplan.plan(r, wordplan.sung_words(new, 20, 31), TGT, 20.0, 31.0)
    emph = [e for e in out["events"] if e["kind"] == "emphasis"]
    firsts = [e["start"] for e in emph if e["template"] == "a1"]
    bars = impacts.bar_starts(TGT)
    assert len(firsts) >= 2 and all(min(abs(f - b) for b in bars) < 0.02 for f in firsts)
    assert not out["skipped"]
