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
STATE = ROOT / ".backend" / "walkthrough" / "effects3_state.json"
RESULTS = REPO / "docs" / "EFFECTS_TEST_RESULTS.md"
PROD = "Effects Test"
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


def check_answers(name):
    _, _, m = _meta(name)
    if not m:
        return {"ok": False, "detail": "no production"}
    lt = _read(m / "LearnedTechniques.json") or {}
    asked = [t for t in lt.get("techniques") or [] if t.get("answeredAt")]
    still = [t["name"] for t in lt.get("techniques") or [] if t.get("status") == "ask" and not t["template"].get("layer")
             and t["rule"].get("conditions")]
    return {"ok": True, "detail": f"{len(asked)} technique question(s) answered" + (f"; still open: {', '.join(still)}" if still else "")}


# ------------------------------------------------------------------ the steps

def _songs(name=PROD):
    _, doc = production(name)
    return (doc or {}).get("songs", [])


def check_paired(name):
    import subprocess
    pid = subprocess.run(["pgrep", "-f", "StyleCutBridge.app"], capture_output=True, text=True).stdout.split()
    if not pid:
        return {"ok": False, "detail": "StyleCut Bridge isn't running on the Mac"}
    # the listening port from lsof; the phone's socket itself only shows in netstat (live: lsof missed a
    # link-local IPv6 connection the phone reported as "Connected")
    out = subprocess.run(["lsof", "-nP", "-a", "-p", pid[0], "-iTCP", "-sTCP:LISTEN"], capture_output=True, text=True).stdout
    ports = {l.rsplit(":", 1)[-1].split()[0] for l in out.splitlines() if "LISTEN" in l}
    net = subprocess.run(["netstat", "-an", "-p", "tcp"], capture_output=True, text=True).stdout
    phones = [l for l in net.splitlines() if "ESTABLISHED" in l and any(f".{p} " in l for p in ports)
              and "127.0.0.1" not in l and "::1." not in l]
    return {"ok": bool(phones), "detail": f"{len(phones)} iPhone connection(s) to the Mac" if phones
            else "no iPhone connected to the Mac yet (pair again: Bridge › Pair iPhone, scan in the app)"}


def check_setup3(name):
    d, doc = production(name)
    if not d:
        return {"ok": False, "detail": f"no production named “{name}” on the Mac yet"}
    songs, angles = doc.get("songs", []), doc.get("angles", [])
    audio = sum(1 for s in songs if s.get("audioAssetId"))
    return {"ok": len(songs) >= 3 and audio >= 3 and len(angles) >= 2,
            "detail": f"{len(songs)} songs ({audio} with audio), {len(angles)} camera setups"}


def check_angle(k):
    def chk(name):
        d, doc = production(name)
        if not d:
            return {"ok": False, "detail": "no production"}
        return cells_check(d, doc, list(range(len(doc.get("songs", [])))), [k])
    return chk


def check_made_all(name):
    d, doc, m = _meta(name)
    if not d:
        return {"ok": False, "detail": "no production"}
    r = reference(name)
    bp = _read(Path(r.get("blueprintPath") or "/nonexistent")) or {}
    out, ok = [], True
    for s in doc.get("songs", [])[1:]:
        got = _newest_plan(m, s["songId"])
        if not got or got[1].get("blueprintId") != bp.get("blueprintId"):
            ok = False
            out.append(f"{s['name']}: not made from the new master yet")
            continue
        pl = got[1]
        t = pl.get("techniques") or {}
        out.append(f"{pl.get('sequenceName')}: {len(pl['placements'])} clips, {len(t.get('added') or [])} added by your rules")
    return {"ok": ok and bool(out), "detail": "; ".join(out)}


def check_exports(name):
    from e2e_walkthrough import media_info
    d, doc = production(name)
    ex = d / "Exports" if d else None
    movies = sorted([p for p in ex.glob("*") if p.suffix.lower() in (".mp4", ".mov", ".m4v")]) if ex and ex.exists() else []
    want = len(doc.get("songs", [])) - 1 if doc else 2
    info = [f"{p.name}: {media_info(p)['durationSec']} s" for p in movies]
    return {"ok": len(movies) >= want, "detail": (f"{len(movies)} of {want} exported — " if movies else f"0 of {want} exported yet ") + "; ".join(info)}


from e2e_walkthrough import check_broll, check_filed, cells_check  # noqa: E402

