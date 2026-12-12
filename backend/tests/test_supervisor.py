"""The supervisor (docs/SUPERVISOR.md): rules over the Bridge heartbeat, queue and panel journal; AI look; recovery."""
import json
from pathlib import Path

from stylecut import supervisor as S
from stylecut.supervisor import Supervisor, observe, signals

NOW = 1_800_000_000.0


def iso(t):
    return S._iso(t)


def setup(tmp: Path, *, run=None, hb=None, inbox=(), taken=(), age=0):
    ua = tmp / ".backend" / "uiassist"
    for d in ("inbox", "outbox", "taken", "live"):
        (ua / d).mkdir(parents=True, exist_ok=True)
    if run is not None:
        (ua / "run.json").write_text(json.dumps(run))
    if hb is not None:
        (ua / "bridge.json").write_text(json.dumps(hb))
    for name, body in inbox:
        p = ua / "inbox" / name
        p.write_text(body if isinstance(body, str) else json.dumps(body))
        import os
        os.utime(p, (NOW - age, NOW - age))
    for name, body in taken:
        (ua / "taken" / name).write_text(json.dumps(body))
    return ua


def good_req(rid="r1", **kw):
    return {"requestId": rid, "action": "set_speed", "sequenceId": "s", "referenceSequenceId": "ref", "slotId": "x",
            "atSec": 1.0, "trackIndex": 0, "frameWidth": 2160, "frameHeight": 3840, **kw}


RUNNING = {"state": "running", "step": 3, "steps": 10, "action": "set_speed", "updatedAt": iso(NOW - 5)}
ALIVE = {"at": iso(NOW - 1), "frontApp": "Adobe Premiere Pro 2027"}
UP = {"bridge": True, "premiere": True, "crashReporter": False}


class NoAI:
    name, external = "none", False

    def available(self):
        return False, "off"


class FakeAI:
    name, external, model = "fake", False, "fake"

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def available(self):
        return True, "fake"

    def complete(self, system, user, schema=None, images=None):
        self.calls.append({"user": user, "images": images})
        return self.answer


def sup(tmp, procs=UP, provider=None, launched=None):
    s = Supervisor(tmp, procs=lambda: procs, provider=provider or NoAI(), clock=lambda: NOW,
                   launcher=lambda app: (launched.append(app) if launched is not None else None))
    s.interval = 0
    return s


def kinds(sigs):
    return sorted(x["kind"] for x in sigs)


def test_quiet_when_all_is_well(tmp_path):
    setup(tmp_path, run=RUNNING, hb={**ALIVE, "acting": {"requestId": "r1", "since": iso(NOW - 3)}})
    assert signals(observe(tmp_path, NOW, UP)) == []


def test_unreadable_request_is_moved_aside_and_answered(tmp_path):
    # live run 11: an assign-only request without frameWidth/frameHeight blocked the Bridge's queue for 20 min
    bad = good_req("lost1")
    del bad["frameWidth"], bad["frameHeight"]
    ua = setup(tmp_path, run=RUNNING, hb=ALIVE, inbox=[("a.json", bad), ("b.json", good_req("r2"))], age=5)
    st = sup(tmp_path).tick()
    assert "unreadable_request" in st["acted"]
    assert not (ua / "inbox" / "a.json").exists() and (ua / "inbox" / "b.json").exists()
    assert json.loads((ua / "outbox" / "lost1.json").read_text())["status"] == "failed"


def test_stuck_queue_restarts_bridge_once(tmp_path):
    setup(tmp_path, run=RUNNING, hb=ALIVE, inbox=[("a.json", good_req())], age=120)
    launched = []
    s = sup(tmp_path, launched=launched)
    assert "queue_stuck" in kinds(signals(observe(tmp_path, NOW, UP)))
    s.tick()
    s.tick()   # cooldown: no second restart
    assert len(launched) == 1


def test_lost_request_is_queued_again_from_the_bridges_copy(tmp_path):
    run = {**RUNNING, "waitingFor": "r9", "waitingSince": iso(NOW - 60), "waitMs": 120000}
    ua = setup(tmp_path, run=run, hb=ALIVE, taken=[("r9.json", good_req("r9"))])
    st = sup(tmp_path).tick()
    assert "request_lost" in st["acted"]
    assert (ua / "inbox" / "r9.json").exists()


