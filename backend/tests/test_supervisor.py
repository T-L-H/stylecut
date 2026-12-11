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


def test_crash_asks_the_phone_with_the_screen_when_no_ai(tmp_path):
    ua = setup(tmp_path, run=RUNNING, hb=ALIVE)
    (ua / "live" / "screen.jpg").write_bytes(b"\xff\xd8\xff fake")
    sup(tmp_path, procs={**UP, "premiere": False, "crashReporter": True}).tick()
    items = list((tmp_path / ".backend" / "review" / "items").glob("sup-*.json"))
    titles = sorted(json.loads(p.read_text())["title"] for p in items)
    assert titles == ["Premiere crashed during the run", "Premiere is not running"]
    it = json.loads(items[0].read_text())
    assert it["kind"] == "choose" and it["image"] and (tmp_path / ".backend" / "review" / "media" / it["image"]).exists()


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
    assert json.loads(item.read_text())["options"] == ["Wait", "Skip this step"]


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
