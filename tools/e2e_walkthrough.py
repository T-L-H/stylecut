"""Guided end-to-end test of the whole StyleCut process, one step at a time on the iPhone (review loop, PROTOCOL §4).

Phone setup questions → recording takes and b-roll → sent to the Mac and filed → Premiere import → teaching your style
on one song → making the other song → watching and approving it on the phone → the export on the Mac.

Each step is a card in StyleCut Remote (pinned at the top, also under Questions from Premiere): what to do, then
"Looks right" / "Not right" (with a note) or "Skip for now". The Mac checks what it can by itself and writes everything
to docs/E2E_TEST_RESULTS.md. State is kept, so the script can be stopped and started again; it continues where it was.

  ../.venv/bin/python tools/e2e_walkthrough.py                    # run (until the last step is answered)
  ../.venv/bin/python tools/e2e_walkthrough.py --reset            # start over
  ../.venv/bin/python tools/e2e_walkthrough.py --check "Demo"     # dry run: every Mac check against a production,
                                                                  # nothing is sent to the phone

Stops at the first problem (a "Not right", or a Mac check that failed) with exit code 3, so Claude is woken up to fix
it. Started again, it asks the failed step again (as a new question) and goes on from there.

Uses only the "Full Test" production and a NEW Premiere project the user makes for it; real projects are not touched.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ROOT = Path.home() / "StyleCut"                    # StyleCut Bridge's root
REVIEW = ROOT / ".backend" / "review"
STATE = ROOT / ".backend" / "walkthrough" / "e2e_state.json"
RESULTS = REPO / "docs" / "E2E_TEST_RESULTS.md"
PROD_NAME = "Full Test"
FAILED = 3


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ffprobe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                       capture_output=True, text=True)
    return json.loads(r.stdout or "{}")


def media_info(f: Path) -> dict:
    info = ffprobe(f)
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    return {"durationSec": round(float(info.get("format", {}).get("duration", 0) or 0), 1),
            "video": f"{v.get('width')}x{v.get('height')} {v.get('codec_name')}" if v else None,
            "audioTracks": sum(1 for s in streams if s.get("codec_type") == "audio")}


# ------------------------------------------------------------------ the production on the Mac

def production(name: str) -> tuple[Path, dict] | tuple[None, None]:
    """Newest production with this name that has anything in it (an empty one made by accident must not hide it)."""
    found = []
    for pj in sorted((ROOT / "Productions").glob("*/Production.json"), key=lambda q: q.stat().st_mtime, reverse=True):
        try:
            doc = json.loads(pj.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if doc.get("production", {}).get("name", "").strip().lower() == name.lower():
            found.append((pj.parent, doc))
    for d, doc in found:
        if doc.get("songs") or doc.get("angles") or doc.get("takes"):
            return d, doc
    return found[0] if found else (None, None)


def _assets(doc):
    return {a["assetId"]: a for a in doc.get("assets", [])}


def _song_parts(doc):
    """Length of the part of each song that is recorded (the whole song if no part was picked)."""
    out = {}
    for s in doc.get("songs", []):
        start, end = s.get("recordStartSec") or 0, s.get("recordEndSec") or s.get("durationSec")
        out[s["songId"]] = (end - start) if end else None
    return out


def cells_check(d, doc, song_indexes, angle_indexes=None):
    """Every song in song_indexes × every angle (or those in angle_indexes) has a kept take that arrived, with video
    and the mic track."""
    assets, songs, angles = _assets(doc), doc.get("songs", []), doc.get("angles", [])
    if len(songs) <= max(song_indexes) or not angles:
        return {"ok": False, "detail": f"{len(songs)} songs, {len(angles)} setups: not enough to check"}
    parts, missing, bad, good = _song_parts(doc), [], [], []
    use = [angles[j] for j in angle_indexes if j < len(angles)] if angle_indexes is not None else angles
    for i in song_indexes:
        s = songs[i]
        for a in use:
            takes = [t for t in doc.get("takes", []) if t.get("songId") == s["songId"] and t.get("angleId") == a["angleId"]
                     and t.get("status") != "rejected"]
            arrived = [assets.get(t.get("assetId")) for t in takes]
            arrived = [x for x in arrived if x and x.get("transferState") == "verified" and x.get("relativePath")]
            if not arrived:
                missing.append(f"{s['name']} / {a['name']}")
                continue
            f = d / arrived[-1]["relativePath"]
            if not f.exists():
                bad.append(f"{s['name']} / {a['name']}: file missing on disk")
                continue
            m = media_info(f)
            part = parts.get(s["songId"])
            if not m["video"] or m["audioTracks"] < 1:
                bad.append(f"{s['name']} / {a['name']}: video={m['video']} audio tracks={m['audioTracks']}")
            else:   # a take may be stopped early on purpose, so a length off from the song part is only noted
                off = part and abs(m["durationSec"] - part) > max(3.0, part * 0.15)
                good.append(f"{s['name']} / {a['name']} {m['durationSec']} s"
                            + (f" (song part is {part:.0f} s)" if off else ""))
    ok = not missing and not bad
    detail = "; ".join(([f"missing: {', '.join(missing)}"] if missing else []) + bad) if not ok else ", ".join(good)
    return {"ok": ok, "detail": detail}


def check_setup(name):
    d, doc = production(name)
    if not d:
        return {"ok": False, "detail": f"no production named “{name}” on the Mac yet"}
    songs, angles = doc.get("songs", []), doc.get("angles", [])
    with_audio = sum(1 for s in songs if s.get("audioAssetId"))
    with_part = sum(1 for s in songs if s.get("recordStartSec") is not None or s.get("recordEndSec") is not None)
    return {"ok": len(songs) >= 2 and with_audio >= 2 and len(angles) >= 2,
            "detail": f"{len(songs)} songs ({with_audio} with audio, {with_part} with a part picked), "
                      f"{len(angles)} camera setups", "folder": str(d)}


def check_setup1(name):
    """The Record tab goes song by song on camera setup 1, then asks to move the camera (live Full Test, 2026-12-12:
    the old step text said song 1 on both angles first, which the app does not do)."""
    d, doc = production(name)
    if not d:
        return {"ok": False, "detail": "no production"}
    return cells_check(d, doc, list(range(len(doc.get("songs", [])))), [0])


def check_song2(name):
    d, doc = production(name)
    if not d:
        return {"ok": False, "detail": "no production"}
    out = cells_check(d, doc, [0, 1])
    rerecorded = sum(1 for t in doc.get("takes", []) if (t.get("takeNumber") or 1) > 1)
    out["detail"] += f" · {rerecorded} re-recorded take(s)"
    return out


def check_broll(name):
    d, doc = production(name)
    if not d:
        return {"ok": False, "detail": "no production"}
    clips = [a for a in doc.get("assets", []) if a.get("category") == "broll"]
    if not clips:
        return {"ok": False, "detail": "no b-roll clip arrived"}
    a = clips[-1]
    f = d / a.get("relativePath", "")
    if a.get("transferState") != "verified" or not f.is_file():
        return {"ok": False, "detail": f"b-roll {a.get('relativePath')}: {a.get('transferState')}, file there: {f.is_file()}"}
    m = media_info(f)
    in_shared = a["relativePath"].lower().startswith("shared/broll/")
    return {"ok": in_shared and bool(m["video"]),
            "detail": f"{len(clips)} clip(s); newest {a['relativePath']}: {m['durationSec']} s, {m['video']}, "
                      f"{m['audioTracks']} audio track(s)" + ("" if in_shared else " — not in Shared/broll")}


def check_filed(name):
    """Each take sits in Songs/<song>/<angle>/ as the production's layout says."""
    d, doc = production(name)
    if not d:
        return {"ok": False, "detail": "no production"}
    songs = {s["songId"]: s for s in doc.get("songs", [])}
    angles = {a["angleId"]: a for a in doc.get("angles", [])}
    assets, wrong, right = _assets(doc), [], 0
    for t in doc.get("takes", []):
        a, s, g = assets.get(t.get("assetId")), songs.get(t.get("songId")), angles.get(t.get("angleId"))
        if not (a and s and g) or a.get("transferState") != "verified":
            continue
        want = f"Songs/{s['folderName']}/{g['folderName']}/"
        if a.get("relativePath", "").startswith(want) and (d / a["relativePath"]).is_file():
            right += 1
        else:
            wrong.append(f"{a.get('relativePath')} (expected under {want})")
    return {"ok": right > 0 and not wrong,
            "detail": f"{right} take(s) filed by song and camera setup" + (f"; wrong place: {'; '.join(wrong[:3])}" if wrong else "")}


