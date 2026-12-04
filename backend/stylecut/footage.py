"""Footage review: measures each take and reports what it can see, so the creator knows which shots are technically
usable. Local only (OpenCV + numpy), nothing generated, nothing changed.

What it looks at, per sampled frame (4 per second, scaled to 360 px wide):
  focus      sharpness of the subject area (variance of the Laplacian), compared with this take's own sharpest moments
  exposure   brightness of the subject area, clipped highlights, crushed shadows
  lighting   subject much darker than the background (backlit); brightness jumping between frames (flicker / auto-exposure)
  blur       sharpness drops while the picture is moving (motion blur)
  stability  frame-to-frame camera shift (phase correlation) minus its smooth part = shake
  subject    is a face found; is it cut off by the frame edge; how big is it
  framing    head cut off at the top, very little or a lot of headroom (suggestion only)
  variety    across a production: the shot size of every angle of a song (suggestion only)

Rules this module keeps (docs/REQUIREMENTS_2026-12.md §0):
  * Every finding names timestamps and the measured numbers it rests on ("evidence"), and says whether it is
    `technical` (measurable: soft focus, clipped highlights, shake…) or a `suggestion` (taste: headroom, variety).
  * It never rejects, ranks away, deletes or edits anything. Takes keep the status the creator gave them; the report
    is advice next to them.
  * It learns only from what the creator says about a finding ("useful" / "not an issue for me"), never from
    its own output: a check marked "not an issue" often enough is still measured and still listed, but as low priority
    with the reason (`learned_from`). See `apply_feedback`.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .production import is_calibration
from .util import atomic_write_json, now_iso, read_json

VERSION = 4
SAMPLE_FPS = 4.0
WIDTH = 360
MIN_RUN_SEC = 1.0          # shorter problems are not worth a finding
MERGE_GAP_SEC = 0.75       # two runs this close are one
NOTE_MIN_RUN_SEC = 2.0     # notes and suggestions (headroom, no face): longer and merged more generously
NOTE_MERGE_GAP_SEC = 1.0   # never wider: a merged range must stay true for the time it names

# Default limits. Each finding quotes the limit it used, so the creator can see why.
LIMITS = {
    "soft_rel": 0.40,          # subject sharpness below 40 % of this take's sharp moments (its 90th percentile)
    "soft_abs": 25.0,          # a whole take whose sharpest moments stay below this is soft throughout
    "dark_luma": 45.0,         # subject average brightness (0-255)
    "bright_luma": 215.0,
    "clipped_pct": 12.0,       # % of subject pixels at 250+
    "crushed_pct": 40.0,       # % of subject pixels at 6 or below
    "backlit_ratio": 0.55,     # subject brightness / background brightness
    "flicker_jump": 18.0,      # brightness change between samples (0-255) while the camera barely moves
    "shake_pct": 0.9,          # jitter (shift minus its smooth part) as % of the frame width
    "blur_motion_pct": 1.5,    # camera or subject moving at least this much…
    "blur_rel": 0.55,          # …while sharpness falls below 55 % of the take's sharp moments
    "face_missing_pct": 70.0,  # % of samples in a run with no face found
    "face_edge_pct": 2.0,      # face box within 2 % of the left/right/bottom edge = cut off
    "head_top_pct": 1.0,       # face box touching the top edge = head cut off
    "headroom_low_pct": 3.0,   # suggestion: less headroom than this above the face box
    "headroom_high_pct": 35.0, # suggestion: more than this
}

CHECKS = {   # check id → (category shown to the creator, technical or suggestion)
    "soft_focus": ("Focus", "technical"),
    "soft_take": ("Focus", "technical"),
    "underexposed": ("Exposure", "technical"),
    "overexposed": ("Exposure", "technical"),
    "clipped_highlights": ("Exposure", "technical"),
    "crushed_shadows": ("Exposure", "technical"),
    "backlit": ("Lighting", "technical"),
    "flicker": ("Lighting", "technical"),
    "motion_blur": ("Motion blur", "technical"),
    "shaky": ("Stability", "technical"),
    "no_face": ("Subject", "technical"),
    "face_cut_off": ("Subject", "technical"),
    "head_cut_off": ("Framing", "technical"),
    "tight_headroom": ("Framing", "suggestion"),
    "loose_headroom": ("Framing", "suggestion"),
    "same_shot_size": ("Shot variety", "suggestion"),
}


def _cv2():
    import cv2
    return cv2


def fmt_time(sec: float) -> str:
    sec = max(0.0, sec)
    return f"{int(sec // 60)}:{sec % 60:04.1f}"


# ------------------------------------------------------------------ measuring

def measure(path: str | Path, *, sample_fps: float = SAMPLE_FPS, max_samples: int = 2400, progress=None) -> dict:
    """Per-sample numbers for one video. Pure measurement: no judgement here."""
    cv2 = _cv2()
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"Cannot open video {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    step = max(1, int(round(fps / sample_fps)))
    faces_front = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    faces_side = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_profileface.xml")
    eyes = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_eye.xml")
    samples, prev = [], None
    idx = 0
    w = h = None
    while len(samples) < max_samples:
        ok = cap.grab()
        if not ok:
            break
        if idx % step:
            idx += 1
            continue
        ok, frame = cap.retrieve()
        if not ok or frame is None:
            idx += 1
            continue
        fh, fw = frame.shape[:2]
        scale = WIDTH / fw
        small = cv2.resize(frame, (WIDTH, max(2, int(round(fh * scale)))), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape
        full = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if fw > WIDTH else None
        found = _find_face(cv2, gray, faces_front, faces_side, eyes, full)
        face, face_kind = (found[:4], found[4]) if found else (None, None)
        if face is not None:
            x, y, fw_, fh_ = face
            pad = int(0.25 * fh_)
            box = (max(0, x - pad), max(0, y - pad), min(w, x + fw_ + pad), min(h, y + fh_ + 2 * pad))
        else:   # no face: the centre half of the picture stands in for the subject
            box = (w // 4, h // 4, 3 * w // 4, 3 * h // 4)
        sub = gray[box[1]:box[3], box[0]:box[2]]
        mask = np.ones_like(gray, dtype=bool)
        mask[box[1]:box[3], box[0]:box[2]] = False
        bg = gray[mask] if mask.any() else gray.ravel()
        s = {
            "t": round(idx / fps, 3),
            "sharp": float(cv2.Laplacian(sub, cv2.CV_64F).var()),
            "frameSharp": float(cv2.Laplacian(gray, cv2.CV_64F).var()),
            "luma": float(sub.mean()),
            "bgLuma": float(bg.mean()),
            "frameLuma": float(gray.mean()),
            "clipped": float((sub >= 250).mean() * 100),
            "crushed": float((sub <= 6).mean() * 100),
            "face": [int(v) for v in face] if face is not None else None,
            "faceKind": face_kind,
        }
        if prev is not None:
            (dx, dy), _ = cv2.phaseCorrelate(np.float32(prev), np.float32(gray))
            s["shift"] = [float(dx), float(dy)]
            s["diff"] = float(cv2.absdiff(prev, gray).mean())
        else:
            s["shift"], s["diff"] = [0.0, 0.0], 0.0
        samples.append(s)
        prev = gray
        idx += 1
    cap.release()
    return {"version": VERSION, "fps": fps, "sampleFps": fps / step, "width": w, "height": h,
            "durationSec": round(total / fps, 3) if total else (samples[-1]["t"] if samples else 0.0), "samples": samples}


def _find_face(cv2, gray, front, side, eyes, full=None):
    """Largest believable face, as (x, y, w, h, kind) in the small frame. A frontal face counts only with at least one
    eye found in its upper part (live 2026-12-04: a frontal "face" on furniture, no eyes, made a false focus finding);
    profiles are kept as kind "profile" and never used to judge focus. Eyes are looked for in the full-resolution
    frame (`full`), so the small faces of a wide shot still count (live: a wide angle read as "no face" at 360 px)."""
    min_size = (max(18, gray.shape[1] // 20),) * 2
    min_front = (max(12, gray.shape[1] // 36),) * 2
    found = front.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=min_front)
    k = (full.shape[1] / gray.shape[1]) if full is not None else 1.0
    src = full if full is not None else gray
    for x, y, w, h in sorted(found, key=lambda f: -f[2] * f[3]):
        top = src[int(y * k):int((y + h * 0.65) * k), int(x * k):int((x + w) * k)]
        if top.shape[1] < 60:
            top = cv2.resize(top, (60, max(1, int(60 * top.shape[0] / max(1, top.shape[1])))))
        if top.size and len(eyes.detectMultiScale(top, scaleFactor=1.1, minNeighbors=4)):
            return int(x), int(y), int(w), int(h), "front"
    for flip in (False, True):
        img = cv2.flip(gray, 1) if flip else gray
        found = side.detectMultiScale(img, scaleFactor=1.15, minNeighbors=5, minSize=min_size)
        if len(found):
            x, y, w, h = max(found, key=lambda f: f[2] * f[3])
            if flip:
                x = gray.shape[1] - x - w
            return int(x), int(y), int(w), int(h), "profile"
    return None


# ------------------------------------------------------------------ judging

def _runs(flags: list[bool], times: list[float], dt: float, min_run: float = MIN_RUN_SEC,
          gap: float = MERGE_GAP_SEC) -> list[tuple[int, int]]:
    """Index ranges where flags hold for at least min_run seconds, merging runs closer than gap seconds."""
    runs, start = [], None
    for i, f in enumerate(flags + [False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            runs.append([start, i - 1])
            start = None
    merged = []
    for r in runs:
        if merged and times[r[0]] - times[merged[-1][1]] <= gap:
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    return [(a, b) for a, b in merged if times[b] - times[a] + dt >= min_run]


def _finding(check: str, take: dict, a: float, b: float, text: str, evidence: dict, severity: str = "issue") -> dict:
    category, nature = CHECKS[check]
    return {"id": f"{take.get('takeId', 'take')}:{check}:{a:.1f}", "check": check, "category": category,
            "nature": nature, "severity": severity, "startSec": round(a, 2), "endSec": round(b, 2),
            "text": text, "evidence": evidence, "takeId": take.get("takeId"), "songId": take.get("songId"),
            "angleId": take.get("angleId")}


def judge(m: dict, take: dict | None = None, limits: dict | None = None) -> list[dict]:
    """Findings for one take from its measurements. Each one quotes its numbers and the limit it was compared with."""
    L = {**LIMITS, **(limits or {})}
    take = take or {}
    S = m["samples"]
    if not S:
        return []
    W = float(m["width"] or WIDTH)
    H = float(m["height"] or WIDTH)
    dt = 1.0 / (m.get("sampleFps") or SAMPLE_FPS)
    t = [s["t"] for s in S]
    sharp = np.array([s["sharp"] for s in S])
    ref_sharp = float(np.percentile(sharp, 90))
    out = []

    def add_runs(check, flags, text_fn, ev_fn, severity="issue"):
        # notes and suggestions are about the shot as a whole: fewer, longer ranges instead of many small ones
        rn = _runs(flags, t, dt) if severity == "issue" else _runs(flags, t, dt, NOTE_MIN_RUN_SEC, NOTE_MERGE_GAP_SEC)
        for a, b in rn:
            seg = S[a:b + 1]
            out.append(_finding(check, take, t[a], t[b] + dt, text_fn(seg, t[a], t[b] + dt), ev_fn(seg), severity))

    med = lambda seg, k: float(np.median([s[k] for s in seg]))

    # focus. A plain wall has little detail without being out of focus, so softness counts only when the whole
    # picture loses sharpness, or a found face is softer than the faces elsewhere in this take.
    fsharp = np.array([s.get("frameSharp", s["sharp"]) for s in S])
    ref_frame = float(np.percentile(fsharp, 90))
    front = lambda s: s["face"] and s.get("faceKind", "front") == "front"
    face_sharp = [s["sharp"] for s in S if front(s)]
    ref_face = float(np.percentile(face_sharp, 90)) if len(face_sharp) >= 4 else None
    exposed_ok = [L["dark_luma"] <= s["luma"] <= L["bright_luma"] and s["clipped"] <= L["clipped_pct"]
                  and s["crushed"] <= L["crushed_pct"] for s in S]   # badly exposed frames get an exposure finding instead
    def soft(i):
        if not exposed_ok[i] or S[i]["diff"] >= 6:
            return False
        if fsharp[i] < L["soft_rel"] * ref_frame:
            return True
        return bool(front(S[i]) and ref_face and S[i]["sharp"] < L["soft_rel"] * ref_face)
    if ref_frame < L["soft_abs"]:
        out.append(_finding("soft_take", take, 0.0, t[-1] + dt,
                            f"The whole take looks soft: even its sharpest moments measure {ref_frame:.0f} (limit {L['soft_abs']:.0f}).",
                            {"sharpness90th": round(ref_frame, 1), "limit": L["soft_abs"]}))
    else:
        for a, b in _runs([soft(i) for i in range(len(S))], t, dt):
            seg = S[a:b + 1]
            fr = float(np.median(fsharp[a:b + 1]))
            if fr < L["soft_rel"] * ref_frame:
                text = (f"Soft focus {fmt_time(t[a])}–{fmt_time(t[b] + dt)}: the whole picture measures {fr:.0f}, against "
                        f"{ref_frame:.0f} in this take's sharpest moments, while the camera is still.")
                ev = {"pictureSharpness": round(fr, 1), "takeSharpest": round(ref_frame, 1), "limitPctOfSharpest": L["soft_rel"] * 100}
            else:
                fm = float(np.median([s["sharp"] for s in seg if front(s)] or [0]))
                text = (f"Face out of focus {fmt_time(t[a])}–{fmt_time(t[b] + dt)}: the face measures {fm:.0f}, against "
                        f"{ref_face:.0f} for the face elsewhere in this take, while the background stays sharp.")
                ev = {"faceSharpness": round(fm, 1), "faceSharpest": round(ref_face, 1), "limitPctOfSharpest": L["soft_rel"] * 100}
            out.append(_finding("soft_focus", take, t[a], t[b] + dt, text, ev))
    ref_sharp = ref_frame

    # exposure
    add_runs("underexposed", [s["luma"] < L["dark_luma"] for s in S],
             lambda seg, a, b: f"Dark {fmt_time(a)}–{fmt_time(b)}: the subject averages {med(seg, 'luma'):.0f} of 255 (limit {L['dark_luma']:.0f}).",
             lambda seg: {"subjectBrightness": round(med(seg, "luma"), 1), "limit": L["dark_luma"]})
    add_runs("overexposed", [s["luma"] > L["bright_luma"] for s in S],
             lambda seg, a, b: f"Very bright {fmt_time(a)}–{fmt_time(b)}: the subject averages {med(seg, 'luma'):.0f} of 255 (limit {L['bright_luma']:.0f}).",
             lambda seg: {"subjectBrightness": round(med(seg, "luma"), 1), "limit": L["bright_luma"]})
    add_runs("clipped_highlights", [s["clipped"] > L["clipped_pct"] for s in S],
             lambda seg, a, b: f"Blown-out highlights {fmt_time(a)}–{fmt_time(b)}: {med(seg, 'clipped'):.0f} % of the subject area is pure white (limit {L['clipped_pct']:.0f} %).",
             lambda seg: {"clippedPct": round(med(seg, "clipped"), 1), "limitPct": L["clipped_pct"]})
    add_runs("crushed_shadows", [s["crushed"] > L["crushed_pct"] for s in S],
             lambda seg, a, b: f"Crushed shadows {fmt_time(a)}–{fmt_time(b)}: {med(seg, 'crushed'):.0f} % of the subject area is pure black (limit {L['crushed_pct']:.0f} %).",
             lambda seg: {"crushedPct": round(med(seg, "crushed"), 1), "limitPct": L["crushed_pct"]})

    # lighting
    add_runs("backlit", [s["face"] is not None and s["bgLuma"] > 40 and s["luma"] / max(1.0, s["bgLuma"]) < L["backlit_ratio"] for s in S],
             lambda seg, a, b: f"Backlit {fmt_time(a)}–{fmt_time(b)}: the face averages {med(seg, 'luma'):.0f} while the background averages "
                               f"{med(seg, 'bgLuma'):.0f} (face under {L['backlit_ratio'] * 100:.0f} % of the background).",
             lambda seg: {"faceBrightness": round(med(seg, "luma"), 1), "backgroundBrightness": round(med(seg, "bgLuma"), 1),
                          "limitRatio": L["backlit_ratio"]})
    jumps = [False] + [abs(S[i]["frameLuma"] - S[i - 1]["frameLuma"]) > L["flicker_jump"]
                       and math.hypot(*S[i]["shift"]) < 0.01 * W for i in range(1, len(S))]
    # flicker = repeated jumps: mark a sample when there are 2+ jumps within the surrounding second
    win = max(1, int(round(1 / dt)))
    flick = [sum(jumps[max(0, i - win):i + win + 1]) >= 2 for i in range(len(S))]
    add_runs("flicker", flick,
             lambda seg, a, b: f"Brightness jumps {fmt_time(a)}–{fmt_time(b)} while the camera is still (flicker or auto-exposure pumping).",
             lambda seg: {"jumps": int(sum(1 for i in range(1, len(seg)) if abs(seg[i]['frameLuma'] - seg[i - 1]['frameLuma']) > L['flicker_jump'])),
                          "limitJump": L["flicker_jump"]})

    # stability: jitter = shift minus a moving average of shift (smooth pans are fine)
    sx = np.array([s["shift"][0] for s in S])
    sy = np.array([s["shift"][1] for s in S])
    k = max(1, int(round(1.0 / dt)))
    kern = np.ones(2 * k + 1) / (2 * k + 1)
    smooth = lambda v: np.convolve(np.pad(v, k, mode="edge"), kern, mode="valid")   # same length, even for short takes
    jx = sx - smooth(sx)
    jy = sy - smooth(sy)
    jitter = np.hypot(jx, jy) / W * 100
    for a, b in _runs([j > L["shake_pct"] for j in jitter], t, dt):
        jm = float(np.median(jitter[a:b + 1]))
        out.append(_finding("shaky", take, t[a], t[b] + dt,
                            f"Shaky {fmt_time(t[a])}–{fmt_time(t[b] + dt)}: the picture jumps about {jm:.1f} % of its width "
                            "between samples, beyond its smooth movement.",
                            {"jitterPctOfWidth": round(jm, 2), "limitPct": L["shake_pct"]}))

    # motion blur: moving + softer than the take's sharp moments
    move = [math.hypot(*s["shift"]) / W * 100 for s in S]
    ok_exp = [L["dark_luma"] <= s["luma"] <= L["bright_luma"] and s["clipped"] <= L["clipped_pct"] for s in S]
    add_runs("motion_blur", [(move[i] > L["blur_motion_pct"] or S[i]["diff"] > 12) and fsharp[i] < L["blur_rel"] * ref_frame
                             and ok_exp[i] for i in range(len(S))],
             lambda seg, a, b: f"Motion blur {fmt_time(a)}–{fmt_time(b)}: the picture is moving and measures "
                               f"{float(np.median([s.get('frameSharp', s['sharp']) for s in seg])):.0f} against {ref_frame:.0f} at its sharpest.",
             lambda seg: {"pictureSharpness": round(float(np.median([s.get('frameSharp', s['sharp']) for s in seg])), 1), "takeSharpest": round(ref_frame, 1),
                          "movementPctOfWidth": round(float(np.median([math.hypot(*s['shift']) / W * 100 for s in seg])), 2)})

    # subject visibility and framing
    faces = [s["face"] for s in S]
    fs = lambda seg: [s["face"] for s in seg if s["face"]] or [[0, 0, 0, 0]]   # merged runs can hold a faceless sample
    if any(faces):
        add_runs("no_face", [f is None for f in faces],
                 lambda seg, a, b: f"Face hard to make out {fmt_time(a)}–{fmt_time(b)}: the face detector lost it (the performer "
                                   "turned away, tilted, moved fast or left the frame). Worth a look if you need the face here.",
                 lambda seg: {"samplesWithoutFace": len(seg)}, severity="note")
    else:
        out.append(_finding("no_face", take, 0.0, t[-1] + dt,
                            "No face found anywhere in this take. Fine for b-roll or a wide shot; otherwise the performer may be out of frame or too small.",
                            {"samplesWithoutFace": len(S)}, severity="note"))
    edge = lambda f: f is not None and (f[0] <= L["face_edge_pct"] / 100 * W or f[0] + f[2] >= W * (1 - L["face_edge_pct"] / 100)
                                        or f[1] + f[3] >= H * (1 - L["face_edge_pct"] / 100))
    add_runs("face_cut_off", [edge(f) for f in faces],
             lambda seg, a, b: f"Face at the edge of the frame {fmt_time(a)}–{fmt_time(b)}: part of it may be cut off.",
             lambda seg: {"faceBox": fs(seg)[len(fs(seg)) // 2], "frame": [int(W), int(H)]})
    add_runs("head_cut_off", [f is not None and f[1] <= L["head_top_pct"] / 100 * H for f in faces],
             lambda seg, a, b: f"Top of the head cut off {fmt_time(a)}–{fmt_time(b)}: the face reaches the top edge.",
             lambda seg: {"faceTopPct": round(fs(seg)[len(fs(seg)) // 2][1] / H * 100, 1)})
    add_runs("tight_headroom", [f is not None and L["head_top_pct"] / 100 * H < f[1] < L["headroom_low_pct"] / 100 * H for f in faces],
             lambda seg, a, b: f"Little room above the head {fmt_time(a)}–{fmt_time(b)}. A matter of taste: some framings want it tight.",
             lambda seg: {"headroomPct": round(float(np.median([f[1] for f in fs(seg)])) / H * 100, 1),
                          "limitPct": L["headroom_low_pct"]}, severity="note")
    add_runs("loose_headroom", [f is not None and f[1] > L["headroom_high_pct"] / 100 * H for f in faces],
             lambda seg, a, b: f"A lot of empty space above the head {fmt_time(a)}–{fmt_time(b)}. A matter of taste: fine if that's the look.",
             lambda seg: {"headroomPct": round(float(np.median([f[1] for f in fs(seg)])) / H * 100, 1),
                          "limitPct": L["headroom_high_pct"]}, severity="note")
    out.sort(key=lambda f: (f["startSec"], f["check"]))
    return out


def shot_size(m: dict) -> dict:
    """close-up / medium / wide from the median face height (share of the frame height); unknown without faces."""
    hs = [s["face"][3] for s in m["samples"] if s["face"]]
    if len(hs) < max(3, len(m["samples"]) // 5):
        return {"size": "unknown", "faceHeightPct": None}
    pct = float(np.median(hs)) / float(m["height"] or WIDTH) * 100
    return {"size": "close-up" if pct >= 22 else "medium" if pct >= 9 else "wide", "faceHeightPct": round(pct, 1)}


def summary(m: dict) -> dict:
    S = m["samples"]
    if not S:
        return {}
    sharp = [s["sharp"] for s in S]
    return {"durationSec": m["durationSec"], "sharpness90th": round(float(np.percentile(sharp, 90)), 1),
            "subjectBrightness": round(float(np.median([s["luma"] for s in S])), 1),
            "facePct": round(100 * sum(1 for s in S if s["face"]) / len(S), 1), **shot_size(m)}


def variety(takes: list[dict], sizes: dict, songs: dict, angles: dict) -> list[dict]:
    """Suggestion per song whose angles are all the same shot size (only when every angle's size is known)."""
    out = []
    by_song: dict[str, dict[str, str]] = {}
    for t in takes:
        s = sizes.get(t["takeId"])
        if s and s["size"] != "unknown":
            by_song.setdefault(t["songId"], {})[t["angleId"]] = s
    for song_id, per_angle in by_song.items():
        if len(per_angle) >= 2 and len({v["size"] for v in per_angle.values()}) == 1:
            size = next(iter(per_angle.values()))["size"]
            parts = [f"{angles.get(a, a)}: face {v.get('faceHeightPct')} % of the frame height" for a, v in per_angle.items()]
            out.append({"id": f"{song_id}:same_shot_size", "check": "same_shot_size", "category": "Shot variety",
                        "nature": "suggestion", "severity": "note", "startSec": None, "endSec": None, "songId": song_id,
                        "takeId": None, "angleId": None,
                        "text": f"Every angle of {songs.get(song_id, 'this song')} is a {size} shot ({'; '.join(parts)}). "
                                "A closer or wider angle would give you more to cut between, if you want that.",
                        "evidence": {"shotSizes": {angles.get(a, a): v for a, v in per_angle.items()},
                                     "sizeRule": "face height ≥ 22 % close-up, ≥ 9 % medium, otherwise wide"}})
    return out


# ------------------------------------------------------------------ learning from the creator's answers only

def feedback_path(root: Path) -> Path:
    return Path(root) / "Profile" / "FootageReview.json"


def load_feedback(root: Path) -> dict:
    p = feedback_path(root)
    return read_json(p) if p.exists() else {"version": 1, "answers": []}


def record_feedback(root: Path, verdicts: dict[str, bool], findings: dict[str, dict], production_id: str | None = None) -> dict:
    """Store the creator's answers: True = useful, False = not an issue for me. Only ids of real findings count."""
    doc = load_feedback(root)
    for fid, useful in verdicts.items():
        f = findings.get(fid)
        if not f:
            continue
        doc["answers"] = [a for a in doc["answers"] if a["findingId"] != fid]
        doc["answers"].append({"findingId": fid, "check": f["check"], "nature": f["nature"], "useful": bool(useful),
                               "productionId": production_id, "takeId": f.get("takeId"), "answeredAt": now_iso()})
    doc["updatedAt"] = now_iso()
    atomic_write_json(feedback_path(root), doc)
    return doc


MUTE_AFTER = 3   # "not an issue" answers (more than "useful" ones) before a check is listed as low priority


def check_stance(doc: dict) -> dict[str, dict]:
    """Per check: how often the creator called it useful / not an issue, and whether it is now low priority."""
    out: dict[str, dict] = {}
    for a in doc.get("answers", []):
        c = out.setdefault(a["check"], {"useful": 0, "notIssue": 0})
        c["useful" if a["useful"] else "notIssue"] += 1
    for c in out.values():
        c["lowPriority"] = c["notIssue"] >= MUTE_AFTER and c["notIssue"] > c["useful"]
    return out


def apply_feedback(findings: list[dict], doc: dict) -> list[dict]:
    """Marks findings of checks the creator keeps calling "not an issue" as low priority, with the reason. Nothing is
    removed: the measurement and the finding stay, so the creator can always see them."""
    stance = check_stance(doc)
    answered = {a["findingId"]: a["useful"] for a in doc.get("answers", [])}
    for f in findings:
        st = stance.get(f["check"])
        if st and st["lowPriority"]:
            f["priority"] = "low"
            f["learnedFrom"] = (f"You marked {CHECKS[f['check']][0].lower()} findings like this “not an issue” "
                                f"{st['notIssue']} time{'s' if st['notIssue'] != 1 else ''}"
                                + (f" (useful {st['useful']})" if st["useful"] else "") + ".")
        else:
            f["priority"] = "normal"
        if f["id"] in answered:
            f["yourAnswer"] = "useful" if answered[f["id"]] else "not an issue"
    return findings


# ------------------------------------------------------------------ a whole production

def review_production(prod_dir: Path, prod, root: Path, *, take_ids=None, force=False, progress=None, cancel=None) -> dict:
    """Measures every take (cached per file), judges it, adds shot-variety suggestions and the creator's own stance.
    Writes Metadata/FootageReview/<takeId>.json and Metadata/FootageReview/Review.json. Never touches Production.json."""
    out_dir = prod_dir / "Metadata" / "FootageReview"
    out_dir.mkdir(parents=True, exist_ok=True)
    takes = [t for t in prod.takes if t.get("assetId") and (take_ids is None or t["takeId"] in take_ids)
             and not is_calibration(t)]
    songs = {s["songId"]: s["name"] for s in prod.songs}
    angles = {a["angleId"]: a["name"] for a in prod.angles}
    per_take, sizes, skipped = {}, {}, []
    for i, t in enumerate(takes):
        if cancel is not None and cancel.is_set():   # the job runner's threading.Event
            break
        a = prod.asset_or_none(t["assetId"])
        f = prod_dir / a["relativePath"] if a and a.get("relativePath") else None
        if not f or not f.exists():
            skipped.append({"takeId": t["takeId"], "why": "file not on this Mac yet"})
            continue
        cache = out_dir / f"{t['takeId']}.json"
        key = {"size": f.stat().st_size, "mtime": int(f.stat().st_mtime), "version": VERSION}
        m = None
        if cache.exists() and not force:
            old = read_json(cache)
            if old.get("fileKey") == key:
                m = old["measurements"]
        if m is None:
            if progress:
                progress(i / max(1, len(takes)))   # the job runner's progress takes one number
            m = measure(f)
            atomic_write_json(cache, {"takeId": t["takeId"], "file": str(f.relative_to(prod_dir)), "fileKey": key,
                                      "measuredAt": now_iso(), "measurements": m})
        sizes[t["takeId"]] = shot_size(m)
        per_take[t["takeId"]] = {"takeId": t["takeId"], "songId": t["songId"], "angleId": t["angleId"],
                                 "takeNumber": t.get("takeNumber"), "song": songs.get(t["songId"]),
                                 "angle": angles.get(t["angleId"]), "status": t.get("status"),
                                 "summary": summary(m), "findings": judge(m, t)}
    doc = load_feedback(root)
    for r in per_take.values():
        apply_feedback(r["findings"], doc)
    var = apply_feedback(variety(takes, sizes, songs, angles), doc)
    result = {"version": VERSION, "reviewedAt": now_iso(), "productionId": prod.id, "takes": list(per_take.values()),
              "production": var, "skipped": skipped, "limits": LIMITS,
              "note": "Advice only. StyleCut never rejects, deletes or edits footage because of this review."}
    found = all_findings(result)
    result["counts"] = {"technical": sum(1 for f in found if f["nature"] == "technical"),
                        "suggestion": sum(1 for f in found if f["nature"] == "suggestion"),
                        "lowPriority": sum(1 for f in found if f.get("priority") == "low"), "takes": len(per_take)}
    atomic_write_json(out_dir / "Review.json", result)
    return result


def all_findings(review: dict) -> list[dict]:
    return [f for r in review.get("takes", []) for f in r["findings"]] + list(review.get("production", []))