def test_lost_request_without_copy_is_skipped(tmp_path):
    run = {**RUNNING, "waitingFor": "r9", "waitingSince": iso(NOW - 60), "waitMs": 120000}
    ua = setup(tmp_path, run=run, hb=ALIVE)
    sup(tmp_path).tick()
    assert json.loads((ua / "control.json").read_text())["skip"] == "r9"


def test_crash_recovery_reopens_premiere_loads_the_panel_and_sees_the_run_carry_on(tmp_path):
    prproj = tmp_path / "short2_1 (StyleCut 27.0 copy)_1.prproj"
    prproj.write_text("x")
    run = {**RUNNING, "runId": "run-a", "projectPath": str(prproj), "updatedAt": iso(NOW - 5)}
    ua = setup(tmp_path, run=run, hb=ALIVE)
    (ua / "live" / "screen.jpg").write_bytes(b"\xff\xd8\xff fake")
    t = [NOW]
    procs = {"bridge": True, "premiere": False, "crashReporter": True}
    opened = []
    s = Supervisor(tmp_path, procs=lambda: dict(procs), provider=NoAI(), clock=lambda: t[0], opener=opened.append)
    s.interval = 0
    maint = ua / "maintenance"

    def bridge_answers(ok=True):   # the Bridge does each job it finds
        for f in sorted(maint.glob("*.json")):
            if f.name.endswith(".result.json"):
                continue
            job = json.loads(f.read_text())
            f.unlink()
            (maint / f"{job['id']}.result.json").write_text(json.dumps({"id": job["id"], "ok": ok, "detail": "fake"}))
            return job["action"]

    def step(dt=5):
        t[0] += dt
        (ua / "run.json").write_text(json.dumps({**json.loads((ua / "run.json").read_text()), "updatedAt": iso(t[0] - 5)}))
        return s.tick()

    st = step()
    assert st["recovery"]["phase"] == "dismiss"
    items = [json.loads(p.read_text()) for p in (tmp_path / ".backend" / "review" / "items").glob("sup-*.json")]
    assert [i["title"] for i in items] == ["Premiere crashed - StyleCut is reopening it"] and items[0]["image"]
    assert bridge_answers() == "dismiss_crash_report"
    procs["crashReporter"] = False
    step(); step()
    assert opened == [str(prproj)]                          # the same (copy) project the run was in
    procs["premiere"] = True
    step(); step(50)                                         # ~45 s for Premiere to open the project
    step()
    assert bridge_answers() == "dismiss_startup_dialogs"
    step(); step()
    assert bridge_answers() == "load_panel"
    step()
    assert bridge_answers() == "dock_panel"
    st = step()
    assert st["recovery"]["phase"] == "resume"
    # the panel loaded and carried on: a new run id, resumed
    (ua / "run.json").write_text(json.dumps({**run, "runId": "run-b", "resumed": True, "updatedAt": iso(t[0])}))
    st = step()
    assert st["recovery"] is None
    assert any(e["kind"] == "recovered" for e in s.journal_tail())
    # Adobe's crash reporter left open while Premiere runs again does not start another recovery
    procs["crashReporter"] = True
    assert step()["recovery"] is None


def test_stop_the_run_on_the_phone_stops_recovery_and_resume(tmp_path):
    run = {**RUNNING, "runId": "r", "projectPath": None}
    ua = setup(tmp_path, run=run, hb=ALIVE)
    (ua / "resume.json").write_text("{}")
    s = sup(tmp_path, procs={"bridge": True, "premiere": False, "crashReporter": True})
    s.recovery = {"phase": "reopen", "since": NOW, "runId": "r"}
    item_id = s.ask("k", "Premiere crashed - StyleCut is reopening it", "", ["OK", "Stop the run"], observe(tmp_path, NOW, UP))
    answers = tmp_path / ".backend" / "review" / "answers"
    answers.mkdir(parents=True)
    (answers / f"{item_id}.json").write_text(json.dumps({"itemId": item_id, "choice": "option:Stop the run", "answeredAt": "x"}))
    st = s.tick()
    assert st["recovery"] is None and not (ua / "resume.json").exists()
    # run 14: the panel reads control.json, never run.json, so the stop goes there
    ctl = json.loads((ua / "control.json").read_text())
    assert ctl["stop"] is True and ctl["stopBy"] == "the editor, on the phone"


