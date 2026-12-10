import json

from stylecut import lyrics

LRC = """[ar:Someone]
[00:10.00]We run through the city lights
[00:14.50]Never looking back tonight
[00:19.00]<00:19.00>Hold <00:19.60>on <00:20.10>forever
"""


def test_parse_lrc_lines_and_words():
    d = lyrics.parse_lrc(LRC, duration=30)
    assert [l["text"] for l in d["lines"]] == ["We run through the city lights", "Never looking back tonight", "Hold on forever"]
    assert d["lines"][0]["end"] == 14.5
    assert [w["start"] for w in d["lines"][2]["words"]] == [19.0, 19.6, 20.1]
    assert d["lines"][2]["words"][-1]["end"] == 27.0  # capped at start + 8 s


def test_align_lyrics_to_noisy_transcript():
    text = "We run through the city lights\nNever looking back tonight"
    # singing transcripts misrecognise words: "threw", "citi", missing "never"
    words = [{"text": w, "start": t, "end": None} for w, t in
             [("we", 10.0), ("run", 10.4), ("threw", 10.8), ("the", 11.2), ("citi", 11.5), ("lights", 12.0),
              ("looking", 15.0), ("back", 15.5), ("tonight", 16.0)]]
    d = lyrics.align(text, words, duration=20)
    l0, l1 = d["lines"]
    assert l0["start"] == 10.0 and l0["confidence"] == "medium"   # 4/6 matched
    assert abs(l1["start"] - 14.25) < 0.8                         # "Never" interpolated before "looking"
    assert l1["words"][1]["start"] == 15.0


def test_transcript_json_formats():
    js = json.dumps({"segments": [{"words": [{"text": "hello", "start": 1000, "duration": 300},
                                             {"text": "world", "start": 21500, "duration": 400}]}]})
    w = lyrics.parse_transcript_json(js)
    assert [x["start"] for x in w] == [1.0, 21.5] and w[0]["end"] == 1.3   # ms detected
    d = lyrics.from_transcript_only(w, duration=30)
    assert len(d["lines"]) == 2 and d["lines"][0]["confidence"] == "low"


def test_classify_and_replace():
    ref = lyrics.parse_lrc(LRC, duration=30)
    tgt = lyrics.parse_lrc("[00:12.00]Dancing in the pouring rain\n[00:16.00]Falling into you again\n", duration=25)
    line = lyrics.classify("WE RUN THROUGH THE CITY LIGHTS", 10.0, ref, "City Song")
    assert line["kind"] == "lyric_line" and line["lyricSynced"] and line["allCaps"]
    r = lyrics.replacement(line, 12.1, tgt, "Rain Song")
    assert r["text"] == "DANCING IN THE POURING RAIN" and r["start"] == 12.0 and r["end"] == 16.0
    last = lyrics.classify("lights", 12.0, ref, "City Song")
    assert last["kind"] == "lyric_words" and last["fromEnd"] == 0
    assert lyrics.replacement(last, 13.0, tgt, "Rain Song")["text"] == "rain"
    assert lyrics.classify("City Song", 3.0, ref, "City Song")["kind"] == "song_title"
    assert lyrics.replacement({"kind": "song_title", "original": "CITY SONG"}, 3.0, tgt, "Rain Song")["text"] == "RAIN SONG"
    st = lyrics.classify("@myartistname", 11.0, ref, "City Song")
    assert st["kind"] == "static" and lyrics.replacement(st, 0, tgt, "x")["text"] == "@myartistname"
    none = lyrics.replacement(line, 1.0, tgt, "Rain Song")
    assert none["confidence"] == "manual_review"


def test_misheard_first_word_after_instrumental_gap():
    words = [{"text": w, "start": t, "end": None} for w, t in
             [("other", 0.2), ("verse", 0.7), ("dansing", 9.7), ("in", 10.2), ("the", 10.5), ("pouring", 10.9), ("rain", 11.6)]]
    d = lyrics.align("Other verse\nDancing in the pouring rain", words, duration=20)
    assert d["lines"][1]["start"] == 9.7          # misheard word takes the transcript word's time
    words2 = [w for w in words if w["text"] != "dansing"]   # transcript missed the word completely
    d2 = lyrics.align("Other verse\nDancing in the pouring rain", words2, duration=20)
    assert abs(d2["lines"][1]["start"] - 9.9) < 1e-6   # tight before "in", not halfway across the gap


def test_time_units_detected_against_song_duration():
    words = [{"text": "a", "start": 9700, "duration": 300}, {"text": "b", "start": 15000, "duration": 300}]
    js = json.dumps({"words": words})
    assert [w["start"] for w in lyrics.parse_transcript_json(js, duration=22.4)] == [9.7, 15.0]      # ms
    js_s = json.dumps({"words": [{"text": "a", "start": 9.7, "duration": 0.3}]})
    assert lyrics.parse_transcript_json(js_s, duration=22.4)[0]["start"] == 9.7                      # seconds
    js_t = json.dumps({"words": [{"text": "a", "start": 9.7 * 254016000000}]})
    assert abs(lyrics.parse_transcript_json(js_t, duration=22.4)[0]["start"] - 9.7) < 1e-9          # ticks
    assert [w["start"] for w in lyrics.parse_transcript_json(js)] == [9.7, 15.0]                     # no duration: word length


def test_empty_premiere_transcript_keeps_existing_lyrics(tmp_path):
    # live 27.0: music without vocals exports {"language":"und-zz","segments":[],"speakers":[]}
    import pytest
    from stylecut import workflows
    from stylecut.production import Production
    p = Production.create("T")
    s = p.add_song("S")
    p.ensure_folders(tmp_path)
    p.save(tmp_path)
    with pytest.raises(ValueError, match="no words"):
        workflows.set_lyrics({"productionDir": str(tmp_path), "songId": s["songId"], "lyricsText": "a line",
                              "transcriptJson": '{"language":"und-zz","segments":[],"speakers":[]}'})
    assert not (tmp_path / "Metadata" / "Lyrics" / f"{s['songId']}.json").exists()


def test_your_word_pick_is_used_in_the_plan_text():
    """plan.build_plan(word_choices=...) overrides the master's position for a "some words" text."""
    tgt = lyrics.parse_lrc("[00:12.00]Dancing in the pouring rain\n", duration=25)
    role = {"kind": "lyric_words", "original": "lights", "wordStart": 5, "wordCount": 1, "fromEnd": 0}
    assert lyrics.replacement(role, 13.0, tgt, "x")["text"] == "rain"                     # same place: last word
    picked = {**role, "wordStart": 3, "wordCount": 1, "fromEnd": 10 ** 6}               # what plan.py does
    assert lyrics.replacement(picked, 13.0, tgt, "x")["text"] == "pouring"
