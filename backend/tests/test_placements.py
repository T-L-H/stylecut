"""Where the creator wants things, answered on the phone (placements.py)."""
from stylecut import impacts, placements, wordplan

from test_impacts import REF, TGT
from test_wordplan import MASTER, MUSIC, _layers, _lyr


def test_a_tap_snaps_to_the_nearest_beat_with_the_masters_offset(tmp_path):
    t, how = placements.snap(20.0 + 3 * 0.387 + 0.09, TGT, offset=-0.007)
    assert how == "beat" and abs(t - (20.0 + 3 * 0.387 - 0.007)) < 1e-6
    assert placements.snap(5.0, None) == (5.0, "as tapped")
    got = placements.save_impact(tmp_path, "s1", "emphasis", [21.20, 21.21, 23.5], TGT, -0.007)
    # two taps on the same beat are one; each lands on a beat
    beats = TGT["beatTimes"]
    assert len(got["times"]) == 2 and all(min(abs(x + 0.007 - b) for b in beats) < 1e-6 for x in got["times"])
    assert placements.impact_times(placements.load(tmp_path, "s1"), "emphasis") == got["times"]


def test_picked_words_are_exactly_the_words_shown_with_the_creators_text(tmp_path):
    rules = wordplan.learn(_layers(), wordplan.sung_words(MASTER, 10, 16), MUSIC, 10.0)
    new = _lyr([[("Yeah", 20.0), ("I'd", 20.05), ("rather", 20.1), ("be", 20.15), ("homeless", 20.6)],
                [("Sleeping", 21.5), ("on", 21.6), ("couches", 22.0)]])
    sung = wordplan.sung_words(new, 20, 26)
    placements.save_words(tmp_path, "s1", [{"start": 20.05, "text": "I'D", "on": True}, {"start": 20.1, "text": "RATHER", "on": True},
                                           {"start": 20.6, "text": "HOMELESS", "on": False}, {"start": 22.0, "text": "COUCH", "on": True}])
    picked = placements.picked_words(placements.load(tmp_path, "s1"))
    out = wordplan.plan(rules, sung, None, 20.0, 26.0, picked=picked)
    words = [e["text"] for e in out["events"] if e["kind"] == "word"]
    # 0.05 s apart (closer than the creator's shortest word) and still both shown: the creator picked them
    assert words == ["I'D", "RATHER", "COUCH"]


def test_tapped_impacts_replace_the_bar_rule():
    bar = 4 * 0.889
    words = [("w%d" % k, 10.0 + 0.9 * k) for k in range(12)]
    lyr = {"lines": [{"words": [{"text": t, "start": s, "end": s + 0.3} for t, s in words]}]}
    layers = [{"id": f"w{k}", "track": 1, "start": s, "end": (words[k + 1][1] if k + 1 < len(words) else 21.0),
               "text": t.upper()} for k, (t, s) in enumerate(words)]
    for k in (1, 2, 3):
        b = 10.0 + k * bar
        layers += [{"id": f"a{k}", "track": 4, "start": b, "end": b + 0.27, "text": None},
                   {"id": f"b{k}", "track": 4, "start": b + 0.27, "end": b + 0.7, "text": None}]
    r = wordplan.learn(layers, wordplan.sung_words(lyr, 10, 21), REF, 10.0)
    new = {"lines": [{"words": [{"text": f"w{k}", "start": 20.0 + 0.6 * k, "end": 20.3 + 0.6 * k} for k in range(18)]}]}
    out = wordplan.plan(r, wordplan.sung_words(new, 20, 31), TGT, 20.0, 31.0, emphasis_times=[22.322, 27.0])
    firsts = [e["start"] for e in out["events"] if e["kind"] == "emphasis" and e["template"] == "a1"]
    assert firsts == [22.322, 27.0]
    # an empty answer means no impact at all
    none = wordplan.plan(r, wordplan.sung_words(new, 20, 31), TGT, 20.0, 31.0, emphasis_times=[])
    assert not [e for e in none["events"] if e["kind"] == "emphasis" and e.get("anchoredTo") == "bar start"]


def test_retyped_and_added_words_fix_the_songs_lyrics(tmp_path):
    from stylecut.util import atomic_write_json, read_json
    lp = tmp_path / "Metadata" / "Lyrics" / "s1.json"
    atomic_write_json(lp, {"lines": [{"text": "get me any courage", "words": [
        {"text": "get", "start": 1.0, "end": 1.2}, {"text": "me", "start": 1.2, "end": 1.4},
        {"text": "any", "start": 1.4, "end": 1.6}, {"text": "courage", "start": 1.6, "end": 2.0}]}]})
    r = placements.save_words(tmp_path, "s1", [{"start": 1.4, "text": "IN", "on": False}, {"start": 1.6, "text": "CARDS", "on": True},
                                               {"start": 1.0, "text": "GET", "on": False},
                                               {"start": 2.1, "text": "NOW", "on": True, "added": True}])
    assert r["lyrics"] == {"fixed": 2, "added": 1}
    line = read_json(lp)["lines"][0]
    assert line["text"] == "get me in cards now" and line["words"][2]["heard"] == "any"
    assert [w["text"] for w in r["picked"]] == ["CARDS", "NOW"]


