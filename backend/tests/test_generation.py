import json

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


def text_clip(track, start, end, text):
    c = clip(track, start, end, 0, f"graphic:{text}", components=[MOTION(), OPACITY(), {
        "index": 2, "matchName": "AE.ADBE Text", "displayName": "Text",
        "params": [{"index": 0, "displayName": "Source Text", "value": {"__text": text, "uniform": True}, "readable": True,
                    "keyframes": []}]}])
    c["projectItemId"] = None
    c["mediaPath"] = None
    return c


def test_lyric_text_follows_each_song(world):
    from stylecut import lyrics
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    seq = reference_sequence(p, songs, angles, intro)
    # chorus of Song One starts at song 8.0 s (seq 10.0); its first line is sung there
    ref_lyr = lyrics.parse_lrc("[00:00.00]Verse words here\n[00:08.00]We run through the city lights\n[00:12.00]Hold on\n", 24)
    tgt_lyr = lyrics.parse_lrc("[00:00.00]Other verse\n[00:09.70]Dancing in the pouring rain\n[00:14.00]Again\n", 24)
    seq["videoTracks"].append({"index": 1, "name": "V2", "transitions": [], "items": [
        text_clip(1, 10.0, 12.0, "WE RUN THROUGH THE CITY LIGHTS"),
        text_clip(1, 0.5, 1.8, "Song One"),
        text_clip(1, 20.0, 21.0, "@artist")]})
    assign_refs(seq)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music, ref_lyrics=ref_lyr)
    texts = {s["text"]["original"]: s for s in blue["slots"] if s["role"] == "text"}
    assert texts["WE RUN THROUGH THE CITY LIGHTS"]["text"]["kind"] == "lyric_line"
    assert texts["WE RUN THROUGH THE CITY LIGHTS"]["text"]["lyricSynced"] is True
    assert texts["Song One"]["text"]["kind"] == "song_title"
    assert texts["@artist"]["text"]["kind"] == "static"

    tgt_music = music_analysis(150, [("verse", 6), ("chorus", 4), ("verse", 4)])
    m = mapping.auto_map(blue, p, s2["songId"])
    pl = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music, tgt_lyrics=tgt_lyr)
    by = {x["text"]["original"]: x for x in pl["placements"] if x.get("text")}
    lyric = by["WE RUN THROUGH THE CITY LIGHTS"]
    assert lyric["text"]["text"] == "DANCING IN THE POURING RAIN"
    assert abs(lyric["startSec"] - (2.0 + 9.7)) < 1 / 30 + 1e-6     # follows the target's sung line, not just the beat
    assert abs(lyric["endSec"] - (2.0 + 14.0)) < 1 / 30 + 1e-6
    assert by["Song One"]["text"]["text"] == "Song Two"
    assert by["@artist"]["text"]["text"] == "@artist"
    # without target lyrics the words are kept and flagged
    pl2 = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music, tgt_lyrics=None)
    l2 = next(x for x in pl2["placements"] if x.get("text") and x["text"]["kind"] == "lyric_line")
    assert l2["text"]["text"] == "WE RUN THROUGH THE CITY LIGHTS" and l2["confidence"] == "manual_review"


def test_user_marked_reused_items(world):
    """Overlay/logo outside the production, marked by the user as reused: same project item in every song,
    fixed position or following the music, never 'manual review'."""
    from stylecut.util import sec_to_ticks
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    seq = reference_sequence(p, songs, angles, intro)
    logo = clip(1, 10.0, 14.0, 0.0, "/Users/me/Graphics/logo.png", pid="pi:logo")       # chorus overlay
    stamp = clip(2, 0.5, 2.0, 0.0, "/Users/me/Graphics/stamp.png", pid="pi:stamp")      # over the intro
    seq["videoTracks"].append({"index": 1, "name": "Video 2", "muted": False, "items": [logo], "transitions": []})
    seq["videoTracks"].append({"index": 2, "name": "Video 3", "muted": False, "items": [stamp], "transitions": []})
    assign_refs(seq)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    marks = [{"trackKind": "video", "trackIndex": 1, "startTicks": sec_to_ticks(10.0), "timing": "follow"},
             {"trackKind": "video", "trackIndex": 2, "startTicks": sec_to_ticks(0.5), "timing": "fixed"}]
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music, reused_items=marks)
    by_pid = {s["projectItemId"]: s for s in blue["slots"]}
    assert by_pid["pi:logo"]["role"] == "reused" and by_pid["pi:logo"]["reuse"] == {"timing": "follow"}
    assert by_pid["pi:stamp"]["role"] == "reused" and by_pid["pi:stamp"]["reuse"] == {"timing": "fixed"}
    m = mapping.auto_map(blue, p, s2["songId"])
    st = {e["slotId"]: e for e in m["entries"]}
    for pid in ("pi:logo", "pi:stamp"):
        e = st[by_pid[pid]["slotId"]]
        assert e["status"] == "shared" and e["confidence"] == "high" and e["reuseProjectItemId"] == pid
    tgt_music = music_analysis(150, [("verse", 6), ("chorus", 4), ("verse", 4)])
    pl = {x["slotId"]: x for x in plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music)["placements"]}
    logo_pl, stamp_pl = pl[by_pid["pi:logo"]["slotId"]], pl[by_pid["pi:stamp"]["slotId"]]
    assert abs(logo_pl["startSec"] - (2.0 + 6 * 4 * 0.4)) < 1 / 30 + 1e-6   # follows the chorus
    assert abs(stamp_pl["startSec"] - 0.5) < 1e-6 and abs(stamp_pl["endSec"] - 2.0) < 1e-6  # same position
    assert logo_pl["reuseProjectItemId"] == "pi:logo" and logo_pl["assetId"] is None