def check_session(name):
    d, _ = production(name)
    if not d:
        return {"ok": False, "detail": "no production"}
    sessions = sorted((d / "Metadata" / "LearningSessions").glob("*/session.json"), key=lambda p: p.stat().st_mtime)
    if not sessions:
        return {"ok": False, "detail": "no recorded editing session (Metadata/LearningSessions) yet"}
    s = sessions[-1].parent
    ev = s / "events.jsonl"
    n = sum(1 for _ in ev.open()) if ev.exists() else 0
    snaps = len(list((s / "snapshots").glob("*.json"))) if (s / "snapshots").exists() else 0
    status = json.loads(sessions[-1].read_text()).get("sessionStatus")
    return {"ok": n > 0, "detail": f"session {s.name[:8]}: {status}, {n} events, {snaps} Premiere snapshots"}


def check_blueprint(name):
    d, _ = production(name)
    if not d:
        return {"ok": False, "detail": "no production"}
    bps = sorted((d / "Metadata" / "Blueprints").glob("*/v*.json"), key=lambda p: p.stat().st_mtime)
    if not bps:
        return {"ok": False, "detail": "nothing learned yet (no Metadata/Blueprints)"}
    bp = json.loads(bps[-1].read_text())
    return {"ok": True, "detail": f"learned from “{bp.get('referenceSequenceName', '?')}” ({bps[-1].parent.name[:8]}/{bps[-1].name})"}


