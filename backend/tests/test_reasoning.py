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

    def complete(self, system, user):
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
    assert reasoning.provider_from_config({"provider": "anthropic"}).model == "claude-opus-5-5"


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
