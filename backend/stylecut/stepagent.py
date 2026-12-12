"""Claude in charge of every UI Assist step (the creator asked for it on 2026-12-12: "Can Claude just click the whole
time for each step instead of when things fail?").

The panel writes each Bridge request to uiassist/agent-inbox/ instead of uiassist/inbox/ while this agent says it is
ready (uiassist/agent.json). For each request Claude sees the screen, decides, and acts with two kinds of tools:

  * the script's move (`script_move`): the Bridge's own precise routine for the step (make/track/assign a mask, type
    words, set a speed, replay a recipe), passed on to the Bridge unchanged, its result and a picture returned;
  * the computer toolset (computer_toolset_20260801): screenshots, clicks, keys, typing, scrolling, drags, run by the
    Bridge's `computer` action, which refuses Esc, quit/close/save keys and acts only while Premiere is in front.

Claude ends with `step_done`, and its outcome is written to uiassist/outbox/<requestId>.json, where the panel waits as
before (and still verifies through the Premiere API). Pure measurements (the mask frame scan, the word-box measure) go
straight to the Bridge: there is nothing for Claude to decide in them. Without credentials, or when the API fails, the
request goes straight to the Bridge too, so a run never depends on the agent being up.

Files (all under <root>/.backend/uiassist/):
  agent.json         {"ready", "model", "why", "updatedAt"} rewritten every few seconds
  agent-inbox/       requests from the panel;  agent-taken/  the ones taken
  agent-acting.json  {"requestId", "since", "turn", "doing"} while a step is being worked on (the supervisor reads it)
  agent-log.jsonl    one line per tool call and per step result
"""
from __future__ import annotations

import base64
import json
import logging
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import reasoning
from .util import atomic_write_json

log = logging.getLogger("stylecut.stepagent")

HANDS_MODEL = "claude-opus-5-5"     # the hands: Claude clicks every step (Sonnet keeps watching in the supervisor)
MAX_TURNS = 25                      # model calls per step before it is handed back as failed
BRIDGE_TIMEOUT = {"object_mask": 420, "set_text": 150, "set_speed": 120, "replay": 240, "computer": 120}
NOT_EXECUTED = "Not executed: an earlier computer action in this turn failed."
PASSTHROUGH_KEYS = ("text", "clickNorm", "tracking", "assignOnly", "assignTo", "speed")

SYSTEM = """You are StyleCut's hands inside Adobe Premiere Pro 2027 on the creator's Mac. StyleCut rebuilds a music \
video edit the creator made once (the master) for a new song. A panel inside Premiere does everything the Premiere API \
can do; you do the steps the API cannot do, one step per conversation, by looking at the screen and acting.

You have:
- script_move: StyleCut's own precise routine for this step (it finds the Program Monitor, the person, Effect Controls \
rows and so on, and clicks for you). It is usually the fastest and most exact way to do the step, so try it first unless \
the screen shows it cannot work (for example a dialog is open). It returns what it saw and a picture of Premiere after.
- the computer tools: screenshot, zoom, clicks, drags, scroll, type, key, wait. Coordinates are pixels of the latest full \
screenshot, which are the screen's points. Use them to check the result and to fix what the routine missed (a wrong tab \
in front, a panel scrolled away, a twirl closed, a word not replaced, a mask not on Opacity), or to do the step yourself.
- step_done: call it once at the end with what happened.

Rules, always:
- Never press Escape (it switches StyleCut's assist off), never quit, close, save, export or switch apps; those keys \
are refused anyway. Never answer macOS permission or password prompts: report needs_user instead.
- Work only in Premiere Pro and only on the step's sequence. Never edit the master or reference sequences (their \
names include "Nested Sequence 01" when they are not a "- StyleCut" copy, IMG_4955, NS03, NS05, NS06); viewing them is fine.
- Do only this step. Do not tidy up, rename, delete or move other clips.
- Keep the panel's set-up: it put the playhead, selected the clip and hid other tracks before calling you.
- Look before you click: take a screenshot first if you have not seen the screen yet. After changes, check with a \
screenshot or zoom that the result is really there before calling step_done with done.
- If something only the creator can do blocks you, call step_done with needs_user and say what to do in one plain line.
Keep text short: one sentence before an action at most."""