def check_plans(name):
    d, doc = production(name)
    if not d:
        return {"ok": False, "detail": "no production"}
    plans = list((d / "Metadata" / "Plans").glob("*.json"))
    if not plans:
        return {"ok": False, "detail": "no song made yet (no Metadata/Plans)"}
    names = {s["songId"]: s["name"] for s in doc.get("songs", [])}
    newest = {}   # one line per song, from its newest plan ("Make again" adds more)
    for p in sorted(plans, key=lambda q: q.stat().st_mtime):
        try:
            pl = json.loads(p.read_text())
        except json.JSONDecodeError:
            continue
        newest[pl.get("targetSongId")] = (pl, newest.get(pl.get("targetSongId"), (None, 0))[1] + 1)
    made = [f"{pl.get('sequenceName') or names.get(song, '?')} ({len(pl.get('placements', []))} clips, "
            f"{len(pl.get('warnings', []))} warnings" + (f", made {n}×" if n > 1 else "") + ")"
            for song, (pl, n) in newest.items()]
    return {"ok": bool(made), "detail": "; ".join(made)}


def check_export(name):
    d, doc = production(name)
    if not d:
        return {"ok": False, "detail": "no production"}
    movies = sorted([p for p in (d / "Exports").glob("*") if p.suffix.lower() in (".mp4", ".mov", ".m4v")],
                    key=lambda p: p.stat().st_mtime) if (d / "Exports").exists() else []
    if not movies:
        return {"ok": False, "detail": "nothing in the production's Exports folder yet"}
    f = movies[-1]
    m = media_info(f)
    parts = [p for p in _song_parts(doc).values() if p]
    near = any(abs(m["durationSec"] - p) <= max(3.0, p * 0.15) for p in parts) if parts else True
    ok = bool(m["video"]) and m["audioTracks"] >= 1 and near
    return {"ok": ok, "detail": f"Exports/{f.name}: {m['durationSec']} s, {m['video']}, {m['audioTracks']} audio track(s)"
                                + ("" if near else f" — song parts are {', '.join(f'{p:.0f}' for p in parts)} s")}


# ------------------------------------------------------------------ the steps
# Premiere steps say what to do, not which button: the panel is being simplified and its labels may change.

