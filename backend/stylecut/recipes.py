"""Recipes from a Learning Session recording (docs/PLAN.md phase 19, step 3).

The capture analysis (capture.py) says which actions made each change. This module turns that into recipes that the
generator can repeat on the other songs:

  * "api":      the change is visible to Premiere's API (effects, params, trims, enable…). The generator already
                rebuilds it from the snapshot with the user's exact values; the recipe only records how it was made.
  * "builtin":  a UI-only step StyleCut has a built-in, verified Bridge action for (Object Mask, Speed/Duration,
                Type-tool words).
  * "replay":   any other UI-only work. Its actions become *semantic* steps (a menu path, a shortcut, typed text,
                a click on a label read on screen, a click in the Program Monitor's picture as a fraction of it),
                never raw screen positions, so they survive a moved panel. Each recipe says how it is checked.

Abandoned work is left out: an Undo cancels the step before it (both are kept, marked "abandoned", so the review
can show them). Nothing here is generated: every step is one the user performed.
"""
from __future__ import annotations

import re

from .util import new_id, parse_iso

API_CHANGES = {
    "diff.clip_added", "diff.clip_removed", "diff.clip_moved", "diff.clip_track_changed", "diff.clip_trimmed_head",
    "diff.clip_trimmed_tail", "diff.clip_enabled_changed", "diff.effect_added", "diff.effect_removed",
    "diff.effects_reordered", "diff.param_changed", "diff.keyframes_changed", "diff.marker_added",
    "diff.marker_removed",
}
BUILTIN_CHANGES = {"diff.object_mask_presence_changed": "object_mask", "diff.clip_speed_changed": "set_speed"}
# Keys and menu commands a replay must never send: they close, quit, export, or switch the Bridge's UI assist off.
UNSAFE_KEYS = {"escape", "cmd+q", "cmd+w", "cmd+m", "cmd+opt+escape", "cmd+shift+w", "cmd+s", "cmd+shift+s"}
UNSAFE_MENU = re.compile(r"^(File|Premiere|Adobe Premiere[^›]*) › (Close|Quit|Export|Save|Revert|Exit)|^Window › Workspaces", re.I)
GROUP_GAP_SEC = 10.0
SELECTION_KEEP_SEC = 120.0


def _sec(a: dict) -> float:
    return parse_iso(a["t"]).timestamp()


def replay_step(a: dict) -> dict:
    """One recorded action → one replayable step, or a step marked `replayable: False` with the reason."""
    k = a["kind"]
    if k == "menu":
        path = a["label"].split(" › ")
        if UNSAFE_MENU.search(a["label"]):
            return {"do": "menu", "path": path, "replayable": False, "why": "closes, saves or exports"}
        return {"do": "menu", "path": path}
    if k in ("shortcut", "tool"):
        keys = a.get("keys") or a.get("shortcut")
        if (keys or "").lower() in UNSAFE_KEYS:
            return {"do": "key", "keys": keys, "replayable": False, "why": "unsafe key"}
        return {"do": "key", "keys": keys}
    if k == "typing":
        return {"do": "type", "text": a.get("text") or ""}
    if k in ("click", "drag"):
        clicks = 3 if a["label"].startswith("triple") else 2 if a["label"].startswith("double") else 1
        step = {"do": k, "panel": a.get("panel"), "clicks": clicks, "mods": a.get("mods") or [],
                "at": [a.get("x"), a.get("y")]}
        if a.get("monitorNorm"):
            step["monitorNorm"] = a["monitorNorm"]          # a point in the Program Monitor's picture (0…1)
        elif a.get("near"):
            step["text"] = a["near"]                          # found again on screen by its label
        else:
            step["replayable"] = False
            step["why"] = "a click on no label and not in the picture: its target cannot be found again"
        if k == "drag":
            step["to"] = [a.get("xEnd"), a.get("yEnd")]
            step["replayable"] = False
            step["why"] = "drags (sliders, timeline moves) are rebuilt from the values they set, not replayed"
        return step
    return {"do": k, "replayable": False, "why": f"{k} is not replayed"}


TRACKING_DIRECTIONS = ("backward", "both", "forward")


def tracking_for(acts: list[dict]) -> str | None:
    """The direction the user tracked an Object Mask in (the last Tracker ◀ / ◀▶ / ▶ click), else None."""
    dirs = [a["tracker"] for a in acts if a.get("tracker") in TRACKING_DIRECTIONS]
    return dirs[-1] if dirs else None


