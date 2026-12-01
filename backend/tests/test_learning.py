from helpers import MOTION, OPACITY, clip, effect, sequence, snapshot
from stylecut import learning, schema, snapshot as snap
from stylecut.util import new_id

SEQ = "seq-1"


def ts(m):
    return f"2026-12-01T10:{m:02d}:00.000Z"


def base_clips():
    return [clip(0, 0, 4, 10, "/p/Songs/S1/Wide/t1.mov"), clip(0, 4, 8, 3, "/p/Songs/S1/Close/t1.mov")]


def test_match_and_diff_basic_operations():
    a = sequence(SEQ, base_clips(), [])
    b = sequence(SEQ, base_clips(), [])
    snap.assign_refs(a)
    # move clip 2 right by 1s, trim clip 1 tail by 0.5s
    b["videoTracks"][0]["items"][1] = clip(0, 5, 9, 3, "/p/Songs/S1/Close/t1.mov")
    b["videoTracks"][0]["items"][0] = clip(0, 0, 3.5, 10, "/p/Songs/S1/Wide/t1.mov")
    ch = snap.diff_sequence(a, b)
    types = sorted(c["type"] for c in ch)
    assert types == ["clip_moved", "clip_trimmed_tail"]
    refs_a = [c["ref"] for c in a["videoTracks"][0]["items"]]
    refs_b = [c["ref"] for c in b["videoTracks"][0]["items"]]
    assert refs_a == refs_b  # identity carried across snapshots


def test_same_media_twice_is_not_confused():
    m = "/p/Shared/broll/city.mov"
    a = sequence(SEQ, [clip(0, 0, 2, 0, m), clip(0, 2, 4, 30, m)], [])
    b = sequence(SEQ, [clip(0, 0, 2, 0, m), clip(0, 2, 4, 30, m)], [])
    snap.assign_refs(a)
    assert snap.diff_sequence(a, b) == []
    assert [c["ref"] for c in a["videoTracks"][0]["items"]] == [c["ref"] for c in b["videoTracks"][0]["items"]]


def test_experiment_lifecycle_example_from_spec():
    """apply effect, adjust, remove, try another, adjust, keep -> partially retained;
    a clip-only effect that is removed -> abandoned; a param tweak reverted -> reverted."""
    c0 = base_clips()
    s0 = sequence(SEQ, c0, [])
    glow = effect(2, "PR.ADBE Glow", radius=10.0)
    blur = effect(2, "PR.ADBE Gaussian Blur", amount=5.0)

    def with_comp(idx, comps):
        cs = base_clips()
        cs[idx]["components"] = [MOTION(), OPACITY()] + comps
        return cs

    s1 = sequence(SEQ, with_comp(0, [glow]), [], has_mask=True)
    glow2 = effect(2, "PR.ADBE Glow", radius=25.0)
    s2 = sequence(SEQ, with_comp(0, [glow2]), [], has_mask=True)
    s3 = sequence(SEQ, base_clips(), [], has_mask=True)                    # glow removed
    s4 = sequence(SEQ, with_comp(0, [blur]), [], has_mask=True)           # blur added
    blur2 = effect(2, "PR.ADBE Gaussian Blur", amount=12.0)
    s5 = sequence(SEQ, with_comp(0, [blur2]), [], has_mask=True)
    # clip 1: opacity tweak then restored (reverted), 20 minutes later
    c6 = with_comp(0, [blur2])
    c6[1]["components"][1]["params"][0]["value"] = 50.0
    s6 = sequence(SEQ, c6, [], has_mask=True)
    s7 = sequence(SEQ, with_comp(0, [blur2]), [], has_mask=True)
    snaps = [snapshot(ts(m), [s]) for m, s in zip([0, 1, 2, 3, 4, 5, 25, 26], [s0, s1, s2, s3, s4, s5, s6, s7])]
    session = {"schemaVersion": 1, "sessionId": new_id(), "productionId": new_id(), "startedAt": ts(0),
               "sessionStatus": "stopped", "referenceSequenceId": SEQ}
    bm = [{"bookmarkId": new_id(), "sessionId": session["sessionId"], "timestamp": ts(5), "note": "blur look",
           "snapshotId": snaps[5]["snapshotId"], "clipLocators": [{"trackIndex": 0, "startTicks": "0"}]}]
    res = learning.analyze_session(session, snaps, events=[], bookmarks=bm)

    exps = res["experiments"]
    by_subject = {e["subject"]: e for e in exps}
    main = next(e for e in exps if "Glow" in e["subject"] and "Blur" in e["subject"])
    assert main["experimentStatus"] == "partially_retained"
    assert main["subjectStatuses"] == {"PR.ADBE Glow#0": "abandoned", "PR.ADBE Gaussian Blur#0": "retained"}
    rev = next(e for e in exps if e["affectedClipIds"] != main["affectedClipIds"] and "INTRINSIC.Opacity" in e["subject"])
    assert rev["experimentStatus"] == "reverted" and rev["reversalCause"] == "values_restored"
    om = next(e for e in exps if e["subject"].startswith("object_mask"))
    assert om["experimentStatus"] == "retained" and om["confidence"] == "low"
    # the mask appeared in the same step the glow was added to clip 0 -> attributed to that clip
    assert res["objectMaskEvents"][0]["clipRef"] == main["affectedClipIds"][0]
    assert res["objectMaskedClips"] == [{"clipRef": main["affectedClipIds"][0], "confidence": "medium",
                                         "evidence": "effect stack changed in the same step"}]
    for e in exps:
        assert schema.errors("EditingExperiment", e) == []

    hist = res["history"]
    assert all(h["observationSource"] in ("snapshot_diff", "manual_annotation") for h in hist)
    added_glow = [h for h in hist if h["eventType"] == "diff.effect_added" and h["effectKey"][0] == "PR.ADBE Glow"]
    assert added_glow and added_glow[0]["retainedInFinal"] is False
    added_blur = [h for h in hist if h["eventType"] == "diff.effect_added" and h["effectKey"][0] == "PR.ADBE Gaussian Blur"]
    assert added_blur[0]["retainedInFinal"] is True
    assert any("Object Mask" in w for w in res["warnings"])
    b = next(h for h in hist if h["eventType"] == "bookmark")
    assert b["clipId"] == main["affectedClipIds"][0]  # selection resolved to the clip with the blur
    for h in hist:
        if h["eventType"].startswith("diff."):
            e = {k: v for k, v in h.items() if k in schema.schema()["$defs"]["EditingEvent"]["properties"]}
            assert schema.errors("EditingEvent", e) == []


