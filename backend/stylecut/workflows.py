"""File-based workflows used by the job server. Each takes paths, reads and writes
the production folder, and returns a JSON-serialisable result.

Production folder layout (generated, never hard-coded sizes):
  Production.json
  Songs/<Song>/Audio, Songs/<Song>/<Angle>/...
  Shared/<category>/...
  Metadata/MusicAnalysis/<songId>.json
  Metadata/LearningSessions/<sessionId>/{session.json, events.jsonl, bookmarks.jsonl, snapshots/*.json, analysis.json}
  Metadata/Blueprints/<blueprintId>/v<N>.json
  Metadata/StyleProfiles/<profileId>/v<N>.json
  Metadata/Techniques.json
  Metadata/Plans/<planId>.json
  Metadata/DecisionRecord.json, Metadata/Interpretation.json
StyleCut root (two levels above a production): Profile/EditorProfile.json (preferences.py), .backend/ai.json
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import blueprint as bp
from . import calibration, capture, learning, lyrics, mapping, media, music, plan, rhythm, sync, techniques, video
from .production import Production
from .util import atomic_write_json, new_id, now_iso, read_json, sha256_file


class Cancelled(Exception):
    pass


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def _abs(prod_dir: Path, rel: str | None) -> Path | None:
    return (prod_dir / rel) if rel else None


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            # a crash can leave a torn last line; keep everything before it
            continue
    return out


def _latest(folder: Path) -> tuple[dict | None, Path | None]:
    if not folder.exists():
        return None, None
    files = sorted(folder.glob("v*.json"), key=lambda p: int(p.stem[1:]))
    return (read_json(files[-1]), files[-1]) if files else (None, None)


# ------------------------------------------------------------------ media

def probe_media(params, progress=None, cancel=None):
    return media.probe(params["path"])


def hash_file(params, progress=None, cancel=None):
    return {"sha256": sha256_file(params["path"], progress=progress)}


# ------------------------------------------------------------------ music

def analyze_music(params, progress=None, cancel=None):
    """params: productionDir, songId [, force]. Caches by audio hash."""
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    song = prod.song(params["songId"])
    asset = prod.asset_or_none(song.get("audioAssetId"))
    if not asset or not asset.get("relativePath"):
        raise ValueError(f"Song '{song['name']}' has no transferred audio file")
    audio_path = prod_dir / asset["relativePath"]
    out_path = prod_dir / "Metadata" / "MusicAnalysis" / f"{song['songId']}.json"
    digest = sha256_file(audio_path)
    if out_path.exists() and not params.get("force"):
        cached = read_json(out_path)
        if cached.get("audioSha256") == digest and cached.get("analysisVersion") == music.ANALYSIS_VERSION:
            return {"path": str(out_path), "cached": True, "analysis": cached}
    _check(cancel)
    y = media.decode_audio(audio_path, sr=music.DEFAULT_SR)
    stems_dir = prod_dir / "Metadata" / "Stems" / song["songId"]
    rh = rhythm.analyze(y, music.DEFAULT_SR, audio_path, stems_dir, digest,
                        progress=(lambda v: progress(0.6 * v)) if progress else None, cancel=cancel)
    _check(cancel)
    result = music.analyze(y, music.DEFAULT_SR, progress=(lambda v: progress(0.6 + 0.4 * v)) if progress else None,
                           rhythm=rh)
    result["audioSha256"] = digest
    if out_path.exists():  # keep user corrections across re-analysis
        old = read_json(out_path)
        if old.get("manualCorrections"):
            result = music.apply_corrections(result, old["manualCorrections"])
    atomic_write_json(out_path, result)
    song["durationSec"] = result["durationSec"]
    song["bpm"] = result["tempoBpm"]
    prod.save(prod_dir)
    lyr_doc = load_lyrics(prod_dir, song["songId"])
    if lyr_doc and not lyr_doc.get("wordTiming"):
        try:
            atomic_write_json(prod_dir / "Metadata" / "Lyrics" / f"{song['songId']}.json",
                              _word_timing(prod_dir, song["songId"], lyr_doc))
        except Exception:  # noqa: BLE001  word timing is a refinement; the song analysis stands without it
            pass
    return {"path": str(out_path), "cached": False, "analysis": result}


def correct_music(params, progress=None, cancel=None):
    prod_dir = Path(params["productionDir"])
    path = prod_dir / "Metadata" / "MusicAnalysis" / f"{params['songId']}.json"
    a = music.apply_corrections(read_json(path), params["corrections"])
    atomic_write_json(path, a)
    return {"path": str(path), "analysis": a}


def load_lyrics(prod_dir: Path, song_id: str) -> dict | None:
    p = prod_dir / "Metadata" / "Lyrics" / f"{song_id}.json"
    return read_json(p) if p.exists() else None


def set_lyrics(params, progress=None, cancel=None):
    """params: productionDir, songId and one of:
      lrc (LRC text) | lyricsText + transcriptJson (align) | transcriptJson (transcript only) | lines (edited list)
    """
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    song = prod.song(params["songId"])
    dur = song.get("durationSec")
    if params.get("lines") is not None:
        doc = {"schemaVersion": 1, "source": "user", "lines": params["lines"]}
        for l in doc["lines"]:
            l.setdefault("confidence", "high")
            l.setdefault("words", [])
        lyrics._close_ends(doc["lines"], dur)
    elif params.get("lrc"):
        doc = lyrics.parse_lrc(params["lrc"], dur)
    elif params.get("transcriptJson"):
        words = lyrics.parse_transcript_json(params["transcriptJson"], dur)
        if not words:
            # Live 27.0: a track without recognisable singing exports {"language":"und-zz","segments":[]}.
            # Never replace existing lyric timing with guesses in that case.
            raise ValueError("Premiere's transcript found no words in this song (no recognisable vocals). "
                             "Existing lyrics were kept; import an .lrc file to time them instead.")
        doc = (lyrics.align(params["lyricsText"], words, dur) if params.get("lyricsText")
               else lyrics.from_transcript_only(words, dur))
    else:
        raise ValueError("Provide lrc, lyricsText + transcriptJson, transcriptJson, or lines")
    if not doc["lines"]:
        raise ValueError("No timed lyric lines could be read")
    doc = _word_timing(prod_dir, song["songId"], doc)
    out = prod_dir / "Metadata" / "Lyrics" / f"{song['songId']}.json"
    atomic_write_json(out, doc)
    low = sum(1 for l in doc["lines"] if l.get("confidence") == "low")
    return {"path": str(out), "lines": len(doc["lines"]), "lowConfidenceLines": low, "source": doc["source"]}


def _word_timing(prod_dir: Path, song_id: str, doc: dict) -> dict:
    """Words lined up with the singing on the vocal stem, when song analysis has separated it (rhythm.py)."""
    v = rhythm.cached_vocals(prod_dir / "Metadata" / "Stems" / song_id)
    if v is None:
        return doc
    return lyrics.refine_words(doc, rhythm.vocal_onsets(v))


def load_music(prod_dir: Path, song_id: str) -> dict | None:
    p = prod_dir / "Metadata" / "MusicAnalysis" / f"{song_id}.json"
    return read_json(p) if p.exists() else None


# ------------------------------------------------------------------ video

def analyze_video(params, progress=None, cancel=None):
    """params: productionDir, assetIds? (default: every verified performance/shared asset) [, force].
    Cached per asset in Metadata/VideoAnalysis/<assetId>.json (keyed by sha256)."""
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    ids = params.get("assetIds") or [a["assetId"] for a in prod.assets if a["kind"] in ("performance", "shared")
                                      and a.get("relativePath") and a.get("transferState") in ("verified", "imported_manually")]
    out, errors = {}, []
    for n, aid in enumerate(ids):
        _check(cancel)
        a = prod.asset(aid)
        path = prod_dir / (a.get("relativePath") or "")
        cache = prod_dir / "Metadata" / "VideoAnalysis" / f"{aid}.json"
        if cache.exists() and not params.get("force"):
            c = read_json(cache)
            if c.get("assetSha256") == a.get("sha256"):
                out[aid] = c
                continue
        try:
            res = video.analyze(path)
            res["assetSha256"] = a.get("sha256")
            atomic_write_json(cache, res)
            out[aid] = res
        except Exception as e:
            errors.append({"assetId": aid, "error": str(e)})
        if progress:
            progress((n + 1) / max(1, len(ids)))
    return {"analyzed": len(out), "errors": errors,
            "summary": {aid: {"subject": r["subject"], "sceneCuts": len(r["sceneCuts"]), "blackSpans": len(r["blackSpans"]),
                              "decodeErrors": r["decodeErrors"]} for aid, r in out.items()}}


def load_video_analysis(prod_dir: Path, asset_id: str | None) -> dict | None:
    if not asset_id:
        return None
    p = prod_dir / "Metadata" / "VideoAnalysis" / f"{asset_id}.json"
    return read_json(p) if p.exists() else None


# ------------------------------------------------------------------ sync

def sync_take(params, progress=None, cancel=None):
    """params: productionDir, takeId [, manualOffsetSec]. Writes the decision into the take's sync metadata."""
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    take = prod.take(params["takeId"])
    s = take.setdefault("sync", {})
    if "manualOffsetSec" in params:
        s["manualOffsetSec"] = params["manualOffsetSec"]
    cal_note = _apply_route_calibration(prod_dir, s)
    song = prod.song(take["songId"])
    song_asset = prod.asset_or_none(song.get("audioAssetId"))
    take_asset = prod.asset_or_none(take.get("assetId"))
    estimate = None
    song_track = None
    errors = []
    if song_asset and song_asset.get("relativePath") and take_asset and take_asset.get("relativePath"):
        try:
            if progress:
                progress(0.1)
            y_song = media.decode_audio(prod_dir / song_asset["relativePath"], sr=sync.SR)
            _check(cancel)
            y_mic = media.decode_audio(prod_dir / take_asset["relativePath"], sr=sync.SR)
            _check(cancel)
            if progress:
                progress(0.4)
            prior = sync.metadata_offset(s)
            estimate = sync.estimate_offset(y_song, y_mic, sync.SR, prior_offset=prior,
                                            search_radius=1.5 if prior is not None else None)
            take_path = prod_dir / take_asset["relativePath"]
            if not take_asset.get("durationSec"):   # the plan checks a clip fits inside the part of the song recorded
                take_asset["durationSec"] = media.probe(take_path).get("durationSec")
            if media.audio_stream_count(take_path) >= 2:
                y_track = media.decode_audio(take_path, sr=sync.SR, stream=1)
                _check(cancel)
                song_track = sync.estimate_offset(y_song, y_track, sync.SR)
        except media.MediaError as e:
            errors.append(str(e))
    else:
        errors.append("song audio or take video not transferred yet")
    decision = sync.decide(s, estimate, song_track=song_track)
    s["measured"] = estimate
    s["songTrack"] = song_track
    s["metadataOffsetSec"] = decision.get("metadataOffsetSec")
    s["appliedOffsetSec"] = decision["appliedOffsetSec"]
    s["appliedSource"] = decision["appliedSource"]
    s["decision"] = {k: v for k, v in decision.items() if k not in ("appliedOffsetSec", "appliedSource")}
    s["decidedAt"] = now_iso()
    prod.save(prod_dir)
    return {"takeId": take["takeId"], "decision": decision, "estimate": estimate, "errors": errors,
            "calibration": cal_note}


def _route_key(sync_meta: dict) -> str | None:
    r = sync_meta.get("audioRoute") or {}
    if not r.get("outputPortName"):
        return None
    return f"{r.get('outputPortType', '')}|{r['outputPortName']}"


def _apply_route_calibration(prod_dir: Path, sync_meta: dict) -> str | None:
    """Fill calibrationLatencySec from a clap calibration of the same output route, if the take has none."""
    if sync_meta.get("calibrationLatencySec") is not None:
        return None
    key = _route_key(sync_meta)
    path = prod_dir / "Metadata" / "Calibration.json"
    if not key or not path.exists():
        return None
    cal = read_json(path).get("routes", {}).get(key)
    if not cal or cal.get("calibrationLatencySec") is None:
        return None
    sync_meta["calibrationLatencySec"] = cal["calibrationLatencySec"]
    sync_meta["calibrationSource"] = {"route": key, "measuredAt": cal.get("measuredAt"), "confidence": cal.get("confidence")}
    return f"applied clap calibration for {key}"


def calibrate_from_take(params, progress=None, cancel=None):
    """params: productionDir, takeId [, clickPeriodSec=1.0, clickOffsetSec=0, anticipationBiasSec=0].
    The take must be a clap-along recording to a click track. Stores the result per output route."""
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    take = prod.take(params["takeId"])
    a = prod.asset(take["assetId"])
    y = media.decode_audio(prod_dir / a["relativePath"], sr=calibration.SR)
    res = calibration.calibrate(y, take.get("sync") or {}, click_period=float(params.get("clickPeriodSec", 1.0)),
                                click_offset=float(params.get("clickOffsetSec", 0.0)),
                                anticipation_bias=float(params.get("anticipationBiasSec", 0.0)))
    key = _route_key(take.get("sync") or {})
    if key and res.get("calibrationLatencySec") is not None:
        path = prod_dir / "Metadata" / "Calibration.json"
        doc = read_json(path) if path.exists() else {"routes": {}}
        doc["routes"][key] = {**res, "measuredAt": now_iso(), "takeId": take["takeId"]}
        atomic_write_json(path, doc)
    take["notes"] = (take.get("notes") or "") + " [calibration take]"
    take["status"] = "rejected" if take.get("status") != "rejected" else take["status"]  # never used as footage
    prod.save(prod_dir)
    return {"route": key, **res}


