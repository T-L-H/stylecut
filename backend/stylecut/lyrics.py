"""Lyrics: timing sources, alignment, and lyric-aware text replacement.

Timing sources (best first), all local:
  1. LRC / enhanced LRC files ([mm:ss.xx] line stamps, optional <mm:ss.xx> word stamps)
  2. the user's pasted lyrics aligned to Premiere's on-device transcript of the song
     (Transcript.transcribeClipProjectItem + exportToJSON in the panel)
  3. the transcript alone (low confidence)
Singing is hard for speech-to-text, so alignment tolerates misrecognised words and interpolates
timing for unmatched ones; every line carries a confidence.

Text classification (reference text layer -> what it shows):
  lyric_line   the line being sung at that moment          -> target line at the mapped moment
  lyric_words  a contiguous part of that line               -> same word positions in the target line
  song_title   the reference song's name                     -> target song's name
  static       anything else (artist name, slogans)          -> unchanged
"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata

from . import SCHEMA_VERSION

_TS = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")
_WTS = re.compile(r"<(\d+):(\d+(?:\.\d+)?)>")


def norm_word(w: str) -> str:
    w = unicodedata.normalize("NFKD", w).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9']", "", w).strip("'")


def tokens(text: str) -> list[str]:
    return [t for t in (norm_word(w) for w in text.split()) if t]


# ------------------------------------------------------------------ sources

def parse_lrc(text: str, duration: float | None = None) -> dict:
    lines = []
    for raw in text.splitlines():
        stamps = _TS.findall(raw)
        if not stamps:
            continue
        body = _TS.sub("", raw).strip()
        words = []
        if _WTS.search(body):
            parts = re.split(r"(<\d+:\d+(?:\.\d+)?>)", body)
            t = None
            for p in parts:
                m = _WTS.fullmatch(p)
                if m:
                    t = int(m.group(1)) * 60 + float(m.group(2))
                elif p.strip() and t is not None:
                    for w in p.split():
                        words.append({"text": w, "start": t, "end": None})
            body = _WTS.sub("", body)
            body = re.sub(r"\s+", " ", body).strip()
        for mm, ss in stamps:
            lines.append({"start": int(mm) * 60 + float(ss), "end": None, "text": body,
                          "words": [dict(w) for w in words], "confidence": "high", "source": "lrc"})
    lines = [l for l in sorted(lines, key=lambda l: l["start"]) if l["text"]]
    _close_ends(lines, duration)
    return _doc(lines, "lrc")


def parse_transcript_json(text: str, duration: float | None = None) -> list[dict]:
    """Collect timed words from Premiere's transcript JSON. The exact schema is not documented in the
    API types, so this accepts any nesting of objects that carry a word/text plus start (+end|duration),
    in seconds or ticks/milliseconds (heuristically detected). Validate on a real export."""
    data = json.loads(text) if isinstance(text, str) else text
    found = []

    def walk(o):
        if isinstance(o, dict):
            word = o.get("text", o.get("word", o.get("value")))
            start = o.get("start", o.get("startTime", o.get("offset")))
            if isinstance(word, str) and isinstance(start, (int, float)) and len(word.split()) == 1:
                end = o.get("end", o.get("endTime"))
                dur = o.get("duration")
                if end is None and isinstance(dur, (int, float)):
                    end = start + dur
                found.append({"text": word, "start": float(start), "end": float(end) if end is not None else None,
                              "confidence": o.get("confidence")})
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(data)
    if not found:
        return []
    found_scale = _time_scale(found, duration)
    for w in found:
        w["start"] = round(w["start"] * found_scale, 6)
        if w["end"] is not None:
            w["end"] = round(w["end"] * found_scale, 6)
    found.sort(key=lambda w: w["start"])
    return found


def _time_scale(words: list[dict], duration: float | None) -> float:
    """Seconds, milliseconds or Premiere ticks? With the song duration: the largest unit whose values fit
    the song. Without it: typical sung-word length (~0.1-2 s) decides."""
    mx = max(w["start"] for w in words)
    if duration:
        for scale in (1.0, 1 / 1000, 1 / 254016000000):
            if mx * scale <= duration * 1.2:
                return scale
    if mx > 254016000000 / 10:
        return 1 / 254016000000
    lens = sorted((w["end"] - w["start"]) for w in words if w["end"] is not None and w["end"] > w["start"])
    typical = lens[len(lens) // 2] if lens else None
    return 1 / 1000 if (typical and typical > 20) or mx > 20000 else 1.0


def align(lyrics_text: str, words: list[dict], duration: float | None = None) -> dict:
    """Align the user's lyric lines to transcript words (difflib on normalised tokens).
    Matched words get transcript times; unmatched get interpolated times; line confidence reflects
    the share of matched words."""
    lines_text = [l.strip() for l in lyrics_text.splitlines() if l.strip() and not l.strip().startswith("[")]
    lyric_tokens, owner = [], []
    for i, l in enumerate(lines_text):
        for t in l.split():
            if norm_word(t):
                lyric_tokens.append(t)
                owner.append(i)
    tw = [norm_word(w["text"]) for w in words]
    sm = difflib.SequenceMatcher(a=[norm_word(t) for t in lyric_tokens], b=tw, autojunk=False)
    times: list[float | None] = [None] * len(lyric_tokens)
    matched = [False] * len(lyric_tokens)
    for op, a1, a2, b1, b2 in sm.get_opcodes():
        if op == "equal":
            for k in range(a2 - a1):
                times[a1 + k] = words[b1 + k]["start"]
                matched[a1 + k] = True
        elif op == "replace":
            # misheard words: same position in both sequences -> take the transcript word's time
            for k in range(a2 - a1):
                j = b1 + min(b2 - b1 - 1, int(k * (b2 - b1) / (a2 - a1)))
                times[a1 + k] = words[j]["start"]
        # "delete": lyric words the transcript missed entirely -> filled below, close to neighbours
    times = _fill_missing(times, duration or (words[-1]["start"] + 2 if words else 0))
    lines = []
    for i, text in enumerate(lines_text):
        idx = [k for k, o in enumerate(owner) if o == i]
        if not idx:
            continue
        share = sum(matched[k] for k in idx) / len(idx)
        lines.append({"start": times[idx[0]], "end": None, "text": text,
                      "words": [{"text": lyric_tokens[k], "start": times[k], "end": None, "matched": matched[k]} for k in idx],
                      "confidence": "high" if share >= 0.8 else "medium" if share >= 0.5 else "low",
                      "source": "aligned_transcript"})
    _close_ends(lines, duration)
    doc = _doc(lines, "aligned_transcript")
    doc["matchedShare"] = round(sum(matched) / max(1, len(matched)), 3)
    return doc


def from_transcript_only(words: list[dict], duration: float | None = None, gap: float = 0.9) -> dict:
    """No lyrics supplied: group transcript words into lines at pauses. Low confidence."""
    lines, cur = [], []
    for w in words:
        if cur and w["start"] - (cur[-1]["end"] or cur[-1]["start"]) > gap:
            lines.append(cur)
            cur = []
        cur.append(w)
    if cur:
        lines.append(cur)
    out = [{"start": l[0]["start"], "end": None, "text": " ".join(w["text"] for w in l),
            "words": [{"text": w["text"], "start": w["start"], "end": w["end"]} for w in l],
            "confidence": "low", "source": "transcript"} for l in lines]
    _close_ends(out, duration)
    return _doc(out, "transcript")


def _fill_missing(times: list[float | None], end: float, step: float = 0.3) -> list[float]:
    """Unknown word times: interpolate inside short gaps; next to a long gap (instrumental), sit
    `step` seconds per word against the nearest known word instead of drifting into the gap."""
    out = list(times)
    n = len(out)
    i = 0
    while i < n:
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < n and out[j] is None:
            j += 1
        prev = out[i - 1] if i > 0 else None
        nxt = out[j] if j < n else None
        count = j - i
        for k in range(count):
            if prev is not None and nxt is not None and nxt - prev <= step * (count + 1) * 2:
                out[i + k] = prev + (nxt - prev) * (k + 1) / (count + 1)
            elif nxt is not None:
                out[i + k] = max(prev if prev is not None else 0.0, nxt - step * (count - k))
            elif prev is not None:
                out[i + k] = min(end, prev + step * (k + 1))
            else:
                out[i + k] = end * (i + k) / max(1, n)
        i = j
    return out


def _interpolate(times: list[float | None], end: float) -> list[float]:
    n = len(times)
    known = [i for i, t in enumerate(times) if t is not None]
    if not known:
        return [end * i / max(1, n) for i in range(n)]
    out = list(times)
    for i in range(n):
        if out[i] is not None:
            continue
        prev = max((k for k in known if k < i), default=None)
        nxt = min((k for k in known if k > i), default=None)
        if prev is not None and nxt is not None:
            out[i] = times[prev] + (times[nxt] - times[prev]) * (i - prev) / (nxt - prev)
        elif prev is not None:
            out[i] = times[prev] + 0.3 * (i - prev)
        else:
            out[i] = max(0.0, times[nxt] - 0.3 * (nxt - i))
    return out


def _close_ends(lines: list[dict], duration: float | None) -> None:
    for i, l in enumerate(lines):
        nxt = lines[i + 1]["start"] if i + 1 < len(lines) else (duration if duration else l["start"] + 4.0)
        l["end"] = round(min(nxt, l["start"] + 8.0), 4) if l.get("end") is None else l["end"]
        l["start"] = round(l["start"], 4)
        ws = l.get("words") or []
        for j, w in enumerate(ws):
            if w.get("end") is None:
                w["end"] = ws[j + 1]["start"] if j + 1 < len(ws) else l["end"]
            w["start"], w["end"] = round(w["start"], 4), round(w["end"], 4)


def _doc(lines: list[dict], source: str) -> dict:
    return {"schemaVersion": SCHEMA_VERSION, "source": source, "lines": lines}


# ------------------------------------------------------------------ lookups

def line_at(lyrics: dict | None, t: float, tolerance: float = 0.35) -> tuple[int, dict] | tuple[None, None]:
    """Line being sung at song time t (or starting within `tolerance` after it)."""
    if not lyrics:
        return None, None
    for i, l in enumerate(lyrics["lines"]):
        if l["start"] - tolerance <= t < l["end"]:
            return i, l
    return None, None


# ------------------------------------------------------------------ classification & replacement

def classify(text: str, song_t: float, lyrics: dict | None, song_name: str | None) -> dict:
    """What does a reference text layer show? Returns a TextRole dict."""
    tt = tokens(text)
    if song_name and tt and tt == tokens(song_name):
        return {"kind": "song_title", "original": text}
    i, line = line_at(lyrics, song_t)
    if line is not None and tt:
        lt = tokens(line["text"])
        r = difflib.SequenceMatcher(a=tt, b=lt).ratio()
        if r >= 0.85 and abs(len(tt) - len(lt)) <= 1:
            synced = abs(song_t - line["start"]) <= 0.35
            return {"kind": "lyric_line", "original": text, "lineIndex": i, "lyricSynced": synced,
                    "allCaps": text.isupper(), "match": round(r, 3)}
        # contiguous span of the line (e.g. a single emphasised word). Words read off the screen (StyleCut Bridge) and
        # the transcript rarely agree letter for letter ("ROCK WIT U" / "rock with you"): a word matches when it is
        # close enough.
        def same(a, b):
            return a == b or (min(len(a), len(b)) >= 3 and difflib.SequenceMatcher(a=a, b=b).ratio() >= 0.75) \
                or (len(a) <= 2 and len(b) >= 2 and b.startswith(a))
        for start in range(len(lt)):
            span = lt[start:start + len(tt)]
            if len(span) == len(tt) and all(same(a, b) for a, b in zip(tt, span)):
                return {"kind": "lyric_words", "original": text, "lineIndex": i, "wordStart": start, "wordCount": len(tt),
                        "fromEnd": len(lt) - (start + len(tt)), "allCaps": text.isupper(),
                        "lyricSynced": bool(line.get("words")) and abs(song_t - line["words"][start]["start"]) <= 0.35}
    return {"kind": "static", "original": text}


def replacement(role: dict, mapped_t: float, tgt_lyrics: dict | None, tgt_song_name: str,
                window: tuple[float, float] | None = None) -> dict:
    """New text for a target song. Returns {text, start?, end?, confidence, note}."""
    kind = role["kind"]
    if kind == "static":
        return {"text": role["original"], "confidence": "high", "note": "unchanged"}
    if kind == "song_title":
        t = tgt_song_name.upper() if role["original"].isupper() else tgt_song_name
        return {"text": t, "confidence": "high", "note": "target song title"}
    if not tgt_lyrics:
        return {"text": role["original"], "confidence": "manual_review",
                "note": "target song has no lyrics: kept reference text, replace it by hand"}
    i, line = line_at(tgt_lyrics, mapped_t, tolerance=0.6)
    if line is None and window:
        # nearest line starting inside the slot window
        cands = [l for l in tgt_lyrics["lines"] if window[0] - 0.6 <= l["start"] < window[1]]
        line = cands[0] if cands else None
    if line is None:
        return {"text": "", "confidence": "manual_review", "note": "no lyric sung at this point of the target song"}
    caps = (lambda s: s.upper()) if role.get("allCaps") else (lambda s: s)
    conf = line.get("confidence", "medium")
    if kind == "lyric_line":
        out = {"text": caps(line["text"]), "confidence": conf, "note": "target lyric line"}
        if role.get("lyricSynced"):
            out.update(start=line["start"], end=line["end"])
        return out
    words = line["text"].split()
    n = role.get("wordCount", 1)
    # keep position relative to the nearer end of the line (e.g. "last word" stays the last word)
    if role.get("fromEnd", 0) < role.get("wordStart", 0):
        s = max(0, len(words) - role.get("fromEnd", 0) - n)
    else:
        s = min(role.get("wordStart", 0), max(0, len(words) - n))
    span = words[s:s + n]
    out = {"text": caps(" ".join(span)), "confidence": conf, "note": f"words {s + 1}-{s + len(span)} of the target line"}
    lw = line.get("words") or []
    if role.get("lyricSynced") and len(lw) == len(words) and span:
        out.update(start=lw[s]["start"], end=lw[s + len(span) - 1]["end"])
    return out


# ------------------------------------------------------------------ word timing from the vocal stem

def refine_words(doc: dict, onsets: list[float], *, tol: float = 0.12) -> dict:
    """Word-level timing from where the singer actually starts each sound (rhythm.vocal_onsets on the vocal stem).
      * words that have a time (LRC word stamps, Premiere's transcript) move to the vocal onset within `tol`;
      * lines without word times get one word per onset inside the line, in order (spread evenly when the line has
        fewer onsets than words).
    Measurements only: which words get on-screen treatment stays the creator's decision. Returns a new doc with
    `wordTiming` saying how many words moved / were placed."""
    import bisect
    on = sorted(float(t) for t in onsets)
    out = json.loads(json.dumps(doc))
    moved = placed = 0

    def near(t):
        i = bisect.bisect_left(on, t)
        c = [on[j] for j in (i - 1, i) if 0 <= j < len(on)]
        best = min(c, key=lambda x: abs(x - t)) if c else None
        return best if best is not None and abs(best - t) <= tol else None

    for li, l in enumerate(out["lines"]):
        texts = l["text"].split()
        ws = l.get("words") or []
        if ws and len(ws) == len(texts):
            prev = l["start"] - tol
            for w in ws:
                n = near(w["start"])
                if n is not None and n > prev:
                    moved += abs(n - w["start"]) > 1e-3
                    w["start"] = round(n, 4)
                prev = w["start"]
        elif texts:
            inside = [t for t in on if l["start"] - tol <= t < l["end"]]
            if len(inside) >= len(texts):
                # first onset per word: the words take the earliest onsets in order, the extras are held notes
                step = len(inside) / len(texts)
                starts = [inside[int(k * step)] for k in range(len(texts))]
            else:
                starts = [l["start"] + k * (l["end"] - l["start"]) / len(texts) for k in range(len(texts))]
            l["words"] = [{"text": t, "start": round(s, 4), "end": None, "placedBy": "vocal onsets"}
                          for t, s in zip(texts, starts)]
            placed += len(texts)
        for j, w in enumerate(l.get("words") or []):
            nxt = l["words"][j + 1]["start"] if j + 1 < len(l["words"]) else l["end"]
            w["end"] = round(max(w["start"] + 0.05, nxt), 4)
    out["wordTiming"] = {"source": "vocal stem onsets", "moved": moved, "placed": placed}
    return out


# ------------------------------------------------------------------ on-device transcription (Whisper on the vocals)

UNSURE_WORD = 0.5     # a word Whisper is less sure of than this makes its line "unsure"
SURE_LINE = 0.85      # mean word probability for a "high" line


def from_whisper(result: dict, duration: float | None = None) -> dict:
    """Lyrics from mlx-whisper output (segments with word timestamps and probabilities). Each line keeps the words
    StyleCut was unsure of, so the phone can ask the creator to type the right words for just those lines."""
    lines = []
    for s in result.get("segments") or []:
        ws = [w for w in (s.get("words") or []) if str(w.get("word", "")).strip()]
        text = " ".join(str(w["word"]).strip() for w in ws) if ws else str(s.get("text", "")).strip()
        if not text:
            continue
        probs = [float(w.get("probability", 0.0)) for w in ws]
        mean = sum(probs) / len(probs) if probs else 0.0
        unsure = [i for i, p in enumerate(probs) if p < UNSURE_WORD]
        conf = "high" if mean >= SURE_LINE and not unsure else "medium" if mean >= 0.7 and len(unsure) <= 1 else "low"
        lines.append({"start": round(float(ws[0]["start"] if ws else s["start"]), 3), "end": None, "text": text,
                      "words": [{"text": str(w["word"]).strip(), "start": round(float(w["start"]), 3),
                                 "end": round(float(w["end"]), 3), "probability": round(float(w.get("probability", 0)), 3)}
                                for w in ws],
                      "confidence": conf, "unsureWords": unsure, "source": "transcript"})
    lines.sort(key=lambda l: l["start"])
    _close_ends(lines, duration)
    doc = _doc(lines, "transcript")
    doc["transcriber"] = "whisper"
    return doc


def fix_line(doc: dict, index: int, text: str) -> dict:
    """The creator typed the right words for one line: keep its timing, spread the new words over the old word times
    (by position), and mark it as theirs."""
    line = doc["lines"][index]
    new = text.split()
    if not new:
        raise ValueError("Type the words of the line")
    old = line.get("words") or []
    s, e = line["start"], line.get("end") or (line["start"] + 2.0)
    words = []
    for i, w in enumerate(new):
        if old:
            src = old[min(len(old) - 1, round(i * (len(old) - 1) / max(1, len(new) - 1)))] if len(new) > 1 else old[0]
            ws = src["start"] if len(new) <= len(old) or i == 0 else s + (e - s) * i / len(new)
        else:
            ws = s + (e - s) * i / len(new)
        words.append({"text": w, "start": round(ws, 3), "end": None})
    for a, b in zip(words, words[1:]):
        b["start"] = max(b["start"], a["start"] + 0.01)
        a["end"] = b["start"]
    words[-1]["end"] = e
    line.update(text=" ".join(new), words=words, confidence="high", source="user", unsureWords=[])
    return doc
