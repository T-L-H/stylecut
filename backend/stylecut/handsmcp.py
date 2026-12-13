"""StyleCut's step tools for Claude Code (MCP over stdio), so a step can run on the creator's Claude plan.

stepagent.PlanHands starts the creator's own, unmodified Claude Code (`claude -p`) with this server as its only tools.
They are the same moves the API path gives Claude: screenshot/zoom/clicks/keys/typing/scroll/drag (run by the Bridge's
safe `computer` action), script_move (the Bridge's routine for the step) and step_done.

Environment (set by PlanHands): STYLECUT_ROOT, STYLECUT_STEP (the panel's request, JSON file) and STYLECUT_STEP_OUT
(JSON file this server keeps up to date: {"actions": [...], "script": {...}|null, "done": {...}|null}).
Plain JSON-RPC 2.0, one message per line (the MCP stdio transport); no extra package needed.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import uuid
from pathlib import Path

from .stepagent import PASSTHROUGH_KEYS, Bridge, bridge_timeout
from .util import atomic_write_json

POINT = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
         "description": "[x, y] in pixels of the latest full screenshot (screen points)"}
MODS = {"type": "string", "description": "modifier keys held, e.g. shift, cmd, alt, ctrl or cmd+shift"}

TOOLS = [
    {"name": "screenshot", "description": "Take a screenshot of the whole screen. Coordinates for the other tools are "
                                          "pixels of this picture.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "zoom", "description": "A sharp close-up of a region of the screen; coordinates stay those of the full screenshot.",
     "inputSchema": {"type": "object", "properties": {"region": {"type": "array", "items": {"type": "number"}, "minItems": 4,
                                                                  "maxItems": 4, "description": "[x0, y0, x1, y1]"}},
                     "required": ["region"]}},
    {"name": "click", "description": "Click at a point (Premiere must be in front; the Bridge brings it).",
     "inputSchema": {"type": "object", "properties": {
         "coordinate": POINT, "button": {"type": "string", "enum": ["left", "right"]},
         "count": {"type": "integer", "enum": [1, 2, 3], "description": "2 = double click, 3 = triple click"},
         "modifiers": MODS}, "required": ["coordinate"]}},
    {"name": "drag", "description": "Press at start, move with the button down, release at end (drag and drop).",
     "inputSchema": {"type": "object", "properties": {"start": POINT, "end": POINT, "modifiers": MODS},
                     "required": ["start", "end"]}},
    {"name": "move", "description": "Move the pointer to a point and rest there (hover).",
     "inputSchema": {"type": "object", "properties": {"coordinate": POINT}, "required": ["coordinate"]}},
    {"name": "scroll", "description": "Scroll the wheel at a point.",
     "inputSchema": {"type": "object", "properties": {
         "coordinate": POINT, "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
         "amount": {"type": "integer", "minimum": 1, "maximum": 30}}, "required": ["direction"]}},
    {"name": "type", "description": "Type one line of text where the focus is (press Return with key).",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "key", "description": "Press a key or shortcut, e.g. Return, Tab, cmd+z, shift+o. Escape and "
                                   "quit/close/save shortcuts are refused.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"},
                                                      "repeat": {"type": "integer", "minimum": 1, "maximum": 30}},
                     "required": ["text"]}},
    {"name": "wait", "description": "Wait a number of seconds (at most 30) for Premiere to finish something.",
     "inputSchema": {"type": "object", "properties": {"seconds": {"type": "number"}}, "required": ["seconds"]}},
    {"name": "script_move", "description": "Run StyleCut's own routine for this step through the Bridge (the precise "
                                           "scripted move), optionally with changed settings. Returns its report and "
                                           "a picture of Premiere afterwards. A tracked mask can take minutes.",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string", "description": "set_text: words to type instead of the planned ones"},
         "clickNorm": {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
                       "description": "object_mask: where to click, 0..1 of the Program Monitor picture"},
         "tracking": {"type": "string", "enum": ["both", "forward", "backward", "none"]},
         "assignOnly": {"type": "boolean", "description": "object_mask: only move the newest mask onto Opacity"}}}},
    {"name": "step_done", "description": "Finish this step: done (result checked on screen), failed, or needs_user "
                                         "(only the creator can unblock it; say how in detail).",
     "inputSchema": {"type": "object", "properties": {
         "status": {"type": "string", "enum": ["done", "failed", "needs_user"]}, "detail": {"type": "string"},
         **{k: {"type": "string", "enum": ["yes", "no", "not_checked"],
                "description": f"mask steps, checked on screen: {d}; not_checked otherwise"} for k, d in (
             ("maskMade", "an Object Mask for this clip is in Effect Controls"),
             ("maskOnOpacity", "it sits under Opacity, not Unassigned Masks"), ("tracked", "it was tracked through the clip"))},
         "masterFont": {"type": "string", "description": "template word steps: the master's font as Premiere names it, "
                        "with style and size (e.g. 'Vampire Wars Italic, 100'), once you have seen it"}},
         "required": ["status", "detail"]}},
]


def _image(path: str) -> dict | None:
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    kind = "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/png"
    return {"type": "image", "data": base64.standard_b64encode(data).decode(), "mimeType": kind}


def to_op(name: str, a: dict) -> dict:
    """This server's tool arguments → one Bridge ComputerOp (same names as the API computer toolset)."""
    if name == "screenshot":
        return {"name": "screenshot"}
    if name == "zoom":
        return {"name": "zoom", "region": a.get("region")}
    if name == "click":
        n = {1: "", 2: "double_", 3: "triple_"}.get(int(a.get("count") or 1), "")
        op = {"name": f"{n}click" if n else ("right_click" if a.get("button") == "right" else "left_click"),
              "coordinate": a.get("coordinate")}
        if a.get("modifiers") and not n:
            op["text"] = a["modifiers"]
        return op
    if name == "drag":
        return {"name": "left_click_drag", "startCoordinate": a.get("start"), "coordinate": a.get("end")}
    if name == "move":
        return {"name": "mouse_move", "coordinate": a.get("coordinate")}
    if name == "scroll":
        op = {"name": "scroll", "scrollDirection": a.get("direction"), "scrollAmount": int(a.get("amount") or 3)}
        if a.get("coordinate"):
            op["coordinate"] = a["coordinate"]
        return op
    if name == "type":
        return {"name": "type", "text": a.get("text")}
    if name == "key":
        return {"name": "key", "text": a.get("text"), **({"repeat": int(a["repeat"])} if a.get("repeat") else {})}
    if name == "wait":
        return {"name": "wait", "duration": float(a.get("seconds") or 1)}
    raise ValueError(f"unknown tool {name}")