NOTE = " In the note box, write what you did — the results put it next to what StyleCut made."
F = PROD.replace(" ", "_")
STEPS = [
    dict(id="hello", title="1 · The whole process, 3 songs",
         detail="This run goes through everything: you set up a production with 3 songs and record them on the phone, "
                "edit song 1 by hand in Premiere (with some unusual effects) while StyleCut watches, then StyleCut makes "
                "songs 2 and 3 and you approve and export each one. About 1–1½ hours; you can stop any time and carry "
                "on later. Each card says exactly what to do. Stuck? Write it in the note and tap “Not right” — Claude "
                "gets woken up to help."),
    dict(id="pair", title="2 · Connect your iPhone", check=check_paired,
         detail="On the Mac, open the StyleCut Bridge window (its icon is in the Dock or the menu bar) and click "
                "“Pair iPhone”: a QR code appears. On the iPhone, on the Productions screen, Mac section › “Pair with "
                "Mac (scan QR)” and point the camera at the code. The grey line under “Questions from Premiere” should then say "
                "“Connected to MacBook Pro (2)” and this card shows up on the phone. Answer it from the phone."),
    dict(id="setup", title=f"3 · Set up “{PROD}”", check=check_setup3,
         detail=f"On the phone: Productions › +. Name it exactly “{PROD}”. 2 camera setups, b-roll: Yes, 3 songs "
                "(pick 3 song files), and for each choose a part of about 30 s (keeps it quick). Come back to this card "
                "and tap “Looks right”."),
    dict(id="rec1", title="4 · Record all 3 songs on setup 1", check=check_angle(0),
         detail="AirPods in. Record tab: the app goes song by song on camera setup 1. Perform for real, and put in "
                "clear moves StyleCut can follow: a clap, pointing at the camera, a turn, stepping toward the camera, "
                "hands up — a few in every song. Keep each take and wait until it says sent."),
    dict(id="rec2", title="5 · Move the camera: setup 2", check=check_angle(1),
         detail="When the app tells you, move the phone to the second spot (e.g. closer, or another angle) and record "
                "all 3 songs again. Same kind of moves. Keep each take."),
    dict(id="broll", title="6 · Record b-roll", check=check_broll,
         detail="Record tab: tap the song name and pick “B-roll (no music)”. Film about 10 s of anything (the room, "
                "your hands, the street). Stop, keep it."),
    dict(id="takes", title="7 · Pick your takes",
         detail="Takes tab: the Mac box at the top says how many takes reached the Mac (they go by themselves after "
                "Keep; “Send to Mac now” if some are waiting). For each song and setup, make your best take the pick "
                "(if there's only one, it already is). Tap “Looks right” when done."),
    dict(id="filed", title="8 · On the Mac", check=check_filed,
         detail=f"Nothing to do: the Mac checks that every take arrived and is filed under Songs/<song>/<setup>. Tap "
                "“Looks right”."),
    dict(id="import", title="9 · Into Premiere",
         detail="On the Mac in Premiere (not the Beta), open the “Full Test” project (File › Open Recent). In the "
                f"StyleCut panel: “Switch production” › “{PROD}”, then “Import into Premiere”. Wait until it's done: "
                "your takes, songs and b-roll land in bins under StyleCut."),
    dict(id="master", title="10 · Start your master (song 1)", check=check_master_set,
         detail="In the panel, step 2 “Teach your style”: pick song 1 in the list, then press “Start my master (lines "
                "up your takes)”. A new sequence “<song 1> master” opens with both camera setups stacked (setup 2 on "
                "top) and the song lined up. Then press “Use open sequence as master”, and “Start recording my "
                "edit”. A red “Learning” dot means StyleCut is watching."),
    dict(id="moves", title="11 · Cut on your own moves", check=soft(lambda s: s["newClips"] >= 2, "new cuts"),
         detail="Press Space to play and watch yourself; find a clap, a point or a sharp move. Stop there and use ← "
                "and → (one frame each) to land exactly on it. Click the clip on the TOP video track and press Cmd+K "
                "to cut it at the playhead. Do this on 3–4 moves through the song. Then click every other piece of "
                "the top clip and press Delete, so the picture switches between your two setups on your moves." + NOTE),
    dict(id="zoom", title="12 · A zoom punch (keyframes)", check=soft(lambda s: s["keyframed"], "a keyframed setting"),
         detail="Click a clip that starts at one of your cuts. Open Window › Effect Controls. Press ↑/↓ to jump the "
                "playhead to that clip's first frame. Next to Motion › Scale click the stopwatch (a keyframe at 100). "
                "Press → 5 times, click the Scale number, type 130, Enter. Do the same at the start of a second clip, "
                "so StyleCut sees you do it more than once." + NOTE),
    dict(id="weird", title="13 · Weird effects", check=soft(lambda s: len(s["effects"]) >= 2, "two or more effects"),
         detail="Open Window › Effects, type in its search box and drag effects onto clips: try “Mirror”, “Wave "
                "Warp”, “Posterize”, “Invert”, “Lens Distortion”, “Replicate” or “Echo”. Put ONE of them on 2 clips "
                "of the same setup — StyleCut should learn “on that setup”. Tweak sliders in Effect Controls if you "
                "like; it keeps your exact values." + NOTE),
    dict(id="speed", title="14 · Speed change on b-roll", check=soft(lambda s: s["speed"], "a speed change"),
         detail="Project panel › StyleCut › " + PROD + " › Shared › broll: drag the clip onto the empty track above your "
                "clips, somewhere in the middle. Right-click it › Speed/Duration… › Speed 200 › OK." + NOTE),
    dict(id="text", title="15 · A text hit on a word", check=soft(lambda s: s["text"] >= 1, "a text layer"),
         detail="Find a word you sing on a beat. Playhead there, press T, click in the big picture (Program monitor) "
                "and type the word. Press V. Drag the text clip's right edge so it lasts about half a second. Give it a "
                "punch: keyframe its Scale as in card 12, or drop Wave Warp on it." + NOTE),
    dict(id="own", title="16 · Something of your own", check=soft(lambda s: True, ""),
         detail="Anything else you like or never tried: a transition between two clips (Effects › Video Transitions › "
                "Cross Dissolve or Dip to White), a blend mode (Effect Controls › Opacity › Blend Mode › Screen), a "
                "Lumetri colour look (Window › Lumetri Color)… Do it twice if it should repeat in a pattern." + NOTE),
    dict(id="learn", title="17 · Stop and let it learn", check=check_learned,
         detail="In the panel press “Stop recording”, then “Nothing is reused” (or select clips that are the same in "
                "every song and mark them), then “Learn my style” and wait. The Mac lists every technique it found "
                "and where it thinks you use it."),
    dict(id="make", title="18 · Make songs 2 and 3", check=check_made_all,
         detail="Panel, step 3: keep “Adaptive” and press “Make 2 songs”. It builds a new sequence for each (“<song> - "
                "StyleCut”); your master isn't changed. Takes a few minutes. Don't judge yet."),
    dict(id="questions", title="19 · Answer StyleCut's questions", check=check_answers,
         detail="Questions arrive on the phone (Questions tab) after making: e.g. “Use Mirror on the Close setup in new "
                "songs?”, or timing questions with two previews. Answer them the way YOU want. Then in the panel press "
                "“Make again” so both songs use your answers. Tap “Looks right” when done (or if none came)."),
    dict(id="compare", title="20 · Compare on the timeline",
         detail="Open each “- StyleCut” sequence and play it next to your master. For each thing you did (cards 11–16): "
                "did it come back, in the right kind of place, with your settings? In the note list them: ✓ right, "
                "~ close, ✗ missing or wrong (what's off) — for song 2 and song 3."),
    dict(id="approve", title="21 · Approve and export each song", check=check_exports,
         detail="Panel, step 4: “Send 2 to phone”. On the phone a card arrives for each song: watch it full screen, "
                "then “Approve export” (or “Needs changes” with a note). Each approved song is exported on its own into "
                f"~/StyleCut/Productions/{F}/Exports. Wait until the panel says both exports finished."),
    dict(id="watch", title="22 · Watch the finished videos",
         detail=f"In Finder open ~/StyleCut/Productions/{F}/Exports and play both videos start to end. Picture and song "
                "in sync the whole way? Does it look like your edit? Note anything off."),
    dict(id="done", title="23 · Anything else?",
         detail="Last one: anything confusing in the whole process, or anything you expected StyleCut to pick up that "
                "it didn't? Looks right = nothing to add. Thanks!"),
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
    targets = doc.get("songs", [])[1:]
    plans = {}
    for sg in targets:
        got = _newest_plan(m, sg["songId"])
        plans[sg["name"]] = got[1] if got and got[1].get("blueprintId") == bp.get("blueprintId") else None
    lines += ["## Learned techniques and the new songs", "",
              "| Technique | Where you use it (learned rule) | Evidence | Status | " + " | ".join(plans) + " |",
              "|---|---|---|---|" + "---|" * len(plans)]
    for t in lt.get("techniques") or []:
        lines.append(f"| {t['name'][:60]} | {t['rule'].get('says')} | {t['rule'].get('evidence', '')} | {t['status']} | "
                     + " | ".join(_in_song2(t, pl) if pl else "_not made yet_" for pl in plans.values()) + " |")
    if bp:
        lines += ["", "## What StyleCut can't rebuild yet", ""]
        for u in bp.get("unsupported") or []:
            lines.append(f"- {u.get('property') or u.get('kind')}: {u.get('reason') or u.get('detail') or ''}")
        rec = [x for s in bp.get("slots") or [] for x in s.get("recipes") or []]
        blocked = [x for x in rec if x.get("kind") == "replay" and not x.get("replayable")]
        lines.append(f"- recorded UI steps: {len(rec)}, of which {len(blocked)} can't be replayed"
                     + (": " + "; ".join(f"{x.get('label')} ({', '.join(x.get('notReplayable') or [])})" for x in blocked[:6]) if blocked else ""))
    for nm, pl in plans.items():
        if pl:
            lines += ["", f"## {nm}: notes from StyleCut", ""]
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
    return f"e2e-fx3-{step['id']}" + (f"-{attempt}" if attempt > 1 else "")


def post(step, attempt=1):
    item = {"itemId": item_id(step, attempt), "kind": "confirm", "title": step["title"], "detail": step["detail"],
            "sequenceName": "Full process test", "createdAt": now(), "state": "open",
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
