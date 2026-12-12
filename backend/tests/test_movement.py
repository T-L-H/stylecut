"""Movements (movement.py) and edits anchored to them (anchors.py "move", plan.build_plan, keyframe warps)."""
import math

from test_generation import music_analysis, reference_sequence, world  # noqa: F401  (fixture)
from stylecut import anchors, mapping, movement, plan
from stylecut import blueprint as bp


# ------------------------------------------------------------------ synthetic tracks

def body(t, *, wl=(0.35, 0.6), wr=(0.65, 0.6), scale=1.0, nose_y=0.3):
    """A front-facing performer; wl / wr: their left / right wrist on screen (their left is on picture right)."""
    c = 0.5
    def p(x, y):
        return [c + (x - c) * scale, 0.5 + (y - 0.5) * scale, 0.9]
    return {"t": t, "body": {
        "nose": p(0.5, nose_y), "neck": p(0.5, 0.38), "root": p(0.5, 0.68),
        "lShoulder": p(0.6, 0.4), "rShoulder": p(0.4, 0.4), "lElbow": p(0.63, 0.5), "rElbow": p(0.37, 0.5),
        "lWrist": p(*wr), "rWrist": p(*wl), "lHip": p(0.56, 0.68), "rHip": p(0.44, 0.68)}}


def track(samples):
    return {"source": "apple_vision", "fps": 15, "samples": samples}


def times(n, fps=15):
    return [round(i / fps, 4) for i in range(n)]


def test_clap_is_found_where_the_hands_meet():
    S = []
    for t in times(45):
        # hands far apart, closing fast to meet at 1.5 s, then apart again
        d = min(0.3, abs(t - 1.5) * 0.6) if 1.0 < t < 2.0 else 0.3
        S.append(body(t, wl=(0.5 - d, 0.55), wr=(0.5 + d, 0.55)))
    ev = movement.detect(track(S))
    claps = [e for e in ev if e["type"] == "clap"]
    assert len(claps) == 1 and abs(claps[0]["t"] - 1.5) < 0.07


def test_hands_up_and_stepping_in():
    S = []
    for t in times(60):
        up = 1.0 <= t < 2.0
        scale = 1.0 if t < 2.5 else min(1.6, 1.0 + (t - 2.5) * 1.2)
        S.append(body(t, wl=(0.4, 0.15) if up else (0.35, 0.6), wr=(0.6, 0.15) if up else (0.65, 0.6), scale=scale))
    ev = movement.detect(track(S))
    kinds = {e["type"]: e for e in ev}
    assert "hands_up" in kinds and abs(kinds["hands_up"]["t"] - 1.0) < 0.1
    assert "step_in" in kinds and 2.4 < kinds["step_in"]["t"] < 3.2
    assert "step_out" not in kinds


def test_hand_shapes():
    def hand(ext):
        j = {"wrist": [0.5, 0.8, 1]}
        for i, f in enumerate(movement.FINGERS):
            x = 0.44 + 0.04 * i
            j[f + "PIP"] = [x, 0.7, 1]
            j[f + "Tip"] = [x, 0.6 if ext[i] else 0.76, 1]
        return j
    assert movement.hand_shape(hand([1, 1, 1, 1])) == "open_hand"
    assert movement.hand_shape(hand([0, 0, 0, 0])) == "fist"
    assert movement.hand_shape(hand([1, 0, 0, 0])) == "point"
    assert movement.hand_shape(hand([1, 1, 0, 0])) == "two_fingers"


def test_movements_in_song_time_and_what_they_react_to():
    doc = {"takeId": "t1", "movements": [{"type": "clap", "t": 3.05, "strength": 0.8, "says": "a clap"}]}
    music = {"beatTimes": [0.5 * i for i in range(20)], "downbeatTimes": [], "hits": [{"t": 0.9, "kind": "snare", "strength": 1.0}]}
    lyrics = {"lines": [{"words": [{"text": "go", "start": 0.85, "end": 1.2}]}]}
    ms = movement.in_song(doc, {"sync": {"appliedOffsetSec": -2.0}}, music, lyrics)
    assert ms[0]["songSec"] == 1.05 and ms[0]["takeT"] == 3.05
    assert ms[0]["reactsTo"]["word"] == "go"


# ------------------------------------------------------------------ anchors

def test_an_edit_on_a_move_and_nothing_musical_follows_the_move():
    moves = [{"type": "clap", "songSec": 1.23, "says": "a clap", "strength": 0.8}]
    m = anchors.measure(1.26, {"beatTimes": [0.0, 0.5, 1.0, 1.5], "downbeatTimes": [0.0]}, moves)
    assert m["move"]["type"] == "clap" and m["beat"] is None
    a = anchors.choose(m, "beat")
    assert a["type"] == "move" and abs(a["offsetSec"] - 0.03) < 1e-6
    assert anchors.describe(a) == "1 frame after a clap"
    # on a beat too: music wins unless the creator's edits follow their moves
    m2 = anchors.measure(1.5, {"beatTimes": [0.0, 0.5, 1.0, 1.5]}, [{"type": "clap", "songSec": 1.48, "says": "a clap"}])
    assert anchors.choose(m2, "beat")["type"] == "beat"
    a2 = anchors.choose(m2, "beat", moves="always")
    assert a2["type"] == "move" and a2["fallback"]["type"] == "beat"


