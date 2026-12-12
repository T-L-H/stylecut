from stylecut import wordplan


def _lyr(lines):
    return {"lines": [{"words": [{"text": t, "start": s, "end": s + 0.2} for t, s in ws]} for ws in lines]}


MASTER = _lyr([[("I", 10.0), ("don't", 10.3), ("rock", 10.6), ("with", 10.9), ("you,", 11.0), ("okay", 11.4)],
               [("You", 13.0), ("make", 13.3), ("me", 13.6), ("hate", 13.9)]])
MUSIC = {"hits": [{"t": 12.0, "kind": "kick", "strength": 0.9}, {"t": 14.6, "kind": "kick", "strength": 0.9}]}


def _layers():
    words = [("I", 10.0, 10.3), ("DONT", 10.3, 10.6), ("ROCK", 10.6, 10.9), ("WIT U", 10.9, 11.4), ("OK", 11.4, 13.0),
             ("U", 13.0, 13.3), ("MAKE", 13.3, 13.6), ("ME", 13.6, 13.9), ("HATE", 13.9, 15.5)]
    out = [{"id": f"w{k}", "track": 1, "start": a, "end": b, "text": t} for k, (t, a, b) in enumerate(words)]
    out += [{"id": "e1", "track": 4, "start": 12.0, "end": 12.27, "text": "OK"},
            {"id": "e2", "track": 4, "start": 12.27, "end": 12.7, "text": None},
            {"id": "e3", "track": 4, "start": 14.6, "end": 14.87, "text": None},
            {"id": "t1", "track": 2, "start": 10.0, "end": 10.5, "text": "MAMA"}]
    return out


def test_rules_are_measured_from_the_master():
    r = wordplan.learn(_layers(), wordplan.sung_words(MASTER, 10, 16), MUSIC, 10.0)
    assert r["rule"] == "sung_words" and r["mainTrack"] == 1 and r["allCaps"]
    assert r["emphasis"]["line_last"][0]["from"] == "hit" and r["emphasis"]["line_last"][0]["kind"] == "kick"
    assert [f["text"] for f in r["fixed"]] == ["MAMA"]


def test_a_new_song_gets_its_own_number_of_words():
    r = wordplan.learn(_layers(), wordplan.sung_words(MASTER, 10, 16), MUSIC, 10.0)
    # more lines, sung fast in places: words closer than the creator's shortest word are not all shown
    new = _lyr([[("Yeah", 20.0), ("I'd", 20.05), ("rather", 20.1), ("be", 20.15), ("homeless", 20.6)],
                [("Sleeping", 21.5), ("on", 21.6), ("couches", 22.0)], [("calling", 23.0), ("you", 23.4), ("dumb", 23.8)]])
    music = {"hits": [{"t": 22.3, "kind": "kick", "strength": 0.9}]}
    out = wordplan.plan(r, wordplan.sung_words(new, 20, 26), music, 20.0, 26.0)
    words = [e["text"] for e in out["events"] if e["kind"] == "word"]
    assert "HOMELESS" in words and "COUCHES" in words and "DUMB" in words and "ON" not in words
    assert words.count("RATHER") == 1 and len(words) != 9
    emph = [e for e in out["events"] if e["kind"] == "emphasis"]
    assert emph and all(e["text"] == "COUCHES" for e in emph) and emph[0]["start"] >= 22.29
    assert [s["text"] for s in out["skipped"]] == ["HOMELESS", "DUMB"]       # no kick under them: no emphasis
    shown = [e for e in out["events"] if e["kind"] == "word"]
    assert all(e["end"] - e["start"] >= r["minDurSec"] - 1e-6 for e in shown[:-1])


def test_unclear_words_become_a_question():
    out = wordplan.plan({"rule": "ask", "why": "no on-screen word could be matched"}, [], None, 0, 10)
    assert out["questions"] and not [e for e in out["events"] if e["kind"] == "word"]