def test_crash_recovery_never_opens_a_beta_or_missing_project(tmp_path):
    run = {**RUNNING, "runId": "r", "projectPath": "/nope/x (Beta).prproj"}
    setup(tmp_path, run=run, hb=ALIVE)
    opened = []
    s = Supervisor(tmp_path, procs=lambda: {"bridge": True, "premiere": False, "crashReporter": False},
                   provider=NoAI(), clock=lambda: NOW, opener=opened.append)
    s.tick(); s.tick()
    assert opened == [] and s.recovery is None


def test_ai_look_sees_the_screen_acts_asks_and_learns(tmp_path):
    ua = setup(tmp_path, run={**RUNNING, "done": ["failed", "unverified", "failed"], "waitingFor": "r3",
                              "waitingSince": iso(NOW - 10), "waitMs": 120000},
               hb={**ALIVE, "acting": {"requestId": "r3", "since": iso(NOW - 10)}})
    (ua / "live" / "screen.jpg").write_bytes(b"\xff\xd8\xff fake")
    ai = FakeAI({"situation": "Premiere's header spinner is turning", "diagnosis": "background work after a mask move",
                 "action": "ask_user", "question": "Premiere looks busy. Wait for it?", "options": ["Wait", "Skip this step"],
                 "lesson": "After a mask is moved onto Opacity, wait for the header spinner to stop.", "confidence": 0.5})
    s = sup(tmp_path, provider=ai)
    st = s.tick()
    assert ai.calls and ai.calls[0]["images"] == [str(ua / "live" / "screen.jpg")]
    assert "failures_in_a_row" in ai.calls[0]["user"]
    assert st["look"]["action"] == "ask_user"
    lessons = s.lessons()
    assert lessons[0]["lesson"].startswith("After a mask is moved onto Opacity")
    # the lesson is shown to the AI on the next look
    s.last_ai = 0
    s.tick()
    assert "After a mask is moved onto Opacity" in ai.calls[-1]["user"]
    item = next((tmp_path / ".backend" / "review" / "items").glob("sup-*.json"))
    assert json.loads(item.read_text())["options"] == ["Wait", "Skip this step", "Stop the run"]


def test_phone_answer_becomes_lesson_and_action(tmp_path):
    ua = setup(tmp_path, run={**RUNNING, "waitingFor": "r4", "waitingSince": iso(NOW - 5), "waitMs": 120000},
               hb={**ALIVE, "acting": {"requestId": "r4", "since": iso(NOW - 5)}})
    s = sup(tmp_path)
    obs = observe(tmp_path, NOW, UP)
    item_id = s.ask("k", "A step is taking long", "detail", ["Keep going", "Skip this step"], obs)
    answers = tmp_path / ".backend" / "review" / "answers"
    answers.mkdir(parents=True)
    (answers / f"{item_id}.json").write_text(json.dumps({"itemId": item_id, "choice": "option:Skip this step", "answeredAt": "x"}))
    s.tick()
    assert json.loads((ua / "control.json").read_text())["skip"] == "r4"
    assert "Skip this step" in s.lessons()[0]["lesson"]
    item = json.loads((tmp_path / ".backend" / "review" / "items" / f"{item_id}.json").read_text())
    assert item["state"] == "handled" and item["outcome"] == "skipped the step"


def test_nothing_runs_when_no_run_is_on(tmp_path):
    setup(tmp_path, run={"state": "done", "updatedAt": iso(NOW - 5)}, hb=None)
    ai = FakeAI({})
    st = sup(tmp_path, procs={"bridge": False, "premiere": False, "crashReporter": False}, provider=ai).tick()
    assert st["signals"] == [] and not ai.calls