# ------------------------------------------------------------------ learning session

def session_dir(prod_dir: Path, session_id: str) -> Path:
    return prod_dir / "Metadata" / "LearningSessions" / session_id


def analyze_session(params, progress=None, cancel=None):
    """params: productionDir, sessionId"""
    prod_dir = Path(params["productionDir"])
    sdir = session_dir(prod_dir, params["sessionId"])
    session = read_json(sdir / "session.json")
    snaps = []
    for p in sorted((sdir / "snapshots").glob("*.json")):
        try:
            snaps.append(read_json(p))
        except json.JSONDecodeError:
            continue  # torn write from a crash: skip, reported via count
    events = _read_jsonl(sdir / "events.jsonl")
    bookmarks = _read_jsonl(sdir / "bookmarks.jsonl")
    _check(cancel)
    result = learning.analyze_session(session, snaps, events, bookmarks)
    # HOW each change was made, from StyleCut Bridge's screen + input capture (phase 19), when the session has one
    ref_snaps = result.pop("snapshotsWithRefs", None) or snaps
    cap = capture.analyze(sdir / "capture", result["history"], ref_snaps, events, session.get("referenceSequenceId"))
    if cap:
        result["capture"] = cap
        result["summary"]["capture"] = cap["summary"]
    atomic_write_json(sdir / "analysis.json", result)
    return {"path": str(sdir / "analysis.json"), "summary": result["summary"], "warnings": result["warnings"]}


# ------------------------------------------------------------------ reference analysis

def analyze_reference(params, progress=None, cancel=None):
    """params: productionDir, songId, and either sessionId (uses the session's final snapshot)
    or snapshotPath (a one-off snapshot taken by the panel), plus sequenceId."""
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    song_id = params["songId"]
    analysis = None
    snap = None
    if params.get("sessionId"):
        ap = session_dir(prod_dir, params["sessionId"]) / "analysis.json"
        if not ap.exists():
            analyze_session({"productionDir": str(prod_dir), "sessionId": params["sessionId"]})
        analysis = read_json(ap)
        final_seq = analysis.get("finalSequence")
        if params.get("snapshotPath"):
            snap = read_json(params["snapshotPath"])
            final_seq = _pick_seq(snap, params.get("sequenceId")) or final_seq
            # carry refs from the session so experiments line up with clips
            if analysis.get("finalSequence"):
                from .snapshot import match
                match(analysis["finalSequence"], final_seq)
    else:
        snap = read_json(params["snapshotPath"])
        final_seq = _pick_seq(snap, params.get("sequenceId"))
        from .snapshot import assign_refs
        assign_refs(final_seq)
    if final_seq is None:
        raise ValueError("Reference sequence not found in snapshot")
    music_a = load_music(prod_dir, song_id)
    # Transitions and Object Masks the API cannot read come from the saved project file (prproj.py).
    project_file, pf_warning = None, None
    if params.get("projectPath"):
        try:
            from .prproj import read_project
            project_file = read_project(params["projectPath"])
        except Exception as e:  # unreadable file: analysis goes on without it
            pf_warning = f"The project file could not be read ({e}); transitions and Object Masks are not copied."
    meta = prod_dir / "Metadata"
    tech_path = meta / "Techniques.json"
    existing = read_json(tech_path)["techniques"] if tech_path.exists() else []
    tech = techniques.extract(final_seq, session_analysis=analysis, existing=existing,
                              explicit_intrinsic=params.get("intrinsicMatchNames"))
    atomic_write_json(tech_path, {"techniques": tech["techniques"], "updatedAt": now_iso()})
    prev_bp, _ = _latest(meta / "Blueprints" / params["blueprintId"]) if params.get("blueprintId") else (None, None)
    blue = bp.build_blueprint(final_seq, prod, song_id, music_a, previous=prev_bp,
                              explicit_intrinsic=params.get("intrinsicMatchNames"),
                              masked_clips=(analysis or {}).get("objectMaskedClips"),
                              recipes=((analysis or {}).get("capture") or {}).get("recipes"),
                              ref_lyrics=load_lyrics(prod_dir, song_id),
                              reused_items=params.get("reusedItems"),
                              nested={s["sequenceId"]: s for s in (snap or {}).get("sequences", [])
                                      if s.get("sequenceId") != final_seq.get("sequenceId")},
                              project_file=project_file)
    if pf_warning:
        blue["warnings"].append(pf_warning)
    n_text = sum(1 for s in blue["slots"] if s["role"] == "text")
    lyric_text = sum(1 for s in blue["slots"] if s.get("text") and s["text"]["kind"].startswith("lyric"))
    if n_text and load_lyrics(prod_dir, song_id) is None:
        blue["warnings"].append(f"{n_text} text layer(s) found but the reference song has no lyrics; add lyrics so "
                                "StyleCut can tell which text follows the song.")
    elif n_text:
        unread = sum(1 for s in blue["slots"] if s["role"] == "text" and (s.get("text") or {}).get("readable") is False)
        blue["warnings"].append(f"{n_text} text layer(s): {lyric_text} follow the lyrics, "
                                f"{n_text - lyric_text - unread} are fixed or the title"
                                + (f", {unread} can't be read through Premiere's API (their words are read off the "
                                   "screen when making the other songs)" if unread else "") + ".")
    blue["warnings"] = tech["warnings"] + blue["warnings"]
    bp_path = meta / "Blueprints" / blue["blueprintId"] / f"v{blue['version']}.json"
    atomic_write_json(bp_path, blue)
    prev_prof, _ = _latest(meta / "StyleProfiles" / params["profileId"]) if params.get("profileId") else (None, None)
    prof = bp.build_style_profile(blue, music_a, session_analysis=analysis, techniques=tech["techniques"],
                                  previous=prev_prof)
    prof_path = meta / "StyleProfiles" / prof["profileId"] / f"v{prof['version']}.json"
    atomic_write_json(prof_path, prof)
    song = prod.song(song_id)
    song["referenceStatus"] = "reference"
    prod.save(prod_dir)
    record_path = write_decision_record(prod_dir, prod, blue, music_a)
    return {"blueprintPath": str(bp_path), "profilePath": str(prof_path), "techniquesPath": str(tech_path),
            "decisionRecordPath": str(record_path),
            "blueprintId": blue["blueprintId"], "profileId": prof["profileId"], "warnings": blue["warnings"],
            "unsupported": blue["unsupported"], "metrics": prof["metrics"]}


def _pick_seq(snap: dict, seq_id: str | None) -> dict | None:
    seqs = snap.get("sequences", [])
    if seq_id:
        return next((s for s in seqs if s["sequenceId"] == seq_id), None)
    return seqs[0] if seqs else None


def update_technique(params, progress=None, cancel=None):
    """params: productionDir, techniqueId, changes{name, description, userApproved, rejected, favorite}"""
    path = Path(params["productionDir"]) / "Metadata" / "Techniques.json"
    doc = read_json(path)
    allowed = {"name", "description", "userApproved", "rejected", "favorite"}
    for t in doc["techniques"]:
        if t["techniqueId"] == params["techniqueId"]:
            t.update({k: v for k, v in params["changes"].items() if k in allowed})
            atomic_write_json(path, doc)
            return t
    raise ValueError("Unknown technique")


# ------------------------------------------------------------------ mapping + planning

def plan_generation(params, progress=None, cancel=None):
    """params: productionDir, blueprintPath, targetSongIds[], overrides{songId: {slotId: {...}}},
    aspectRatio?, fillUnmatchedSections?, mode? ("adaptive" | "strict"), decisionModes? ({"cut": ...})"""
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    blue = read_json(params["blueprintPath"])
    ref_music = load_music(prod_dir, blue["referenceSongId"])
    if params.get("movements", True):
        # the performer's movements in the master's takes and in each new song's takes (movement.py; cached)
        _measure_movements(prod_dir, prod, [blue["referenceSongId"], *params["targetSongIds"]],
                           progress=(lambda x: progress(0.4 * x)) if progress else None, cancel=cancel)
    record_path = write_decision_record(prod_dir, prod, blue, ref_music)
    from .decisions import rejections
    rejected = rejections(read_json(record_path))
    params = {**params, "_record": read_json(record_path)}
    results = []
    targets = params["targetSongIds"]
    for n, song_id in enumerate(targets):
        _check(cancel)
        if song_id == blue["referenceSongId"]:
            results.append({"songId": song_id, "skipped": "reference song"})
            continue
        tgt_music = load_music(prod_dir, song_id)
        p, m = _song_plan(prod_dir, prod, blue, song_id, ref_music, tgt_music, params, rejected)
        if any(s.get("text") and s["text"]["kind"].startswith("lyric") for s in blue["slots"]) and load_lyrics(prod_dir, song_id) is None:
            p["warnings"].insert(0, "Target song has no lyrics: lyric text layers keep the reference words (replace by hand).")
        if tgt_music is None:
            p["warnings"].insert(0, "Target song has no music analysis; timing scaled without beats (low confidence).")
        _add_reframing(p, blue, prod, prod_dir)
        for pl in p["placements"]:
            for act in pl.get("uiAssist") or []:
                if act.get("action") != "object_mask":
                    continue
                va = load_video_analysis(prod_dir, pl.get("assetId"))
                act["subject"] = (va or {}).get("subject") or {"center": [0.5, 0.45], "source": "default",
                                                              "confidence": "manual_review"}
                a = prod.asset_or_none(pl.get("assetId")) or {}
                w = (va or {}).get("width") or (a.get("video") or {}).get("width")
                h = (va or {}).get("height") or (a.get("video") or {}).get("height")
                act["sourceSize"] = [w, h] if w and h else None
        p["mapping"] = m
        # A song where nothing but its own audio could be placed is not "made" (live, 2026-12-12: an empty sequence
        # was reported as done). The panel skips building it and says why.
        if not any(pl.get("role") not in ("song_audio", "audio") for pl in p["placements"]):
            p["empty"] = True
            p["confidence"] = "manual_review"
            p["warnings"].insert(0, "Nothing from your master could be placed in this song, so it was not made. "
                                    "On the phone, pick which part of the song you recorded, then make it again.")
        path = prod_dir / "Metadata" / "Plans" / f"{p['planId']}.json"
        atomic_write_json(path, p)
        results.append({"songId": song_id, "planPath": str(path), "planId": p["planId"],
                        "confidence": p["confidence"], "mappingSummary": m["summary"], "warnings": p["warnings"],
                        "empty": bool(p.get("empty"))})
        if progress:
            progress((n + 1) / len(targets))
    return {"plans": results, "decisionRecordPath": str(record_path)}


MASTER_WORDS = ("Metadata", "MasterWords.json")


def _master_words(prod_dir: Path) -> dict:
    p = prod_dir.joinpath(*MASTER_WORDS)
    return read_json(p) if p.exists() else {}


def _with_master_words(prod_dir: Path, blue: dict) -> dict:
    """Type-tool words Premiere's API cannot read, but StyleCut Bridge read on screen (master_word): the slots become
    readable text, classified against the master's lyrics like any other word."""
    words = _master_words(prod_dir)
    if not words:
        return blue
    ref_lyrics = load_lyrics(prod_dir, blue["referenceSongId"])
    ref_song = next((s for s in Production.load(prod_dir).songs if s["songId"] == blue["referenceSongId"]), {})
    slots = []
    for s in blue["slots"]:
        w = words.get(s["slotId"])
        if s["role"] == "text" and (s.get("text") or {}).get("readable") is False and w and w.get("text"):
            role = lyrics.classify(w["text"], s["start"].get("songSec") or 0.0, ref_lyrics, ref_song.get("name"))
            s = {**s, "text": {**s["text"], **role, "readable": True, "readOnScreen": True}}
        slots.append(s)
    return {**blue, "slots": slots}


PREMIERE_UI_TEXT = re.compile(r"\.prpr|saving project|auto-?sav|rendering|conforming|indexing|premiere pro", re.I)


