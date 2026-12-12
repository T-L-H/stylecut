"""Transferable techniques (transfer.py): what the creator did, where they do it, and the same in a new song."""
from stylecut import transfer

TPS = transfer.TICKS_PER_SECOND


def music(sections):
    t, secs = 0.0, []
    for label, bars in sections:
        secs.append({"label": label, "startSec": t, "endSec": t + bars * 2.0})
        t += bars * 2.0
    return {"beatTimes": [0.5 * i for i in range(int(t / 0.5) + 1)], "downbeatTimes": [2.0 * i for i in range(int(t / 2) + 1)],
            "beatsPerBar": 4, "sections": secs, "bpm": 120}


ZOOM = [{"ticks": 4 * TPS, "value": 100.0}, {"ticks": int(4.5 * TPS), "value": 150.0}]


def clip(i, t0, t1, *, zoom=False, bw=False, angle="a1"):
    comps = [{"matchName": "AE.ADBE Opacity", "index": 0, "params": [{"index": 0, "value": 100}]},
             {"matchName": "AE.ADBE Motion", "index": 1, "displayName": "Motion",
              "params": [{"index": 1, "displayName": "Scale", "value": 100.0, **({"keyframes": ZOOM} if zoom else {})}]}]
    if bw:
        comps.append({"matchName": "AE.ADBE Black & White", "index": 2, "displayName": "Black & White", "params": []})
    return {"slotId": f"s{i}", "trackKind": "video", "trackIndex": 0, "role": "performance", "angleId": angle,
            "sourceTakeId": "take", "sourceInSec": 4.0, "speed": 1.0, "components": comps,
            "start": {"songSec": t0}, "end": {"songSec": t1}}


REF = music([("verse", 4), ("chorus", 4), ("verse", 4), ("chorus", 4)])
# the creator: a zoom punch on the first beat of each chorus, Black & White once
MASTER = {"blueprintId": "b1", "slots": [clip(k, 4.0 * k, 4.0 * (k + 1), zoom=k in (2, 6), bw=k == 3) for k in range(8)]}


def learned():
    return transfer.learn(MASTER, REF, None, [], {"a1": "Close"})


def test_the_rule_comes_from_where_the_creator_did_it_and_where_they_didnt():
    doc = learned()
    zoom = next(t for t in doc["techniques"] if t["kind"] == "keyframes")
    assert zoom["moments"] == [8.0, 24.0]
    assert ["section", "chorus"] in zoom["rule"]["conditions"]
    assert zoom["rule"]["fits"] == 2 and zoom["rule"]["share"] == 1.0
    assert zoom["status"] == "ready" and zoom["timing"] == "beats"
    assert [k["beats"] for k in zoom["template"]["keyframes"]] == [0.0, 1.0]
    bw = next(t for t in doc["techniques"] if t["kind"] == "effect_chain")
    assert bw["status"] == "ask" and bw["rule"]["source"] == "one example"
    qs = transfer.questions(doc)
    assert len(qs) == 1 and qs[0]["key"] == bw["key"] and qs[0]["text"].startswith("Use Black & White")


def placement(i, t0, t1, *, zoom=False):
    c = clip(i, t0, t1, zoom=zoom)
    return {"slotId": c["slotId"], "trackKind": "video", "trackIndex": 0, "role": "performance", "takeId": "take",
            "startSec": 2.0 + t0, "endSec": 2.0 + t1, "components": c["components"], "warnings": []}


def test_a_new_song_with_an_extra_chorus_gets_the_zoom_there_too():
    tgt = music([("verse", 4), ("chorus", 4), ("verse", 4), ("chorus", 4), ("chorus", 4)])
    # the master's copy already zooms on the first two choruses; the third chorus (32 s) is new
    plan = {"placements": [placement(k, 4.0 * k, 4.0 * (k + 1), zoom=k in (2, 6)) for k in range(10)]}
    res = transfer.apply(plan, learned()["techniques"], music=tgt, lyrics=None, moves={}, angle_names={"a1": "Close"},
                         take_angles={"take": "a1"}, seq0=2.0)
    assert [a["songSec"] for a in res["added"]] == [32.0]
    p = plan["placements"][8]
    scale = next(c for c in p["components"] if c["matchName"] == "AE.ADBE Motion")["params"][0]
    assert [k["clipSec"] for k in scale["keyframes"]] == [0.0, 0.5] and [k["value"] for k in scale["keyframes"]] == [100.0, 150.0]
    assert "your rule" in p["techniques"][0]["why"]
    # Black & White waits for the creator's answer; nothing else was added anywhere
    assert any(s["why"] == "waiting for your OK on the phone" for s in res["skipped"])
    assert all("techniques" not in q for k, q in enumerate(plan["placements"]) if k != 8)


def test_rejected_and_master_only_are_never_reused():
    techs = learned()["techniques"]
    for t in techs:
        t["status"] = "rejected"
    tgt = music([("verse", 4), ("chorus", 4), ("verse", 4), ("chorus", 4), ("chorus", 4)])
    plan = {"placements": [placement(k, 4.0 * k, 4.0 * (k + 1)) for k in range(10)]}
    res = transfer.apply(plan, techs, music=tgt, lyrics=None, moves={}, angle_names={}, take_angles={}, seq0=2.0)
    assert res["added"] == []


def test_a_second_hit_follows_its_root_by_the_same_time():
    a = {"key": "A", "name": "swoosh", "kind": "layer_chain", "template": {"layer": True}, "moments": [2.0, 6.0, 10.0],
         "rule": {"conditions": [["barStart", True]], "source": "clear", "share": 1.0}}
    b = {"key": "B", "name": "echo", "kind": "keyframes", "template": {}, "moments": [2.27, 6.27, 10.27], "status": "ask",
         "rule": {"conditions": [["section", "chorus"]], "source": "only some", "share": 0.3}}
    transfer.link_follows([a, b])
    assert b["rule"]["follows"] == "A" and b["rule"]["offsetSec"] == 0.27 and b["status"] == "ready"
    ctx = {"music": music([("chorus", 4)])}
    got = transfer.choose_moments(b, ctx, [], 0.0, 8.0, by_key={"A": a, "B": b})
    assert [t for t, _ in got] == [0.27, 2.27, 4.27, 6.27]   # every bar start, 0.27 s later


def test_library_offers_only_what_the_creator_approved(tmp_path):
    doc = learned()
    transfer.save_to_library(tmp_path, "Promo", doc)
    assert transfer.from_library(tmp_path) == []
    for t in doc["techniques"]:
        t["status"] = "approved" if t["kind"] == "keyframes" else t["status"]
    transfer.save_to_library(tmp_path, "Promo", doc)
    lib = transfer.from_library(tmp_path)
    assert [t["kind"] for t in lib] == ["keyframes"] and lib[0]["fromProduction"] == "Promo"


def test_answers_survive_a_new_learn():
    first = learned()
    bw = next(t for t in first["techniques"] if t["kind"] == "effect_chain")
    bw["status"] = "rejected"
    again = transfer.learn(MASTER, REF, None, [], {"a1": "Close"}, previous=first)
    assert next(t for t in again["techniques"] if t["key"] == bw["key"])["status"] == "rejected"
    assert transfer.questions(again) == []