def test_gap_warning_and_torn_inputs():
    s0 = sequence(SEQ, base_clips(), [])
    snaps = [snapshot(ts(0), [s0]), snapshot(ts(30), [s0])]
    res = learning.analyze_session({"sessionId": new_id(), "referenceSequenceId": SEQ}, snaps)
    assert any("gap" in w for w in res["warnings"])
    assert res["experiments"] == []


def test_object_mask_attributed_by_selection():
    s0 = sequence(SEQ, base_clips(), [])
    s1 = sequence(SEQ, base_clips(), [], has_mask=True)
    s1["selection"] = [{"trackKind": "video", "trackIndex": 0, "startTicks": base_clips()[1]["startTicks"]}]
    snaps = [snapshot(ts(0), [s0]), snapshot(ts(1), [s1])]
    res = learning.analyze_session({"sessionId": new_id(), "referenceSequenceId": SEQ}, snaps)
    ev = res["objectMaskEvents"][0]
    second_ref = res["finalSequence"]["videoTracks"][0]["items"][1]["ref"]
    assert ev["clipRef"] == second_ref and ev["confidence"] == "low"
    assert res["objectMaskedClips"][0]["clipRef"] == second_ref


def test_object_mask_unattributable_warns():
    s0 = sequence(SEQ, base_clips(), [])
    s1 = sequence(SEQ, base_clips(), [], has_mask=True)
    res = learning.analyze_session({"sessionId": new_id(), "referenceSequenceId": SEQ},
                                   [snapshot(ts(0), [s0]), snapshot(ts(1), [s1])])
    assert res["objectMaskEvents"][0]["clipRef"] is None
    assert res["objectMaskedClips"] == []
    assert any("could not tell which clip" in w for w in res["warnings"])


def test_unnamed_internal_params_are_not_user_edits():
    # live 27.0: effects carry params with displayName "" whose values change with every edit
    def blur(amount, internal):
        e = effect(2, "AE.Impact_Blur_FX", Amount=amount, x=internal)
        e["params"][1]["displayName"] = ""
        return e
    mk = lambda amount, internal: [clip(0, 0, 4, 10, "/p/Songs/S1/Wide/t1.mov", components=[MOTION(), OPACITY(), blur(amount, internal)])]
    a, b = sequence(SEQ, mk(20, 0), []), sequence(SEQ, mk(40, 261302), [])
    snap.assign_refs(a)
    ch = snap.diff_sequence(a, b)
    assert [(c["type"], c.get("paramName")) for c in ch] == [("param_changed", "Amount")]