def master_word(params, progress=None, cancel=None):
    """params: productionDir, planPath, slotId, seen (the words StyleCut Bridge read on screen in the made song, which
    still shows the master's words at that point). Saves them as the master's words for that layer (later songs need
    no reading) and returns this song's words for it: {original, kind, text, confidence, note, changed}."""
    prod_dir = Path(params["productionDir"])
    pl = read_json(params["planPath"])
    seen = " ".join(str(params.get("seen") or "").split())
    if not seen:
        raise ValueError("no words were read on screen")
    if PREMIERE_UI_TEXT.search(seen):
        # Live 2026-12-12 (Effects_Test): "aving Project: Full Test.prpr" was stored as the master's words of a layer
        raise ValueError(f"what was read is Premiere's own message, not the master's words: {seen[:60]}")
    place = next((x for x in pl["placements"] if x["slotId"] == params["slotId"]), None)
    if not place or place["role"] != "text":
        raise ValueError("that layer is not a text layer of this plan")
    t = place.get("text") or {}
    path = prod_dir.joinpath(*MASTER_WORDS)
    words = _master_words(prod_dir)
    if (words.get(params["slotId"]) or {}).get("source") != "user":
        words[params["slotId"]] = {"text": seen, "source": "screen"}
        atomic_write_json(path, words)
    seen = words[params["slotId"]]["text"]
    ref = read_json(prod_dir / "Metadata" / "Reference.json") if (prod_dir / "Metadata" / "Reference.json").exists() else {}
    blue = read_json(ref["blueprintPath"]) if ref.get("blueprintPath") else {}
    ref_id = blue.get("referenceSongId")
    prod = Production.load(prod_dir)
    names = {s["songId"]: s["name"] for s in prod.songs}
    role = lyrics.classify(seen, float(t.get("refSongSec") or 0.0), load_lyrics(prod_dir, ref_id) if ref_id else None,
                           names.get(ref_id))
    song_t = float(t.get("songSec") if t.get("songSec") is not None else 0.0)
    rep = lyrics.replacement(role, song_t, load_lyrics(prod_dir, pl["targetSongId"]), names.get(pl["targetSongId"], ""),
                             window=(song_t, float(t.get("songEndSec") or song_t)))
    new = rep.get("text") or ""
    return {"original": seen, "kind": role["kind"], "text": new, "confidence": rep["confidence"], "note": rep["note"],
            "changed": bool(new) and new != seen}


def _song_plan(prod_dir: Path, prod: Production, blue: dict, song_id: str, ref_music, tgt_music, params: dict,
               rejected: dict | None, mode: str | None = None) -> tuple[dict, dict]:
    blue = _with_master_words(prod_dir, blue)
    from . import placements
    ov = {**placements.reuse_overrides(placements.reuse_load(prod_dir, song_id)), **((params.get("overrides") or {}).get(song_id) or {})}
    m = mapping.auto_map(blue, prod, song_id, ov or None)
    p = plan.build_plan(blue, m, prod, song_id, ref_music, tgt_music,
                        aspect_ratio=params.get("aspectRatio"),
                        fill_unmatched_sections=bool(params.get("fillUnmatchedSections")),
                        tgt_lyrics=load_lyrics(prod_dir, song_id),
                        mode=mode or params.get("mode"), decision_modes=None if mode else params.get("decisionModes"),
                        rejected=rejected, anchors=_anchors_for(prod_dir, params),
                        word_choices=_word_choices(prod_dir, song_id),
                        user_placements=_placements(prod_dir, song_id),
                        moves=song_movements(prod_dir, prod, song_id, tgt_music),
                        ref_moves=song_movements(prod_dir, prod, blue["referenceSongId"], ref_music))
    # Words from scratch (the editor, 2026-12-09): this song's own number of words, placed by the creator's rules.
    # The master itself (same song) keeps its own words.
    if song_id != blue["referenceSongId"] and params.get("words", "from_scratch") == "from_scratch":
        try:
            p = plan.words_from_scratch(p, blue, _word_events(prod_dir, prod, blue, song_id))
        except Exception as e:   # never lose the whole plan over the words
            p["warnings"].append(f"Words could not be built from scratch ({e}); the master's words were retimed.")
    # The creator's techniques where their own rules fit in this song (transfer.py), beyond the master's clip-by-clip
    # copy: e.g. a zoom punch "on the first beat of each chorus" in a song with more choruses.
    if song_id != blue["referenceSongId"] and params.get("techniques", True):
        try:
            learned = _learned_for(prod_dir)
            if learned:
                from . import transfer
                start_at = plan.song_start_point(prod.song(song_id))
                seq0 = blue.get("songStartSec", 0.0) - (float(start_at) if start_at is not None else 0.0)
                names = {a["angleId"]: a["name"] for a in prod.doc.get("angles", [])}
                take_angles = {t["takeId"]: t.get("angleId") for t in prod.doc.get("takes", [])}
                p["techniques"] = transfer.apply(p, learned, music=tgt_music, lyrics=load_lyrics(prod_dir, song_id),
                                                 moves=song_movements(prod_dir, prod, song_id, tgt_music),
                                                 angle_names=names, take_angles=take_angles, seq0=seq0)
        except Exception as e:
            p["warnings"].append(f"Your learned techniques could not be added ({e}); the master's copy is unchanged.")
    return p, m


def _placements(prod_dir: Path, song_id: str) -> dict:
    from . import placements
    return placements.load(prod_dir, song_id)


def _word_choices(prod_dir: Path, song_id: str) -> dict:
    p = prod_dir / "Metadata" / "WordChoices" / f"{song_id}.json"
    return read_json(p) if p.exists() else {}


def _anchors_for(prod_dir: Path, params: dict) -> dict | None:
    """Anchors from the Decision Record; params["anchorRules"] ({"cut": "hit"|"beat"}) re-reads them under another
    rule (the previews of each reading)."""
    from . import anchors
    rec = params.get("_record")
    if rec is None:
        p = prod_dir / "Metadata" / "DecisionRecord.json"
        rec = read_json(p) if p.exists() else None
    if not rec:
        return None
    if params.get("anchorRules"):
        rec = _reanchor(rec, params["anchorRules"])
    return anchors.slot_anchors(rec)


def _reanchor(rec: dict, rules: dict) -> dict:
    """rules: {kind: "hit"|"beat"} and/or {f"{kind}Moves": "free_only"|"always"}; anything not given keeps the
    record's own rule."""
    from . import anchors
    rec = {**rec, "decisions": [dict(d) for d in rec["decisions"]]}
    own = rec.get("anchorRules") or {}
    for d in rec["decisions"]:
        k = d["kind"]
        if not d.get("anchor") or (k not in rules and f"{k}Moves" not in rules):
            continue
        r = rules.get(k) if rules.get(k) in anchors.RULES else ((own.get(k) or {}).get("rule") or "beat")
        mr = rules.get(f"{k}Moves") if rules.get(f"{k}Moves") in anchors.MOVE_RULES else \
            (((own.get(k) or {}).get("moves") or {}).get("rule") or "free_only")
        d["anchor"] = {e: {**anchors.choose(a["measured"], r, a.get("type") == "lyric", mr), "measured": a["measured"]}
                       for e, a in d["anchor"].items() if a.get("measured")}
    return rec


def mode_previews(params, progress=None, cancel=None):
    """params: productionDir, blueprintPath, songId, mediaDir [, startSec, durationSec, overrides].
    Plans one song in both modes (nothing is saved, nothing in Premiere changes) and renders a rough cut of the same
    part of the song for each, so the user can compare Strict and Adaptive on the phone. Returns review entries."""
    from . import draft
    from .decisions import rejections
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    blue = read_json(params["blueprintPath"])
    song_id = params["songId"]
    ref_music, tgt_music = load_music(prod_dir, blue["referenceSongId"]), load_music(prod_dir, song_id)
    rec_path = prod_dir / "Metadata" / "DecisionRecord.json"
    rejected = rejections(read_json(rec_path)) if rec_path.exists() else None
    if params.get("startSec") is not None:
        start, dur, where = float(params["startSec"]), float(params.get("durationSec") or 20.0), "the part you picked"
    else:
        start, dur, where = draft.pick_window(tgt_music)
    media_dir = Path(params["mediaDir"])
    song = prod.song(song_id)
    labels = {"adaptive": ("Adaptive", "Follows this song's own sections and beats"),
              "strict": ("Strict", "Keeps your master's exact cut times")}
    entries, results = [], {}
    for n, mode in enumerate(("adaptive", "strict")):
        _check(cancel)
        p, _ = _song_plan(prod_dir, prod, blue, song_id, ref_music, tgt_music, params, rejected, mode=mode)
        name = f"mode-{song_id[:8]}-{mode}-{int(start * 10)}.mp4"
        r = draft.render(p, prod_dir, media_dir / name, start, dur)
        results[mode] = r
        entries.append({"id": mode, "kind": labels[mode][0], "title": labels[mode][1], "video": name,
                        "context": f"{song['name']} · {where} · {len(r['cuts'])} cut{'s' if len(r['cuts']) != 1 else ''}"})
        if progress:
            progress((n + 1) / 2)
    same = results["adaptive"]["cuts"] == results["strict"]["cuts"]
    missing = set(results["adaptive"]["missing"] + results["strict"]["missing"])
    warnings = ([f"{len(missing)} clip(s) could not be read; shown black."] if missing else []) + \
        ([] if results["adaptive"]["songAudio"] else ["The song's audio could not be read; the previews are silent."])
    return {"entries": entries, "songId": song_id, "songName": song["name"], "startSec": start, "durationSec": dur,
            "where": where, "same": same, "note": draft.NOTE, "warnings": warnings}


def _measure_movements(prod_dir: Path, prod: Production, song_ids, progress=None, cancel=None) -> int:
    """Measures the movements of these songs' takes that aren't measured yet (Apple Vision on this Mac)."""
    from . import movement
    if not movement.vision_tool():
        return 0
    ids = [t["takeId"] for t in prod.takes if t.get("songId") in set(song_ids) and t.get("status") != "rejected"
           and not movement.load_take(prod_dir, t["takeId"])]
    if ids:
        movement.analyze_takes(prod_dir, prod, ids, progress=progress, cancel=cancel)
    return len(ids)


def song_movements(prod_dir: Path, prod: Production, song_id: str, music: dict | None = None) -> dict:
    """{takeId: movements in song seconds} for the song's measured takes (nothing is measured here)."""
    from . import movement
    lyrics = load_lyrics(prod_dir, song_id)
    out = {}
    for t in prod.takes:
        if t.get("songId") == song_id:
            ms = movement.in_song(movement.load_take(prod_dir, t["takeId"]), t, music, lyrics)
            if ms:
                out[t["takeId"]] = ms
    return out


def _master_moves_at(blue: dict, ref_moves: dict):
    """moves_at(slot, songSec) for anchors.annotate: the movements in the footage on screen at that moment of the
    master (a clip's own take; for text, the top video clip under it)."""
    video = [x for x in blue["slots"] if x["trackKind"] == "video" and x.get("sourceTakeId") and x["role"] != "text"]

    def at(slot, t):
        if slot["role"] != "text" and slot.get("sourceTakeId"):
            return ref_moves.get(slot["sourceTakeId"])
        under = [x for x in video if (x["start"].get("songSec") or 0) - 1e-3 <= t < (x["end"].get("songSec") or 0)]
        if not under:
            return None
        return ref_moves.get(max(under, key=lambda x: x["trackIndex"])["sourceTakeId"])
    return at


def write_decision_record(prod_dir: Path, prod: Production, blue: dict, ref_music: dict | None) -> Path:
    """Metadata/DecisionRecord.json: the master's decisions as observed facts. Approvals the user already made on an
    earlier record of the same blueprint are kept (matched by kind + slot + observation)."""
    from . import decisions
    names = {a["angleId"]: a["name"] for a in prod.doc.get("angles", [])}
    from . import anchors
    rec = decisions.record_from_blueprint(blue, ref_music, names)
    path = prod_dir / "Metadata" / "DecisionRecord.json"
    old = read_json(path) if path.exists() else {}
    ref_moves = song_movements(prod_dir, prod, blue["referenceSongId"], ref_music)
    anchors.annotate(rec, blue, ref_music, old.get("anchorRules") if old.get("blueprintId") == rec["blueprintId"] else None,
                     moves_at=_master_moves_at(blue, ref_moves) if ref_moves else None)
    if old:
        if old.get("blueprintId") == rec["blueprintId"]:
            prev = {(d["kind"], d.get("slotId"), d["observed"]): d for d in old.get("decisions", [])}
            for d in rec["decisions"]:
                o = prev.get((d["kind"], d.get("slotId"), d["observed"]))
                if o:
                    d["decisionId"], d["approved"], d["inferredObjective"] = o["decisionId"], o.get("approved"), o.get("inferredObjective")
    atomic_write_json(path, rec)
    try:
        write_learned_techniques(prod_dir, prod, blue, ref_music, ref_moves)
    except Exception as e:      # learning never blocks making the songs
        import sys
        print(f"learned techniques: {e!r}", file=sys.stderr)
    return path


LEARNED = "LearnedTechniques.json"


def write_learned_techniques(prod_dir: Path, prod: Production, blue: dict, ref_music: dict | None,
                             ref_moves: dict | None = None) -> dict:
    """Metadata/LearnedTechniques.json (transfer.py): each technique of the master with where the creator uses it.
    The creator's answers on an earlier learn of the same production are kept; each joins the creator's library."""
    from . import transfer
    path = prod_dir / "Metadata" / LEARNED
    old = read_json(path) if path.exists() else None
    names = {a["angleId"]: a["name"] for a in prod.doc.get("angles", [])}
    moves = [m for ms in (ref_moves or {}).values() for m in ms]
    doc = transfer.learn(blue, ref_music, load_lyrics(prod_dir, blue["referenceSongId"]), moves, names, previous=old)
    atomic_write_json(path, doc)
    transfer.save_to_library(_stylecut_root(prod_dir), prod.doc.get("name") or prod_dir.name, doc)
    return doc


def _learned_for(prod_dir: Path) -> list[dict]:
    """This production's learned techniques, plus techniques the creator approved in other productions."""
    from . import transfer
    path = prod_dir / "Metadata" / LEARNED
    own = (read_json(path) if path.exists() else {}).get("techniques") or []
    keys = {t["key"] for t in own}
    return own + [t for t in transfer.from_library(_stylecut_root(prod_dir)) if t["key"] not in keys]


