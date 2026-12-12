"""Guided "weird effects" test: can StyleCut learn unusual effects just by watching you edit, and repeat them on
another song? One step at a time, as cards on the iPhone and at the top of the StyleCut panel.

You make a new master for song 1 of the "Full Test" production while StyleCut records how you edit: cuts on your own
gestures, a zoom punch, unusual effects, a speed change, a text hit and something of your own. StyleCut learns it,
makes song 2, asks its questions on the phone, and you compare. Every step tells you exactly what to do in Premiere;
type in the note what you did, so the results can put your intent next to what StyleCut saw and what it made.

  .venv/bin/python tools/effects_walkthrough.py            # run (resumes where it stopped)
  .venv/bin/python tools/effects_walkthrough.py --reset    # start over
  .venv/bin/python tools/effects_walkthrough.py --check    # dry run of the Mac checks, nothing sent to the phone
  .venv/bin/python tools/effects_walkthrough.py --report   # write docs/EFFECTS_TEST_RESULTS.md from what is there now

Stops with exit code 3 on "Not right" (so Claude is woken up to fix it); started again it asks that step again.
Effect steps never stop the run when the Mac can't see the effect yet: they say so, and the report checks again.

Uses only the "Full Test" production and the Premiere project "Full Test"; real projects and the short2 reference
sequences are never touched.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from e2e_walkthrough import REVIEW, ROOT, now, production  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
STATE = ROOT / ".backend" / "walkthrough" / "effects_state.json"
RESULTS = REPO / "docs" / "EFFECTS_TEST_RESULTS.md"
PROD = "Full Test"
SONG1, SONG2 = "movinoug", "dance"
FAILED = 3
INTRINSIC = {"AE.ADBE Motion", "AE.ADBE Opacity", "AE.ADBE Time Remapping", "ADBE Motion", "ADBE Opacity",
             "AE.ADBE Graphic Group", "AE.ADBE Text"}


# ------------------------------------------------------------------ what the Mac can see

def _meta(name):
    d, doc = production(name)
    return (d, doc, d / "Metadata") if d else (None, None, None)


def _read(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def reference(name=PROD) -> dict:
    _, _, m = _meta(name)
    return (_read(m / "Reference.json") or {}) if m else {}


def session_dir(name=PROD) -> Path | None:
    _, _, m = _meta(name)
    sid = reference(name).get("sessionId")
    return m / "LearningSessions" / sid if m and sid else None


def snapshots(name=PROD) -> tuple[dict | None, dict | None]:
    s = session_dir(name)
    if not s or not (s / "snapshots").exists():
        return None, None
    snaps = sorted((s / "snapshots").glob("*.json"))
    return (_read(snaps[0]), _read(snaps[-1])) if snaps else (None, None)


def _seq(snap, ref):
    if not snap:
        return None
    return next((q for q in snap.get("sequences") or [] if q.get("sequenceId") == ref.get("sequenceId")), None)


def _clips(seq):
    from stylecut.snapshot import _clips as clips
    return clips(seq) if seq else []


def seen(name=PROD) -> dict:
    """What the master looks like now compared with when recording started."""
    ref = reference(name)
    first, last = snapshots(name)
    a, b = _clips(_seq(first, ref)), _clips(_seq(last, ref))
    out = {"clips": (len(a), len(b)), "effects": set(), "keyframed": set(), "speed": [], "text": 0, "blend": 0,
           "snapshotAt": (last or {}).get("timestamp")}
    before = {(c["trackKind"], c["trackIndex"], c["startTicks"]) for c in a}
    for c in b:
        if c.get("trackKind") != "video":
            continue
        for comp in c.get("components") or []:
            mn = comp.get("matchName", "")
            if mn not in INTRINSIC:
                out["effects"].add(comp.get("displayName") or mn)
            for p in comp.get("params") or []:
                if len(p.get("keyframes") or []) >= 2:
                    out["keyframed"].add(f"{comp.get('displayName') or mn} › {p.get('displayName') or p.get('index')}")
        if c.get("speed") not in (None, 1, 1.0):
            out["speed"].append(round(float(c["speed"]) * 100))
        if any(x.get("matchName") == "AE.ADBE Text" for x in c.get("components") or []):
            out["text"] += 1
    out["newClips"] = sum(1 for c in b if (c["trackKind"], c["trackIndex"], c["startTicks"]) not in before)
    return out


def _say(s: dict) -> str:
    return (f"{s['clips'][1]} clips ({s['newClips']} new since recording began); effects: "
            f"{', '.join(sorted(s['effects'])) or 'none'}; keyframed: {', '.join(sorted(s['keyframed'])) or 'none'}; "
            f"speed: {', '.join(f'{x}%' for x in s['speed']) or 'none'}; text layers: {s['text']}")


# ------------------------------------------------------------------ checks (ok=False stops the run)

def check_new_master(name):
    r = reference(name)
    if r.get("sequenceId"):
        return {"ok": False, "detail": f"the panel still has “{r.get('sequenceName')}” as master — press “Teach a new master”"}
    return {"ok": True, "detail": "ready for a new master"}


def check_master_set(name):
    r = reference(name)
    if not r.get("sequenceId"):
        return {"ok": False, "detail": "no master set yet (Use open sequence as master)"}
    if not r.get("sessionId"):
        return {"ok": False, "detail": f"master “{r['sequenceName']}” is set, but recording hasn't started"}
    s = session_dir(name)
    st = (_read(s / "session.json") or {}).get("sessionStatus") if s else None
    return {"ok": True, "detail": f"master “{r['sequenceName']}”, recording ({st})"}


def soft(test, what):
    """An effect step: never stops the run; says whether the Mac sees it yet."""
    def chk(name):
        s = seen(name)
        hit = test(s)
        return {"ok": True, "seen": bool(hit), "detail": ("✓ seen: " if hit else f"⚠ not seen yet ({what}); the report checks again. ") + _say(s)}
    return chk


def check_learned(name):
    d, doc, m = _meta(name)
    r = reference(name)
    if not r.get("blueprintPath"):
        return {"ok": False, "detail": "not learned yet (Stop recording → Nothing is reused → Learn my style)"}
    lt = _read(m / "LearnedTechniques.json") or {}
    bp = _read(Path(r["blueprintPath"])) or {}
    if bp.get("referenceSequenceId") != r.get("sequenceId"):
        return {"ok": False, "detail": "what was learned isn't from the new master yet — press Learn my style"}
    ts = lt.get("techniques") or []
    return {"ok": True, "detail": f"learned from “{bp.get('referenceSequenceName')}”: {len(ts)} techniques — "
            + "; ".join(f"{t['name'][:40]} ({t['rule'].get('says')}, {t['status']})" for t in ts[:8])}


def _newest_plan(m, song_id):
    best = None
    for p in (m / "Plans").glob("*.json"):
        pl = _read(p)
        if pl and pl.get("targetSongId") == song_id and (best is None or p.stat().st_mtime > best[0]):
            best = (p.stat().st_mtime, pl, p)
    return best


def check_made(name):
    d, doc, m = _meta(name)
    song = next((s for s in doc.get("songs", []) if s["name"] == SONG2), None)
    r = reference(name)
    bp = _read(Path(r.get("blueprintPath") or "/nonexistent")) or {}
    got = _newest_plan(m, song["songId"]) if song else None
    if not got:
        return {"ok": False, "detail": f"no plan for {SONG2} yet"}
    _, pl, _ = got
    if pl.get("blueprintId") != bp.get("blueprintId"):
        return {"ok": False, "detail": f"{SONG2} was made from the old master — press Make again"}
    t = pl.get("techniques") or {}
    return {"ok": True, "detail": f"“{pl.get('sequenceName')}”: {len(pl['placements'])} clips, {len(t.get('added') or [])} "
            f"techniques added by your rules, {len(t.get('skipped') or [])} waiting/skipped"}


def check_answers(name):
    _, _, m = _meta(name)
    lt = _read(m / "LearnedTechniques.json") or {}
    asked = [t for t in lt.get("techniques") or [] if t.get("answeredAt")]
    still = [t["name"] for t in lt.get("techniques") or [] if t.get("status") == "ask" and not t["template"].get("layer")
             and t["rule"].get("conditions")]
    return {"ok": True, "detail": f"{len(asked)} technique question(s) answered" + (f"; still open: {', '.join(still)}" if still else "")}


# ------------------------------------------------------------------ the steps

NOTE = " In the note box, write what you did (e.g. “Mirror on the 2 close-ups”) — the results put it next to what StyleCut made."
STEPS = [
    dict(id="hello", title="FX 1 · The weird-effects test",
         detail="This test checks whether StyleCut can learn unusual effects just by watching you edit, then repeat "
                "them on another song. About 30–40 minutes. Each card tells you exactly what to do; it also shows at "
                "the top of the StyleCut panel in Premiere, so you can answer there. If you're stuck, write it in the "
                "note and tap “Not right”: Claude gets woken up to help. Tap “Looks right” to begin."),
    dict(id="open", title="FX 2 · Open the test project", check=check_new_master,
         detail="On the Mac, open Premiere Pro (not the Beta). File › Open Recent › “Full Test” (the test project — "
                "never one of your real projects). Open the StyleCut panel: Window › Extensions › StyleCut. It should "
                f"show the “{PROD}” production (if not: Switch production). If you don't see the button below, close the panel and "
                "open it again from the same menu (it was updated today). Under step 2 “Teach your style”, press "
                "“Teach a new master”. Your old master and the songs made from it stay as they are."),
    dict(id="master", title="FX 3 · Make the new master and start recording", check=check_master_set,
         detail=f"In Premiere's Project panel, find the sequence of your current {SONG1} master "
                "(“movinoug_Wide_T1…”). Right-click it › Duplicate. Right-click the copy › Rename › “Effects master”. "
                "Double-click it to open it in the timeline (it's already lined up with the song). In the StyleCut "
                f"panel, pick the song “{SONG1}” and press “Use open sequence as master”, then “Start recording my "
                "edit”. From now on StyleCut watches; work at your normal pace."),
    dict(id="moves", title="FX 4 · Cut on your own moves", check=soft(lambda s: s["newClips"] >= 2, "new cuts"),
         detail="Press Space to play the timeline and watch yourself: find a clap, a point or a sharp move. Stop "
                "there, then use ← and → (one frame each) to land exactly on it. Click the clip on the top video "
                "track to select it and press Cmd+K: that cuts it at the playhead. Do this on 2 or 3 moves. Then "
                "click one of the new pieces and press Delete so the other camera angle shows underneath. This "
                "tests whether the cut lands on the same move when you do it differently in song 2." + NOTE),
    dict(id="zoom", title="FX 5 · A zoom punch (keyframes)", check=soft(lambda s: s["keyframed"], "a keyframed setting"),
         detail="Click a clip that starts at one of your cuts. Open Window › Effect Controls. Put the playhead on the "
                "first frame of that clip (press ↑ or ↓ to jump between cuts). Next to Motion › Scale, click the "
                "stopwatch: a keyframe appears at 100. Press → 5 times, then click the Scale number and type 130, "
                "Enter. Play it: a quick punch-in. Do the same on the start of a second clip, so StyleCut sees you "
                "do it more than once (that's how it learns where it goes)." + NOTE),
    dict(id="weird", title="FX 6 · Weird effects", check=soft(lambda s: len(s["effects"]) >= 2, "two or more effects"),
         detail="Open Window › Effects. Type in its search box and drag effects onto clips in the timeline. Try at "
                "least three unusual ones, for example: “Mirror”, “Wave Warp”, “Posterize”, “Invert”, “Lens "
                "Distortion”, “Replicate”, “Echo”. Put ONE of them on 2 clips of the same camera angle (e.g. both "
                "close-ups) — StyleCut should learn “on the close-up”. Tweak any slider you like in Effect Controls; "
                "it learns your exact values." + NOTE),
    dict(id="speed", title="FX 7 · A speed change on b-roll", check=soft(lambda s: s["speed"], "a speed change"),
         detail="In the Project panel open the Shared › broll bin and drag the b-roll clip onto the empty track "
                "above your clips (V3), somewhere in the middle. Right-click it on the timeline › Speed/Duration… › "
                "type 200 in Speed › OK. (StyleCut only changes speed on b-roll, never on your singing, so lip sync "
                "stays right.)" + NOTE),
    dict(id="text", title="FX 8 · A text hit on a word", check=soft(lambda s: s["text"] >= 1, "a text layer"),
         detail="Find a word you sing on a beat. Put the playhead there, press T (Type tool), click in the Program "
                "monitor (the big picture) and type that word. Press V to go back to the arrow. Make the text clip "
                "short (drag its right edge so it lasts about half a second). In Effect Controls give it a punch: "
                "keyframe its Scale like in FX 5, or drop “Wave Warp” on it." + NOTE),
    dict(id="own", title="FX 9 · Something of your own", check=soft(lambda s: True, ""),
         detail="Now anything weird you'd normally do, or never tried. Ideas: drag a transition between two clips "
                "(Effects › Video Transitions › Cross Dissolve, or Dip to White); change a clip's blend mode "
                "(Effect Controls › Opacity › Blend Mode › Screen); draw a mask on an effect (Gaussian Blur, then "
                "the ellipse under its name); a Lumetri colour look (Window › Lumetri Color). Do it at least twice "
                "if you want StyleCut to repeat it in a pattern." + NOTE),
    dict(id="learn", title="FX 10 · Stop and let it learn", check=check_learned,
         detail="In the StyleCut panel press “Stop recording”. When it asks about clips that are the same in every "
                "song, press “Nothing is reused”. Then press “Learn my style” and wait until it finishes. Looks "
                "right = the panel said what it learned. The Mac lists every technique it found and where it thinks "
                "you use it."),
    dict(id="make", title="FX 11 · Make song 2", check=check_made,
         detail=f"In the panel, step 3 “Make the other songs”: keep “Adaptive”, press “Make 1 song” (or “Make again” "
                f"if {SONG2} was made before). Wait for it — a new sequence “{SONG2} - StyleCut…” appears; your master "
                "isn't changed. Don't judge it yet; questions come next."),
    dict(id="questions", title="FX 12 · Answer StyleCut's questions", check=check_answers,
         detail="After making, StyleCut sends questions to the phone (Questions tab, may take a minute): e.g. “Use "
                "Mirror on the Close setup in new songs?” — “Yes, there”, “Only where my master has it”, or “Don't "
                "reuse it”; or timing questions with two previews. Answer them all the way YOU want it. Then in the "
                "panel press “Make again” so song 2 uses your answers. Tap “Looks right” when done (or if no "
                "questions came)."),
    dict(id="compare", title="FX 13 · Compare",
         detail=f"Open the newest “{SONG2} - StyleCut” sequence and play it next to your Effects master. For each "
                "effect you made (FX 4–9), did it come back, in the right kind of place, with your settings? In the "
                "note list each one: ✓ right, ~ close, ✗ missing or wrong (and what's off). “Not right” if something "
                "important failed."),
    dict(id="done", title="FX 14 · Anything else?",
         detail="Last one: anything confusing in these steps, or anything you expected StyleCut to pick up that it "
                "didn't? Looks right = nothing to add. Thanks! The full comparison is in docs/EFFECTS_TEST_RESULTS.md."),
]


# ------------------------------------------------------------------ the comparison report

def report(name=PROD) -> str:
    d, doc, m = _meta(name)
    lines = ["# Weird-effects test results", "",
             "What you said you did (your notes), what StyleCut saw while recording, what it learned (and where it thinks "
             "you use each technique), and what it made in song 2. Written by `tools/effects_walkthrough.py`.", ""]
    st = _read(STATE) or {"done": {}}
    lines += ["## Your steps", "", "| Step | Answer | Your note | Mac check |", "|---|---|---|---|"]
    for s in STEPS:
        r = st["done"].get(s["id"])
        if not r:
            lines.append(f"| {s['title']} | _waiting_ | | |")
            continue
        a = r["answer"]
        ch = {"approve": "Looks right", "reject": "Not right", "skip": "Skipped"}.get(a.get("choice"), a.get("choice"))
        note = (a.get("note") or "").replace("|", "/").replace("\n", " ")
        c = (r.get("check") or {}).get("detail", "").replace("|", "/")
        lines.append(f"| {s['title']} | {ch} | {note} | {c} |")
    if not d:
        return "\n".join(lines + ["", "_No Full Test production found._", ""])
    lines += ["", "## What StyleCut saw in your master", "", _say(seen(name)) if reference(name).get("sessionId") else "_not recorded yet_", ""]
    lt = _read(m / "LearnedTechniques.json") or {}
    r = reference(name)
    bp = _read(Path(r.get("blueprintPath") or "/nonexistent")) or {}
    song = next((s for s in doc.get("songs", []) if s["name"] == SONG2), None)
    got = _newest_plan(m, song["songId"]) if song else None
    pl = got[1] if got and got[1].get("blueprintId") == bp.get("blueprintId") else None
    lines += ["## Learned techniques and song 2", "",
              "| Technique | Where you use it (learned rule) | Evidence | Status | In song 2 |", "|---|---|---|---|---|"]
    for t in lt.get("techniques") or []:
        lines.append(f"| {t['name'][:60]} | {t['rule'].get('says')} | {t['rule'].get('evidence', '')} | {t['status']} | "
                     f"{_in_song2(t, pl) if pl else '_not made yet_'} |")
    if bp:
        lines += ["", "## What StyleCut can't rebuild yet", ""]
        for u in bp.get("unsupported") or []:
            lines.append(f"- {u.get('property') or u.get('kind')}: {u.get('reason') or u.get('detail') or ''}")
        rec = [x for s in bp.get("slots") or [] for x in s.get("recipes") or []]
        blocked = [x for x in rec if x.get("kind") == "replay" and not x.get("replayable")]
        lines.append(f"- recorded UI steps: {len(rec)}, of which {len(blocked)} can't be replayed"
                     + (": " + "; ".join(f"{x.get('label')} ({', '.join(x.get('notReplayable') or [])})" for x in blocked[:6]) if blocked else ""))
    if pl:
        lines += ["", "## Song 2 notes from StyleCut", ""]
        ws = [w for p in pl["placements"] for w in p.get("warnings") or []] + (pl.get("warnings") or [])
        lines += [f"- {w}" for w in list(dict.fromkeys(ws))[:25]] or ["- none"]
    lines.append("")
    return "\n".join(lines)


def _in_song2(t: dict, pl: dict) -> str:
    tpl = t["template"]
    if tpl.get("layer"):
        n = sum(1 for p in pl["placements"] if p.get("role") in ("text", "graphic") and any(
            c.get("matchName") in {x["matchName"] for x in tpl.get("components") or []} for c in p.get("components") or []))
        return f"{n} layer(s) with it (placed by the impact/lyric builder)" if t["kind"] == "layer_chain" else "with its layer"
    hits = 0
    for p in pl["placements"]:
        comps = p.get("components") or []
        if t["kind"] == "effect_chain" and all(x["matchName"] in {c["matchName"] for c in comps} for x in tpl["components"]):
            hits += 1
        elif t["kind"] == "keyframes" and any(c["matchName"] == tpl["matchName"] and any(
                q.get("index") == tpl["paramIndex"] and len(q.get("keyframes") or []) >= 2 for q in c.get("params") or [])
                for c in comps):
            hits += 1
        elif t["kind"] == "speed" and p.get("speed") == tpl["speed"]:
            hits += 1
        elif t["kind"] == "recipe" and any(u.get("label") == t["name"] for u in p.get("uiAssist") or []):
            hits += 1
    added = [a for a in (pl.get("techniques") or {}).get("added") or [] if a["technique"] == t["name"]]
    return (f"✓ on {hits} clip(s)" if hits else "✗ not in song 2") + (f" ({len(added)} added by your rule)" if added else "")


# ------------------------------------------------------------------ loop (same cards as tools/e2e_walkthrough.py)

def item_id(step, attempt=1):
    return f"e2e-fx-{step['id']}" + (f"-{attempt}" if attempt > 1 else "")


def post(step, attempt=1):
    item = {"itemId": item_id(step, attempt), "kind": "confirm", "title": step["title"], "detail": step["detail"],
            "sequenceName": "Effects test", "createdAt": now(), "state": "open",
            "context": {"for": "walkthrough", "step": step["id"]}}
    (REVIEW / "items").mkdir(parents=True, exist_ok=True)
    (REVIEW / "items" / f"{item['itemId']}.json").write_text(json.dumps(item))


def close(step, outcome, attempt=1):
    p = REVIEW / "items" / f"{item_id(step, attempt)}.json"
    if p.exists():
        it = json.loads(p.read_text())
        it.update(state="handled", outcome=outcome, closedAt=now())
        p.write_text(json.dumps(it))


def save(s):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s, indent=2, default=list))
    RESULTS.write_text(report())


def main():
    if "--check" in sys.argv:
        for st in STEPS:
            if st.get("check"):
                try:
                    r = st["check"](PROD)
                except Exception as e:
                    r = {"ok": False, "detail": f"check crashed: {e!r}"}
                print(f"  {'✓' if r['ok'] else '✗'} {st['title']}: {r['detail']}")
        return
    if "--report" in sys.argv:
        RESULTS.write_text(report())
        print(RESULTS)
        return
    if "--reset" in sys.argv and STATE.exists():
        STATE.unlink()
    s = _read(STATE) or {"startedAt": now(), "done": {}}
    save(s)
    for step in STEPS:
        prev = s["done"].get(step["id"])
        if prev and not prev.get("failed"):
            continue
        attempt = prev.get("attempt", 1) + 1 if prev else 1
        post(step, attempt)
        print(f"{now()} waiting for: {step['title']}", flush=True)
        ans = REVIEW / "answers" / f"{item_id(step, attempt)}.json"
        while not ans.exists():
            time.sleep(2)
        time.sleep(0.5)
        answer = json.loads(ans.read_text())
        chk = None
        if step.get("check") and answer.get("choice") != "skip":
            try:
                chk = step["check"](PROD)
            except Exception as e:
                chk = {"ok": False, "detail": f"check crashed: {e!r}"}
        why = ("you answered “Not right”" if answer.get("choice") == "reject"
               else f"Mac check: {chk['detail']}" if chk and not chk.get("ok") else None)
        s["done"][step["id"]] = {"answer": answer, "answeredAt": answer.get("answeredAt") or now(), "check": chk,
                                 "attempt": attempt, "failed": why}
        close(step, answer.get("choice"), attempt)
        save(s)
        print(f"{now()}   -> {answer.get('choice')} | {answer.get('note') or ''} | {chk.get('detail') if chk else ''}", flush=True)
        if why:
            print(f"{now()} STOPPED at {step['title']}: {why}. Note: {answer.get('note') or '-'}", flush=True)
            sys.exit(FAILED)
    print(f"{now()} all steps answered; results in {RESULTS}", flush=True)


if __name__ == "__main__":
    main()
