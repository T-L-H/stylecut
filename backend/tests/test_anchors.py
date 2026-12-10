"""anchors.py: what each cut is locked to, the edit-wide rule, the creator's exact offset kept in another song."""
from stylecut import anchors

FPS = 30.0


def music(beats, hits, downs=None, dur=60.0):
    return {"beatTimes": beats, "downbeatTimes": downs if downs is not None else beats[::4], "durationSec": dur,
            "hits": [{"t": t, "kind": k, "strength": 0.9} for t, k in hits]}


REF = music([i * 0.5 for i in range(100)],
            [(i * 0.5, "kick" if i % 2 == 0 else "snare") for i in range(100)] + [(10.25, "kick"), (12.75, "kick"), (14.25, "kick")])


def test_measure_keeps_the_exact_offset():
    m = anchors.measure(6.0 + 2 / FPS, REF)        # 2 frames after the kick on beat 12 (a bar start)
    assert m["hit"]["kind"] == "kick" and abs(m["hit"]["offsetSec"] - 2 / FPS) < 1e-3
    assert m["beat"]["kind"] == "downbeat" and abs(m["beat"]["offsetSec"] - 2 / FPS) < 1e-3
    a = anchors.choose(m, "hit")
    assert anchors.describe(a, FPS) == "2 frames after the kick"


def test_rule_drums_when_cuts_follow_syncopated_kicks():
    cuts = [10.25, 12.75, 14.25, 6.0]               # three off-beat kicks and one on the beat (both)
    r = anchors.find_rule([anchors.measure(t, REF) for t in cuts])
    assert r["rule"] == "hit" and r["source"] == "rule"
    beats_only = music([i * 0.5 for i in range(100)], [(i * 2.0, "kick") for i in range(25)])
    r2 = anchors.find_rule([anchors.measure(t, beats_only) for t in (0.5, 1.5, 2.5, 4.0)])
    assert r2["rule"] == "beat" and r2["source"] == "rule"
    r3 = anchors.find_rule([anchors.measure(t, REF) for t in (1.0, 2.0, 3.0)])  # every cut on a hit that is on a beat
    assert r3["source"] == "ask" and r3["rule"] == "beat"


def test_place_on_the_same_kind_of_hit_with_the_same_offset():
    tgt = music([0.3 + i * 0.4 for i in range(150)], [(0.3 + i * 0.4, "kick" if i % 2 == 0 else "snare") for i in range(150)])
    a = {"type": "hit", "kind": "snare", "offsetSec": 2 / FPS}
    t, how, note = anchors.place(5.0, a, tgt)       # mapping put it near 5.0; nearest snare there is 4.7 or 5.5
    assert how == "anchor_snare" and note is None
    assert any(abs(t - (h + 2 / FPS)) < 1e-9 for h in (4.7, 5.5))
    late = {"type": "beat", "offsetSec": -1 / FPS}  # a cut 1 frame BEFORE the beat stays 1 frame early
    t2, how2, _ = anchors.place(5.1, late, tgt)
    assert how2 == "anchor_beat" and abs(t2 - (5.1 - 1 / FPS)) < 1e-9
    nodrums = music([0.3 + i * 0.4 for i in range(150)], [])
    t3, how3, note3 = anchors.place(5.0, a, nodrums)
    assert how3 == "anchor_beat" and "no drum hit" in note3
    assert anchors.place(5.0, {"type": "free"}, tgt) == (5.0, None, None)


def test_time_warp_follows_the_beats_or_is_left_out():
    ref = music([i * 0.5 for i in range(40)], [])
    even = music([i * 0.4 for i in range(50)], [])
    assert anchors.time_warp(ref, even, 2.0, 4.0, 1.6, 3.2) is None   # same shape, just faster: scaling is exact
    uneven = music([0, 0.4, 0.8, 1.2, 1.6, 2.2, 2.4, 2.8, 3.2, 3.6], [])
    w = anchors.time_warp(ref, uneven, 2.0, 4.0, 1.6, 3.2)
    assert w and w[0] == [0.0, 0.0] and w[-1] == [2.0, 1.6]
    assert [0.5, 0.6] in w                          # the master's 2nd beat in the clip -> this song's 2nd beat


def test_annotate_record_and_questions():
    bp = {"fps": FPS, "slots": [
        {"slotId": f"s{i}", "role": "performance", "trackKind": "video", "start": {"songSec": t, "absSec": t},
         "end": {"songSec": t + 1, "absSec": t + 1}} for i, t in enumerate((1.0, 2.0, 3.0))]}
    rec = {"decisions": [{"kind": "cut", "slotId": f"s{i}", "decisionId": f"d{i}"} for i in range(3)]}
    anchors.annotate(rec, bp, REF)
    assert rec["anchorRules"]["cut"]["source"] == "ask"
    qs = anchors.open_questions(rec)
    assert len(qs) == 1 and {o["id"] for o in qs[0]["options"]} == {"hit", "beat"}
    rec2 = {"decisions": rec["decisions"]}
    anchors.annotate(rec2, bp, REF, previous_rules={"cut": {"rule": "hit", "source": "you"}})
    assert rec2["anchorRules"]["cut"] == {**rec2["anchorRules"]["cut"], "rule": "hit", "source": "you"}
    assert anchors.open_questions(rec2) == []
    assert anchors.slot_anchors(rec2)["s0"]["start"]["type"] == "hit"


def test_the_start_and_end_of_the_edit_are_not_anchored():
    from stylecut import anchors
    bp = {"fps": 30.0, "slots": [
        {"slotId": "a", "role": "performance", "trackKind": "video", "start": {"absSec": 0.0, "songSec": 16.0},
         "end": {"absSec": 13.0, "songSec": 29.0}},
        {"slotId": "b", "role": "performance", "trackKind": "video", "start": {"absSec": 4.1, "songSec": 20.1},
         "end": {"absSec": 13.0, "songSec": 29.0}},
        {"slotId": "t", "role": "text", "trackKind": "video", "start": {"absSec": 0.0, "songSec": 16.0},
         "end": {"absSec": 0.4, "songSec": 16.4}}]}
    ev = {(s["slotId"], e) for _, s, e, _ in anchors._events(bp)}
    assert ev == {("b", "start"), ("t", "end")}