class Hands:
    def __init__(self, root: Path, req: dict, out: Path, bridge: Bridge | None = None):
        self.req, self.out = req, out
        self.bridge = bridge or Bridge(Path(root) / ".backend" / "uiassist")
        self.state = {"actions": [], "script": None, "done": None}
        self.save()

    def save(self):
        atomic_write_json(self.out, self.state)

    def call(self, name: str, args: dict) -> tuple[list, bool]:
        """Returns (MCP content, isError)."""
        if name == "step_done":
            self.state["done"] = {"status": args.get("status"), "detail": args.get("detail") or "",
                                  **{k: args[k] for k in ("maskMade", "maskOnOpacity", "tracked", "masterFont") if k in args}}
            self.save()
            return [{"type": "text", "text": "ok: step finished"}], False
        if name == "script_move" and (self.req.get("action") == "fix" or self.req.get("template")):
            return [{"type": "text", "text": "error: there is no StyleCut routine for a fix; use the other tools"}], True
        if name == "script_move":
            patch = {k: v for k, v in args.items() if k in PASSTHROUGH_KEYS}
            if patch.get("tracking") == "none":
                patch["tracking"] = None
            sub = {**self.req, **patch, "requestId": f"{self.req['requestId']}-s{uuid.uuid4().hex[:6]}"}
            r = self.bridge.ask(sub, bridge_timeout(sub))
            self.state["script"] = r
            self.state["actions"].append(f"script_move {json.dumps(patch)} -> {r.get('status')}: {r.get('detail')}")
            self.save()
            report = {k: v for k, v in r.items() if k not in ("requestId", "afterImage", "frameImage", "agent")}
            content = [{"type": "text", "text": json.dumps(report)}]
            img = r.get("afterImage") and _image(r["afterImage"])
            if img:
                content.append(img)
            return content, False
        op = to_op(name, args)
        sub = {k: self.req[k] for k in ("sequenceId", "referenceSequenceId", "slotId", "atSec", "trackIndex", "frameWidth",
                                        "frameHeight", "sequenceName") if k in self.req}
        sub.update(requestId=f"{self.req['requestId']}-c{uuid.uuid4().hex[:6]}", action="computer", ops=[op])
        r = self.bridge.ask(sub, 120 + float(op.get("duration") or 0))
        o = (r.get("opResults") or [None])[0]
        if name != "screenshot" and name != "zoom":
            self.state["actions"].append(f"{name} {json.dumps(args)} -> {o or r.get('detail')}")
            self.save()
        if o is None:
            return [{"type": "text", "text": f"Error: {r.get('detail') or 'no answer from the Bridge'}"}], True
        if o.startswith("error:"):
            return [{"type": "text", "text": f"Error: {o[6:]}"}], True
        if o.startswith("image:"):
            img = _image(o[6:])
            return ([img], False) if img else ([{"type": "text", "text": "Error: the screenshot could not be read"}], True)
        return [{"type": "text", "text": o}], False


def handle(hands: Hands, msg: dict) -> dict | None:
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None   # a notification (e.g. notifications/initialized)
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion") or "2025-06-18", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "stylecut", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            content, err = hands.call(params.get("name"), params.get("arguments") or {})
        except Exception as e:   # noqa: BLE001  (reported to Claude as a tool error, the server keeps going)
            content, err = [{"type": "text", "text": f"Error: {e}"}], True
        result = {"content": content, "isError": err}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    root = Path(os.environ["STYLECUT_ROOT"])
    req = json.loads(Path(os.environ["STYLECUT_STEP"]).read_text())
    hands = Hands(root, req, Path(os.environ["STYLECUT_STEP_OUT"]))
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        reply = handle(hands, msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
