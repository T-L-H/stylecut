# Real iPhone test: guided walkthrough

The test runs on the phone itself. The Mac sends one step at a time to StyleCut Remote. The current step pops up as a
card pinned at the top of every screen (also under **Questions from Premiere**), so you can read it while you do it;
**Hide** folds it into a slim bar and the next step opens it again by itself. Each step says what to do; answer **Looks right** / **Not right** (with a note) or **Skip for now**. The Mac checks
what it can by itself (takes that arrived, their length and audio tracks, how far a tap landed from a target) and
writes everything to `docs/IPHONE_TEST_RESULTS.md`. About 20–30 minutes, and you can stop and pick it up later.

## When something is wrong

Answer **Not right** with a short note (or a check on the Mac fails, e.g. a take never arrived): the script stops there
and wakes Claude in the session that started it, who reads your note and the Mac's check, fixes it, and restarts the
script. The same step comes back on your phone as a new question; the steps before it are kept. If Claude's session
is closed, nothing is lost: send a message in that session, or restart the script yourself (below).

## Before you start (at the Mac, once)

1. Plug in the iPhone, open `apple/StyleCut.xcodeproj` in Xcode, pick the **StyleCutRemote** scheme and your iPhone,
   press Run (Xcode may ask you to pick your team under Signing; the app installs and opens).
2. Make sure **StyleCut Bridge** is running on the Mac and both are on the same Wi-Fi.
3. When StyleCut Remote first opens, iPhone asks to find devices on your local network: tap **Allow** (without it the
   phone can never see the Mac). It also asks for camera, microphone and Photos when you first record: allow all three.
   If you tapped Don't Allow: iPhone Settings → StyleCut Remote → turn on Local Network (and Camera/Microphone).
4. If the phone is not paired yet: Bridge → pairing code, then scan it in StyleCut Remote.
5. The walkthrough script is already waiting on the Mac. If step 1 is not on your phone (the Mac restarted, or the
   session was closed), start it in Terminal with `cd ~/stylecut && .venv/bin/python tools/iphone_walkthrough.py`
   (add `--reset` to start over). The Mac is kept awake while the script runs.
6. If step 1 never shows up: check the Questions list says "Connected to <your Mac>" (not "Looking for…"); if it is
   looking, the usual causes are Local Network turned off for the app, or the phone and Mac on different Wi-Fi.

## What it covers (15 steps)

Pairing and the Mac link · the tutorial · making a production with songs, setups and reference photos · recording
with AirPods (song track saved alongside) · a take that finishes sending while the phone is locked · the "move the
camera" card · a calibration take · Progress and Takes · notifications while locked · tap accuracy on a picture ·
watching an edit and "Needs changes" · "What I learned" with clips · Strict or Adaptive · anything else you noticed.

The videos in steps 12–14 are test patterns made on the Mac, not your footage, and nothing is exported. Use the
**“iPhone Test”** production only; your real productions and Premiere projects are not touched.
