from stylecut.blueprint import _reused_match
from stylecut.learning import _tree_ids, _with_nests

T = 254016000000


def _clip(start, nest=None):
    return {"trackKind": "video", "trackIndex": 0, "startTicks": str(start * T), "endTicks": str((start + 1) * T),
            "nestedSequenceId": nest}


def test_reused_mark_inside_a_nest_matches_only_there():
    marks = [{"sequenceId": "nest", "trackKind": "video", "trackIndex": 0, "startTicks": str(2 * T)}]
    assert _reused_match(_clip(2), marks, fps=30, seq_id="nest", top_id="top")
    assert _reused_match(_clip(2), marks, fps=30, seq_id="top", top_id="top") is None
    # old marks (no sequenceId) belong to the master
    old = [{"trackKind": "video", "trackIndex": 0, "startTicks": str(2 * T)}]
    assert _reused_match(_clip(2), old, fps=30, seq_id="top", top_id="top")
    assert _reused_match(_clip(2), old, fps=30, seq_id="nest", top_id="top") is None


def test_learning_sees_clips_inside_nests():
    snap = {"sequences": [
        {"sequenceId": "top", "videoTracks": [{"index": 0, "items": [_clip(0, nest="n1")]}], "audioTracks": []},
        {"sequenceId": "n1", "videoTracks": [{"index": 0, "items": [_clip(0, nest="n2"), {**_clip(3), "ref": "bg"}]}], "audioTracks": []},
        {"sequenceId": "n2", "videoTracks": [{"index": 0, "items": [_clip(1)]}], "audioTracks": []},
        {"sequenceId": "other", "videoTracks": [], "audioTracks": []},
    ]}
    assert _tree_ids(snap, "top") == {"top", "n1", "n2"}
    view = _with_nests(snap, "top")
    assert any(c.get("ref") == "bg" for t in view["videoTracks"] for c in t["items"])
    assert len(snap["sequences"][0]["videoTracks"]) == 1  # the snapshot itself is untouched