def test_no_fallback_question_between_ai_looks(tmp_path):
    # run 12: the AI judged an unverified streak fine, yet the no-AI fallback asked on the next tick
    setup(tmp_path, run={**RUNNING, "done": ["unverified", "unverified", "unverified"]}, hb=ALIVE)
    ai = FakeAI({"situation": "steps keep advancing", "diagnosis": "words measured, fine", "action": "wait",
                 "question": "", "options": [], "lesson": "", "confidence": 0.8})
    s = sup(tmp_path, provider=ai)
    s.tick()
    s.tick()   # within AI_EVERY: no look this tick
    assert len(ai.calls) == 1
    assert not list((tmp_path / ".backend" / "review" / "items").glob("sup-*.json"))
    # with no AI at all, a person still hears about it
    s2 = sup(tmp_path / "noai")
    setup(tmp_path / "noai", run={**RUNNING, "done": ["unverified", "unverified", "unverified"]}, hb=ALIVE)
    s2.tick()
    assert list((tmp_path / "noai" / ".backend" / "review" / "items").glob("sup-*.json"))


def test_ai_stops_a_run_whose_mask_failed_and_says_so_on_the_phone(tmp_path):
    # run 14: masks 2 and 3 were not made; the AI saw it but could only ask, and the run went on for 50 steps
    ua = setup(tmp_path, run={**RUNNING, "runId": "run14", "action": "object_mask", "waitingFor": "m2",
                              "waitingSince": iso(NOW - 60), "waitMs": 445000},
               hb={**ALIVE, "acting": {"requestId": "m2", "since": iso(NOW - 60)},
                   "status": "object_mask: needs_user, no new Object Mask appeared"},
               taken=[("m2.json", good_req("m2", action="object_mask"))])
    (ua / "control.json").write_text(json.dumps({"skip": "old", "reason": "x"}))
    ai = FakeAI({"situation": "mask step 2 ended with no mask", "diagnosis": "the three performers cannot come out",
                 "action": "stop_run", "question": "", "options": [], "lesson": "", "confidence": 0.9})
    s = sup(tmp_path, provider=ai)
    s.tick()
    ctl = json.loads((ua / "control.json").read_text())
    assert ctl["stop"] is True and ctl["stopBy"] == "the supervisor" and ctl["skip"] == "old"
    items = [json.loads(p.read_text()) for p in (tmp_path / ".backend" / "review" / "items").glob("sup-*.json")]
    assert [i["title"] for i in items] == ["StyleCut stopped the run"]
    assert "openQuestions" in ai.calls[0]["user"]


def test_ai_not_sure_enough_to_stop_asks_instead(tmp_path):
    ua = setup(tmp_path, run={**RUNNING, "runId": "r"}, hb=ALIVE)
    ai = FakeAI({"situation": "odd screen", "diagnosis": "maybe stuck", "action": "stop_run",
                 "question": "Stop the run?", "options": ["Keep going"], "lesson": "", "confidence": 0.4})
    sup(tmp_path, provider=ai).tick()
    assert not (ua / "control.json").exists()
    item = json.loads(next((tmp_path / ".backend" / "review" / "items").glob("sup-*.json")).read_text())
    assert item["options"] == ["Keep going", "Stop the run"]


def test_open_questions_of_this_run_are_shown_with_their_age(tmp_path):
    setup(tmp_path, run={**RUNNING, "runId": "r"}, hb=ALIVE)
    s = sup(tmp_path)
    s.ask("k", "No mask appeared. What should I do?", "", ["Retry", "Stop the run"], observe(tmp_path, NOW - 400, UP))
    q = observe(tmp_path, NOW, UP)["openQuestions"]
    assert len(q) == 1 and q[0]["title"].startswith("No mask appeared")