def test_the_new_performance_decides_where_it_lands():
    tgt = {"beatTimes": [0.5 * i for i in range(40)], "downbeatTimes": [2.0 * i for i in range(10)]}
    a = {"type": "move", "move": {"type": "clap", "says": "a clap"}, "offsetSec": 0.033,
         "fallback": {"type": "beat", "offsetSec": 0.0}}
    new = [{"type": "clap", "songSec": 7.31, "says": "a clap"}, {"type": "clap", "songSec": 12.0, "says": "a clap"}]
    t, how, note = anchors.place(7.0, a, tgt, moves=new)
    assert abs(t - 7.343) < 1e-6 and how == "anchor_move_clap" and note is None
    # a related move (both hands) when the clap isn't there
    t, how, note = anchors.place(7.0, a, tgt, moves=[{"type": "hands_up", "songSec": 6.8, "says": "both hands up"}])
    assert abs(t - 6.833) < 1e-6 and "used both hands up instead" in note
    # nothing there: the beat, with a note (never a made-up move)
    t, how, note = anchors.place(7.1, a, tgt, moves=[{"type": "turn", "songSec": 7.2, "says": "a turn"}])
    assert t == 7.0 and how == "anchor_beat" and "not found near here" in note


def test_move_rule_from_the_master():
    only = {"move": {"type": "clap"}, "hit": None, "beat": None}
    both = {"move": {"type": "clap"}, "hit": None, "beat": {"kind": "beat"}}
    music = {"hit": None, "beat": {"kind": "beat"}}
    assert anchors.find_move_rule([only, only, both, both])["rule"] == "always"
    assert anchors.find_move_rule([only, only, both, music])["source"] == "ask"
    assert anchors.find_move_rule([music, music])["source"] == "no movements"
    rec = {"anchorRules": {"cut": {"rule": "beat", "source": "rule", "moves": anchors.find_move_rule([only, only, both, music])}}}
    q = anchors.open_questions(rec)
    assert [x["questionId"] for x in q] == ["anchor-moves-cut"] and {o["id"] for o in q[0]["options"]} == {"always", "free_only"}


def test_a_keyframe_on_a_move_follows_it_inside_the_clip():
    ref = [{"type": "clap", "songSec": 11.0, "says": "a clap"}]
    tgt = [{"type": "clap", "songSec": 21.6, "says": "a clap"}]
    # clip covers song 10-14 in the master and 20-24 in the new song; the zoom keyframe is 1.0 s in (on the clap)
    warp, notes = anchors.move_warp(ref, tgt, [1.0, 3.0], 10.0, 14.0, 20.0, 24.0)
    assert [1.0, 1.6] in warp and warp[0] == [0.0, 0.0] and warp[-1][0] == 4.0
    assert notes == []
    warp, notes = anchors.move_warp(ref, [], [1.0], 10.0, 14.0, 20.0, 24.0)
    assert warp is None and "not found in the new take" in notes[0]


def test_build_plan_lands_a_cut_on_the_same_move_in_the_new_take(world):
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music)
    tgt_music = music_analysis(150, [("verse", 6), ("chorus", 4), ("verse", 4)])
    chorus = [s for s in blue["slots"] if s["role"] == "performance"][1]
    m = mapping.auto_map(blue, p, s2["songId"])
    close2 = takes[(s2["songId"], angles[1]["angleId"])]["takeId"]
    anc = {chorus["slotId"]: {"start": {"type": "move", "move": {"type": "point", "direction": "up", "says": "pointing (up)"},
                                        "offsetSec": 0.0, "fallback": {"type": "downbeat", "offsetSec": 0.0}}}}
    moves = {close2: [{"type": "point", "direction": "up", "songSec": 9.85, "says": "pointing (up)"}]}
    pl = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music, anchors=anc, moves=moves)
    x = next(v for v in pl["placements"] if v["slotId"] == chorus["slotId"])
    # the chorus starts at song 9.6 in the new song; the point is at 9.85 in that take -> the cut follows the point
    assert abs(x["startSec"] - (2.0 + 9.85)) < 1 / 30 + 1e-6
    assert x["mappingMethod"].startswith("anchor_move_point")
    # lip-sync follows the new cut time (source in = song time - offset)
    assert abs(x["sourceInSec"] - (9.85 + 2.0)) < 1 / 30 + 1e-6
    # without the movement in that take: the bar start, and a note saying why
    pl = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music, anchors=anc, moves={close2: []})
    x = next(v for v in pl["placements"] if v["slotId"] == chorus["slotId"])
    assert abs(x["startSec"] - (2.0 + 9.6)) < 1 / 30 + 1e-6
    assert any("follows the music" in w for w in x["warnings"])
    assert math.isfinite(x["endSec"])
