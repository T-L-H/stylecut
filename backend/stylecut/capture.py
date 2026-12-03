"""Learning Session capture (docs/PLAN.md phase 19): HOW the master edit was made.

StyleCut Bridge records, while the panel's Learning Session runs (<session>/capture/):
  * input.jsonl: clicks, drags, scrolls, keys, modifiers, with wall-clock time `t`, the recording segment `seg` and
    the time into that segment's video `tSeg`; for clicks the Accessibility element under the pointer, the focused
    window and (when the Bridge could read the screen) the Premiere panel and the text next to the pointer;
  * screen-NNN.mov: Premiere's windows, one video per segment.
The panel's snapshots say WHAT changed. This module turns raw input into named actions (menu paths, Premiere tools
and shortcuts, typed text, clicks on a panel) and attaches to every snapshot change the actions that most likely
made it, with the video span to look at. Nothing here is guessed silently: every link carries a confidence.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from . import recipes
from .util import new_id, parse_iso

# Premiere Pro (macOS) default keyboard shortcuts that change what the editor is doing. A user may have custom
# shortcuts, so a key is always reported with its raw form too.
TOOLS = {"v": "Selection tool", "a": "Track Select Forward tool", "b": "Ripple Edit tool", "n": "Rolling Edit tool",
         "r": "Rate Stretch tool", "c": "Razor tool", "y": "Slip tool", "u": "Slide tool", "p": "Pen tool",
         "h": "Hand tool", "z": "Zoom tool", "t": "Type tool"}
SHORTCUTS = {
    "cmd+z": "Undo", "cmd+shift+z": "Redo", "cmd+k": "Add Edit", "cmd+shift+k": "Add Edit to All Tracks",
    "cmd+c": "Copy", "cmd+v": "Paste", "cmd+opt+v": "Paste Attributes", "cmd+x": "Cut", "cmd+d": "Apply Video Transition",
    "cmd+shift+d": "Apply Audio Transition", "shift+d": "Apply Default Transitions", "cmd+r": "Speed/Duration",
    "cmd+s": "Save", "cmd+a": "Select All", "cmd+g": "Group", "cmd+shift+g": "Ungroup", "cmd+l": "Link",
    "cmd+i": "Import", "cmd+n": "New Sequence", "cmd+b": "New Bin", "cmd+m": "Export Media", "shift+3": "Timeline panel",
    "shift+5": "Effect Controls panel", "shift+4": "Program Monitor panel", "shift+7": "Effects panel",
    "opt+delete": "Ripple Delete", "delete": "Clear", "backspace": "Clear", "return": "Render Effects In to Out",
    "i": "Mark In", "o": "Mark Out", "m": "Add Marker", "x": "Mark Clip", ".": "Overwrite", ",": "Insert",
    "f": "Match Frame", "q": "Ripple Trim Previous Edit to Playhead", "w": "Ripple Trim Next Edit to Playhead",
    "cmd+shift+n": "Nest", "e": "Extend Edit",
}
# Keys that only move the view or play: not editing actions.
NAVIGATION = {"space", "j", "k", "l", "left", "right", "up", "down", "home", "end", "=", "-", "\\", "shift+left", "shift+right"}
KEY_NAMES = {36: "return", 48: "tab", 49: "space", 51: "backspace", 117: "delete", 53: "escape", 123: "left", 124: "right",
             125: "down", 126: "up", 115: "home", 119: "end"}


def load(capture_dir: Path) -> list[dict]:
    """The rows of input.jsonl, in time order (torn lines from a crash are skipped)."""
    p = Path(capture_dir) / "input.jsonl"
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    # The Bridge reads the screen around a click after logging it: its panel/near-text row joins the click by `cid`.
    ctx = {r["cid"]: r for r in rows if r.get("type") == "click_context" and r.get("cid")}
    rows = [r for r in rows if r.get("type") != "click_context"]
    for r in rows:
        c = ctx.get(r.get("cid"))
        if c and "context" not in r:
            r["context"] = {"panel": c.get("panel"), "near": c.get("near"),
                            **({"tracker": c["tracker"]} if c.get("tracker") else {})}
    rows.sort(key=lambda r: parse_iso(r["t"]))
    return rows


def _key(row: dict) -> str:
    k = KEY_NAMES.get(row.get("keyCode")) or (row.get("key") or "").lower()
    mods = [m for m in ("cmd", "ctrl", "opt", "shift") if m in (row.get("mods") or [])]
    return "+".join(mods + [k]) if k else ""


def _printable(row: dict) -> bool:
    mods = set(row.get("mods") or []) - {"shift"}
    k = row.get("key") or ""
    return not mods and len(k) == 1 and k.isprintable() and row.get("keyCode") not in KEY_NAMES


def _menu_path(el: dict) -> str | None:
    role, title = el.get("role"), el.get("title")
    if role not in ("AXMenuItem", "AXMenuBarItem") or not title:
        return None
    parents = [a.split(":", 1)[1] for a in el.get("ancestors") or [] if a.startswith(("AXMenuBarItem:", "AXMenuItem:")) and ":" in a]
    return " › ".join(list(reversed(parents)) + [title])


def actions(rows: list[dict], typing_gap: float = 1.5) -> list[dict]:
    """Raw input → named actions. A click is mouse down..up (a drag when the pointer moved); consecutive plain
    characters typed within `typing_gap` s are one 'typing' action (single letters may also be tool shortcuts:
    both readings are kept)."""
    out: list[dict] = []
    down = None
    typing = None

    def emit(kind, label, start, end=None, **extra):
        a = {"actionId": new_id(), "kind": kind, "label": label, "t": start["t"], "tEnd": (end or start)["t"],
             "seg": start.get("seg"), "tSeg": start.get("tSeg"), "tSegEnd": (end or start).get("tSeg"), **extra}
        out.append(a)
        return a

    for r in rows:
        typ = r.get("type")
        if typ != "key" and typing is not None:
            typing = None
        if typ in ("mouse_down", "right_down", "other_down"):
            down = {**r, "moved": False}
        elif typ == "drag" and down is not None:
            down["moved"] = True
        elif typ == "mouse_up" and down is not None:
            el = down.get("element") or {}
            menu = _menu_path(el)
            ctx = down.get("context") or {}
            where = ctx.get("panel")
            near = ctx.get("near")
            if menu:
                # opening a menu (or submenu) and then choosing an item under it is one action: the item
                # (live: "Edit › Label" was clicked to open its submenu before "Edit › Label › Forest")
                while out and out[-1]["kind"] == "menu" and menu.startswith(out[-1]["label"] + " › "):
                    out.pop()
                emit("menu", menu, down, r)
            else:
                verb = "drag" if down["moved"] else ("double-click" if down.get("clicks") == 2 else
                                                     "triple-click" if (down.get("clicks") or 0) >= 3 else "click")
                if down.get("type") == "right_down":
                    verb = "right-click"
                label = verb + (f" in {where}" if where else "") + (f" on “{near}”" if near else "")
                if ctx.get("tracker"):
                    # an icon button of an Object Mask's Tracker row (the Bridge tells which one)
                    label = f"{verb} Object Mask Tracker “{ctx['tracker']}”"
                emit("drag" if down["moved"] else "click", label, down, r,
                     x=down.get("x"), y=down.get("y"), xEnd=r.get("x"), yEnd=r.get("y"), mods=down.get("mods") or [],
                     panel=where, near=near, element=el.get("title") or el.get("desc"),
                     **({"monitorNorm": down["monitorNorm"]} if down.get("monitorNorm") else {}),
                     **({"tracker": ctx["tracker"]} if ctx.get("tracker") else {}))
            down = None
        elif typ == "key":
            k = _key(r)
            if not k:
                continue
            if _printable(r):
                if typing is not None and (parse_iso(r["t"]) - parse_iso(typing["tEnd"])).total_seconds() <= typing_gap:
                    typing["text"] += r["key"]
                    typing["tEnd"] = r["t"]
                    typing["tSegEnd"] = r.get("tSeg")
                    typing["label"] = f"typed “{typing['text']}”"
                    typing.pop("shortcut", None)
                    continue
                kl = k.lower()
                typing = emit("key", SHORTCUTS.get(kl) or TOOLS.get(kl) or f"key {k}", r, text=r["key"], keys=k,
                              shortcut=kl)
                if kl in NAVIGATION:
                    typing["kind"] = "navigation"
                    typing = None
                elif kl in TOOLS:
                    typing["kind"] = "tool"
                continue
            if k in NAVIGATION:
                emit("navigation", k, r, keys=k)
            else:
                emit("shortcut", SHORTCUTS.get(k, k), r, keys=k)
        elif typ == "scroll":
            continue
    for a in out:
        if a.get("text") is not None and len(a["text"]) > 1:
            a["kind"] = "typing"
            a["label"] = f"typed “{a['text']}”"
    return out


def align(history: list[dict], acts: list[dict], snapshots: list[dict], events: list[dict] | None = None,
          cause_window_sec: float = 8.0, event_lag_sec: float = 0.5) -> dict:
    """Attach to each snapshot change the actions that made it.

    The change is known only to have happened between the previous snapshot and its own. Actions in that window are
    its candidates; the likely cause is the last editing action (not navigation) before the first Premiere event in
    the window (Premiere reports an edit as it happens), else before the snapshot, within `cause_window_sec`.
    Premiere can report a shortcut's edit a few ms before the Bridge logs the key (live: Undo 20 ms after its
    event), so actions up to `event_lag_sec` after the event still count.
    Returns {"steps": [...], "unexplained": [...]} and adds a `how` block to each changed history entry."""
    events = events or []
    snaps = sorted(snapshots, key=lambda s: parse_iso(s["timestamp"]))
    times = [parse_iso(s["timestamp"]) for s in snaps]
    edit_acts = [a for a in acts if a["kind"] != "navigation"]
    # selection records are not edits: they must not anchor a change's cause (a click that selects comes first)
    ev_times = sorted(parse_iso(e["timestamp"]) for e in events if e.get("timestamp") and not recipes.is_selection_event(e))
    by_snap: dict[str, list[dict]] = {}
    for h in history:
        if h.get("observationSource") == "snapshot_diff" and h.get("snapshotId"):
            by_snap.setdefault(h["snapshotId"], []).append(h)
    steps, used = [], set()
    for prev_t, cur, cur_t in zip(times, snaps[1:], times[1:]):
        changes = by_snap.get(cur["snapshotId"], [])
        window = [a for a in edit_acts if prev_t < parse_iso(a["t"]) <= cur_t]
        if not changes:
            continue
        first_ev = next((t for t in ev_times if prev_t < t <= cur_t), None)
        anchor = min(first_ev + timedelta(seconds=event_lag_sec), cur_t) if first_ev else cur_t
        before = [a for a in window if parse_iso(a["t"]) <= anchor and (anchor - parse_iso(a["tEnd"])).total_seconds() <= cause_window_sec]
        likely = before[-3:] if before else []
        conf = "high" if first_ev and likely else "medium" if likely else "low"
        segs = [a for a in window if a.get("seg") is not None]
        video = ({"segment": segs[0]["seg"], "from": max(0.0, (segs[0].get("tSeg") or 0) - 1.0),
                  "to": (segs[-1].get("tSegEnd") or segs[-1].get("tSeg") or 0) + 1.0} if segs else None)
        how = {"actions": [a["actionId"] for a in window], "likely": [a["actionId"] for a in likely],
               "summary": " → ".join(a["label"] for a in likely) or None, "confidence": conf, "video": video}
        for h in changes:
            h["how"] = how
        used.update(a["actionId"] for a in window)
        steps.append({"snapshotId": cur["snapshotId"], "from": snaps[snaps.index(cur) - 1]["timestamp"],
                      "to": cur["timestamp"], "changes": [h["eventId"] for h in changes], **how})
    # Editing actions with no change the API could see: candidates for UI-only work (Object Mask brush, masks,
    # tools whose results Premiere does not report), or actions that changed nothing.
    unexplained = [a for a in edit_acts if a["actionId"] not in used and a["kind"] in ("menu", "shortcut", "tool", "typing", "click", "drag")]
    return {"steps": steps, "unexplained": unexplained}


def analyze(capture_dir: Path, history: list[dict], snapshots: list[dict], events: list[dict] | None = None,
            reference_sequence_id: str | None = None) -> dict | None:
    """Everything the session analysis keeps from a capture: the actions timeline, the per-change links, and the
    recordings' files. None when the session has no capture."""
    rows = load(capture_dir)
    if not rows:
        return None
    acts = actions(rows)
    al = align(history, acts, snapshots, events)
    videos = sorted(p.name for p in Path(capture_dir).glob("screen-*.mov"))
    counts: dict[str, int] = {}
    for a in acts:
        counts[a["kind"]] = counts.get(a["kind"], 0) + 1
    out = {"actions": acts, "steps": al["steps"], "unexplained": al["unexplained"], "videos": videos}
    rs = recipes.build(out, history, snapshots, events, reference_sequence_id)
    out["recipes"] = rs
    live = [r for r in rs if not r["abandoned"]]
    out["summary"] = {"inputs": len(rows), "actions": len(acts), "byKind": counts, "linkedSteps": len(al["steps"]),
                      "unexplained": len(al["unexplained"]), "recipes": len(live),
                      "recipesByKind": {k: sum(1 for r in live if r["kind"] == k) for k in ("api", "builtin", "replay")},
                      "abandoned": sum(1 for r in rs if r["abandoned"] and r["kind"] != "undo")}
    return out
