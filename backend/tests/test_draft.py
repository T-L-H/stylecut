import subprocess

from stylecut import draft, media


def pl(role, start, end, track, path=None, src_in=0.0, kind="video", name=None):
    return {"role": role, "startSec": start, "endSec": end, "trackIndex": track, "trackKind": kind,
            "mediaPath": path, "sourceInSec": src_in, "name": name or role}


PLAN = {"referenceFrame": {"width": 1080, "height": 1920}, "placements": [
    pl("song_audio", 2.0, 14.0, 0, "a.wav", kind="audio"),
    pl("performance", 2.0, 6.0, 0, "w.mp4", 1.0, name="Wide"),
    pl("performance", 6.0, 10.0, 0, "c.mp4", 0.5, name="Close"),
    pl("shared", 4.0, 5.0, 1, "w.mp4", 0.0, name="Intro"),
    pl("text", 3.0, 5.0, 2, None, name="Title"),
]}


def test_segments_show_the_top_visible_clip_and_gaps():
    segs = draft.segments(PLAN, 2.0, 12.0)
    assert [(s["start"], s["end"], (s["placement"] or {}).get("name")) for s in segs] == [
        (2.0, 4.0, "Wide"), (4.0, 5.0, "Intro"), (5.0, 6.0, "Wide"), (6.0, 10.0, "Close"), (10.0, 12.0, None)]
    assert draft.song_to_seq(PLAN)[0] == 2.0


def test_pick_window_starts_just_before_the_first_chorus():
    m = {"durationSec": 90, "sections": [{"label": "verse", "startSec": 0, "endSec": 30},
                                         {"label": "chorus", "startSec": 30, "endSec": 50}]}
    assert draft.pick_window(m) == (28.0, 20.0, "the chorus at 0:30")
    assert draft.pick_window(None)[0] == 0.0


def test_render_rough_cut_with_song_audio(tmp_path):
    ff = media._bin("ffmpeg")
    for name, src in (("w.mp4", "testsrc=size=320x568:rate=30"), ("c.mp4", "smptebars=size=320x568:rate=30")):
        subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", src, "-t", "12", "-pix_fmt", "yuv420p",
                        str(tmp_path / name)], check=True)
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=14", str(tmp_path / "a.wav")],
                   check=True)
    out = draft.render(PLAN, tmp_path, tmp_path / "out" / "r.mp4", 0.0, 10.0)
    info = media.probe(out["path"])
    assert abs(info["durationSec"] - 10.0) < 0.3
    assert info.get("hasAudio") or media.audio_stream_count(out["path"]) == 1
    assert out["cuts"] == [2.0, 3.0, 4.0, 8.0] and out["clips"][-1] is None and out["missing"] == []
    assert "not drawn" in out["note"]