def test_nested_sequences_are_planned_inside_their_nests(world):
    """The user's style (live example short2_1): one take inside nested sequences, the top sequence holds the nest.
    Nest contents become slots tagged with their sequence, are mapped and retimed in song time, and come back in the
    nest's own time; the plan lists the nests to copy, deepest first."""
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    root = "/Users/me/StyleCut/Productions/Promo/"
    wide = root + f"Songs/{s1['folderName']}/{angles[0]['folderName']}/take.mov"
    close = root + f"Songs/{s1['folderName']}/{angles[1]['folderName']}/take.mov"
    # Nest B (innermost): the close take, lip-synced. Nest B time = Nest A time.
    nest_b = sequence("nest-b", [clip(0, 3.0, 27.0, 2.0, close)], [])
    nest_b["name"] = "Nested Sequence 03"
    # Nest A: shows Nest B on V1 and the wide take on V2; nest A time 1 shows at top time 0 (clip in point 1).
    nb = clip(0, 0.0, 27.0, 0.0, "", pid="pi:nest-b", name="Nested Sequence 03")
    nb["nestedSequenceId"] = "nest-b"
    nest_a = sequence("nest-a", [nb, clip(1, 3.0, 27.0, 2.0, wide)], [])
    nest_a["name"] = "Nested Sequence 05"
    nest_a["hasObjectMask"] = True
    na = clip(0, 0.0, 26.0, 1.0, "", pid="pi:nest-a", name="Nested Sequence 05",
              components=[MOTION(159.2), OPACITY()])
    na["nestedSequenceId"] = "nest-a"
    top = sequence("ref-seq", [na], [clip(0, 2.0, 26.0, 0.0, root + f"Songs/{s1['folderName']}/Audio/{s1['name']}.wav",
                                          kind="audio")])
    for s in (top, nest_a, nest_b):
        assign_refs(s)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(top, p, s1["songId"], ref_music, nested={"nest-a": nest_a, "nest-b": nest_b})
    assert [(n["name"], n["depth"], n["offsetSec"]) for n in blue["nests"]] == [
        ("Nested Sequence 03", 2, -1.0), ("Nested Sequence 05", 1, -1.0)]
    roles = {(s["sequenceId"], s["trackIndex"], s["trackKind"]): s["role"] for s in blue["slots"]}
    assert roles[("ref-seq", 0, "video")] == "nest" and roles[("nest-a", 0, "video")] == "nest"
    assert roles[("nest-a", 1, "video")] == "performance" and roles[("nest-b", 0, "video")] == "performance"
    inner = next(s for s in blue["slots"] if s["sequenceId"] == "nest-a" and s["role"] == "performance")
    assert inner["sourceTiming"] == "song_locked" and inner["slipSec"] == 0.0   # lip-sync seen through the nest offset
    assert any("nested sequence 'Nested Sequence 05'" in u["reason"] for u in blue["unsupported"])
    assert schema.errors("EditingBlueprint", blue) == []

    m = mapping.auto_map(blue, p, s2["songId"])
    assert all(e["status"] != "missing" for e in m["entries"]), m["entries"]
    tgt_music = music_analysis(150, [("verse", 6), ("chorus", 4), ("verse", 4)])
    pl = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music)
    assert [n["sequenceId"] for n in pl["nests"]] == ["nest-b", "nest-a"]
    wide2 = takes[(s2["songId"], angles[0]["angleId"])]["assetId"]
    w = next(x for x in pl["placements"] if x["sequenceId"] == "nest-a" and x["role"] == "performance")
    # target song starts at top 2.0 = nest A time 3.0; the take is locked to the song (offset -2 -> source 2.0)
    assert w["assetId"] == wide2 and abs(w["startSec"] - 3.0) < 1e-6 and abs(w["sourceInSec"] - 2.0) < 1e-6
    assert abs(w["refStartSec"] - 3.0) < 1e-6
    assert schema.errors("GenerationPlan", pl) == []
    host = next(x for x in pl["placements"] if x.get("nestedSequenceId") == "nest-a")
    assert host["sequenceId"] == "ref-seq" and host["role"] == "nest" and host["components"][0]["params"]


