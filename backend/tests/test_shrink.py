"""Phone previews keep the edit's shape: a vertical export stays vertical (Premiere's small H.264 preset is a fixed
1280x720 and stretched vertical edits sideways)."""
import subprocess

import pytest

from stylecut import workflows


def _video(path, w, h):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={w}x{h}:rate=30:duration=1",
                    "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-shortest", str(path)], check=True)


@pytest.mark.parametrize("w,h,ew,eh", [(1080, 1920, 720, 1280), (1920, 1080, 1280, 720), (480, 640, 480, 640)])
def test_shrink_preview_keeps_shape(tmp_path, w, h, ew, eh):
    src, dst = tmp_path / "full.source.mp4", tmp_path / "preview.mp4"
    _video(src, w, h)
    r = workflows.REGISTRY["shrink_preview"]({"src": str(src), "dst": str(dst)})
    assert (r["width"], r["height"]) == (ew, eh)
    assert dst.exists() and not src.exists()


def test_shrink_preview_refuses_same_file(tmp_path):
    p = tmp_path / "a.mp4"
    _video(p, 320, 240)
    with pytest.raises(ValueError):
        workflows.shrink_preview({"src": str(p), "dst": str(p)})
    assert p.exists()


def test_media_ready_only_for_a_finished_movie(tmp_path):
    p = tmp_path / "a.mp4"
    assert workflows.REGISTRY["media_ready"]({"path": str(p)})["ready"] is False
    _video(p, 320, 240)
    data = p.read_bytes()
    (tmp_path / "half.mp4").write_bytes(data[: len(data) // 2])   # an export still being written
    assert workflows.REGISTRY["media_ready"]({"path": str(tmp_path / "half.mp4")})["ready"] is False
    r = workflows.REGISTRY["media_ready"]({"path": str(p)})
    assert r["ready"] is True and r["durationSec"] > 0.5


def test_shrink_waits_for_an_unfinished_export(tmp_path):
    src = tmp_path / "full.mp4"
    src.write_bytes(b"\0" * 1000)
    with pytest.raises(Exception, match="not a finished movie"):
        workflows.shrink_preview({"src": str(src), "dst": str(tmp_path / "p.mp4"), "waitSec": 1})
    assert src.exists()
