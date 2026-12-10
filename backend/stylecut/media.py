"""Media inspection and decoding through FFmpeg/ffprobe (local binaries)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import numpy as np


class MediaError(RuntimeError):
    pass


def _bin(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise MediaError(f"{name} not found on PATH; install FFmpeg (e.g. `brew install ffmpeg`).")
    return path


def probe(path: str | Path) -> dict:
    """Return normalised metadata: duration, video and audio stream info, VFR flag."""
    out = subprocess.run(
        [_bin("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True)
    if out.returncode != 0:
        raise MediaError(f"ffprobe failed for {path}: {out.stderr.strip()[:300]}")
    info = json.loads(out.stdout)
    result: dict = {"durationSec": None, "video": None, "audio": None, "formatName": info.get("format", {}).get("format_name")}
    try:
        result["durationSec"] = float(info["format"]["duration"])
    except (KeyError, ValueError):
        pass
    for s in info.get("streams", []):
        if s.get("codec_type") == "video" and result["video"] is None and s.get("disposition", {}).get("attached_pic") != 1:
            avg = _rate(s.get("avg_frame_rate"))
            real = _rate(s.get("r_frame_rate"))
            rotation = _rotation(s)
            w, h = int(s.get("width", 0)), int(s.get("height", 0))
            if rotation in (90, 270):
                w, h = h, w
            result["video"] = {
                "width": w, "height": h, "codec": s.get("codec_name", ""),
                "frameRate": round(avg or real or 0.0, 6),
                "variableFrameRate": bool(avg and real and abs(avg - real) > 0.01),
                "rotation": rotation,
            }
        elif s.get("codec_type") == "audio" and result["audio"] is None:
            result["audio"] = {"sampleRate": int(s.get("sample_rate", 0)), "channelCount": int(s.get("channels", 0)),
                               "codec": s.get("codec_name", "")}
    # StyleCut Remote takes: stream 0 = iPhone mic, stream 1 = "Song" (the app's own playback, copied digitally)
    result["audioStreams"] = sum(1 for s in info.get("streams", []) if s.get("codec_type") == "audio")
    return result


def _rate(value: str | None) -> float | None:
    if not value or value in ("0/0", "0"):
        return None
    try:
        return float(Fraction(value))
    except (ValueError, ZeroDivisionError):
        return None


def _rotation(stream: dict) -> int:
    for sd in stream.get("side_data_list", []) or []:
        if "rotation" in sd:
            return int(abs(int(sd["rotation"]))) % 360
    tag = stream.get("tags", {}).get("rotate")
    return int(tag) % 360 if tag else 0


def decode_audio(path: str | Path, sr: int = 22050, mono: bool = True, max_seconds: float | None = None,
                 stream: int = 0) -> np.ndarray:
    """Decode an audio/video file's audio stream `stream` (0 = first) to float32 PCM via FFmpeg."""
    cmd = [_bin("ffmpeg"), "-v", "error", "-nostdin", "-i", str(path), "-map", f"0:a:{int(stream)}", "-vn"]
    if max_seconds:
        cmd += ["-t", str(max_seconds)]
    cmd += ["-ac", "1" if mono else "2", "-ar", str(sr), "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True)
    if out.returncode != 0:
        raise MediaError(f"Could not decode audio from {path}: {out.stderr.decode(errors='ignore').strip()[:300]}")
    data = np.frombuffer(out.stdout, dtype=np.float32)
    if not mono:
        data = data.reshape(-1, 2).T
    if data.size == 0:
        raise MediaError(f"{path} has no decodable audio")
    return data.copy()


def audio_stream_count(path: str | Path) -> int:
    try:
        return int(probe(path).get("audioStreams") or 0)
    except (MediaError, ValueError):
        return 0


def black_frame_check(path: str | Path, seconds: float = 10.0) -> dict:
    """Detect black frames at the start using FFmpeg's blackdetect filter."""
    out = subprocess.run([_bin("ffmpeg"), "-v", "info", "-nostdin", "-t", str(seconds), "-i", str(path),
                          "-vf", "blackdetect=d=0.1:pic_th=0.98", "-an", "-f", "null", "-"], capture_output=True, text=True)
    spans = []
    for line in out.stderr.splitlines():
        if "black_start" in line:
            parts = dict(p.split(":") for p in line.split("]")[-1].split() if ":" in p)
            spans.append({k: float(v) for k, v in parts.items()})
    return {"blackSpans": spans, "decodeOk": out.returncode == 0}


def thumbnail(path: str | Path, out_path: str | Path, at_sec: float = 1.0, width: int = 320) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([_bin("ffmpeg"), "-v", "error", "-nostdin", "-y", "-ss", str(at_sec), "-i", str(path),
                        "-frames:v", "1", "-vf", f"scale={width}:-2", str(out_path)], capture_output=True, text=True)
    if r.returncode != 0:
        raise MediaError(f"Thumbnail failed: {r.stderr.strip()[:300]}")
    return out_path


def ready(path: str | Path) -> dict:
    """Is an export finished? Premiere pauses while writing (seen for 4 s in 27.0), so a file that stopped growing is
    not proof; a movie ffprobe can read (its index written) is."""
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        return {"ready": False, "durationSec": None}
    r = subprocess.run([_bin("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        d = float(r.stdout.strip())
    except ValueError:
        d = None
    return {"ready": r.returncode == 0 and bool(d and d > 0), "durationSec": d}


def shrink(path: str | Path, out_path: str | Path, max_side: int = 1280) -> dict:
    """A phone-sized copy of a full-size export: the long side at most `max_side`, the shape kept (a vertical edit
    stays vertical). Never touches the source. Returns {"path", "width", "height", "bytes"}."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    m = max_side
    vf = (f"scale='if(gte(iw,ih),min({m},iw),-2)':'if(gte(iw,ih),-2,min({m},ih))'")
    r = subprocess.run([_bin("ffmpeg"), "-v", "error", "-nostdin", "-y", "-i", str(path), "-vf", vf,
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out_path)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise MediaError(f"Shrinking the preview failed: {r.stderr.strip()[:300]}")
    pr = subprocess.run([_bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                         "-of", "csv=p=0", str(out_path)], capture_output=True, text=True)
    w, h = (int(x) for x in pr.stdout.strip().split(",")[:2])
    return {"path": str(out_path), "width": w, "height": h, "bytes": out_path.stat().st_size}


def clip(path: str | Path, out_path: str | Path, start_sec: float, duration_sec: float, height: int = 640) -> Path:
    """A short, phone-sized H.264 excerpt (decision previews). Never touches the source."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([_bin("ffmpeg"), "-v", "error", "-nostdin", "-y", "-ss", f"{max(0.0, start_sec):.3f}", "-i", str(path),
                        "-t", f"{duration_sec:.3f}", "-vf", f"scale=-2:{height}", "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "28", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
                        str(out_path)], capture_output=True, text=True)
    if r.returncode != 0:
        raise MediaError(f"Clip failed: {r.stderr.strip()[:300]}")
    return out_path


def audio_clip(path: str | Path, out_path: str | Path, start_sec: float, duration_sec: float, caption: str = "",
               height: int = 640) -> Path:
    """A phone-playable H.264 clip of a song excerpt: a dark frame (with the words StyleCut heard) and the audio."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    w = (height * 9 // 16) // 2 * 2
    safe = re.sub(r"[^A-Za-z0-9 ,.!?'-]", "", caption)[:60].replace("'", "’")
    vf = (f"drawtext=text='{safe}':fontcolor=white:fontsize=22:x=(w-tw)/2:y=(h-th)/2" if safe else "null")
    r = subprocess.run([_bin("ffmpeg"), "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
                        f"color=c=0x15171c:s={w}x{height}:r=30", "-ss", f"{max(0.0, start_sec):.3f}", "-i", str(path),
                        "-t", f"{duration_sec:.3f}", "-map", "0:v", "-map", "1:a", "-vf", vf, "-shortest",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-b:a", "128k", "-movflags", "+faststart", str(out_path)], capture_output=True, text=True)
    if r.returncode != 0 and safe:   # ffmpeg without drawtext (no freetype): the clip without the caption
        return audio_clip(path, out_path, start_sec, duration_sec, "", height)
    if r.returncode != 0:
        raise MediaError(f"Audio clip failed: {r.stderr.strip()[:300]}")
    return out_path