def test_a_run_that_keeps_advancing_is_not_stopped_for_an_unanswered_question(tmp_path):
    # run 17: the AI stopped a run over unverified words while it moved to a new step every minute
    ua = setup(tmp_path, run={**RUNNING, "runId": "r17", "action": "set_text", "stepSince": iso(NOW - 40)}, hb=ALIVE)
    ai = FakeAI({"situation": "question open 6 minutes", "diagnosis": "words unverified", "action": "stop_run",
                 "question": "", "options": [], "lesson": "", "confidence": 0.9})
    sup(tmp_path, provider=ai).tick()
    assert not (ua / "control.json").exists()
    # the same run stuck on one step for 6 minutes may be stopped
    ua2 = setup(tmp_path / "b", run={**RUNNING, "runId": "r17", "action": "set_text", "stepSince": iso(NOW - 360)}, hb=ALIVE)
    sup(tmp_path / "b", provider=ai).tick()
    assert json.loads((ua2 / "control.json").read_text())["stop"] is True


def test_a_stop_keeps_the_last_saved_place_for_carry_on(tmp_path):
    # run 20: Premiere crashed, the panel died; the stop must leave the run for "Carry on"
    run = {**RUNNING, "runId": "r20"}
    ua = setup(tmp_path, run=run, hb=ALIVE)
    (ua / "resume.json").write_text(json.dumps({"result": {"uiAssist": [{"status": "verified"}, {"status": "pending"}]},
                                                "productionDir": "/p", "host": "27.0.0"}))
    s = sup(tmp_path)
    assert s.stop_run("stuck")
    last = json.loads((ua / "last-run.json").read_text())
    assert last["state"] == "stopped" and last["result"]["uiAssist"][1]["status"] == "pending" and last["host"] == "27.0.0"
    assert json.loads((ua / "run.json").read_text())["state"] == "stopped"
    assert not (ua / "resume.json").exists()


def test_after_a_crash_a_panel_loaded_into_premiere_beta_is_loaded_again(tmp_path):
    run = {**RUNNING, "runId": "r", "updatedAt": iso(NOW)}
    ua = setup(tmp_path, run=run, hb=ALIVE)
    t = [NOW]
    s = Supervisor(tmp_path, procs=lambda: dict(UP), provider=NoAI(), clock=lambda: t[0], opener=lambda p: None)
    s.recovery = {"phase": "resume", "since": NOW, "runId": "r", "step": 3, "resumeFrom": NOW, "panelAt": NOW - 10,
                  "jobs": {"load_panel": {"id": "x"}, "dock_panel": {"id": "y"}}}
    (tmp_path / ".backend" / "panel-diagnostics.json").write_text(
        json.dumps({"writtenAt": iso(NOW - 5), "versions": {"host": "26.2.0"}}))
    t[0] += 30
    s.recover(observe(tmp_path, t[0], UP), True)
    assert s.recovery["phase"] == "resume"                 # gives the panel a minute first
    t[0] += 40
    s.recover(observe(tmp_path, t[0], UP), True)
    assert s.recovery["phase"] == "panel" and s.recovery["loads"] == 2 and "load_panel" not in s.recovery["jobs"]
    # the panel answering from Premiere 2027 is left alone
    s.recovery.update(phase="resume", resumeFrom=t[0], panelAt=t[0])
    (tmp_path / ".backend" / "panel-diagnostics.json").write_text(
        json.dumps({"writtenAt": iso(t[0] + 1), "versions": {"host": "27.0.0"}}))
    t[0] += 90
    s.recover(observe(tmp_path, t[0], UP), True)
    assert s.recovery["phase"] == "resume"


def _shout(tmp, note, sid="sh1", image=True):
    d = tmp / ".backend" / "supervisor" / "shouts"
    d.mkdir(parents=True, exist_ok=True)
    doc = {"shoutId": sid, "note": note, "at": iso(NOW)}
    if image:
        (d / f"{sid}.jpg").write_bytes(b"\xff\xd8\xff shout")
        doc["image"] = str(d / f"{sid}.jpg")
    (d / f"{sid}.json").write_text(json.dumps(doc))
    return d


def test_the_editor_shouting_stop_stops_the_run(tmp_path):
    ua = setup(tmp_path, run={**RUNNING, "runId": "run-1"}, hb=ALIVE)
    d = _shout(tmp_path, "Stop the run")
    s = sup(tmp_path)
    s.tick()
    assert json.loads((ua / "control.json").read_text())["stop"] is True
    assert not (d / "sh1.json").exists() and (d / "handled" / "sh1.json").exists()
    assert "Stop the run" in s.lessons()[0]["lesson"]


