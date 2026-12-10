"""The optional AI layer: off by default, local-only unless external use is allowed, and only cited inferences."""
import json

from stylecut import reasoning, workflows


REC = {"recordId": "r", "decisions": [
    {"decisionId": "a", "kind": "cut", "observed": "Close starts at 10.00s (chorus, beat 0.0) on the beat",
     "context": {"section": "chorus", "beatInSection": 0, "onBeat": True}},
    {"decisionId": "b", "kind": "look", "observed": "Close: effects: Glow", "context": {"section": "chorus"}},
]}


class Fake:
    name, external, model = "fake", False, "m"

    def __init__(self, raw):
        self.raw, self.calls = raw, []

    def available(self):
        return True, "fake model"

    def complete(self, system, user, schema=None):
        self.calls.append(user)
        return self.raw


def test_ai_off_lists_facts_only():
    out = reasoning.interpret(REC, None, reasoning.NoModel())
    assert out["aiUsed"] is False and out["inferences"] == [] and out["objective"] is None
    assert [f["id"] for f in out["facts"]] == ["D1", "D2"]


def test_inferences_must_cite_observed_facts():
    fake = Fake({"objective": "Lift the chorus", "questions": ["Is the glow only for choruses?"], "inferences": [
        {"statement": "Cuts to the close-up land on the downbeat of the chorus", "basedOn": ["D1"], "confidence": 1.4},
        {"statement": "Add a whip pan before every chorus", "basedOn": ["X9"], "confidence": 0.9},   # invented
        {"statement": "The editor likes lens flares", "basedOn": [], "confidence": 0.5},              # cites nothing
    ]})
    out = reasoning.interpret(REC, {"experiments": [{"experimentId": "e", "subject": "effect:Blur", "experimentStatus": "abandoned"}]}, fake)
    assert "E1: while editing, tried effect:Blur" in fake.calls[0]
    assert out["aiUsed"] and out["objective"] == "Lift the chorus"
    assert [i["statement"] for i in out["inferences"]] == ["Cuts to the close-up land on the downbeat of the chorus"]
    assert out["inferences"][0]["confidence"] == 1.0 and out["inferences"][0]["approved"] is None
    assert len(out["dropped"]) == 2 and "dropped" in out["status"]


def test_external_and_remote_providers_are_refused_unless_allowed():
    assert reasoning.Anthropic(allow_external=False).available()[0] is False
    assert reasoning.Ollama("llama3.1", "http://example.com:11434").available() == (
        False, "the local-model address must be on this Mac (127.0.0.1)")
    assert isinstance(reasoning.provider_from_config({}), reasoning.NoModel)
    assert reasoning.provider_from_config({"provider": "anthropic"}).model == "claude-sonnet-5-5"


def test_interpret_master_workflow_writes_interpretation(tmp_path):
    prod = tmp_path / "Productions" / "P"
    (prod / "Metadata").mkdir(parents=True)
    (prod / "Metadata" / "DecisionRecord.json").write_text(json.dumps(REC))
    (tmp_path / ".backend").mkdir()
    (tmp_path / ".backend" / "ai.json").write_text(json.dumps({"provider": "anthropic"}))  # not allowed externally
    st = workflows.ai_status({"productionDir": str(prod)})
    assert st["provider"] == "anthropic" and st["available"] is False and st["external"] is True
    r = workflows.interpret_master({"productionDir": str(prod)})
    out = json.loads((prod / "Metadata" / "Interpretation.json").read_text())
    assert r["aiUsed"] is False and out["recordId"] == "r" and len(out["facts"]) == 2
    assert "allowExternal" in out["status"]


