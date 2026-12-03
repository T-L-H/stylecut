import json
import subprocess
import threading
import time
import urllib.request

import numpy as np
import pytest
import soundfile as sf

from conftest import SR, synth_song
from test_music_sync import _room
from stylecut import server
from stylecut.production import Production
from stylecut.util import read_json


def _req(info, method, path, body=None, auth=True):
    r = urllib.request.Request(f"http://127.0.0.1:{info['port']}{path}", method=method,
                               data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json",
                                        **({"Authorization": f"Bearer {info['token']}"} if auth else {})})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _wait(info, jid, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        _, j = _req(info, "GET", f"/jobs/{jid}")
        if j["state"] in ("succeeded", "failed", "cancelled"):
            return j
        time.sleep(0.1)
    raise TimeoutError


@pytest.fixture
def production_dir(tmp_path):
    root = tmp_path / "StyleCut"
    prod_dir = root / "Productions" / "Promo"
    p = Production.create("Promo")
    s = p.add_song("Song One")
    ang = p.add_angle("Wide")
    p.ensure_folders(prod_dir)
    song = synth_song(124.0, 20, seed=7)
    audio_rel = f"Songs/{s['folderName']}/Audio/song.wav"
    sf.write(prod_dir / audio_rel, song, SR)
    a = p.add_asset("song_audio", "song.wav", relativePath=audio_rel, transferState="verified")
    s["audioAssetId"] = a["assetId"]
    # take: 3 s of pre-roll then the song as heard by the phone mic, muxed with a test-pattern video
    mic = _room(song, 3.0)
    wav = prod_dir / "mic.wav"
    sf.write(wav, mic, SR)
    take_rel = f"Songs/{s['folderName']}/{ang['folderName']}/take1.mov"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x568:rate=30",
                    "-i", str(wav), "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                    str(prod_dir / take_rel)], check=True)
    wav.unlink()
    t = p.add_take(s["songId"], ang["angleId"])
    t["assetId"] = p.add_asset("performance", "take1.mov", relativePath=take_rel, transferState="verified")["assetId"]
    # device clocks: recording started at host 1000.0, playback audible 3.0 s later (latency 0.18 calibrated)
    t["sync"] = {"clock": "mach_host_seconds", "playbackScheduledHostTime": 1002.82, "recordingStartHostTime": 1000.0,
                 "playbackStartSongPositionSec": 0.0, "audioRoute": {"outputLatencySec": 0.18, "isBluetooth": True},
                 "calibrationLatencySec": 0.0, "interruptions": []}
    p.save(prod_dir)
    return root, prod_dir, s["songId"], t["takeId"]


@pytest.fixture
def running(production_dir):
    root = production_dir[0]
    httpd, manager, fq = server.serve(root, port=0)
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    info = read_json(root / ".backend" / "server.json")
    yield info, production_dir
    httpd.shutdown()
    fq.stop.set()


def test_auth_and_health(running):
    info, _ = running
    assert _req(info, "GET", "/health", auth=False)[0] == 200
    assert _req(info, "GET", "/jobs/types", auth=False)[0] == 401
    code, body = _req(info, "POST", "/jobs", {"type": "nope"})
    assert code == 400


def test_probe_music_and_sync_over_http(running):
    info, (root, prod_dir, song_id, take_id) = running
    prod = Production.load(prod_dir)
    take_path = prod_dir / prod.asset(prod.take(take_id)["assetId"])["relativePath"]
    _, r = _req(info, "POST", "/jobs", {"type": "probe_media", "params": {"path": str(take_path)}})
    j = _wait(info, r["jobId"])
    assert j["state"] == "succeeded", j
    assert j["result"]["video"]["width"] == 320 and abs(j["result"]["video"]["frameRate"] - 30) < 0.01

    _, r = _req(info, "POST", "/jobs", {"type": "analyze_music", "params": {"productionDir": str(prod_dir), "songId": song_id}})
    j = _wait(info, r["jobId"])
    assert j["state"] == "succeeded", j.get("error")
    bpm = j["result"]["analysis"]["tempoBpm"]
    assert min(abs(bpm - 124), abs(bpm - 62), abs(bpm - 248)) < 3

    _, r = _req(info, "POST", "/jobs", {"type": "sync_take", "params": {"productionDir": str(prod_dir), "takeId": take_id}})
    j = _wait(info, r["jobId"])
    assert j["state"] == "succeeded", j.get("error")
    d = j["result"]["decision"]
    assert d["appliedSource"] == "signal_analysis", j["result"]
    assert abs(d["appliedOffsetSec"] - (-3.0)) < 0.03  # AAC encoder priming adds a few ms
    saved = Production.load(prod_dir).take(take_id)["sync"]
    assert saved["appliedSource"] == "signal_analysis"


def test_file_queue(running):
    info, (root, prod_dir, song_id, take_id) = running
    inbox = root / ".backend" / "queue" / "inbox"
    (inbox / "job-1.json").write_text(json.dumps({"type": "hash_file", "params": {"path": str(prod_dir / "Production.json")}}))
    out = root / ".backend" / "queue" / "outbox" / "job-1.json"
    end = time.time() + 20
    while time.time() < end:
        if out.exists():
            j = read_json(out)
            if j["state"] == "succeeded":
                assert len(j["result"]["sha256"]) == 64
                return
        time.sleep(0.1)
    pytest.fail("file queue did not complete")


def test_sync_prefers_the_takes_song_track(production_dir):
    """A Remote take with a second audio track (the app's own playback) syncs from that track, even when the mic
    hears no music at all (AirPods); the calibration part of the headphone delay is still applied."""
    from stylecut import workflows
    root, prod_dir, song_id, take_id = production_dir
    prod = Production.load(prod_dir)
    song_path = prod_dir / prod.asset(prod.song(song_id)["audioAssetId"])["relativePath"]
    song, _ = sf.read(song_path)
    rng = np.random.default_rng(3)
    mic = (rng.standard_normal(len(song) + 3 * SR) * 0.01).astype(np.float32)     # room tone only
    track = np.concatenate([np.zeros(int(3.2 * SR)), song]).astype(np.float32)     # song heard 3.2 s in
    mic_wav, track_wav = prod_dir / "mic.wav", prod_dir / "track.wav"
    sf.write(mic_wav, mic, SR)
    sf.write(track_wav, track, SR)
    take_path = prod_dir / prod.asset(prod.take(take_id)["assetId"])["relativePath"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x568:rate=30",
                    "-i", str(mic_wav), "-i", str(track_wav), "-map", "0:v", "-map", "1:a", "-map", "2:a", "-shortest",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(take_path)], check=True)
    t = prod.take(take_id)
    t["sync"]["calibrationLatencySec"] = 0.05
    prod.save(prod_dir)
    r = workflows.sync_take({"productionDir": str(prod_dir), "takeId": take_id})
    d = r["decision"]
    assert d["appliedSource"] == "song_track", r
    assert abs(d["appliedOffsetSec"] - (-3.25)) < 0.03, d
    assert Production.load(prod_dir).take(take_id)["sync"]["songTrack"]["confidence"] in ("high", "medium")