def test_project_file_transitions_and_object_masks(world, tmp_path):
    """Live 27.0: the API cannot read transitions or say which clip has an Object Mask; the saved .prproj can. The
    reader finds both (Object Mask = AEMask2 whose second Tracker param holds tracking data; shape masks do not), and
    the blueprint/plan carry them: transitions follow their cut, masked clips (track 0 included) get the UI assist."""
    import gzip
    from stylecut.prproj import read_project
    T = 254016000000
    xml = f"""<?xml version="1.0"?><PremiereData>
<Sequence ObjectUID="ref-seq"><Name>Reference</Name><TrackGroups><TrackGroup><Second ObjectRef="5"/></TrackGroup></TrackGroups></Sequence>
<VideoClipTrack ObjectUID="trk0"><ClipTrack><Track><Index>0</Index></Track>
  <ClipItems><TrackItems><TrackItem ObjectRef="10"/></TrackItems></ClipItems>
  <TransitionItems><TrackItems><TrackItem ObjectRef="20"/></TrackItems></TransitionItems></ClipTrack></VideoClipTrack>
<VideoTrackGroup ObjectID="5"><Tracks><Track ObjectURef="trk0"/></Tracks></VideoTrackGroup>
<VideoClipTrackItem ObjectID="10"><ClipTrackItem><TrackItem><Start>{10 * T}</Start><End>{18 * T}</End></TrackItem></ClipTrackItem>
  <Components ObjectRef="11"/></VideoClipTrackItem>
<VideoComponentChain ObjectID="11"><ComponentChain><Components><Component Index="0" ObjectRef="12"/><Component Index="1" ObjectRef="15"/></Components></ComponentChain></VideoComponentChain>
<VideoFilterComponent ObjectID="12"><Component><Params><Param Index="9" ObjectRef="13"/></Params></Component><MatchName>AE.ADBE AEMask2</MatchName></VideoFilterComponent>
<ArbVideoComponentParam ObjectID="13"><ParameterID>24</ParameterID><Name>Tracker</Name><StartKeyframeValue Encoding="base64">FAAAAAAA</StartKeyframeValue></ArbVideoComponentParam>
<VideoFilterComponent ObjectID="15"><Component><Params><Param Index="9" ObjectRef="16"/></Params></Component><MatchName>AE.ADBE AEMask2</MatchName></VideoFilterComponent>
<ArbVideoComponentParam ObjectID="16"><ParameterID>24</ParameterID><Name>Tracker</Name><StartKeyframeValue Encoding="base64"/></ArbVideoComponentParam>
<VideoTransitionTrackItem ObjectID="20"><TransitionTrackItem><TrackItem><Start>{int(9.5 * T)}</Start><End>{int(10.5 * T)}</End></TrackItem>
  <HasOutgoingClip>true</HasOutgoingClip><HasIncomingClip>true</HasIncomingClip><Alignment>{T // 2}</Alignment>
  <MatchName>AE.ADBE Cross Dissolve New</MatchName><DisplayName>Cross Dissolve</DisplayName></TransitionTrackItem></VideoTransitionTrackItem>
</PremiereData>"""
    path = tmp_path / "ref.prproj"
    path.write_bytes(gzip.compress(xml.encode()))
    pf = read_project(path)
    s = pf["sequences"]["ref-seq"]
    assert s["objectMaskClips"] == [{"trackKind": "video", "trackIndex": 0, "startTicks": str(10 * T), "endTicks": str(18 * T),
                                     "maskComponents": 1, "tracked": False, "trackDataBytes": None, "assignedTo": []}]
    t = s["transitions"][0]
    assert t["matchName"] == "AE.ADBE Cross Dissolve New" and t["cutTicks"] == str(10 * T)

    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music, project_file=pf)
    masked = [x for x in blue["slots"] if x.get("objectMask")]
    assert [(x["trackIndex"], x["start"]["absSec"]) for x in masked] == [(0, 10.0)]   # the chorus clip on track 0
    tr = blue["transitions"][0]
    assert tr["source"] == "project_file" and tr["alignment"] == 0.5 and abs(tr["durationSec"] - 1.0) < 1e-6
    tgt_music = music_analysis(150, [("verse", 6), ("chorus", 4), ("verse", 4)])
    pl = plan.build_plan(blue, mapping.auto_map(blue, p, s2["songId"]), p, s2["songId"], ref_music, tgt_music)
    pt = pl["transitions"][0]
    assert pt["isCut"] and abs(pt["atSec"] - (2.0 + 6 * 4 * 0.4)) < 1 / 30 + 1e-6   # follows the cut into the chorus
    assert any(x.get("uiAssist") for x in pl["placements"])
    assert not any(a.get("tracking") for x in pl["placements"] for a in x["uiAssist"])   # the mask was never tracked

    # The same mask, tracked (live 27.0: the Tracker value then names the seed and the tracking data, saved as
    # <uuid>.prmf in "<project> Masks/"): the generated clip's mask is tracked too.
    import base64
    ids = ["965e0c24-a693-4507-b7b4-5faedbeffd90", "aec42097-4d19-40e9-9015-daed00bb3914", "1ede4009-ff97-4f01-bebe-55cc0bbee00f"]
    value = base64.b64encode(b"\x14\x00" + b"\x00".join(u.encode() for u in ids)).decode()
    path.write_bytes(gzip.compress(xml.replace("FAAAAAAA", value).encode()))
    masks = tmp_path / "ref Masks"
    masks.mkdir()
    (masks / f"{ids[1]}.prmf").write_bytes(b"p" * 72_180)
    (masks / f"{ids[2]}.prmf").write_bytes(b"p" * 400_000)
    m = read_project(path)["sequences"]["ref-seq"]["objectMaskClips"][0]
    assert m["tracked"] and m["trackDataBytes"] == 400_000
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music, project_file=read_project(path))
    assert [x["objectMask"].get("tracking") for x in blue["slots"] if x.get("objectMask")] == ["both"]
    # a recorded Tracker click (here ▶ forward) wins over the default
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music, project_file=read_project(path),
                              recipes=[{"kind": "builtin", "builtin": "object_mask", "tracking": "forward", "targets": [], "abandoned": False}])
    assert [x["objectMask"].get("tracking") for x in blue["slots"] if x.get("objectMask")] == ["forward"]
    pl = plan.build_plan(blue, mapping.auto_map(blue, p, s2["songId"]), p, s2["songId"], ref_music, tgt_music)
    assert [a["tracking"] for x in pl["placements"] for a in x["uiAssist"] if a["action"] == "object_mask"] == ["forward"]
    (masks / f"{ids[2]}.prmf").write_bytes(b"p" * 100_000)   # not much more than the seed: not tracking data
    assert not read_project(path)["sequences"]["ref-seq"]["objectMaskClips"][0]["tracked"]

    # short2 (live 27.0): the editor dragged the mask onto Opacity, so it also sits under the Opacity effect, which
    # cuts the clip out to the performer. The remake's mask step asks the Bridge to do the same; a mask left under
    # Unassigned Masks (it masks nothing) is left there.
    assert not any(a.get("assignTo") for x in pl["placements"] for a in x["uiAssist"])
    onto = xml.replace('<Component Index="1" ObjectRef="15"/>', '<Component Index="1" ObjectRef="15"/><Component Index="2" ObjectRef="30"/>').replace(
        "</PremiereData>", '<VideoFilterComponent ObjectID="30"><Component><Params/></Component><SubComponents><SubComponent ObjectRef="12"/>'
        "</SubComponents><MatchName>AE.ADBE Opacity</MatchName></VideoFilterComponent></PremiereData>")
    path.write_bytes(gzip.compress(onto.encode()))
    assert read_project(path)["sequences"]["ref-seq"]["objectMaskClips"][0]["assignedTo"] == ["AE.ADBE Opacity"]
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music, project_file=read_project(path))
    pl = plan.build_plan(blue, mapping.auto_map(blue, p, s2["songId"]), p, s2["songId"], ref_music, tgt_music)
    assert [a.get("assignTo") for x in pl["placements"] for a in x["uiAssist"] if a["action"] == "object_mask"] == ["opacity"]



