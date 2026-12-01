import pytest

from helpers import clip, effect, sequence, MOTION, OPACITY
from stylecut import blueprint as bp, mapping, plan, schema, techniques
from stylecut.production import Production
from stylecut.snapshot import assign_refs


def music_analysis(bpm, sections, lead=0.0):
    """sections: list of (label, n_bars). Beats start at `lead`."""
    period = 60.0 / bpm
    n_beats = sum(n for _, n in sections) * 4
    beats = [round(lead + i * period, 6) for i in range(n_beats)]
    secs, t = [], lead
    for i, (label, n) in enumerate(sections):
        secs.append({"startSec": 0.0 if i == 0 else t, "endSec": t + n * 4 * period, "cluster": label[0].upper(),
                     "label": label, "labelSource": "user", "meanEnergy": 0.1})
        t += n * 4 * period
    return {"schemaVersion": 1, "durationSec": t, "tempoBpm": bpm, "beatTimes": beats, "beatsPerBar": 4,
            "downbeatTimes": beats[::4], "sections": secs, "estimates": True}


@pytest.fixture
def world():
    p = Production.create("Promo")
    s1, s2, s3 = (p.add_song(n) for n in ("Song One", "Song Two", "Song Three"))
    wide, close = p.add_angle("Wide"), p.add_angle("Close")
    for s in (s1, s2, s3):
        a = p.add_asset("song_audio", f"{s['name']}.wav", relativePath=f"Songs/{s['folderName']}/Audio/{s['name']}.wav")
        s["audioAssetId"] = a["assetId"]
    takes = {}
    for s in (s1, s2):
        for ang in (wide, close):
            t = p.add_take(s["songId"], ang["angleId"])
            a = p.add_asset("performance", "take.mov",
                            relativePath=f"Songs/{s['folderName']}/{ang['folderName']}/take.mov")
            t["assetId"] = a["assetId"]
            # song started 2s into every take: song_t = video_t - 2  -> offset = -2
            t["sync"] = {"appliedOffsetSec": -2.0, "appliedSource": "signal_analysis"}
            p.set_preferred(t["takeId"])
            takes[(s["songId"], ang["angleId"])] = t
    intro = p.add_shared_asset("intro.mov", "intro", [s1["songId"], s2["songId"]])
    intro["relativePath"] = "Shared/intro/intro.mov"
    return p, (s1, s2, s3), (wide, close), takes, intro


def reference_sequence(p, songs, angles, intro):
    s1 = songs[0]
    root = "/Users/me/StyleCut/Productions/Promo/"
    wide = root + f"Songs/{s1['folderName']}/{angles[0]['folderName']}/take.mov"
    close = root + f"Songs/{s1['folderName']}/{angles[1]['folderName']}/take.mov"
    glow = effect(2, "PR.ADBE Glow", radius=20.0)
    # song (120 bpm, 2 s/bar) begins at seq 2.0 after a 2 s shared intro
    v = [
        clip(0, 0.0, 2.0, 5.0, root + "Shared/intro/intro.mov"),
        clip(0, 2.0, 10.0, 2.0, wide),        # verse bars 0-3, lip-synced: src_in = song_t(0) - (-2) = 2
        clip(0, 10.0, 18.0, 10.0, close, components=[MOTION(120.0), OPACITY(), glow]),  # chorus start
        clip(0, 18.0, 26.0, 18.0, wide),
    ]
    a = [clip(0, 2.0, 26.0, 0.0, root + f"Songs/{s1['folderName']}/Audio/{s1['name']}.wav", kind="audio")]
    seq = sequence("ref-seq", v, a, has_mask=True)
    assign_refs(seq)
    return seq


