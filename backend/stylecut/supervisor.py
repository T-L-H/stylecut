"""The supervisor: watches every UI Assist run from outside Premiere (docs/SUPERVISOR.md).

Every few seconds it gathers what a person watching the run would notice (the Bridge's heartbeat, its queue, the
panel's run journal, which apps are running, a picture of the screen), turns that into signals with cheap rules, and
when something is new or wrong asks the AI (with the picture) what is going on and what to do. It acts only to
recover the run - never on the edit itself - and asks the phone whenever a person should decide. Each look, action,
question and answer goes to .backend/supervisor/journal.jsonl; what it learned goes to lessons.jsonl and is shown to
the AI on every later look.

Files (all under <root>/.backend/):
  uiassist/bridge.json      Bridge heartbeat (2 s): acting on, queued, front app, screenAt
  uiassist/live/screen.jpg  the screen every 20 s while a run is on
  uiassist/run.json         the panel's journal: step i of n, waitingFor, waitingSince, waitMs, state
  uiassist/inbox|outbox     requests / results; uiassist/taken: copies of requests the Bridge picked up
  uiassist/control.json     written here: {"skip": requestId, "reason"} makes the panel stop waiting for that step;
                            {"stop": true, "stopReason", "stopBy", "stopAt"} ends the run after the current click (the
                            panel's Stop button and a "Stop the run" answer on the phone write the same)
  supervisor/state.json     what the supervisor thinks now (for the panel and the phone)
  supervisor/shouts/        "Something's wrong" from the phone's live mirror ({note, at, image}): looked at at once
"""
from __future__ import annotations

import json
import re
import logging
import os
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import reasoning
from .util import atomic_write_json

log = logging.getLogger("stylecut.supervisor")

# Fields every UIAssistRequest must carry (apple/StyleCutKit/Sources/StyleCutKit/UIAssist.swift); a request without
# one is unreadable for the Bridge (live run 11).
REQUIRED_FIELDS = ("requestId", "action", "sequenceId", "referenceSequenceId", "slotId", "atSec", "trackIndex",
                   "frameWidth", "frameHeight")
ACTIONS = ["none", "wait", "restart_bridge", "requeue_step", "skip_step", "ask_user", "stop_run"]
STOP_CONFIDENCE = 0.7       # the AI stops a run on its own only when at least this sure
AGENT_STEP_LIMIT = 900     # s a Claude step may take before the supervisor may stop the run
STALL_FOR_STOP = 300        # s on one step before a run that is not on a mask step may be stopped

BRIDGE_APP_DEFAULT = Path.home() / "stylecut/apple/build/Build/Products/Debug/StyleCutBridge.app"
PREMIERE_PROC = "Premiere Pro 2027.app/Contents/MacOS/Adobe Premiere Pro 2027"
PREMIERE_HOST = "27."   # the UXP host version the panel reports in Premiere 2027 (Beta is 26.x)
# Adobe's crash dialog for Premiere Pro 2027 ("Don't Send"). Not "AdobeCrashReporter.framework": Adobe's background
# helpers run from paths with that name all the time.
CRASH_PROC = "Premiere Pro 2027.app/Contents/AdobeCrashReport.app/Contents/MacOS/AdobeCrashReport"

RESTART_COOLDOWN = 300      # s between Bridge restarts
QUESTION_COOLDOWN = 600     # s before the same question is asked again
AI_EVERY = 90               # s between routine AI looks during a run
AI_MIN_GAP = 20             # s between any two AI looks


