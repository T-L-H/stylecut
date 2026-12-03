"""Learning Session capture: raw Bridge input → named actions → linked to the snapshot changes they made."""
import json

from helpers import MOTION, OPACITY, clip, effect, sequence, snapshot
from stylecut import capture, learning

SEQ = "seq-1"


def t(sec):
    return f"2026-12-02T10:{int(sec // 60):02d}:{sec % 60:06.3f}Z"


def clips(blur=False, end=4.0):
    a = clip(0, 0, end, 10, "/p/t1.mov")
    if blur:
        a["components"] = [MOTION(), OPACITY(), effect(2, "AE.ADBE Gaussian Blur 2", amount=12.0)]
    return [a, clip(0, 4, 8, 3, "/p/t2.mov")]


def row(sec, typ, **kw):
    return {"t": t(sec), "seg": 1, "tSeg": sec, "type": typ, **kw}


def session_rows():
    return [
        row(1.0, "segment_start", video="screen-001.mov"),
        row(2.0, "key", key=" ", keyCode=49, mods=[]),                                   # play: navigation
        row(5.0, "mouse_down", x=100, y=500, clicks=1, mods=[], element={"role": "AXUnknown", "desc": "TopLevelWindow"},
            context={"panel": "Effects", "near": "Gaussian Blur"}),
        row(5.4, "drag", x=300, y=600), row(6.0, "drag", x=600, y=650),
        row(6.5, "mouse_up", x=600, y=650),
        row(12.0, "mouse_down", x=700, y=640, clicks=1, mods=[], element={}, context={"panel": "Timeline"}),
        row(12.3, "drag", x=690, y=640),
        row(12.8, "mouse_up", x=680, y=640),
        row(30.0, "mouse_down", x=200, y=10, clicks=1, mods=[],
            element={"role": "AXMenuItem", "title": "Speed/Duration...", "ancestors": ["AXMenu", "AXMenuBarItem:Clip", "AXMenuBar"]}),
        row(30.1, "mouse_up", x=200, y=10),
        row(40.0, "key", key="t", keyCode=17, mods=[]),                                  # Type tool
        row(41.0, "mouse_down", x=520, y=240, clicks=3, mods=[], element={}, context={"panel": "Program"}),
        row(41.1, "mouse_up", x=520, y=240),
        row(42.0, "key", key="Y", keyCode=16, mods=["shift"]),
        row(42.2, "key", key="E", keyCode=14, mods=["shift"]),
        row(42.4, "key", key="S", keyCode=1, mods=["shift"]),
        row(43.0, "key", key="z", keyCode=6, mods=["cmd"]),
    ]


def build():
    s0 = snapshot(t(0), [sequence(SEQ, clips(), [])], "session_start")
    s1 = snapshot(t(9), [sequence(SEQ, clips(blur=True), [])], "event")          # blur added
    s2 = snapshot(t(15), [sequence(SEQ, clips(blur=True, end=3.5), [])], "event")  # clip 1 trimmed
    s3 = snapshot(t(60), [sequence(SEQ, clips(blur=True, end=3.5), [])], "session_stop")
    events = [{"eventId": "e1", "timestamp": t(7.0), "eventType": "premiere.TRACK_CHANGED"},
              {"eventId": "e2", "timestamp": t(13.0), "eventType": "premiere.TRACK_CHANGED"}]
    session = {"sessionId": "s", "referenceSequenceId": SEQ}
    return session, [s0, s1, s2, s3], events


def test_actions_are_named():
    acts = capture.actions(session_rows())
    labels = [(a["kind"], a["label"]) for a in acts]
    assert ("navigation", "space") in labels
    assert ("drag", "drag in Effects on “Gaussian Blur”") in labels
    assert ("drag", "drag in Timeline") in labels
    assert ("menu", "Clip › Speed/Duration...") in labels
    assert ("tool", "Type tool") in labels
    assert ("click", "triple-click in Program") in labels
    assert ("typing", "typed “YES”") in labels
    assert ("shortcut", "Undo") in labels


