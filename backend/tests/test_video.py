import subprocess

import pytest

from stylecut import video


@pytest.fixture
def clip(tmp_path):
    """1 s black, 2 s test pattern, 3 s grey with a box bobbing on the right side."""
    out = tmp_path / "clip.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "color=c=black:s=640x360:r=30:d=1",
        "-f", "lavfi", "-i", "testsrc=s=640x360:r=30:d=2",
        "-f", "lavfi", "-i", "color=c=gray:s=640x360:r=30:d=3",
        "-filter_complex",
        "[2:v]drawbox=x='460+30*sin(12*t)':y='120+20*cos(9*t)':w=60:h=60:color=white:t=fill[box];"
        "[0:v][1:v][box]concat=n=3:v=1:a=0[v]",
        "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out)], check=True)
    return out


def test_analyze_cuts_black_motion(clip):
    a = video.analyze(clip, sample_fps=10)
    assert a["width"] == 640 and a["height"] == 360
    assert a["blackSpans"] and a["blackSpans"][0]["startSec"] == 0.0 and a["blackSpans"][0]["endSec"] >= 0.8
    assert any(abs(c - 1.0) < 0.15 for c in a["sceneCuts"]), a["sceneCuts"]
    assert any(abs(c - 3.0) < 0.15 for c in a["sceneCuts"]), a["sceneCuts"]
    s = a["subject"]
    # the moving box dominates motion in the last 3 s; testsrc's moving counter is near the bottom-left
    assert s["source"] in ("motion", "face")
    assert a["decodeErrors"] == 0


def test_reframe_keeps_subject_and_covers_frame():
    # 16:9 source (1920x1080) into a 9:16 frame (1080x1920), subject on the right third
    r = video.reframe(1920, 1080, 1080, 1920, {"center": [0.7, 0.4], "source": "face", "confidence": "high"})
    assert r["scalePercent"] == pytest.approx(177.778, abs=0.01)   # cover: 1920/1080
    vis = r["visibleSourceRect"]
    assert 0 <= vis["x"] <= 1 - vis["w"] + 1e-6 and 0 <= vis["y"] <= 1 - vis["h"] + 1e-6
    assert abs(r["subjectInFrame"][0] - 0.5) < 0.02                 # subject centred horizontally
    # subject at the far edge: pan is clamped so no empty frame shows
    r2 = video.reframe(1920, 1080, 1080, 1920, {"center": [0.99, 0.5], "source": "motion"})
    assert r2["visibleSourceRect"]["x"] + r2["visibleSourceRect"]["w"] == pytest.approx(1.0, abs=1e-3)
    assert video.target_frame(1080, 1920, {"width": 16, "height": 9}) == (1920, 1080)