def test_a_shout_gets_the_ai_to_fix_it_from_the_picture_the_editor_saw(tmp_path):
    ua = setup(tmp_path, run={**RUNNING, "runId": "run-1", "waitingFor": "r7", "waitingSince": iso(NOW - 5), "waitMs": 120000},
               hb={**ALIVE, "acting": {"requestId": "r7", "since": iso(NOW - 5)}})
    d = _shout(tmp_path, "It's stuck on the mask")
    ai = FakeAI({"understood": True, "reply": "Skipping the stuck step.", "actions": [{"type": "skip_step", "stepId": "", "text": ""}]})
    sup(tmp_path, provider=ai).tick()
    first = ai.calls[0]
    assert first["images"] == [str(d / "handled" / "sh1.jpg")] and "It's stuck on the mask" in first["user"]
    assert json.loads((ua / "control.json").read_text())["skip"] == "r7"
    assert json.loads((tmp_path / ".backend" / "supervisor" / "replies" / "latest.json").read_text())["reply"] == "Skipping the stuck step."


def test_a_typed_wrong_word_becomes_a_fix_for_the_panel_even_after_the_run(tmp_path):
    ua = setup(tmp_path, run={"state": "done", "runId": "run-1"}, hb=ALIVE)
    (ua / "last-run.json").write_text(json.dumps({"at": iso(NOW - 100), "productionDir": "/p", "songId": "s1", "result": {
        "sequenceId": "seq", "uiAssist": [{"slotId": "w1", "action": "set_text", "atSec": 1.2, "text": "COUCH", "status": "verified"},
                                          {"slotId": "m1", "action": "object_mask", "atSec": 0, "status": "verified", "maskImage": "/m.jpg"}]}}))
    _shout(tmp_path, "COUCH should say COUCHES, and redo the mask", image=False)
    ai = FakeAI({"understood": True, "reply": "Retyping COUCH as COUCHES.", "actions": [
        {"type": "retype_word", "stepId": "S1", "text": "COUCHES"}, {"type": "redo_step", "stepId": "S2", "text": ""},
        {"type": "add_glow", "stepId": "S1", "text": ""}]})
    sup(tmp_path, provider=ai).tick()
    fx = json.loads(next((ua / "fixes").glob("*.json")).read_text())
    # the mask already made is not redone (a second mask), and a technique not in the list is dropped
    assert fx["actions"] == [{"type": "retype_word", "stepId": "S1", "slotId": "w1", "action": "set_text", "atSec": 1.2, "text": "COUCHES"}]
    assert fx["info"]["songId"] == "s1"


def test_a_shout_without_ai_asks_the_phone_what_to_do(tmp_path):
    setup(tmp_path, run={**RUNNING, "runId": "run-1"}, hb=ALIVE)
    _shout(tmp_path, "Wrong word on screen", image=False)
    sup(tmp_path).tick()
    item = json.loads(next((tmp_path / ".backend" / "review" / "items").glob("sup-*.json")).read_text())
    assert item["title"] == "You said: Wrong word on screen" and "Stop the run" in item["options"]


def test_questions_about_an_earlier_run_are_withdrawn(tmp_path):
    setup(tmp_path, run={**RUNNING, "runId": "run-2"}, hb=ALIVE)
    items = tmp_path / ".backend" / "review" / "items"
    items.mkdir(parents=True)
    (items / "sup-old.json").write_text(json.dumps({"itemId": "sup-old", "kind": "choose", "title": "t", "state": "open",
                                                    "createdAt": iso(NOW - 60), "context": {"for": "supervisor", "run": {"runId": "run-1"}}}))
    (items / "sup-now.json").write_text(json.dumps({"itemId": "sup-now", "kind": "choose", "title": "t", "state": "open",
                                                    "createdAt": iso(NOW - 60), "context": {"for": "supervisor", "run": {"runId": "run-2"}}}))
    sup(tmp_path).tick()
    assert json.loads((items / "sup-old.json").read_text())["state"] == "withdrawn"
    assert json.loads((items / "sup-now.json").read_text())["state"] == "open"