STEPS = [
    dict(id="connect", title="1 · You can see this",
         detail="This is the full test: from setting up a production on the phone to the finished video on the Mac. "
                "About 30–45 minutes; you can stop at any step and carry on later. If this card reached your iPhone, "
                "the Mac link works: tap “Looks right”. Use the note box under any step for anything odd. The same "
                "card also shows at the top of the StyleCut panel in Premiere: for the Premiere steps, answer there."),
    dict(id="setup", title=f"2 · Set up “{PROD_NAME}”", check=check_setup,
         detail=f"Hide this card, go to Productions and tap +. Answer the questions: name it exactly “{PROD_NAME}”, "
                "2 camera angles, b-roll: Yes, 2 songs (audio files), and pick a short part of each song (about "
                "30 s keeps the test quick). Come back here (Show) and tap “Looks right”. The Mac checks the songs "
                "and angles arrived."),
    dict(id="song1", title="3 · Record every song on setup 1", check=check_setup1,
         detail="AirPods in. Record tab: record each song on camera setup 1 (the app goes song by song). Keep each "
                "take and wait until it says sent. Looks right = the countdown, song playback and going to the next "
                "song all made sense. The Mac checks each take: video, your mic, length."),
    dict(id="song2", title="4 · Setup 2, with one re-record", check=check_song2,
         detail="Move the camera when the app tells you, then record each song on setup 2. Then open Takes, tap one "
                "of the song 2 takes and use Re-record: it takes you back to Record on that song and angle. Record "
                "it again and keep it. Looks right = moving the camera and Re-record made sense. The Mac checks all "
                "4 song/angle takes arrived."),
    dict(id="broll", title="5 · Record b-roll", check=check_broll,
         detail="Record tab: tap the song name and pick “B-roll (no music)” (or Progress → B-roll → Record). Film "
                "about 10 s of anything, stop, keep it. No music should play. The Mac checks it arrived in "
                "Shared/broll."),
    dict(id="takes", title="6 · Pick your takes",
         detail="Takes tab: for each song and angle, make your best take the pick. Open one and play it full "
                "screen, then rotate the phone. Open the b-roll clip too. Looks right = everything is there and "
                "plays."),
    dict(id="filed", title="7 · Filed on the Mac", check=check_filed,
         detail=f"Nothing to do on the phone. On the Mac, open ~/StyleCut/Productions/{PROD_NAME.replace(' ', '_')} (the newest, if Bridge added a number) in "
                "Finder: Songs has one folder per song, with one folder per camera angle inside, and Shared/broll "
                "has the b-roll. Looks right = it is laid out so you could find anything by hand."),
    dict(id="import", title="8 · Into Premiere",
         detail=f"At the Mac, in Premiere make a NEW, empty project named “{PROD_NAME}” (not one of your real "
                f"projects). Open the StyleCut panel (Window → Extensions), open the “{PROD_NAME}” production and "
                "import it. Looks right = all your takes, the songs and the b-roll are in the project, sorted in "
                "bins, and the panel made clear what to do next."),
    dict(id="teach", title="9 · Teach your style", check=check_session,
         detail="Make a sequence for song 1 and tell the StyleCut panel this is your master edit for song 1. Start "
                "recording how you edit, then edit it the way you normally would: cut between the two angles, add "
                "at least one effect, and drop in the b-roll. Stop the recording when done. Looks right = recording "
                "was easy to start and stop and didn't get in your way. The Mac checks the session was recorded."),
    dict(id="learn", title="10 · Let it learn", check=check_blueprint,
         detail="In the panel, mark anything that should be the same in every song (an intro, a logo), or say "
                "nothing is reused. Then let it learn your style. Looks right = the panel made sense and said what "
                "it learned. The Mac checks something was learned."),
    dict(id="make", title="11 · Make song 2", check=check_plans,
         detail="In the panel, make the other song (pick Adaptive or Strict if asked). A new sequence for song 2 "
                "appears; your master isn't changed. Open it and scrub through. Looks right = it looks like your "
                "edit of song 1, done on song 2. Note what it got wrong."),
    dict(id="approve", title="12 · Approve on the phone", check=check_export,
         detail="In the panel, send the new edit to your phone. A card for it arrives here: watch it full screen, "
                "then approve it. Approving exports it on the Mac. Wait for the export to finish (the panel says "
                "so), then come back to this card. The Mac checks the exported movie."),
    dict(id="export", title="13 · The finished video",
         detail=f"On the Mac, open ~/StyleCut/Productions/{PROD_NAME.replace(' ', '_')} (the newest, if Bridge added a number)/Exports and play the video "
                "from start to end. Looks right = picture and song are in sync the whole way and it looks like your "
                "style. Note anything off (timing, effects, b-roll)."),
    dict(id="overall", title="14 · Anything else?",
         detail="Last one. What felt slow, unclear or ugly anywhere in the process? What did you expect and not find? "
                "Looks right = nothing more to add. Thank you!"),
]


# ------------------------------------------------------------------ loop

def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"startedAt": now(), "done": {}}


def save_state(s):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s, indent=2))


def item_id(step, attempt=1):
    return f"e2e-{step['id']}" + (f"-{attempt}" if attempt > 1 else "")


def failed(answer, chk) -> str | None:
    if answer.get("choice") == "reject":
        return "you answered “Not right”"
    if chk and not chk.get("ok") and answer.get("choice") != "skip":
        return f"Mac check failed: {chk.get('detail')}"
    return None


