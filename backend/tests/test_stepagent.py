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


def test_readiness_follows_ai_json(tmp_path, monkeypatch):
    monkeypatch.setenv("STYLECUT_HANDS_PLAN", "0")
    a = StepAgent(tmp_path)
    ok, why = a.readiness()
    assert not ok and "no API credits" in why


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


# ---- the creator's Claude plan (Claude Code + handsmcp.py), API credits when it runs out ----

import subprocess  # noqa: E402

from stylecut import handsmcp  # noqa: E402
from stylecut.stepagent import PlanHands, PlanOut, clean_env, plan_login  # noqa: E402


def test_only_a_claude_subscription_counts_as_the_plan():
    assert plan_login({"loggedIn": True, "subscriptionType": "max"}, "")[0]
    assert plan_login({"loggedIn": True}, "Login method: Claude Max account")[0]
    ok, why = plan_login({"loggedIn": True, "authMethod": "oauth_token"},
                         "Profile: credentials-file · user_oauth · profile default | Organization: X")
    assert not ok and "API account" in why
    assert not plan_login({"loggedIn": False}, "")[0]


def test_claude_code_never_gets_this_sessions_sign_in(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://proxy")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    env = clean_env()
    assert not any(k.startswith(("CLAUDE", "ANTHROPIC")) for k in env) and "PYTHONPATH" in env


class FakeRun:
    """Stands in for subprocess.run: answers `auth status`, and for `-p` plays Claude Code through handsmcp."""
    def __init__(self, tmp, play, sub="max"):
        self.tmp, self.play, self.sub, self.cmds = tmp, play, sub, []

    def __call__(self, cmd, **kw):
        self.cmds.append((cmd, kw))
        if cmd[1:3] == ["auth", "status"]:
            out = "Login method: Claude Max account" if "--text" in cmd else json.dumps({"loggedIn": True, "subscriptionType": self.sub})
            return subprocess.CompletedProcess(cmd, 0, out, "")
        return self.play(cmd, kw)


def plan_agent(tmp, play, api_replies=()):
    a = agent(tmp, list(api_replies))
    a.plan = PlanHands(tmp, "claude-opus-5-5", binary="/x/claude", runner=FakeRun(tmp, play))
    return a


def mcp_env(cmd):
    return json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]["stylecut"]


def test_a_step_runs_on_the_plan_with_stylecuts_tools(tmp_path):
    def play(cmd, kw):
        e = mcp_env(cmd)["env"]
        hands = handsmcp.Hands(Path(e["STYLECUT_ROOT"]), json.loads(Path(e["STYLECUT_STEP"]).read_text()),
                               Path(e["STYLECUT_STEP_OUT"]), bridge=FakeBridge(tmp_path, bridge_answers))
        init = handsmcp.handle(hands, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        assert init["result"]["capabilities"] == {"tools": {}}
        names = [t["name"] for t in handsmcp.handle(hands, {"id": 2, "method": "tools/list"})["result"]["tools"]]
        assert {"screenshot", "click", "script_move", "step_done"} <= set(names)
        r = handsmcp.handle(hands, {"id": 3, "method": "tools/call", "params": {"name": "script_move", "arguments": {}}})
        assert r["result"]["content"][1]["type"] == "image"
        shot = handsmcp.handle(hands, {"id": 4, "method": "tools/call", "params": {"name": "screenshot", "arguments": {}}})
        assert shot["result"]["content"][0]["mimeType"] == "image/png"
        handsmcp.handle(hands, {"id": 5, "method": "tools/call", "params": {"name": "step_done",
                                                                          "arguments": {"status": "done", "detail": "checked"}}})
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"type": "result", "is_error": False, "num_turns": 4}), "")
    a = plan_agent(tmp_path, play)
    r = a.handle(dict(BASE))
    assert r["status"] == "done" and r["maskSeen"] and r["agent"]["billing"] == "plan"
    cmd, kw = a.plan.runner.cmds[-1]
    assert cmd[1] == "-p" and cmd[cmd.index("--tools") + 1] == "" and "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--allowedTools") + 1] == "mcp__stylecut" and not any(k.startswith("ANTHROPIC") for k in kw["env"])
    assert not a.client.calls   # no API credits spent