def test_strict_mode_keeps_the_masters_cut_times_and_the_decision_record(world):
    """Strict: same song times as the master (only footage changes), trimmed at the song's end, nothing filled.
    Adaptive (default) still follows the target's sections. The Decision Record lists observed facts only."""
    from stylecut import decisions
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music)
    perf = [s for s in blue["slots"] if s["role"] == "performance"]
    chorus_slot, last_slot = perf[1], perf[2]
    # target: longer verse, and shorter overall (ends at 20 s of song time)
    tgt_music = music_analysis(150, [("verse", 6), ("chorus", 4), ("verse", 2)])  # 19.2 s, shorter than the master
    m = mapping.auto_map(blue, p, s2["songId"])

    strict = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music, mode="strict", fill_unmatched_sections=True)
    by = {x["slotId"]: x for x in strict["placements"]}
    assert strict["mode"] == "strict" and strict["decisionModes"] == {"cut": "strict"}
    assert abs(by[chorus_slot["slotId"]]["startSec"] - 10.0) < 1e-6          # master's own time, not the target chorus
    assert by[chorus_slot["slotId"]]["mappingMethod"] == "strict" and by[chorus_slot["slotId"]]["decisionModes"]["cut"] == "strict"
    assert by[chorus_slot["slotId"]]["takeId"] == takes[(s2["songId"], angles[1]["angleId"])]["takeId"]  # target footage
    assert abs(by[chorus_slot["slotId"]]["sourceInSec"] - (8.0 + 2.0)) < 1e-6   # lip-sync from the target take's offset
    assert by[last_slot["slotId"]]["endSec"] <= 2.0 + tgt_music["durationSec"] + 1e-6   # trimmed, not stretched
    assert any("trimmed" in w for w in by[last_slot["slotId"]]["warnings"])
    assert not any("~" in x["slotId"] for x in strict["placements"])            # never fills sections
    assert schema.errors("GenerationPlan", strict) == []

    adaptive = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music)
    a_ch = next(x for x in adaptive["placements"] if x["slotId"] == chorus_slot["slotId"])
    assert adaptive["mode"] == "adaptive" and a_ch["mappingMethod"] == "section" and abs(a_ch["startSec"] - (2.0 + 9.6)) < 1 / 30 + 1e-6

    # per-decision mix: adaptive production, strict cuts
    mixed = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music, mode="adaptive", decision_modes={"cut": "strict"})
    assert mixed["mode"] == "adaptive" and mixed["decisionModes"]["cut"] == "strict"
    assert abs(next(x for x in mixed["placements"] if x["slotId"] == chorus_slot["slotId"])["startSec"] - 10.0) < 1e-6

    rec = decisions.record_from_blueprint(blue, ref_music, {a["angleId"]: a["name"] for a in angles})
    kinds = rec["counts"]
    assert kinds["cut"] == 4 and kinds["shot"] == 4 and kinds["look"] == 1 and kinds["mask"] == 0
    cut = next(d for d in rec["decisions"] if d["kind"] == "cut" and d["slotId"] == chorus_slot["slotId"])
    assert cut["context"]["section"] == "chorus" and cut["context"]["onBeat"] is True
    assert all(d["certainty"] == "observed" and d["inferredObjective"] is None and d["approved"] is None
               and d["source"] == "reference_edit" for d in rec["decisions"])
    assert any("Close" in d["observed"] for d in rec["decisions"] if d["kind"] == "shot")
    assert any("Glow" in d["observed"] for d in rec["decisions"] if d["kind"] == "look")