def test_the_plan_gets_one_layer_per_new_word():
    from stylecut import plan
    slot = lambda sid, tr, a, b, txt: {"slotId": sid, "role": "text", "trackKind": "video", "trackIndex": tr,
                                       "start": {"absSec": a}, "end": {"absSec": b}, "text": {"original": txt}}
    blue = {"slots": [slot("w0", 1, 0, 1, "OK"), slot("t1", 2, 0, 0.5, "MAMA")], "referenceSequenceId": "seq"}
    p = {"fps": 30, "warnings": [], "placements": [
        {"slotId": "w0", "role": "text", "trackKind": "video", "trackIndex": 1, "startSec": 0, "endSec": 1},
        {"slotId": "clip", "role": "performance", "trackKind": "video", "trackIndex": 0, "startSec": 0, "endSec": 9}]}
    words = {"rules": {"rule": "sung_words", "why": "x"}, "layers": ["w0", "t1"], "summary": {"words": 3},
             "events": [{"kind": "word", "text": "YEAH", "template": "w0", "seqStart": 0.0, "seqEnd": 0.5},
                        {"kind": "word", "text": "HOMELESS", "template": "w0", "seqStart": 0.5, "seqEnd": 1.0},
                        {"kind": "word", "text": "DUMB", "template": "w0", "seqStart": 1.0, "seqEnd": 2.0},
                        {"kind": "fixed", "text": "MAMA", "template": "t1", "seqStart": 0.0, "seqEnd": 0.5}]}
    out = plan.words_from_scratch(p, blue, words)
    texts = [q for q in out["placements"] if q["role"] == "text"]
    assert [q["slotId"] for q in texts if q["trackIndex"] == 1] == ["w0", "w0~1", "w0~2"]
    assert [q["text"]["text"] for q in texts if q["trackIndex"] == 1] == ["YEAH", "HOMELESS", "DUMB"]
    assert all(q["text"]["original"] == "OK" for q in texts if q["trackIndex"] == 1)
    assert [q["text"]["text"] for q in texts if q["trackIndex"] == 2] == ["MAMA"]
    assert any(q["role"] == "performance" for q in out["placements"])


def test_word_transitions_follow_the_place_in_the_line():
    # the creator puts a blur into each line's last word (and a zoom nowhere in particular): the new song gets the
    # blur into its own lines' last words, the one-off zoom is not a rule
    tr = [{"track": 1, "at": 11.4, "name": "Blur", "matchName": "B", "durationSec": 0.3, "alignment": 0.5},
          {"track": 1, "at": 13.9, "name": "Blur", "matchName": "B", "durationSec": 0.3, "alignment": 0.5},
          {"track": 1, "at": 10.6, "name": "Zoom", "matchName": "Z", "durationSec": 0.2, "alignment": 0.5}]
    r = wordplan.learn(_layers(), wordplan.sung_words(MASTER, 10, 16), MUSIC, 10.0, tr)
    assert list(r["transitions"]) == ["end0"] and r["transitions"]["end0"]["name"] == "Blur"
    new = _lyr([[("Calling", 20.0), ("you", 20.4), ("dumb", 20.8)], [("Eating", 22.0), ("off", 22.4), ("streets", 22.8)]])
    out = wordplan.plan(r, wordplan.sung_words(new, 20, 26), None, 20.0, 26.0)
    words = {e["start"]: e["text"] for e in out["events"] if e["kind"] == "word"}
    assert sorted(words[t["at"]] for t in out["transitions"]) == ["DUMB", "STREETS"]


def test_a_new_word_uses_the_creators_layer_of_a_similar_length():
    r = wordplan.learn(_layers(), wordplan.sung_words(MASTER, 10, 16), MUSIC, 10.0)
    new = _lyr([[("a", 20.0), ("homeless", 20.6), ("me", 21.2), ("x", 21.8)]])
    out = wordplan.plan(r, wordplan.sung_words(new, 20, 26), None, 20.0, 26.0)
    t = r["templateText"]
    got = {e["text"]: t[e["template"]] for e in out["events"] if e["kind"] == "word"}
    assert len(got["HOMELESS"]) >= 4 and len(got["A"]) <= 2


def test_no_words_warning_without_words_in_the_master():
    """Live Full Test (2026-12-12): an edit with no text on screen got "no on-screen word could be matched"."""
    from stylecut import plan
    p = {"placements": [], "warnings": []}
    ask = {"rules": {"rule": "ask", "why": "no on-screen word could be matched to a sung word"}, "events": []}
    assert plan.words_from_scratch(p, {"slots": [{"slotId": "v", "role": "performance"}]}, ask)["warnings"] == []
    p2 = plan.words_from_scratch({"placements": [], "warnings": []}, {"slots": [{"slotId": "t", "role": "text"}]}, ask)
    assert p2["warnings"] and p2["warnings"][0].startswith("Words: no on-screen word")