def learn_techniques(params, progress=None, cancel=None):
    """params: productionDir, blueprintPath. Learns (again) the master's techniques: what, where, how often."""
    from . import transfer
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    blue = read_json(params["blueprintPath"])
    music = load_music(prod_dir, blue["referenceSongId"])
    doc = write_learned_techniques(prod_dir, prod, blue, music, song_movements(prod_dir, prod, blue["referenceSongId"], music))
    return {"techniques": [{"key": t["key"], "kind": t["kind"], "name": t["name"], "where": t["rule"].get("says"),
                            "evidence": t["rule"].get("evidence"), "status": t["status"], "uses": len(t["uses"])}
                           for t in doc["techniques"]], "questions": transfer.questions(doc)}


def set_technique_answer(params, progress=None, cancel=None):
    """params: productionDir, key, answer (approved | master_only | rejected), note?. The creator's word on a
    technique: approved -> used wherever its rule fits in new songs (and offered to other productions)."""
    from . import transfer
    prod_dir = Path(params["productionDir"])
    if params["answer"] not in ("approved", "master_only", "rejected"):
        raise ValueError(f"unknown answer {params['answer']}")
    path = prod_dir / "Metadata" / LEARNED
    doc = read_json(path)
    tq = next((t for t in doc["techniques"] if t["key"] == params["key"]), None)
    if not tq:
        raise ValueError("that technique is not in this master any more")
    tq["status"] = params["answer"]
    tq["answeredAt"] = now_iso()
    if params.get("note"):
        tq["note"] = params["note"]
    atomic_write_json(path, doc)
    prod = Production.load(prod_dir)
    transfer.save_to_library(_stylecut_root(prod_dir), prod.doc.get("name") or prod_dir.name, doc)
    return {"key": tq["key"], "status": tq["status"], "name": tq["name"]}


def starter_plan(params, progress=None, cancel=None):
    """params: productionDir, songId. "Start my master": every camera setup's picked take of one song stacked on its
    own video track (setup 1 on V1), lined up so the song starts at 0 in each, with setup 1's take audio (the iPhone
    mic and the song as it played) underneath. The creator edits from there; nothing is cut or styled."""
    from .movement import sync_offset
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    song = prod.song(params["songId"])
    s0 = float(song.get("recordStartSec") or 0.0)
    s1 = float(song.get("recordEndSec") or song.get("durationSec") or 0.0)
    pls, missing = [], []
    for i, ang in enumerate(prod.doc.get("angles", [])):
        t = prod.preferred_take(song["songId"], ang["angleId"])
        a = prod.asset_or_none(t.get("assetId")) if t else None
        if not a or a.get("transferState") != "verified":
            missing.append(ang["name"])
            continue
        off = sync_offset(t) or 0.0               # song time = take time + off
        dur = float(a.get("durationSec") or 0.0)
        start = max(0.0, off - s0)                 # > 0 when the take began after the part's start
        src_in = s0 - off + start
        end = min(s1 - s0, (dur + off - s0) if dur else s1 - s0)
        if end - start < 0.5:
            missing.append(f"{ang['name']} (too short)")
            continue
        base = {"slotId": f"start-{i}", "name": Path(a["relativePath"]).name, "role": "performance", "sequenceId": None,
                "nestedSequenceId": None, "assetId": a["assetId"], "takeId": t["takeId"], "mediaPath": a["relativePath"],
                "reuseProjectItemId": None, "startSec": round(start, 6), "endSec": round(end, 6),
                "sourceInSec": round(src_in, 6), "speed": 1, "disabled": False, "timeScale": 1.0, "text": None,
                "components": [], "warnings": []}
        pls.append({**base, "trackKind": "video", "trackIndex": len([p for p in pls if p["trackKind"] == "video"])})
        if not any(p["trackKind"] == "audio" and p["role"] == "performance" for p in pls):
            # the take's own sound (iPhone mic) under the song, muted by the panel: there to check sync by ear
            pls.append({**base, "slotId": f"start-{i}-audio", "trackKind": "audio", "trackIndex": 1})
    if not pls:
        raise ValueError(f"No takes of {song['name']} have arrived on the Mac yet.")
    # the song itself on A1, the part that was recorded to, starting at 0 like the takes
    sa = prod.asset_or_none(song.get("audioAssetId"))
    if sa and s1 > s0:
        pls.insert(0, {"slotId": "start-song", "name": Path(sa["relativePath"]).name, "role": "song_audio", "sequenceId": None,
                       "nestedSequenceId": None, "assetId": sa["assetId"], "takeId": None, "mediaPath": sa["relativePath"],
                       "reuseProjectItemId": None, "startSec": 0.0, "endSec": round(s1 - s0, 6), "sourceInSec": round(s0, 6),
                       "speed": 1, "disabled": False, "timeScale": 1.0, "text": None, "components": [], "warnings": [],
                       "trackKind": "audio", "trackIndex": 0})
    else:
        missing.append("the song file")
    return {"plan": {"planId": new_id(), "targetSongId": song["songId"], "sequenceName": f"{song['name']} master",
                     "placements": pls, "transitions": [], "nests": [], "warnings": [], "aspectRatio": None},
            "missing": missing}


def _stylecut_root(prod_dir: Path) -> Path:
    return prod_dir.parent.parent if prod_dir.parent.name == "Productions" else prod_dir


def ai_status(params, progress=None, cancel=None):
    """params: productionDir. Which AI provider is configured and whether it can run (AI is optional)."""
    from . import reasoning
    cfg = reasoning.load_config(_stylecut_root(Path(params["productionDir"])))
    prov = reasoning.provider_from_config(cfg)
    ok, why = prov.available()
    return {"provider": prov.name, "external": prov.external, "available": ok, "detail": why}


def interpret_master(params, progress=None, cancel=None):
    """params: productionDir. Reads Metadata/DecisionRecord.json (and the reference's Learning Session analysis when
    there is one) and asks the configured model for an objective and cited inferences. Writes
    Metadata/Interpretation.json. With AI off it only lists observed facts. Never changes the record or the style."""
    from . import reasoning
    prod_dir = Path(params["productionDir"])
    meta = prod_dir / "Metadata"
    rec = read_json(meta / "DecisionRecord.json") if (meta / "DecisionRecord.json").exists() else None
    ref = read_json(meta / "Reference.json") if (meta / "Reference.json").exists() else {}
    sa = None
    if ref.get("sessionId") and (session_dir(prod_dir, ref["sessionId"]) / "analysis.json").exists():
        sa = read_json(session_dir(prod_dir, ref["sessionId"]) / "analysis.json")
    prov = reasoning.provider_from_config(reasoning.load_config(_stylecut_root(prod_dir)))
    out = reasoning.interpret(rec, sa, prov)
    out["recordId"] = (rec or {}).get("recordId")
    atomic_write_json(meta / "Interpretation.json", out)
    return {"path": str(meta / "Interpretation.json"), "aiUsed": out["aiUsed"], "status": out["status"]}


def media_ready(params, progress=None, cancel=None):
    """params: path. {"ready", "durationSec"}: whether an export Premiere is writing is finished."""
    return media.ready(params["path"])


def shrink_preview(params, progress=None, cancel=None):
    """params: src (a full-size export from Premiere), dst, maxSide? (1280). Makes the phone-sized preview with the
    edit's own shape and deletes `src` (it is a temporary file the panel wrote next to `dst`)."""
    import time
    src, dst = Path(params["src"]), Path(params["dst"])
    if src.resolve() == dst.resolve():
        raise ValueError("src and dst must differ")
    deadline = time.time() + float(params.get("waitSec", 120))
    while not media.ready(src)["ready"]:   # Premiere may still be writing it
        if time.time() > deadline or (cancel is not None and cancel.is_set()):
            raise media.MediaError(f"{src.name} is not a finished movie")
        time.sleep(1.0)
    out = media.shrink(src, dst, int(params.get("maxSide") or 1280))
    if params.get("deleteSrc", True):
        src.unlink(missing_ok=True)
    return out


def decision_previews(params, progress=None, cancel=None):
    """params: productionDir, mediaDir, masterVideo (an export of the master), target? {video, songName, planPath}.
    Cuts a short clip per decision moment for the phone review; returns {"entries": [...]}."""
    from . import decisions
    prod_dir = Path(params["productionDir"])
    rec = read_json(prod_dir / "Metadata" / "DecisionRecord.json")
    target = None
    t = params.get("target")
    if t and t.get("video") and t.get("planPath"):
        pl = read_json(t["planPath"])
        target = {"video": t["video"], "songName": t.get("songName"),
                  "placements": {p["slotId"]: p["startSec"] for p in pl.get("placements", []) if p["trackKind"] == "video"}}
    entries = decisions.preview_entries(rec, params.get("masterVideo"), params["mediaDir"], target=target,
                                        limit=int(params.get("limit") or 60))
    try:
        hs = _profile_hints(prod_dir, rec)
    except (OSError, ValueError, KeyError):   # the profile is optional; previews never fail because of it
        hs = {}
    for e in entries:
        if e["id"] in hs:
            e["hint"] = hs[e["id"]]["text"]
    return {"entries": entries, "total": len(rec["decisions"])}


def _profile_hints(prod_dir: Path, rec: dict | None) -> dict:
    from . import preferences
    prof = preferences.rebuild(_stylecut_root(prod_dir), (prod_dir,))
    return preferences.hints(prof, rec, Production.load(prod_dir).id)


def editor_profile(params, progress=None, cancel=None):
    """params: productionDir. Rebuilds Profile/EditorProfile.json from every production's reviewed decisions and the
    phone notes; returns it with the hints for this production's decisions."""
    from . import preferences
    prod_dir = Path(params["productionDir"])
    root = _stylecut_root(prod_dir)
    prof = preferences.rebuild(root, (prod_dir,))
    rec_path = prod_dir / "Metadata" / "DecisionRecord.json"
    rec = read_json(rec_path) if rec_path.exists() else None
    pid = Production.load(prod_dir).id
    return {"path": str(preferences.profile_dir(root) / "EditorProfile.json"), "profile": prof,
            "hints": preferences.hints(prof, rec, pid), "productionId": pid}


def set_preference(params, progress=None, cancel=None):
    """params: productionDir, key, scope? ("production" | "everywhere"), forgotten? (bool). Only the user calls this."""
    from . import preferences
    prod_dir = Path(params["productionDir"])
    prof = preferences.set_choice(_stylecut_root(prod_dir), params["key"], scope=params.get("scope"),
                                  forgotten=params.get("forgotten"), extra=(prod_dir,))
    hit = next((p for p in prof["preferences"] if p["key"] == params["key"]), None)
    return {"preference": hit, "version": prof["version"]}


def approve_decision(params, progress=None, cancel=None):
    """params: productionDir, decisionId, approved (true | false | null). Only the user calls this."""
    path = Path(params["productionDir"]) / "Metadata" / "DecisionRecord.json"
    rec = read_json(path)
    hit = next((d for d in rec["decisions"] if d["decisionId"] == params["decisionId"]), None)
    if hit is None:
        raise ValueError("decision not found")
    hit["approved"] = params.get("approved")
    atomic_write_json(path, rec)
    return {"decision": hit}


def review_footage(params, progress=None, cancel=None):
    """params: productionDir, takeIds?, force?, mediaDir? (cut phone clips), limit?. Footage review (footage.py):
    measures every take, returns findings with timestamps and evidence. Advice only: never changes a take or a file.
    With mediaDir, also returns `entries` for the phone's "Footage check" question, each with a short clip."""
    from . import footage
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    ids = set(params["takeIds"]) if params.get("takeIds") else None
    r = footage.review_production(prod_dir, prod, _stylecut_root(prod_dir), take_ids=ids, force=bool(params.get("force")),
                                  progress=progress, cancel=cancel)
    if params.get("mediaDir"):
        r["entries"] = footage_entries(prod_dir, prod, r, Path(params["mediaDir"]), limit=int(params.get("limit") or 40))
    return r


def footage_entries(prod_dir: Path, prod: Production, review: dict, media_dir: Path, limit: int = 40) -> list[dict]:
    """Phone entries: technical issues first, then notes, then suggestions; low priority last. One clip per finding
    (1 s before to 1 s after, at most 8 s), cut from the take itself."""
    from . import footage
    takes = {t["takeId"]: t for t in review["takes"]}
    rank = lambda f: (f.get("priority") == "low", f["nature"] != "technical", f["severity"] != "issue", f.get("startSec") or 0)
    out = []
    for f in sorted(footage.all_findings(review), key=rank)[:limit]:
        t = takes.get(f.get("takeId"))
        where = f"{t['angle']} · {t['song']} · take {t.get('takeNumber') or ''}".strip() if t else "Whole production"
        when = f" · {footage.fmt_time(f['startSec'])}–{footage.fmt_time(f['endSec'])}" if f.get("startSec") is not None else ""
        e = {"id": f["id"], "kind": f"{f['category']} · {'Technical' if f['nature'] == 'technical' else 'Suggestion'}",
             "title": f["text"], "context": where + when}
        if f.get("learnedFrom"):
            e["hint"] = f["learnedFrom"]
        if f.get("yourAnswer"):
            e["approved"] = f["yourAnswer"] == "useful"
        a = prod.asset_or_none(next((x["assetId"] for x in prod.takes if x["takeId"] == f.get("takeId")), None))
        src = prod_dir / a["relativePath"] if a and a.get("relativePath") else None
        if src and src.exists() and f.get("startSec") is not None:
            start = max(0.0, f["startSec"] - 1.0)
            dur = min(8.0, f["endSec"] - f["startSec"] + 2.0)
            name = f"fr-{f['id'].replace(':', '-')}.mp4"
            try:
                if not (media_dir / name).exists():
                    media.clip(src, media_dir / name, start, dur)
                e["video"] = name
            except Exception:   # a clip we could not cut leaves the finding without a preview, never blocks it
                pass
        out.append(e)
    return out