def test_not_my_style_is_left_out_of_generated_songs(world):
    """Decisions marked "not my style" are left out (look, text) or flagged for a hand edit (cut, shot); nothing is
    invented in their place. Unreviewed and approved decisions are copied as before."""
    from stylecut import decisions
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music)
    tgt_music = music_analysis(150, [("verse", 6), ("chorus", 4), ("verse", 2)])
    m = mapping.auto_map(blue, p, s2["songId"])
    rec = decisions.record_from_blueprint(blue, ref_music, {a["angleId"]: a["name"] for a in angles})
    look = next(d for d in rec["decisions"] if d["kind"] == "look")
    shot = next(d for d in rec["decisions"] if d["kind"] == "shot" and d["slotId"] != look["slotId"] and d["role"] == "performance")
    assert "Glow" in look["effects"][0] and shot.get("angleName")
    look["approved"], shot["approved"] = False, False
    base = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music)
    out = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music, rejected=decisions.rejections(rec))
    b = {x["slotId"]: x for x in base["placements"]}
    o = {x["slotId"]: x for x in out["placements"]}
    assert any("Glow" in str(c.get("matchName")) for c in b[look["slotId"]]["components"])
    assert not any("Glow" in str(c.get("matchName")) for c in o[look["slotId"]]["components"])
    assert any("not your style" in w for w in o[look["slotId"]]["warnings"])
    assert o[shot["slotId"]]["takeId"] == b[shot["slotId"]]["takeId"]          # kept, not replaced by a guess
    assert o[shot["slotId"]]["confidence"] == "manual_review"
    assert set(o) == set(b)                                                    # nothing else dropped
    assert schema.errors("GenerationPlan", out) == []


