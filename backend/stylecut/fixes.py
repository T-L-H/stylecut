""""Something's wrong — fix it": the editor types what is wrong (on the live mirror, or after watching the timeline) and
the AI turns it into fixes StyleCut can really make, limited to what the creator's edit already does.

The AI sees the editor's words, the picture they saw (when there is one) and the run's steps (the panel's checkpoint,
.backend/uiassist/resume.json, or the last run). It may pick only:
  retype_word   a word on screen typed again with the editor's text (a set_text step)
  editor_size   a word put back at the editor's own size (a set_text step that came out too big or cut off)
  redo_step     a step done again as it is (never a mask already made: that would add a second mask)
  move_places   where impacts or words go (the note goes to placement_fix; used on the next Make)
  skip_step     stop waiting for the step the run is on
  restart_bridge, stop_run
Anything else (a new effect, a mask to redo) is not done: the reply says so plainly. The panel makes the step fixes
(uiassist/fixes/<id>.json); the supervisor does skip/restart/stop itself.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import reasoning
from .util import read_json

TYPES = ["retype_word", "editor_size", "redo_step", "move_places", "skip_step", "restart_bridge", "stop_run"]
STEP_TYPES = {"retype_word", "editor_size", "redo_step"}

SYSTEM = """You fix a music-video edit StyleCut is copying, in Adobe Premiere, from the creator's own master edit. The
editor watched it and typed what is wrong. Turn their words into fixes from this list only:
retype_word (stepId, text: a word on screen typed again with the right text, for a set_text step),
editor_size (stepId: a word put back at the editor's own size when it came out too big, too small or cut off),
redo_step (stepId: do that step again as it is, when it did not work),
move_places (impacts or which words show go somewhere else in the song; the editor's note is passed on as it is),
skip_step (the run is stuck on the step it is on), restart_bridge (the Bridge hangs), stop_run (the editor wants it stopped).
Never add a new effect, font, colour, transition or technique, and never redo an Object Mask that was already made
(it would add a second mask): for those, give no action and say plainly in reply what the editor should do in Premiere.
Pick the steps the editor means (by word, time or step number). Keep reply short and plain: what you will do. JSON only."""

SCHEMA = {"type": "object", "properties": {
    "understood": {"type": "boolean"}, "reply": {"type": "string"},
    "actions": {"type": "array", "items": {"type": "object", "properties": {
        "type": {"type": "string", "enum": TYPES}, "stepId": {"type": "string"}, "text": {"type": "string"}},
        "required": ["type", "stepId", "text"]}}},
    "required": ["understood", "reply", "actions"]}


def run_steps(root: Path) -> tuple[list[dict], dict]:
    """The run's steps with ids S1… (the panel's checkpoint while a run is on, else the last run) and its info
    (productionDir, songId, planId, sequenceId)."""
    ua = Path(root) / ".backend" / "uiassist"
    doc = None
    for name in ("resume.json", "last-run.json"):
        p = ua / name
        if p.exists():
            try:
                d = read_json(p)
            except (ValueError, OSError):
                continue
            if doc is None or str(d.get("at") or "") > str(doc.get("at") or ""):
                doc = d
    if not doc:
        return [], {}
    steps = []
    for i, u in enumerate((doc.get("result") or {}).get("uiAssist") or []):
        steps.append({"stepId": f"S{i + 1}", "slotId": u.get("slotId"), "action": u.get("action"), "atSec": u.get("atSec"),
                      "text": u.get("text"), "status": u.get("status"), "name": u.get("name"),
                      "detail": str(u.get("detail") or "")[:120], "maskMade": bool(u.get("maskImage"))})
    info = {k: doc.get(k) for k in ("productionDir", "songId", "planId", "referenceSequenceId")}
    info["sequenceId"] = (doc.get("result") or {}).get("sequenceId")
    return steps, info


def validate(raw: dict | None, steps: list[dict]) -> dict:
    """Only fixes StyleCut can make on steps that exist: anything else is dropped."""
    by_id = {s["stepId"]: s for s in steps}
    out = {"understood": bool((raw or {}).get("understood")), "reply": str((raw or {}).get("reply") or "").strip()[:500],
           "actions": []}
    for a in (raw or {}).get("actions") or []:
        t = a.get("type")
        if t not in TYPES:
            continue
        if t in STEP_TYPES:
            s = by_id.get(str(a.get("stepId") or "").strip())
            if s is None:
                continue
            if t in ("retype_word", "editor_size") and s["action"] != "set_text":
                continue
            if t == "redo_step" and s["action"] == "object_mask" and s["maskMade"]:
                continue   # a second mask on the clip would be worse
            act = {"type": t, "stepId": s["stepId"], "slotId": s["slotId"], "action": s["action"], "atSec": s["atSec"]}
            if t == "retype_word":
                text = str(a.get("text") or "").strip()
                if not text or len(text) > 60:
                    continue
                act["text"] = text
            out["actions"].append(act)
        else:
            out["actions"].append({"type": t})
    if out["understood"] and not out["actions"]:
        out["understood"] = False
    return out


def plan_fix(root: Path, note: str, image: str | None = None, provider=None) -> dict:
    """Returns {available, understood, reply, actions, info}; nothing is changed here."""
    steps, info = run_steps(root)
    prov = provider or reasoning.provider_from_config(reasoning.load_config(Path(root)))
    ok, why = prov.available()
    if not ok or isinstance(prov, reasoning.NoModel):
        return {"available": False, "understood": False, "reply": why, "actions": [], "info": info}
    run = {}
    try:
        run = read_json(Path(root) / ".backend" / "uiassist" / "run.json")
    except (ValueError, OSError):
        pass
    lines = [f"The editor says: \"{note}\"",
             f"Run: {run.get('state', 'none')}, on step {run.get('step')} of {run.get('steps')} ({run.get('action')})."]
    for s in steps[:300]:
        bits = [s["stepId"], str(s["action"]), f"at {float(s['atSec'] or 0):.2f}s", f"status {s['status']}"]
        if s.get("text"):
            bits.append(f"text \"{s['text']}\"")
        if s.get("name"):
            bits.append(f"clip {s['name']}")
        if s.get("maskMade"):
            bits.append("mask already made")
        if s.get("detail"):
            bits.append(f"({s['detail']})")
        lines.append(" ".join(bits))
    imgs = [image] if image and Path(image).exists() and not isinstance(prov, reasoning.Ollama) else None
    raw, why = reasoning._ask(prov, SYSTEM, "\n".join(lines), SCHEMA, images=imgs)
    if raw is None:
        return {"available": False, "understood": False, "reply": why, "actions": [], "info": info}
    return {"available": True, **validate(raw, steps), "info": info}
