"""Movements: what the performer physically does in each recorded take, and when, tied to the song.

Measured on this Mac with Apple Vision (apple/StyleCutKit `stylecut-vision`: body, hand and face points, ~15 fps,
free, nothing leaves the Mac). OpenCV picture motion is the fallback when that tool isn't built: it only finds sharp
moves ("accent"), not what they are.

Movements found (each with its time in the take and, once tied to the song, in song seconds):
  accent        a sharp move that stops (a "hit" in the performance); `part`: arms / head / body
  clap          both hands meet fast
  point         an arm straightens with the index finger out (or the finger points at the camera); `direction`
  hands_up      both hands above the head; hand_up: one hand
  wave          a raised hand swinging side to side
  open_hand, fist, two_fingers   the hand changes to that shape
  turn          the shoulders turn away or back; turn_around / turn_to_camera when the back faces the camera
  head_turn     the head turns quickly;  nod: the head dips and comes back
  step_in / step_out   the performer moves toward / away from the camera (body gets bigger / smaller)
  jump / drop   the body moves up / down fast
  mouth_open, smile, brows_up, eyes_closed   facial expressions (against this take's own resting face)

Each movement also says what it lands on in the song (a drum hit or beat within 2 frames) and whether it reacts to
something just before it (a drum hit or a sung word up to 0.35 s earlier). anchors.py uses these to keep an edit the
creator timed to a movement on the same movement in the new performance. Nothing here decides an edit.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import numpy as np

from .util import atomic_write_json, now_iso, read_json

VERSION = 2
SAMPLE_FPS = 15.0
MATCH_TOL = 0.2          # an edit is "on" a movement within 6 frames
REACT_SEC = 0.35         # a movement up to this long after a hit / word start reacts to it

BODY = ("nose", "neck", "lShoulder", "rShoulder", "lElbow", "rElbow", "lWrist", "rWrist", "root", "lHip", "rHip")
LABELS = {
    "accent": "a sharp move", "clap": "a clap", "point": "pointing", "hands_up": "both hands up", "hand_up": "a hand up",
    "wave": "a wave", "open_hand": "an open hand", "fist": "a fist", "two_fingers": "two fingers up",
    "turn": "a turn", "turn_around": "turning around", "turn_to_camera": "turning back to the camera",
    "head_turn": "a head turn", "nod": "a nod", "step_in": "stepping toward the camera",
    "step_out": "stepping away from the camera", "jump": "a jump", "drop": "dropping down",
    "mouth_open": "a wide-open mouth", "smile": "a smile", "brows_up": "raised eyebrows", "eyes_closed": "closed eyes",
}
# movements that can stand in for each other when the exact one isn't in the new take near the same spot
FAMILY = {
    "clap": "hands", "point": "hands", "hands_up": "hands", "hand_up": "hands", "wave": "hands", "open_hand": "hands",
    "fist": "hands", "two_fingers": "hands", "turn": "turn", "turn_around": "turn", "turn_to_camera": "turn",
    "head_turn": "head", "nod": "head", "step_in": "distance", "step_out": "distance", "jump": "body", "drop": "body",
    "accent": "accent", "mouth_open": "face", "smile": "face", "brows_up": "face", "eyes_closed": "face",
}


# ------------------------------------------------------------------ the tracker

def vision_tool() -> Path | None:
    """The built stylecut-vision tool (env STYLECUT_VISION, else the Swift package's release build)."""
    env = os.environ.get("STYLECUT_VISION")
    if env and Path(env).exists():
        return Path(env)
    pkg = Path(__file__).resolve().parents[2] / "apple" / "StyleCutKit" / ".build"
    for p in (pkg / "release" / "stylecut-vision", pkg / "arm64-apple-macosx" / "release" / "stylecut-vision"):
        if p.exists():
            return p
    return None


def track(path: str | Path, fps: float = SAMPLE_FPS) -> dict:
    """Body / hand / face points per sampled frame. Apple Vision when available, else OpenCV motion only."""
    tool = vision_tool()
    if tool:
        r = subprocess.run([str(tool), str(path), "--fps", str(fps)], capture_output=True, timeout=1800)
        if r.returncode == 0 and r.stdout:
            d = json.loads(r.stdout)
            d["source"] = "apple_vision"
            return d
    return _track_opencv(path, fps)


def _track_opencv(path, fps):
    import cv2
    cap = cv2.VideoCapture(str(path))
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, int(round(src_fps / fps)))
    samples, prev, i = [], None, 0
    w = h = None
    while True:
        ok = cap.grab()
        if not ok:
            break
        if i % step == 0:
            ok, frame = cap.retrieve()
            if ok and frame is not None:
                h, w = frame.shape[:2]
                g = cv2.cvtColor(cv2.resize(frame, (160, max(1, int(160 * h / w)))), cv2.COLOR_BGR2GRAY).astype(np.float32)
                if prev is not None:
                    samples.append({"t": round(i / src_fps, 4), "motion": float(np.mean(np.abs(g - prev)) / 255.0)})
                prev = g
        i += 1
    return {"tool": "opencv", "source": "opencv_motion", "fps": fps, "width": w, "height": h, "samples": samples}