def test_a_mask_retry_in_flight_is_not_stopped_for_the_earlier_try(tmp_path):
    # live 2026-12-12: try 1 (5140ed14) ended needs_user; the panel retried on another frame (e430e449, which made the
    # mask) but the AI read the old status and stopped the run in between
    ua = setup(tmp_path, run={**RUNNING, "runId": "r", "action": "object_mask", "waitingFor": "e430e449-aaaa",
                              "waitingSince": iso(NOW - 30), "waitMs": 445000},
               hb={**ALIVE, "acting": {"requestId": "e430e449-aaaa", "since": iso(NOW - 30)},
                   "status": "object_mask 5140ed14: needs_user — clicked 5× but no new Object Mask appeared"},
               taken=[("e430e449-aaaa.json", good_req("e430e449-aaaa", action="object_mask"))])
    ai = FakeAI({"situation": "mask ended with no mask", "diagnosis": "lost", "action": "stop_run",
                 "question": "", "options": [], "lesson": "", "confidence": 0.95})
    sup(tmp_path, provider=ai).tick()
    assert not (ua / "control.json").exists() or not json.loads((ua / "control.json").read_text()).get("stop")
    assert "statusIsOld" in ai.calls[0]["user"]


def test_a_step_claude_is_working_on_is_not_lost(tmp_path):
    run = {**RUNNING, "waitingFor": "r9", "waitingSince": iso(NOW - 60), "waitMs": 120000}
    ua = setup(tmp_path, run=run, hb=ALIVE)
    (ua / "agent-acting.json").write_text(json.dumps({"requestId": "r9", "since": iso(NOW - 50), "turn": 3}))
    st = sup(tmp_path).tick()
    assert "request_lost" not in st["acted"]
    assert not (ua / "control.json").exists() or "skip" not in json.loads((ua / "control.json").read_text())


def test_a_stopped_run_asks_on_the_phone_and_the_answer_reaches_the_panel(tmp_path):
    run = {**RUNNING, "runId": "run7", "step": 12, "steps": 27}
    ua = setup(tmp_path, run=run, hb=ALIVE)
    s = sup(tmp_path)
    s.tick()
    (ua / "run.json").write_text(json.dumps({**run, "state": "cancelled", "stopReason": "the mask did not track"}))
    (ua / "last-run.json").write_text(json.dumps({"result": {"uiAssist": [
        {"status": "verified"}, {"status": "failed"}, {"status": "pending"}, {"status": "pending"}]}}))
    s.tick()
    items = list((tmp_path / ".backend" / "review" / "items").glob("sup-*.json"))
    assert len(items) == 1
    item = json.loads(items[0].read_text())
    assert item["title"] == "The run stopped at step 12 of 27"
    assert item["options"] == ["Carry on", "Let Claude fix it", "Leave it"] and "did not track" in item["detail"]
    s.tick()   # asked once per run
    assert len(list((tmp_path / ".backend" / "review" / "items").glob("sup-*.json"))) == 1
    adir = tmp_path / ".backend" / "review" / "answers"
    adir.mkdir(parents=True)
    (adir / items[0].name).write_text(json.dumps({"choice": "option:Let Claude fix it"}))
    s.tick()
    cont = json.loads((ua / "phone-continue.json").read_text())
    assert cont["mode"] == "claude_fix" and cont["runId"] == "run7"
    assert json.loads(items[0].read_text())["state"] == "handled"


def test_a_run_that_finished_cleanly_asks_nothing(tmp_path):
    run = {**RUNNING, "runId": "run8"}
    ua = setup(tmp_path, run=run, hb=ALIVE)
    s = sup(tmp_path)
    s.tick()
    (ua / "run.json").write_text(json.dumps({**run, "state": "done"}))
    (ua / "last-run.json").write_text(json.dumps({"result": {"uiAssist": [{"status": "verified"}]}}))
    s.tick()
    assert not list((tmp_path / ".backend" / "review" / "items").glob("sup-*.json"))