def test_when_the_plan_runs_out_the_api_finishes_the_step_knowing_what_was_done(tmp_path):
    plan_bridge = FakeBridge(tmp_path, bridge_answers)

    def play(cmd, kw):
        e = mcp_env(cmd)["env"]
        hands = handsmcp.Hands(Path(e["STYLECUT_ROOT"]), json.loads(Path(e["STYLECUT_STEP"]).read_text()),
                               Path(e["STYLECUT_STEP_OUT"]), bridge=plan_bridge)
        hands.call("script_move", {})
        return subprocess.CompletedProcess(cmd, 1, json.dumps({"is_error": True, "result": "Claude AI usage limit reached"}), "")
    a = plan_agent(tmp_path, play, [
        {"stop_reason": "tool_use", "content": [use("t1", "step_done", {"status": "done", "detail": "mask was there; on Opacity"})]}])
    r = a.handle(dict(BASE))
    assert r["status"] == "done" and r["agent"]["billing"] == "api" and r["maskSeen"]
    first = a.client.calls[0]["messages"][0]["content"][0]["text"]
    assert "usage limit" in first and "script_move" in first and "never make a second mask" in first
    assert not a.plan.usable() and "usage limit" in a.plan.status()[1]   # paused for a while: next steps go to the API
    routines = [q for q in plan_bridge.asked + a.bridge.asked if q["action"] == "object_mask"]
    assert len(routines) == 1   # the routine ran once only


def test_handsmcp_maps_its_tools_to_the_bridges_safe_actions():
    assert handsmcp.to_op("click", {"coordinate": [1, 2], "count": 2}) == {"name": "double_click", "coordinate": [1, 2]}
    assert handsmcp.to_op("click", {"coordinate": [1, 2], "button": "right"})["name"] == "right_click"
    assert handsmcp.to_op("drag", {"start": [1, 2], "end": [3, 4]}) == {"name": "left_click_drag", "startCoordinate": [1, 2], "coordinate": [3, 4]}
    assert handsmcp.to_op("wait", {"seconds": 2}) == {"name": "wait", "duration": 2.0}


def test_goal_names_audio_track_and_clip():
    from stylecut.stepagent import goal
    g = goal({"action": "set_speed", "trackIndex": 4, "trackKind": "audio", "atSec": 0.03, "speed": 0.6,
              "clipName": "Swoosh 04 - 02.wav", "sequenceName": "S"})
    assert "A5 (an audio track)" in g and "Swoosh 04 - 02.wav" in g and "60%" in g and "V5" not in g


def test_fix_goal_carries_the_phone_note():
    from stylecut.stepagent import goal
    g = goal({"action": "fix", "note": "make the words bigger", "sequenceName": "Song B - StyleCut"})
    assert "make the words bigger" in g and "Song B - StyleCut" in g and "do not call script_move" in g


def test_fix_without_claude_asks_the_creator(tmp_path, monkeypatch):
    monkeypatch.setenv("STYLECUT_HANDS_PLAN", "0")
    from stylecut.stepagent import StepAgent
    a = StepAgent(tmp_path)
    a.client, a.plan = None, None
    r = a.handle({"requestId": "r1", "action": "fix", "note": "x"})
    assert r["status"] == "needs_user" and "by hand" in r["detail"]


def test_claudes_checks_become_the_panels_fields():
    from stylecut.stepagent import checked_facts
    assert checked_facts({"status": "done", "maskMade": "yes", "maskOnOpacity": "no", "tracked": "yes"}) == \
        {"maskSeen": True, "maskAssigned": False, "tracked": True, "checkedBy": "claude"}
    assert checked_facts({"status": "done", "maskMade": "not_checked"}) == {}


def test_master_font_is_kept_and_given_to_later_lines():
    from stylecut.stepagent import checked_facts, goal
    assert checked_facts({"masterFont": " Vampire Wars Italic, 100 "})["masterFont"] == "Vampire Wars Italic, 100"
    g = goal({"action": "set_text", "template": True, "text": "x", "original": "y", "atSec": 1, "trackIndex": 1,
              "masterFont": "Vampire Wars Italic, 100"})
    assert "Vampire Wars Italic, 100" in g and "script_move" in g