def test_mode_previews_render_both_modes_without_saving_plans(world, tmp_path):
    """Strict vs Adaptive rough cuts of the same part of a target song, for the phone. Nothing is saved as a plan."""
    import subprocess
    from stylecut import media as md, workflows
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    prod_dir = tmp_path / "Productions" / "Promo"
    p.save(prod_dir)
    ff = md._bin("ffmpeg")
    for ang in angles:
        f = prod_dir / f"Songs/{s2['folderName']}/{ang['folderName']}/take.mov"
        f.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=180x320:rate=30", "-t", "30",
                        "-pix_fmt", "yuv420p", str(f)], check=True)
    a = prod_dir / f"Songs/{s2['folderName']}/Audio/{s2['name']}.wav"
    a.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=25", str(a)], check=True)
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    tgt_music = music_analysis(150, [("verse", 6), ("chorus", 4), ("verse", 2)])
    (prod_dir / "Metadata" / "MusicAnalysis").mkdir(parents=True, exist_ok=True)
    (prod_dir / "Metadata" / "MusicAnalysis" / f"{s1['songId']}.json").write_text(json.dumps(ref_music))
    (prod_dir / "Metadata" / "MusicAnalysis" / f"{s2['songId']}.json").write_text(json.dumps(tgt_music))
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music)
    (tmp_path / "bp.json").write_text(json.dumps(blue))
    r = workflows.mode_previews({"productionDir": str(prod_dir), "blueprintPath": str(tmp_path / "bp.json"),
                                 "songId": s2["songId"], "mediaDir": str(tmp_path / "media")})
    assert [e["id"] for e in r["entries"]] == ["adaptive", "strict"]
    assert r["where"].startswith("the chorus") and r["same"] is False      # the chorus moved in this song
    for e in r["entries"]:
        f = tmp_path / "media" / e["video"]
        assert f.exists() and abs(md.probe(f)["durationSec"] - r["durationSec"]) < 0.3
    assert not (prod_dir / "Metadata" / "Plans").exists()


def test_adaptive_leaves_out_sections_the_song_does_not_have(world):
    """Target with a bridge where the master has its second verse: those clips are left out with a plain reason
    (never placed by beat count on top of another section), a clip ending at a section change ends at its own
    section's end, and nothing is placed with no length."""
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music)
    tgt_music = music_analysis(96, [("verse", 2), ("chorus", 4), ("bridge", 2)])   # verse 5 s, chorus 5-15, bridge
    m = mapping.auto_map(blue, p, s2["songId"])
    out = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music)
    perf = sorted((x for x in out["placements"] if x["role"] == "performance"), key=lambda x: x["startSec"])
    assert all(x["endSec"] - x["startSec"] > 1 / 30 for x in out["placements"])
    chorus = next(x for x in perf if x["refStartSec"] == 10.0)
    assert abs(chorus["startSec"] - (2.0 + 5.0)) < 1 / 30 and abs(chorus["endSec"] - (2.0 + 15.0)) < 1 / 30
    assert not any(x["refStartSec"] == 18.0 for x in perf)                        # the master's second verse
    assert any("no second verse" in w for w in out["warnings"])
    assert any("bridge" in w and "no reference counterpart" in w for w in out["warnings"])


def test_a_take_of_only_part_of_the_song_is_flagged_where_it_runs_out(world):
    p, songs, angles, takes, intro = world
    s1, s2, s3 = songs
    seq = reference_sequence(p, songs, angles, intro)
    music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(seq, p, s1["songId"], music)
    # Song Two was recorded only for its first 10 s (the user picked a clip): the takes are 12 s long (2 s lead)
    for ang in angles:
        t = takes[(s2["songId"], ang["angleId"])]
        p.asset(t["assetId"])["durationSec"] = 12.0
    m = mapping.auto_map(blue, p, s2["songId"])
    pl = plan.build_plan(blue, m, p, s2["songId"], music, music)
    perf = [x for x in pl["placements"] if x["role"] == "performance"]
    late = [x for x in perf if any("take ends" in w for w in x["warnings"])]
    early = [x for x in perf if x["startSec"] - 2.0 + 0.1 < 8.0 and x["endSec"] - 2.0 <= 10.0]
    assert late, [x["warnings"] for x in perf]
    assert all(x["confidence"] in ("low", "manual_review") for x in late)
    assert not any(any("take ends" in w for w in x["warnings"]) for x in early)


