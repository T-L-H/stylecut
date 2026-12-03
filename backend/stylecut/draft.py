"""Rough-cut previews straight from a GenerationPlan, without Premiere (mode previews, docs/REQUIREMENTS_2026-12.md §5).

Only cuts and camera setups: for each moment the top visible clip of the plan (text and adjustment layers are not
drawn), over the target song's audio. Effects, text, masks and transitions are not rendered, and every preview says
so. Sources are only read. Used to compare Strict and Adaptive on the phone before making the real sequences.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from .media import MediaError, _bin, probe

NOT_DRAWN = {"text", "adjustment_layer", "song_audio", "nest", "unmapped"}
NOTE = "Rough cut: cuts and camera setups only. Effects, text, masks and transitions are not drawn."


def song_to_seq(plan: dict) -> tuple[float, dict | None]:
    """Offset to add to a song time to get the sequence time, and the song-audio placement."""
    audio = next((p for p in plan["placements"] if p["role"] == "song_audio" and p.get("mediaPath")), None)
    if audio is None:
        return 0.0, None
    return audio["startSec"] - (audio.get("sourceInSec") or 0.0), audio


def segments(plan: dict, start: float, end: float) -> list[dict]:
    """Sequence time [start, end) cut into pieces, each showing the top visible clip (or nothing: a gap)."""
    vids = [p for p in plan["placements"] if p["trackKind"] == "video" and p["role"] not in NOT_DRAWN
            and p.get("mediaPath") and not p.get("disabled") and p["endSec"] > start and p["startSec"] < end]
    cuts = sorted({start, end, *(t for p in vids for t in (p["startSec"], p["endSec"]) if start < t < end)})
    out = []
    for a, b in zip(cuts, cuts[1:]):
        if b - a < 1e-3:
            continue
        mid = (a + b) / 2
        top = max((p for p in vids if p["startSec"] <= mid < p["endSec"]), key=lambda p: p["trackIndex"], default=None)
        if out and out[-1]["placement"] is top:
            out[-1]["end"] = b
            continue
        out.append({"start": a, "end": b, "placement": top})
    return out


def _readable(path: Path, cache: dict) -> bool:
    if path not in cache:
        try:
            cache[path] = path.exists() and bool(probe(path).get("durationSec"))
        except Exception:   # unreadable or not media: drawn black and reported, never stops the preview
            cache[path] = False
    return cache[path]


def render(plan: dict, prod_dir: Path, out_path: Path, song_start: float, duration: float, *, height: int = 640,
           fps: int = 30) -> dict:
    """Writes an H.264 + AAC rough cut of song time [song_start, song_start + duration). Returns what was drawn."""
    prod_dir, out_path = Path(prod_dir), Path(out_path)
    off, audio = song_to_seq(plan)
    s0 = song_start + off
    segs = segments(plan, s0, s0 + duration)
    fw = (plan.get("referenceFrame") or {}).get("width") or 1080
    fh = (plan.get("referenceFrame") or {}).get("height") or 1920
    w = int(round(height * fw / fh / 2)) * 2
    args, filters, labels, missing = [], [], [], []
    ok: dict = {}
    n = 0
    for s in segs:
        d = s["end"] - s["start"]
        p = s["placement"]
        src = prod_dir / p["mediaPath"] if p else None
        if p and _readable(src, ok):
            speed = p.get("speed") or 1.0
            src_in = (p.get("sourceInSec") or 0.0) + (s["start"] - p["startSec"]) * speed
            args += ["-ss", f"{max(0.0, src_in):.3f}", "-t", f"{d * speed + 0.1:.3f}", "-i", str(src)]
            filters.append(f"[{n}:v]setpts=(PTS-STARTPTS)/{speed},scale={w}:{height}:force_original_aspect_ratio=decrease,"
                           f"pad={w}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},trim=duration={d:.3f},"
                           f"setpts=PTS-STARTPTS[v{n}]")
        else:
            if p:
                missing.append(p["mediaPath"])
            args += ["-f", "lavfi", "-t", f"{d:.3f}", "-i", f"color=c=black:s={w}x{height}:r={fps}"]
            filters.append(f"[{n}:v]setsar=1,trim=duration={d:.3f},setpts=PTS-STARTPTS[v{n}]")
        labels.append(f"[v{n}]")
        n += 1
    if not segs:
        raise MediaError("nothing to show in this part of the song")
    filters.append(f"{''.join(labels)}concat=n={n}:v=1:a=0[v]")
    maps = ["-map", "[v]"]
    a_src = prod_dir / audio["mediaPath"] if audio else None
    if a_src is not None and _readable(a_src, ok):
        args += ["-ss", f"{max(0.0, song_start):.3f}", "-t", f"{duration:.3f}", "-i", str(a_src)]
        maps += ["-map", f"{n}:a:0"]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [_bin("ffmpeg"), "-v", "error", "-nostdin", "-y", *args, "-filter_complex", ";".join(filters), *maps,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
           "-t", f"{duration:.3f}", "-movflags", "+faststart", str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise MediaError(f"Rough cut failed: {r.stderr.strip()[:400]}")
    return {"path": str(out_path), "cuts": [round(s["start"] - off, 3) for s in segs[1:]],
            "clips": [((s["placement"] or {}).get("name")) for s in segs], "missing": sorted(set(missing)),
            "songAudio": bool(a_src is not None and ok.get(a_src)),
            "note": NOTE}


def pick_window(tgt_music: dict | None, *, max_len: float = 20.0, lead_in: float = 2.0) -> tuple[float, float, str]:
    """A part of the target song worth comparing: from just before its first chorus (else its second section),
    up to max_len seconds. Returns (song start, duration, label)."""
    secs = (tgt_music or {}).get("sections") or []
    if not secs:
        dur = (tgt_music or {}).get("durationSec") or max_len
        return 0.0, min(max_len, dur), "the start of the song"
    sec = next((s for s in secs if (s.get("label") or "").lower() == "chorus"), secs[min(1, len(secs) - 1)])
    start = max(0.0, sec["startSec"] - lead_in)
    end = min((tgt_music or {}).get("durationSec") or sec["endSec"], start + max_len)
    return start, end - start, f"the {sec.get('label') or 'section'} at {int(sec['startSec'] // 60)}:{int(sec['startSec'] % 60):02d}"