COMPUTER_TOOLSET = {"type": "computer_toolset_20260801",
                    "configs": {"middle_click": {"enabled": False}, "hold_key": {"enabled": False}}}

SCRIPT_MOVE = {
    "name": "script_move",
    "description": "Run StyleCut's own routine for this step through the Bridge (the precise scripted move), "
                   "optionally with changed settings. Returns the routine's report as JSON and a picture of Premiere "
                   "afterwards. It may take up to a few minutes for a tracked mask.",
    "input_schema": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "set_text: the words to type instead of the planned ones"},
            "clickNorm": {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
                          "required": ["x", "y"], "additionalProperties": False,
                          "description": "object_mask: where to click, 0..1 of the Program Monitor picture"},
            "tracking": {"type": "string", "enum": ["both", "forward", "backward", "none"]},
            "assignOnly": {"type": "boolean", "description": "object_mask: only move the newest mask onto Opacity"},
        },
        "additionalProperties": False,
    },
}

STEP_DONE = {
    "name": "step_done",
    "description": "Finish this step. done = the result is on screen and checked; failed = it could not be done; "
                   "needs_user = only the creator can unblock it (say how in detail).",
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "status": {"type": "string", "enum": ["done", "failed", "needs_user"]},
            "detail": {"type": "string", "description": "one plain sentence on what you did and saw"},
        },
        "required": ["status", "detail"],
        "additionalProperties": False,
    },
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _get(block, key, default=None):
    return block.get(key, default) if isinstance(block, dict) else getattr(block, key, default)


def _image_part(path: str) -> dict | None:
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    kind = "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png"
    return {"type": "image", "source": {"type": "base64", "media_type": kind, "data": base64.standard_b64encode(data).decode()}}


def bridge_timeout(req: dict) -> float:
    """As the panel allows: a tracked mask takes about 25 s per clip second (at most 30 min) plus two minutes."""
    if req.get("action") == "object_mask" and req.get("tracking") and not req.get("lookOnly"):
        return min(1800.0, max(180.0, float(req.get("clipSec") or 0) * 25)) + 120
    return float(BRIDGE_TIMEOUT.get(req.get("action"), 180))


def is_measurement(req: dict) -> bool:
    """Requests that only look or measure: nothing to decide, straight to the Bridge."""
    if req.get("lookOnly"):
        return True
    return req.get("action") == "set_text" and not (req.get("text") or "").strip()


def goal(req: dict) -> str:
    """The step in plain words, from the request the panel made."""
    a, v, at = req.get("action"), int(req.get("trackIndex", 0)) + 1, float(req.get("atSec", 0))
    seq = req.get("sequenceName") or req.get("sequenceId")
    where = f'the clip on V{v} at {at:.2f} s of the sequence "{seq}"'
    if a == "object_mask" and req.get("assignOnly"):
        return f"Move the newest Object Mask of {where} from Effect Controls › Unassigned Masks onto its Opacity effect."
    if a == "object_mask":
        g = f"Make an Object Mask on the person in {where} (Effect Controls shows the mask as 'Object Mask (n)')"
        t = req.get("tracking")
        if t and t != "none":
            g += f", track it {'both ways (◀▶)' if t == 'both' else t} so it follows the person through the whole clip"
        if req.get("assignTo") == "opacity":
            g += ", then move it onto the clip's Opacity effect so the clip is cut out to the person"
        return g + ". Mask the clean picture: the clip's look effects are added afterwards by the panel."
    if a == "set_text":
        return (f'Replace the words of the text graphic in {where} with exactly: "{req.get("text")}". The panel hid the '
                "other video tracks, so the word is drawn alone on black in the Program Monitor.")
    if a == "set_speed":
        return f"Set the speed of {where} to {float(req.get('speed') or 0) * 100:.0f}% (Clip › Speed/Duration…)."
    if a == "replay":
        steps = "; ".join(s.get("why") or json.dumps({k: s[k] for k in ("do", "path", "keys", "text") if s.get(k)})
                          for s in (req.get("steps") or []))
        return f"Repeat what the creator did on {where}: {steps}."
    return f"Do the {a} step on {where}."