# ------------------------------------------------------------------ helpers

def _series(samples, get) -> np.ndarray:
    """(n, 2) points with NaN where missing; gaps of up to 3 samples are filled in."""
    a = np.full((len(samples), 2), np.nan)
    for i, s in enumerate(samples):
        p = get(s)
        if p is not None:
            a[i] = p[:2]
    for k in range(2):
        col = a[:, k]
        ok = ~np.isnan(col)
        if ok.sum() >= 2:
            idx = np.arange(len(col))
            filled = np.interp(idx, idx[ok], col[ok])
            # only short gaps
            gap = np.zeros(len(col), dtype=int)
            run = 0
            for i in range(len(col)):
                run = run + 1 if not ok[i] else 0
                gap[i] = run
            for i in range(len(col) - 1, -1, -1):
                if not ok[i] and i + 1 < len(col) and not ok[i + 1]:
                    gap[i] = max(gap[i], gap[i + 1])
            col[:] = np.where(ok | (gap <= 3), filled, np.nan)
    return a


def _smooth(x: np.ndarray, n: int = 3) -> np.ndarray:
    if len(x) < n:
        return x
    k = np.ones(n) / n
    if x.ndim == 1:
        fill = np.nanmean(x) if np.isfinite(x).any() else 0.0
        y = np.nan_to_num(x, nan=fill)
        # repeat the end values (zero padding made the last frames look like the performer stepped back)
        y = np.concatenate([np.full(n // 2, y[0]), y, np.full(n - 1 - n // 2, y[-1])])
        out = np.convolve(y, k, mode="valid")
        return np.where(np.isnan(x), np.nan, out)
    return np.stack([_smooth(x[:, j], n) for j in range(x.shape[1])], axis=1)


def _speed(p: np.ndarray, t: np.ndarray) -> np.ndarray:
    v = np.full(len(t), np.nan)
    if len(t) > 1:
        d = np.linalg.norm(np.diff(p, axis=0), axis=1) / np.maximum(np.diff(t), 1e-3)
        v[1:] = d
    return v


def _runs(flag: np.ndarray, t: np.ndarray, min_sec: float) -> list[tuple[int, int]]:
    out, start = [], None
    for i, f in enumerate(list(flag) + [False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            if t[i - 1] - t[start] >= min_sec - 1e-6:
                out.append((start, i - 1))
            start = None
    return out


def _close(flag: np.ndarray, t: np.ndarray, max_gap: float) -> np.ndarray:
    """Joins runs separated by gaps shorter than `max_gap` (a hand shape lost for a frame or two is still held)."""
    f = flag.copy()
    last = None
    for i, x in enumerate(flag):
        if x:
            if last is not None and 1 < i - last and t[i] - t[last] <= max_gap:
                f[last:i] = True
            last = i
    return f


def _peaks(x: np.ndarray, thresh: float, min_gap: int) -> list[int]:
    out = []
    for i in range(1, len(x) - 1):
        if np.isfinite(x[i]) and x[i] >= thresh and x[i] >= np.nan_to_num(x[i - 1]) and x[i] > np.nan_to_num(x[i + 1]):
            if out and i - out[-1] < min_gap:
                if x[i] > x[out[-1]]:
                    out[-1] = i
                continue
            out.append(i)
    return out


def _robust(x: np.ndarray) -> tuple[float, float]:
    v = x[np.isfinite(x)]
    if not len(v):
        return 0.0, 0.0
    med = float(np.median(v))
    return med, float(np.median(np.abs(v - med))) * 1.4826


def _ev(kind, t, **kw) -> dict:
    e = {"type": kind, "t": round(float(t), 3), **{k: v for k, v in kw.items() if v is not None}}
    if "strength" in e:
        e["strength"] = round(float(min(1.0, max(0.0, e["strength"]))), 3)
    return e


def _dist(a, b):
    return np.linalg.norm(a - b, axis=1)


def _angle(a, b, c):
    """Angle at b (degrees)."""
    v1, v2 = a - b, c - b
    cos = np.sum(v1 * v2, axis=1) / np.maximum(np.linalg.norm(v1, axis=1) * np.linalg.norm(v2, axis=1), 1e-6)
    return np.degrees(np.arccos(np.clip(cos, -1, 1)))


# ------------------------------------------------------------------ hands

FINGERS = ("index", "middle", "ring", "little")


def hand_shape(joints: dict) -> str | None:
    """open_hand | fist | point | two_fingers | None from one hand's points."""
    w = joints.get("wrist")
    if not w:
        return None
    ext = {}
    for f in FINGERS:
        tip, pip = joints.get(f + "Tip"), joints.get(f + "PIP")
        if not tip or not pip or min(tip[2], pip[2]) < 0.3:
            return None
        d_tip = np.hypot(tip[0] - w[0], tip[1] - w[1])
        d_pip = np.hypot(pip[0] - w[0], pip[1] - w[1])
        ext[f] = d_tip > 1.15 * d_pip
    n = sum(ext.values())
    if n == 4:
        return "open_hand"
    if n == 0:
        return "fist"
    if ext["index"] and n == 1:
        return "point"
    if ext["index"] and ext["middle"] and n == 2:
        return "two_fingers"
    return None


# ------------------------------------------------------------------ detection

def detect(tr: dict) -> list[dict]:
    """Movements in one take (take seconds), sorted by time."""
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            return _detect(tr)


def _detect(tr: dict) -> list[dict]:
    S = tr.get("samples") or []
    if len(S) < 5:
        return []
    t = np.array([s["t"] for s in S], dtype=float)
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 1 / SAMPLE_FPS
    gap = max(2, int(round(0.25 / dt)))
    if tr.get("source") == "opencv_motion":
        m = np.array([s.get("motion", np.nan) for s in S])
        sp = np.abs(np.diff(m, prepend=m[0])) / dt
        med, mad = _robust(sp)
        return [_ev("accent", t[i], strength=(sp[i] - med) / (6 * mad + 1e-6), part="picture", via="picture motion")
                for i in _peaks(sp, med + 4 * mad, gap)]

    J = {j: _series(S, lambda s, j=j: (s.get("body") or {}).get(j)) for j in BODY}
    J = {j: _smooth(v) for j, v in J.items()}
    torso_all = _dist(J["neck"], J["root"])
    torso = float(np.nanmedian(torso_all)) if np.isfinite(np.nanmedian(torso_all)) else np.nan
    if not np.isfinite(torso) or torso < 0.02:
        sw = float(np.nanmedian(_dist(J["lShoulder"], J["rShoulder"])))
        torso = 1.5 * sw if np.isfinite(sw) and sw > 0.01 else 0.3
    ev: list[dict] = []

    # accents: sharp moves that stop
    groups = {"arms": ("lWrist", "rWrist", "lElbow", "rElbow"), "head": ("nose",), "body": ("root", "neck")}
    gs = {g: np.nanmean(np.stack([_speed(J[j], t) for j in js]), axis=0) / torso for g, js in groups.items()}
    total = np.nansum(np.stack([gs["arms"], 0.8 * gs["head"], 1.2 * gs["body"]]), axis=0)
    med, mad = _robust(total)
    th = max(med + 3.5 * mad, 1.2)
    for i in _peaks(total, th, gap):
        j = i
        while j + 1 < len(t) and t[j + 1] - t[i] <= 0.4 and total[j] > 0.4 * total[i]:
            j += 1
        part = max(groups, key=lambda g: np.nan_to_num(gs[g][i]) * (0.8 if g == "head" else 1.2 if g == "body" else 1))
        ev.append(_ev("accent", t[j], peakT=round(float(t[i]), 3), part=part, strength=(total[i] - th) / (2 * th) + 0.4))

    # clap: wrists meet fast
    wd = _dist(J["lWrist"], J["rWrist"]) / torso
    for i in range(2, len(t) - 1):
        if not np.isfinite(wd[i]) or wd[i] > 0.3 or not (wd[i] <= np.nan_to_num(wd[i - 1], nan=9) and wd[i] < np.nan_to_num(wd[i + 1], nan=9)):
            continue
        before = wd[max(0, i - int(0.5 / dt)):i]
        if np.isfinite(before).any() and np.nanmax(before) - wd[i] >= 0.4:
            if not ev or not (ev[-1]["type"] == "clap" and t[i] - ev[-1]["t"] < 0.25):
                ev.append(_ev("clap", t[i], strength=(np.nanmax(before) - wd[i])))

    # hand shapes (hand pose), matched to the nearest wrist so the arm knows its hand
    shapes = {"l": [None] * len(S), "r": [None] * len(S)}
    for i, s in enumerate(S):
        for h in s.get("hands") or []:
            w = (h.get("joints") or {}).get("wrist")
            if not w:
                continue
            dl = np.hypot(*(np.array(w[:2]) - J["lWrist"][i])) if np.isfinite(J["lWrist"][i]).all() else 9
            dr = np.hypot(*(np.array(w[:2]) - J["rWrist"][i])) if np.isfinite(J["rWrist"][i]).all() else 9
            side = "l" if dl <= dr else "r"
            shapes[side][i] = hand_shape(h["joints"])
    for side, name in (("l", "left"), ("r", "right")):
        for shape in ("open_hand", "fist", "two_fingers"):
            flag = _close(np.array([x == shape for x in shapes[side]]), t, 0.6)
            for a, b in _runs(flag, t, 0.3):
                if a > 0:   # a shape held from the first frame is not a change
                    ev.append(_ev(shape, t[a], endT=round(float(t[b]), 3), side=name, strength=0.6))

    # pointing: a straight arm reaching out, or the index finger out toward the camera
    for side, name in (("l", "left"), ("r", "right")):
        sh, el, wr = J[side + "Shoulder"], J[side + "Elbow"], J[side + "Wrist"]
        straight = _angle(sh, el, wr) > 145
        reach = _dist(wr, sh) / torso
        finger = np.array([x == "point" for x in shapes[side]])
        arm_point = straight & (reach > 0.75) & (finger | np.array([x is None for x in shapes[side]]))
        for a, b in _runs(arm_point, t, 0.2):
            v = wr[a] - sh[a]
            direction = ("up" if v[1] < -abs(v[0]) else "down" if v[1] > abs(v[0]) else
                         "to their left" if (v[0] > 0) else "to their right")
            ev.append(_ev("point", t[a], endT=round(float(t[b]), 3), side=name, direction=direction,
                          strength=0.5 + 0.5 * bool(finger[a:b + 1].any())))
        cam = finger & ~arm_point
        for a, b in _runs(cam, t, 0.25):
            ev.append(_ev("point", t[a], endT=round(float(t[b]), 3), side=name, direction="at the camera", strength=0.6))

    # hands up
    nose_y = J["nose"][:, 1]
    up_l, up_r = J["lWrist"][:, 1] < nose_y, J["rWrist"][:, 1] < nose_y
    for a, b in _runs(up_l & up_r, t, 0.2):
        ev.append(_ev("hands_up", t[a], endT=round(float(t[b]), 3), strength=0.7))
    for flag, name in ((up_l & ~up_r, "left"), (up_r & ~up_l, "right")):
        for a, b in _runs(flag, t, 0.25):
            ev.append(_ev("hand_up", t[a], endT=round(float(t[b]), 3), side=name, strength=0.5))

    # wave: a raised hand swinging side to side
    win = max(4, int(round(1.2 / dt)))
    for side, name in (("l", "left"), ("r", "right")):
        wr, sh = J[side + "Wrist"], J[side + "Shoulder"]
        vx = np.diff(wr[:, 0], prepend=np.nan)
        raised = wr[:, 1] < sh[:, 1]
        last = -9.0
        for i in range(win, len(t)):
            seg = vx[i - win:i]
            ok = np.isfinite(seg)
            if ok.sum() < win * 0.7 or not raised[i - win:i].all():
                continue
            signs = np.sign(seg[ok])
            flips = int(np.sum(signs[1:] != signs[:-1]))
            amp = (np.nanmax(wr[i - win:i, 0]) - np.nanmin(wr[i - win:i, 0])) / torso
            if flips >= 3 and amp > 0.15 and t[i - win] - last > 1.0:
                ev.append(_ev("wave", t[i - win], endT=round(float(t[i - 1]), 3), side=name, strength=min(1, amp)))
                last = t[i - 1]

    # turns: shoulders get narrow (side on) or swap (back to the camera)
    sw = _dist(J["lShoulder"], J["rShoulder"]) / torso
    swb = np.nanmedian(sw) if np.isfinite(sw).any() else np.nan
    k = max(2, int(round(0.6 / dt)))
    if np.isfinite(swb) and swb > 0.1:
        for i in range(k, len(t)):
            a0, a1 = sw[i - k], sw[i]
            if np.isfinite(a0) and np.isfinite(a1) and abs(a1 - a0) > 0.5 * swb:
                if not any(e["type"] == "turn" and t[i] - e["t"] < 1.0 for e in ev[-4:]):
                    ev.append(_ev("turn", t[i - k // 2], direction="away" if a1 < a0 else "back",
                                  strength=abs(a1 - a0) / swb))
    facing = J["lShoulder"][:, 0] - J["rShoulder"][:, 0]   # > 0: facing the camera (their left shoulder is on picture right)
    back = facing < -0.1 * torso
    front = facing > 0.1 * torso
    state = None
    for i in range(len(t)):
        st = "back" if back[i] else "front" if front[i] else None
        if st and state and st != state:
            ev.append(_ev("turn_around" if st == "back" else "turn_to_camera", t[i], strength=0.8))
        state = st or state

    # head: fast head turns (face yaw) and nods (nose dips toward the neck and comes back)
    yaw = np.array([((s.get("face") or {}).get("yaw", np.nan)) for s in S], dtype=float)
    kk = max(2, int(round(0.4 / dt)))
    last = -9.0
    for i in range(kk, len(t)):
        if np.isfinite(yaw[i]) and np.isfinite(yaw[i - kk]) and abs(yaw[i] - yaw[i - kk]) > 0.75 and t[i] - last > 1.0:
            ev.append(_ev("head_turn", t[i], direction="to their left" if yaw[i] > yaw[i - kk] else "to their right",
                          strength=abs(yaw[i] - yaw[i - kk])))
            last = t[i]
    nn = (J["neck"][:, 1] - J["nose"][:, 1]) / torso       # smaller = head down
    med_nn, _ = _robust(nn)
    for i in _peaks(-(nn - med_nn), 0.1, gap):
        lo, hi = max(0, i - int(0.4 / dt)), min(len(t) - 1, i + int(0.4 / dt))
        if np.nanmax(nn[lo:i + 1]) - nn[i] > 0.1 and np.nanmax(nn[i:hi + 1]) - nn[i] > 0.1:
            ev.append(_ev("nod", t[i], strength=(med_nn - nn[i]) * 3))

    # toward / away from the camera: the body (torso length, or the face when the body is cut off) grows or shrinks
    scale = torso_all.copy()
    fh = np.array([((s.get("face") or {}).get("box") or [0, 0, 0, np.nan])[3] for s in S], dtype=float)
    if np.isfinite(fh).sum() > np.isfinite(scale).sum():
        scale = fh
    ls = _smooth(np.log(np.where(scale > 0, scale, np.nan)), max(3, int(round(0.3 / dt))))
    h = max(2, int(round(0.5 / dt)))
    rate = np.full(len(t), np.nan)
    rate[h:-h] = (ls[2 * h:] - ls[:-2 * h]) / (t[2 * h:] - t[:-2 * h])
    for sign, kind in ((1, "step_in"), (-1, "step_out")):
        for i in _peaks(sign * rate, 0.35, max(gap, int(round(0.8 / dt)))):
            change = sign * (ls[min(len(t) - 1, i + h)] - ls[max(0, i - h)])
            if np.isfinite(change) and change > np.log(1.15):
                ev.append(_ev(kind, t[i], strength=change * 2))

    # jump / drop: the hips move up / down fast
    vy = np.full(len(t), np.nan)
    vy[1:] = np.diff(J["root"][:, 1]) / np.maximum(np.diff(t), 1e-3) / torso
    for i in _peaks(-vy, 1.2, gap):
        ev.append(_ev("jump", t[i], strength=-vy[i] / 3))
    for i in _peaks(vy, 1.2, gap):
        ev.append(_ev("drop", t[i], strength=vy[i] / 3))

    # faces, against this take's own resting face
    def face_series(key):
        return np.array([((s.get("face") or {}).get(key, np.nan)) for s in S], dtype=float)
    for key, kind, floor, min_sec in (("mouthOpen", "mouth_open", 0.08, 0.15), ("smile", "smile", 0.02, 0.3),
                                      ("brows", "brows_up", 0.02, 0.2)):
        x = face_series(key)
        if np.isfinite(x).sum() < 10:
            continue
        med, mad = _robust(x)
        th = med + max(floor, 3 * mad)
        for a, b in _runs(x > th, t, min_sec):
            if a > 0:
                ev.append(_ev(kind, t[a], endT=round(float(t[b]), 3), strength=0.4 + (np.nanmax(x[a:b + 1]) - th) / (floor * 4)))
    eo = face_series("eyesOpen")
    if np.isfinite(eo).sum() >= 10:
        med, _ = _robust(eo)
        for a, b in _runs(eo < 0.4 * med, t, 0.3):     # longer than a blink
            if a > 0:
                ev.append(_ev("eyes_closed", t[a], endT=round(float(t[b]), 3), strength=0.6))

    ev.sort(key=lambda e: e["t"])
    for e in ev:
        e["says"] = describe(e)
    return ev


def describe(e: dict) -> str:
    s = LABELS.get(e["type"], e["type"].replace("_", " "))
    if e.get("direction") and e["type"] in ("point", "turn", "head_turn"):
        s += f" ({e['direction']})" if e["type"] != "turn" else (" away" if e["direction"] == "away" else " back")
    if e.get("part") and e["type"] == "accent" and e["part"] != "picture":
        s += f" ({e['part']})"
    return s


# ------------------------------------------------------------------ per take, cached

def _cache_path(prod_dir: Path, take_id: str) -> Path:
    return prod_dir / "Metadata" / "Movement" / f"{take_id}.json"


def analyze_take(prod_dir: Path, prod, take: dict, *, force: bool = False) -> dict | None:
    """Metadata/Movement/<takeId>.json: the take's movements (take seconds). Re-measured when the file changes."""
    asset = prod.asset_or_none(take.get("assetId"))
    if not asset or not asset.get("relativePath"):
        return None
    src = prod_dir / asset["relativePath"]
    if not src.exists():
        return None
    st = src.stat()
    key = {"size": st.st_size, "mtime": int(st.st_mtime), "version": VERSION}
    path = _cache_path(prod_dir, take["takeId"])
    if path.exists() and not force:
        old = read_json(path)
        if old.get("key") == key and (old.get("source") == "apple_vision" or not vision_tool()):
            return old
    tr = track(src)
    doc = {"schemaVersion": 1, "takeId": take["takeId"], "songId": take.get("songId"), "angleId": take.get("angleId"),
           "key": key, "source": tr.get("source"), "measuredAt": now_iso(), "fps": tr.get("fps"),
           "frames": len(tr.get("samples") or []), "movements": detect(tr)}
    atomic_write_json(path, doc)
    return doc


def analyze_takes(prod_dir: Path, prod, take_ids=None, *, progress=None, cancel=None, force=False) -> dict:
    takes = [t for t in prod.takes if t.get("status") != "rejected" and (take_ids is None or t["takeId"] in take_ids)]
    out = {}
    for n, tk in enumerate(takes):
        if cancel is not None and (cancel.is_set() if hasattr(cancel, "is_set") else cancel()):
            break
        d = analyze_take(prod_dir, prod, tk, force=force)
        if d:
            out[tk["takeId"]] = d
        if progress:
            progress((n + 1) / max(1, len(takes)))
    return out


def load_take(prod_dir: Path, take_id: str | None) -> dict | None:
    if not take_id:
        return None
    p = _cache_path(prod_dir, take_id)
    return read_json(p) if p.exists() else None


# ------------------------------------------------------------------ in the song

def sync_offset(take: dict | None) -> float | None:
    """song seconds = take seconds + offset (plan.py: source in = song time - offset). The applied offset, else the
    iPhone's scheduled song start (sync.metadata_offset; what sync.decide applies for those takes)."""
    s = (take or {}).get("sync") or {}
    if s.get("appliedOffsetSec") is not None:
        return s["appliedOffsetSec"]
    if s.get("scheduledPlayback"):
        from .sync import metadata_offset
        return metadata_offset(s)
    return None


def in_song(doc: dict | None, take: dict | None, music: dict | None = None, lyrics: dict | None = None) -> list[dict]:
    """The take's movements in song seconds, each with what it lands on and what it reacts to."""
    off = sync_offset(take)
    if not doc or off is None:
        return []
    from .anchors import _hits, measure
    hits = _hits(music) if music else []
    words = [w for line in (lyrics or {}).get("lines") or [] for w in line.get("words") or []]
    out = []
    for e in doc.get("movements") or []:
        s = dict(e)
        s["takeT"] = e["t"]
        s["songSec"] = round(e["t"] + off, 4)
        if e.get("endT") is not None:
            s["songEndSec"] = round(e["endT"] + off, 4)
        s["takeId"] = doc.get("takeId")
        if music:
            m = measure(s["songSec"], music)
            if m["hit"] or m["beat"]:
                s["landsOn"] = {k: m[k] for k in ("hit", "beat") if m[k]}
            prev = [h for h in hits if 0 < s["songSec"] - h["t"] <= REACT_SEC and h["kind"] != "hat"]
            if prev:
                h = max(prev, key=lambda h: h["t"])
                s["reactsTo"] = {"hit": h["kind"], "afterSec": round(s["songSec"] - h["t"], 3)}
        w = [x for x in words if -0.1 <= s["songSec"] - float(x["start"]) <= REACT_SEC]
        if w:
            x = min(w, key=lambda x: abs(s["songSec"] - float(x["start"])))
            s.setdefault("reactsTo", {})["word"] = str(x["text"]).strip()
            s["reactsTo"]["wordAfterSec"] = round(s["songSec"] - float(x["start"]), 3)
        out.append(s)
    return out


def at(moves: list[dict], song_sec: float, tol: float = MATCH_TOL) -> dict | None:
    """The movement an edit at `song_sec` is on: the closest within `tol`, stronger ones first when tied."""
    near = [m for m in moves if abs(m["songSec"] - song_sec) <= tol]
    if not near:
        return None
    return min(near, key=lambda m: (abs(m["songSec"] - song_sec) - 0.05 * m.get("strength", 0.5)))


def find_match(moves: list[dict], move: dict, ts: float, window: float) -> tuple[dict | None, str | None]:
    """In the new performance, the same movement near `ts` (where the song mapping put the edit): same type (and side /
    direction when the master had one), else the same family (a clap for a point, both "hands"), else none."""
    same = [m for m in moves if m["type"] == move["type"] and abs(m["songSec"] - ts) <= window]
    if move.get("direction"):
        exact = [m for m in same if m.get("direction") == move["direction"]]
        same = exact or same
    if same:
        return min(same, key=lambda m: abs(m["songSec"] - ts)), None
    fam = FAMILY.get(move["type"])
    kin = [m for m in moves if FAMILY.get(m["type"]) == fam and abs(m["songSec"] - ts) <= window]
    if kin:
        m = min(kin, key=lambda m: abs(m["songSec"] - ts))
        return m, f"no {LABELS.get(move['type'], move['type'])} here in the new take; used {m['says']} instead"
    return None, None
