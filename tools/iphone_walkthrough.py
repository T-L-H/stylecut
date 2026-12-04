"""Guided real-iPhone test, pushed to the phone one step at a time through StyleCut Bridge (review loop, PROTOCOL §4).

Each step is a question in StyleCut Remote → Questions: what to do, then "Looks right" / "Not right" (with a note) or
"Skip for now". The Mac checks what it can by itself (files that arrived, their audio tracks, how far a tap landed
from a target) and writes everything to docs/IPHONE_TEST_RESULTS.md. State is kept, so the script can be stopped and
started again; it continues where it was.

  ../.venv/bin/python tools/iphone_walkthrough.py            # run (keeps running until the last step is answered)
  ../.venv/bin/python tools/iphone_walkthrough.py --reset    # start over

Stops at the first problem (a "Not right", or a check on the Mac that failed) with exit code 3, so Claude is woken up
to fix it. Started again, it asks the failed step again (as a new question) and goes on from there.

Nothing here touches Premiere or any production except reading the "iPhone Test" production the user makes.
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
STATE = ROOT / ".backend" / "walkthrough" / "state.json"
RESULTS = REPO / "docs" / "IPHONE_TEST_RESULTS.md"
PROD_NAME = "iPhone Test"
TARGET = (0.32, 0.62)                              # where the tap-accuracy target is drawn (normalised, top-left origin)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def ffprobe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                       capture_output=True, text=True)
    return json.loads(r.stdout or "{}")


# ------------------------------------------------------------------ Mac-side checks

def production() -> tuple[Path, dict] | tuple[None, None]:
    # newest first: after deleting it on the phone and starting over, the Mac still has the old copy. An empty one
    # made by accident right after the real one (live: two "iPhone Test" 23 s apart) must not hide it.
    found = []
    for pj in sorted((ROOT / "Productions").glob("*/Production.json"), key=lambda q: q.stat().st_mtime, reverse=True):
        try:
            doc = json.loads(pj.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if doc.get("production", {}).get("name", "").strip().lower() == PROD_NAME.lower():
            found.append((pj.parent, doc))
    for d, doc in found:
        if doc.get("songs") or doc.get("angles") or doc.get("takes"):
            return d, doc
    return found[0] if found else (None, None)


def check_production(_s):
    d, doc = production()
    if not d:
        return {"ok": False, "detail": f"no production named “{PROD_NAME}” on the Mac yet"}
    songs, angles = doc.get("songs", []), doc.get("angles", [])
    with_audio = sum(1 for s in songs if s.get("audioAssetId"))
    photos = sum(1 for a in angles if a.get("referenceImageAssetId"))
    return {"ok": len(songs) >= 2 and len(angles) >= 2,
            "detail": f"{len(songs)} songs ({with_audio} with audio), {len(angles)} setups ({photos} with a reference photo)",
            "folder": str(d)}


def _takes(doc):
    assets = {a["assetId"]: a for a in doc.get("assets", [])}
    return [(t, assets.get(t.get("assetId"))) for t in doc.get("takes", [])]


def check_newest_take(state):
    d, doc = production()
    if not d:
        return {"ok": False, "detail": "no iPhone Test production"}
    takes = _takes(doc)
    seen = set(state.get("seenTakes", []))
    new = [(t, a) for t, a in takes if t["takeId"] not in seen]
    state["seenTakes"] = [t["takeId"] for t, _ in takes]
    if not new:
        return {"ok": False, "detail": f"no new take arrived ({len(takes)} in total)"}
    t, a = new[-1]
    out = {"takes": len(takes), "newTakes": len(new), "transferState": (a or {}).get("transferState"),
           "sync": t.get("sync")}
    f = d / a["relativePath"] if a and a.get("relativePath") else None
    if f and f.exists():
        info = ffprobe(f)
        streams = info.get("streams", [])
        v = next((s for s in streams if s.get("codec_type") == "video"), {})
        out.update(file=str(f.relative_to(d)), sizeMB=round(f.stat().st_size / 1e6, 1),
                   durationSec=round(float(info.get("format", {}).get("duration", 0)), 1),
                   video=f"{v.get('width')}x{v.get('height')} {v.get('codec_name')} {v.get('avg_frame_rate')}",
                   audioTracks=sum(1 for s in streams if s.get("codec_type") == "audio"))
    out["ok"] = out.get("transferState") == "verified" and out.get("audioTracks", 0) >= 1
    out["detail"] = (f"{out.get('file')}: {out.get('durationSec')} s, {out.get('video')}, {out.get('audioTracks')} audio "
                     f"track(s), {out.get('transferState')}")
    return out


def check_tap(_s, answer):
    p = answer.get("point")
    if not p:
        return {"ok": False, "detail": "no point sent"}
    x, y = (p.get("x"), p.get("y")) if isinstance(p, dict) else (p[0], p[1])
    dist = ((x - TARGET[0]) ** 2 + (y - TARGET[1]) ** 2) ** 0.5
    return {"ok": dist < 0.03, "point": [round(x, 4), round(y, 4)], "target": TARGET, "error": round(dist, 4),
            "detail": f"tap landed {dist * 100:.1f}% of the picture from the target centre"}


# ------------------------------------------------------------------ stand-in media (made on the Mac, sent by the Bridge)

def media():
    m = REVIEW / "media"
    m.mkdir(parents=True, exist_ok=True)
    if not (m / "wt-edit.mp4").exists():
        ff("-f", "lavfi", "-i", "testsrc2=size=540x960:rate=30", "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
           "-t", "12", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(m / "wt-edit.mp4"))
        ff("-f", "lavfi", "-i", "smptebars=size=540x960:rate=30", "-f", "lavfi", "-i", "sine=frequency=330:duration=6",
           "-t", "6", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(m / "wt-a.mp4"))
        ff("-f", "lavfi", "-i", "testsrc=size=540x960:rate=30", "-f", "lavfi", "-i", "sine=frequency=550:duration=6",
           "-t", "6", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(m / "wt-b.mp4"))
        w, h = 1080, 1920
        cx, cy = int(TARGET[0] * w), int(TARGET[1] * h)
        ff("-f", "lavfi", "-i", f"color=c=0x202024:s={w}x{h}", "-frames:v", "1", "-vf",
           f"drawbox=x={cx - 60}:y={cy - 60}:w=120:h=120:color=red@1:t=fill,"
           f"drawbox=x={cx - 6}:y={cy - 6}:w=12:h=12:color=white@1:t=fill", str(m / "wt-target.jpg"))


# ------------------------------------------------------------------ the steps

def entry(i, kind, title, video):
    return {"id": f"wt-d{i}", "kind": kind, "title": title, "video": video, "targetVideo": "wt-b.mp4",
            "targetLabel": "Song 2", "context": "chorus · on the beat"}


STEPS = [
    dict(id="connect", kind="confirm", title="1 · You can see this",
         detail="If this question reached your iPhone, pairing and the Mac link work. Tap “Looks right”. "
                "(Use the note box under any step for anything odd: wording, layout, slowness.)"),
    dict(id="tutorial", kind="confirm", title="2 · The tutorial",
         detail="Go back to Productions, tap the “?” at the top left and page through the tutorial to the end. "
                "Looks right = every page was clear and fit the screen. Otherwise say which page and why."),
    dict(id="production", kind="confirm", title=f"3 · Make the “{PROD_NAME}” production", check=check_production,
         detail=f"Tap + on Productions and name it exactly “{PROD_NAME}”. Everything is on the Record tab: add 2 songs "
                "(audio files) and 2 camera setups there. Optional: a reference photo per setup via ⋯ → Edit songs & "
                "setups. Then come back here. The Mac checks that it all arrived."),
    dict(id="take1", kind="confirm", title="4 · Record a take with AirPods", check=check_newest_take,
         detail="Put in your AirPods. Record tab → setup 1 → song 1. Try the controls at the top right: flip to the "
                "selfie camera, the timer (countdown length) and quality. Tap the song name → “Part to record…”: tap 30s, drag the song under the box (the part in the box plays), Done. Tap record: a 3-2-1 countdown, then that part plays and the take stops by itself at its end. Watch the "
                "take, tap Retake once, then Keep the second one. Wait until it says sent. Looks right = the countdown, "
                "flip, watching and retake worked and you heard the song. Also check the take in Photos has only your mic, no song. The Mac checks the file and its length."),
    dict(id="take_locked", kind="confirm", title="5 · Send while locked", check=check_newest_take,
         detail="Record song 2 on setup 1 (about 30 s). Right after you tap Keep, lock the phone for 1 minute, then "
                "unlock and open StyleCut. It keeps sending for about 30 s after you lock; anything left continues "
                "when you open it. Looks right = the take arrived without you tapping anything (Mac checks)."),
    dict(id="move_camera", kind="confirm", title="6 · Move the camera",
         detail="Every song is now done on setup 1, so the Record tab should show the next setup's photo and notes. "
                "Looks right = it appeared, and nothing changed until you tapped “Camera is ready”."),
    dict(id="calibration", kind="confirm", title="7 · Calibration take", check=check_newest_take,
         detail="AirPods in. Record tab → “…” → “Measure headphone delay…”. Read the short screen, tap Start, then clap "
                "on each click (the circle flashes with them); it stops by itself after 20 s. Tap Keep. Looks right = "
                "you understood what to do and it said sent (the Mac checks the take arrived)."),
    dict(id="tabs", kind="confirm", title="8 · Progress and Takes",
         detail="Close and reopen StyleCut first (new version). Progress: how many songs are recorded from each camera "
                "setup, with Record next to anything missing. Takes: every take you kept, whether it is on the Mac; "
                "tap one to watch it and make it your pick. Looks right = both make sense without help. Note anything "
                "still confusing."),
    dict(id="notify_setup", kind="confirm", title="9 · Notifications, part 1", delay_after=10,
         detail="Hide this card, tap “‹ Productions” at the top left, then “Questions from Premiere” (the first row). "
                "Tap “Notify me when Premiere asks something” and allow it (if that button isn't there, notifications are "
                "already on). Come back to this card (Show), tap “Looks right” "
                "here and lock your phone right away (leave StyleCut open, don't swipe it away). About 10 s later the "
                "Mac sends the next question."),
    dict(id="notify_seen", kind="confirm", title="10 · Notifications, part 2",
         detail="Did a notification for this question show up on the locked screen? Looks right = yes. Not right = no. "
                "For now this works for about 30 s after locking; notifications on a phone locked for longer, or with "
                "StyleCut closed, need Apple push, which is not set up yet."),
    dict(id="tap", kind="tap_subject", title="11 · Tap accuracy", image="wt-target.jpg", check=check_tap,
         detail="Tap exactly on the small white dot in the middle of the red square, then “Use this point”. "
                "The Mac measures how far from the dot your tap landed (this is how you pick the performer for masks)."),
    dict(id="watch", kind="watch_edit", expect=("changes",), title="12 · Watch an edit", video="wt-edit.mp4",
         detail="A stand-in video (a test pattern, not your footage). Play it full screen, scrub, rotate the phone. "
                "Then type “test” in the box and tap “Needs changes” (this one is never exported)."),
    dict(id="learned", kind="review_decisions", title="13 · What I learned",
         detail="Stand-in decisions with test-pattern clips. Open each, switch between “Your master” and “Song 2”, "
                "mark them, then send. Any wording that is unclear, say it in the next step.",
         entries=[entry(1, "Cut", "Close starts at 10.00s (chorus, beat 0.0) on the beat", "wt-a.mp4"),
                  entry(2, "Camera setup", "Close: camera setup Side close-up", "wt-a.mp4"),
                  entry(3, "Effects and speed", "Close: effects: Glow; speed 80 %", "wt-a.mp4")]),
    dict(id="compare", kind="compare", title="14 · Strict or Adaptive?",
         detail="Stand-in rough cuts. Switch between the two, play both, then pick one.",
         entries=[{"id": "adaptive", "kind": "Adaptive", "title": "Follows this song's own sections and beats", "video": "wt-a.mp4"},
                  {"id": "strict", "kind": "Strict", "title": "Keeps your master's exact cut times", "video": "wt-b.mp4"}]),
    dict(id="overall", kind="confirm", title="15 · Anything else?",
         detail="Last one. Use the note for anything: what felt slow, unclear or ugly, what you expected and didn't find. "
                "Looks right = nothing more to add. Thank you!"),
]


# ------------------------------------------------------------------ loop

def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"startedAt": now(), "done": {}, "seenTakes": []}


def save_state(s):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s, indent=2))


def item_id(step, attempt=1):
    return f"walkthrough-{step['id']}" + (f"-{attempt}" if attempt > 1 else "")


FAILED = 3


def failed(step, answer, chk) -> str | None:
    """Why this answer means something needs fixing, or None."""
    choice = answer.get("choice")
    if choice in ("reject", "changes") and choice not in step.get("expect", ()):
        return f"you answered “{'Not right' if choice == 'reject' else 'Needs changes'}”"
    if chk and not chk.get("ok"):
        return f"Mac check failed: {chk.get('detail')}"
    return None


def post(step, attempt=1):
    item = {"itemId": item_id(step, attempt), "kind": step["kind"], "title": step["title"], "detail": step["detail"],
            "sequenceName": "iPhone test", "createdAt": now(), "state": "open",
            "context": {"for": "walkthrough", "step": step["id"]}}
    for k in ("image", "video", "entries"):
        if step.get(k):
            item[k] = step[k]
    (REVIEW / "items").mkdir(parents=True, exist_ok=True)
    (REVIEW / "items" / f"{item['itemId']}.json").write_text(json.dumps(item))


def close(step, outcome, attempt=1):
    p = REVIEW / "items" / f"{item_id(step, attempt)}.json"
    if p.exists():
        it = json.loads(p.read_text())
        it.update(state="handled", outcome=outcome, closedAt=now())
        p.write_text(json.dumps(it))


def write_results(s):
    lines = ["# Real iPhone test results", "",
             f"Guided walkthrough (`tools/iphone_walkthrough.py`), started {s['startedAt']}. One row per step: what you "
             "answered on the phone, your note, and what the Mac checked by itself.", "",
             "| Step | Your answer | Your note | Mac check |", "|---|---|---|---|"]
    for st in STEPS:
        r = s["done"].get(st["id"])
        if not r:
            lines.append(f"| {st['title']} | _waiting_ | | |")
            continue
        a = r["answer"]
        choice = {"approve": "Looks right", "reject": "Not right", "skip": "Skipped", "changes": "Needs changes",
                  "point": "Tapped", "save": "Sent"}.get(a.get("choice"), a.get("choice"))
        if a.get("verdicts") is not None:
            choice += f" ({sum(a['verdicts'].values())} my style, {len(a['verdicts']) - sum(a['verdicts'].values())} not)"
        chk = r.get("check")
        chk_s = "" if not chk else ("✓ " if chk.get("ok") else "✗ ") + chk.get("detail", "")
        if r.get("failed"):
            chk_s = f"**stopped here: {r['failed']}** " + chk_s
        if r.get("attempt", 1) > 1:
            choice += f" (try {r['attempt']})"
        note = (a.get("note") or "").replace("|", "/").replace("\n", " ")
        lines.append(f"| {st['title']} | {choice} · {r['answeredAt'][11:19]} UTC | {note} | {chk_s} |")
    lines += ["", "Raw answers and checks: `~/StyleCut/.backend/walkthrough/state.json`.", ""]
    RESULTS.write_text("\n".join(lines))


def main():
    if "--reset" in sys.argv and STATE.exists():
        STATE.unlink()
    media()
    s = load_state()
    if not s.get("seenTakes"):
        _, doc = production()
        s["seenTakes"] = [t["takeId"] for t, _ in _takes(doc)] if doc else []
    write_results(s)
    for step in STEPS:
        prev = s["done"].get(step["id"])
        if prev and not prev.get("failed"):
            continue
        attempt = (prev or {}).get("attempt", 0) + 1 if prev else 1
        if prev:
            s.setdefault("history", []).append({"step": step["id"], **prev})   # keep the failed try for the record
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
                chk = step["check"](s, answer) if step["kind"] == "tap_subject" else step["check"](s)
            except Exception as e:   # a failed check is a result too
                chk = {"ok": False, "detail": f"check failed: {e}"}
        why = failed(step, answer, chk)
        s["done"][step["id"]] = {"answer": answer, "answeredAt": answer.get("answeredAt") or now(), "check": chk,
                                 "attempt": attempt, "failed": why}
        close(step, answer.get("choice"), attempt)
        save_state(s)
        write_results(s)
        print(f"{now()}   -> {answer.get('choice')} {answer.get('note') or ''} {chk.get('detail') if chk else ''}", flush=True)
        if why:
            print(f"{now()} STOPPED at {step['title']}: {why}. Note: {answer.get('note') or '-'}", flush=True)
            sys.exit(FAILED)
        if step.get("delay_after"):
            time.sleep(step["delay_after"])
    print(f"{now()} all steps answered; results in {RESULTS}", flush=True)


if __name__ == "__main__":
    main()
