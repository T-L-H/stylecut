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
            wait · restart_bridge · unblock_queue · retry_step · skip_step · reopen_project · ask_user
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
2. Crash recovery end to end: dismiss the crash dialog with "Don't send", reopen the copy project, the panel resumes
   the run from the first step not done.
3. Learning: lessons turn into rules (e.g. "after an Opacity move wait for the header spinner"), checked against
   later runs; the phone shows what it learned.