def test_cuts_follow_the_drums_at_the_creators_exact_offset(world, tmp_path):
    """Anchors end to end: the master's cuts sit 2 frames after a snare that is itself on the beat, so the master
    can't tell drums from beat -> a phone question; until answered the beat is kept. Answering "to the drums" puts
    each cut 2 frames after this song's snare (which plays a little after its beat), never "corrected" onto it."""
    from stylecut import workflows
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    prod_dir = tmp_path / "Productions" / "Promo"
    p.save(prod_dir)
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    two = 2 / 30
    ref_music["hits"] = [{"t": round(b - two, 4), "kind": "snare", "strength": 0.9} for b in ref_music["beatTimes"]]
    tgt_music = music_analysis(150, [("verse", 4), ("chorus", 4), ("verse", 4)])
    late = 0.05                                    # this song's snare plays 50 ms after its beat
    tgt_music["hits"] = [{"t": round(b + late, 4), "kind": "snare", "strength": 0.9} for b in tgt_music["beatTimes"]]
    md = prod_dir / "Metadata" / "MusicAnalysis"
    md.mkdir(parents=True, exist_ok=True)
    (md / f"{s1['songId']}.json").write_text(json.dumps(ref_music))
    (md / f"{s2['songId']}.json").write_text(json.dumps(tgt_music))
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music)
    (tmp_path / "bp.json").write_text(json.dumps(blue))
    params = {"productionDir": str(prod_dir), "blueprintPath": str(tmp_path / "bp.json"), "targetSongIds": [s2["songId"]]}

    def cuts():
        r = workflows.plan_generation(params)
        pl = json.loads(open(r["plans"][0]["planPath"]).read())
        lead = blue.get("songStartSec", 0.0)
        return sorted(x["startSec"] - lead for x in pl["placements"] if x["role"] == "performance")

    before = cuts()
    q = workflows.replication_questions({"productionDir": str(prod_dir)})
    assert [x["questionId"] for x in q["questions"] if x.get("topic") == "anchor"] == ["anchor-cut"]
    beats = tgt_music["beatTimes"]
    assert all(min(abs(c - b) for b in beats) < 1e-3 for c in before if c > 0)   # on this song's beats, as before
    workflows.set_anchor_rule({"productionDir": str(prod_dir), "kind": "cut", "rule": "hit", "note": "I cut on the snare"})
    after = cuts()
    assert [x for x in workflows.replication_questions({"productionDir": str(prod_dir)})["questions"]
            if x.get("topic") == "anchor"] == []
    moved = [c for c in after if c > 0]
    assert moved and all(min(abs(c - (b + late + two)) for b in beats) < 1 / 30 for c in moved)
    rec = json.loads((prod_dir / "Metadata" / "DecisionRecord.json").read_text())
    said = {a["says"] for d in rec["decisions"] for a in (d.get("anchor") or {}).values()}
    assert "2 frames after the snare" in said
    assert "I cut on the snare" in (prod_dir / "Metadata" / "Tips.jsonl").read_text()
    r = workflows.plan_generation(params)
    wq = workflows.word_questions({"productionDir": str(prod_dir), "planPath": r["plans"][0]["planPath"],
                                   "blueprintPath": str(tmp_path / "bp.json")})
    assert wq["questions"] == [] and wq["cases"] == 0          # no "some words" text in this master: nothing to ask


def test_anchor_previews_show_your_master_and_both_readings(world, tmp_path):
    import subprocess
    from stylecut import media as mdia, workflows
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    prod_dir = tmp_path / "Productions" / "Promo"
    p.save(prod_dir)
    ff = mdia._bin("ffmpeg")
    for s in (s1, s2):
        for ang in angles:
            f = prod_dir / f"Songs/{s['folderName']}/{ang['folderName']}/take.mov"
            f.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=180x320:rate=30", "-t", "30",
                            "-pix_fmt", "yuv420p", str(f)], check=True)
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    ref_music["hits"] = [{"t": round(b - 2 / 30, 4), "kind": "snare", "strength": 0.9} for b in ref_music["beatTimes"]]
    tgt_music = music_analysis(150, [("verse", 4), ("chorus", 4), ("verse", 4)])
    tgt_music["hits"] = [{"t": round(b + 0.1, 4), "kind": "snare", "strength": 0.9} for b in tgt_music["beatTimes"]]
    md = prod_dir / "Metadata" / "MusicAnalysis"
    md.mkdir(parents=True, exist_ok=True)
    (md / f"{s1['songId']}.json").write_text(json.dumps(ref_music))
    (md / f"{s2['songId']}.json").write_text(json.dumps(tgt_music))
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music)
    (tmp_path / "bp.json").write_text(json.dumps(blue))
    workflows.plan_generation({"productionDir": str(prod_dir), "blueprintPath": str(tmp_path / "bp.json"),
                               "targetSongIds": [s2["songId"]]})
    r = workflows.anchor_previews({"productionDir": str(prod_dir), "blueprintPath": str(tmp_path / "bp.json"),
                                   "songId": s2["songId"], "mediaDir": str(tmp_path / "media"), "kind": "cut"})
    assert [e["id"] for e in r["entries"]] == ["master", "hit", "beat"] and r["differ"] >= 1 and not r["same"]
    for e in r["entries"]:
        assert (tmp_path / "media" / e["video"]).exists()
    po = workflows.anchor_previews({"productionDir": str(prod_dir), "blueprintPath": str(tmp_path / "bp.json"),
                                    "songId": s2["songId"], "mediaDir": str(tmp_path / "media"), "kind": "cut",
                                    "plansOnly": True})
    hit = json.loads(open(po["planPaths"]["hit"]).read())
    assert hit["preview"] and "StyleCut preview (to the drums)" in hit["sequenceName"] and po["startSec"] == r["startSec"]
    src = tmp_path / "media" / r["entries"][1]["video"]
    t = workflows.trim_previews({"mediaDir": str(tmp_path / "trim"), "clips": [
        {"src": str(src), "startSec": 1.0, "durationSec": 2.0, "name": "a.mp4"},
        {"src": str(tmp_path / "missing.mp4"), "startSec": 0, "durationSec": 1, "name": "b.mp4"}]})
    assert t["made"] == ["a.mp4"] and "b.mp4" in t["failed"]


