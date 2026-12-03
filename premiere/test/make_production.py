"""Create a small production on disk for the panel integration test (uses the real backend code)."""
import json
import sys
from pathlib import Path

from stylecut.production import Production
from stylecut.util import atomic_write_json


def music(bpm, sections):
    period = 60.0 / bpm
    n = sum(b for _, b in sections) * 4
    beats = [round(i * period, 6) for i in range(n)]
    secs, t = [], 0.0
    for label, bars in sections:
        secs.append({"startSec": t, "endSec": t + bars * 4 * period, "cluster": label[0].upper(), "label": label,
                     "labelSource": "user", "meanEnergy": 0.1})
        t += bars * 4 * period
    return {"schemaVersion": 1, "durationSec": t, "tempoBpm": bpm, "beatTimes": beats, "beatsPerBar": 4,
            "downbeatTimes": beats[::4], "downbeatConfidence": "high", "sections": secs, "tempoCandidates": [],
            "onsetTimes": [], "energy": {"hopSec": 0.02, "rms": []}, "manualCorrections": {}, "estimates": True}


def main(out):
    out = Path(out)
    p = Production.create("Panel Test")
    s1, s2 = p.add_song("Song One"), p.add_song("Song Two")
    wide, close = p.add_angle("Wide"), p.add_angle("Close")
    p.ensure_folders(out)
    ids = {"songs": [s1["songId"], s2["songId"]], "angles": [wide["angleId"], close["angleId"]], "takes": {}}
    for s in (s1, s2):
        rel = f"Songs/{s['folderName']}/Audio/{s['folderName']}.wav"
        (out / rel).write_bytes(b"")
        a = p.add_asset("song_audio", Path(rel).name, relativePath=rel, transferState="verified")
        s["audioAssetId"] = a["assetId"]
        for ang in (wide, close):
            rel = f"Songs/{s['folderName']}/{ang['folderName']}/take1.mov"
            (out / rel).write_bytes(b"")
            asset = p.add_asset("performance", "take1.mov", relativePath=rel, transferState="verified",
                                video={"width": 1080, "height": 1920, "frameRate": 30.0})
            t = p.add_take(s["songId"], ang["angleId"], asset_id=asset["assetId"])
            t["sync"] = {"appliedOffsetSec": -2.0, "appliedSource": "signal_analysis"}
            p.set_preferred(t["takeId"])
            ids["takes"][f"{s['folderName']}/{ang['folderName']}"] = t["takeId"]
    intro = p.add_shared_asset("intro.mov", "intro", [s1["songId"], s2["songId"]])
    intro["relativePath"] = "Shared/intro/intro.mov"
    intro["transferState"] = "verified"
    (out / "Shared/intro").mkdir(parents=True, exist_ok=True)
    (out / intro["relativePath"]).write_bytes(b"")
    p.save(out)
    atomic_write_json(out / "Metadata/MusicAnalysis" / f"{s1['songId']}.json", music(120, [("verse", 4), ("chorus", 4), ("verse", 4)]))
    atomic_write_json(out / "Metadata/MusicAnalysis" / f"{s2['songId']}.json", music(150, [("verse", 6), ("chorus", 4), ("verse", 4)]))
    print(json.dumps(ids))


# 8 songs x 4 camera setups: different tempos and structures (extra choruses, a bridge, an intro the master does not
# have, a long verse); "Song Seven" has no take from the Top setup.
SCALE_SONGS = [
    ("Song One", 120, [("verse", 4), ("chorus", 4), ("verse", 4), ("chorus", 4)]),
    ("Song Two", 150, [("verse", 6), ("chorus", 4), ("verse", 4), ("chorus", 4)]),
    ("Song Three", 96, [("verse", 2), ("chorus", 4), ("bridge", 2), ("chorus", 4)]),
    ("Song Four", 132, [("intro", 1), ("verse", 4), ("chorus", 4), ("verse", 4), ("chorus", 4)]),
    ("Song Five", 100, [("verse", 4), ("chorus", 8)]),
    ("Song Six", 140, [("verse", 4), ("chorus", 4), ("verse", 4), ("chorus", 4)]),
    ("Song Seven", 110, [("verse", 8), ("chorus", 4)]),
    ("Song Eight", 160, [("verse", 4), ("chorus", 4), ("verse", 4), ("chorus", 4), ("chorus", 4)]),
]
SCALE_ANGLES = ["Wide", "Close", "Side", "Top"]


def scale(out):
    out = Path(out)
    p = Production.create("Scale Test")
    songs = [p.add_song(n) for n, _, _ in SCALE_SONGS]
    angles = [p.add_angle(n) for n in SCALE_ANGLES]
    p.ensure_folders(out)
    ids = {"songs": [s["songId"] for s in songs], "angles": [a["angleId"] for a in angles], "takes": {}}
    for s in songs:
        rel = f"Songs/{s['folderName']}/Audio/{s['folderName']}.wav"
        (out / rel).write_bytes(b"")
        s["audioAssetId"] = p.add_asset("song_audio", Path(rel).name, relativePath=rel, transferState="verified")["assetId"]
        for ang in angles:
            if s["name"] == "Song Seven" and ang["name"] == "Top":
                continue
            rel = f"Songs/{s['folderName']}/{ang['folderName']}/take1.mov"
            (out / rel).write_bytes(b"")
            asset = p.add_asset("performance", "take1.mov", relativePath=rel, transferState="verified",
                                video={"width": 1080, "height": 1920, "frameRate": 30.0})
            t = p.add_take(s["songId"], ang["angleId"], asset_id=asset["assetId"])
            t["sync"] = {"appliedOffsetSec": -2.0, "appliedSource": "signal_analysis"}
            p.set_preferred(t["takeId"])
            ids["takes"][f"{s['folderName']}/{ang['folderName']}"] = t["takeId"]
    intro = p.add_shared_asset("intro.mov", "intro", [s["songId"] for s in songs])
    intro["relativePath"] = "Shared/intro/intro.mov"
    intro["transferState"] = "verified"
    (out / "Shared/intro").mkdir(parents=True, exist_ok=True)
    (out / intro["relativePath"]).write_bytes(b"")
    p.save(out)
    ids["music"] = {}
    for s, (_, bpm, secs) in zip(songs, SCALE_SONGS):
        m = music(bpm, secs)
        atomic_write_json(out / "Metadata/MusicAnalysis" / f"{s['songId']}.json", m)
        ids["music"][s["songId"]] = m
    print(json.dumps(ids))


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[2] == "--scale":
        scale(sys.argv[1])
    else:
        main(sys.argv[1])