def footage_feedback(params, progress=None, cancel=None):
    """params: productionDir, verdicts {findingId: true (useful) | false (not an issue for me)}. Only the creator's
    answers about real findings are stored; they only change how findings are listed, never the footage."""
    from . import footage
    prod_dir = Path(params["productionDir"])
    review = read_json(prod_dir / "Metadata" / "FootageReview" / "Review.json")
    found = {f["id"]: f for f in footage.all_findings(review)}
    verdicts = {k: bool(v) for k, v in (params.get("verdicts") or {}).items() if k in found}
    doc = footage.record_feedback(_stylecut_root(prod_dir), verdicts, found, review.get("productionId"))
    return {"recorded": len(verdicts), "stance": footage.check_stance(doc)}


def _add_reframing(p: dict, blue: dict, prod: Production, prod_dir: Path) -> None:
    """When the target aspect differs from the reference frame, attach a subject-aware reframe to each
    video placement whose source dimensions are known. The panel applies it to Motion and flags it for review."""
    ar = p.get("aspectRatio")
    rw, rh = blue.get("frameWidth"), blue.get("frameHeight")
    if not ar or not rw or not rh or abs(ar["width"] / ar["height"] - rw / rh) < 1e-3:
        return
    dst_w, dst_h = video.target_frame(rw, rh, ar)
    p["targetFrame"] = {"width": dst_w, "height": dst_h}
    missing = 0
    for pl in p["placements"]:
        if pl["trackKind"] != "video" or not pl.get("assetId"):
            continue
        a = prod.asset_or_none(pl["assetId"])
        va = load_video_analysis(prod_dir, pl["assetId"])
        dims = (va and va.get("width") and (va["width"], va["height"])) or \
               (a and a.get("video") and (a["video"].get("width"), a["video"].get("height")))
        if not dims or not dims[0]:
            missing += 1
            continue
        pl["reframe"] = video.reframe(dims[0], dims[1], dst_w, dst_h, (va or {}).get("subject"))
        if pl["reframe"]["confidence"] in ("low", "manual_review"):
            pl["warnings"].append(f"reframing uses a {pl['reframe']['subjectSource']} subject estimate; check framing")
    if missing:
        p["warnings"].append(f"{missing} clip(s) have no known source size; they keep the reference transform (check framing).")
    p["warnings"].append(f"Reframed for {ar['width']}:{ar['height']} ({dst_w}x{dst_h}); all transforms are editable and should be reviewed.")


def record_generation(params, progress=None, cancel=None):
    """Panel reports what it actually built. params: productionDir, planId, result{...}"""
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    plan_doc = read_json(prod_dir / "Metadata" / "Plans" / f"{params['planId']}.json")
    res = params["result"]
    rec = {"generatedId": res.get("generatedId"), "planId": params["planId"], "targetSongId": plan_doc["targetSongId"],
           "sequenceId": res.get("sequenceId"), "sequenceName": res.get("sequenceName"), "createdAt": now_iso(),
           "status": res.get("status", "partial"), "report": res.get("report", {}),
           # the panel's whole result, so it can show the made song again after a reload (src/restorePlans.js)
           "result": {k: v for k, v in res.items() if k != "report"}}
    path = prod_dir / "Metadata" / "Generated" / f"{params['planId']}.json"
    atomic_write_json(path, rec)
    song = prod.song(plan_doc["targetSongId"])
    song["replicationStatus"] = "generated" if rec["status"] == "succeeded" else "failed" if rec["status"] == "failed" else "generated"
    prod.save(prod_dir)
    return rec


REGISTRY = {
    "probe_media": probe_media,
    "analyze_video": analyze_video,
    "hash_file": hash_file,
    "analyze_music": analyze_music,
    "correct_music": correct_music,
    "set_lyrics": set_lyrics,
    "sync_take": sync_take,
    "calibrate_from_take": calibrate_from_take,
    "analyze_session": analyze_session,
    "analyze_reference": analyze_reference,
    "update_technique": update_technique,
    "plan_generation": plan_generation,
    "approve_decision": approve_decision,
    "mode_previews": mode_previews,
    "editor_profile": editor_profile,
    "set_preference": set_preference,
    "decision_previews": decision_previews,
    "shrink_preview": shrink_preview,
    "media_ready": media_ready,
    "ai_status": ai_status,
    "interpret_master": interpret_master,
    "record_generation": record_generation,
    "review_footage": review_footage,
    "footage_feedback": footage_feedback,
}


# ------------------------------------------------------------------ anchors: questions with previews (anchors.py)

def _provider(prod_dir: Path):
    from . import reasoning
    return reasoning.provider_from_config(reasoning.load_config(_stylecut_root(prod_dir)))


def _tips(prod_dir: Path) -> list[dict]:
    return _read_jsonl(prod_dir / "Metadata" / "Tips.jsonl")


def replication_questions(params, progress=None, cancel=None):
    """params: productionDir. Open questions about how the master is timed (drums or beat, per kind). When an AI
    model is set up, each question carries its reading of the evidence (`aiLean`), shown as unconfirmed."""
    from . import anchors, reasoning
    prod_dir = Path(params["productionDir"])
    p = prod_dir / "Metadata" / "DecisionRecord.json"
    rec = read_json(p) if p.exists() else None
    qs = anchors.open_questions(rec)
    ai = {"status": "nothing to ask"}
    if qs:
        ai = reasoning.read_anchors(rec, [q["kind"] for q in qs if q.get("topic") == "anchor"], _provider(prod_dir), _tips(prod_dir))
        for q in qs:
            if q.get("topic") == "anchor" and q["kind"] in ai.get("readings", {}):
                q["aiLean"] = ai["readings"][q["kind"]]
    lp = prod_dir / "Metadata" / LEARNED
    if lp.exists():
        from . import transfer
        for q in transfer.questions(read_json(lp)):
            qs.append({**q, "topic": "technique", "kind": "technique"})
    return {"questions": qs, "rules": (rec or {}).get("anchorRules") or {}, "ai": {k: v for k, v in ai.items() if k != "readings"}}


def anchor_previews(params, progress=None, cancel=None):
    """params: productionDir, blueprintPath, songId, mediaDir, kind ("cut"). Plans the song under each reading (drums,
    beat), finds where they differ most and renders that part of the song for each, plus the matching part of the
    master ("What you did"). Nothing is saved; Premiere is not used. Returns compare entries for the phone."""
    from . import anchors, draft
    from .decisions import rejections
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    blue = read_json(params["blueprintPath"])
    song_id, kind = params["songId"], params.get("kind") or "cut"
    ref_music, tgt_music = load_music(prod_dir, blue["referenceSongId"]), load_music(prod_dir, song_id)
    rec = read_json(prod_dir / "Metadata" / "DecisionRecord.json")
    rejected = rejections(rec)
    media_dir = Path(params["mediaDir"])
    plans = {}
    for rule in anchors.RULES:
        _check(cancel)
        plans[rule], _ = _song_plan(prod_dir, prod, blue, song_id, ref_music, tgt_music,
                                    {**params, "_record": rec, "anchorRules": {kind: rule}}, rejected, mode="adaptive")
    lead = blue.get("songStartSec", 0.0)
    role = (lambda p: p["role"] == "text") if kind == "text" else (lambda p: p["trackKind"] == "video" and p["role"] != "text")
    a = {p["slotId"]: p for p in plans["hit"]["placements"] if role(p)}
    b = {p["slotId"]: p for p in plans["beat"]["placements"] if role(p)}
    diffs = sorted((a[s]["startSec"] - lead, abs(a[s]["startSec"] - b[s]["startSec"]), a[s]) for s in a if s in b
                   and abs(a[s]["startSec"] - b[s]["startSec"]) > 0.5 / 30)
    dur = float(params.get("durationSec") or 8.0)
    if diffs:
        # the window holding the most differing moments
        best = max(diffs, key=lambda d: sum(1 for e in diffs if d[0] - 1.0 <= e[0] < d[0] - 1.0 + dur))
        start = max(0.0, best[0] - 1.0)
        ref_start = max(0.0, best[2]["refStartSec"] - lead - (best[0] - start))
        n_diff = sum(1 for e in diffs if start <= e[0] < start + dur)
    else:
        start, _, _ = draft.pick_window(tgt_music, max_len=dur)
        ref_start, n_diff = start, 0
    song = prod.song(song_id)
    labels = {"hit": ("To the drums", "Each cut at your distance from the same drum hit"),
              "beat": ("To the beat", "Each cut at your distance from the same beat")}
    if params.get("plansOnly"):
        # Premiere-made previews: the panel builds each reading as a preview sequence, exports it, and trims the
        # same window with trim_previews. Plans are saved so the panel can read them; their names say "preview".
        out = {}
        for rule in anchors.RULES:
            pl = plans[rule]
            pl["sequenceName"] = f"{song['name']} - StyleCut preview ({labels[rule][0].lower()})"
            pl["preview"] = True
            path = prod_dir / "Metadata" / "Plans" / "Previews" / f"{pl['planId']}.json"
            atomic_write_json(path, pl)
            out[rule] = str(path)
        return {"planPaths": out, "labels": {r: list(labels[r]) for r in anchors.RULES}, "songName": song["name"],
                "startSec": start, "refStartSec": ref_start, "durationSec": dur, "lead": lead, "differ": n_diff,
                "same": not diffs, "evidence": ((rec.get("anchorRules") or {}).get(kind) or {}).get("evidence")}
    entries, notes = [], []
    try:
        master, _ = _song_plan(prod_dir, prod, blue, blue["referenceSongId"], ref_music, ref_music,
                               {**params, "_record": rec}, rejected, mode="strict")
        name = f"anchor-master-{int(ref_start * 10)}.mp4"
        draft.render(master, prod_dir, media_dir / name, ref_start, dur)
        entries.append({"id": "master", "kind": "What you did", "title": "Your master edit, same part of the song",
                        "video": name, "context": f"{prod.song(blue['referenceSongId'])['name']} · {ref_start:.0f}s"})
    except Exception as e:  # noqa: BLE001  the master clip is a help, never a blocker
        notes.append(f"Your master could not be drawn here ({str(e)[:80]}).")
    for n, rule in enumerate(anchors.RULES):
        _check(cancel)
        name = f"anchor-{song_id[:8]}-{kind}-{rule}-{int(start * 10)}.mp4"
        r = draft.render(plans[rule], prod_dir, media_dir / name, start, dur)
        entries.append({"id": rule, "kind": labels[rule][0], "title": labels[rule][1], "video": name,
                        "context": f"{song['name']} · {start:.0f}s · {len(r['cuts'])} cut{'s' if len(r['cuts']) != 1 else ''}"})
        if progress:
            progress((n + 1) / 2)
    return {"entries": entries, "songName": song["name"], "startSec": start, "durationSec": dur, "differ": n_diff,
            "same": not diffs, "note": draft.NOTE, "warnings": notes,
            "evidence": ((rec.get("anchorRules") or {}).get(kind) or {}).get("evidence")}


def analyze_movement(params, progress=None, cancel=None):
    """params: productionDir, songIds? (default all), force? Measures the performer's movements in each take (Apple
    Vision on this Mac) and returns, per take, what was found and when, in song seconds."""
    from . import movement
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    song_ids = params.get("songIds") or [s["songId"] for s in prod.songs]
    ids = [t["takeId"] for t in prod.takes if t.get("songId") in set(song_ids) and t.get("status") != "rejected"]
    movement.analyze_takes(prod_dir, prod, ids, progress=progress, cancel=cancel, force=bool(params.get("force")))
    out = {}
    for sid in song_ids:
        for tid, ms in song_movements(prod_dir, prod, sid, load_music(prod_dir, sid)).items():
            out[tid] = {"songId": sid, "count": len(ms), "movements": ms}
    return {"tool": "apple_vision" if movement.vision_tool() else "opencv_motion", "takes": out}


