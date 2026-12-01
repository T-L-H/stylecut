"""Create a synthetic StyleCut production for testing the Premiere mechanics without real footage.

    .venv/bin/python tools/make_demo_production.py [~/StyleCut/Productions/Demo]

Two songs (different tempo + structure), two angles, one take per song/angle (portrait 1080x1920,
30 fps, a moving "performer" box, the song as room audio with 2 s pre-roll), a shared intro clip,
and an .lrc lyrics file per song. Everything is marked verified with SHA-256, like a real transfer.
"""
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from stylecut.production import Production
from stylecut.util import sha256_file

SR = 44100


def tone(freq, dur, amp):
    t = np.arange(int(dur * SR)) / SR
    return amp * np.exp(-t * 14) * np.sin(2 * np.pi * freq * t)


def song(bpm, sections, seed):
    """sections: list of (label, bars, base_freq). Drums on every beat, a melody per section type."""
    beat = 60 / bpm
    total = sum(b for _, b, _ in sections) * 4 * beat
    y = np.zeros(int((total + 1) * SR))
    rng = np.random.default_rng(seed)
    melodies = {}
    bar = 0
    for label, bars, f in sections:
        mel = melodies.setdefault(label, rng.choice([1, 1.125, 1.25, 1.333, 1.5, 1.667], size=(bars, 4)))
        for b in range(bars):
            for k in range(4):
                i = int(((bar + b) * 4 + k) * beat * SR)
                for seg in (tone(55 if k == 0 else 1800, 0.15, 0.8 if k == 0 else 0.25), tone(f * mel[b % len(mel), k], beat * 0.9, 0.22)):
                    y[i:i + len(seg)] += seg[: len(y) - i]
        bar += bars
    return (y / np.abs(y).max() * 0.8).astype(np.float32), total


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def take_video(out: Path, label: str, audio: Path, duration: float, x_phase: float):
    # a bobbing light rectangle stands in for the performer (gives motion-based subject detection something to find)
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=1080x1920:r=30:d={duration}",
           "-i", str(audio),
           "-vf", f"drawbox=x='420+120*sin(1.3*t+{x_phase})':y='700+60*cos(1.7*t)':w=240:h=420:color=white@0.9:t=fill,"
                  f"drawtext=text='{label}':fontcolor=white:fontsize=64:x=40:y=60:box=1:boxcolor=black@0.6",
           "-shortest", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out))


def room(y, delay):
    from scipy import signal as sg
    out = np.concatenate([np.zeros(int(delay * SR), np.float32), y])
    b, a = sg.butter(2, 150 / (SR / 2), "highpass")
    out = sg.lfilter(b, a, out) * 0.6 + np.random.default_rng(0).normal(0, 0.01, len(out))
    return out.astype(np.float32)


def main(dest: Path):
    if (dest / "Production.json").exists():
        sys.exit(f"{dest} already has a production; delete it first.")
    p = Production.create("Demo")
    songs = {
        "Demo Song A": (120, [("intro", 2, 220), ("verse", 4, 300), ("chorus", 4, 600), ("verse", 4, 300), ("chorus", 4, 600)], 1),
        "Demo Song B": (140, [("intro", 2, 260), ("verse", 6, 340), ("chorus", 4, 700), ("verse", 4, 340), ("chorus", 4, 700)], 2),
    }
    lyrics = {
        "Demo Song A": ["We run through the city lights", "Never looking back tonight", "Hold on, hold on forever",
                        "Under neon skies we fly", "Hold on, hold on forever"],
        "Demo Song B": ["Dancing in the pouring rain", "Calling out your name again", "Fire in the night, burn bright",
                        "Every road leads back to you", "Fire in the night, burn bright"],
    }
    wide, close = p.add_angle("Wide", description="Full body, tripod at chest height"), p.add_angle("Close", description="Face and shoulders")
    p.ensure_folders(dest)
    for name, (bpm, sections, seed) in songs.items():
        s = p.add_song(name)
        y, dur = song(bpm, sections, seed)
        p.ensure_folders(dest)
        audio_rel = f"Songs/{s['folderName']}/Audio/{s['folderName']}.wav"
        sf.write(dest / audio_rel, y, SR)
        a = p.add_asset("song_audio", Path(audio_rel).name, relativePath=audio_rel, transferState="verified",
                        sha256=sha256_file(dest / audio_rel), durationSec=round(dur, 3))
        s["audioAssetId"], s["durationSec"], s["originalFilename"] = a["assetId"], round(len(y) / SR, 3), Path(audio_rel).name
        # lyrics: one line per section after the intro, sung on the first downbeat
        beat = 60 / bpm
        t, lrc = sections[0][1] * 4 * beat, []
        for (label, bars, _), line in zip(sections[1:], lyrics[name]):
            lrc.append(f"[{int(t // 60):02d}:{t % 60:05.2f}]{line}")
            t += bars * 4 * beat
        (dest / f"Songs/{s['folderName']}/Audio/{s['folderName']}.lrc").write_text("\n".join(lrc) + "\n")
        mic = dest / ".tmp-mic.wav"
        sf.write(mic, room(y, 2.0), SR)
        for i, ang in enumerate((wide, close)):
            rel = f"Songs/{s['folderName']}/{ang['folderName']}/{s['folderName']}_{ang['folderName']}_T1.mov"
            take_video(dest / rel, f"{name} - {ang['name']}", mic, dur + 2.5, i * 1.7)
            asset = p.add_asset("performance", Path(rel).name, relativePath=rel, transferState="verified",
                                sha256=sha256_file(dest / rel), video={"width": 1080, "height": 1920, "frameRate": 30.0})
            t_ = p.add_take(s["songId"], ang["angleId"], asset_id=asset["assetId"])
            # device clocks as the iPhone would record them: music audible 2.0 s after the first frame
            t_["sync"] = {"clock": "mach_host_seconds", "recordingStartHostTime": 1000.0, "playbackScheduledHostTime": 1001.85,
                          "playbackStartSongPositionSec": 0.0, "audioRoute": {"outputLatencySec": 0.15, "isBluetooth": True,
                                                                               "outputPortName": "Demo AirPods"},
                          "calibrationLatencySec": 0.0, "interruptions": [], "frameRate": 30.0}
            p.set_preferred(t_["takeId"])
        mic.unlink()
    intro_rel = "Shared/intro/City_Intro.mov"
    (dest / "Shared/intro").mkdir(parents=True, exist_ok=True)
    ffmpeg("-f", "lavfi", "-i", "gradients=s=1080x1920:r=30:d=6:speed=0.02", "-vf",
           "drawtext=text='CITY INTRO (shared)':fontcolor=white:fontsize=72:x=(w-tw)/2:y=h/2",
           "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(dest / intro_rel))
    p.add_shared_asset("City_Intro.mov", "intro", [s["songId"] for s in p.songs])
    intro = p.assets[-1]
    intro.update(relativePath=intro_rel, transferState="verified", sha256=sha256_file(dest / intro_rel),
                 video={"width": 1080, "height": 1920, "frameRate": 30.0})
    p.save(dest)
    print(f"Demo production written to {dest}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else Path.home() / "StyleCut/Productions/Demo")
