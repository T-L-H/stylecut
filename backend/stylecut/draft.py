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
SKETCH_NOTE = ("Rough sketch: cuts, the words on screen and the impacts, in a plain font. Your masks, fonts, colours "
               "and effects are not drawn; Premiere makes those.")
FONTS = ["/System/Library/Fonts/Supplemental/Arial Black.ttf", "/System/Library/Fonts/Supplemental/Impact.ttf",
         "/System/Library/Fonts/Helvetica.ttc"]


def sketch_marks(plan: dict, s0: float, s1: float) -> dict:
    """What a sketch draws over the cuts, in output time (0 = s0): the words on screen, the impact copies (the shaking
    words) and the impact sounds. Only what the plan already holds: nothing is added."""
    words, hits, sounds = [], [], []
    # the word track is the one holding the most words; words on other tracks are the impact copies stacked over it
    per_track: dict = {}
    for p in plan["placements"]:
        if p["role"] == "text" and isinstance(p.get("text"), dict) and (p["text"].get("text") or "").strip():
            per_track[p["trackIndex"]] = per_track.get(p["trackIndex"], 0) + 1
    word_track = max(per_track, key=per_track.get) if per_track else None
    for p in plan["placements"]:
        if p.get("disabled") or p["endSec"] <= s0 or p["startSec"] >= s1:
            continue
        a, b = max(0.0, p["startSec"] - s0), min(s1, p["endSec"]) - s0
        tx = (p.get("text") or {}).get("text") if isinstance(p.get("text"), dict) else None
        if p["role"] == "text" and tx and str(tx).strip():
            if str(p.get("mappingMethod") or "").endswith(":emphasis") or p["trackIndex"] != word_track:
                hits.append({"start": round(a, 3), "end": round(b, 3), "text": str(tx).strip()})
            else:
                words.append({"start": round(a, 3), "end": round(b, 3), "text": str(tx).strip()})
        elif p["trackKind"] == "audio" and (p.get("impactKey") or p["role"] == "unmapped"):
            sounds.append({"start": round(a, 3), "end": round(b, 3), "name": p.get("name") or "sound",
                           "mediaPath": p.get("mediaPath"), "sourceInSec": p.get("sourceInSec") or 0.0,
                           "speed": p.get("speed") or 1.0})
    # one copy per moment (the master stacks several copies of the same word)
    seen, uniq = set(), []
    for h in sorted(hits, key=lambda h: h["start"]):
        k = (round(h["start"], 1), h["text"])
        if k not in seen:
            seen.add(k)
            uniq.append(h)
    return {"words": sorted(words, key=lambda w: w["start"]), "hits": uniq, "sounds": sorted(sounds, key=lambda x: x["start"])}


def _fit(text: str, w: int, size: float) -> int:
    """A font size at which the word fits the frame's width (a bold capital is about 0.8 of the size wide)."""
    return max(10, int(min(size, 0.9 * w / (0.8 * max(1, len(text))))))


def _font() -> str | None:
    return next((f for f in FONTS if Path(f).exists()), None)