def set_anchor_rule(params, progress=None, cancel=None):
    """params: productionDir, kind, rule ("hit" | "beat"), note? The creator's answer: every decision of that kind is
    re-anchored under it, and the answer is kept when the record is rebuilt. A note (a tip) is kept for the AI layer."""
    from . import anchors
    prod_dir = Path(params["productionDir"])
    path = prod_dir / "Metadata" / "DecisionRecord.json"
    rec = read_json(path)
    kind, rule = params["kind"], params["rule"]
    if kind not in anchors.KINDS or rule not in anchors.RULES + anchors.MOVE_RULES:
        raise ValueError(f"unknown anchor rule {kind}/{rule}")
    rules = rec.get("anchorRules") or {}
    if rule in anchors.MOVE_RULES:     # "When a beat and one of your moves happen together…"
        cur = rules.get(kind) or {}
        rules[kind] = {**cur, "moves": {**(cur.get("moves") or {}), "rule": rule, "source": "you", "answeredAt": now_iso()}}
        rec = _reanchor(rec, {f"{kind}Moves": rule})
    else:
        rules[kind] = {**(rules.get(kind) or {}), "rule": rule, "source": "you", "answeredAt": now_iso()}
        rec = _reanchor(rec, {kind: rule})
    rec["anchorRules"] = rules
    for d in rec["decisions"]:
        for a in (d.get("anchor") or {}).values():
            a["says"] = anchors.describe(a)
    atomic_write_json(path, rec)
    if params.get("note"):
        _add_tip(prod_dir, {"topic": f"anchor-{kind}", "note": params["note"], "rule": rule})
    return {"kind": kind, "rule": rule}


def _add_tip(prod_dir: Path, tip: dict) -> None:
    p = prod_dir / "Metadata" / "Tips.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as f:
        f.write(json.dumps({**tip, "at": now_iso()}) + "\n")


REGISTRY.update({"analyze_movement": analyze_movement, "starter_plan": starter_plan, "learn_techniques": learn_techniques,
                 "set_technique_answer": set_technique_answer,
                 "master_word": master_word, 
    "replication_questions": replication_questions,
    "anchor_previews": anchor_previews,
    "set_anchor_rule": set_anchor_rule,
})


# ------------------------------------------------------------------ which words a "some words" text shows

def word_questions(params, progress=None, cancel=None):
    """params: productionDir, planPath. For each text in the plan that shows only some words of the sung line
    (lyric_words), the word(s) at the master's position and, when AI is set up, Claude's proposal by the master's
    logic (rhyme, the word on the snare…). Only when they differ is there a question. Returns questions for the phone."""
    from . import anchors, reasoning
    prod_dir = Path(params["productionDir"])
    pl = read_json(params["planPath"])
    song_id = pl["targetSongId"]
    blue_slots = {}
    ref = read_json(prod_dir / "Metadata" / "Reference.json") if (prod_dir / "Metadata" / "Reference.json").exists() else {}
    bpath = params.get("blueprintPath") or ref.get("blueprintPath")
    blue = read_json(bpath) if bpath and Path(bpath).exists() else None
    if blue:
        blue_slots = {s["slotId"]: s for s in blue["slots"]}
    ref_song = (blue or {}).get("referenceSongId")
    ref_lyr = load_lyrics(prod_dir, ref_song) if ref_song else None
    tgt_lyr = load_lyrics(prod_dir, song_id)
    ref_music, tgt_music = (load_music(prod_dir, ref_song) if ref_song else None), load_music(prod_dir, song_id)
    lead = (blue or {}).get("songStartSec", 0.0)
    cases = []
    for p in pl["placements"]:
        t = p.get("text") or {}
        slot = blue_slots.get(p["slotId"].split("~")[0])
        if t.get("kind") != "lyric_words" or not slot or not ref_lyr or not tgt_lyr:
            continue
        role = slot["text"]
        mline = ref_lyr["lines"][role["lineIndex"]] if role.get("lineIndex") is not None and role["lineIndex"] < len(ref_lyr["lines"]) else None
        _, tline = lyrics.line_at(tgt_lyr, p["startSec"] - lead, tolerance=0.6)
        if not mline or not tline or not tline.get("words"):
            continue

        def ws(line, music):
            return [{"text": w["text"], "start": w["start"],
                     "onHit": bool((anchors.measure(w["start"], music) or {}).get("hit"))} for w in line.get("words") or []]
        default = lyrics.replacement(role, p["startSec"] - lead, tgt_lyr, "")
        words = tline["text"].split()
        dstart = next((i for i in range(len(words)) if " ".join(words[i:i + role.get("wordCount", 1)]).upper() ==
                       (default.get("text") or "").upper()), None)
        cases.append({"id": p["slotId"], "default": dstart, "lineStart": tline["start"],
                      "master": {"shown": role["original"], "line": mline["text"], "wordStart": role.get("wordStart", 0),
                                 "wordCount": role.get("wordCount", 1), "words": ws(mline, ref_music)},
                      "target": {"line": tline["text"], "words": ws(tline, tgt_music)}})
    ai = reasoning.choose_words(cases, _provider(prod_dir))
    qs = []
    for c in cases:
        n = c["master"]["wordCount"]
        words = c["target"]["line"].split()
        opts = []
        if c["default"] is not None:
            opts.append({"wordStart": c["default"], "wordCount": n, "label": f"“{' '.join(words[c['default']:c['default'] + n])}” "
                         f"(same place in the line as in your master)", "source": "position"})
        pick = ai.get("choices", {}).get(c["id"])
        if pick and pick["wordIndex"] != c["default"]:
            opts.append({"wordStart": pick["wordIndex"], "wordCount": pick["wordCount"],
                         "label": f"“{' '.join(words[pick['wordIndex']:pick['wordIndex'] + pick['wordCount']])}” "
                                  f"(Claude's reading: {pick['reason']})", "source": "ai"})
        if len(opts) < 2:
            continue   # nothing to choose between: the master's position stands
        qs.append({"questionId": f"words-{c['id']}", "slotId": c["id"], "songId": song_id,
                   "text": f"Which word gets “{c['master']['shown']}”'s treatment?",
                   "why": f"In your master the line was “{c['master']['line']}” and you showed “{c['master']['shown']}”. "
                          f"Here the line is “{c['target']['line']}”.", "options": opts})
    return {"questions": qs, "cases": len(cases), "ai": {k: v for k, v in ai.items() if k != "choices"}}


def set_word_choice(params, progress=None, cancel=None):
    """params: productionDir, songId, slotId, wordStart, wordCount. The creator's pick; plans use it from now on."""
    prod_dir = Path(params["productionDir"])
    p = prod_dir / "Metadata" / "WordChoices" / f"{params['songId']}.json"
    cur = read_json(p) if p.exists() else {}
    cur[params["slotId"]] = {"wordStart": int(params["wordStart"]), "wordCount": int(params["wordCount"]),
                             "source": "you", "at": now_iso()}
    atomic_write_json(p, cur)
    return {"slotId": params["slotId"], **cur[params["slotId"]]}


REGISTRY.update({"word_questions": word_questions, "set_word_choice": set_word_choice})


def add_tip(params, progress=None, cancel=None):
    """params: productionDir, topic, note. A tip the creator typed on the phone, kept for the AI layer."""
    _add_tip(Path(params["productionDir"]), {"topic": params.get("topic"), "note": params["note"]})
    return {"ok": True}


REGISTRY.update({"add_tip": add_tip})


def trim_previews(params, progress=None, cancel=None):
    """params: mediaDir, clips: [{src, startSec, durationSec, name}]. Cuts each exported preview to the part of the song
    the question is about (sequence seconds). Returns {"made": [names], "failed": {name: reason}}."""
    made, failed = [], {}
    media_dir = Path(params["mediaDir"])
    for n, c in enumerate(params["clips"]):
        _check(cancel)
        try:
            media.clip(c["src"], media_dir / c["name"], max(0.0, float(c["startSec"])), float(c["durationSec"]))
            made.append(c["name"])
        except Exception as e:  # noqa: BLE001
            failed[c["name"]] = str(e)[:200]
        if progress:
            progress((n + 1) / len(params["clips"]))
    return {"made": made, "failed": failed}


REGISTRY.update({"trim_previews": trim_previews})


# ------------------------------------------------------------------ transcription (on-device) and lyric fixes

WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"


def transcriber_available() -> bool:
    if not rhythm.models_enabled():
        return False
    try:
        import mlx_whisper  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _whisper(vocals_wav: Path) -> dict:
    import mlx_whisper
    rhythm._trust_system_certificates()
    return mlx_whisper.transcribe(str(vocals_wav), path_or_hf_repo=WHISPER_MODEL, word_timestamps=True,
                                  condition_on_previous_text=False)


def transcribe_song(params, progress=None, cancel=None):
    """params: productionDir, songId [, force]. Writes the song's lyrics from an on-device transcript of the separated
    vocals (Whisper, nothing leaves the Mac). Lyrics the creator supplied or fixed are never replaced unless force.
    Returns {path, lines, unsure: [line index], transcriber}."""
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    song = prod.song(params["songId"])
    old = load_lyrics(prod_dir, song["songId"])
    if old and old.get("source") != "transcript" and not params.get("force"):
        return {"path": str(prod_dir / "Metadata" / "Lyrics" / f"{song['songId']}.json"), "lines": len(old["lines"]),
                "unsure": [], "kept": True, "transcriber": None}
    if not transcriber_available():
        raise ValueError("On-device transcription is not installed (pip install mlx-whisper, audio models on).")
    analyze_music({"productionDir": str(prod_dir), "songId": song["songId"]},
                  progress=(lambda v: progress(0.5 * v)) if progress else None, cancel=cancel)
    _check(cancel)
    v = rhythm.cached_vocals(prod_dir / "Metadata" / "Stems" / song["songId"])
    if v is None:
        asset = prod.asset_or_none(song.get("audioAssetId"))
        v = media.decode_audio(prod_dir / asset["relativePath"], sr=rhythm.SR)   # no stems: the full mix
    import soundfile as sf
    tmp = prod_dir / "Metadata" / "Stems" / song["songId"] / "vocals-for-transcript.wav"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    sf.write(tmp, v, rhythm.SR)
    try:
        res = _whisper(tmp)
    finally:
        tmp.unlink(missing_ok=True)
    if progress:
        progress(0.95)
    doc = lyrics.from_whisper(res, Production.load(prod_dir).song(song["songId"]).get("durationSec"))
    if not doc["lines"]:
        raise ValueError("No singing was found in this song.")
    if old and old.get("source") == "transcript":   # keep lines the creator already fixed
        fixed = {(round(l["start"], 1)): l for l in old["lines"] if l.get("source") == "user"}
        doc["lines"] = [fixed.get(round(l["start"], 1), l) for l in doc["lines"]]
    out = prod_dir / "Metadata" / "Lyrics" / f"{song['songId']}.json"
    atomic_write_json(out, doc)
    unsure = [i for i, l in enumerate(doc["lines"]) if l.get("confidence") == "low" and l.get("source") != "user"]
    return {"path": str(out), "lines": len(doc["lines"]), "unsure": unsure, "transcriber": WHISPER_MODEL}


def lyric_questions(params, progress=None, cancel=None):
    """params: productionDir, songId, mediaDir [, fromSec, toSec, limit]. One entry per line StyleCut is unsure of
    (inside the part of the song an edit uses, when given), each with a short clip of the song so the creator can hear
    it and type the right words. Returns {songName, questions: [{index, text, startSec, endSec, video, unsureWords}]}."""
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    song = prod.song(params["songId"])
    doc = load_lyrics(prod_dir, song["songId"]) or {"lines": []}
    lo, hi = float(params.get("fromSec") or 0.0), params.get("toSec")
    asset = prod.asset_or_none(song.get("audioAssetId"))
    out = []
    for i, l in enumerate(doc["lines"]):
        if l.get("confidence") != "low" or l.get("source") == "user":
            continue
        ws = l.get("words") or []
        end = (ws[-1].get("end") if ws and ws[-1].get("end") else None) or l.get("end") or l["start"] + 2.0
        if end < lo or (hi is not None and l["start"] > float(hi)):
            continue
        name = f"lyric-{song['songId'][:8]}-{i}-{int(l['start'] * 10)}.mp4"
        s0 = max(0.0, l["start"] - 0.5)
        try:
            media.audio_clip(prod_dir / asset["relativePath"], Path(params["mediaDir"]) / name, s0, end - s0 + 0.5,
                             caption=l["text"])
        except Exception:  # noqa: BLE001
            name = None
        unsure = [l["words"][k]["text"] for k in l.get("unsureWords") or [] if k < len(l.get("words") or [])]
        out.append({"index": i, "text": l["text"], "startSec": l["start"], "endSec": end, "video": name,
                    "unsureWords": unsure})
        if len(out) >= int(params.get("limit") or 12):
            break
    return {"songName": song["name"], "questions": out}


def fix_lyric_line(params, progress=None, cancel=None):
    """params: productionDir, songId, index, text (what the creator typed) [, expectText]. Keeps the line's timing."""
    prod_dir = Path(params["productionDir"])
    path = prod_dir / "Metadata" / "Lyrics" / f"{params['songId']}.json"
    doc = read_json(path)
    i = int(params["index"])
    if params.get("expectText") and doc["lines"][i]["text"] != params["expectText"]:
        hit = [k for k, l in enumerate(doc["lines"]) if l["text"] == params["expectText"]]
        if not hit:
            raise ValueError("That line has changed since the question was asked.")
        i = hit[0]
    lyrics.fix_line(doc, i, params["text"].strip())
    doc = _word_timing(prod_dir, params["songId"], doc)
    atomic_write_json(path, doc)
    return {"path": str(path), "index": i, "text": doc["lines"][i]["text"]}