def _builtin_for(acts: list[dict]) -> str | None:
    if tracking_for(acts):
        return "object_mask"
    labels = " | ".join(a["label"] for a in acts)
    if re.search(r"Speed/Duration", labels):
        return "set_speed"
    if any(a["kind"] == "tool" and a.get("shortcut") == "t" for a in acts) and any(a["kind"] == "typing" for a in acts):
        return "set_text"
    if re.search(r"Object Mask|Mask tracking|Track (forward|selected)", labels, re.I):
        return "object_mask"
    return None


def is_selection_event(e: dict) -> bool:
    """The panel's selection records (Premiere's SELECTION_CHANGED, or the panel's own 1 s selection check)."""
    t = e.get("eventType") or ""
    return "SELECTION_CHANGED" in t or t == "panel.selection_changed"


def _selection_at(t: float, events: list[dict]) -> list[dict]:
    """The clips selected at time t (from the panel's SELECTION_CHANGED events, which carry the selection)."""
    sel = []
    for e in events:
        if not is_selection_event(e) or not e.get("timestamp"):
            continue
        if parse_iso(e["timestamp"]).timestamp() > t:
            break
        sel = (e.get("afterState") or {}).get("selection") or []
    return sel


def _ref_for(loc: dict, snapshots: list[dict], seq_id: str | None, t: float) -> dict | None:
    """A selection locator (kind, track, startTicks) → the clip's ref in the last snapshot before time t (else the
    first after it: the clip was selected before anything changed)."""
    key = "videoTracks" if loc.get("trackKind", "video") == "video" else "audioTracks"
    before = [s for s in snapshots if parse_iso(s["timestamp"]).timestamp() <= t]
    after = [s for s in snapshots if parse_iso(s["timestamp"]).timestamp() > t]
    for s in list(reversed(before)) + after:
        for seq in s.get("sequences") or []:
            if seq_id and seq.get("sequenceId") != seq_id:
                continue
            for tr in seq.get(key) or []:
                for c in tr.get("items") or []:
                    if c.get("trackIndex") == loc.get("trackIndex") and str(c.get("startTicks")) == str(loc.get("startTicks")) and c.get("ref"):
                        return {"clipRef": c["ref"], "sequenceId": seq.get("sequenceId"),
                                "trackKind": c.get("trackKind"), "trackIndex": c.get("trackIndex")}
    return None


def _is_selection_click(a: dict) -> bool:
    """A plain click in the Timeline on a clip's name: it selects the clip (not an edit by itself)."""
    return a["kind"] == "click" and a.get("panel") == "Timeline" and bool(a.get("near")) and not a.get("mods") \
        and a["label"].startswith("click")


def _is_focus_click(a: dict) -> bool:
    """A click on a panel's own tab ("Program: Nest Live Test"): it only brings the panel forward."""
    near = (a.get("near") or "").lower()
    return a["kind"] == "click" and bool(a.get("panel")) and near.startswith(a["panel"].lower())


def _clip_named(name: str, t: float, snapshots: list[dict], seq_id: str | None) -> dict | None:
    """The one clip whose name reads like `name` (text recognition of the Timeline), in the snapshot at time t."""
    want = re.sub(r"[^a-z0-9]", "", name.lower())
    if len(want) < 2:
        return None
    before = [s for s in snapshots if parse_iso(s["timestamp"]).timestamp() <= t] or snapshots[:1]
    for s in reversed(before):
        hits = []
        for seq in s.get("sequences") or []:
            if seq_id and seq.get("sequenceId") != seq_id:
                continue
            for key in ("videoTracks", "audioTracks"):
                for tr in seq.get(key) or []:
                    for c in tr.get("items") or []:
                        n = re.sub(r"[^a-z0-9]", "", str(c.get("name") or "").lower())
                        if c.get("ref") and (n == want or (len(want) >= 4 and n.startswith(want))):
                            hits.append({"clipRef": c["ref"], "sequenceId": seq.get("sequenceId"),
                                         "trackKind": c.get("trackKind"), "trackIndex": c.get("trackIndex"),
                                         "name": c.get("name")})
        if hits:
            # a word used once is certain; the same name on several clips is ambiguous: none is guessed
            return hits[0] if len(hits) == 1 else None
    return None