def test_blueprint_profile_mapping_plan(world):
    p, songs, angles, takes, intro = world
    s1, s2, s3 = songs
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music)
    roles = [s["role"] for s in blue["slots"] if s["trackKind"] == "video"]
    assert roles == ["shared", "performance", "performance", "performance"]
    perf = [s for s in blue["slots"] if s["role"] == "performance"]
    assert all(s["sourceTiming"] == "song_locked" and s["slipSec"] == 0.0 for s in perf)
    chorus_slot = perf[1]
    assert chorus_slot["start"]["sectionLabel"] == "chorus" and chorus_slot["start"]["beatInSection"] == 0
    assert any(u["property"] == "object_mask" for u in blue["unsupported"])

    tech = techniques.extract(seq)
    assert set(tech["intrinsic"]["video"]) == {"INTRINSIC.Motion", "INTRINSIC.Opacity"}
    assert [t["name"] for t in tech["techniques"]] == ["ADBE Glow"]
    assert tech["techniques"][0]["reproducibilityStatus"] == "partially_reproducible"  # object mask present
    for t in tech["techniques"]:
        assert schema.errors("Technique", t) == []

    prof = bp.build_style_profile(blue, ref_music, techniques=tech["techniques"])
    assert prof["metrics"]["primaryTrackClipCount"] == 4
    assert prof["metrics"]["cutsOnBeatShare"] == 1.0
    assert schema.errors("StyleProfile", prof) == []

    # Song Two: faster (150 bpm) with a longer verse -> chorus must still land on the chorus
    tgt_music = music_analysis(150, [("verse", 6), ("chorus", 4), ("verse", 4)])
    m = mapping.auto_map(blue, p, s2["songId"])
    st = {e["slotId"]: e for e in m["entries"]}
    assert all(st[s["slotId"]]["status"] in ("mapped", "shared") for s in blue["slots"])
    shared_entry = st[next(s for s in blue["slots"] if s["role"] == "shared")["slotId"]]
    assert shared_entry["assetId"] == intro["assetId"]  # same media, not duplicated
    pl = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music)
    vids = [x for x in pl["placements"] if x["trackKind"] == "video"]
    chorus = next(x for x in vids if x["slotId"] == chorus_slot["slotId"])
    chorus_start_tgt = 6 * 4 * 0.4  # 6 bars of 150 bpm
    assert abs(chorus["startSec"] - (2.0 + chorus_start_tgt)) < 1 / 30 + 1e-6
    assert chorus["mappingMethod"] == "section"
    # lip-sync: source in = target song time - offset
    assert abs(chorus["sourceInSec"] - (chorus_start_tgt + 2.0)) < 1 / 30 + 1e-6
    # target takes, not reference takes
    assert chorus["takeId"] == takes[(s2["songId"], angles[1]["angleId"])]["takeId"]
    # verse of 6 bars mapped from a 4-bar verse: slot covers its 4 bars, butted against chorus? no: gap is reported
    assert all(x["endSec"] > x["startSec"] for x in vids)
    audio = next(x for x in pl["placements"] if x["role"] == "song_audio")
    assert audio["assetId"] == s2["audioAssetId"] and audio["sourceInSec"] == 0.0
    assert schema.errors("GenerationPlan", pl) == []


def test_missing_and_restricted_footage(world):
    p, songs, angles, takes, intro = world
    s1, s2, s3 = songs
    seq = reference_sequence(p, songs, angles, intro)
    blue = bp.build_blueprint(seq, p, s1["songId"], None)
    m = mapping.auto_map(blue, p, s3["songId"])  # Song Three has no takes and no intro assignment
    statuses = [e["status"] for e in m["entries"]]
    assert statuses.count("missing") == 4  # intro (not assigned) + 3 performance slots
    assert all(e["confidence"] == "manual_review" for e in m["entries"] if e["status"] == "missing")
    # explicit override with another song's performance footage is refused...
    other = takes[(s1["songId"], angles[0]["angleId"])]
    perf_slot = next(s for s in blue["slots"] if s["role"] == "performance")
    with pytest.raises(mapping.MappingError):
        mapping.auto_map(blue, p, s3["songId"], {perf_slot["slotId"]: {"takeId": other["takeId"]}})
    # ...unless the asset is explicitly allowed
    p.allow_cross_song_reuse(other["assetId"])
    m2 = mapping.auto_map(blue, p, s3["songId"], {perf_slot["slotId"]: {"takeId": other["takeId"]}})
    e = next(x for x in m2["entries"] if x["slotId"] == perf_slot["slotId"])
    assert e["status"] == "manual" and e["userOverride"]
    pl = plan.build_plan(blue, m2, p, s3["songId"], None, None)
    assert any("not assigned" in w for w in pl["warnings"])
