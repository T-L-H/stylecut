# Weird-effects test

Can StyleCut learn unusual effects by watching you edit, and repeat them on another song?

Run `.venv/bin/python tools/effects_walkthrough.py` from the repo. You get 14 cards on the phone, also shown at the top of the StyleCut panel. Each one says exactly what to do in Premiere.

1. Open the Full Test project and press "Teach a new master".
2. Duplicate the master and rename it "Effects master". Start recording.
3. Edit it:
   - cut on your claps and points;
   - make a zoom punch with Scale keyframes, twice;
   - add unusual effects (one of them on 2 clips of the same angle);
   - set 200% speed on the b-roll;
   - add a text hit on a sung word;
   - add something of your own.
4. Stop recording, then Learn my style. Make song 2 (dance). Answer the phone questions, then Make again.
5. Compare the two sequences.

Type in each step's note what you did. `docs/EFFECTS_TEST_RESULTS.md` puts your notes next to three things:

- what StyleCut saw while recording;
- the rule it learned for each technique;
- whether the technique came back in song 2.

"Not right" stops the script (exit 3) so it can be fixed. Started again, it resumes at that step. `--check` is a dry run, `--report` rewrites the results, and `--reset` starts over.