def placement_questions(params, progress=None, cancel=None):
    """params: productionDir, songId, planPath, mediaDir. "Where do you want it?" for this song (placements.py): the
    impacts StyleCut placed by the master's rules and the words it picked, each with what it proposes, over a clip of
    the part of the song the edit uses and this song's beats. Returns {songName, audio, fromSec, toSec, beats,
    questions: [{questionId, mode, key, title, detail, marks, offsetSec}]}; nothing changes."""
    from . import placements, wordplan
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    song_id = params["songId"]
    song = prod.song(song_id)
    ref = read_json(prod_dir / "Metadata" / "Reference.json")
    blue = _with_master_words(prod_dir, read_json(ref["blueprintPath"]))
    song_in = float(blue.get("songInSec") or 0.0)
    lead = float(blue.get("songStartSec") or 0.0)
    length = max((s["end"]["absSec"] for s in blue["slots"] if (s.get("end") or {}).get("absSec") is not None), default=0.0)
    start = (plan.song_start_point(song) if plan.song_start_point(song) is not None else song_in)
    end = start + length - lead
    seq0 = lead - start
    music_doc = load_music(prod_dir, song_id) or {}
    beats = [round(b, 4) for b in music_doc.get("beatTimes") or [] if start - 1e-6 <= b <= end]
    audio = None
    asset = prod.asset_or_none(song.get("audioAssetId"))
    if asset and params.get("mediaDir"):
        audio = f"place-{song_id[:8]}-{int(round(start * 10))}-{int(round((end - start) * 10))}.mp4"
        out = Path(params["mediaDir"]) / audio
        if not out.exists():
            try:
                media.audio_clip(prod_dir / asset["relativePath"], out, start, end - start)
            except Exception:  # noqa: BLE001
                audio = None
    chosen = placements.load(prod_dir, song_id)
    questions = []
    words = None
    if song_id != blue["referenceSongId"]:
        try:
            words = _word_events(prod_dir, prod, blue, song_id)
        except Exception:  # noqa: BLE001
            words = None
    rules = (words or {}).get("rules") or {}
    grid = rules.get("emphasisGrid")
    if grid and words:
        first = grid["stack"][0]
        bases = sorted({round(e["start"] - first["offset"], 4) for e in words["events"]
                        if e["kind"] == "emphasis" and e.get("anchoredTo") in ("bar start",) and e["template"] == first["id"]})
        if placements.impact_times(chosen, "emphasis") is not None:
            bases = placements.impact_times(chosen, "emphasis")
        n_master = len(grid.get("masterTimes") or [])
        questions.append({
            "questionId": "emphasis", "mode": "points", "key": "emphasis", "offsetSec": grid.get("offsetSec", 0.0),
            "title": "Where do you want the impact?",
            "detail": (f"In your edit the word hits with a shaking copy {n_master} times ({grid.get('evidence', 'on the bar starts')}). "
                       f"I put it on {len(bases)} beat{'s' if len(bases) != 1 else ''} of {song['name']}. Play the song and tap where "
                       "you want it — each tap snaps to the nearest beat — or keep mine."),
            "marks": [{"t": t} for t in bases]})
    plan_doc = read_json(Path(params["planPath"])) if params.get("planPath") and Path(params["planPath"]).exists() else None
    if plan_doc is None and song_id != blue["referenceSongId"] and params.get("freshPlan"):
        # no plan given ("like this?" fixes): this song's plan as the next Make would build it, for its impact sounds
        try:
            from .decisions import rejections
            rec_path = prod_dir / "Metadata" / "DecisionRecord.json"
            plan_doc, _ = _song_plan(prod_dir, prod, blue, song_id, load_music(prod_dir, blue["referenceSongId"]),
                                     load_music(prod_dir, song_id), {}, rejections(read_json(rec_path)) if rec_path.exists() else None)
        except Exception:  # noqa: BLE001
            plan_doc = None
    plan_doc = plan_doc or {}
    sounds: dict[str, dict] = {}
    for p in plan_doc.get("placements") or []:
        if p.get("impactKey"):
            g = sounds.setdefault(p["impactKey"], {"name": p.get("name") or "the sound", "times": [], "offset": p.get("impactOffsetSec", 0.0)})
            g["times"].append(round(p["startSec"] - seq0, 4))
    for key, g in sounds.items():
        ts = placements.impact_times(chosen, key)
        ts = sorted(g["times"]) if ts is None else ts
        questions.append({
            "questionId": key.replace(":", "-"), "mode": "points", "key": key, "offsetSec": g["offset"],
            "title": f"Where do you want {g['name']}?",
            "detail": (f"In your edit this sound comes back on the bar starts. I put it on {len(ts)} beat{'s' if len(ts) != 1 else ''} of "
                       f"{song['name']}. Tap where you want it (taps snap to the beat), or keep mine."),
            "marks": [{"t": t} for t in ts]})
    if rules.get("rule") == "sung_words":
        sung = wordplan.sung_words(load_lyrics(prod_dir, song_id), start, end)
        picked = placements.picked_words(chosen)
        shown = ([(w["start"], w["text"]) for w in picked] if picked is not None else
                 [(words["events"][k]["start"] - rules.get("offsetSec", 0.0), words["events"][k]["text"])
                  for k in range(len(words["events"])) if words["events"][k]["kind"] == "word"])
        # each word on screen ticks the one sung word nearest to it
        on_at: dict[int, str] = {}
        for t, tx in shown:
            k = min(range(len(sung)), key=lambda i: abs(sung[i]["start"] - t), default=None)
            if k is not None and abs(sung[k]["start"] - t) < 0.25 and k not in on_at:
                on_at[k] = tx
        marks = []
        for k, w in enumerate(sung):
            on = on_at.get(k)
            heard = re.sub(r"[^\w']+$", "", w["text"])
            marks.append({"t": round(w["start"], 4), "end": round(w["end"], 4),
                          "text": on or (heard.upper() if rules.get("allCaps") else heard), "on": on is not None})
        if marks:
            questions.append({
                "questionId": "words", "mode": "words", "key": "words", "offsetSec": 0.0,
                "title": "Which words go on screen?",
                "detail": (f"I picked {sum(m['on'] for m in marks)} of the {len(marks)} words sung in {song['name']}. Tick the ones you want, "
                           "untick the rest, fix any word I heard wrong (it is fixed in the song's lyrics too), and add any word I missed."),
                "marks": marks})
    return {"songName": song["name"], "audio": audio, "fromSec": round(start, 4), "toSec": round(end, 4),
            "beats": beats, "questions": questions}


def save_placement(params, progress=None, cancel=None):
    """params: productionDir, songId, mode ("points" | "words"), key, taps ([song seconds]) or words ([{start, text,
    on}]) [, offsetSec, label]. Stores where the creator wants it (placements.py); the next Make uses it."""
    from . import placements
    prod_dir = Path(params["productionDir"])
    if params["mode"] == "words":
        return placements.save_words(prod_dir, params["songId"], params.get("words") or [])
    return placements.save_impact(prod_dir, params["songId"], params["key"], params.get("taps") or [],
                                  load_music(prod_dir, params["songId"]), float(params.get("offsetSec") or 0.0),
                                  params.get("label"))


def placement_preview(params, progress=None, cancel=None):
    """params: productionDir, songId, mediaDir [, key]. "Like this?": a rough sketch (draft.py, sketch=True) of the part
    of the song the edit uses, built with where the creator put things, next to the same sketch of their master edit.
    Only what the plan holds is drawn: the cuts, the words on screen, the impact copies and the impact sounds. Returns
    {entries: [master, yours], songName, startSec, durationSec, summary, note}; nothing changes."""
    from . import draft
    from .decisions import rejections
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    song_id = params["songId"]
    ref = read_json(prod_dir / "Metadata" / "Reference.json")
    blue = _with_master_words(prod_dir, read_json(ref["blueprintPath"]))
    song_in = float(blue.get("songInSec") or 0.0)
    lead = float(blue.get("songStartSec") or 0.0)
    length = max((sl["end"]["absSec"] for sl in blue["slots"] if (sl.get("end") or {}).get("absSec") is not None), default=0.0)
    song = prod.song(song_id)
    start = (plan.song_start_point(song) if plan.song_start_point(song) is not None else song_in)
    dur = max(1.0, length - lead)
    media_dir = Path(params["mediaDir"])
    ref_song = blue["referenceSongId"]
    ref_music, tgt_music = load_music(prod_dir, ref_song), load_music(prod_dir, song_id)
    rec_path = prod_dir / "Metadata" / "DecisionRecord.json"
    rejected = rejections(read_json(rec_path)) if rec_path.exists() else None
    entries, notes = [], []
    master_name = f"like-master-{int(round(song_in * 10))}-{int(round(dur * 10))}.mp4"
    try:
        if not (media_dir / master_name).exists():
            # the master song plays from its own in-point (in memory only: the production is not saved)
            mprod = Production.load(prod_dir)
            msong = mprod.song(ref_song)
            if msong.get("startAtSec") is None:
                msong["startAtSec"] = song_in
            master, _ = _song_plan(prod_dir, mprod, blue, ref_song, ref_music, ref_music, {}, rejected, mode="strict")
            draft.render(master, prod_dir, media_dir / master_name, song_in, dur, sketch=True)
        entries.append({"id": "master", "kind": "Your edit", "title": "Your master edit, drawn the same rough way",
                        "video": master_name, "context": f"{prod.song(ref_song)['name']} · {song_in:.0f}s"})
    except Exception as e:  # noqa: BLE001  the master is a help, never a blocker
        notes.append(f"Your master could not be drawn here ({str(e)[:80]}).")
    _check(cancel)
    p, _ = _song_plan(prod_dir, prod, blue, song_id, ref_music, tgt_music, {}, rejected)
    key = re.sub(r"[^\w-]+", "-", str(params.get("key") or "all"))
    name = f"like-{song_id[:8]}-{key}-{int(time.time())}.mp4"
    r = draft.render(p, prod_dir, media_dir / name, start, dur, sketch=True)
    m = r.get("marks") or {"words": [], "hits": [], "sounds": []}
    # an impact is one moment, however many words its copies show (the master stacks two words per hit)
    moments = []
    for h in m["hits"]:
        if not moments or h["start"] - moments[-1] > 1.0:
            moments.append(h["start"])
    m = {**m, "hits": moments}
    summary = (f"{len(m['words'])} word{'s' if len(m['words']) != 1 else ''} on screen, "
               f"{len(m['hits'])} impact{'s' if len(m['hits']) != 1 else ''}, "
               f"{len(m['sounds'])} sound{'s' if len(m['sounds']) != 1 else ''}")
    entries.append({"id": "yours", "kind": "Like this?", "title": f"{song['name']} with where you put things",
                    "video": name, "context": f"{song['name']} · {start:.0f}s · {summary}"})
    return {"entries": entries, "songName": song["name"], "startSec": round(start, 4), "durationSec": round(dur, 4),
            "summary": summary, "note": r["note"], "warnings": notes + [f"Not found: {x}" for x in r.get("missing") or []]}


FIX_SYSTEM = """You help a music-video editor adjust where things go in an edit StyleCut is copying from their own master edit.
You may ONLY: move, add or remove the places of impacts the creator already used (the keys given), and choose which sung
words are shown or fix how a word is spelled. You must NEVER add a new kind of effect, font, colour, transition, animation
or technique: StyleCut copies the creator's own edit and never makes it "better". If the note asks for something the
master does not use, set understood to false and say so plainly in reply. Times are song seconds; impact times should sit
on the beats given. Keep everything the note does not mention exactly as it is. Reply with JSON only."""

FIX_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "understood": {"type": "boolean"}, "reply": {"type": "string"},
    "impacts": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {
        "key": {"type": "string"}, "times": {"type": "array", "items": {"type": "number"}}}, "required": ["key", "times"]}},
    "words": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {
        "start": {"type": "number"}, "text": {"type": "string"}, "on": {"type": "boolean"}}, "required": ["start", "text", "on"]}}},
    "required": ["understood", "reply", "impacts", "words"]}


def _apply_fix(raw: dict | None, state: dict) -> dict:
    """Keep only what the fix may change: known impact keys, times inside the song part, and the song's own sung
    words (shown or not, spelling). Returns {impacts: {key: times}, words: [...] | None, reply, understood}."""
    lo, hi = state["fromSec"] - 0.01, state["toSec"] + 0.01
    keys = {q["key"] for q in state["questions"] if q["mode"] == "points"}
    out = {"understood": bool((raw or {}).get("understood")), "reply": str((raw or {}).get("reply") or "").strip()[:400],
           "impacts": {}, "words": None}
    if not out["understood"]:
        return out
    for im in (raw or {}).get("impacts") or []:
        if im.get("key") in keys:
            ts = sorted({round(float(t), 4) for t in im.get("times") or [] if isinstance(t, (int, float)) and lo <= t <= hi})
            out["impacts"][im["key"]] = ts
    wq = next((q for q in state["questions"] if q["mode"] == "words"), None)
    if wq and (raw or {}).get("words"):
        sung = list(wq["marks"])
        given = [w for w in raw["words"] if isinstance(w.get("start"), (int, float))]
        words = []
        for mk in sung:
            g = min(given, key=lambda w: abs(w["start"] - mk["t"]), default=None)
            if g is not None and abs(g["start"] - mk["t"]) < 0.15:
                tx = str(g.get("text") or "").strip() or mk["text"]
                words.append({"start": mk["t"], "text": tx, "on": bool(g.get("on"))})
            else:
                words.append({"start": mk["t"], "text": mk["text"], "on": bool(mk.get("on"))})
        out["words"] = words
    if not out["impacts"] and out["words"] is None:
        out["understood"] = False
        out["reply"] = out["reply"] or "I could not turn that into a change of where things go."
    return out


