"""Footage review (stylecut/footage.py): measured findings with timestamps and evidence, technical vs suggestion,
never changing a take, and learning only from the creator's answers."""
import json

import numpy as np
import pytest

from stylecut import footage

cv2 = pytest.importorskip("cv2")


def make_video(path, segments, fps=24, size=(360, 640)):
    """segments: list of (seconds, kind) with kind in sharp / blur / dark / shaky / bright."""
    w, h = size
    rng = np.random.default_rng(1)
    base = (rng.random((h + 80, w + 80)) * 255).astype(np.uint8)
    base = cv2.GaussianBlur(base, (3, 3), 0)
    base = cv2.cvtColor(base, cv2.COLOR_GRAY2BGR)
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    n = 0
    for secs, kind in segments:
        for i in range(int(secs * fps)):
            dx = dy = 40
            if kind == "shaky":
                dx, dy = 40 + int(rng.integers(-14, 15)), 40 + int(rng.integers(-14, 15))
            f = base[dy:dy + h, dx:dx + w].copy()
            if kind == "blur":
                f = cv2.GaussianBlur(f, (31, 31), 0)
            if kind == "dark":
                f = (f * 0.12).astype(np.uint8)
            if kind == "bright":
                f = np.clip(f.astype(np.int32) + 200, 0, 255).astype(np.uint8)
            out.write(f)
            n += 1
    out.release()
    return path


def checks(findings):
    return {f["check"] for f in findings}


def test_soft_dark_and_shaky_parts_are_found_with_timestamps_and_evidence(tmp_path):
    v = make_video(tmp_path / "t.mp4", [(3, "sharp"), (3, "blur"), (3, "sharp"), (3, "dark"), (3, "shaky"), (2, "bright")])
    m = footage.measure(v)
    f = footage.judge(m, {"takeId": "t1", "songId": "s", "angleId": "a"})
    by = {}
    for x in f:
        by.setdefault(x["check"], x)
    assert [x["check"] for x in f].count("soft_focus") == 1   # dark / blown-out parts are exposure findings, not focus
    assert "soft_focus" in by and 2.5 <= by["soft_focus"]["startSec"] <= 3.5 and 5.5 <= by["soft_focus"]["endSec"] <= 6.6
    assert by["soft_focus"]["evidence"]["pictureSharpness"] < by["soft_focus"]["evidence"]["takeSharpest"]
    assert "underexposed" in by and 8.5 <= by["underexposed"]["startSec"] <= 9.5
    assert "shaky" in by and 11.5 <= by["shaky"]["startSec"] <= 12.8
    assert {"overexposed", "clipped_highlights"} & checks(f)
    for x in f:   # every finding: a check, its category, technical or suggestion, a time range, numbers, plain text
        assert x["nature"] in ("technical", "suggestion") and x["category"] and x["evidence"] and x["text"]
        assert x["startSec"] is not None and x["endSec"] > x["startSec"]
    assert by["soft_focus"]["nature"] == "technical"


def test_a_clean_take_has_no_technical_issues(tmp_path):
    v = make_video(tmp_path / "ok.mp4", [(6, "sharp")])
    f = footage.judge(footage.measure(v), {"takeId": "ok"})
    assert not [x for x in f if x["nature"] == "technical" and x["severity"] == "issue"]
    assert checks(f) == {"no_face"}   # no face in a test pattern: a note, worded for b-roll too


def fake(samples_face, n=40, W=360, H=640):
    S = []
    for i in range(n):
        S.append({"t": i / 4, "sharp": 200.0, "luma": 120.0, "bgLuma": 120.0, "frameLuma": 120.0, "clipped": 0.0,
                  "crushed": 0.0, "face": samples_face(i), "shift": [0.0, 0.0], "diff": 1.0})
    return {"samples": S, "width": W, "height": H, "sampleFps": 4.0, "durationSec": n / 4}


def test_face_framing_head_cut_off_is_technical_headroom_is_a_suggestion():
    m = fake(lambda i: [140, 0, 80, 100] if i < 20 else [140, 300, 80, 100])   # 10 s: head cut off 5 s, then loose
    f = footage.judge(m, {"takeId": "x"})
    by = {x["check"]: x for x in f}
    assert by["head_cut_off"]["nature"] == "technical" and by["head_cut_off"]["endSec"] <= 5.3
    assert by["loose_headroom"]["nature"] == "suggestion" and by["loose_headroom"]["startSec"] >= 4.9
    assert "taste" in by["loose_headroom"]["text"]


def test_backlit_and_missing_face():
    m = fake(lambda i: [140, 100, 80, 100] if i < 20 else None)
    for s in m["samples"][:20]:
        s["luma"], s["bgLuma"] = 40.0, 190.0
    f = footage.judge(m, {"takeId": "x"})
    by = {x["check"]: x for x in f}
    assert by["backlit"]["evidence"]["faceBrightness"] == 40.0 and by["backlit"]["evidence"]["backgroundBrightness"] == 190.0
    assert by["no_face"]["startSec"] >= 4.9 and by["no_face"]["severity"] == "note"


def test_shot_variety_is_a_suggestion_per_song():
    takes = [{"takeId": "1", "songId": "s", "angleId": "a"}, {"takeId": "2", "songId": "s", "angleId": "b"}]
    sizes = {"1": {"size": "medium", "faceHeightPct": 12.0}, "2": {"size": "medium", "faceHeightPct": 10.5}}
    v = footage.variety(takes, sizes, {"s": "Song 1"}, {"a": "Wide", "b": "Side"})
    assert len(v) == 1 and v[0]["nature"] == "suggestion" and "Song 1" in v[0]["text"] and "12.0 %" in v[0]["text"]
    assert footage.variety(takes, {"1": {"size": "medium"}, "2": {"size": "close-up"}}, {}, {}) == []


