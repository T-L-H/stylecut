# Full process test results

Guided end-to-end test (`tools/e2e_walkthrough.py`), started 2026-12-12T10:37:47+00:00. One row per step: what you answered on the phone, your note, and what the Mac checked by itself.

| Step | Your answer | Your note | Mac check |
|---|---|---|---|
| 1 · You can see this | Looks right · 10:38:41 UTC |  |  |
| 2 · Set up “Full Test” | Looks right · 10:40:32 UTC |  | ✓ 2 songs (2 with audio, 2 with a part picked), 2 camera setups |
| 3 · Record song 1 on both angles | Looks right · 10:43:46 UTC |  | ✓ movinoug / Wide 22.7 s (song part is 30 s), movinoug / Close 22.7 s (song part is 30 s) |
| 4 · Song 2, with one re-record | Looks right · 10:46:23 UTC |  | ✓ movinoug / Wide 22.7 s (song part is 30 s), movinoug / Close 22.7 s (song part is 30 s), dance / Wide 30.9 s, dance / Close 30.9 s · 1 re-recorded take(s) |
| 5 · Record b-roll | Looks right · 10:47:19 UTC |  | ✓ 1 clip(s); newest Shared/broll/B_roll_1_0e237f62.mov: 17.0 s, 1080x1920 hevc, 1 audio track(s) |
| 6 · Pick your takes | Looks right · 10:48:55 UTC |  |  |
| 7 · Filed on the Mac | Looks right · 10:49:32 UTC |  | ✓ 5 take(s) filed by song and camera setup |
| 8 · Into Premiere | Looks right · 10:54:20 UTC |  |  |
| 9 · Teach your style | Looks right · 11:02:48 UTC |  | ✓ session f7a3bd2d: stopped, 56 events, 9 Premiere snapshots |
| 10 · Let it learn | Looks right · 11:04:06 UTC |  | ✓ learned from “movinoug_Wide_T1_8671a1a7” (2023fb20/v1.json) |
| 11 · Make song 2 | Looks right · 11:10:02 UTC |  | ✓ dance - StyleCut (11 clips, 1 warnings, made 2×) |
| 12 · Approve on the phone | Looks right · 11:13:07 UTC |  | ✓ Exports/dance - StyleCut.mp4: 34.0 s, 1080x1920 h264, 1 audio track(s) |
| 13 · The finished video | Looks right · 11:13:30 UTC |  |  |
| 14 · Anything else? | Looks right · 11:13:44 UTC |  |  |

Raw answers and checks: `~/StyleCut/.backend/walkthrough/e2e_state.json`.

## Overnight run, 2026-12-12: what was tested and what was fixed

The whole process was run end to end: phone app in the iPhone 16 Pro simulator, Premiere Pro 2027 with a new empty
"Full Test" project. The simulator has no camera, so a simulator-only stand-in (`SimCamera` in
`apple/Remote/Recorder.swift`) writes real phone footage from the app's Documents/SimCamera folder as each take, as
long as the take ran, with its mic track. Everything else (song playback, filing, transfer to the Mac, import,
teaching, learning, making, approving, exporting) ran for real. All 14 steps passed.

### Bugs found and fixed

| # | Where | What happened | Fix |
|---|---|---|---|
| 1 | Backend: make song 2 | **Song 2 came out as an empty sequence**, and the panel said "1 of 1 songs made". The phone recorded only a 30 s part of each song (`recordEndSec`). StyleCut matched the master's clips to song 2 by section names (verse/chorus vs intro/B/C/bridge/outro), found none in common, and left every clip out. | A recorded part is now the song's start point, the same as a chosen start (`plan.song_start_point`). A song where nothing could be placed is marked empty, not built, and the panel says why. |
| 2 | Panel: teach step | Recording how you edit was only offered at the very end, after "Mark reused", once the edit was already done. | Right after you pick the master, the main button is "Start recording my edit" (or "I already edited it"). |
| 3 | Panel: reload | After the panel reloaded, a song that was made, approved and exported showed as "1 song to make" again. | Made songs and their phone approvals are read back from Metadata/Generated and the phone's questions (`src/restorePlans.js`). |
| 4 | Panel: made sequence | Song 2's clips were labelled with the master's file names ("movinoug_Wide_T1…") while playing dance takes. | Clips are named after the file they play. |
| 5 | Panel: production list | Each production's name was drawn on top of its details line. | Rows no longer squash. |
| 6 | Backend/panel: warnings | "Words: no on-screen word could be matched" was shown for an edit with no words on screen. | That warning only appears when the master has words. |
| 7 | Panel | "1 songs to make". | "1 song to make". |
| 8 | Phone: questions | 73 open questions, none saying which shoot they came from; "Is this what you sing?" rows looked identical. | New questions carry the production name, and lyric questions carry the song name; the row shows both. |
| 9 | Phone: b-roll | The b-roll preview sheet had no way to close except swiping down. | Done button. |
| 10 | Phone: test card | The phone didn't pin the walkthrough's step cards. | Fixed. |
| 11 | Walkthrough | Step 3 said "song 1 on both angles", but the app goes song by song on setup 1, then asks you to move the camera. | Steps 3 and 4 follow the app's order; the setup-1 check checks every song on setup 1. |

### Still open (not fixed tonight)

- ~~Old questions on the phone~~ and ~~approvals hard to find~~: fixed the next morning (see below).
- **Test card reopens.** The panel's test card opens again on every new step and after every reload.
- **Recording on the simulator.** The stand-in rotates footage per take, not per camera setup (take 3 reused setup 1's clip), and takes ran about 0.9 s past the 30 s part (stop latency). The AVKit full-screen button didn't respond to simulator taps, and the player showed a muted icon (simulator audio; nothing in the code mutes it).
- **Sync not checked.** Picture-to-song sync can't be judged with stand-in footage, because it wasn't performed to these songs. The export matched the master's structure exactly: Close 0–5 s, Wide 5–10 s, Close in Black & White 10–15 s, Wide, then the b-roll at 17 s.
- **Two sequences with the same name.** "Make again" makes a second sequence with the same name ("dance - StyleCut").

### Follow-up, 2026-12-12 morning: phone questions and approvals

- **Approvals inside a production.** A banner, "An edit is ready to approve · Watch", sits above the tabs of the
  production it belongs to. Watch opens the approval; after approving, the banner goes away and the export happens
  (checked live: `dance - StyleCut (2).mp4`). The first version covered the "Setup 1 of 2" card; it now sits above the tabs.
- **Question list.** It now shows "Ready to approve" first, then the last day's questions. Older ones fold into
  "Older questions (47)". The Productions badge counts only approvals and the last day's questions (72 → 13).
- **Superseded questions are withdrawn.** When a song is made again, open questions about its previous edit
  (approval, masks, "like this?") are marked withdrawn. Files are kept.
- **No lyric questions without words.** "Is this what you sing?" is only asked when the master has words on screen.
  Tonight's 12 lyric questions for Full Test (master without text) were marked withdrawn.
- One simulator hiccup: after tapping Back during a push, the Questions row stopped responding until the app was
  relaunched. Not seen again.