def placement_fix(params, progress=None, cancel=None):
    """params: productionDir, songId, note [, planPath]. The creator said what to fix after a "like this?" sketch. The
    AI (when ai.json allows it) turns the note into new places for the impacts they used and new word choices — never
    a new technique — and they are saved like phone answers. Returns {understood, reply, changed: [keys], available}."""
    from . import placements, reasoning
    prod_dir = Path(params["productionDir"])
    song_id = params["songId"]
    note = str(params.get("note") or "").strip()
    prov = reasoning.provider_from_config(reasoning.load_config(_stylecut_root(prod_dir)))
    ok, why = prov.available()
    if not ok or isinstance(prov, reasoning.NoModel):
        return {"available": False, "understood": False, "reply": why, "changed": []}
    state = placement_questions({**{k: v for k, v in params.items() if k != "mediaDir"}, "freshPlan": True})
    lines = [f"The editor said: \"{note}\"", f"Song part: {state['fromSec']:.2f}s to {state['toSec']:.2f}s.",
             "Beats: " + ", ".join(f"{b:.2f}" for b in state["beats"])]
    for q in state["questions"]:
        if q["mode"] == "points":
            what = q["detail"].split(". ")[0]
            lines.append(f"Impact key {q['key']} — {q['title']} {what}. Now at " + ", ".join(f"{m['t']:.2f}" for m in q["marks"]))
        else:
            lines.append("Sung words (start, text, shown): " + "; ".join(
                f"{m['t']:.2f} {m['text']} {'yes' if m['on'] else 'no'}" for m in q["marks"]))
    raw, why = reasoning._ask(prov, FIX_SYSTEM, "\n".join(lines), FIX_SCHEMA)
    if raw is None:
        return {"available": False, "understood": False, "reply": why, "changed": []}
    fix = _apply_fix(raw, state)
    changed = []
    if fix["understood"]:
        music = load_music(prod_dir, song_id)
        for key, ts in fix["impacts"].items():
            q = next(q for q in state["questions"] if q["key"] == key)
            now = sorted(m["t"] for m in q["marks"])
            if len(now) == len(ts) and all(abs(a - b) < 0.02 for a, b in zip(now, ts)):
                continue   # sent back as it was: not an answer of the creator's
            placements.save_impact(prod_dir, song_id, key, ts, music, float(q.get("offsetSec") or 0.0), q["title"])
            changed.append(key)
        wq = next((q for q in state["questions"] if q["mode"] == "words"), None)
        if fix["words"] is not None and wq is not None:
            was = [(m["t"], m["text"], bool(m.get("on"))) for m in wq["marks"]]
            if was != [(w["start"], w["text"], w["on"]) for w in fix["words"]]:
                placements.save_words(prod_dir, song_id, fix["words"])
                changed.append("words")
        if not changed:
            fix["understood"] = False
            fix["reply"] = fix["reply"] or "Nothing would change."
    return {"available": True, "understood": fix["understood"], "reply": fix["reply"], "changed": changed}


def reuse_questions(params, progress=None, cancel=None):
    """params: productionDir, songId, mediaDir. "Use this clip again?": for each video clip the master uses that is not
    from the shoot (placements.reuse_slots), a short clip of it and the choices for this song — the same clip, one of
    this song's takes (in sync with the song), or leave it out. Returns {songName, questions: [{questionId, slotId,
    title, detail, video, options: [{label, choice, takeId?}], current}]}; nothing changes."""
    from . import placements
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    song_id = params["songId"]
    ref = read_json(prod_dir / "Metadata" / "Reference.json")
    blue = read_json(ref["blueprintPath"])
    if song_id == blue["referenceSongId"]:
        return {"songName": prod.song(song_id)["name"], "questions": []}
    song = prod.song(song_id)
    lead = float(blue.get("songStartSec") or 0.0)
    takes = [t for t in prod.takes if t["songId"] == song_id and t.get("assetId") and t.get("status") != "rejected"]
    answers = placements.reuse_load(prod_dir, song_id)
    media_dir = Path(params["mediaDir"]) if params.get("mediaDir") else None
    out = []
    for s in placements.reuse_slots(blue):
        a = (s.get("start") or {}).get("absSec") or 0.0
        b = (s.get("end") or {}).get("absSec") or a
        name = s.get("name") or "a clip"
        video = None
        if media_dir and s.get("mediaPath") and Path(s["mediaPath"]).exists():
            video = f"reuse-{s['slotId'][-8:]}.mp4"
            if not (media_dir / video).exists():
                try:
                    media.clip(s["mediaPath"], media_dir / video, float(s.get("sourceInSec") or 0.0), max(1.0, min(8.0, b - a)))
                except Exception:  # noqa: BLE001  the question still works without the clip
                    video = None
        opts = [{"label": "Use the same clip", "choice": "same"}]
        for t in takes:
            angle = prod.angle(t["angleId"])["name"] if t.get("angleId") else "camera"
            opts.append({"label": f"Use {song['name']} footage ({angle}, take {t.get('takeNumber', 1)})", "choice": "take",
                         "takeId": t["takeId"]})
        opts.append({"label": "Leave it out", "choice": "exclude"})
        where = f"{max(0.0, a - lead):.1f}s" if a - lead > 0.05 else "the start"
        out.append({"questionId": s["slotId"], "slotId": s["slotId"], "video": video, "options": opts,
                    "current": answers.get(s["slotId"]),
                    "title": f"Use \"{name}\" again?",
                    "detail": (f"Your edit shows {name} at {where} for {b - a:.1f}s. It isn't from the shoot "
                               f"(it could be a Snapchat clip, b-roll or a sting). For {song['name']}: use the same clip, "
                               "use this song's own footage there (in sync with the song), or leave it out?")})
    return {"songName": song["name"], "questions": out}


def save_reuse(params, progress=None, cancel=None):
    """params: productionDir, songId, slotId, choice ("same" | "take" | "exclude") [, takeId, name]. The next Make uses it."""
    from . import placements
    return placements.reuse_save(Path(params["productionDir"]), params["songId"], params["slotId"], params["choice"],
                                 params.get("takeId"), params.get("name"))


REGISTRY.update({"reuse_questions": reuse_questions, "save_reuse": save_reuse})


REGISTRY.update({"placement_questions": placement_questions, "save_placement": save_placement,
                 "placement_preview": placement_preview, "placement_fix": placement_fix})


REGISTRY.update({"transcribe_song": transcribe_song, "lyric_questions": lyric_questions,
                 "fix_lyric_line": fix_lyric_line})


def watch_steps(params, progress=None, cancel=None):
    """params: root (StyleCut root), steps: [{id, goal, bridgeDetail, frontApp, status, image}] (at most 20).
    The watcher (AI, when ai.json allows it) looks at the picture taken after each UI-assist step the rules could not
    verify and says whether it worked, why not, and whether a retry makes sense. Returns {available, why, results}."""
    from . import reasoning
    prov = reasoning.provider_from_config(reasoning.load_config(Path(params["root"])))
    ok, why = prov.available()
    if not ok or isinstance(prov, reasoning.NoModel) or isinstance(prov, reasoning.Ollama):
        return {"available": False, "why": why if not ok else "the watcher needs a model that can look at pictures (Claude)",
                "results": {}}
    steps = (params.get("steps") or [])[:20]
    out = {}
    for n, st in enumerate(steps):
        if cancel is not None and cancel.is_set():
            break
        out[st["id"]] = reasoning.watch_step(st, st.get("image"), prov)
        if progress:
            progress((n + 1) / len(steps))
    return {"available": True, "why": why, "results": out}


REGISTRY["watch_steps"] = watch_steps


def _word_events(prod_dir: Path, prod: Production, blue: dict, song_id: str) -> dict:
    """The creator's word rules measured in the master (wordplan.learn), applied to this song (wordplan.plan).
    blue: blueprint with the master's words. Events carry sequence seconds (seqStart, seqEnd)."""
    from . import wordplan
    ref_id = blue["referenceSongId"]
    song_in = float(blue.get("songInSec") or 0.0)
    lead = float(blue.get("songStartSec") or 0.0)
    length = max((s["end"]["absSec"] for s in blue["slots"] if (s.get("end") or {}).get("absSec") is not None), default=0.0)
    layers = []
    for s in blue["slots"]:
        if s["role"] != "text" or s["start"].get("songSec") is None:
            continue
        t = s.get("text") or {}
        layers.append({"id": s["slotId"], "track": s["trackIndex"], "start": s["start"]["songSec"],
                       "end": s["end"]["songSec"], "text": t.get("original") if t.get("readable", True) else None})
    top = blue.get("referenceSequenceId")
    trans = [{"track": t["trackIndex"], "at": (t.get("cut") or t["start"])["songSec"], "name": t.get("name"),
              "matchName": t.get("matchName"), "durationSec": t.get("durationSec"), "alignment": t.get("alignment"),
              "singleSided": t.get("singleSided")}
             for t in blue.get("transitions") or []
             if t.get("trackKind") == "video" and (t.get("sequenceId") or top) == top and (t.get("cut") or t["start"]).get("songSec") is not None]
    ref_sung = wordplan.sung_words(load_lyrics(prod_dir, ref_id), song_in, song_in + length - lead)
    rules = wordplan.learn(layers, ref_sung, load_music(prod_dir, ref_id), song_in, trans)
    song = prod.song(song_id)
    start = (plan.song_start_point(song) if plan.song_start_point(song) is not None else song_in)
    end = start + length - lead
    tgt_sung = wordplan.sung_words(load_lyrics(prod_dir, song_id), start, end)
    from . import placements
    chosen = placements.load(prod_dir, song_id)
    out = wordplan.plan(rules, tgt_sung, load_music(prod_dir, song_id), start, end,
                        picked=placements.picked_words(chosen), emphasis_times=placements.impact_times(chosen, "emphasis"))
    seq0 = lead - start
    for e in out["events"]:
        e["seqStart"], e["seqEnd"] = round(e["start"] + seq0, 4), round(e["end"] + seq0, 4)
    for t in out["transitions"]:
        t["seqSec"] = round(t["at"] + seq0, 4)
    return {"rules": rules, **out, "layers": [l["id"] for l in layers], "masterWords": len(ref_sung), "songWords": len(tgt_sung)}


def word_plan(params, progress=None, cancel=None):
    """params: productionDir, songId. The new song's words built from scratch (see _word_events). Nothing changes."""
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    ref = read_json(prod_dir / "Metadata" / "Reference.json")
    blue = _with_master_words(prod_dir, read_json(ref["blueprintPath"]))
    return _word_events(prod_dir, prod, blue, params["songId"])


REGISTRY["word_plan"] = word_plan


def fix_from_note(params, progress=None, cancel=None):
    """params: root, note [, image]. The editor typed what is wrong (after watching the timeline): the fixes StyleCut
    can make for it (fixes.py). Returns {available, understood, reply, actions, info}; nothing changes here."""
    from . import fixes
    return fixes.plan_fix(Path(params["root"]), str(params.get("note") or "").strip(), params.get("image"))


REGISTRY["fix_from_note"] = fix_from_note


def _saved_ago(path: str | None) -> float | None:
    import time
    try:
        return max(0.0, time.time() - Path(path).stat().st_mtime) if path else None
    except OSError:
        return None


def learn_audit(params, progress=None, cancel=None):
    """params: productionDir, blueprintPath [, sessionId, reusedItems, phone=True]. The tool's own check of what it
    learned from the master and what is missing (learnaudit.py), written to Metadata/LearnAudit.json; open gaps the
    creator can answer go to the phone."""
    from . import learnaudit
    from .reasoning import load_config, provider_from_config
    prod_dir = Path(params["productionDir"])
    prod = Production.load(prod_dir)
    blue = read_json(params["blueprintPath"])
    learned_path = prod_dir / "Metadata" / LEARNED
    learned = read_json(learned_path) if learned_path.exists() else None
    if not learned or learned.get("blueprintId") != blue.get("blueprintId"):
        music = load_music(prod_dir, blue["referenceSongId"])
        learned = write_learned_techniques(prod_dir, prod, blue, music,
                                           song_movements(prod_dir, prod, blue["referenceSongId"], music))
    snaps = None
    if params.get("sessionId"):
        sdir = session_dir(prod_dir, params["sessionId"]) / "snapshots"
        snaps = [read_json(p) for p in sorted(sdir.glob("*.json"))[-40:]] if sdir.exists() else None
    root = _stylecut_root(prod_dir)
    provider = provider_from_config(load_config(root))
    res = learnaudit.audit(blue, prod, lyrics_doc=load_lyrics(prod_dir, blue["referenceSongId"]),
                           techniques=(learned or {}).get("techniques"), session_snapshots=snaps,
                           reused_items=params.get("reusedItems"), provider=provider,
                           project_saved_ago_sec=_saved_ago(params.get("projectPath")))
    atomic_write_json(prod_dir / "Metadata" / "LearnAudit.json", res)
    res["phoneItems"] = learnaudit.phone_items(root, prod_dir, res) if params.get("phone", True) else []
    return res


REGISTRY["learn_audit"] = learn_audit