def test_the_sketch_draws_words_impact_copies_and_sounds_from_the_plan_only():
    from stylecut import draft
    def tx(track, a, b, text, how="words_from_scratch:word"):
        return {"role": "text", "trackKind": "video", "trackIndex": track, "startSec": a, "endSec": b, "disabled": False,
                "text": {"text": text}, "mappingMethod": how}
    plan = {"placements": [tx(1, 10.0, 10.4, "I'D"), tx(1, 10.4, 10.8, "RATHER"), tx(1, 11.0, 11.3, "BE"),
                           tx(4, 10.4, 10.7, "RATHER", "strict"), tx(6, 10.4, 10.7, "RATHER", "strict"),
                           {"role": "unmapped", "trackKind": "audio", "trackIndex": 2, "startSec": 10.4, "endSec": 10.8,
                            "name": "Swoosh.wav", "disabled": False},
                           tx(1, 30.0, 30.5, "LATER")]}
    m = draft.sketch_marks(plan, 10.0, 20.0)
    assert [w["text"] for w in m["words"]] == ["I'D", "RATHER", "BE"]
    # the master stacks the same word on two tracks: one impact copy is drawn, not two
    assert [(h["start"], h["text"]) for h in m["hits"]] == [(0.4, "RATHER")]
    assert [(s["start"], s["name"]) for s in m["sounds"]] == [(0.4, "Swoosh.wav")]


def test_a_fix_note_only_moves_the_creators_own_impacts_and_words():
    from stylecut.workflows import _apply_fix
    state = {"fromSec": 16.0, "toSec": 29.0, "questions": [
        {"mode": "points", "key": "emphasis", "marks": [{"t": 18.0}]},
        {"mode": "words", "key": "words", "marks": [{"t": 16.5, "text": "I'D", "on": True}, {"t": 17.0, "text": "RATHER", "on": False}]}]}
    raw = {"understood": True, "reply": "Moved it later and showed RATHER.",
           "impacts": [{"key": "emphasis", "times": [20.0, 40.0]}, {"key": "glow", "times": [18.0]}],
           "words": [{"start": 17.02, "text": "RATHER", "on": True}]}
    fix = _apply_fix(raw, state)
    # times outside the song part and keys the creator never used (a new "glow") are dropped
    assert fix["impacts"] == {"emphasis": [20.0]}
    assert fix["words"] == [{"start": 16.5, "text": "I'D", "on": True}, {"start": 17.0, "text": "RATHER", "on": True}]
    nothing = _apply_fix({"understood": True, "reply": "", "impacts": [{"key": "glow", "times": [18.0]}]}, state)
    assert not nothing["understood"]
    assert not _apply_fix({"understood": False, "reply": "Your edit has no glow."}, state)["understood"]


def test_clip_reuse_answers_become_mapping_overrides(tmp_path):
    placements.reuse_save(tmp_path, "s1", "clip-a", "exclude", name="snap.mp4")
    placements.reuse_save(tmp_path, "s1", "clip-b", "take", "take-9")
    placements.reuse_save(tmp_path, "s1", "clip-c", "same")
    ov = placements.reuse_overrides(placements.reuse_load(tmp_path, "s1"))
    assert ov == {"clip-a": {"exclude": True}, "clip-b": {"takeId": "take-9", "songLocked": True}}
    blue = {"slots": [{"slotId": "v", "trackKind": "video", "role": "unmapped", "mediaPath": "/x/snap.mp4"},
                      {"slotId": "logo", "trackKind": "video", "role": "unmapped", "mediaPath": "/x/logo.png"},
                      {"slotId": "sfx", "trackKind": "audio", "role": "unmapped", "mediaPath": "/x/s.wav"},
                      {"slotId": "p", "trackKind": "video", "role": "performance"}]}
    # only moving footage that is not from the shoot is asked about (not stills, sounds or the performance)
    assert [s["slotId"] for s in placements.reuse_slots(blue)] == ["v"]


def test_every_object_in_an_ai_schema_is_closed():
    from stylecut.reasoning import strict_schema
    s = strict_schema({"type": "object", "properties": {"a": {"type": "array", "items": {"type": "object", "properties": {"x": {"type": "number"}}}}}})
    assert s["additionalProperties"] is False and s["properties"]["a"]["items"]["additionalProperties"] is False