def test_changes_link_to_the_actions_that_made_them(tmp_path):
    session, snaps, events = build()
    result = learning.analyze_session(session, snaps, events)
    cap_dir = tmp_path / "capture"
    cap_dir.mkdir()
    (cap_dir / "input.jsonl").write_text("\n".join(json.dumps(r) for r in session_rows()) + "\n{torn")
    (cap_dir / "screen-001.mov").write_bytes(b"")
    cap = capture.analyze(cap_dir, result["history"], snaps, events)
    diffs = [h for h in result["history"] if h.get("observationSource") == "snapshot_diff"]
    blur = next(h for h in diffs if h["eventType"] == "diff.effect_added")
    trim = next(h for h in diffs if h["eventType"].startswith("diff.clip_trimmed"))
    by_id = {a["actionId"]: a for a in cap["actions"]}
    assert [by_id[i]["label"] for i in blur["how"]["likely"]] == ["drag in Effects on “Gaussian Blur”"]
    assert blur["how"]["confidence"] == "high"
    assert blur["how"]["video"]["segment"] == 1 and blur["how"]["video"]["from"] <= 5.0
    assert [by_id[i]["label"] for i in trim["how"]["likely"]] == ["drag in Timeline"]
    # the menu command, the Type tool and the typed word changed nothing the API saw: kept as UI-only candidates
    unexplained = [a["label"] for a in cap["unexplained"]]
    assert "Clip › Speed/Duration..." in unexplained and "typed “YES”" in unexplained and "Type tool" in unexplained
    assert "space" not in unexplained
    assert cap["videos"] == ["screen-001.mov"]
    assert cap["summary"]["linkedSteps"] == 2


def test_click_context_rows_join_their_click(tmp_path):
    d = tmp_path / "capture"
    d.mkdir()
    rows = [row(1.0, "mouse_down", x=10, y=10, clicks=1, mods=[], element={}, cid="c1"),
            row(1.1, "mouse_up", x=10, y=10),
            row(1.5, "click_context", cid="c1", panel="Effect Controls", near="Scale")]
    (d / "input.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    loaded = capture.load(d)
    assert [r["type"] for r in loaded] == ["mouse_down", "mouse_up"]
    assert capture.actions(loaded)[0]["label"] == "click in Effect Controls on “Scale”"


def test_no_capture_is_fine(tmp_path):
    session, snaps, events = build()
    result = learning.analyze_session(session, snaps, events)
    assert capture.analyze(tmp_path / "none", result["history"], snaps, events) is None


def test_menu_bar_opener_folds_into_its_item_and_undo_links_despite_event_lag():
    rows = [row(1.0, "mouse_down", x=226, y=18, clicks=1, mods=[], element={"role": "AXMenuBarItem", "title": "Clip", "ancestors": ["AXMenuBar"]}),
            row(1.0, "mouse_up", x=226, y=18),
            row(3.0, "mouse_down", x=236, y=600, clicks=1, mods=[],
                element={"role": "AXMenuItem", "title": "Enable", "ancestors": ["AXMenu", "AXMenuBarItem:Clip", "AXMenuBar"]}),
            row(3.0, "mouse_up", x=236, y=600),
            row(9.02, "key", key="z", keyCode=6, mods=["cmd"])]
    acts = capture.actions(rows)
    assert [a["label"] for a in acts] == ["Clip › Enable", "Undo"]
    s0 = snapshot(t(0), [sequence(SEQ, clips(), [])], "session_start")
    s1 = snapshot(t(5), [sequence(SEQ, clips(blur=True), [])], "event")
    s2 = snapshot(t(12), [sequence(SEQ, clips(), [])], "event")
    events = [{"timestamp": t(3.3)}, {"timestamp": t(9.0)}]   # undo's event logged 20 ms before its key
    result = learning.analyze_session({"sessionId": "s", "referenceSequenceId": SEQ}, [s0, s1, s2], events)
    al = capture.align(result["history"], acts, [s0, s1, s2], events)
    assert [s["summary"] for s in al["steps"]] == ["Clip › Enable", "Undo"]
    assert all(s["confidence"] == "high" for s in al["steps"])