def _sketch_filters(marks: dict, w: int, h: int, tmp: Path) -> list[str]:
    """drawtext filters (text from files: no escaping) for the words, the shaking impact copies and sound labels."""
    font = _font()
    ff = f"fontfile='{font}':" if font else ""
    out = []
    tmp.mkdir(parents=True, exist_ok=True)

    def tf(name: str, text: str) -> str:
        f = tmp / name
        f.write_text(text.upper())
        return str(f)

    for i, wd in enumerate(marks["words"]):
        out.append(f"drawtext={ff}textfile='{tf(f'w{i}.txt', wd['text'])}':fontsize={_fit(wd['text'], w, h * 0.075)}:fontcolor=white:"
                   f"borderw={max(2, h // 160)}:bordercolor=black:x=(w-tw)/2:y=h*0.62:"
                   f"enable='between(t,{wd['start']:.3f},{wd['end']:.3f})'")
    for i, hit in enumerate(marks["hits"]):
        jit = f"{max(4, w // 40)}*sin(t*95)"
        out.append(f"drawtext={ff}textfile='{tf(f'h{i}.txt', hit['text'])}':fontsize={_fit(hit['text'], w, h * 0.11)}:fontcolor=white@0.85:"
                   f"borderw={max(2, h // 120)}:bordercolor=black:x=(w-tw)/2+{jit}:y=h*0.40+{jit}:"
                   f"enable='between(t,{hit['start']:.3f},{hit['end']:.3f})'")
    shown: list[float] = []   # end times of the labels on each row
    for i, sd in enumerate(marks["sounds"]):
        if sd.get("_mixed"):
            continue
        end = max(sd["end"], sd["start"] + 0.4)
        row = next((r for r, e in enumerate(shown) if e <= sd["start"]), len(shown))
        shown[row:row + 1] = [end]
        out.append(f"drawtext={ff}textfile='{tf(f's{i}.txt', 'Sound: ' + Path(sd['name']).stem)}':fontsize={int(h * 0.03)}:"
                   f"fontcolor=yellow:borderw=2:bordercolor=black:x=w*0.04:y=h*{0.92 - 0.045 * row:.3f}:"
                   f"enable='between(t,{sd['start']:.3f},{max(sd['end'], sd['start'] + 0.4):.3f})'")
    return out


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
           fps: int = 30, sketch: bool = False) -> dict:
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
    marks = sketch_marks(plan, s0, s0 + duration) if sketch else None
    a_src = prod_dir / audio["mediaPath"] if audio else None
    song_in = None
    if a_src is not None and _readable(a_src, ok):
        args += ["-ss", f"{max(0.0, song_start):.3f}", "-t", f"{duration:.3f}", "-i", str(a_src)]
        song_in = n
        n += 1
    mixed = []
    if marks:
        for sd in marks["sounds"]:
            src = prod_dir / sd["mediaPath"] if sd.get("mediaPath") else None
            if src is not None and _readable(src, ok):
                d = max(0.05, sd["end"] - sd["start"])
                args += ["-ss", f"{sd['sourceInSec']:.3f}", "-t", f"{d * sd['speed']:.3f}", "-i", str(src)]
                ms = int(round(sd["start"] * 1000))
                filters.append(f"[{n}:a]atempo={min(2.0, max(0.5, sd['speed']))},adelay={ms}|{ms}[s{n}]")
                mixed.append(f"[s{n}]")
                sd["_mixed"] = True
                n += 1
    vlab = "[v]"
    filters.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0{'[v0]' if marks else '[v]'}")
    if marks:
        draw = _sketch_filters(marks, w, height, out_path.parent / f".{out_path.stem}-text")
        filters.append(f"[v0]{','.join(draw) if draw else 'null'}[v]")
    maps = ["-map", vlab]
    if song_in is not None and mixed:
        filters.append(f"[{song_in}:a]{''.join(mixed)}amix=inputs={1 + len(mixed)}:duration=first:normalize=0[a]")
        maps += ["-map", "[a]"]
    elif song_in is not None:
        maps += ["-map", f"{song_in}:a:0"]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [_bin("ffmpeg"), "-v", "error", "-nostdin", "-y", *args, "-filter_complex", ";".join(filters), *maps,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
           "-t", f"{duration:.3f}", "-movflags", "+faststart", str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if marks:
        import shutil
        shutil.rmtree(out_path.parent / f".{out_path.stem}-text", ignore_errors=True)
    if r.returncode != 0:
        raise MediaError(f"Rough cut failed: {r.stderr.strip()[:400]}")
    return {"path": str(out_path), "cuts": [round(s["start"] - off, 3) for s in segs[1:]],
            "clips": [((s["placement"] or {}).get("name")) for s in segs], "missing": sorted(set(missing)),
            "songAudio": bool(a_src is not None and ok.get(a_src)),
            "marks": ({k: [{kk: vv for kk, vv in x.items() if not kk.startswith("_")} for x in v] for k, v in marks.items()}
                      if marks else None),
            "note": SKETCH_NOTE if sketch else NOTE}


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