def _parse(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _read(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _pgrep(pattern: str, exact: bool = False) -> bool:
    try:
        return subprocess.run(["pgrep", "-x" if exact else "-f", pattern], capture_output=True).returncode == 0
    except OSError:
        return False


def default_procs() -> dict:
    return {"bridge": _pgrep("StyleCutBridge", exact=True), "premiere": _pgrep(PREMIERE_PROC),
            "crashReporter": _pgrep(CRASH_PROC)}


# ------------------------------------------------------------------ what a person watching would notice

def _status_is_old(status, waiting) -> bool:
    """The Bridge's status names a request ("object_mask 5140ed14: needs_user …") other than the one the panel
    waits for: that try is over and the panel has moved on (e.g. a mask retried on another frame)."""
    m = re.search(r"\b([0-9a-f]{8})\b", status or "")
    return bool(m and waiting and not str(waiting).startswith(m.group(1)))


def observe(root: Path, now: float, procs: dict) -> dict:
    ua = root / ".backend" / "uiassist"
    hb = _read(ua / "bridge.json") or {}
    run = _read(ua / "run.json") or {}
    inbox = []
    for f in sorted((ua / "inbox").glob("*.json")) if (ua / "inbox").exists() else []:
        data = _read(f)
        missing = [k for k in REQUIRED_FIELDS if not isinstance(data, dict) or data.get(k) is None]
        inbox.append({"file": f.name, "ageSec": round(now - f.stat().st_mtime, 1), "action": (data or {}).get("action"),
                      "requestId": (data or {}).get("requestId"), "missing": missing, "readable": data is not None})
    hb_at = _parse(hb.get("at"))
    run_upd = _parse(run.get("updatedAt"))
    waiting = run.get("waitingFor")
    waiting_since = _parse(run.get("waitingSince"))
    screen = ua / "live" / "screen.jpg"
    # the supervisor's own phone questions nobody has answered yet (run 14: two went unanswered for 40 minutes)
    open_q = []
    idir = root / ".backend" / "review" / "items"
    for f in sorted(idir.glob("sup-*.json")) if idir.exists() else []:
        it = _read(f) or {}
        at = _parse(it.get("createdAt"))
        if it.get("state") == "open" and at and (it.get("context") or {}).get("run", {}).get("runId") == run.get("runId"):
            open_q.append({"title": it.get("title"), "ageSec": round(now - at, 1)})
    return {
        "now": _iso(now), "procs": procs,
        "bridge": {"heartbeatAgeSec": round(now - hb_at, 1) if hb_at else None, "acting": hb.get("acting"),
                   "frontApp": hb.get("frontApp"), "enabled": hb.get("enabled"), "status": hb.get("status"),
                   "statusIsOld": _status_is_old(hb.get("status"), waiting),
                   "screenAgeSec": round(now - screen.stat().st_mtime, 1) if screen.exists() else None},
        "inbox": inbox,
        "agentQueued": sorted(f.stem for f in (ua / "agent-inbox").glob("*.json")) if (ua / "agent-inbox").exists() else [],
        "agentActing": _read(ua / "agent-acting.json"),
        "run": {"state": run.get("state"), "step": run.get("step"), "steps": run.get("steps"), "action": run.get("action"),
                "slotId": run.get("slotId"), "atSec": run.get("atSec"), "runId": run.get("runId"), "paused": bool(run.get("paused")),
                "updatedAgeSec": round(now - run_upd, 1) if run_upd else None,
                "waitingFor": waiting, "waitingSec": round(now - waiting_since, 1) if waiting and waiting_since else None,
                "waitMs": run.get("waitMs"), "recent": (run.get("done") or [])[-5:],
                "answered": bool(waiting and (ua / "outbox" / f"{waiting}.json").exists()),
                "inTaken": bool(waiting and (ua / "taken" / f"{waiting}.json").exists()),
                "projectPath": run.get("projectPath"), "resumed": bool(run.get("resumed"))},
        "openQuestions": sorted(open_q, key=lambda q: -q["ageSec"])[:5],
        "stepAgeSec": round(now - _parse(run.get("stepSince")), 1) if _parse(run.get("stepSince")) else None,
        "screen": str(screen) if screen.exists() else None,
    }


def signals(obs: dict) -> list[dict]:
    """Cheap rules over one observation. Each signal: {kind, detail, severity: info|warn|stop}."""
    out = []
    run, br, procs = obs["run"], obs["bridge"], obs["procs"]
    active = run["state"] == "running" and (run["updatedAgeSec"] or 1e9) < 4 * 3600
    def add(kind, detail, severity="warn"):
        out.append({"kind": kind, "detail": detail, "severity": severity})
    for f in obs["inbox"]:
        if not f["readable"] or f["missing"]:
            add("unreadable_request", f"{f['file']} ({f['action']}): missing {', '.join(f['missing']) or 'valid JSON'}", "stop")
    if not active:
        return out
    if procs.get("crashReporter"):
        add("crash_dialog", "Adobe's crash reporter is open: Premiere crashed", "stop")
    if not procs.get("premiere"):
        add("premiere_down", "Premiere Pro 2027 is not running", "stop")
    if not procs.get("bridge"):
        add("bridge_down", "StyleCut Bridge is not running", "stop")
    elif br["heartbeatAgeSec"] is None or br["heartbeatAgeSec"] > 30:
        add("bridge_silent", f"no heartbeat for {br['heartbeatAgeSec']} s", "stop")
    oldest = max((f["ageSec"] for f in obs["inbox"]), default=0)
    if procs.get("bridge") and not br["acting"] and oldest > 60:
        add("queue_stuck", f"{len(obs['inbox'])} request(s) waiting, oldest {oldest:.0f} s, Bridge idle", "stop")
    w = run["waitingFor"]
    if w and not run["answered"]:
        queued = any(f["requestId"] == w for f in obs["inbox"]) or w in obs.get("agentQueued", ())
        # Claude's step agent works on the panel's request under its own sub-requests (stepagent.py)
        acting_on = (br["acting"] or {}).get("requestId") == w or (obs.get("agentActing") or {}).get("requestId") == w
        if not queued and not acting_on and (run["waitingSec"] or 0) > 30 and procs.get("bridge"):
            add("request_lost", f"the panel waits for {w[:8]} ({run['action']}) for {run['waitingSec']:.0f} s but the "
                                f"Bridge neither has it queued nor is working on it", "stop")
        elif acting_on:
            since = _parse((br["acting"] or {}).get("since"))
            limit = (run["waitMs"] or 120000) / 1000
            if since and (_parse(obs["now"]) - since) > 0.8 * limit:
                add("step_overdue", f"{run['action']} has run {_parse(obs['now']) - since:.0f} s of {limit:.0f} s allowed")
    recent = run["recent"]
    if len(recent) >= 3 and all(s in ("failed", "unverified", "needs_user") for s in recent[-3:]):
        add("failures_in_a_row", f"the last 3 steps ended {', '.join(recent[-3:])}")
    # paused on purpose (the editor is watching the timeline on the phone) is not a stall
    if (run["updatedAgeSec"] or 0) > 900 and not br["acting"] and not run.get("paused"):
        add("run_stalled", f"the panel has not moved for {run['updatedAgeSec']:.0f} s")
    if br["frontApp"] and "Premiere" not in br["frontApp"] and br["acting"]:
        add("premiere_not_front", f"{br['frontApp']} is in front while the Bridge acts", "info")
    return out


# ------------------------------------------------------------------ the AI's look

LOOK_SCHEMA = {
    "type": "object",
    "properties": {
        "situation": {"type": "string"},
        "diagnosis": {"type": "string"},
        "action": {"type": "string", "enum": ACTIONS},
        "question": {"type": "string"},
        "options": {"type": "array", "items": {"type": "string"}},
        "lesson": {"type": "string"},
        "confidence": {"type": "number"},
    },
    "required": ["situation", "diagnosis", "action", "question", "options", "lesson", "confidence"],
    "additionalProperties": False,
}
LOOK_SYSTEM = (
    "You supervise StyleCut while it rebuilds a video editor's edit in Adobe Premiere Pro. A panel inside Premiere "
    "runs a list of steps (object masks, speed changes, on-screen words); for each step it asks StyleCut Bridge, a Mac "
    "helper app, to click in Premiere, then waits for its answer. You get a picture of the screen, the facts gathered "
    "just now, the warnings the rules raised, the recent journal and what was learned before. Think like the person "
    "who sits next to the run: what is going on (situation), why it is stuck or failing if it is (diagnosis), and the "
    "single best next move (action): none (all fine), wait (busy - e.g. Premiere's header spinner, tracking in "
    "progress), restart_bridge (the Bridge hangs or is gone), requeue_step (the Bridge lost the request the panel "
    "waits for), skip_step (this step cannot work now; the run should go on), ask_user (a person must look: a crash, a "
    "dialog, a wrong sequence, anything you are unsure of), stop_run (end the run after the current click: going on "
    "is pointless or harmful). The Object Masks come first in a run and are the heart of the edit (several copies "
    "of the performer layered in one take): when a mask step ends with no mask made (needs_user, 'no new Object "
    "Mask appeared') and the run moves on or would move on to other steps, that result is lost, so choose stop_run, "
    "not wait. Also choose stop_run when one of your questions (openQuestions) has been open over 5 minutes with no "
    "answer AND the run has not moved to a new step for 5 minutes (stepAgeSec). A run that keeps advancing is never "
    "stopped for an unanswered question: unverified words are for the editor to check later. While a word step runs "
    "the panel hides the other video tracks on purpose (crossed-out eyes, a black monitor around one word): normal. "
    "Finished steps are kept; the editor carries on later. A mask needs_user in bridge.status with statusIsOld true "
    "belongs to an earlier try: the panel is already retrying that mask on another frame, so wait for it. "
    "Asking is welcome: the editor answers on the phone and the "
    "answers teach you. When you ask, write one short plain question and 2-4 short options. lesson: one sentence worth "
    "remembering for later runs, or empty. You never change the editor's edit, never suggest other effects or styles, "
    "never press Esc, never answer macOS permission or password prompts, never send crash reports. Reply with JSON only."
)


def ai_look(obs: dict, sigs: list[dict], journal_tail: list[dict], lessons: list[dict], provider) -> dict:
    user = ("Facts now:\n" + json.dumps({k: v for k, v in obs.items() if k != "screen"}, indent=1)
            + "\n\nWarnings:\n" + ("\n".join(f"- {s['kind']}: {s['detail']}" for s in sigs) or "- none")
            + "\n\nRecent journal:\n" + "\n".join(f"- {e.get('at', '')[11:19]} {e.get('kind')}: {e.get('text', '')}"
                                                  for e in journal_tail[-12:])
            + "\n\nLearned before:\n" + ("\n".join(f"- {l['lesson']}" for l in lessons[-20:]) or "- nothing yet"))
    images = [obs["screen"]] if obs.get("screen") and Path(obs["screen"]).exists() else None
    raw, why = reasoning._ask(provider, LOOK_SYSTEM, user, LOOK_SCHEMA, images=images)
    if not raw or raw.get("action") not in ACTIONS:
        return {"aiUsed": False, "status": why}
    opts = [str(o).strip() for o in raw.get("options") or [] if str(o).strip()][:4]
    conf = raw.get("confidence")
    return {"aiUsed": True, "situation": str(raw.get("situation", "")).strip(), "diagnosis": str(raw.get("diagnosis", "")).strip(),
            "action": raw["action"], "question": str(raw.get("question", "")).strip(), "options": opts,
            "lesson": str(raw.get("lesson", "")).strip(),
            "confidence": round(min(1.0, max(0.0, float(conf))), 2) if isinstance(conf, (int, float)) else 0.0}


# ------------------------------------------------------------------ the supervisor

class Supervisor(threading.Thread):
    def __init__(self, root: Path, interval: float = 5.0, procs=default_procs, provider=None, clock=time.time,
                 bridge_app: Path | None = None, launcher=None, opener=None):
        super().__init__(daemon=True, name="stylecut-supervisor")
        self.root = Path(root)
        self.ua = self.root / ".backend" / "uiassist"
        self.dir = self.root / ".backend" / "supervisor"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.interval, self.procs, self.clock = interval, procs, clock
        self._provider = provider
        self.bridge_app = Path(bridge_app or os.environ.get("STYLECUT_BRIDGE_APP") or BRIDGE_APP_DEFAULT)
        self.launcher = launcher or self._launch
        self.opener = opener or self._open_project
        self.recovery: dict | None = None
        self.recoveries: list[float] = []
        self.stop = threading.Event()
        self.last_sig: str | None = None
        self.last_ai = 0.0
        self.ai_working = False   # the last AI look answered: the no-AI fallback stays quiet
        self.last_restart = 0.0
        self.asked: dict[str, float] = {}
        self.requeued: set[str] = set()
        self.seen_running: set[str] = set()   # runIds seen running (only those get a "carry on?" question)
        self.offered: set[str] = set()
        self.skipped: set[str] = set()
        self.stopped: set = set()   # runIds this supervisor already stopped

    # --- memory
    def provider(self):
        return self._provider or reasoning.provider_from_config(reasoning.load_config(self.root))

    def note(self, kind: str, text: str, **extra):
        e = {"at": _iso(self.clock()), "kind": kind, "text": text, **extra}
        with open(self.dir / "journal.jsonl", "a") as f:
            f.write(json.dumps(e) + "\n")
        log.info("supervisor %s: %s", kind, text)
        return e

    def journal_tail(self, n: int = 30) -> list[dict]:
        p = self.dir / "journal.jsonl"
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text().splitlines()[-n:] if x.strip()]

    def lessons(self) -> list[dict]:
        p = self.dir / "lessons.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []

    def learn(self, lesson: str, source: str, situation: str = ""):
        lesson = lesson.strip()
        if not lesson or any(l["lesson"] == lesson for l in self.lessons()):
            return
        with open(self.dir / "lessons.jsonl", "a") as f:
            f.write(json.dumps({"at": _iso(self.clock()), "source": source, "situation": situation, "lesson": lesson}) + "\n")
        self.note("lesson", lesson, source=source)

    # --- actions (recovery only)
    def _launch(self, app: Path):
        subprocess.run(["open", str(app)], capture_output=True)

    def restart_bridge(self, why: str) -> bool:
        now = self.clock()
        if now - self.last_restart < RESTART_COOLDOWN:
            return False
        self.last_restart = now
        subprocess.run(["pkill", "-x", "StyleCutBridge"], capture_output=True)
        time.sleep(1) if self.interval >= 1 else None
        self.launcher(self.bridge_app)
        self.note("action", f"restarted StyleCut Bridge: {why}")
        return True

    def quarantine(self, file: str, why: str):
        src = self.ua / "inbox" / file
        data = _read(src)
        qdir = self.dir / "quarantine"
        qdir.mkdir(exist_ok=True)
        if src.exists():
            shutil.move(str(src), qdir / file)
        rid = (data or {}).get("requestId")
        if rid:   # the panel waits for this id: answer it, so the run goes on
            atomic_write_json(self.ua / "outbox" / f"{rid}.json",
                              {"requestId": rid, "status": "failed", "detail": f"supervisor: unreadable request ({why})"})
        self.note("action", f"moved unreadable request {file} aside and answered it as failed ({why})")

    def requeue(self, rid: str) -> bool:
        src = self.ua / "taken" / f"{rid}.json"
        if rid in self.requeued or not src.exists():
            return False
        self.requeued.add(rid)
        shutil.copy(src, self.ua / "inbox" / f"{rid}.json")
        self.note("action", f"queued request {rid[:8]} again (the Bridge had lost it)")
        return True

    def control(self, **patch):
        """Merge into uiassist/control.json (a skip must not wipe out a stop, nor a stop a skip)."""
        cur = _read(self.ua / "control.json") or {}
        atomic_write_json(self.ua / "control.json", {**cur, **patch})

    def skip(self, rid: str, why: str):
        if rid in self.skipped:
            return
        self.skipped.add(rid)
        self.control(skip=rid, reason=why, at=_iso(self.clock()))
        self.note("action", f"told the panel to stop waiting for {rid[:8]}: {why}")

    def stop_run(self, why: str, by: str = "the supervisor") -> bool:
        run = _read(self.ua / "run.json") or {}
        if run.get("state") != "running" or run.get("runId") in self.stopped:
            return False
        self.stopped.add(run.get("runId"))
        self.recovery = None
        self.control(stop=True, stopReason=why, stopBy=by, stopAt=_iso(self.clock()))
        # Run 20: the panel had died in a crash, so nothing wrote the stopped run down and "Carry on" could not reach
        # its last 8 words. Its last saved place becomes the stopped run (a live panel writes its own over it), and
        # run.json stops saying "running" (Carry on is hidden while a run is on).
        cp = _read(self.ua / "resume.json")
        if cp and cp.get("result"):
            atomic_write_json(self.ua / "last-run.json", {**cp, "state": "stopped", "at": _iso(self.clock())})
        atomic_write_json(self.ua / "run.json", {**run, "state": "stopped", "stoppedBy": by, "updatedAt": _iso(self.clock())})
        (self.ua / "resume.json").unlink(missing_ok=True)
        self.note("action", f"stopped the run ({by}): {why}")
        return True

    def ask(self, key: str, title: str, detail: str, options: list[str], obs: dict) -> str | None:
        now = self.clock()
        if now - self.asked.get(key, -1e9) < QUESTION_COOLDOWN:
            return None
        self.asked[key] = now
        item_id = f"sup-{uuid.uuid4()}"
        image = None
        if obs.get("screen"):
            media = self.root / ".backend" / "review" / "media"
            media.mkdir(parents=True, exist_ok=True)
            image = f"{item_id}.jpg"
            shutil.copy(obs["screen"], media / image)
        atomic_write_json(self.root / ".backend" / "review" / "items" / f"{item_id}.json", {
            "itemId": item_id, "kind": "choose", "title": title, "detail": detail, "image": image,
            "options": options or ["OK"], "context": {"for": "supervisor", "key": key, "run": obs["run"]},
            "state": "open", "createdAt": _iso(now)})
        self.note("question", title, itemId=item_id, options=options)
        return item_id

    def read_answers(self):
        """Phone answers to the supervisor's questions become lessons (and are acted on)."""
        adir = self.root / ".backend" / "review" / "answers"
        idir = self.root / ".backend" / "review" / "items"
        for f in sorted(adir.glob("sup-*.json")) if adir.exists() else []:
            item, ans = _read(idir / f.name), _read(f)
            if not item or item.get("state") != "open" or ans is None:
                continue
            choice = str(ans.get("choice") or "skip")   # ReviewAnswer: "option:<label>" or "skip" (Review.swift)
            choice = choice[len("option:"):] if choice.startswith("option:") else choice
            if ans.get("note"):
                choice += f" (note: {ans['note']})"
            outcome = "noted"
            low = str(choice).lower()
            run = (item.get("context") or {}).get("run") or {}
            if (item.get("context") or {}).get("key", "").startswith("run_over"):
                # the panel acts on this while idle (main.js watchPhoneAnswers): carry on, or Claude redoes the rest
                mode = "claude_fix" if "claude" in low else "carry_on" if "carry" in low else None
                if mode:
                    atomic_write_json(self.ua / "phone-continue.json", {"mode": mode, "runId": run.get("runId"),
                                                                       "itemId": item["itemId"], "at": _iso(self.clock())})
                outcome = {"claude_fix": "asked the panel to let Claude fix the steps left",
                           "carry_on": "asked the panel to carry on"}.get(mode, "left as it is")
            elif "restart" in low and self.restart_bridge("the editor said so on the phone"):
                outcome = "restarted the Bridge"
            elif "stop" in low and "run" in low:
                # run 14: this used to only rewrite run.json, which the panel never reads, so the run went on
                outcome = "stopped the run" if self.stop_run("the editor answered on the phone", "the editor, on the phone") else "the run had already ended"
            elif "skip" in low and run.get("waitingFor"):
                self.skip(run["waitingFor"], "the editor said to skip it on the phone")
                outcome = "skipped the step"
            self.note("answer", f"{item.get('title')} -> {choice}", itemId=item["itemId"])
            self.learn(f"When asked \"{item.get('title')}\" the editor answered \"{choice}\".", "phone", item.get("detail") or "")
            atomic_write_json(idir / f.name, {**item, "state": "handled", "outcome": outcome, "closedAt": _iso(self.clock())})

    def offer_continue(self, obs: dict):
        """A run that stopped (or ended with steps that failed) asks on the phone: carry on, or let Claude fix it.
        Asked once per run, only for a run this supervisor saw running."""
        run = obs["run"]
        rid = run.get("runId")
        if not rid:
            return
        if run.get("state") == "running":
            self.seen_running.add(rid)
            return
        if rid not in self.seen_running or rid in self.offered:
            return
        self.offered.add(rid)
        last = _read(self.ua / "last-run.json") or {}
        steps = (last.get("result") or {}).get("uiAssist") or []
        left = sum(1 for u in steps if u.get("status") in ("pending", "skipped"))
        broken = sum(1 for u in steps if u.get("status") in ("failed", "needs_user", "unverified"))
        if not left and not broken:
            return
        why = (_read(self.ua / "run.json") or {}).get("stopReason") or run.get("stoppedBy") or ""
        if left:
            title = f"The run stopped at step {run.get('step') or '?'} of {run.get('steps') or '?'}"
            options = ["Carry on", "Let Claude fix it", "Leave it"]
        else:
            title = f"The run finished, but {broken} step{'s' if broken != 1 else ''} did not work"
            options = ["Let Claude fix it", "Leave it"]
        detail = (f"{left} step(s) not done yet, {broken} failed or need checking. " if left else "")
        detail += "Carry on does the steps not done yet. Let Claude fix it also redoes the failed ones, with Claude clicking."
        if why:
            detail = f"Why it stopped: {why}. " + detail
        self.ask(f"run_over:{rid}", title, detail, options, obs)

    def tidy_questions(self, obs: dict):
        """The supervisor's own questions about a run that is over (a newer run started, or 12 h passed) stop showing
        on the phone (live, after run 22: 35 of them were still open)."""
        idir = self.root / ".backend" / "review" / "items"
        cur = obs["run"].get("runId")
        now = self.clock()
        for f in idir.glob("sup-*.json") if idir.exists() else []:
            it = _read(f)
            if not it or it.get("state", "open") != "open":
                continue
            rid = ((it.get("context") or {}).get("run") or {}).get("runId")
            age = now - (_parse(it.get("createdAt")) or now)
            if (rid and cur and rid != cur) or age > 12 * 3600:
                atomic_write_json(f, {**it, "state": "withdrawn", "outcome": "the run it was about is over",
                                      "closedAt": _iso(now)})

    def read_shouts(self, obs: dict, sigs: list[dict]):
        """The editor watching the live mirror on the phone said something is wrong (the editor, 2026-12-11: "if
        something goes wrong, the user can kinda notice and shout it out"). "Stop" stops at once; otherwise the AI looks
        at the picture the editor saw, with their words as the top warning, and acts; when it can't or sees nothing to
        do, the phone asks what to do. Each shout becomes a lesson."""
        sdir = self.dir / "shouts"
        if not sdir.exists():
            return
        done = sdir / "handled"
        for f in sorted(sdir.glob("*.json")):
            sh = _read(f)
            if sh is None:
                continue
            done.mkdir(exist_ok=True)
            f.replace(done / f.name)
            pic = Path(sh["image"]) if sh.get("image") else f.with_suffix(".jpg")
            if pic.exists() and pic.parent == sdir:
                pic.replace(done / pic.name)
                sh["image"] = str(done / pic.name)
            note = str(sh.get("note") or "").strip()
            if not note:
                continue
            run = obs["run"]
            active = run["state"] == "running" and run.get("runId") not in self.stopped
            self.note("shout", note, shoutId=sh.get("shoutId"), step=run.get("step"), action=run.get("action"))
            self.learn(f"The editor flagged on the live mirror: \"{note}\" (step {run.get('step')}, {run.get('action')}).",
                       "editor", note)
            if active and "stop" in note.lower():
                self.stop_run(f"the editor said on the phone: {note}", "the editor, live on the phone")
                self.reply(note, "Stopping the run after the current click.")
                continue
            self.fix_from_shout(sh, note, obs, active)

    def reply(self, note: str, text: str, **extra):
        """What StyleCut says back to the editor; the live mirror on the phone shows it (supervisor/replies)."""
        d = self.dir / "replies"
        d.mkdir(parents=True, exist_ok=True)
        atomic_write_json(d / "latest.json", {"at": _iso(self.clock()), "note": note, "reply": text, **extra})

    def fix_from_shout(self, sh: dict, note: str, obs: dict, active: bool):
        """The editor typed what is wrong: the AI turns it into fixes StyleCut can make (fixes.py). Skip, restart and
        stop happen here; word and step fixes go to the panel (uiassist/fixes/<id>.json), which redoes those steps
        (during the run, or in a short pass after it). When the AI can't, the phone asks what to do."""
        from . import fixes
        self.last_ai = self.clock()
        fx = fixes.plan_fix(self.root, note, sh.get("image"), self.provider())
        run = obs["run"]
        seen = {**obs, "screen": sh.get("image") if sh.get("image") and Path(sh["image"]).exists() else obs.get("screen")}
        if not fx["available"]:
            self.reply(note, f"I can't fix it myself right now ({fx['reply'][:120]}).")
            if active:
                self.ask(f"shout:{sh.get('shoutId')}", f"You said: {note}", "What should StyleCut do?",
                         ["Keep going", "Skip this step", "Restart the Bridge", "Stop the run"], seen)
            return
        self.note("fix", f"(editor: {note}) {fx['reply']} -> {[a['type'] for a in fx['actions']]}")
        for a in fx["actions"]:
            if a["type"] == "stop_run" and active:
                self.stop_run(f"the editor said on the phone: {note}", "the editor, live on the phone")
            elif a["type"] == "skip_step" and active and run.get("waitingFor"):
                self.skip(run["waitingFor"], f"the editor said on the phone: {note}")
            elif a["type"] == "restart_bridge":
                self.restart_bridge(f"the editor said on the phone: {note}")
        panel = [a for a in fx["actions"] if a["type"] in fixes.STEP_TYPES or a["type"] == "move_places"]
        if panel:
            d = self.ua / "fixes"
            d.mkdir(parents=True, exist_ok=True)
            fid = str(sh.get("shoutId") or uuid.uuid4())
            atomic_write_json(d / f"{fid}.json", {"fixId": fid, "note": note, "reply": fx["reply"], "actions": panel,
                                                  "info": fx.get("info") or {}, "at": _iso(self.clock())})
        self.reply(note, fx["reply"] or ("On it." if fx["understood"] else "I could not tell what to change."),
                   understood=fx["understood"], actions=[a["type"] for a in fx["actions"]])
        if not fx["understood"] and active:
            self.ask(f"shout:{sh.get('shoutId')}", f"You said: {note}", fx["reply"] or "What should StyleCut do?",
                     ["Keep going", "Skip this step", "Restart the Bridge", "Stop the run"], seen)

    # --- crash recovery: reopen Premiere and let the panel carry on (docs/SUPERVISOR.md, phase 2)
    def _open_project(self, path: str):
        subprocess.run(["open", "-a", "Adobe Premiere Pro 2027", path], capture_output=True)

    def maint(self, action: str) -> str:
        d = self.ua / "maintenance"
        d.mkdir(parents=True, exist_ok=True)
        jid = f"{int(self.clock() * 1000)}-{action}"
        atomic_write_json(d / f"{jid}.json", {"id": jid, "action": action})
        self.note("action", f"asked the Bridge to {action.replace('_', ' ')}")
        return jid

    def maint_result(self, jid: str | None) -> dict | None:
        return _read(self.ua / "maintenance" / f"{jid}.result.json") if jid else None

    def _job(self, rec: dict, action: str, timeout: float) -> str:
        """Runs one Bridge job for the recovery; returns "running", "ok" or "failed" (failed also on timeout)."""
        jobs = rec.setdefault("jobs", {})
        if action not in jobs:
            jobs[action] = {"id": self.maint(action), "at": self.clock()}
            return "running"
        r = self.maint_result(jobs[action]["id"])
        if r is not None:
            if "noted" not in jobs[action]:
                jobs[action]["noted"] = True
                self.note("result", f"{action}: {'ok' if r.get('ok') else 'not done'} - {r.get('detail')}")
            return "ok" if r.get("ok") else "failed"
        return "failed" if self.clock() - jobs[action]["at"] > timeout else "running"

    def recover(self, obs: dict, active: bool) -> bool:
        """Advances the recovery one step per tick. True while a recovery is going on."""
        now, procs, run = self.clock(), obs["procs"], obs["run"]
        # only Premiere being gone starts a recovery: Adobe's crash reporter can stay open after Premiere is back
        crashed = not procs.get("premiere")
        rec = self.recovery
        if rec is None:
            if not (active and crashed):
                return False
            recent = [t for t in self.recoveries if now - t < 7200]
            if len(recent) >= 3:
                self.ask("crash-limit", "Premiere crashed 3 times in 2 hours",
                         "StyleCut stopped reopening it. Look at the Mac before running again.", ["OK"], obs)
                return False
            self.recoveries.append(now)
            rec = self.recovery = {"phase": "dismiss", "since": now, "runId": run["runId"], "step": run["step"],
                                   "projectPath": run["projectPath"]}
            self.note("crash", f"Premiere crashed at step {run['step']} of {run['steps']} ({run['action']}); reopening it")
            self.ask(f"crash-info-{int(now)}", "Premiere crashed - StyleCut is reopening it",
                     f"At step {run['step']} of {run['steps']} ({run['action']}). The run carries on from the last saved step.",
                     ["OK", "Stop the run"], obs)
        ph = rec["phase"]
        if ph == "dismiss":
            if procs.get("crashReporter") and self._job(rec, "dismiss_crash_report", 40) == "running":
                return True
            rec["phase"], rec["phaseAt"] = "reopen", now
            return True
        if ph == "reopen":
            if procs.get("premiere"):
                rec.setdefault("upAt", now)
                if now - rec["upAt"] >= 45:      # Premiere needs ~45 s to open the project
                    rec["phase"] = "dialogs"
                return True
            path = rec.get("projectPath") or ""
            if not rec.get("openedAt"):
                if not (path.endswith(".prproj") and Path(path).exists() and "(Beta)" not in path):
                    self.ask("crash-noproject", "Premiere crashed and StyleCut does not know which project to reopen",
                             f"Recorded path: {path or 'none'}. Open the project, then press Run UI Assist.", ["OK"], obs)
                    self.recovery = None
                    return False
                self.opener(path)
                rec["openedAt"] = now
                self.note("action", f"reopened {Path(path).name} in Premiere Pro 2027")
            elif now - rec["openedAt"] > 240:
                self.ask("crash-noopen", "Premiere did not open again after the crash", "Open it on the Mac.", ["OK"], obs)
                self.recovery = None
                return False
            return True
        if ph == "dialogs":
            if self._job(rec, "dismiss_startup_dialogs", 30) == "running":
                return True
            rec["phase"] = "panel"
            return True
        if ph == "panel":
            rec.setdefault("panelAt", now)
            st = self._job(rec, "load_panel", 60)
            if st == "running":
                return True
            if st == "failed":
                self.ask("crash-panel", "Premiere is open again but StyleCut could not load its panel",
                         "Load it in UXP Developer Tools; the run carries on by itself.", ["OK"], obs)
            if self._job(rec, "dock_panel", 40) == "running":
                return True
            rec["phase"], rec["resumeFrom"] = "resume", now
            return True
        if ph == "resume":
            if run["runId"] != rec["runId"] and run["resumed"] and run["state"] == "running":
                self.note("recovered", f"the panel carries on from the first step not done (was at step {rec['step']})")
                self.learn("After a Premiere crash, reopening the project and loading the panel lets the run carry on.", "supervisor")
                self.recovery = None
                return False
            # Run 20: Premiere Beta was open too and UXP Developer Tools loaded the panel there (2027 was still
            # starting): the panel must say it runs in Premiere 2027; if not, load it again (3 tries)
            diag = _read(self.root / ".backend" / "panel-diagnostics.json") or {}
            host = str((diag.get("versions") or {}).get("host") or "")
            fresh = (_parse(diag.get("writtenAt")) or 0) >= rec["panelAt"]
            if not (fresh and host.startswith(PREMIERE_HOST)) and now - rec["resumeFrom"] > 60 and rec.get("loads", 1) < 3:
                rec["loads"] = rec.get("loads", 1) + 1
                for j in ("load_panel", "dock_panel"):
                    rec.get("jobs", {}).pop(j, None)
                rec["phase"], rec["panelAt"] = "panel", now
                self.note("action", f"the panel is not in Premiere 2027 yet (it answered from {host or 'nowhere'}); loading it again")
                return True
            if now - rec["resumeFrom"] > 180:
                self.ask("crash-noresume", "Premiere is open again but the run did not carry on",
                         "Press Run UI Assist in the StyleCut panel; finished steps are kept.", ["OK"], obs)
                self.recovery = None
                return False
            return True
        return False

    # --- one tick
    def tick(self) -> dict:
        now = self.clock()
        self.read_answers()   # first: an answer can stop the run this very tick
        obs = observe(self.root, now, self.procs())
        sigs = signals(obs)
        self.tidy_questions(obs)
        self.offer_continue(obs)
        self.read_shouts(obs, sigs)   # the editor's "something's wrong" from the phone comes before routine looks
        run = obs["run"]
        acted = []
        # a run stopped here stays stopped (no crash recovery) even before the panel writes "cancelled"
        active = run["state"] == "running" and (run["updatedAgeSec"] or 1e9) < 4 * 3600 and run.get("runId") not in self.stopped
        recovering = self.recover(obs, active)
        # rules that are safe to act on alone (also with no AI configured); during a crash recovery only the Bridge
        # restart (it runs the recovery's jobs)
        for s in sigs:
            if recovering and s["kind"] not in ("bridge_down", "bridge_silent"):
                continue
            k = s["kind"]
            if k == "unreadable_request":
                f = s["detail"].split(" ")[0]
                self.quarantine(f, s["detail"])
                acted.append(k)
            elif k in ("bridge_down", "bridge_silent"):
                if self.restart_bridge(s["detail"]):
                    acted.append(k)
            elif k == "queue_stuck":
                if self.restart_bridge(s["detail"]):
                    acted.append(k)
            elif k == "request_lost":
                if self.requeue(run["waitingFor"]):
                    acted.append(k)
                elif run["waitingFor"] not in self.requeued:
                    self.skip(run["waitingFor"], "the Bridge lost this step and no copy was left to send again")
                    acted.append(k)
        sig_key = ",".join(sorted(s["kind"] for s in sigs))
        changed = sig_key != self.last_sig
        if changed and sigs:
            self.note("signals", "; ".join(f"{s['kind']}: {s['detail']}" for s in sigs))
        self.last_sig = sig_key
        look = None
        due = active and not recovering and (now - self.last_ai > AI_EVERY or (changed and sigs))
        if due and now - self.last_ai >= AI_MIN_GAP:
            self.last_ai = now
            look = ai_look(obs, sigs, self.journal_tail(), self.lessons(), self.provider())
            self.ai_working = bool(look.get("aiUsed"))
            if look.get("aiUsed"):
                self.note("look", f"{look['situation']} | {look['diagnosis']} -> {look['action']}",
                          confidence=look["confidence"], signals=sig_key)
                self.learn(look["lesson"], "ai", look["situation"])
                self.act_on_look(look, obs)
        # with no AI: a person must hear about stops the rules cannot fix
        # (run 12: between two AI looks the fallback still asked "Several steps in a row did not work" while the
        # AI had just judged the run fine; only when the AI itself is not answering)
        if not self.ai_working and not recovering:
            for s in sigs:
                if s["kind"] in ("crash_dialog", "premiere_down", "failures_in_a_row", "run_stalled", "step_overdue") and active:
                    self.ask(s["kind"], self.plain_title(s["kind"]), s["detail"], self.default_options(s["kind"]), obs)
        state = {"at": _iso(now), "active": active, "step": run["step"], "steps": run["steps"], "action": run["action"],
                 "signals": sigs, "acted": acted, "look": look if look and look.get("aiUsed") else None,
                 "recovery": {k: v for k, v in (self.recovery or {}).items() if k != "jobs"} or None}
        atomic_write_json(self.dir / "state.json", state)
        return state

    def act_on_look(self, look: dict, obs: dict):
        a, run = look["action"], obs["run"]
        if a == "restart_bridge":
            self.restart_bridge(look["diagnosis"] or "the AI saw it hang")
        elif a == "requeue_step" and run["waitingFor"]:
            self.requeue(run["waitingFor"])
        elif a == "skip_step" and run["waitingFor"]:
            self.skip(run["waitingFor"], look["diagnosis"] or "the AI judged this step cannot work now")
        elif a == "stop_run" and run.get("action") == "object_mask" and obs.get("bridge", {}).get("statusIsOld"):
            # live 2026-12-12: mask try 1 ended needs_user, the panel at once retried on another frame (which made the
            # mask), but the AI read the old needs_user and stopped the run in between. A failed last try stops the
            # run in the panel itself (maskPhaseMissing), so a mask stop waits for the try now running.
            self.note("action", "kept going: the 'no mask' status was from an earlier try; the panel is retrying the mask")
            return
        elif a == "stop_run":
            # run 17: stopped for an unanswered question about unverified words while the run was advancing fine.
            # Stop on its own only on a mask step or when the run has not moved for 5 minutes.
            step_age = obs.get("stepAgeSec")
            stuck = run.get("action") == "object_mask" or (step_age is not None and step_age >= STALL_FOR_STOP)
            # Live 2026-12-12: stopped mid-typing while Claude was setting the master's font on a lyric line (a Claude
            # step takes minutes). While Claude is acting on the step (agent-acting.json, under its 15 min limit)
            # the run is moving: keep going.
            acting = obs.get("agentActing") or {}
            since = _parse(acting.get("since")) if acting else None
            if since and time.time() - since < AGENT_STEP_LIMIT:
                self.note("action", "kept going: Claude is still working on this step")
                return
            if look["confidence"] >= STOP_CONFIDENCE and stuck:
                self.stop_run(look["diagnosis"] or look["situation"] or "the AI judged going on pointless")
                self.ask(f"stopped:{run.get('runId')}", "StyleCut stopped the run",
                         f"{look['situation']} {look['diagnosis']}".strip() + " Finished steps are kept; press Run UI Assist to carry on.",
                         ["OK"], obs)
                return
            a = "ask_user"   # not sure enough to stop alone: ask instead
        if a == "ask_user" or (look["question"] and look["confidence"] < 0.6):
            if not look["options"] or not any("stop" in o.lower() for o in look["options"]):
                look["options"] = (look["options"] or ["Keep going", "Skip this step"])[:3] + ["Stop the run"]
            q = look["question"] or look["diagnosis"] or look["situation"]
            self.ask(f"ai:{q[:60]}", q, f"{look['situation']} {look['diagnosis']}".strip(),
                     look["options"] or ["Keep going", "Skip this step", "Restart the Bridge", "I'll fix it on the Mac"], obs)

    @staticmethod
    def plain_title(kind: str) -> str:
        return {"crash_dialog": "Premiere crashed during the run", "premiere_down": "Premiere is not running",
                "failures_in_a_row": "Several steps in a row did not work", "run_stalled": "The run has not moved for 15 minutes",
                "step_overdue": "A step is taking much longer than expected"}.get(kind, kind)

    @staticmethod
    def default_options(kind: str) -> list[str]:
        if kind in ("crash_dialog", "premiere_down"):
            return ["I'll reopen Premiere", "Stop the run"]
        return ["Keep going", "Skip this step", "Restart the Bridge", "I'll fix it on the Mac"]

    def run(self):
        self.note("start", "supervisor watching")
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001  the supervisor must never take the backend down
                log.exception("supervisor tick failed: %s", e)
            self.stop.wait(self.interval)