def test_new_song_starts_where_the_creator_chose(world):
    """Song startAtSec: the master's song time moves over to start there (not by sections), in Adaptive and Strict."""
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music)
    perf = [s for s in blue["slots"] if s["role"] == "performance"]
    tgt_music = music_analysis(150, [("intro", 8), ("verse", 6), ("chorus", 4), ("verse", 6)])
    m = mapping.auto_map(blue, p, s2["songId"])
    p.song(s2["songId"])["startAtSec"] = 16.0
    for mode in ("adaptive", "strict"):
        pl = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music, mode=mode, fill_unmatched_sections=True)
        by = {x["slotId"]: x for x in pl["placements"]}
        ch = by[perf[1]["slotId"]]
        lead = blue["songStartSec"]
        # the master's stretch of song, moved: same sequence time as in the master; the song plays from 16 s
        assert abs(ch["startSec"] - (perf[1]["start"]["songSec"] - (blue["songInSec"] or 0) + lead)) < 1 / 30 + 1e-6, mode
        song = next(x for x in pl["placements"] if x["role"] == "song_audio")
        assert abs(song["sourceInSec"] - (16.0 + song["startSec"] - lead)) < 1 / 30 + 1e-6, mode
        assert not any("not covered" in w for w in pl["warnings"]), mode
        assert not any("~" in x["slotId"] for x in pl["placements"])
    del p.song(s2["songId"])["startAtSec"]


def test_learning_again_keeps_slot_ids(world):
    """A new snapshot gives every clip a new ref. Learning again must keep each clip's slot id (same sequence, track,
    times and name), or the words StyleCut Bridge read on screen (MasterWords.json, keyed by slot id) are lost
    (live short2, 2026-12-10: "no on-screen word could be matched to a sung word" after Learn again)."""
    import copy
    p, songs, angles, takes, intro = world
    s1 = songs[0]
    seq = reference_sequence(p, songs, angles, intro)
    music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    first = bp.build_blueprint(seq, p, s1["songId"], music)
    again = copy.deepcopy(seq)
    n = 0
    for t in again.get("videoTracks", []) + again.get("audioTracks", []):
        for c in t.get("items") or t.get("clips") or []:
            if c.get("ref"):
                c["ref"] = f"clip-new{n}"
                n += 1
    assert n
    second = bp.build_blueprint(again, p, s1["songId"], music, previous=first)
    assert [s["slotId"] for s in second["slots"]] == [s["slotId"] for s in first["slots"]]
    assert second["version"] == first["version"] + 1
    fresh = bp.build_blueprint(again, p, s1["songId"], music)   # no previous: the new refs
    assert any(s["slotId"].startswith("clip-new") for s in fresh["slots"])


def test_recorded_part_is_the_start_point(world):
    """Live Full Test (2026-12-12): the phone recorded only 0-30 s of each song (recordEndSec, no startAtSec), the two
    songs shared no section names, and every clip was "left out": song 2 came out as an empty sequence. A recorded
    part is where the song starts, like startAtSec."""
    p, songs, angles, takes, intro = world
    s1, s2, _ = songs
    seq = reference_sequence(p, songs, angles, intro)
    ref_music = music_analysis(120, [("verse", 4), ("chorus", 4), ("verse", 4)])
    blue = bp.build_blueprint(seq, p, s1["songId"], ref_music)
    tgt_music = music_analysis(80, [("intro", 4), ("B", 8), ("C", 6), ("bridge", 8)])
    m = mapping.auto_map(blue, p, s2["songId"])
    song = p.song(s2["songId"])
    assert plan.song_start_point(song) is None
    without = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music, mode="adaptive")
    assert not [x for x in without["placements"] if x["role"] == "performance"]
    song["recordEndSec"] = 30.0
    assert plan.song_start_point(song) == 0.0
    song["recordStartSec"] = 12.0
    assert plan.song_start_point(song) == 12.0
    song["startAtSec"] = 5.0
    assert plan.song_start_point(song) == 5.0     # the creator's own start wins
    del song["startAtSec"], song["recordStartSec"]
    made = plan.build_plan(blue, m, p, s2["songId"], ref_music, tgt_music, mode="adaptive")
    perf_in = [x for x in made["placements"] if x["role"] == "performance"]
    assert len(perf_in) == len([s for s in blue["slots"] if s["role"] == "performance"])
    del song["recordEndSec"]