def post(step, attempt=1):
    item = {"itemId": item_id(step, attempt), "kind": "confirm", "title": step["title"], "detail": step["detail"],
            "sequenceName": "Full test", "createdAt": now(), "state": "open",
            "context": {"for": "walkthrough", "step": step["id"]}}
    (REVIEW / "items").mkdir(parents=True, exist_ok=True)
    (REVIEW / "items" / f"{item['itemId']}.json").write_text(json.dumps(item))


def close(step, outcome, attempt=1):
    p = REVIEW / "items" / f"{item_id(step, attempt)}.json"
    if p.exists():
        it = json.loads(p.read_text())
        it.update(state="handled", outcome=outcome, closedAt=now())
        p.write_text(json.dumps(it))


def write_results(s):
    lines = ["# Full process test results", "",
             f"Guided end-to-end test (`tools/e2e_walkthrough.py`), started {s['startedAt']}. One row per step: what "
             "you answered on the phone, your note, and what the Mac checked by itself.", "",
             "| Step | Your answer | Your note | Mac check |", "|---|---|---|---|"]
    for st in STEPS:
        r = s["done"].get(st["id"])
        if not r:
            lines.append(f"| {st['title']} | _waiting_ | | |")
            continue
        a = r["answer"]
        choice = {"approve": "Looks right", "reject": "Not right", "skip": "Skipped"}.get(a.get("choice"), a.get("choice"))
        if r.get("attempt", 1) > 1:
            choice += f" (try {r['attempt']})"
        chk = r.get("check")
        chk_s = "" if not chk else ("✓ " if chk.get("ok") else "✗ ") + chk.get("detail", "")
        if r.get("failed"):
            chk_s = f"**stopped here: {r['failed']}** " + chk_s
        note = (a.get("note") or "").replace("|", "/").replace("\n", " ")
        lines.append(f"| {st['title']} | {choice} · {r['answeredAt'][11:19]} UTC | {note} | {chk_s} |")
    lines += ["", "Raw answers and checks: `~/StyleCut/.backend/walkthrough/e2e_state.json`.", ""]
    RESULTS.write_text("\n".join(lines))


def dry_run(name: str):
    """Every Mac check against an existing production; nothing is posted to the phone, no state is written."""
    print(f"Dry run of the Mac checks against “{name}”:")
    d, _ = production(name)
    print(f"  folder: {d}")
    for st in STEPS:
        if not st.get("check"):
            continue
        try:
            r = st["check"](name)
        except Exception as e:
            r = {"ok": False, "detail": f"check crashed: {e!r}"}
        print(f"  {'✓' if r['ok'] else '✗'} {st['title']}: {r['detail']}")


def main():
    if "--check" in sys.argv:
        i = sys.argv.index("--check")
        dry_run(sys.argv[i + 1] if i + 1 < len(sys.argv) else PROD_NAME)
        return
    if "--reset" in sys.argv and STATE.exists():
        STATE.unlink()
    s = load_state()
    write_results(s)
    for step in STEPS:
        prev = s["done"].get(step["id"])
        if prev and not prev.get("failed"):
            continue
        attempt = prev.get("attempt", 1) + 1 if prev else 1
        if prev:
            s.setdefault("history", []).append({"step": step["id"], **prev})
        post(step, attempt)
        print(f"{now()} waiting for: {step['title']}", flush=True)
        ans_path = REVIEW / "answers" / f"{item_id(step, attempt)}.json"
        while not ans_path.exists():
            time.sleep(2)
        time.sleep(0.5)
        answer = json.loads(ans_path.read_text())
        chk = None
        if step.get("check"):
            try:
                chk = step["check"](PROD_NAME)
            except Exception as e:   # a crashed check is a result too
                chk = {"ok": False, "detail": f"check crashed: {e!r}"}
        why = failed(answer, chk)
        s["done"][step["id"]] = {"answer": answer, "answeredAt": answer.get("answeredAt") or now(), "check": chk,
                                 "attempt": attempt, "failed": why}
        close(step, answer.get("choice"), attempt)
        save_state(s)
        write_results(s)
        print(f"{now()}   -> {answer.get('choice')} {answer.get('note') or ''} {chk.get('detail') if chk else ''}", flush=True)
        if why:
            print(f"{now()} STOPPED at {step['title']}: {why}. Note: {answer.get('note') or '-'}", flush=True)
            sys.exit(FAILED)
    print(f"{now()} all steps answered; results in {RESULTS}", flush=True)


if __name__ == "__main__":
    main()
