import json

from stylecut import preferences, workflows
from stylecut.production import Production


def rec(*ds):
    return {"recordId": "r", "decisions": [dict(d) for d in ds]}


CUT_ON = {"decisionId": "c1", "kind": "cut", "slotId": "a", "observed": "A starts at 10.00s on the beat",
          "context": {"section": "chorus", "onBeat": True}, "evidence": [{"atSec": 10.0}]}
GLOW = {"decisionId": "l1", "kind": "look", "slotId": "a", "observed": "A: effects: Glow", "effects": ["Glow"],
        "context": {"section": "chorus"}, "evidence": [{"atSec": 10.0}]}
SHOT = {"decisionId": "s1", "kind": "shot", "slotId": "a", "observed": "A: camera setup Side Close-up",
        "context": {"section": "chorus"}, "evidence": [{"atSec": 10.0}]}   # old record: no angleName field


def test_only_reviewed_decisions_count_and_why_is_explained():
    r1 = rec({**CUT_ON, "approved": True}, {**GLOW, "approved": False}, {**SHOT, "approved": None})
    r2 = rec({**CUT_ON, "decisionId": "c2", "approved": True}, {**GLOW, "decisionId": "l2", "approved": False})
    prof = preferences.build_profile([{"productionId": "P1", "productionName": "EP 1", "record": r1},
                                      {"productionId": "P2", "productionName": "EP 2", "record": r2}])
    by = {p["key"]: p for p in prof["preferences"]}
    assert set(by) == {"cut:on_beat", "look:effect:glow"}            # the unreviewed shot is not evidence
    assert by["cut:on_beat"]["status"] == "my_style" and by["cut:on_beat"]["mine"] == 2
    assert by["cut:on_beat"]["confidence"] == 0.75 and "2 of 2" in by["cut:on_beat"]["why"]
    assert by["look:effect:glow"]["status"] == "not_my_style"
    assert all(p["scope"] == "production" for p in prof["preferences"])   # never global by default
    assert prof["version"] == 1
    again = preferences.build_profile([{"productionId": "P1", "record": r1}, {"productionId": "P2", "record": r2}],
                                      previous=prof)
    assert again["version"] == 1 or again["preferences"] != prof["preferences"]
    mixed = preferences.build_profile([{"productionId": "P1", "record": rec({**CUT_ON, "approved": True},
                                                                         {**CUT_ON, "decisionId": "x", "approved": False})}])
    assert mixed["preferences"][0]["status"] == "mixed" and "will not use it" in mixed["preferences"][0]["why"]


def test_hints_only_for_preferences_used_everywhere_and_learned_elsewhere():
    r1 = rec({**CUT_ON, "approved": True}, {**SHOT, "approved": True})
    prof = preferences.build_profile([{"productionId": "P1", "record": r1}],
                                     choices={"shot:setup:side close-up": {"scope": "everywhere"}})
    new = rec({**CUT_ON, "decisionId": "n1", "approved": None}, {**SHOT, "decisionId": "n2", "approved": None})
    h = preferences.hints(prof, new, "P2")
    assert set(h) == {"n2"} and "your style" in h["n2"]["text"]      # the cut preference stays in P1
    assert preferences.hints(prof, new, "P1") == {}                  # same production: nothing new to say
    assert all(d["approved"] is None for d in new["decisions"])      # a hint never approves


def test_profile_jobs_across_productions_and_notes(tmp_path):
    root = tmp_path
    dirs = []
    for name in ("EP 1", "EP 2"):
        p = Production.create(name)
        d = root / "Productions" / name
        p.save(d)
        dirs.append(d)
    (dirs[0] / "Metadata").mkdir(parents=True, exist_ok=True)
    (dirs[0] / "Metadata" / "DecisionRecord.json").write_text(json.dumps(rec({**SHOT, "approved": True})))
    (dirs[1] / "Metadata").mkdir(parents=True, exist_ok=True)
    (dirs[1] / "Metadata" / "DecisionRecord.json").write_text(json.dumps(rec({**SHOT, "decisionId": "n", "approved": None})))
    (root / ".backend" / "review").mkdir(parents=True)
    (root / ".backend" / "review" / "feedback.jsonl").write_text(
        json.dumps({"at": "t", "sequenceName": "Song 2 - StyleCut", "note": "chorus too fast"}) + "\n")
    r = workflows.editor_profile({"productionDir": str(dirs[1])})
    assert r["hints"] == {} and r["profile"]["notes"][0]["note"] == "chorus too fast"
    assert r["profile"]["notes"][0]["status"].startswith("note")
    s = workflows.set_preference({"productionDir": str(dirs[1]), "key": "shot:setup:side close-up", "scope": "everywhere"})
    assert s["preference"]["scope"] == "everywhere" and s["version"] == 2
    r = workflows.editor_profile({"productionDir": str(dirs[1])})
    assert set(r["hints"]) == {"n"}
    assert (root / "Profile" / "history" / "v1.json").exists()
    workflows.set_preference({"productionDir": str(dirs[1]), "key": "shot:setup:side close-up", "forgotten": True})
    assert workflows.editor_profile({"productionDir": str(dirs[1])})["hints"] == {}
