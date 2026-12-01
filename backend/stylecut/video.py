"""Local video analysis (OpenCV): scene changes, black frames, decode problems, motion and an
estimate of where the subject is, plus subject-aware reframing for other aspect ratios.

Subject position, in order of preference:
  1. faces (OpenCV's bundled Haar cascade; no downloads, no cloud)
  2. motion centroid (a lip-syncing performer is usually the main source of motion)
  3. a labelled default (centre, slightly high)
Every result says which source it came from. Nothing here generates pixels.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import SCHEMA_VERSION


def _cv2():
    import cv2  # imported lazily so the rest of the backend works without OpenCV
    return cv2


def analyze(path: str | Path, *, sample_fps: float = 2.0, max_samples: int = 900, progress=None) -> dict:
    cv2 = _cv2()
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError(f"Cannot open video {path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    step = max(1, int(round(fps / sample_fps)))
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    prev_gray = prev_hist = None
    prev_luma = 0.0
    cuts, black, motion, faces, motion_centres = [], [], [], [], []
    decode_errors = 0
    width = height = None
    idx = sampled = 0
    while sampled < max_samples:
        ok = cap.grab()
        if not ok:
            if total and idx < total - step:
                decode_errors += 1
                idx += 1
                if decode_errors > 20:
                    break
                continue
            break
        if idx % step:
            idx += 1
            continue
        ok, frame = cap.retrieve()
        if not ok or frame is None:
            decode_errors += 1
            idx += 1
            continue
        t = idx / fps
        if width is None:
            height, width = frame.shape[:2]
        small = cv2.resize(frame, (320, max(1, int(320 * frame.shape[0] / frame.shape[1]))))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        luma = float(gray.mean())
        if luma < 16:
            black.append(t)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        # hue, saturation AND value: brightness-only cuts (black -> grey) must register too
        hist = cv2.calcHist([hsv], [0, 1, 2], None, [16, 8, 8], [0, 180, 0, 256, 0, 256])
        cv2.normalize(hist, hist)
        if prev_hist is not None:
            corr = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL)
            if corr < 0.6 or abs(luma - prev_luma) > 40:
                cuts.append(round(t, 3))
        prev_luma = luma
        if prev_gray is not None:
            diff = cv2.absdiff(gray, prev_gray)
            motion.append(float(diff.mean()))
            _, mask = cv2.threshold(diff, 25, 255, cv2.THRESH_BINARY)
            m = cv2.moments(mask, binaryImage=True)
            if m["m00"] > 0.002 * mask.size:
                motion_centres.append((m["m10"] / m["m00"] / mask.shape[1], m["m01"] / m["m00"] / mask.shape[0]))
        found = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(max(12, gray.shape[0] // 20),) * 2)
        if len(found):
            x, y, w, h = max(found, key=lambda r: r[2] * r[3])
            faces.append(((x + w / 2) / gray.shape[1], (y + h / 2) / gray.shape[0], h / gray.shape[0]))
        prev_gray, prev_hist = gray, hist
        sampled += 1
        idx += 1
        if progress and total:
            progress(min(1.0, idx / total))
    cap.release()
    duration = (total / fps) if total else (idx / fps)
    return {
        "schemaVersion": SCHEMA_VERSION,
        "width": width, "height": height, "frameRate": round(fps, 4), "durationSec": round(duration, 3),
        "sampleFps": round(fps / step, 4), "samples": sampled,
        "sceneCuts": cuts,
        "blackSpans": _spans(black, 1.0 / (fps / step)),
        "decodeErrors": decode_errors,
        "motion": {"mean": round(float(np.mean(motion)), 3) if motion else 0.0,
                   "p90": round(float(np.percentile(motion, 90)), 3) if motion else 0.0},
        "subject": _subject(faces, motion_centres, sampled),
        "estimates": True,
    }


def _spans(times: list[float], gap: float) -> list[dict]:
    spans = []
    for t in times:
        if spans and t - spans[-1]["endSec"] <= gap * 1.5:
            spans[-1]["endSec"] = round(t, 3)
        else:
            spans.append({"startSec": round(t, 3), "endSec": round(t, 3)})
    return spans


def _subject(faces, motion_centres, samples) -> dict:
    if samples and len(faces) >= max(3, 0.3 * samples):
        arr = np.array(faces)
        return {"center": [round(float(np.median(arr[:, 0])), 4), round(float(np.median(arr[:, 1])), 4)],
                "faceHeight": round(float(np.median(arr[:, 2])), 4), "source": "face",
                "confidence": "high" if len(faces) >= 0.6 * samples else "medium"}
    if len(motion_centres) >= 3:
        arr = np.array(motion_centres)
        return {"center": [round(float(np.median(arr[:, 0])), 4), round(float(np.median(arr[:, 1])), 4)],
                "faceHeight": None, "source": "motion", "confidence": "low"}
    return {"center": [0.5, 0.45], "faceHeight": None, "source": "default", "confidence": "manual_review"}


def target_frame(ref_w: float, ref_h: float, aspect: dict) -> tuple[int, int]:
    """Same rule as the panel's generator: keep the long side, derive the other (even pixels)."""
    want = aspect["width"] / aspect["height"]
    long = max(ref_w, ref_h)
    if want >= 1:
        return int(long), int(round(long / want / 2) * 2)
    return int(round(long * want / 2) * 2), int(long)


def reframe(src_w: int, src_h: int, dst_w: int, dst_h: int, subject: dict | None, *, extra_zoom: float = 1.0,
            subject_y_target: float = 0.42) -> dict:
    """Scale to cover the target frame and pan so the subject sits near the horizontal centre and a
    little above vertical centre, never exposing empty frame. Returns Premiere Motion-style values:
    scale in percent of source size, position of the media centre in target pixels (and normalised)."""
    s = max(dst_w / src_w, dst_h / src_h) * max(1.0, extra_zoom)
    w, h = src_w * s, src_h * s
    cx, cy = (subject or {}).get("center") or [0.5, 0.45]
    ty = subject_y_target if (subject or {}).get("source") == "face" else 0.5
    ox = min(0.0, max(dst_w - w, dst_w * 0.5 - cx * w))
    oy = min(0.0, max(dst_h - h, dst_h * ty - cy * h))
    pos = (ox + w / 2, oy + h / 2)
    visible = {"x": round(-ox / w, 4), "y": round(-oy / h, 4), "w": round(dst_w / w, 4), "h": round(dst_h / h, 4)}
    subj_in_frame = (cx * w + ox, cy * h + oy)
    return {
        "scalePercent": round(s * 100, 3),
        "positionPx": [round(pos[0], 2), round(pos[1], 2)],
        "positionNorm": [round(pos[0] / dst_w, 5), round(pos[1] / dst_h, 5)],
        "visibleSourceRect": visible,
        "subjectInFrame": [round(subj_in_frame[0] / dst_w, 4), round(subj_in_frame[1] / dst_h, 4)],
        "subjectSource": (subject or {}).get("source", "default"),
        "confidence": (subject or {}).get("confidence", "manual_review"),
    }