def test_decision_previews_share_clips_and_add_the_target_song(tmp_path):
    from stylecut import decisions
    cuts = []
    rec = {"decisions": [
        {"decisionId": "c", "kind": "cut", "slotId": "s1", "observed": "Close starts at 10.00s", "approved": None,
         "context": {"section": "chorus", "beatInSection": 0, "onBeat": True}, "evidence": [{"atSec": 10.0}]},
        {"decisionId": "s", "kind": "shot", "slotId": "s1", "observed": "Close: camera setup Close", "approved": None,
         "context": {"section": "chorus"}, "evidence": [{"atSec": 10.0}]},
        {"decisionId": "w", "kind": "cut", "slotId": "s0", "observed": "Wide starts at 2.00s", "approved": True,
         "context": {}, "evidence": [{"atSec": 2.0}]},
    ]}
    out = decisions.preview_entries(rec, "/m.mp4", tmp_path, cutter=lambda *a: cuts.append(a),
                                    target={"video": "/t.mp4", "songName": "Song Two", "placements": {"s1": 11.6}})
    assert [e["id"] for e in out] == ["c", "s", "w"]                      # open ones first
    assert out[0]["video"] == out[1]["video"] == "dec-m100.mp4"           # same moment, one clip
    assert out[0]["targetVideo"] == "dec-t116.mp4" and out[0]["targetLabel"] == "Song Two"
    assert out[0]["context"] == "chorus · beat 0.0 · on the beat" and out[2]["approved"] is True
    assert len(cuts) == 3 and cuts[0][2] == 8.5 and cuts[0][3] == 4.0   # 1.5 s before, 4 s long
    assert "targetVideo" not in out[2]


# ---- anchors and word choice (Claude Sonnet proposes, the creator decides on the phone)

ANCH_REC = {"decisions": [{"decisionId": "d1", "kind": "cut", "observed": "Wide starts at 2.00s", "context": {},
                           "anchor": {"start": {"says": "2 frames after the snare"}}}],
            "anchorRules": {"cut": {"rule": "beat", "source": "ask", "evidence": "0 on a drum hit between beats"}}}


def test_anchor_reading_must_cite_facts_and_includes_tips():
    fake = Fake({"readings": [{"kind": "cut", "lean": "hit", "reason": "Every cut sits 2 frames after a snare.",
                               "basedOn": ["D1", "T1"]},
                              {"kind": "text", "lean": "beat", "reason": "not asked", "basedOn": ["D1"]},
                              {"kind": "cut", "lean": "hit", "reason": "no evidence", "basedOn": ["X9"]}]})
    out = reasoning.read_anchors(ANCH_REC, ["cut"], fake, tips=[{"note": "I always cut on the snare"}])
    assert out["readings"] == {"cut": {"lean": "hit", "reason": "Every cut sits 2 frames after a snare.",
                                       "basedOn": ["D1", "T1"]}}
    sent = fake.calls[0]
    assert "2 frames after the snare" in sent and "I always cut on the snare" in sent and "A-cut" in sent
    assert reasoning.read_anchors(ANCH_REC, ["cut"], reasoning.NoModel())["readings"] == {}


def test_failing_model_never_breaks_the_question():
    class Broken(Fake):
        def complete(self, system, user, schema=None):
            raise RuntimeError("401 not signed in")
    out = reasoning.read_anchors(ANCH_REC, ["cut"], Broken(None))
    assert out["readings"] == {} and "could not answer" in out["status"]


def test_word_choice_is_validated_against_the_new_line():
    case = {"id": "s1", "default": 4,
            "master": {"shown": "LIGHTS", "line": "We run through the city lights", "wordStart": 5, "wordCount": 1,
                       "words": [{"text": w, "start": i, "onHit": w == "lights"} for i, w in enumerate("We run through the city lights".split())]},
            "target": {"line": "Dancing in the pouring rain", "words": [{"text": w, "start": i, "onHit": w == "pouring"}
                                                                         for i, w in enumerate("Dancing in the pouring rain".split())]}}
    fake = Fake({"choices": [{"id": "s1", "wordIndex": 3, "wordCount": 1, "reason": "The master shows the word on the snare.",
                              "basedOn": ["M-s1", "C-s1"], "confidence": 0.7},
                             {"id": "s1", "wordIndex": 2, "wordCount": 3, "reason": "too many words", "basedOn": ["M-s1"],
                              "confidence": 0.5}]})
    out = reasoning.choose_words([case], fake)
    assert out["choices"]["s1"]["wordIndex"] == 3 and out["choices"]["s1"]["wordCount"] == 1
    assert "(on a drum hit)" in fake.calls[0]
    bad = Fake({"choices": [{"id": "s1", "wordIndex": 9, "wordCount": 1, "reason": "x", "basedOn": ["C-s1"], "confidence": 1}]})
    assert reasoning.choose_words([case], bad)["choices"] == {}


