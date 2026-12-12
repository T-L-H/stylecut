import json
from pathlib import Path

from stylecut.stepagent import NOT_EXECUTED, StepAgent, goal, is_measurement

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
BASE = {"requestId": "p1", "action": "object_mask", "sequenceId": "made", "referenceSequenceId": "ref", "slotId": "s1",
        "atSec": 3.5, "trackIndex": 2, "frameWidth": 1080, "frameHeight": 1920, "sequenceName": "Song - StyleCut",
        "tracking": "both", "assignTo": "opacity"}


def use(id, name, inp, toolset=False):
    b = {"type": "tool_use", "id": id, "name": name, "input": inp}
    if toolset:
        b["toolset_name"] = "computer"
    return b


class FakeClient:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []
        outer = self

        class Stream:
            def __init__(self, kw): self.kw = kw
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def get_final_message(self):
                outer.calls.append({**self.kw, "messages": list(self.kw["messages"])})
                r = outer.replies.pop(0)
                if isinstance(r, Exception):
                    raise r
                return r

        class Messages:
            def stream(self, **kw): return Stream(kw)

        class Beta:
            messages = Messages()

        self.beta, self.messages = Beta(), Messages()


class FakeBridge:
    def __init__(self, tmp, answers):
        self.tmp, self.answers, self.asked = tmp, answers, []

    def ask(self, req, timeout, cancelled=lambda: False):
        self.asked.append(req)
        return {"requestId": req["requestId"], **self.answers(req, self.tmp)}


def bridge_answers(req, tmp):
    if req["action"] == "computer":
        outs = []
        for i, op in enumerate(req["ops"]):
            if op["name"] in ("screenshot", "zoom"):
                p = tmp / f"shot{i}.png"; p.write_bytes(PNG); outs.append(f"image:{p}")
            elif op["name"] == "key" and op.get("text") == "bad":
                outs.append("error:unknown key bad"); break
            else:
                outs.append("OK")
        return {"status": "failed" if outs[-1].startswith("error:") else "done", "detail": "x", "opResults": outs}
    p = tmp / "after.png"; p.write_bytes(PNG)
    return {"status": "done", "detail": "mask made", "maskSeen": True, "tracked": True, "afterImage": str(p)}


def agent(tmp, replies, answers=bridge_answers):
    a = StepAgent(tmp, client=FakeClient(replies), bridge=FakeBridge(tmp, answers), model="claude-opus-5-5")
    return a


def test_claude_runs_the_script_move_checks_the_screen_and_finishes(tmp_path):
    a = agent(tmp_path, [
        {"stop_reason": "tool_use", "content": [use("t1", "script_move", {})]},
        {"stop_reason": "tool_use", "content": [use("t2", "screenshot", {}, True),
                                                use("t3", "left_click_drag", {"start_coordinate": [10, 20], "coordinate": [30, 40]}, True),
                                                use("t4", "zoom", {"region": [0, 0, 100, 50]}, True)]},
        {"stop_reason": "tool_use", "content": [use("t5", "step_done", {"status": "done", "detail": "mask on Opacity, dancer cut out"})]},
    ])
    r = a.handle(dict(BASE))
    assert r["status"] == "done" and r["maskSeen"] and r["detail"].startswith("mask on Opacity")
    assert r["agent"]["used"] and r["agent"]["scriptMoves"] == 1 and r["agent"]["clicks"] == 3
    script, comp = a.bridge.asked
    assert script["action"] == "object_mask" and script["requestId"].startswith("p1-s") and script["tracking"] == "both"
    assert comp["action"] == "computer" and comp["referenceSequenceId"] == "ref"
    assert comp["ops"][1] == {"name": "left_click_drag", "startCoordinate": [10, 20], "coordinate": [30, 40]}
    # every computer result echoes the toolset; images go back as images
    sent = a.client.calls[2]["messages"][-1]["content"]
    assert all(x["toolset_name"] == "computer" for x in sent)
    assert sent[0]["content"][0]["type"] == "image" and sent[1]["content"][0]["text"] == "OK"
    kw = a.client.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["tools"][0]["type"] == "computer_toolset_20260801"
    assert kw["fallbacks"] == "default" and "thinking" not in kw
    # the script move's picture went to Claude
    assert a.client.calls[1]["messages"][-1]["content"][0]["content"][1]["type"] == "image"


