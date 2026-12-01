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