def test_learning_only_from_explicit_answers_and_nothing_is_hidden(tmp_path):
    findings = {f"x:{i}": {"id": f"x:{i}", "check": "loose_headroom", "nature": "suggestion", "takeId": "t"} for i in range(4)}
    footage.record_feedback(tmp_path, {"x:0": False, "x:1": False}, findings)
    fresh = [{"id": "new", "check": "loose_headroom", "nature": "suggestion"}]
    assert footage.apply_feedback(fresh, footage.load_feedback(tmp_path))[0]["priority"] == "normal"
    footage.record_feedback(tmp_path, {"x:2": False, "unknown-id": False}, findings)
    doc = footage.load_feedback(tmp_path)
    assert len(doc["answers"]) == 3   # the unknown id is not evidence
    out = footage.apply_feedback([{"id": "new", "check": "loose_headroom", "nature": "suggestion"},
                                  {"id": "other", "check": "soft_focus", "nature": "technical"}], doc)
    assert out[0]["priority"] == "low" and "3 times" in out[0]["learnedFrom"]
    assert out[1]["priority"] == "normal" and len(out) == 2   # still listed, other checks untouched
    footage.record_feedback(tmp_path, {"x:0": True, "x:1": True, "x:3": True}, findings)   # answers can change
    assert footage.check_stance(footage.load_feedback(tmp_path))["loose_headroom"]["lowPriority"] is False


def test_review_job_measures_takes_never_changes_the_production_and_takes_feedback(tmp_path):
    from stylecut import workflows
    from stylecut.production import Production
    root = tmp_path / "StyleCut"
    prod_dir = root / "Productions" / "Review_Test"
    p = Production.create("Review Test")
    s = p.add_song("Song 1")["songId"]
    angles = [p.add_angle(n)["angleId"] for n in ("Wide", "Side")]
    for i, a in enumerate(angles):
        t = p.add_take(s, a, asset_filename=f"t{i}.mp4")
        asset = p.asset(t["assetId"])
        asset["relativePath"] = f"Songs/Song_1/t{i}.mp4"
        make_video((prod_dir / asset["relativePath"]).parent.mkdir(parents=True, exist_ok=True) or prod_dir / asset["relativePath"],
                   [(2, "sharp"), (2, "blur"), (2, "sharp")])
    p.add_take(s, angles[0], asset_filename="calib.mp4", notes="calibration take")   # never reviewed
    p.save(prod_dir)
    before = (prod_dir / "Production.json").read_bytes()

    r = workflows.REGISTRY["review_footage"]({"productionDir": str(prod_dir)})
    assert len(r["takes"]) == 2 and r["counts"]["technical"] >= 2
    assert (prod_dir / "Production.json").read_bytes() == before   # advice only: statuses and files untouched
    assert (prod_dir / "Metadata" / "FootageReview" / "Review.json").exists()
    soft = next(f for t in r["takes"] for f in t["findings"] if f["check"] == "soft_focus")

    again = workflows.REGISTRY["review_footage"]({"productionDir": str(prod_dir)})   # cached measurements, same findings
    assert [f["id"] for t in again["takes"] for f in t["findings"]] == [f["id"] for t in r["takes"] for f in t["findings"]]

    fb = workflows.REGISTRY["footage_feedback"]({"productionDir": str(prod_dir), "verdicts": {soft["id"]: False, "made-up": True}})
    assert fb["recorded"] == 1
    assert json.loads((root / "Profile" / "FootageReview.json").read_text())["answers"][0]["useful"] is False


def test_a_plain_area_without_a_face_is_not_called_soft():
    """Live finding 2026-12-04: the performer turned away, the centre of the frame was a plain wall (little detail),
    and the old rule called it soft focus. Only the whole picture, or a found face, losing sharpness counts now."""
    m = fake(lambda i: [140, 100, 80, 100] if i < 20 else None)
    for s in m["samples"]:
        s["frameSharp"] = 300.0
    for s in m["samples"][20:]:
        s["sharp"] = 20.0   # plain wall in the centre
    assert "soft_focus" not in checks(footage.judge(m, {"takeId": "x"}))
    for s in m["samples"][:10]:
        s["sharp"] = 30.0   # the face itself goes soft while the background stays sharp
    soft = [x for x in footage.judge(m, {"takeId": "x"}) if x["check"] == "soft_focus"]
    assert len(soft) == 1 and "Face out of focus" in soft[0]["text"] and soft[0]["endSec"] <= 2.6


def test_review_runs_through_the_real_job_runner(tmp_path):
    """Live 2026-12-04: the job runner passes a threading.Event as cancel and a one-argument progress."""
    import threading
    from stylecut import workflows
    from stylecut.production import Production
    prod_dir = tmp_path / "StyleCut" / "Productions" / "P"
    p = Production.create("P")
    t = p.add_take(p.add_song("S")["songId"], p.add_angle("A")["angleId"], asset_filename="t.mp4")
    p.asset(t["assetId"])["relativePath"] = "t.mp4"
    prod_dir.mkdir(parents=True)
    make_video(prod_dir / "t.mp4", [(2, "sharp")])
    p.save(prod_dir)
    seen = []
    r = workflows.REGISTRY["review_footage"]({"productionDir": str(prod_dir)}, progress=lambda v: seen.append(v),
                                             cancel=threading.Event())
    assert r["counts"]["takes"] == 1 and seen == [0.0]