def test_after_a_failed_action_the_rest_of_the_turn_is_not_executed(tmp_path):
    a = agent(tmp_path, [
        {"stop_reason": "tool_use", "content": [use("t1", "key", {"text": "bad"}, True), use("t2", "screenshot", {}, True)]},
        {"stop_reason": "tool_use", "content": [use("t3", "step_done", {"status": "failed", "detail": "could not"})]},
    ])
    r = a.handle(dict(BASE))
    sent = a.client.calls[1]["messages"][-1]["content"]
    assert sent[0]["is_error"] and "unknown key" in sent[0]["content"]
    assert sent[1]["is_error"] and sent[1]["content"] == NOT_EXECUTED
    assert r["status"] == "failed"


def test_measurements_go_straight_to_the_bridge(tmp_path):
    a = agent(tmp_path, [])
    assert is_measurement({**BASE, "lookOnly": True})
    assert is_measurement({**BASE, "action": "set_text", "text": ""})
    r = a.handle({**BASE, "lookOnly": True})
    assert r["status"] == "done" and not a.client.calls and len(a.bridge.asked) == 1


def test_an_api_fault_hands_the_step_to_the_script_and_the_panel_gets_its_answer(tmp_path):
    a = agent(tmp_path, [RuntimeError("overloaded")])
    ua = tmp_path / ".backend" / "uiassist"
    (ua / "agent-inbox" / "p1.json").write_text(json.dumps(BASE))
    assert a.poll_once(True)
    out = json.loads((ua / "outbox" / "p1.json").read_text())
    assert out["requestId"] == "p1" and out["status"] == "done" and out["agent"]["used"] is False
    assert not (ua / "agent-acting.json").exists() and (ua / "agent-taken" / "p1.json").exists()
    assert "overloaded" in (ua / "agent-log.jsonl").read_text()


def test_not_ready_passes_through(tmp_path):
    a = agent(tmp_path, [])
    ua = tmp_path / ".backend" / "uiassist"
    (ua / "agent-inbox" / "p1.json").write_text(json.dumps(BASE))
    a.poll_once(False)
    assert json.loads((ua / "outbox" / "p1.json").read_text())["agent"]["used"] is False and not a.client.calls


def test_readiness_follows_ai_json(tmp_path):
    a = StepAgent(tmp_path)
    ok, why = a.readiness()
    assert not ok and "Claude" in why


def test_goal_names_the_step_in_plain_words():
    assert "track it both ways" in goal(BASE) and "Opacity" in goal(BASE) and "V3" in goal(BASE)
    assert '"Why can\'t I"' in goal({**BASE, "action": "set_text", "text": "Why can't I"})
    assert "60%" in goal({**BASE, "action": "set_speed", "speed": 0.6})


def test_a_refused_fallback_is_dropped_and_the_request_retried(tmp_path):
    class BadRequestError(Exception):
        pass
    a = agent(tmp_path, [BadRequestError("fallbacks not supported"),
                         {"stop_reason": "tool_use", "content": [use("t", "step_done", {"status": "done", "detail": "ok"})]}])
    assert a.handle(dict(BASE))["status"] == "done"
    assert not a.fallbacks and "fallbacks" not in a.client.calls[1]


def test_a_tracked_mask_gets_as_long_as_the_panel_allows():
    from stylecut.stepagent import bridge_timeout
    assert bridge_timeout({**BASE, "clipSec": 40}) == 1120
    assert bridge_timeout({**BASE, "clipSec": 200}) == 1920
    assert bridge_timeout({**BASE, "action": "set_text", "text": "hi"}) == 150
