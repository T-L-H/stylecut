"""The "short2" benchmark: rebuild the creator's IMG_4955 edit (song RockWitU) for a new song, reusing the same footage.

    .venv/bin/python tools/make_benchmark_production.py [~/StyleCut/Productions/Benchmark_short2]

Songs: RockWitU (the master's song) and movinoug, starting at 0:16 (startAtSec; the creator's choice). One camera
setup; both songs' takes are IMG_4955.MOV (hard links: the creator's file is never changed or copied). The footage was
not filmed to movinoug, so its take gets the master's own song offset moved by the same amount as the song start:
every reused moment of footage stays the same moment, and the made edit ends where the master's footage ends.
Lyrics are not supplied: StyleCut transcribes both songs and asks on the phone about lines it is unsure of.
"""
import os
import shutil
import sys
from pathlib import Path

from stylecut.production import Production
from stylecut.util import sha256_file

FOOTAGE = Path.home() / "Downloads/IMG_4955.MOV"
ROCK = Path.home() / "Music/Music/Media.localized/Music/Unknown Artist/Unknown Album/RockWitU.m4a"
MOVIN = Path(sys.argv[2]) if len(sys.argv) > 2 else None
# From the master (IMG_4955 in short2_1): RockWitU's clip starts at sequence 0 with in-point 15.9807 s; the main
# IMG_4955.MOV clip starts at sequence 0 with in-point 38.4004 s -> song position at video time 0.
ROCK_IN, VIDEO_IN = 15.980685400754282, 38.400352601812486
START_AT = 16.0
# The master's own Premiere project items (short2_1 and its 2027 copy): its clips are this production's RockWitU take
# and song, so the master's footage clips become performance slots and its song the song track.
MASTER_ITEMS = {"video": "5bcf777e-3d76-44f7-a2a8-df7eb47f314a", "song": "7df0a758-999e-48f4-a0e2-917dbf8a6e3d"}


def link(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def main(dest: Path, movin: Path):
    if (dest / "Production.json").exists():
        sys.exit(f"{dest} already has a production; delete it first.")
    p = Production.create("Benchmark short2")
    cam = p.add_angle("Phone", description="IMG_4955, one continuous take (reused for every song)")
    p.ensure_folders(dest)
    off_a = ROCK_IN - VIDEO_IN
    for name, audio, start_at in (("RockWitU", ROCK, None), ("movinoug", movin, START_AT)):
        s = p.add_song(name, original_filename=audio.name)
        if start_at is not None:
            s["startAtSec"] = start_at
        p.ensure_folders(dest)
        rel = f"Songs/{s['folderName']}/Audio/{s['folderName']}{audio.suffix.lower()}"
        shutil.copy2(audio, dest / rel)
        a = p.add_asset("song_audio", Path(rel).name, relativePath=rel, transferState="verified", sha256=sha256_file(dest / rel))
        s["audioAssetId"] = a["assetId"]
        if start_at is None:
            a["premiereProjectItemIds"] = [MASTER_ITEMS["song"]]
        vrel = f"Songs/{s['folderName']}/{cam['folderName']}/IMG_4955.MOV"
        link(FOOTAGE, dest / vrel)
        v = p.add_asset("performance", "IMG_4955.MOV", relativePath=vrel, transferState="verified",
                        sha256=sha256_file(dest / vrel), video={"width": 2160, "height": 3840, "frameRate": 59.94})
        if start_at is None:
            v["premiereProjectItemIds"] = [MASTER_ITEMS["video"]]
        t = p.add_take(s["songId"], cam["angleId"], asset_id=v["assetId"],
                       notes="IMG_4955.MOV, the master's footage" + ("" if start_at is None else " (not filmed to this song)"))
        off = off_a + ((start_at - ROCK_IN) if start_at is not None else 0.0)
        t["sync"] = {"manualOffsetSec": round(off, 4), "appliedOffsetSec": round(off, 4), "method": "manual",
                     "interruptions": [], "frameRate": 59.94}
        p.set_preferred(t["takeId"])
    p.save(dest)
    print(f"Benchmark production written to {dest}")


if __name__ == "__main__":
    if not MOVIN:
        sys.exit("usage: make_benchmark_production.py <dest> <movinoug audio file>")
    main(Path(sys.argv[1]).expanduser(), MOVIN)