class Bridge:
    """Requests to the StyleCut Bridge through its file inbox, answered in its outbox."""

    def __init__(self, ua: Path, clock=time.time, sleep=time.sleep):
        self.ua, self.clock, self.sleep = ua, clock, sleep

    def ask(self, req: dict, timeout: float, cancelled=lambda: False) -> dict:
        rid = req["requestId"]
        atomic_write_json(self.ua / "inbox" / f"{rid}.json", req)
        out, end = self.ua / "outbox" / f"{rid}.json", self.clock() + timeout
        while self.clock() < end:
            if out.exists():
                r = _read(out)
                if r is not None:
                    return r
            if cancelled():
                inbox = self.ua / "inbox" / f"{rid}.json"
                if inbox.exists():
                    inbox.unlink(missing_ok=True)
                    return {"requestId": rid, "status": "failed", "detail": "cancelled"}
            self.sleep(0.4)
        return {"requestId": rid, "status": "failed", "detail": "StyleCut Bridge did not answer"}


class StepAgent:
    def __init__(self, root: Path, client=None, bridge: Bridge | None = None, model: str | None = None,
                 effort: str = "medium", clock=time.time, sleep=time.sleep):
        self.root = Path(root)
        self.ua = self.root / ".backend" / "uiassist"
        for d in ("agent-inbox", "agent-taken", "inbox", "outbox"):
            (self.ua / d).mkdir(parents=True, exist_ok=True)
        self.client, self.model, self.effort = client, model, effort
        self.bridge = bridge or Bridge(self.ua, clock, sleep)
        self.clock, self.sleep = clock, sleep
        self.fallbacks = True
        self._stop = threading.Event()

    # ---- readiness ------------------------------------------------------------------------------------------------
    def readiness(self) -> tuple[bool, str]:
        if self.client is not None:
            return True, "test client"
        cfg = reasoning.load_config(self.root)
        if (cfg.get("provider") or "").lower() != "anthropic":
            return False, "the AI provider is not Claude (ai.json)"
        if not cfg.get("allowExternal"):
            return False, "sending to Anthropic is off (ai.json allowExternal)"
        if cfg.get("hands") is False:
            return False, "Claude's hands are switched off (ai.json hands: false)"
        try:
            import anthropic
            self.client = anthropic.Anthropic()   # credentials from `ant auth login` or ANTHROPIC_API_KEY
        except Exception as e:   # noqa: BLE001  (no package or no credentials: the run goes on without the agent)
            return False, f"no Claude client: {e}"
        self.model = self.model or cfg.get("handsModel") or HANDS_MODEL
        self.effort = cfg.get("handsEffort") or self.effort
        return True, f"Claude ({self.model}) clicks every step"

    def heartbeat(self, ready: bool, why: str):
        atomic_write_json(self.ua / "agent.json", {"ready": ready, "model": self.model or HANDS_MODEL, "why": why,
                                                   "updatedAt": _now()})

    def journal(self, **entry):
        with open(self.ua / "agent-log.jsonl", "a") as f:
            f.write(json.dumps({"at": _now(), **entry}) + "\n")

    # ---- loop -----------------------------------------------------------------------------------------------------
    def start(self):
        threading.Thread(target=self.run_forever, name="stylecut-stepagent", daemon=True).start()
        return self

    def run_forever(self):
        ready, why = self.readiness()
        last = 0.0
        while not self._stop.is_set():
            if self.clock() - last > 5:
                if not ready:
                    ready, why = self.readiness()
                self.heartbeat(ready, why)
                last = self.clock()
            if not self.poll_once(ready):
                self.sleep(0.4)

    def poll_once(self, ready: bool = True) -> bool:
        files = sorted((self.ua / "agent-inbox").glob("*.json"), key=lambda p: p.stat().st_mtime)
        if not files:
            return False
        f = files[0]
        req = _read(f)
        taken = self.ua / "agent-taken" / f.name
        try:
            shutil.move(str(f), taken)
        except OSError:
            return True
        if req is None:
            return True
        rid = req.get("requestId") or f.stem
        started = self.clock()
        atomic_write_json(self.ua / "agent-acting.json", {"requestId": rid, "since": _now(), "turn": 0, "doing": "starting"})
        try:
            result = self.handle(req) if ready else self.passthrough(req, "Claude is not set up for clicking")
        except Exception as e:   # noqa: BLE001  (an API or code fault never strands the panel: the script does the step)
            log.exception("step agent failed on %s", rid)
            result = self.passthrough(req, f"Claude could not act ({type(e).__name__}: {e})")
        result = {**result, "requestId": rid}
        atomic_write_json(self.ua / "outbox" / f"{rid}.json", result)
        (self.ua / "agent-acting.json").unlink(missing_ok=True)
        self.journal(requestId=rid, action=req.get("action"), status=result.get("status"), detail=result.get("detail"),
                     sec=round(self.clock() - started, 1), agent=result.get("agent"))
        return True

    def cancelled_since(self, t0: float):
        def check() -> bool:
            c = _read(self.ua / "control.json") or {}
            if not c.get("stop"):
                return False
            try:
                return datetime.fromisoformat(str(c.get("stopAt")).replace("Z", "+00:00")).timestamp() >= t0 - 1
            except ValueError:
                return False
        return check

    def passthrough(self, req: dict, why: str | None = None) -> dict:
        sub = {**req, "requestId": f"{req['requestId']}-s{uuid.uuid4().hex[:6]}"}
        r = self.bridge.ask(sub, bridge_timeout(req), self.cancelled_since(self.clock()))
        if why:
            r = {**r, "agent": {"used": False, "why": why}}
        return r

    # ---- one step with Claude --------------------------------------------------------------------------------------
    def handle(self, req: dict) -> dict:
        if is_measurement(req):
            return self.passthrough(req)
        rid, t0 = req["requestId"], self.clock()
        cancelled = self.cancelled_since(t0)
        messages: list = [{"role": "user", "content": [
            {"type": "text", "text": f"Step: {goal(req)}\n\nThe request from the panel: "
                                     + json.dumps({k: v for k, v in req.items() if k not in ("steps",) and v is not None})}]}]
        last_script: dict | None = None
        moves = clicks = 0
        for turn in range(MAX_TURNS):
            if cancelled():
                return {"status": "failed", "detail": "cancelled", "agent": {"used": True, "turns": turn}}
            atomic_write_json(self.ua / "agent-acting.json", {"requestId": rid, "since": _iso(t0), "turn": turn + 1,
                                                              "doing": "thinking"})
            resp = self.call(messages)
            content = _get(resp, "content") or []
            messages.append({"role": "assistant", "content": content})
            stop = _get(resp, "stop_reason")
            if stop == "refusal":
                # the routine already ran: keep its outcome (running it again could make a second mask)
                return {**last_script, "agent": {"used": True, "why": "the model declined"}} if last_script \
                    else self.passthrough(req, "the model declined this step")
            if stop == "max_tokens":
                messages.append({"role": "user", "content": "Your answer was cut off. Continue with one short action."})
                continue
            uses = [b for b in content if _get(b, "type") == "tool_use"]
            if not uses:
                messages.append({"role": "user", "content": "Call step_done when the step is finished, or act."})
                continue
            results, finished, failed = [], None, False
            i = 0
            while i < len(uses):
                b = uses[i]
                if _get(b, "toolset_name") == "computer":
                    group = []
                    while i < len(uses) and _get(uses[i], "toolset_name") == "computer":
                        group.append(uses[i]); i += 1
                    if failed:
                        results += [self.toolset_result(g, NOT_EXECUTED, True) for g in group]
                        continue
                    clicks += len(group)
                    rs, failed = self.run_computer(req, group, cancelled)
                    results += rs
                    continue
                i += 1
                name, inp = _get(b, "name"), _get(b, "input") or {}
                if name == "step_done":
                    finished = inp
                    results.append({"type": "tool_result", "tool_use_id": _get(b, "id"), "content": "ok"})
                elif name == "script_move":
                    moves += 1
                    atomic_write_json(self.ua / "agent-acting.json", {"requestId": rid, "since": _iso(t0),
                                                                      "turn": turn + 1, "doing": "script move"})
                    patch = {k: v for k, v in inp.items() if k in PASSTHROUGH_KEYS}
                    if patch.get("tracking") == "none":
                        patch["tracking"] = None
                    last_script = self.passthrough({**req, **patch})
                    self.journal(requestId=rid, tool="script_move", patch=patch, status=last_script.get("status"),
                                 detail=last_script.get("detail"))
                    report = {k: v for k, v in last_script.items() if k not in ("requestId", "afterImage", "frameImage", "agent")}
                    parts = [{"type": "text", "text": json.dumps(report)}]
                    img = last_script.get("afterImage") and _image_part(last_script["afterImage"])
                    if img:
                        parts.append(img)
                    results.append({"type": "tool_result", "tool_use_id": _get(b, "id"), "content": parts})
                else:
                    results.append({"type": "tool_result", "tool_use_id": _get(b, "id"), "is_error": True,
                                    "content": f"unknown tool {name}"})
            if finished:
                status = finished.get("status") if finished.get("status") in ("done", "failed", "needs_user") else "failed"
                out = {**(last_script or {}), "status": status, "detail": finished.get("detail") or status,
                       "agent": {"used": True, "turns": turn + 1, "scriptMoves": moves, "clicks": clicks,
                                 "scriptStatus": (last_script or {}).get("status")}}
                if clicks:   # Claude changed the screen after the routine: its measurements may be out of date
                    out["agent"]["changedAfterScript"] = True
                return out
            messages.append({"role": "user", "content": results})
        return {**(last_script or {}), "status": "failed", "detail": f"Claude did not finish the step in {MAX_TURNS} turns",
                "agent": {"used": True, "turns": MAX_TURNS, "scriptMoves": moves, "clicks": clicks}}

    def toolset_result(self, block, content, is_error=False) -> dict:
        r = {"type": "tool_result", "tool_use_id": _get(block, "id"), "toolset_name": "computer", "content": content}
        if is_error:
            r["is_error"] = True
        return r

    @staticmethod
    def to_op(name: str, inp: dict) -> dict:
        keys = {"coordinate": "coordinate", "start_coordinate": "startCoordinate", "text": "text",
                "scroll_direction": "scrollDirection", "scroll_amount": "scrollAmount", "repeat": "repeat",
                "duration": "duration", "region": "region"}
        if hasattr(inp, "model_dump"):
            inp = inp.model_dump(exclude_none=True)
        return {"name": name, **{keys[k]: v for k, v in dict(inp).items() if k in keys and v is not None}}

    def run_computer(self, req: dict, group: list, cancelled) -> tuple[list, bool]:
        ops = [self.to_op(_get(b, "name"), _get(b, "input") or {}) for b in group]
        sub = {k: req[k] for k in ("sequenceId", "referenceSequenceId", "slotId", "atSec", "trackIndex", "frameWidth",
                                   "frameHeight", "sequenceName") if k in req}
        sub.update(requestId=f"{req['requestId']}-c{uuid.uuid4().hex[:6]}", action="computer", ops=ops)
        r = self.bridge.ask(sub, BRIDGE_TIMEOUT["computer"] + sum(float(o.get("duration") or 0) for o in ops), cancelled)
        self.journal(requestId=req["requestId"], tool="computer", ops=[o["name"] for o in ops], status=r.get("status"),
                     detail=r.get("detail"))
        outs = r.get("opResults") or []
        results, failed = [], False
        for n, b in enumerate(group):
            if failed:
                results.append(self.toolset_result(b, NOT_EXECUTED, True)); continue
            o = outs[n] if n < len(outs) else None
            if o is None:
                failed = True
                why = r.get("detail") if r.get("status") != "done" else "no answer for this action"
                results.append(self.toolset_result(b, f"Error: {why}", True))
            elif o.startswith("error:"):
                failed = True
                results.append(self.toolset_result(b, f"Error: {o[6:]}", True))
            elif o.startswith("image:"):
                img = _image_part(o[6:])
                results.append(self.toolset_result(b, [img] if img else "Error: the screenshot could not be read", not img))
                failed = failed or not img
            else:
                results.append(self.toolset_result(b, [{"type": "text", "text": o}]))
        return results, failed

    def call(self, messages: list):
        kw = dict(model=self.model or HANDS_MODEL, max_tokens=16000, system=SYSTEM,
                  tools=[COMPUTER_TOOLSET, SCRIPT_MOVE, STEP_DONE], messages=messages,
                  output_config={"effort": self.effort}, cache_control={"type": "ephemeral"})
        if self.fallbacks:
            try:
                with self.client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kw) as s:
                    return s.get_final_message()
            except Exception as e:   # noqa: BLE001
                if type(e).__name__ != "BadRequestError" or "fallback" not in str(e).lower():
                    raise
                self.fallbacks = False   # this account or tool set does not take fallbacks: plain requests from now on
                log.warning("server-side fallbacks refused, going on without: %s", e)
        with self.client.messages.stream(**kw) as s:
            return s.get_final_message()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()