class FakeEyes(Fake):
    def complete(self, system, user, schema=None, images=None):
        self.calls.append((user, images))
        return self.raw


def test_the_watcher_looks_at_the_step_picture_and_only_judges_the_step(tmp_path):
    pic = tmp_path / "after.png"
    pic.write_bytes(b"\x89PNG")
    fake = FakeEyes({"verdict": "not_done", "seen": "A Claude window covers Premiere.", "cause": "covered_by_other_app",
                     "recovery": "retry", "sizeLooks": "not_applicable",
                     "tellUser": "Another app was in front; trying again."})
    out = reasoning.watch_step({"goal": "set the clip's speed to 60 %", "bridgeDetail": "Premiere lost focus",
                                "frontApp": "Claude", "status": "unverified"}, str(pic), fake)
    assert out["aiUsed"] and out["recovery"] == "retry" and out["cause"] == "covered_by_other_app"
    user, images = fake.calls[0]
    assert images == [str(pic)] and "60 %" in user and "Claude" in user
    # an unknown recovery is never acted on: a person looks
    fake.raw = {**fake.raw, "recovery": "delete the clip"}
    assert reasoning.watch_step({"goal": "x"}, str(pic), fake)["recovery"] == "ask_user"
    # no picture, no model call
    assert reasoning.watch_step({"goal": "x"}, None, fake)["aiUsed"] is False


def test_the_watcher_is_off_without_a_model_that_sees(tmp_path):
    (tmp_path / ".backend").mkdir()
    out = workflows.watch_steps({"root": str(tmp_path), "steps": [{"id": "a", "goal": "x", "image": "p.png"}]})
    assert out["available"] is False and out["results"] == {}
    (tmp_path / ".backend" / "ai.json").write_text(json.dumps({"provider": "ollama", "model": "llama3.1"}))
    assert workflows.watch_steps({"root": str(tmp_path), "steps": []})["available"] is False


def test_watch_steps_runs_as_a_backend_job(tmp_path, monkeypatch):
    import threading
    (tmp_path / ".backend").mkdir()
    pic = tmp_path / "a.png"
    pic.write_bytes(b"\x89PNG")
    fake = FakeEyes({"verdict": "done", "seen": "ok", "cause": "none", "recovery": "none", "tellUser": "Done."})
    monkeypatch.setattr(reasoning, "provider_from_config", lambda cfg: fake)
    out = workflows.watch_steps({"root": str(tmp_path), "steps": [{"id": "a", "goal": "x", "image": str(pic)}]},
                                progress=lambda f: None, cancel=threading.Event())
    assert out["available"] and out["results"]["a"]["verdict"] == "done"


def test_the_watcher_compares_a_new_word_with_the_original(tmp_path):
    a, b = tmp_path / "before.png", tmp_path / "after.png"
    a.write_bytes(b"\x89PNG"); b.write_bytes(b"\x89PNG")
    fake = FakeEyes({"verdict": "not_done", "seen": "MAMA, is far smaller than I was.", "cause": "other",
                     "recovery": "retry", "sizeLooks": "too_small", "tellUser": "The new word came out too small."})
    out = reasoning.watch_step({"goal": "replace the word", "before": str(a)}, str(b), fake)
    user, images = fake.calls[0]
    assert images == [str(a), str(b)] and user.startswith("Picture 1")
    assert out["sizeLooks"] == "too_small" and out["verdict"] == "not_done"
