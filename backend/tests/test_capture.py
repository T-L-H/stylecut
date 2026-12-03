"""Learning Session capture: raw Bridge input → named actions → linked to the snapshot changes they made."""
import json

from helpers import MOTION, OPACITY, clip, effect, sequence, snapshot
from stylecut import capture, learning, recipes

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


def test_recipes_kinds_undo_and_targets(tmp_path):
    """Live-shaped: Clip › Enable then Undo (abandoned); a UI-only menu step on a selected clip (replay); a
    Type-tool word (builtin set_text); an unsafe key and a drag are never replayed."""
    rows = [
        row(1.0, "mouse_down", x=236, y=600, clicks=1, mods=[],
            element={"role": "AXMenuItem", "title": "Enable", "ancestors": ["AXMenu", "AXMenuBarItem:Clip", "AXMenuBar"]}),
        row(1.0, "mouse_up", x=236, y=600),
        row(9.02, "key", key="z", keyCode=6, mods=["cmd"]),
        row(20.0, "mouse_down", x=200, y=10, clicks=1, mods=[],
            element={"role": "AXMenuItem", "title": "Scale to Frame Size", "ancestors": ["AXMenu", "AXMenuItem:Video Options", "AXMenu", "AXMenuBarItem:Clip"]}),
        row(20.1, "mouse_up", x=200, y=10),
        row(21.0, "mouse_down", x=520, y=300, clicks=1, mods=[], element={}, monitorNorm=[0.4, 0.3],
            context={"panel": "Program"}),
        row(21.1, "mouse_up", x=520, y=300),
        row(40.0, "key", key="t", keyCode=17, mods=[]),
        row(41.0, "mouse_down", x=520, y=240, clicks=3, mods=[], element={}, context={"panel": "Program", "near": "YES"}),
        row(41.1, "mouse_up", x=520, y=240),
        row(42.0, "key", key="H", keyCode=4, mods=["shift"]), row(42.2, "key", key="I", keyCode=34, mods=["shift"]),
        row(60.0, "key", key="\x1b", keyCode=53, mods=[]),
        row(61.0, "mouse_down", x=100, y=500, clicks=1, mods=[], element={}, context={"panel": "Effect Controls"}),
        row(61.5, "drag", x=140, y=500), row(62.0, "mouse_up", x=140, y=500),
    ]
    s0 = snapshot(t(0), [sequence(SEQ, clips(), [])], "session_start")
    s1 = snapshot(t(5), [sequence(SEQ, [dict(clips()[0], disabled=True), clips()[1]], [])], "event")
    s2 = snapshot(t(12), [sequence(SEQ, clips(), [])], "event")
    s3 = snapshot(t(90), [sequence(SEQ, clips(), [])], "session_stop")
    snaps = [s0, s1, s2, s3]
    second = clips()[1]
    events = [{"timestamp": t(1.3), "eventType": "premiere.VideoTrackEvent.TRACK_CHANGED"},
              {"timestamp": t(9.0), "eventType": "premiere.VideoTrackEvent.TRACK_CHANGED"},
              {"timestamp": t(15.0), "eventType": "premiere.SequenceEvent.SELECTION_CHANGED",
               "afterState": {"selection": [{"trackKind": "video", "trackIndex": 0, "startTicks": second["startTicks"]}]}}]
    session = {"sessionId": "s", "referenceSequenceId": SEQ}
    result = learning.analyze_session(session, snaps, events)
    d = tmp_path / "capture"
    d.mkdir()
    (d / "input.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    rsnaps = result["snapshotsWithRefs"]
    cap = capture.analyze(d, result["history"], rsnaps, events, SEQ)
    rs = cap["recipes"]
    kinds = [(r["kind"], r["abandoned"]) for r in rs]
    assert kinds[:2] == [("api", True), ("undo", True)], kinds
    assert rs[1]["undoes"] == rs[0]["recipeId"]
    replay = next(r for r in rs if r["kind"] == "replay" and "Scale to Frame Size" in r["label"])
    assert replay["steps"][0] == {"do": "menu", "path": ["Clip", "Video Options", "Scale to Frame Size"]}
    assert replay["steps"][1]["monitorNorm"] == [0.4, 0.3]
    second_ref = result["finalSequence"]["videoTracks"][0]["items"][1]["ref"]
    assert [t_["clipRef"] for t_ in replay["targets"]] == [second_ref]
    assert replay["replayable"] and replay["expect"] == {"screen": True, "review": "confirm on the phone"}
    word = next(r for r in rs if r.get("builtin") == "set_text")
    assert word["kind"] == "builtin"
    last = rs[-1]
    assert last["kind"] == "replay" and not last["replayable"]
    assert any("unsafe" in w for w in last["notReplayable"]) and any("drag" in w for w in last["notReplayable"])
    assert cap["summary"]["abandoned"] == 1


def test_tracker_click_is_the_object_masks_tracking(tmp_path):
    """The Bridge names which Tracker icon a click hit (no text under it); the click becomes an object_mask builtin
    that carries the direction, and is never a replay step."""
    d = tmp_path / "capture"
    d.mkdir()
    rows = [row(1.0, "mouse_down", x=219, y=192, clicks=1, mods=[], element={}, cid="c1"),
            row(1.1, "mouse_up", x=219, y=192),
            row(1.6, "click_context", cid="c1", panel="Effect Controls", near="Tracker", tracker="both")]
    (d / "input.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    acts = capture.actions(capture.load(d))
    assert acts[0]["label"] == "click Object Mask Tracker “both”" and acts[0]["tracker"] == "both"
    assert recipes.tracking_for(acts) == "both"
    s0 = snapshot(t(0), [sequence(SEQ, clips(), [])], "session_start")
    s1 = snapshot(t(90), [sequence(SEQ, clips(), [])], "session_stop")
    result = learning.analyze_session({"sessionId": "s", "referenceSequenceId": SEQ}, [s0, s1], [])
    cap = capture.analyze(d, result["history"], result["snapshotsWithRefs"], [], SEQ)
    r = cap["recipes"][0]
    assert (r["kind"], r["builtin"], r["tracking"], r["replayable"]) == ("builtin", "object_mask", "both", False)


def test_replay_step_refuses_closing_menus():
    s = recipes.replay_step({"kind": "menu", "label": "File › Close Project"})
    assert s["replayable"] is False
    assert recipes.replay_step({"kind": "shortcut", "label": "Undo", "keys": "cmd+z"}) == {"do": "key", "keys": "cmd+z"}


def test_live_label_session_shape(tmp_path):
    """Live 2026-12-02 (session 848c66d9): select YES → Edit › Label (submenu) › Forest → Clip › Enable → Undo, with a
    keyframe that one snapshot failed to read. Expect one replay recipe (the label) on the selected clip, the Enable
    abandoned by the Undo, and no change from the unread keyframe."""
    kf = lambda n: [{"ticks": str(i), "value": [0.9, 0.5]} for i in range(n)]
    def seq_with(disabled=False, kf_count=3, err=False):
        a = clip(0, 0, 4, 10, "/p/t1.mov")
        a["components"] = [MOTION(), OPACITY(), dict(effect(2, "AE.ADBE Mirror"), params=[
            {"index": 0, "displayName": "Reflection Center", "timeVarying": True, "value": [0.7, 0.5],
             "keyframes": kf(kf_count), "readable": True}])]
        b = clip(1, 0, 2, 0, "/p/word.mov", name="Graphic")
        b["disabled"] = disabled
        sn = snapshot(None, [sequence(SEQ, [a, b], [])])
        if err:
            sn["completeness"]["errors"] = ["Reference: video0.c2.p0.keyframe: Illegal Parameter type"]
        return sn
    snaps = []
    for ts, kw in ((0, {}), (8, {"kf_count": 2, "err": True}), (11, {}), (15, {"disabled": True}), (20, {}), (40, {})):
        sn = seq_with(**kw)
        sn["timestamp"] = t(ts)
        snaps.append(sn)
    word = snaps[0]["sequences"][0]["videoTracks"][1]["items"][0]
    events = [{"timestamp": t(3.0), "eventType": "panel.selection_changed",
               "afterState": {"selection": [{"trackKind": "video", "trackIndex": 1, "startTicks": word["startTicks"]}]}},
              {"timestamp": t(13.1), "eventType": "premiere.VideoTrackEvent.TRACK_CHANGED"},
              {"timestamp": t(18.0), "eventType": "premiere.VideoTrackEvent.TRACK_CHANGED"}]
    menu = lambda title, anc: {"role": "AXMenuItem", "title": title, "ancestors": anc}
    rows = [row(1.0, "mouse_down", x=400, y=81, clicks=1, mods=[], element={}, context={"panel": "Program", "near": "Program: Ne"}),
            row(1.0, "mouse_up", x=400, y=81),
            row(2.5, "mouse_down", x=526, y=617, clicks=1, mods=[], element={}, context={"panel": "Timeline", "near": "YES"}),
            row(2.5, "mouse_up", x=526, y=617),
            row(5.0, "mouse_down", x=171, y=428, clicks=1, mods=[], element=menu("Label", ["AXMenu", "AXMenuBarItem:Edit"])),
            row(5.0, "mouse_up", x=171, y=428),
            row(6.0, "mouse_down", x=454, y=559, clicks=1, mods=[], element=menu("Forest", ["AXMenu", "AXMenuItem:Label", "AXMenu", "AXMenuBarItem:Edit"])),
            row(6.0, "mouse_up", x=454, y=559),
            row(13.0, "mouse_down", x=214, y=618, clicks=1, mods=[], element=menu("Enable", ["AXMenu", "AXMenuBarItem:Clip"])),
            row(13.0, "mouse_up", x=214, y=618),
            row(18.02, "key", key="z", keyCode=6, mods=["cmd"])]
    result = learning.analyze_session({"sessionId": "s", "referenceSequenceId": SEQ}, snaps, events)
    assert not [h for h in result["history"] if h.get("eventType") == "diff.keyframes_changed"]
    d = tmp_path / "capture"
    d.mkdir()
    (d / "input.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    cap = capture.analyze(d, result["history"], result["snapshotsWithRefs"], events, SEQ)
    assert [a["label"] for a in cap["actions"] if a["kind"] == "menu"] == ["Edit › Label › Forest", "Clip › Enable"]
    live = [r for r in cap["recipes"] if not r["abandoned"]]
    assert len(live) == 1
    label = live[0]
    word_ref = result["finalSequence"]["videoTracks"][1]["items"][0]["ref"]
    assert label["kind"] == "replay" and label["replayable"]
    assert label["steps"] == [{"do": "menu", "path": ["Edit", "Label", "Forest"]}]
    assert [x["clipRef"] for x in label["targets"]] == [word_ref]
    enable = next(r for r in cap["recipes"] if r["label"] == "Clip › Enable")
    assert enable["kind"] == "api" and enable["abandoned"]