def build(capture: dict, history: list[dict], snapshots: list[dict], events: list[dict] | None = None,
          reference_sequence_id: str | None = None) -> list[dict]:
    """Recipes, in the order the user made them."""
    events = sorted([e for e in events or [] if e.get("timestamp")], key=lambda e: parse_iso(e["timestamp"]))
    snaps = sorted(snapshots, key=lambda s: parse_iso(s["timestamp"]))
    by_id = {a["actionId"]: a for a in capture.get("actions") or []}
    changes = {h["eventId"]: h for h in history if h.get("eventId")}
    units: list[dict] = []
    for st in capture.get("steps") or []:
        acts = [by_id[i] for i in st.get("likely") or [] if i in by_id]
        chs = [changes[c] for c in st.get("changes") or [] if c in changes]
        units.append({"t": _sec(acts[0]) if acts else parse_iso(st["to"]).timestamp(), "acts": acts, "changes": chs,
                      "video": st.get("video"), "confidence": st.get("confidence")})
    # UI-only work: unexplained actions, grouped while they follow each other closely
    group: list[dict] = []
    for a in sorted(capture.get("unexplained") or [], key=_sec):
        if group and _sec(a) - _sec(group[-1]) > GROUP_GAP_SEC:
            units.append({"t": _sec(group[0]), "acts": group, "changes": [], "video": None, "confidence": "medium"})
            group = []
        group.append(a)
    if group:
        units.append({"t": _sec(group[0]), "acts": group, "changes": [], "video": None, "confidence": "medium"})
    units.sort(key=lambda u: u["t"])

    recipes: list[dict] = []
    done: list[dict] = []     # undo stack of recipes that are still in effect
    selected: tuple[float, dict] | None = None   # the clip last selected by a Timeline click, and when
    for u in units:
        # Clicks that only select a clip or focus a panel are not steps: the clip they select is the target of what
        # follows (Premiere 27.0 sends no selection events, live 2026-12-02), and a replay selects it itself.
        for a in u["acts"]:
            if _is_selection_click(a):
                hit = _clip_named(a["near"], _sec(a), snaps, reference_sequence_id)
                selected = (_sec(a), hit) if hit else None
        acts = [a for a in u["acts"] if not _is_selection_click(a) and not _is_focus_click(a)]
        if not acts and not u["changes"]:
            continue
        if acts and all(a["kind"] == "shortcut" and a["label"] == "Undo" for a in acts):
            undone = done.pop() if done else None
            r = {"recipeId": new_id(), "kind": "undo", "label": "Undo", "abandoned": True,
                 "undoes": undone["recipeId"] if undone else None, "actions": [a["actionId"] for a in acts], "steps": []}
            if undone:
                undone["abandoned"] = True
                undone["undoneBy"] = r["recipeId"]
            recipes.append(r)
            continue
        types = sorted({c["eventType"] for c in u["changes"]})
        # A Tracker click is the Object Mask's tracking whatever Premiere reported for it (keyframes, nothing readable).
        builtin = ("object_mask" if tracking_for(acts) else None) or next(
            (BUILTIN_CHANGES[t] for t in types if t in BUILTIN_CHANGES), None) or (None if u["changes"] else _builtin_for(acts))
        kind = "builtin" if builtin else "api" if u["changes"] and all(t in API_CHANGES for t in types) else "replay"
        steps = [replay_step(a) for a in acts if a["kind"] != "navigation"]
        targets = []
        for c in u["changes"]:
            if c.get("clipId") and c["clipId"] not in {t["clipRef"] for t in targets}:
                kind_idx = (c.get("trackId") or ":").split(":")
                targets.append({"clipRef": c["clipId"], "sequenceId": c.get("sequenceId"), "trackKind": kind_idx[0] or None,
                                "trackIndex": int(kind_idx[1]) if kind_idx[1].isdigit() else None})
        if not targets and acts:
            for loc in _selection_at(_sec(acts[0]), events):
                ref = _ref_for(loc, snaps, reference_sequence_id, _sec(acts[0]))
                if ref:
                    targets.append(ref)
        if not targets and acts and selected and _sec(acts[0]) - selected[0] <= SELECTION_KEEP_SEC:
            targets.append({k: v for k, v in selected[1].items() if k != "name"})
        blocked = [s for s in steps if s.get("replayable") is False]
        r = {
            "recipeId": new_id(), "kind": kind, "builtin": builtin,
            "label": " → ".join(a["label"] for a in acts) or ", ".join(types),
            "actions": [a["actionId"] for a in acts], "changes": [c["eventId"] for c in u["changes"]],
            "steps": steps, "targets": targets, "video": u["video"], "confidence": u["confidence"],
            "abandoned": False,
            **({"tracking": tracking_for(acts)} if builtin == "object_mask" and tracking_for(acts) else {}),
            # how a replay is checked: the same kinds of change on the target clip, else a look at the screen
            # (UI-only work) that the user confirms on the phone
            "expect": {"changes": types} if types else {"screen": True, "review": "confirm on the phone"},
            "replayable": kind == "replay" and bool(steps) and not blocked and bool(targets),
            "notReplayable": ([s["why"] for s in blocked] + ([] if targets else ["the clip it was done to is not known"]))
                             if kind == "replay" else [],
        }
        recipes.append(r)
        done.append(r)
    return recipes
