# Full process test: guided walkthrough

This test runs the whole StyleCut process once, from start to finish:

1. Set up a production on the phone.
2. Record takes and b-roll.
3. Send everything to the Mac, which files it.
4. Import it into Premiere.
5. Teach your style on one song.
6. StyleCut makes the other song in your style.
7. Approve it on the phone.
8. Check the finished video on the Mac.

It takes about 30–45 minutes, and you can stop at any step and pick it up later.

## How it works

The Mac sends one step at a time to StyleCut Remote. Each step shows up on your phone as a card:

- The card is pinned at the top of every screen. It's also under **Questions from Premiere**.
- **Hide** folds the card away while you do the step. **Show** brings it back.
- Each card says what to do. When you've done it, answer:
  - **Looks right**: it worked.
  - **Not right**: something's wrong. Add a note saying what.
  - **Skip for now**: you want to move on.
- The same card also shows at the top of the StyleCut panel in Premiere, so you can answer at whichever one you're at. Answer in one place and the card goes away in both.

The Mac checks what it can by itself:

- the setup arrived
- each song has a take from each camera angle, with video and your mic
- the b-roll is in Shared/broll
- the files are in the right folders
- your editing session was recorded
- it learned your style
- song 2 was made
- the exported movie is there, with sound and the right length

Everything is written to `docs/E2E_TEST_RESULTS.md`.

## When something is wrong

The script stops at that step when either:

- you answer **Not right**, or
- a Mac check fails (for example, a take never arrived).

It then wakes Claude in the session that started it. Claude reads your note and the Mac's check, fixes the problem, and restarts the script. The same step comes back on your phone as a new card, and the steps you already finished are kept.

## Before you start (at the Mac)

1. Make sure **StyleCut Bridge** is running and the phone is paired. The phone and the Mac must be on the same Wi-Fi.
2. Have your AirPods and 2 short songs (audio files) ready on the phone.
3. Start the script in Terminal:

   ```bash
   cd ~/stylecut && .venv/bin/python tools/e2e_walkthrough.py
   ```

   - Add `--reset` to start over from step 1.
   - Or ask Claude to start it. Then Claude is woken up if a step fails.
4. Step 1 then shows up on the phone.

## The 14 steps

| Step | What you do |
|---|---|
| 1 | Check that the card reached your phone. |
| 2 | Tap +, answer the setup questions and name the production **“Full Test”**. Choose 2 angles, b-roll Yes, 2 songs and a part of each. |
| 3 | Record song 1 on both angles. |
| 4 | Record song 2 on both angles, and use Re-record once. |
| 5 | Record a b-roll clip (no music). |
| 6 | Pick your takes and play one full screen. |
| 7 | Check how the files are laid out on the Mac. |
| 8 | In a new Premiere project, import the production. |
| 9 | Teach your style: record yourself editing song 1. |
| 10 | Let StyleCut learn your style. |
| 11 | StyleCut makes song 2. |
| 12 | Watch song 2 on the phone and approve it, which exports it. |
| 13 | Check the finished video. |
| 14 | Anything else you noticed. |

## Your real work is safe

- Use only the **“Full Test”** production.
- In step 8, make a **new, empty** Premiere project named “Full Test”. Your real projects are never opened or changed.
- Nothing is exported except the song 2 edit, and only when you approve it. It goes in the Full Test folder's Exports.

## Checking the checks without the phone

This runs every Mac check against a production that already exists. Nothing is sent to the phone:

```bash
.venv/bin/python tools/e2e_walkthrough.py --check "Demo"
```
