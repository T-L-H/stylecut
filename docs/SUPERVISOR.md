# The supervisor: an AI that watches every UI Assist run

Status: phase 1 (2026-12-10). Owner of the idea: the creator — "it needs to monitor and do the thinking … and the
vision AT ALL TIMES". Asking the phone a lot is wanted: every answer becomes a lesson.

## Why

Runs 5–11 of the short2 benchmark (docs/VALIDATION_RESULTS.md) only succeeded because someone watched the whole time
and reasoned about what went wrong:

| What happened | How it was noticed | What was done |
|---|---|---|
| One unreadable request stayed first in the Bridge's inbox; every later step waited forever (run 11) | 11 files piling up, no answer for 20 min | moved it aside, fixed the cause |
| After a mask was moved onto Opacity, Premiere worked in the background for minutes and the Object Mask tool ignored clicks (run 10) | spinner in Premiere's header; masks failing in a row | waited / reordered the steps |
| Premiere crashed in UXP's garbage collector (18:47, 19:54) | the crash dialog on screen; Premiere gone | "Don't send", reopened the copy project, ran again |
| Premiere's window moved to another Space while the run waited | the screenshot | — |

The per-step **watcher** (reasoning.watch_step) only sees one step's picture after the step. Nothing watched the run
as a whole, and the panel dies with Premiere. The supervisor is that missing piece.

## Shape

The supervisor runs **in the backend** (always on while `stylecut-backend serve` runs), so it survives Premiere and
panel crashes. Every 5 s it gathers facts; on anything new or every 90 s during a run it asks the AI to look.

```
 panel (in Premiere) ──writes──> .backend/uiassist/run.json        what the run is doing (step i of n, since when)
 Bridge (Mac app)    ──writes──> .backend/uiassist/bridge.json     heartbeat: acting on what, since when, front app
                                 .backend/uiassist/live/screen.jpg  the screen, every 20 s while a run is on
 supervisor (backend) reads all of it + inbox/outbox + which processes run
       ├─ rules (cheap, every tick): bridge_down, bridge_silent, queue_stuck, unreadable_request,
       │   premiere_down, crash_dialog, step_overdue, failures_in_a_row, run_stalled
       ├─ AI (Claude with vision): the screen + facts + signals + recent journal + lessons
       │   → situation, diagnosis, one action, optional question for the phone, optional lesson
       └─ acts (only recovery, never the edit):
            wait · restart_bridge · unblock_queue · retry_step · skip_step · reopen_project · ask_user · stop_run
 panel  <──reads── .backend/uiassist/control.json   (retry / skip the current step)
 phone  <──────── .backend/review/items/<id>.json    (kind confirm/choose, with the screen; answers come back)
 memory ────────> .backend/supervisor/journal.jsonl  (every look and decision)
                  .backend/supervisor/lessons.jsonl  (what it learned; fed back into every look)
```

## Rules it must keep

- It never changes the creator's edit: no new effects, words, styles; only recovery of the steps the plan asked for
  (docs/REQUIREMENTS_2026-12.md, artist first).
- Never Esc, never answers macOS permission or password prompts, never sends Adobe crash reports, never acts in
  Premiere (Beta), never touches the reference sequences.
- Cooldowns: Bridge restart at most once per 5 min, the same question at most once per 10 min.
- With no AI configured (ai.json), the rules alone act (unblock the queue, restart a silent Bridge, ask the phone).

## Phases

1. **Now:** run journal, Bridge heartbeat + live screen, the supervisor loop (rules + AI), actions wait /
   restart_bridge / unblock_queue / retry_step / skip_step / ask_user, lessons from its own looks and phone answers.
2. **Crash recovery (built 2026-12-10).** The panel saves the project after every UI Assist step and keeps a checkpoint
   (uiassist/resume.json: every step's status). When Premiere is gone during a run the supervisor:
   1. tells the phone ("Premiere crashed - StyleCut is reopening it", with the screen; "Stop the run" stops it),
   2. has the Bridge press "Don't Send" on Adobe's crash reporter ("Ignore" on macOS's notice) - never send,
   3. reopens the project the run was in (recorded by the panel; never a Beta or missing path) in Premiere Pro 2027,
   4. after ~45 s has the Bridge press "OK" on startup notices, "Load" in UXP Developer Tools, and dock the panel
      next to Properties (read from the screen),
   5. the panel, on load, sees run.json still "running" with a checkpoint under 45 min old and carries on with the
      steps still pending (finished steps never run again: no second mask on a clip; masks waiting to be moved onto
      Opacity are moved first),
   6. the supervisor confirms the run moved on (new run id, resumed) or asks the phone after 3 min.
   At most 3 recoveries in 2 hours, then it stops and asks. Bridge jobs: uiassist/maintenance/<id>.json -> <id>.result.json.
3. Learning: lessons turn into rules (e.g. "after an Opacity move wait for the header spinner"), checked against
   later runs; the phone shows what it learned.

## Stopping a run (run 14)

One stop for everyone: the panel's **Stop UI Assist** button, a "Stop the run" answer on the phone and the supervisor
all merge `{"stop": true, "stopReason", "stopBy", "stopAt"}` into `uiassist/control.json`. The panel polls it every
second and ends the run after the current click; steps not reached are marked "stopped (…)" and the next Run UI Assist
carries on from them. A stop older than the run is ignored.

The supervisor's AI picks `stop_run` (acted on only at confidence ≥ 0.7, otherwise it asks) when a mask step ends with
no mask made (the three-performers result is lost, the rest of the run is pointless) or when one of its questions has
been open over 5 minutes with no answer while the run has not moved to a new step for 5 minutes (a run that keeps advancing is never stopped for a question). It then tells the phone it stopped and why. Every
question it asks offers "Stop the run". The panel also stops by itself right after the mask steps when a mask is
missing or not on Opacity.
