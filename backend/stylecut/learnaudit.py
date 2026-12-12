"""What StyleCut learned from the master, and what it is missing: checked by the tool itself after every Learn.

The creator asked (2026-12-12): "what you are doing now, figuring out what still needs to be learned and what is
missing, is what the AI for the tool needs to be doing, since I can't see what has been learned and not".

Two layers:
  * checks: fixed rules over the blueprint, the session, the lyrics and the takes. Each item says what was learned,
    what is only partly there and what is missing, in plain words, and what happens next ("auto": StyleCut handles
    it; "phone": a question goes to the phone; "you": the creator has to do something; "none": nothing can).
  * ai: Claude reads the items plus every warning, writes a short plain summary and points out gaps the checks
    missed. It may only cite item/warning ids; anything it says without a citation is dropped.
Nothing here changes the edit: it only reports.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path


def _ago(sec: float) -> str:
    m = int(sec // 60)
    return f"{m} min ago" if m < 120 else f"{m // 60} h ago"


def _item(iid, area, status, say, fix="none", detail=None):
    return {"id": iid, "area": area, "status": status, "say": say, "fix": fix, "detail": detail}


def checks(blue: dict, production, *, lyrics_doc: dict | None, techniques: list[dict] | None,
           session_snapshots: list[dict] | None, reused_items: list[dict] | None,
           project_saved_ago_sec: float | None = None) -> list[dict]:
    slots = blue.get("slots") or []
    warn = " ".join(blue.get("warnings") or [])
    by_role = defaultdict(list)
    for s in slots:
        by_role[s["role"]].append(s)
    out = []

    # the song and the lip-sync
    if "song audio clip not found" in warn:
        out.append(_item("song", "music", "missing",
                         "I couldn't find the song in the master, so I assumed it starts at 0; cuts may be off the beat.",
                         "you", "Put the song on an audio track of the master (or inside its nest) and Learn again."))
    else:
        out.append(_item("song", "music", "learned",
                         f"Found the song in the master (starts {blue.get('songInSec') or 0:.1f}s into the track).", "auto"))
    perf = by_role["performance"]
    if perf:
        locked = [s for s in perf if s.get("sourceTiming") == "song_locked"]
        if len(locked) == len(perf):
            out.append(_item("sync", "footage", "learned",
                             f"All {len(perf)} dance clips are lip-synced to the song.", "auto"))
        else:
            out.append(_item("sync", "footage", "partial",
                             f"{len(perf) - len(locked)} of {len(perf)} dance clips have no lip-sync; they'd land at "
                             "the same time as the master instead of on the new song.", "you",
                             "Re-record or re-sync those takes on the phone."))

    # words
    texts = by_role["text"]
    if texts:
        unread = [s for s in texts if (s.get("text") or {}).get("readable") is False]
        lyric = [s for s in texts if str((s.get("text") or {}).get("kind", "")).startswith("lyric")]
        if not lyrics_doc:
            out.append(_item("lyrics", "words", "missing",
                             f"You have {len(texts)} text layers but I have no lyrics for this song, so I can't tell "
                             "which words follow the singing.", "auto", "Learn transcribes the song on this Mac."))
        else:
            unsure = [i for i, l in enumerate(lyrics_doc.get("lines") or []) if l.get("confidence") == "low"]
            src = "you gave me" if lyrics_doc.get("source") != "transcript" else "I heard"
            out.append(_item("lyrics", "words", "partial" if unsure else "learned",
                             f"Lyrics: {len(lyrics_doc.get('lines') or [])} lines {src}"
                             + (f"; {len(unsure)} I'm not sure of." if unsure else "."),
                             "phone" if unsure else "auto",
                             "The unsure lines go to the phone so you can fix the words." if unsure else None))
        if unread:
            out.append(_item("text-read", "words", "partial",
                             f"{len(unread)} text layers are Premiere Composer/Graphic text: Premiere won't tell me "
                             "their words, so I read them off the screen when making the other songs.", "auto"))
        if lyric:
            out.append(_item("text-lyric", "words", "learned",
                             f"{len(lyric)} text layers follow the lyrics.", "auto"))

    # structure
    nests = blue.get("nests") or []
    if nests:
        names = sorted({n.get("name") or "nest" for n in nests})
        out.append(_item("nests", "structure", "learned",
                         f"Read inside your nest{'s' if len(names) > 1 else ''} ({', '.join(names)}) and how you "
                         "treat the whole thing on top.", "auto"))
        nest_ids = {n["sequenceId"] for n in nests}
        if session_snapshots is not None:
            seen = {s["sequenceId"] for snap in session_snapshots for s in snap.get("sequences", [])}
            if not (nest_ids & seen):
                out.append(_item("history-nest", "history", "partial",
                                 "Your recording didn't look inside the nest, so I see your finished edit there but "
                                 "not what you tried and undid along the way.", "none",
                                 "Fixed for the next recording."))
    if reused_items:
        out.append(_item("reused", "structure", "learned",
                         "Same in every song: " + ", ".join(sorted({r.get("name") or "clip" for r in reused_items}))
                         + ".", "auto"))
    unmapped = by_role["unmapped"]
    if unmapped:
        out.append(_item("unmapped", "footage", "partial",
                         f"{len(unmapped)} clip(s) aren't a take or a shared file I know ("
                         + ", ".join(sorted({s.get('name') or '?' for s in unmapped})[:4])
                         + "); I copy them as they are.", "phone",
                         "If one should change per song, say so on the phone."))

    # what Premiere won't show
    masks = [s for s in slots if s.get("objectMask")] or \
        [u for u in blue.get("unsupported") or [] if u.get("property") == "object_mask"]
    if masks:
        out.append(_item("masks", "effects", "partial",
                         f"{len(masks)} clip(s) use an Object Mask: I redo it step by step in Premiere on each song, "
                         "and ask if I can't.", "phone"))
    if "Transitions and Object Masks were read from the saved project file" in warn:
        if project_saved_ago_sec is not None and project_saved_ago_sec <= 300:
            out.append(_item("saved", "effects", "learned",
                             "Read transitions and masks from your project, saved just before this Learn.", "auto"))
        else:
            ago = "" if project_saved_ago_sec is None else f" (last saved {_ago(project_saved_ago_sec)})"
            out.append(_item("saved", "effects", "partial",
                             f"Transitions and masks come from the saved project{ago}: anything since then is missing.",
                             "you", "Press Cmd+S, then Learn again."))
    unsup = Counter(u["property"] for u in blue.get("unsupported") or [] if u.get("property") not in ("Text.Source Text", "object_mask"))
    if unsup:
        top = ", ".join(f"{p} ({n})" for p, n in unsup.most_common(4))
        out.append(_item("unreadable", "effects", "missing",
                         f"Premiere won't let me read some settings: {top}. Those stay as in the master.", "none"))

    # techniques
    if techniques is not None:
        def short(t):
            n = str(t.get("label") or t.get("name") or t.get("matchName") or "?").split(":")[0].strip()
            return n if len(n) <= 40 else n[:38] + "…"
        kinds = Counter(short(t) for t in techniques)
        ask = [t for t in techniques if str(t.get("decision") or t.get("status") or "").startswith("ask")]
        if kinds:
            out.append(_item("techniques", "style", "learned",
                             f"{len(techniques)} techniques: " + ", ".join(f"{k} ×{n}" if n > 1 else k
                                                                      for k, n in kinds.most_common(5))
                             + ("…" if len(kinds) > 5 else "") + ".", "auto"))
        if ask:
            out.append(_item("ask", "style", "partial",
                             f"{len(ask)} of them I'm not sure where they go in a new song; I'll ask on the phone.",
                             "phone"))

    # the other songs
    angles = {s.get("angleId") for s in perf if s.get("angleId")}
    ref = blue.get("referenceSongId")
    for song in production.songs:
        if song["songId"] == ref:
            continue
        have = {t.get("angleId") for t in production.takes
                if t.get("songId") == song["songId"] and t.get("status") != "rejected"}
        miss = angles - have
        if miss:
            names = [production.angle(a)["name"] for a in miss]
            out.append(_item(f"takes-{song['songId'][:8]}", "footage", "missing",
                             f"{song['name']}: no take for {', '.join(names)}; those parts can't be made.", "you",
                             "Record them on the phone."))
    return out


SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "extraGaps": {"type": "array", "items": {
            "type": "object",
            "properties": {"say": {"type": "string"}, "basedOn": {"type": "array", "items": {"type": "string"}}},
            "required": ["say", "basedOn"], "additionalProperties": False}},
    },
    "required": ["summary", "extraGaps"], "additionalProperties": False,
}

SYSTEM = (
    "You are the self-check of a music-video editor's tool. The tool just learned the editor's master edit so it can "
    "rebuild it on other songs. Numbered items say what it learned and what is partly there or missing; numbered "
    "warnings come from the analysis. Write for the editor, who cannot see inside the tool: (1) summary: at most "
    "three short plain sentences on what was learned and the most important thing missing, no jargon; (2) extraGaps: "
    "only real gaps that the warnings show and the items do not already cover, each one plain sentence citing the "
    "warning ids it rests on. Never invent anything, never suggest changing the editor's style. JSON only."
)


def ai_pass(items: list[dict], warnings: list[str], provider) -> dict:
    from .reasoning import _ask, strict_schema
    facts = [f"{i['id']} [{i['status']}]: {i['say']}" for i in items]
    warns = {f"w{k}": w for k, w in enumerate(warnings)}
    user = "Items:\n" + "\n".join(facts) + "\n\nWarnings:\n" + "\n".join(f"{k}: {w}" for k, w in warns.items())
    raw, why = _ask(provider, SYSTEM, user, strict_schema(SCHEMA))
    if not raw:
        return {"aiUsed": False, "status": why, "summary": None, "extraGaps": []}
    ok_ids = set(warns) | {i["id"] for i in items}
    extra = [{"say": g["say"].strip(), "basedOn": [b for b in g.get("basedOn") or [] if b in ok_ids]}
             for g in raw.get("extraGaps") or [] if str(g.get("say", "")).strip()]
    extra = [g for g in extra if g["basedOn"]][:5]
    return {"aiUsed": True, "status": why, "summary": str(raw.get("summary") or "").strip() or None, "extraGaps": extra}


def audit(blue: dict, production, *, lyrics_doc=None, techniques=None, session_snapshots=None, reused_items=None,
          provider=None, project_saved_ago_sec=None) -> dict:
    items = checks(blue, production, lyrics_doc=lyrics_doc, techniques=techniques,
                   session_snapshots=session_snapshots, reused_items=reused_items,
                   project_saved_ago_sec=project_saved_ago_sec)
    ai = ai_pass(items, blue.get("warnings") or [], provider) if provider is not None else \
        {"aiUsed": False, "status": "no model", "summary": None, "extraGaps": []}
    counts = Counter(i["status"] for i in items)
    return {"createdAt": datetime.now(timezone.utc).isoformat(), "blueprintId": blue.get("blueprintId"),
            "blueprintVersion": blue.get("version"), "items": items, "ai": ai,
            "counts": {"learned": counts["learned"], "partial": counts["partial"],
                       "missing": counts["missing"] + len(ai["extraGaps"])}}


def phone_items(root: Path, prod_dir: Path, result: dict) -> list[str]:
    """One phone card per open gap (status partial/missing with fix phone/you); old audit cards are closed."""
    from .util import atomic_write_json
    idir = Path(root) / ".backend" / "review" / "items"
    idir.mkdir(parents=True, exist_ok=True)
    for f in idir.glob("learn-gap-*.json"):
        try:
            d = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if d.get("state") == "open":
            d["state"] = "handled"
            atomic_write_json(f, d)
    made = []
    for i in result["items"]:
        if i["status"] == "learned" or i["fix"] not in ("phone", "you"):
            continue
        iid = f"learn-gap-{i['id']}"
        atomic_write_json(idir / f"{iid}.json", {
            "itemId": iid, "kind": "choose", "title": "Learning: " + i["say"], "detail": i.get("detail") or "",
            "options": ["OK", "I'll fix it"], "context": {"for": "learn_audit", "productionDir": str(prod_dir),
                                                          "gap": i["id"]},
            "state": "open", "createdAt": result["createdAt"]})
        made.append(iid)
    return made
