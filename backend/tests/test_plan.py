

def test_whole_edit_background_spans_the_made_edit():
    from stylecut.plan import _whole_edit
    bp = {"slots": [{"sequenceId": "n", "start": {"absSec": 0.0}, "end": {"absSec": 23.8}},
                    {"sequenceId": "n", "start": {"absSec": 2.0}, "end": {"absSec": 3.0}}]}
    pls = [{"role": "performance", "trackKind": "video", "sequenceId": "n", "startSec": 0.0, "endSec": 23.8},
           {"role": "reused", "trackKind": "video", "sequenceId": "n", "startSec": 4.23, "endSec": 28.03,
            "refStartSec": 0.0, "refEndSec": 23.8, "sourceInSec": 0.0},
           {"role": "reused", "trackKind": "video", "sequenceId": "n", "startSec": 5.0, "endSec": 6.0,
            "refStartSec": 2.0, "refEndSec": 3.0, "sourceInSec": 0.0}]
    _whole_edit(pls, bp, 30)
    assert (pls[1]["startSec"], pls[1]["endSec"], pls[1]["sourceInSec"]) == (0.0, 23.8, 0.0)
    assert (pls[2]["startSec"], pls[2]["endSec"]) == (5.0, 6.0), "a short clip keeps its own timing"


def test_same_template_lines_are_lyrics():
    from stylecut.blueprint import lyric_siblings
    mk = lambda kind, name="Overshoot", reuse=None: {"sequenceId": "n", "trackKind": "video", "trackIndex": 1, "name": name,
                                                     "reuse": reuse, "text": {"kind": kind, "original": "Don't want to be"}}
    other = mk("static", name="Title"); other["trackIndex"] = 4
    sl = [mk("lyric_line"), mk("static"), mk("static", name="JUST DANCE template"), mk("static", reuse={"timing": "fixed"}), other]
    assert lyric_siblings(sl) == 2
    assert [x["text"]["kind"] for x in sl] == ["lyric_line", "lyric_line", "lyric_line", "static", "static"]


def test_premiere_messages_are_not_master_words():
    from stylecut.workflows import PREMIERE_UI_TEXT
    assert PREMIERE_UI_TEXT.search("aving Project: Full Test.prpr")
    assert not PREMIERE_UI_TEXT.search("WHAT'S GOING ON ON THE FLOOR??")
