// Execute a GenerationPlan (backend/stylecut/plan.py) as a NEW, fully editable sequence.
//
// Strategy: clone the reference sequence (same settings, tracks and names), empty the
// clone, then place every clip with overwrite edits, trim to the planned source range,
// rebuild effect stacks and keyframes, and add transitions. The reference sequence is
// never passed to any create*Action except createCloneAction (which creates a copy).
//
// Known API limits (reported, never hidden): speed cannot be set, masks cannot be
// written, transition settings cannot be copied, audio effects can only be created by
// display name.
const P = require("./ppro");
const { ppro } = P;
const { loadItemMap } = require("./importer");
const { TICKS_PER_SECOND } = require("./util");

const EPS = 0.5 / 120; // half a frame at 120 fps, in seconds

class Report {
  constructor(plan) {
    this.plan = plan;
    this.placed = 0;
    this.failed = [];
    this.unsupported = [];
    this.uiAssist = [];   // actions the API cannot do (Object Mask): for the UI assist (phase 16) or by hand
    this.warnings = [...(plan.warnings || [])];
    this.staleRetries = 0;  // steps Premiere refused once ("no longer valid") and that were redone with fresh objects
  }
  fail(slot, why, err = null) {
    const where = err && err.stack ? String(err.stack).split("\n").slice(1, 4).map((l) => l.trim()) : undefined;
    this.failed.push({ slotId: slot.slotId, name: slot.name, error: why || "unknown error", where });
  }
  unsup(slot, what, why) { this.unsupported.push({ slotId: slot.slotId, property: what, reason: why }); }
  toJSON() {
    return { placed: this.placed, failed: this.failed, unsupported: this.unsupported, warnings: this.warnings,
             uiAssist: this.uiAssist, texts: this.texts || [], staleRetries: this.staleRetries,
             transitionsAdded: this.transitionsAdded || 0, transitionsKept: this.transitionsKept || 0, wordsPlacedAgain: this.wordsPlacedAgain || 0,
             textTracks: this.textTracks, refusedSteps: trace.filter((t) => t.err).slice(-40).map((t) => ({ label: t.label, attempt: t.attempt, err: t.err })),
             status: this.failed.length === 0 ? (this.unsupported.length ? "partial" : "succeeded") : this.placed ? "partial" : "failed" };
  }
}

// ---------------------------------------------------------------- live access
// Live findings (27.0, docs/VALIDATION_RESULTS.md "Generation reliability"): Premiere hands out the SAME wrapper object
// for an item on every lookup, so "fetching fresh" never yields a new object. What fails is Premiere itself: while it
// is busy with work our edits queued, it refuses the busy items ("The script object is no longer valid.") and then
// accepts the very same wrapper again — seconds to minutes later. Hundreds of small transactions with awaits between
// them (and bin walks between edits) kept it busy; a few compound transactions did not. So: phases of one transaction
// each (see batchEdit), the bins walked a fixed number of times per run, refused items set aside and retried with
// back-off while the rest go on. Sequences and projects are still fetched by id for every step (cheap), and no wrapper
// is carried from before a transaction into a later one (the test fake enforces this).
const STALE = /no longer valid/i;
// Up to ~4 minutes: live (27.0), after placing 260 subclips Premiere stayed busy for over a minute.
const RETRY_SEC = [0, 0.25, 0.5, 1, 2, 4, 8, 15, 30, 30, 30, 30, 30, 30];
const isStale = (e) => STALE.test(String(e && e.message));
const sleep = (sec) => new Promise((r) => setTimeout(r, sec * 1000));

// Like util.safe, but a stale-object error is passed on so the step is redone instead of reading as "missing".
async function soft(fn, fallback = null) {
  try { return await fn(); } catch (e) { if (isStale(e)) throw e; return fallback; }
}

// The last steps of the running generation, for the Diagnostics tab and the UDT console (window.__stylecutTrace):
// a step without "ms" is the one in progress.
const trace = [];
function traceStep(label, attempt) {
  const step = { t: Date.now(), label, attempt };
  trace.push(step);
  if (trace.length > 3000) trace.shift();
  return step;
}
if (typeof globalThis !== "undefined") globalThis.__stylecutTrace = trace;

class Live {
  constructor(seqId, report, { signal = null, delays = RETRY_SEC, items = null, onWait = null } = {}) {
    this.seqId = seqId; this.report = report; this.signal = signal; this.delays = delays; this.onWait = onWait;
    this.items = items;  // project item id -> wrapper, from ONE bin walk at the start of the run (see projectItems)
  }

  async ctx() {
    const proj = await P.project();
    if (!this.seqId) return { proj, seq: null };
    const seq = await P.sequenceById(proj, this.seqId);
    if (!seq) throw new Error("The generated sequence is no longer in the project.");
    return { proj, seq };
  }

  // Live finding (27.0): walking the bins (FolderItem.getItems) while project items are being edited (in/out set and
  // cleared for every placement) drives Premiere into refusing in/out and effect actions for 20 s and more — on every
  // route, even items reached through the timeline: 2–19 edit cycles with a walk per lookup vs 60/60 with a wrapper
  // kept from one walk. Premiere hands out the SAME wrapper object for an item on every lookup anyway, so re-fetching
  // gains nothing. So the bins are walked once, before the first edit, and project items are kept for the run.
  async projectItems() {
    if (!this.items) {
      const proj = await P.project();
      this.items = new Map((await P.allProjectItems(proj)).map((e) => [e.item.getId(), e.item]));
    }
    return this.items;
  }

  async projectItem(proj, pid) {
    return (await this.projectItems()).get(pid) || null;
  }

  // Run fn(ctx) with fresh objects; redo it (fresh again) while Premiere reports stale objects.
  async run(label, fn) {
    let waited = 0;
    for (let attempt = 0; ; attempt++) {
      const step = traceStep(label, attempt);
      try {
        const r = await fn(await this.ctx());
        step.ms = Date.now() - step.t;
        if (waited >= 2) this.report.warnings.push(`${label}: Premiere refused scripting for ~${Math.round(waited)}s; succeeded after waiting.`);
        return r;
      } catch (e) {
        step.ms = Date.now() - step.t; step.err = String(e && e.message);
        if (!isStale(e) || attempt >= this.delays.length || (this.signal && this.signal.aborted)) throw e;
        this.report.staleRetries += 1;
        const d = this.delays[attempt];
        if (d && this.onWait) this.onWait(label, Math.round(waited + d));
        if (d) await sleep(d);
        waited += d;
      }
    }
  }

  read(label, fn) { return this.run(label, fn); }

  // One undoable edit. build(ctx) looks up what it needs (async) and returns a synchronous action maker, or null when
  // there is nothing to do. The maker runs inside lockedAccess right away, so no wrapper crosses a transaction and a
  // retried step never repeats an edit that went through. Returns whether a transaction ran.
  edit(label, build) {
    return this.run(label, async (ctx) => {
      const make = await build(ctx);
      if (!make) return false;
      P.transactWith(ctx.proj, label, make);
      return true;
    });
  }
}

// The clip on `track` that covers time `t` (seconds), if any. Track items come in timeline order, so a binary search
// on start times finds it in a few calls on long tracks; a full scan backs it up.
async function itemCovering(track, t) {
  if (!track) return null;
  const items = P.clipItems(track);
  const covers = async (it) => {
    const st = (await it.getStartTime()).seconds;
    return st - EPS <= t && t < (await it.getEndTime()).seconds - EPS;
  };
  let lo = 0, hi = items.length - 1, cand = -1;
  while (lo <= hi) {
    const m = (lo + hi) >> 1;
    if ((await items[m].getStartTime()).seconds - EPS <= t) { cand = m; lo = m + 1; } else hi = m - 1;
  }
  if (cand >= 0 && (await covers(items[cand]))) return items[cand];
  for (const it of items) if (await covers(it)) return it;
  return null;
}

const trackOf = (seq, kind, index) => (kind === "video" ? seq.getVideoTrack(index) : seq.getAudioTrack(index));

async function frameSec(seq) {
  const tb = await soft(() => seq.getTimebase(), null);
  const f = Number(tb && tb.ticksNumber !== undefined ? tb.ticksNumber : tb) / TICKS_PER_SECOND;
  return Number.isFinite(f) && f > 0 ? f : 1 / 30;
}

// ---------------------------------------------------------------- sequence setup

async function cloneReference(live, refId, name) {
  const before = await live.read("listing sequences", async ({ proj }) => new Set((await proj.getSequences()).map((s) => s.guid.toString())));
  await live.edit("StyleCut: clone reference", async ({ proj }) => {
    const ref = await P.sequenceById(proj, refId);
    if (!ref) throw new Error("Reference sequence not found in this project.");
    return () => [ref.createCloneAction()];
  });
  const created = await live.read("finding the copy", async ({ proj }) =>
    (await proj.getSequences()).map((s) => s.guid.toString()).filter((g) => !before.has(g)));
  if (created.length !== 1) throw new Error(`Expected one cloned sequence, found ${created.length}`);
  const id = created[0];
  await live.edit("StyleCut: name sequence", async ({ proj }) => {
    const item = await (await P.sequenceById(proj, id)).getProjectItem();
    return () => [item.createSetNameAction(name)];
  });
  return id;
}

async function emptySequence(live, keepLocs = []) {
  await live.run("clearing the copied sequence", async ({ proj, seq }) => {
    const all = [];
    for (const [kind, count] of [["video", await seq.getVideoTrackCount()], ["audio", await seq.getAudioTrackCount()]]) {
      for (let i = 0; i < count; i++) {
        for (const it of P.clipItems(await trackOf(seq, kind, i))) {
          const st = (await it.getStartTime()).seconds;
          const keep = kind === "video" && keepLocs.some((l) => l.trackIndex === i && Math.abs(l.start - st) < EPS * 4);
          if (!keep) all.push(it);
        }
      }
    }
    P.removeItems(proj, seq, all, "StyleCut: clear clone");
  });
}

async function setAspect(live, aspect, report) {
  if (!aspect) return;
  const changed = await live.run("StyleCut: aspect ratio", async ({ proj, seq }) => {
    const frame = await seq.getFrameSize();
    const want = aspect.width / aspect.height;
    if (Math.abs(frame.width / frame.height - want) < 1e-3) return null;
    const long = Math.max(frame.width, frame.height);
    const rect = new ppro.RectF();
    if (want >= 1) { rect.width = long; rect.height = Math.round(long / want / 2) * 2; }
    else { rect.height = long; rect.width = Math.round(long * want / 2) * 2; }
    const settings = await seq.getSettings();
    await settings.setVideoFrameRect(rect);
    P.transactWith(proj, "StyleCut: aspect ratio", () => [seq.createSetSettingsAction(settings)]);
    return rect;
  });
  if (changed) report.warnings.push(`Frame changed to ${changed.width}x${changed.height}; transforms were copied from the reference frame and need review.`);
}

// ---------------------------------------------------------------- placing clips

// Place source range [inSec, outSec) of project item `pid` at atSec. Live finding (27.0): an overwrite created in
// the same transaction as the project item's in/out change places the clip from source 0 at full length, so the
// in/out is set in its own transaction first; if the placed item still has the wrong in point, the track item(s) are
// corrected with createSetInPointAction + createMoveAction + createSetEndAction.
// Returns { found, method } where method is "inout", "trackitem" or "unverified".
async function placeRange(live, pid, { inSec, outSec, atSec, vIdx, aIdx, kind = "video" }) {
  const dur = outSec - inSec;
  const mid = atSec + dur / 2;
  const frame = await live.read("sequence timebase", ({ seq }) => frameSec(seq));
  const media = async (proj) => {
    const pi = await live.projectItem(proj, pid);
    if (!pi) throw new Error("The clip is no longer in the project.");
    return { pi, clip: ppro.ClipProjectItem.cast(pi) };
  };
  // Live finding (27.0): Premiere floors the in point (source 5.4 s landed on 5.367 s at 30 fps even with exact ticks).
  // Aim a quarter frame into the intended frame so flooring or rounding both land on it.
  const nudge = frame / 4;
  await live.edit("StyleCut: source range", async ({ proj }) => {
    const { clip } = await media(proj);
    return () => [clip.createSetInOutPointsAction(P.secs(inSec + nudge), P.secs(outSec + nudge))];
  });
  try {
    await live.edit("StyleCut: place clip", async ({ proj, seq }) => {
      const { pi } = await media(proj);
      return () => [ppro.SequenceEditor.getEditor(seq).createOverwriteItemAction(pi, P.secs(atSec), vIdx, aIdx)];
    });
  } finally {
    try {
      await live.edit("StyleCut: reset source in/out", async ({ proj }) => {
        const { clip } = await media(proj);
        return () => [clip.createClearInOutPointsAction()];
      });
    } catch (e) {
      live.report.warnings.push(`In/out points of a source clip could not be cleared (${e.message}); clear them in the Project panel.`);
    }
  }
  const audioTracks = await live.read("track count", ({ seq }) => seq.getAudioTrackCount());
  const targets = [{ k: kind, i: kind === "video" ? vIdx : aIdx }];
  if (kind === "video" && aIdx >= 0 && aIdx < audioTracks) targets.push({ k: "audio", i: aIdx });
  const look = async (seq, t) => itemCovering(await trackOf(seq, t.k, t.i), mid);
  // Within half a frame of the sequence counts as placed exactly (Premiere snaps to frames).
  const tol = frame / 2 + 1e-6;
  const state = (t) => live.read("checking the placed clip", async ({ seq }) => {
    const it = await look(seq, t);
    if (!it) return null;
    return {
      start: (await it.getStartTime()).seconds,
      inOk: Math.abs((await it.getInPoint()).seconds - inSec) < tol,
      endOk: Math.abs((await it.getEndTime()).seconds - (atSec + dur)) < tol,
    };
  });
  if (!(await state(targets[0]))) return { found: false, method: "unverified" };
  let method = "inout";
  for (const t of targets) {
    let s = await state(t);
    if (!s) continue;
    if (!s.inOk) {
      // Setting the in point trims the head, so the start moves too (live: a one-frame gap appeared); move the item
      // back by the offset (createMoveAction is relative; the offset is measured inside the step) and re-trim the tail.
      await live.edit("StyleCut: source in", async ({ seq }) => {
        const it = await look(seq, t);
        return it && (() => [it.createSetInPointAction(P.secs(inSec))]);
      });
      await live.edit("StyleCut: restore start", async ({ seq }) => {
        const it = await look(seq, t);
        if (!it) return null;
        const drift = atSec - (await it.getStartTime()).seconds;
        return Math.abs(drift) >= tol ? () => [it.createMoveAction(P.secs(drift))] : null;
      });
      method = "trackitem";
      s = await state(t);
    }
    if (s && !s.endOk) {
      await live.edit("StyleCut: trim", async ({ seq }) => {
        const it = await look(seq, t);
        return it && (() => [it.createSetEndAction(P.secs(atSec + dur))]);
      });
    }
  }
  const main = await state(targets[0]);
  if (!main || !main.inOk || !main.endOk) method = "unverified";
  return { found: Boolean(main), method };
}

function toValue(v) {
  if (Array.isArray(v) && v.length === 2 && v.every((x) => typeof x === "number")) return new ppro.PointF(v[0], v[1]);
  if (v && typeof v === "object" && "r" in v) return new ppro.Color(v.r, v.g, v.b, v.a);
  return v;
}

function keyframeTime(kfTicks, pl) {
  // Live finding (27.0): keyframe ticks are media-relative (a keyframe 1 s into a clip whose in point is
  // 3600 s reads 3601 s); writing is assumed to use the same frame. So map media time to media time, scaled by the slot's
  // timeScale. (The earlier "inside the clip's sequence range means sequence time" guess misfired whenever
  // in point and start coincide, which is every take placed at song time.)
  const t = Number(kfTicks) / TICKS_PER_SECOND;
  const scale = pl.timeScale || 1;
  const refIn = pl.refSourceInSec != null ? pl.refSourceInSec : 0;
  return P.secs(pl.sourceInSec + warpOffset(t - refIn, pl.timeWarp, scale));
}

// Clip-relative time in the master -> clip-relative time in this song. With a timeWarp (backend anchors.time_warp:
// [masterSec, targetSec] pairs on the beats inside the clip) a keyframe on the master's 3rd beat lands on this song's
// 3rd beat even when the tempo differs; outside the pairs (and without them) it scales evenly.
function warpOffset(d, warp, scale) {
  if (!Array.isArray(warp) || warp.length < 2 || d <= warp[0][0]) return d * scale;
  for (let i = 1; i < warp.length; i++) {
    const [r0, t0] = warp[i - 1], [r1, t1] = warp[i];
    if (d <= r1) return r1 > r0 ? t0 + (d - r0) * (t1 - t0) / (r1 - r0) : t1;
  }
  const [rl, tl] = warp[warp.length - 1];
  return tl + (d - rl) * scale;
}

// ---------------------------------------------------------------- batched phases
// Live findings (27.0, docs/VALIDATION_RESULTS.md "Generation reliability"): once our edits leave Premiere with
// background work queued, it refuses the edited project items, components and params ("The script object is no
// longer valid.") for seconds to a minute — and then accepts the very same wrapper again. A run of hundreds of small
// transactions with awaits between them hit it after ~100 edits (238 ms in); the same work as a few compound
// transactions never did (10 subclips in 6 ms, 10 placements in 7 ms, 10 param writes in 1 ms), and 200
// back-to-back transactions without yielding were fine while 20 ms pauses between them were not.
// So the generator works in phases: each phase reads what it needs and runs ONE transaction. That also leaves the
// editor a handful of undo steps instead of hundreds.

// Run one phase as a single transaction. collect(ctx) reads what the phase needs (it may run more than once, so it
// must not change anything) and returns entries {key, make}; make() runs inside lockedAccess and returns actions.
// Live finding (27.0): busyness is per item — after a 260-clip placement, 10 of 26 clips refused an append while the
// other 16 took it. So an entry Premiere refuses is set aside, the rest go through, and only the refused ones are
// retried with back-off; one still refused after the whole wait is reported, never blocking the others.
// If Premiere rejects the compound (one bad action), the entries are redone one by one so one bad setting does not
// cost the rest. Returns Map key -> error message for the entries that failed.
async function batchEdit(live, label, collect) {
  const failures = new Map();
  let pending = null;  // keys still to do after a round (null: all)
  let waited = 0;
  for (let round = 0; ; round++) {
    const deferred = new Set();
    const maker = (entries) => () => entries.flatMap((en) => {
      try { return en.make(); } catch (e) {
        if (isStale(e)) deferred.add(en.key); else failures.set(en.key, e.message);
        return [];
      }
    });
    const pick = async (ctx) => (await collect(ctx)).filter((en) => !pending || pending.has(en.key));
    try {
      await live.edit(label, async (ctx) => { deferred.clear(); const entries = await pick(ctx); return entries.length ? maker(entries) : null; });
    } catch (e) {
      if (isStale(e) || !/rejected transaction/i.test(String(e && e.message))) throw e;
      deferred.clear();
      for (const key of (await live.read(label, pick)).map((en) => en.key)) {
        failures.delete(key);
        try {
          await live.edit(label, async (ctx) => { const en = (await pick(ctx)).find((x) => x.key === key); return en ? maker([en]) : null; });
        } catch (err) {
          if (isStale(err)) throw err;
          failures.set(key, err.message);
        }
      }
    }
    if (!deferred.size) break;
    const d = live.delays[round + 1];
    if (d === undefined || (live.signal && live.signal.aborted)) {
      for (const key of deferred) failures.set(key, `Premiere kept this item busy for ~${Math.round(waited)} s`);
      break;
    }
    live.report.staleRetries += 1;
    if (d && live.onWait) live.onWait(`${label} (${deferred.size} item(s))`, Math.round(waited + d));
    if (d) await sleep(d);
    waited += d;
    pending = deferred;
  }
  if (waited >= 2) live.report.warnings.push(`${label}: some items were busy in Premiere for ~${Math.round(waited)} s; done after waiting.`);
  return failures;
}

// Named after the file it plays in this song (live Full Test, 2026-12-12: song 2's clips were labelled with the master's
// file names, "movinoug_Wide_T1", though they played dance takes); the master's name only when the file is unknown.
const subclipName = (seqName, i, pl) => `${seqName} · ${String(i + 1).padStart(3, "0")} ${
  (pl.mediaPath && String(pl.mediaPath).split(/[\\/]/).pop()) || pl.name || pl.slotId}`;

// Source ranges are cut as subclips (soft boundaries: the editor can still extend the clips, and their in points read
// in take time) instead of setting each take's own in/out before every placement. Placements then never edit the
// takes, and all of them fit in one transaction. The subclips are filed in StyleCut/Generated/<sequence name>.
async function placeMedia(live, media, byAsset, opts, report, seqName, progress) {
  const items = await live.projectItems();
  const jobs = [];
  media.forEach((pl, i) => {
    const pid = pl.assetId ? byAsset[pl.assetId] : pl.reuseProjectItemId;
    if (!pid || !items.get(pid)) { report.fail(pl, pl.assetId ? "asset not imported into this project" : "no media for slot"); return; }
    const isAudio = pl.trackKind === "audio";
    // A take's camera audio goes where the reference had it (its own audio slot at the same time) when the plan has
    // one — that slot places it, so the video takes no audio; otherwise it goes to the extra muted track.
    const slotTrack = isAudio ? undefined : opts.cameraAudioSlots.get(`${pl.assetId || pl.reuseProjectItemId}@${pl.startSec.toFixed(3)}`);
    // A clip that plays at another speed (live: swooshes at 0.6) is cut from the source length it will play
    // (length x speed) and placed at 100 %; the Bridge then sets the speed in Clip › Speed/Duration with speed and
    // duration linked, which stretches it to exactly the reference length. Until then it ends early (expectEnd).
    const speed = pl.speed != null && pl.speed > 0 && Math.abs(pl.speed - 1) > 1e-6 && !pl.reversed ? pl.speed : null;
    const srcDur = (pl.endSec - pl.startSec) * (speed || 1);
    jobs.push({
      key: `job${i}`, pl, pid, name: subclipName(seqName, i, pl), dur: pl.endSec - pl.startSec, srcDur, speed,
      expectEnd: speed ? pl.startSec + srcDur : null,
      vIdx: isAudio ? 0 : pl.trackIndex,
      aIdx: isAudio ? pl.trackIndex : (slotTrack ?? opts.cameraAudioTrack),
      takeVideo: !isAudio, takeAudio: isAudio || slotTrack === undefined,
    });
  });
  if (!jobs.length) return [];
  const frame = await live.read("sequence timebase", ({ seq }) => frameSec(seq));
  // Live finding (27.0): Premiere floors in points (source 5.4 s landed on 5.367 s at 30 fps even with exact ticks).
  // Aim a quarter frame into the intended frame so flooring or rounding both land on it.
  const nudge = frame / 4;
  const known = new Set(items.keys());
  // Live finding (27.0): the example's swooshes play at 60 % for 0.434 s, which needs 0.26 s of sound, but the file is
  // only 0.181 s long: the reference clip simply runs past the end of its media. A cut that asks for more than the
  // media has makes Premiere work the speed out from the real length (42 % instead of 60 %). So a slowed clip is cut
  // no longer than its media, and the UI assist stretches it to its planned end after setting the speed.
  const slowed = jobs.filter((j) => j.speed);
  if (slowed.length) {
    const lengths = await live.read("media lengths", async () => {
      const out = {};
      for (const j of slowed) {
        if (out[j.pid] !== undefined) continue;
        const media = await soft(async () => ppro.ClipProjectItem.cast(items.get(j.pid)).getMedia(), null);
        const start = media ? await soft(async () => (await media.start).seconds, 0) : 0;
        const dur = media ? await soft(async () => (await media.duration).seconds, null) : null;
        out[j.pid] = dur != null ? start + dur : null;
      }
      return out;
    });
    for (const j of slowed) {
      const end = lengths[j.pid];
      if (end == null) continue;
      const avail = end - (j.pl.sourceInSec || 0) - nudge;
      if (avail > 0 && j.srcDur > avail) {
        j.srcDur = avail;
        j.expectEnd = j.pl.startSec + avail;
        j.stretchTo = j.pl.endSec;   // after the speed change: the reference ran past its media too
      }
    }
  }

  // 1. cut every source range
  const cutFailed = await batchEdit(live, "StyleCut: cut source ranges", async () => jobs.map((j) => ({
    key: j.key,
    make: () => [ppro.ClipProjectItem.cast(items.get(j.pid)).createSubClipAction(j.name, P.secs(j.pl.sourceInSec + nudge),
      P.secs(j.pl.sourceInSec + j.srcDur + nudge), false, { takeVideo: j.takeVideo, takeAudio: j.takeAudio })],
  })));
  // 2. find them (one walk of the bins) and file them away
  const find = async () => {
    const fresh = await live.read("finding the subclips", async ({ proj }) =>
      (await P.allProjectItems(proj)).filter((e) => !known.has(e.item.getId())));
    for (const j of jobs) { const hit = fresh.find((e) => e.item.name === j.name); j.sub = hit ? hit.item : null; }
  };
  await find();
  // Live finding (27.0): asking for audio from a clip that has none (a graphic or silent intro) succeeds but creates
  // no subclip. Such video ranges are cut again without audio.
  const silent = jobs.filter((j) => !j.sub && j.takeVideo && j.takeAudio);
  if (silent.length) {
    for (const j of silent) j.takeAudio = false;
    await batchEdit(live, "StyleCut: cut source ranges (video only)", async () => silent.map((j) => ({
      key: j.key,
      make: () => [ppro.ClipProjectItem.cast(items.get(j.pid)).createSubClipAction(j.name, P.secs(j.pl.sourceInSec + nudge),
        P.secs(j.pl.sourceInSec + j.srcDur + nudge), false, { takeVideo: true, takeAudio: false })],
    })));
    await find();
  }
  for (const j of jobs) {
    if (!j.sub) report.fail(j.pl, `the source range could not be cut${cutFailed.has(j.key) ? `: ${cutFailed.get(j.key)}` : ""}`);
  }
  const cut = jobs.filter((j) => j.sub);
  progress(0.2, "Cut source ranges");

  // 3. place every clip; audio slots come first in `media`, so a video slot's camera audio never replaces them
  const placeFailed = await batchEdit(live, "StyleCut: place clips", async ({ seq }) => cut.map((j) => ({
    key: j.key,
    make: () => [ppro.SequenceEditor.getEditor(seq).createOverwriteItemAction(j.sub, P.secs(j.pl.startSec), j.vIdx, j.aIdx)],
  })));
  for (const j of cut) if (placeFailed.has(j.key)) report.fail(j.pl, `Premiere did not place the clip: ${placeFailed.get(j.key)}`);
  progress(0.35, "Placed clips");

  // 4. check every placement; correct the rare one that is off by a frame
  return checkPlacements(live, cut.filter((x) => !placeFailed.has(x.key)), frame, report);
}

// Read every placed clip back (start, end, in point within half a frame) and correct the rare one that is off.
// Returns the jobs that are on their track, each with itemOf(seq) for the effect phases.
async function checkPlacements(live, jobs, frame, report) {
  const tol = frame / 2 + 1e-6;
  const placed = [];
  for (const j of jobs) {
    const endAt = j.expectEnd != null ? j.expectEnd : j.pl.endSec;
    const probe = j.pl.startSec + (endAt - j.pl.startSec) / 2;
    j.itemOf = async (seq) => {
      const it = await itemCovering(await trackOf(seq, j.pl.trackKind, j.pl.trackIndex), probe);
      if (!it) throw new Error("the placed clip is no longer on its track");
      return it;
    };
    const state = () => live.read("checking placed clips", async ({ seq }) => {
      const it = await itemCovering(await trackOf(seq, j.pl.trackKind, j.pl.trackIndex), probe);
      if (!it) return null;
      const start = (await it.getStartTime()).seconds;
      return { start, inOk: Math.abs((await it.getInPoint()).seconds - j.pl.sourceInSec) < tol,
               startOk: Math.abs(start - j.pl.startSec) < tol, endOk: Math.abs((await it.getEndTime()).seconds - endAt) < tol };
    });
    let s = await state();
    if (!s) { report.fail(j.pl, "clip placed but not found on the track"); continue; }
    if (!s.inOk || !s.startOk || !s.endOk) {
      await correctPlacement(live, j, tol);
      s = await state();
      if (!s || !s.inOk || !s.startOk || !s.endOk) report.warnings.push(`${j.pl.name || j.pl.slotId}: source range could not be verified after placing; check lip-sync.`);
    }
    placed.push(j);
  }
  return placed;
}

// Off-by-a-frame placement: set the in point, move the start back (createMoveAction is relative, so the offset is
// measured inside the step) and re-trim the tail. One small transaction each; this is the rare path.
async function correctPlacement(live, j, tol) {
  const endAt = j.expectEnd != null ? j.expectEnd : j.pl.endSec;
  const at = async (seq) => itemCovering(await trackOf(seq, j.pl.trackKind, j.pl.trackIndex), j.pl.startSec + (endAt - j.pl.startSec) / 2);
  await live.edit("StyleCut: source in", async ({ seq }) => {
    const it = await at(seq);
    if (!it || Math.abs((await it.getInPoint()).seconds - j.pl.sourceInSec) < tol) return null;
    return () => [it.createSetInPointAction(P.secs(j.pl.sourceInSec))];
  });
  await live.edit("StyleCut: restore start", async ({ seq }) => {
    const it = await at(seq);
    if (!it) return null;
    const drift = j.pl.startSec - (await it.getStartTime()).seconds;
    return Math.abs(drift) >= tol ? () => [it.createMoveAction(P.secs(drift))] : null;
  });
  await live.edit("StyleCut: trim", async ({ seq }) => {
    const it = await at(seq);
    if (!it || Math.abs((await it.getEndTime()).seconds - endAt) < tol) return null;
    return () => [it.createSetEndAction(P.secs(endAt))];
  });
}

async function fileSubclipsAt(live, subs, seqName) {
  if (!subs.length) return;
  // one level per step: creating a bin is a transaction, and the project wrapper is fetched fresh after each
  let bin = await live.read("project root", async ({ proj }) => ppro.FolderItem.cast(await proj.getRootItem()));
  for (const name of ["StyleCut", "Generated", seqName]) {
    const parent = bin;
    bin = await live.run("StyleCut: bin for subclips", ({ proj }) => P.findOrCreateBin(proj, parent, name));
  }
  await live.edit("StyleCut: file subclips", async ({ proj }) => {
    const root = ppro.FolderItem.cast(await proj.getRootItem());
    return () => subs.map((s) => root.createMoveItemAction(s, bin));
  });
}

// ---------------------------------------------------------------- effects, in three transactions for all clips

function paramActions(param, sp, pl) {
  if (sp.keyframes && sp.keyframes.length) {
    const acts = [param.createSetTimeVaryingAction(true)];
    for (const kf of sp.keyframes) {
      const k = param.createKeyframe(toValue(kf.value));
      k.position = keyframeTime(kf.ticks, pl);
      acts.push(param.createAddKeyframeAction(k));
    }
    return acts;
  }
  return [param.createSetValueAction(param.createKeyframe(toValue(sp.value)), true)];
}

const effectLabel = (saved) => saved.displayName || saved.matchName;
const isMotion = (dn, mn) => dn === "Motion" || /Motion/i.test(mn || "");

async function rebuildEffects(live, allJobs, report, progress) {
  // A clip that is not on its track any more (reported when it was placed) is skipped, not allowed to stop the rest.
  const present = await live.read("finding placed clips", async ({ seq }) => {
    const out = [];
    for (const j of allJobs) {
      try { await j.itemOf(seq); out.push(true); } catch (e) { if (isStale(e)) throw e; out.push(false); }
    }
    return out;
  });
  const jobs = allJobs.filter((j, k) => present[k]);
  for (const j of allJobs.filter((x, k) => !present[k])) report.unsup(j.pl, "effects", "the clip was not on its track when effects were applied");
  if (!jobs.length) return;
  // a. which saved components each clip already has (by match name, in order) and which must be appended
  const readNames = () => live.read("reading effects", async ({ seq }) => {
    const out = [];
    for (const j of jobs) {
      const chain = await (await j.itemOf(seq)).getComponentChain();
      const names = [], displays = [];
      for (let i = 0; i < chain.getComponentCount(); i++) {
        names.push(await soft(() => chain.getComponentAtIndex(i).getMatchName(), ""));
        displays.push(await soft(() => chain.getComponentAtIndex(i).getDisplayName(), ""));
      }
      out.push({ names, displays });
    }
    return out;
  });
  // saved component -> index on the clip: the first unused component with the same match name
  const mapComps = (j, names, displays) => {
    const used = new Set();
    for (const c of j.comps) {
      let idx = names.findIndex((m, i) => !used.has(i) && m === c.saved.matchName);
      // audio effects are created by display name, and live (27.0) the new one's match name can differ from the
      // reference's (Internal Treble Mono vs Stereo): fall back to the display name
      if (idx < 0 && displays && c.saved.displayName) idx = displays.findIndex((d, i) => !used.has(i) && d === c.saved.displayName);
      if (idx < 0) { c.idx = null; continue; }
      used.add(idx);
      c.idx = idx;
    }
  };
  const layout = await readNames();
  jobs.forEach((j, k) => {
    j.comps = (j.pl.components || []).map((saved) => ({ saved }));
    mapComps(j, layout[k].names, null);
    for (const c of j.comps) c.append = c.idx == null;
  });
  // b. append the missing effects
  const appends = jobs.flatMap((j) => j.comps.filter((c) => c.append).map((c, n) => ({ j, c, key: `${j.key}.add${n}` })));
  if (appends.length) {
    const created = new Map();
    const failed = await batchEdit(live, "StyleCut: add effects", async ({ seq }) => {
      const entries = [];
      for (const a of appends) {
        let comp, chain;
        try {
          const item = await a.j.itemOf(seq);
          comp = a.j.pl.trackKind === "video"
            ? await ppro.VideoFilterFactory.createComponent(a.c.saved.matchName)
            : await ppro.AudioFilterFactory.createComponentByDisplayName(a.c.saved.displayName, item);
          chain = await item.getComponentChain();
        } catch (e) {
          if (isStale(e)) throw e;
          created.set(a.key, e.message);
          continue;
        }
        entries.push({ key: a.key, make: () => [chain.createAppendComponentAction(comp)] });
      }
      return entries;
    });
    for (const a of appends) {
      const why = created.get(a.key) || failed.get(a.key);
      if (why) { a.c.failed = true; report.unsup(a.j.pl, effectLabel(a.c.saved), `effect could not be created: ${why}`); }
    }
    // indices from the clips themselves: busy clips may have taken their effects in a later round
    const after = await readNames();
    jobs.forEach((j, k) => mapComps(j, after[k].names, j.pl.trackKind === "audio" ? after[k].displays : null));
    for (const j of jobs) for (const c of j.comps) if (c.idx == null && !c.failed) { c.failed = true; report.unsup(j.pl, effectLabel(c.saved), "effect not found on the clip after adding it"); }
  }
  progress(0.5, "Added effects");

  // c. every setting of every clip (values and keyframes), plus disabled clips and reframing
  const settingsFor = async (seq) => {
    const entries = [];
    for (const j of jobs) {
      const item = await j.itemOf(seq);
      const chain = await item.getComponentChain();
      for (const c of j.comps) {
        if (c.failed || c.idx == null) continue;
        const comp = chain.getComponentAtIndex(c.idx);
        const n = comp.getParamCount();
        // only Opacity: Lumetri has separate settings that share a name (Saturation in Basic and in Creative)
        const twins = c.saved.matchName === "AE.ADBE Opacity" ? sameNameSkips(c.saved.params || []) : new Set();
        for (const sp of c.saved.params || []) {
          if (twins.has(sp.index)) continue;
          const label = `${effectLabel(c.saved)}.${sp.displayName || sp.index}`;
          if (sp.index >= n) { entries.push({ key: `${j.key}|${label}|skip`, skip: "parameter missing on target", j, label, make: () => [] }); continue; }
          if (sp.readable === false) { entries.push({ key: `${j.key}|${label}|skip`, skip: "value was not readable on the reference", j, label, make: () => [] }); continue; }
          if (sp.displayName === "" && !(sp.keyframes && sp.keyframes.length)) continue;  // internal state params (see snapshot diff)
          if (!(sp.keyframes && sp.keyframes.length) && (sp.value === null || sp.value === undefined)) continue;
          const param = comp.getParam(sp.index);
          entries.push({ key: `${j.key}|${label}|${c.idx}.${sp.index}`, j, label, make: () => paramActions(param, sp, j.pl) });
        }
      }
      if (j.pl.disabled) entries.push({ key: `${j.key}|disable`, j, label: "disabled", make: () => [item.createSetDisabledAction(true)] });
      if (j.pl.reframe) entries.push(await reframeEntry(chain, j, report));
    }
    return entries.filter(Boolean);
  };
  const skips = await live.read("reading effect settings", async ({ seq }) =>
    (await settingsFor(seq)).filter((e) => e.skip).map((e) => ({ j: e.j, label: e.label, skip: e.skip })));
  for (const s of skips) report.unsup(s.j.pl, s.label, s.skip);
  const failed = await batchEdit(live, "StyleCut: effect settings", async ({ seq }) => (await settingsFor(seq)).filter((e) => !e.skip));
  const byKey = new Map(jobs.map((j) => [j.key, j]));
  for (const [key, why] of failed) report.unsup(byKey.get(key.split("|")[0]).pl, key.split("|")[1], why);
  progress(0.62, "Effect settings");

  // d. keyframe interpolation (the keyframes exist now)
  const interp = await batchEdit(live, "StyleCut: interpolation", async ({ seq }) => {
    const entries = [];
    for (const j of jobs) {
      const chain = await (await j.itemOf(seq)).getComponentChain();
      for (const c of j.comps) {
        if (c.failed || c.idx == null) continue;
        for (const sp of c.saved.params || []) {
          const kfs = (sp.keyframes || []).filter((kf) => kf.interpolation != null);
          if (!kfs.length || failed.has(`${j.key}|${effectLabel(c.saved)}.${sp.displayName || sp.index}|${c.idx}.${sp.index}`)) continue;
          const param = chain.getComponentAtIndex(c.idx).getParam(sp.index);
          entries.push({ key: `${j.key}|${effectLabel(c.saved)}.${sp.displayName || sp.index} interpolation`,
            make: () => kfs.map((kf) => param.createSetInterpolationAtKeyframeAction(keyframeTime(kf.ticks, j.pl), kf.interpolation, false)) });
        }
      }
    }
    return entries;
  });
  for (const [key, why] of interp) report.unsup(byKey.get(key.split("|")[0]).pl, key.split("|")[1], why);
}

// Subject-aware reframing from the backend (aspect-ratio change). Motion is located by display name "Motion" or a
// match name containing "Motion"; Position/Scale by display name, else params 0/1. Position units follow whatever the
// clip currently reports (normalised 0..1 or pixels). Returns a batch entry, or null (reported) when it cannot apply.
async function reframeEntry(chain, j, report) {
  const pl = j.pl;
  for (let i = 0; i < chain.getComponentCount(); i++) {
    const c = chain.getComponentAtIndex(i);
    if (!isMotion(await soft(() => c.getDisplayName(), ""), await soft(() => c.getMatchName(), ""))) continue;
    const names = [];
    for (let k = 0; k < c.getParamCount(); k++) names.push(c.getParam(k).displayName);
    const pick = (n, fallback) => { const x = names.indexOf(n); return x >= 0 ? x : fallback < names.length ? fallback : -1; };
    const posIdx = pick("Position", 0), scaleIdx = pick("Scale", 1);
    if (posIdx < 0 || scaleIdx < 0) { report.unsup(pl, "reframe", "Position/Scale parameters not found"); return null; }
    const pos = c.getParam(posIdx), scale = c.getParam(scaleIdx);
    // keyframed Motion — now, or by the reference's settings applied in the same transaction — is left alone
    const savedKeyed = (pl.components || []).some((s) => isMotion(s.displayName, s.matchName) &&
      (s.params || []).some((p) => ["Position", "Scale"].includes(p.displayName) && p.keyframes && p.keyframes.length));
    if (savedKeyed || pos.isTimeVarying() || scale.isTimeVarying()) {
      report.warnings.push(`${pl.name || pl.slotId}: Motion is keyframed; reframe not applied automatically.`);
      return null;
    }
    const cur = await soft(() => pos.getStartValue(), null);
    const curV = cur && cur.value !== undefined ? (cur.value.value !== undefined ? cur.value.value : cur.value) : null;
    const normalised = Array.isArray(curV) && Math.max(Math.abs(curV[0]), Math.abs(curV[1])) <= 1.5;
    const [x, y] = normalised ? pl.reframe.positionNorm : pl.reframe.positionPx;
    return { key: `${j.key}|reframe`, j, label: "reframe", make: () => [
      pos.createSetValueAction(pos.createKeyframe(new ppro.PointF(x, y)), true),
      scale.createSetValueAction(scale.createKeyframe(pl.reframe.scalePercent), true),
    ] };
  }
  report.unsup(pl, "reframe", "Motion component not found");
  return null;
}

// ---------------------------------------------------------------- text layers
// Text layers are NOT rebuilt: the clone of the reference already contains them with every font,
// animation and effect. They are kept, moved to their new time, and get their words replaced.

const baseSlot = (id) => String(id).split("~")[0];

// base slotId -> location {trackIndex, start, dur} of the layer in the clone (locations, never wrappers).
async function keepTextLayers(live, texts) {
  return live.read("finding text layers", async ({ seq }) => {
    const kept = new Map();
    for (const pl of texts) {
      const base = baseSlot(pl.slotId);
      if (kept.has(base)) continue;
      for (const it of P.clipItems(await seq.getVideoTrack(pl.trackIndex))) {
        const st = (await it.getStartTime()).seconds;
        if (Math.abs(st - pl.refStartSec) < EPS * 4) {
          kept.set(base, { trackIndex: pl.trackIndex, start: st, dur: (await it.getEndTime()).seconds - st });
          break;
        }
      }
    }
    return kept;
  });
}

const locate = async (seq, loc) => itemCovering(await seq.getVideoTrack(loc.trackIndex), loc.start + loc.dur / 2);

// The MOGRT text params of a layer as [{param, value, text}]. Unreadable params are skipped.
async function textParams(item) {
  const chain = await item.getComponentChain();
  const out = [];
  for (let i = 0; i < chain.getComponentCount(); i++) {
    const c = chain.getComponentAtIndex(i);
    for (let k = 0; k < c.getParamCount(); k++) {
      const p = c.getParam(k);
      const v = await soft(() => p.getStartValue(), null);
      if (!v || typeof v.getText !== "function") continue;
      const t = await soft(() => v.getText(), null);
      if (t != null) out.push({ param: p, value: v, text: t });
    }
  }
  return out;
}

// The text param to replace: the one whose words are the reference's (templates often have several text fields,
// e.g. title, artist, time); else the first.
// Settings listed twice under one name are one setting in Premiere (Opacity › "Blend Mode" twice: 18 then 0). Copying
// both by position wrote 0 last and reset the creator's Hard Mix to Normal (live 2026-12-12, back to u: the dancers
// lost their color accents). Of each same-named group only the one holding a choice is copied (the first that is
// not 0 / empty / unkeyed, else the first). Returns the indexes to skip.
function sameNameSkips(params) {
  const groups = new Map();
  for (const sp of params) {
    if (!sp.displayName) continue;
    if (!groups.has(sp.displayName)) groups.set(sp.displayName, []);
    groups.get(sp.displayName).push(sp);
  }
  const skip = new Set();
  const chosen = (sp) => (sp.keyframes && sp.keyframes.length) || (sp.value !== 0 && sp.value !== null && sp.value !== undefined && sp.value !== false);
  for (const g of groups.values()) {
    if (g.length < 2) continue;
    const keep = g.find(chosen) || g[0];
    for (const sp of g) if (sp !== keep) skip.add(sp.index);
  }
  return skip;
}

const pickText = (params, original) => params.find((p) => original != null && p.text === original) || params[0] || null;

async function placeTextLayers(live, texts, kept, plan, report) {
  if (!texts.length) return [];
  const far = Math.max(...plan.placements.map((p) => p.endSec), 0) + 3600;
  const need = {};
  for (const pl of texts) need[baseSlot(pl.slotId)] = (need[baseSlot(pl.slotId)] || 0) + 1;
  // A layer used once, at the same time and length as in the reference, stays where it is: moving layers apart drops
  // the transitions between them, and adding a transition again through the API loses its alignment where a clip has
  // no frames before its in point (live 27.0: 4 of 11 came back starting at the cut instead of centred on it).
  const stays = new Set();
  for (const [base, loc] of kept) {
    const pl = need[base] === 1 && texts.find((t) => baseSlot(t.slotId) === base);
    if (pl && Math.abs(pl.startSec - loc.start) <= EPS && Math.abs(pl.endSec - pl.startSec - loc.dur) <= EPS) stays.add(loc);
  }
  // Words from scratch: every word is a fresh copy of the creator's layer; the master's own layers are only templates
  // and are removed at the end, taking their transitions with them. Live short2: moving the master's layers left their
  // transitions behind, still joined to them, and Premiere then drew and rendered none of the words between; the API
  // cannot remove a transition on its own (createRemoveItemsAction refused every time).
  const fresh = Boolean(plan.wordsFromScratch);
  if (fresh) stays.clear();
  // 1. park every other kept layer far beyond the end, 1000 s apart, so later moves never collide (moves are relative)
  const parks = [...kept.values()].filter((loc) => !stays.has(loc)).map((loc, k) => ({ key: `park${k}`, loc, target: far + 1000 * k }));
  try {
    const failed = await batchEdit(live, "StyleCut: park text", async ({ seq }) => {
      const entries = [];
      for (const p of parks) {
        const it = await locate(seq, p.loc);
        if (it) entries.push({ key: p.key, make: () => [it.createMoveAction(P.secs(p.target - p.loc.start))] });
      }
      return entries;
    });
    const where = await live.read("finding parked text", async ({ seq }) => {
      const out = [];
      for (const p of parks) {
        const it = failed.has(p.key) ? null : await locate(seq, { ...p.loc, start: p.target });
        out.push(it ? (await it.getStartTime()).seconds : null);
      }
      return out;
    });
    parks.forEach((p, k) => { if (where[k] != null) p.loc.start = where[k]; });   // the real (frame-snapped) start
  } catch (e) {
    if (isStale(e)) throw e;
    report.warnings.push(`A text layer could not be moved aside: ${e.message}`);
  }
  // 2. repeated sections need copies: make them now, while everything is parked (20 s apart, no collisions)
  const pools = new Map();
  for (const [base, loc] of kept) pools.set(base, fresh ? [] : [loc]);
  const copies = [];
  for (const [base, n] of Object.entries(need)) {
    const loc = kept.get(base);
    if (!loc) continue;
    for (let c = 1; c < Math.min(fresh ? n + 1 : n, 50); c++) copies.push({ key: `${base}~${c}`, base, loc, c, copy: { trackIndex: loc.trackIndex, start: loc.start + 20 * c, dur: loc.dur } });
  }
  if (copies.length) {
    await batchEdit(live, "StyleCut: duplicate text", async ({ seq }) => {
      const entries = [];
      for (const cp of copies) {
        const original = await locate(seq, cp.loc);
        if (original) entries.push({ key: cp.key, make: () => [ppro.SequenceEditor.getEditor(seq).createCloneTrackItemAction(original, P.secs(20 * cp.c), 0, 0, true, false)] });
      }
      return entries;
    });
    // where each copy really is: Premiere snaps a copy to its frame grid (live short2: words then landed up to half a
    // frame off their time, because the move was worked out from the unsnapped spot)
    const there = await live.read("finding text copies", async ({ seq }) => {
      const out = [];
      for (const cp of copies) {
        const it = await locate(seq, cp.copy);
        out.push(it ? { start: (await it.getStartTime()).seconds, end: (await it.getEndTime()).seconds } : null);
      }
      return out;
    });
    copies.forEach((cp, k) => {
      if (!there[k]) return;
      cp.copy.start = there[k].start; cp.copy.dur = there[k].end - there[k].start;
      pools.get(cp.base).push(cp.copy);
    });
  }
  // 3. move every layer to its time and give it its length, one transaction
  const jobs = [];
  for (const pl of texts.sort((a, b) => a.startSec - b.startSec)) {
    const loc = (pools.get(baseSlot(pl.slotId)) || []).shift();
    if (!loc) { report.fail(pl, "text layer not found in the cloned sequence"); continue; }
    jobs.push({ key: `text${jobs.length}`, pl, loc });
  }
  // Words from scratch (live short2): a layer moved with the master's length (a line-ending word lasts 2.6 s) ran
  // into the next word and the move failed. Layers that get shorter are shortened first, while still parked.
  const shortFailed = await batchEdit(live, "StyleCut: shorten text", async ({ seq }) => {
    const entries = [];
    for (const t of jobs) {
      const want = t.pl.endSec - t.pl.startSec;
      if (Math.abs(t.loc.start - t.pl.startSec) <= EPS || want >= t.loc.dur - EPS) continue;
      const it = await locate(seq, t.loc);
      if (it) entries.push({ key: t.key, make: () => [it.createSetEndAction(P.secs(t.loc.start + want))] });
    }
    return entries;
  });
  const shortened = await live.read("checking shortened text", async ({ seq }) => {
    const out = new Set();
    for (const t of jobs) {
      const want = t.pl.endSec - t.pl.startSec;
      if (Math.abs(t.loc.start - t.pl.startSec) <= EPS || want >= t.loc.dur - EPS || shortFailed.has(t.key)) continue;
      const it = await locate(seq, { ...t.loc, dur: want });
      if (it && Math.abs((await it.getEndTime()).seconds - (t.loc.start + want)) <= EPS) out.add(t.key);
    }
    return out;
  });
  for (const t of jobs) if (shortened.has(t.key)) { t.origDur = t.loc.dur; t.loc.dur = t.pl.endSec - t.pl.startSec; }
  // Moves and lengths are two transactions: live (27.0), a createSetEndAction made in the same compound as the move
  // is checked against the layer's parked start and refused ("Invalid parameter."), which sank the move with it.
  // Words from scratch: each word is a clone of its parked copy made straight at its time; the parked copies are removed
  // with the spares. Live short2 (27.0): about half the word layers MOVED into place (createMoveAction) were listed by
  // the API and saved in the project, yet Premiere neither drew nor rendered them; clones of those same layers, and
  // clones made straight at a word's time, drew every time.
  if (fresh) for (const t of jobs) if (Math.abs(t.loc.start - t.pl.startSec) > EPS) t.parked = { ...t.loc };
  const moveFailed = await batchEdit(live, "StyleCut: place text", async ({ seq }) => {
    const entries = [];
    const editor = fresh ? ppro.SequenceEditor.getEditor(seq) : null;
    for (const t of jobs) {
      if (Math.abs(t.loc.start - t.pl.startSec) <= EPS) continue;
      const it = await locate(seq, t.loc);
      if (!it) continue;
      const by = P.secs(t.pl.startSec - t.loc.start);
      entries.push({ key: t.key, make: () => [fresh ? editor.createCloneTrackItemAction(it, by, 0, 0, true, false) : it.createMoveAction(by)] });
    }
    return entries;
  });
  const lenFailed = await batchEdit(live, "StyleCut: text duration", async ({ seq }) => {
    const entries = [];
    for (const t of jobs) {
      if (moveFailed.has(t.key) || Math.abs(t.loc.dur - (t.pl.endSec - t.pl.startSec)) <= EPS) continue;
      const it = await locate(seq, { trackIndex: t.loc.trackIndex, start: t.pl.startSec, dur: t.loc.dur });
      if (it) entries.push({ key: t.key, make: () => [it.createSetEndAction(P.secs(t.pl.endSec))] });
    }
    return entries;
  });
  for (const t of jobs) if (lenFailed.has(t.key)) report.warnings.push(`Text "${t.pl.text.text || t.pl.name || t.pl.slotId}" keeps the reference length (${lenFailed.get(t.key)}).`);
  const landed = await live.read("checking text", async ({ seq }) => {
    const out = [];
    // the layer must START at its time (live short2: a neighbour covering the spot passed the old check while the
    // word itself had been cut away by another layer's move)
    for (const t of jobs) {
      const it = await locate(seq, { trackIndex: t.loc.trackIndex, start: t.pl.startSec, dur: Math.min(t.loc.dur, t.pl.endSec - t.pl.startSec) });
      out.push(Boolean(it) && Math.abs((await it.getStartTime()).seconds - t.pl.startSec) <= EPS * 2);
    }
    return out;
  });
  // Words from scratch: a word that did not land is cloned again on its own from its parked copy (live short2: 1 of
  // 34 words was missing after the shared transaction, with no error). What blocked it goes into the report.
  const why = new Map();
  if (fresh) {
    for (let k = 0; k < jobs.length; k++) {
      const t = jobs[k];
      if (landed[k] || !t.parked) continue;
      const want = t.pl.endSec - t.pl.startSec;
      const src = await live.read("finding a parked word", async ({ seq }) => Boolean(await locate(seq, t.parked)));
      if (!src) { why.set(t.key, "its parked copy was gone"); continue; }
      const f1 = await batchEdit(live, "StyleCut: place a word again", async ({ seq }) => {
        const it = await locate(seq, t.parked);
        return it ? [{ key: t.key, make: () => [ppro.SequenceEditor.getEditor(seq).createCloneTrackItemAction(it, P.secs(t.pl.startSec - t.parked.start), 0, 0, true, false)] }] : [];
      });
      if (f1.has(t.key)) { why.set(t.key, f1.get(t.key)); continue; }
      if (Math.abs(t.parked.dur - want) > EPS) {
        await batchEdit(live, "StyleCut: word length", async ({ seq }) => {
          const it = await locate(seq, { trackIndex: t.loc.trackIndex, start: t.pl.startSec, dur: t.parked.dur });
          return it ? [{ key: t.key, make: () => [it.createSetEndAction(P.secs(t.pl.endSec))] }] : [];
        });
      }
      const there = await live.read("checking a word", async ({ seq }) => {
        const track = await seq.getVideoTrack(t.loc.trackIndex);
        const out = [];
        for (const it of track ? P.clipItems(track) : []) {
          const a = (await it.getStartTime()).seconds, b = (await it.getEndTime()).seconds;
          if (b > t.pl.startSec + EPS && a < t.pl.endSec - EPS) out.push([a, b]);
        }
        return out;
      });
      if (there.some(([a]) => Math.abs(a - t.pl.startSec) <= EPS * 2)) { landed[k] = true; report.wordsPlacedAgain = (report.wordsPlacedAgain || 0) + 1; }
      else why.set(t.key, there.length ? `the spot holds ${there.map(([a, b]) => `${a.toFixed(2)}-${b.toFixed(2)}`).join(", ")}` : "the clone did not appear");
    }
  }
  const ok = [];
  jobs.forEach((t, k) => {
    if (!landed[k]) { report.fail(t.pl, moveFailed.get(t.key) || (why.has(t.key) ? `text layer could not be placed (${why.get(t.key)})` : "text layer could not be moved to its time")); return; }
    const want = t.pl.endSec - t.pl.startSec;
    if (lenFailed.has(t.key)) { t.loc.start = t.pl.startSec; ok.push(t); return; }
    if (want < (t.origDur || t.loc.dur) - EPS) report.warnings.push(`Text "${t.pl.text.text || t.pl.name || t.pl.slotId}" is shorter than in the reference; check its out-animation.`);
    t.loc.start = t.pl.startSec; t.loc.dur = want;
    ok.push(t);
  });
  // 4. new words, one transaction, then read back.
  // Words the API cannot read (Type-tool text) and that StyleCut has not seen yet: StyleCut Bridge reads them on
  // screen first (they are still the master's words in this copy), then types this song's words (UI assist).
  for (const t of ok) {
    if (t.pl.text.kind !== "unreadable") continue;
    report.uiAssist.push({ slotId: t.pl.slotId, name: t.pl.name || "word", action: "set_text", text: null, readFirst: true,
                           original: null, atSec: t.pl.startSec, endSec: t.pl.endSec,
                           trackIndex: t.loc.trackIndex, sequenceId: live.seqId, status: "pending" });
  }
  const wording = ok.filter((t) => t.pl.text.kind !== "unreadable" && t.pl.text.text !== t.pl.text.original);
  const noParam = new Set();
  if (wording.length) {
    const failed = await batchEdit(live, "StyleCut: replace text", async ({ seq }) => {
      noParam.clear();
      const entries = [];
      for (const t of wording) {
        const it = await locate(seq, t.loc);
        const tp = it ? pickText(await textParams(it), t.pl.text.original) : null;
        if (!tp) { noParam.add(t.key); continue; }
        entries.push({ key: t.key, make: () => { tp.value.setText(t.pl.text.text); return [tp.param.createSetValueAction(tp.param.createKeyframe(tp.value))]; } });
      }
      return entries;
    });
    // Live finding (27.0): writing MogrtText with createSetValueAction(createKeyframe(mogrtText)) — Adobe's own
    // sample pattern — returned success but the template kept its old words, and the param then threw "MogrtText is
    // encoded in a format that is not supported by this version of the API" on read. So every write is read back.
    const took = await live.read("checking text", async ({ seq }) => {
      const out = [];
      for (const t of wording) {
        const it = await locate(seq, t.loc);
        out.push(Boolean(it) && (await textParams(it)).some((p) => p.text === t.pl.text.text));
      }
      return out;
    });
    wording.forEach((t, k) => {
      if (noParam.has(t.key)) {
        // A Type-tool word (short2_1): the API cannot read or write its words, so StyleCut Bridge types them and the
        // panel fits the new word to the reference word's size (UI assist "set_text").
        report.uiAssist.push({ slotId: t.pl.slotId, name: t.pl.name || "word", action: "set_text", text: t.pl.text.text,
                               original: t.pl.text.original, atSec: t.pl.startSec, endSec: t.pl.endSec,
                               trackIndex: t.loc.trackIndex, sequenceId: live.seqId, status: "pending" });
        return;
      }
      if (failed.has(t.key) || !took[k]) {
        report.warnings.push(`Text at ${t.pl.startSec.toFixed(2)}s: Premiere did not take the new words "${t.pl.text.text}"; ` +
          `the layer still shows the reference words. Type them in by hand (Properties → Templates).`);
        report.unsup(t.pl, "text", failed.get(t.key) || "MOGRT text write not applied by Premiere (verified by reading back)");
        // Live 2026-12-12 (Effects_Test, back to u): three lyric lines kept the master's words and nothing typed them.
        // UI assist (Claude's hands) types them in the template's own text field instead.
        report.uiAssist.push({ slotId: t.pl.slotId, name: t.pl.name || "words", action: "set_text", text: t.pl.text.text,
                               original: t.pl.text.original, template: true, atSec: t.pl.startSec, endSec: t.pl.endSec,
                               trackIndex: t.loc.trackIndex, sequenceId: live.seqId, status: "pending" });
      }
    });
  }
  const used = new Set();
  for (const t of ok) {
    if (t.failed) continue;
    used.add(t.loc);
    report.placed += 1;
    report.texts = (report.texts || []).concat({ slotId: t.pl.slotId, text: t.pl.text.text, kind: t.pl.text.kind, atSec: t.pl.startSec });
  }
  // 5. layers (or spare copies) with no place in this song are removed (reported in the plan)
  const spare = [...pools.values()].flat().filter((loc) => !used.has(loc) && !jobs.some((t) => t.loc === loc))
    .concat(fresh ? [...kept.values()] : [])
    .concat(jobs.filter((t) => t.parked).map((t) => t.parked));   // fresh: the parked copies the words were cloned from
  if (spare.length) {
    await live.run("removing unused text", async ({ proj, seq }) => {
      const items = [];
      for (const loc of spare) { const it = await locate(seq, loc); if (it) items.push(it); }
      if (items.length) P.removeItems(proj, seq, items, "StyleCut: remove unused text");
    });
  }
  // 6. final check (live short2: 32 words reported placed, V2 showed 8): every placed word must still start at its
  // time once everything above is done; one that does not is reported as failed, with what the track holds instead.
  const tracks = [...new Set(ok.filter((t) => !t.failed).map((t) => t.loc.trackIndex))];
  const final = await live.read("final text check", async ({ seq }) => {
    const out = {};
    for (const ti of tracks) {
      out[ti] = [];
      for (const it of P.clipItems(await seq.getVideoTrack(ti))) {
        out[ti].push([(await it.getStartTime()).seconds, (await it.getEndTime()).seconds]);
      }
    }
    return out;
  });
  report.textTracks = Object.fromEntries(Object.entries(final).map(([k, v]) => [k, v.map(([a, b]) => [+a.toFixed(3), +b.toFixed(3)])]));
  for (const t of ok) {
    if (t.failed) continue;
    const there = (final[t.loc.trackIndex] || []).some(([a]) => Math.abs(a - t.pl.startSec) <= EPS * 2);
    if (!there) {
      report.placed -= 1;
      report.texts = report.texts.filter((x) => x.slotId !== t.pl.slotId);
      report.uiAssist = report.uiAssist.filter((u) => u.slotId !== t.pl.slotId);
      report.fail(t.pl, "word layer missing from its track after placing (final check)");
    }
  }
  // layers that never moved and kept their words' slot: their transitions in the copy are the reference's own
  if (fresh) return [];
  return [...stays].filter((loc) => used.has(loc)).map((loc) => ({ trackIndex: loc.trackIndex, start: loc.start, end: loc.start + loc.dur }));
}

// Transitions come from the saved project file (backend prproj.py; the API cannot read them) with type, cut point,
// length and alignment. Each is added at its cut: to the clip that starts there (else the one that ends there), with
// the same length and alignment (AddTransitionOptions.setTransitionAlignment, fraction of the length before the cut).
async function addTransitions(live, transitions, report, stayed = []) {
  const list = [];
  // Every clip at the cut (on its track) is a layer that stayed in place from the reference: the copy still has the
  // reference's own transition there, with its exact alignment, so it is kept rather than added again.
  const at = (t, edge) => stayed.some((l) => l.trackIndex === t.trackIndex && Math.abs(l[edge] - t.atSec) < 0.02);
  const keepOwn = (t) => t.trackKind === "video" && (t.singleSided ? at(t, "start") || at(t, "end") : at(t, "start") && at(t, "end"));
  transitions.forEach((t, k) => {
    if (keepOwn(t)) { report.transitionsKept = (report.transitionsKept || 0) + 1; return; }
    if (t.trackKind !== "video") { report.unsup({ slotId: "transition" }, `${t.name || "audio transition"} (audio)`, "the API has no way to add audio transitions"); return; }
    if (!t.matchName) { report.unsup({ slotId: "transition" }, t.name || "transition", "transition type unknown (save the project before analysing so it can be read from the file)"); return; }
    list.push({ key: `tr${k}`, t });
  });
  if (!list.length) return;
  const missing = new Set(), bad = new Map();
  const failed = new Map();
  // One transaction for all (live: adding them one by one gave the same result).
  for (const group of [list]) {
  const f = await batchEdit(live, "StyleCut: transitions", async ({ seq }) => {
    for (const { key } of group) { missing.delete(key); bad.delete(key); }
    const entries = [];
    for (const { key, t } of group) {
      const track = await seq.getVideoTrack(t.trackIndex);
      let incoming = null, outgoing = null;
      for (const it of track ? P.clipItems(track) : []) {
        const s = (await it.getStartTime()).seconds, e = (await it.getEndTime()).seconds;
        if (Math.abs(s - t.atSec) < 0.02) incoming = it;
        if (Math.abs(e - t.atSec) < 0.02) outgoing = it;
      }
      const target = incoming || outgoing;
      if (!target) { missing.add(key); continue; }
      let tr, opts;
      try {
        tr = ppro.TransitionFactory.createVideoTransition(t.matchName);
        opts = new ppro.AddTransitionOptions().setApplyToStart(Boolean(incoming)).setDuration(P.secs(t.durationSec));
        if (t.alignment != null && typeof opts.setTransitionAlignment === "function") opts = opts.setTransitionAlignment(t.alignment) || opts;
        if ((t.singleSided || !(incoming && outgoing)) && typeof opts.setForceSingleSided === "function") opts = opts.setForceSingleSided(true) || opts;
      } catch (e) { if (isStale(e)) throw e; bad.set(key, e.message); continue; }
      entries.push({ key, make: () => [target.createAddVideoTransitionAction(tr, opts)] });
    }
    return entries;
  });
  for (const [k, v] of f) failed.set(k, v);
  }
  let added = 0;
  for (const { key, t } of list) {
    if (missing.has(key)) report.warnings.push(`No clip at ${t.atSec.toFixed(2)}s for transition ${t.name || t.matchName}.`);
    const why = bad.get(key) || failed.get(key);
    if (why) report.unsup({ slotId: "transition" }, t.name || t.matchName, why);
    else if (!missing.has(key)) added += 1;
  }
  report.transitionsAdded = (report.transitionsAdded || 0) + added;
}

// Nested sequences (live 27.0, the user's example short2_1): copying a sequence keeps its clips, effects and Object
// Masks, but its nest clips still show the ORIGINAL nested sequences. So every nest is copied too, built first, and each
// parent's nest clips are placed again from the copied child (a sequence item placed with createOverwriteItemAction),
// then trimmed and given their effects (zoom keyframes) like any clip. A nest's picture and sound are placed together.
async function placeNests(live, nestPls, clones, opts, report) {
  const video = nestPls.filter((p) => p.trackKind === "video");
  const audio = nestPls.filter((p) => p.trackKind === "audio");
  const pairOf = (v) => audio.find((a) => a.nestedSequenceId === v.nestedSequenceId && Math.abs(a.startSec - v.startSec) < EPS * 4
    && Math.abs(a.endSec - v.endSec) < EPS * 4);
  const entries = video.map((v) => ({ pl: v, audio: pairOf(v) || null }));
  for (const a of audio) if (!video.some((v) => pairOf(v) === a)) entries.push({ pl: a, audioOnly: true });
  if (!entries.length) return [];
  entries.forEach((e, k) => { e.key = `nest${k}`; });
  const frame = await live.read("sequence timebase", ({ seq }) => frameSec(seq));
  const nudge = frame / 4;
  // Unwanted halves go to tracks of their own and are removed afterwards: the picture of a sound-only use, the sound of
  // a picture-only use (never onto the camera-audio track, where it would replace take audio).
  // Live 27.0: an index past the last track creates ONE new track there (index = current count), so that is the spare.
  const spare = await live.read("track count", async ({ seq }) => ({ video: await seq.getVideoTrackCount(), audio: await seq.getAudioTrackCount() }));
  const spareAudio = spare.audio;
  const childItem = async (proj, e) => {
    const child = clones.has(e.pl.nestedSequenceId) ? await P.sequenceById(proj, clones.get(e.pl.nestedSequenceId)) : null;
    return child ? child.getProjectItem() : null;
  };
  // The range is set on the copied nest itself (a new item, never busy) before placing — one use of each nest per round.
  const pending = [...entries];
  while (pending.length) {
    const round = [], used = new Set();
    for (const e of [...pending]) {
      if (used.has(e.pl.nestedSequenceId)) continue;
      used.add(e.pl.nestedSequenceId);
      round.push(e);
      pending.splice(pending.indexOf(e), 1);
    }
    await batchEdit(live, "StyleCut: nest ranges", async ({ proj }) => {
      const out = [];
      for (const e of round) {
        const item = await childItem(proj, e);
        if (!item) continue;
        const clip = ppro.ClipProjectItem.cast(item);
        const inSec = e.pl.sourceInSec || 0, dur = e.pl.endSec - e.pl.startSec;
        out.push({ key: e.key, make: () => [clip.createSetInOutPointsAction(P.secs(inSec + nudge), P.secs(inSec + dur + nudge))] });
      }
      return out;
    });
    const failed = await batchEdit(live, "StyleCut: place nested sequences", async ({ proj, seq }) => {
      const out = [];
      for (const e of round) {
        const item = await childItem(proj, e);
        if (!item) { e.missing = true; continue; }
        const vIdx = e.audioOnly ? spare.video : e.pl.trackIndex;
        const aIdx = e.audioOnly ? e.pl.trackIndex : (e.audio ? e.audio.trackIndex : spareAudio);
        out.push({ key: e.key, make: () => [ppro.SequenceEditor.getEditor(seq).createOverwriteItemAction(item, P.secs(e.pl.startSec), vIdx, aIdx)] });
      }
      return out;
    });
    for (const e of round) if (failed.has(e.key)) e.failed = failed.get(e.key);
    const cleared = await batchEdit(live, "StyleCut: clear nest ranges", async ({ proj }) => {
      const out = [];
      for (const e of round) {
        const item = await childItem(proj, e);
        if (item) out.push({ key: e.key, make: () => [ppro.ClipProjectItem.cast(item).createClearInOutPointsAction()] });
      }
      return out;
    });
    if (cleared.size) report.warnings.push("In/out points of a copied nested sequence could not be cleared; clear them in the Project panel.");
  }
  const ok = entries.filter((e) => !e.missing && !e.failed);
  for (const e of entries) {
    if (e.missing) report.fail(e.pl, "the copy of this nested sequence was not found");
    else if (e.failed) report.fail(e.pl, `Premiere did not place the nested sequence: ${e.failed}`);
  }
  // remove the unwanted halves
  const extras = ok.filter((e) => e.audioOnly || !e.audio);
  if (extras.length) {
    try {
      await live.run("removing unused nest parts", async ({ proj, seq }) => {
        const items = [];
        for (const e of extras) {
          const mid = e.pl.startSec + (e.pl.endSec - e.pl.startSec) / 2;
          const track = e.audioOnly ? await seq.getVideoTrack(spare.video) : await seq.getAudioTrack(spareAudio);
          const it = track ? await itemCovering(track, mid) : null;
          if (it) items.push(it);
        }
        if (items.length) P.removeItems(proj, seq, items, "StyleCut: remove unused nest parts");
      });
    } catch (e) {
      if (isStale(e)) throw e;
      report.warnings.push(`Extra picture/sound of a nested sequence stayed on a spare track (${e && e.message ? e.message : e}); delete it.`);
    }
  }
  const jobs = [];
  for (const e of ok) for (const pl of [e.pl, e.audio].filter(Boolean)) jobs.push({ key: `${e.key}.${pl.trackKind}`, pl, dur: pl.endSec - pl.startSec });
  return checkPlacements(live, jobs, frame, report);
}

// What applyDeferredEffects needs to find the clip again and rebuild its effects (plain JSON, kept in the report).
// Motion, Opacity and Time Remapping are set when the clip is placed; only the look effects wait for the mask.
// Live 2026-12-12 (Effects_Test): Opacity copied again after the mask (which sits inside Opacity, with its own
// "Blend Mode") left the dancers' Hard Mix on Normal, so the color accents of the master were gone.
const PLACED_WITH_CLIP = new Set(["AE.ADBE Motion", "AE.ADBE Opacity", "AE.ADBE Time Remapping"]);
function deferredPl(pl, j) {
  return { slotId: pl.slotId, name: pl.name, trackKind: pl.trackKind, trackIndex: pl.trackIndex, startSec: pl.startSec,
           endSec: j.expectEnd != null ? j.expectEnd : pl.endSec,
           components: (pl.components || []).filter((c) => !PLACED_WITH_CLIP.has(c.matchName)), reframe: null };
}

// After UI Assist made a clip's Object Mask: its effects, held back by buildSequence.
async function applyDeferredEffects(seqId, pls) {
  const report = new Report({ placements: pls });
  const live = new Live(seqId, report, { delays: RETRY_SEC });
  const jobs = pls.map((pl) => {
    const probe = pl.startSec + (pl.endSec - pl.startSec) / 2;
    return { key: `deferred.${pl.slotId}`, pl, dur: pl.endSec - pl.startSec,
             itemOf: async (seq) => {
               const it = await itemCovering(await trackOf(seq, pl.trackKind, pl.trackIndex), probe);
               if (!it) throw new Error("the clip is no longer on its track");
               return it;
             } };
  });
  await rebuildEffects(live, jobs, report, () => null);
  return report.toJSON();
}

// Build one copied sequence from its placements: keep its text layers, clear it, place media and nests, rebuild
// effects, then text. Returns the placed jobs (for the report and subclip filing).
async function buildSequence(live, plan, mine, ctx) {
  const { report, progress, phase, clones, productionDir, signal } = ctx;
  const texts = mine.filter((p) => p.text);
  const kept = await keepTextLayers(live, texts);
  await emptySequence(live, [...kept.values()]);
  await setAspect(live, plan.aspectRatio, report);
  const state = await loadItemMap(productionDir, await live.read("project id", ({ proj }) => proj.guid.toString()));
  // Live (2026-12-10): after a crash Premiere reopened the recovered project under a new project id with the same
  // items, so the footage looked "not imported". A map from another project id is used when all its items are here.
  if (!Object.keys(state.map).length) {
    const here = await live.projectItems();
    const other = Object.values(state.doc || {}).find((m) => Object.keys(m).length && Object.values(m).every((id) => here.get(id)));
    if (other) state.map = { ...other };
  }
  // Camera (take) audio goes to one extra, muted track so it never mixes with the song.
  const cameraAudioTrack = await live.read("track count", ({ seq }) => seq.getAudioTrackCount());
  const cameraAudioSlots = new Map(mine
    .filter((p) => p.trackKind === "audio" && !["song_audio", "nest", "text"].includes(p.role) && (p.assetId || p.reuseProjectItemId))
    .map((p) => [`${p.assetId || p.reuseProjectItemId}@${p.startSec.toFixed(3)}`, p.trackIndex]));
  // Audio slots first: a video slot placed later must not have its camera audio replace an audio slot.
  const media = mine.filter((p) => !p.text && p.role !== "nest")
    .sort((a, b) => (a.trackKind === "audio" ? 0 : 1) - (b.trackKind === "audio" ? 0 : 1));
  if (signal && signal.aborted) throw new Error("Generation cancelled.");
  const placed = (await phase("Placing clips", () =>
    placeMedia(live, media, state.map, { cameraAudioTrack, cameraAudioSlots }, report, ctx.label, progress))) || [];
  const nestPls = mine.filter((p) => p.role === "nest");
  const nested = nestPls.length ? (await phase("Nested sequences", () => placeNests(live, nestPls, clones, { cameraAudioTrack }, report))) || [] : [];
  const all = [...placed, ...nested];
  // A clip that gets an Object Mask gets its effects only after the mask is made (UI Assist): the mask tool picks
  // the performer cleanly on the plain picture, not after Extract/Lumetri (the editor, 2026-12-12: "do the masks
  // first before the effects since it's harder to select and get a clean mask after the effects are added").
  // Only the look waits (Lumetri, Extract, Color Mixer...); Motion/Opacity and the reframe stay, so the Bridge clicks
  // the performer where the final framing puts them.
  const LOOK_KEEP = PLACED_WITH_CLIP;
  const lookOf = (pl) => (pl.components || []).filter((c) => !LOOK_KEEP.has(c.matchName));
  const masked = (j) => (j.pl.uiAssist || []).some((a) => a.action === "object_mask") && lookOf(j.pl).length > 0;
  const now = all.map((j) => masked(j) ? { ...j, pl: { ...j.pl, components: (j.pl.components || []).filter((c) => LOOK_KEEP.has(c.matchName)) } } : j);
  if (now.length) await phase("Effects", () => rebuildEffects(live, now, report, progress));
  for (const j of all) {
    const pl = j.pl;
    if (j.speed) {
      report.uiAssist.push({ slotId: pl.slotId, name: pl.name, action: "set_speed", speed: j.speed, atSec: pl.startSec,
                             endSec: pl.endSec, trackKind: pl.trackKind, trackIndex: pl.trackIndex, sequenceId: live.seqId,
                             stretchToEnd: Boolean(j.stretchTo), status: "pending" });
    } else if (pl.speed != null && Math.abs(pl.speed - 1) > 1e-6) {
      report.unsup(pl, "speed", `reference speed ${pl.speed}${pl.reversed ? " (reversed)" : ""} cannot be set through the API`);
    }
    for (const a of pl.uiAssist || []) {
      report.uiAssist.push({ slotId: pl.slotId, name: pl.name, action: a.action, atSec: pl.startSec, endSec: pl.endSec,
                             trackIndex: pl.trackIndex, subject: a.subject || null, sourceSize: a.sourceSize || null,
                             sequenceId: live.seqId, status: "pending",
                             ...(a.action === "object_mask" && a.tracking ? { tracking: a.tracking } : {}),
                             ...(a.action === "object_mask" && a.assignTo ? { assignTo: a.assignTo } : {}),
                             ...(a.action === "object_mask" && masked(j) ? { deferEffects: deferredPl(pl, j) } : {}),
                             ...(a.action === "replay" ? { recipeId: a.recipeId, label: a.label, steps: a.steps, expect: a.expect,
                                                           trackKind: pl.trackKind } : {}) });
    }
    report.placed += 1;
  }
  const stayed = (await phase("Text layers", () => placeTextLayers(live, texts, kept, plan, report))) || [];
  const refId = ctx.refId;
  const mineTr = (plan.transitions || []).filter((t) => (t.sequenceId || refId) === ctx.ref);
  if (mineTr.length) await phase("Transitions", () => addTransitions(live, mineTr, report, stayed));
  try {
    const added = await live.run("muting camera audio", async ({ seq }) => {
      const n = await seq.getAudioTrackCount();
      if (n <= cameraAudioTrack) return 0;
      // A StyleCut Remote take has two audio tracks (iPhone mic, then the "Song" copy of the playback), so placing it
      // can add more than one track: mute every track added for camera audio, or the song would play twice.
      for (let k = cameraAudioTrack; k < n; k++) await soft(async () => (await seq.getAudioTrack(k)).setMute(true));
      return n - cameraAudioTrack;
    });
    if (added) report.warnings.push(`Camera audio from takes was placed on the last ${added > 1 ? `${added} audio tracks` : "audio track"} (muted). Delete ${added > 1 ? "them" : "it"} if unwanted.`);
  } catch (e) { report.warnings.push(`The camera audio track could not be muted (${e.message}).`); }
  return placed;
}

// opts.retryDelaysSec: back-off for steps Premiere refuses (tests shorten it).
// onProgress(fraction, label): label names the phase that just finished.
async function generate(productionDir, plan, blueprint, { onProgress, signal, retryDelaysSec, fileSubclips = true, open = false } = {}) {
  const report = new Report(plan);
  let at = 0;
  const progress = (x, label) => { at = x; if (onProgress) onProgress(x, label); };
  const onWait = (label, sec) => progress(at, `Premiere is busy; waiting (${sec} s) to continue: ${label.replace(/^StyleCut: /, "")}`);
  // The one full walk of the bins, before any edit (see Live.projectItems).
  const items = await new Live(null, report).projectItems();
  const liveOpts = { signal, delays: retryDelaysSec || RETRY_SEC, items, onWait };
  // A phase that still fails after all waiting is reported and the run goes on: the editor gets every clip that could
  // be placed, with the report saying what is missing, instead of nothing.
  const phase = async (name, fn) => {
    try { return await fn(); } catch (e) {
      report.fail({ slotId: name, name }, `${name} did not finish: ${e.message}`, e);
      return null;
    }
  };
  const refId = blueprint.referenceSequenceId;
  const nests = plan.nests || [];
  const refIds = new Set([refId, ...nests.map((n) => n.sequenceId)]);
  // copies: the reference and each nested sequence it shows (reference id -> copy id)
  const clones = new Map();
  const root = new Live(null, report, liveOpts);
  clones.set(refId, await cloneReference(root, refId, plan.sequenceName));
  for (const n of nests) clones.set(n.sequenceId, await cloneReference(root, n.sequenceId, `${plan.sequenceName} · ${n.name}`));
  for (const [ref, copy] of clones) if (refIds.has(copy) || copy === ref) throw new Error("Refusing to edit a reference sequence.");
  const seqId = clones.get(refId);
  // Tagged first, while the copies are idle: live (27.0), tagging right after a 279-clip edit was refused for over a
  // minute while Premiere was still busy with the sequence. A failed generation keeps the tag; its report says so.
  for (const [ref, copy] of clones) {
    try {
      await new Live(copy, report, liveOpts).run("tagging the generated sequence", ({ proj, seq }) => P.setProps(proj, seq, {
        "stylecut.role": ref === refId ? "generated" : "generated-nest", "stylecut.planId": plan.planId,
        "stylecut.referenceSequenceId": ref,
      }));
    } catch (e) {
      // A missing tag must not stop or fail the generation.
      report.warnings.push(`A sequence could not be tagged as StyleCut output (${e.message}); it is complete otherwise.`);
    }
  }
  progress(0.05, "Copied the reference");
  const ctx = { report, progress, phase, clones, productionDir, signal };
  // children first (plan.nests is deepest first), so a parent places finished copies; the reference copy last
  const order = [...nests.map((n) => n.sequenceId), refId];
  const placed = [];
  for (const ref of order) {
    const mine = plan.placements.filter((p) => (p.sequenceId || refId) === ref);
    if (order.length > 1) progress(at, ref === refId ? "Main sequence" : `Nested sequence ${nests.find((n) => n.sequenceId === ref).name}`);
    // subclip names carry the sequence they are cut for: names are how the new subclips are found after cutting
    const label = ref === refId ? plan.sequenceName : `${plan.sequenceName} · ${nests.find((n) => n.sequenceId === ref).name}`;
    placed.push(...await buildSequence(new Live(clones.get(ref), report, liveOpts), plan, mine, { ...ctx, label, ref, refId }));
  }
  progress(0.8, "Text layers");
  // Filed last: live (27.0), moving 260 new subclips into a bin kept Premiere busy for minutes (effects waited 2 min
  // with filing first, under 1 s without), so the edit is finished before Premiere gets that work.
  if (fileSubclips && placed.length) {
    progress(0.95, "Filing subclips");
    try {
      await fileSubclipsAt(new Live(seqId, report, liveOpts), placed.map((j) => j.sub).filter(Boolean), plan.sequenceName);
    } catch (e) {
      report.warnings.push(`The subclips for this sequence stay next to their takes (moving them failed: ${e.message}).`);
    }
  }
  // Show the made sequence in the Timeline (live: several made sequences share a name; the editor and the checks
  // must look at the right one). Only for the editor's Make: the phone previews are built here too.
  if (open) await soft(async () => new Live(seqId, report, liveOpts).run("opening the made sequence", async ({ proj, seq }) => {
    if (typeof proj.openSequence === "function") await proj.openSequence(seq);
    await proj.setActiveSequence(seq);
  }), null);
  progress(1, "Done");
  return { sequenceId: seqId, sequenceName: plan.sequenceName,
           nestSequenceIds: nests.map((n) => clones.get(n.sequenceId)), referenceSequenceIds: [...refIds],
           ...report.toJSON() };
}

// "Start my master": a NEW sequence for one song with each camera setup's picked take stacked and lined up with the
// song (backend starter_plan). Nothing is cloned or changed; the creator edits it by hand and makes it the master.
async function startMaster(productionDir, plan, { onProgress } = {}) {
  const report = new Report(plan);
  const progress = (x, label) => { if (onProgress) onProgress(x, label); };
  const items = await new Live(null, report).projectItems();
  const liveOpts = { delays: RETRY_SEC, items };
  const root = new Live(null, report, liveOpts);
  const state = await loadItemMap(productionDir, await root.read("project id", ({ proj }) => proj.guid.toString()));
  const first = plan.placements.find((p) => p.trackKind === "video");
  const pid = first && state.map[first.assetId];
  const item = pid && items.get(pid);
  if (!item) throw new Error("The takes are not in this Premiere project yet. Import the production first.");
  // created once, outside the retry loop (a retried create would make a second sequence)
  const proj = await P.project();
  const seq = await proj.createSequenceFromMedia(plan.sequenceName, [item]);
  if (!seq) throw new Error("Premiere did not create the sequence.");
  const seqId = seq.guid.toString();
  progress(0.2, "Lining up your takes");
  const phase = async (name, fn) => {
    try { return await fn(); } catch (e) { report.fail({ slotId: name, name }, `${name} did not finish: ${e.message}`, e); return null; }
  };
  const live = new Live(seqId, report, liveOpts);
  await buildSequence(live, plan, plan.placements, { report, progress, phase, clones: new Map(), productionDir,
                                                     label: plan.sequenceName, ref: null, refId: null });
  // only the song plays: every audio track but A1 (the take's own sound) is muted
  await soft(async () => live.run("muting take audio", async ({ seq: sq }) => {
    const n = await sq.getAudioTrackCount();
    for (let k = 1; k < n; k++) await soft(async () => (await sq.getAudioTrack(k)).setMute(true));
  }), null);
  await soft(async () => live.run("opening the master", async ({ proj: pj, seq: sq }) => {
    if (typeof pj.openSequence === "function") await pj.openSequence(sq);
    await pj.setActiveSequence(sq);
  }), null);
  progress(1, "Done");
  return { sequenceId: seqId, sequenceName: plan.sequenceName, ...report.toJSON() };
}

// "Add the song": the song of the open master on its first empty audio track, lined up like Start my master does
// (song part from 0). Nothing else in the sequence changes, except that the other audio tracks are muted so only
// the song plays.
async function addSong(productionDir, seqId, songPl) {
  const report = new Report({ placements: [songPl] });
  const items = await new Live(null, report).projectItems();
  const live = new Live(seqId, report, { delays: RETRY_SEC, items });
  const state = await loadItemMap(productionDir, await live.read("project id", ({ proj }) => proj.guid.toString()));
  const track = await live.read("finding an empty audio track", async ({ seq }) => {
    const n = await seq.getAudioTrackCount();
    for (let i = 0; i < n; i++) if (!P.clipItems(await trackOf(seq, "audio", i)).length) return i;
    return n;
  });
  const pl = { ...songPl, trackIndex: track };
  await placeMedia(live, [pl], state.map, { cameraAudioTrack: track, cameraAudioSlots: new Map() }, report, "song", () => null);
  if (report.failed.length) throw new Error(report.failed[0].error);
  await soft(async () => live.run("muting the other audio", async ({ seq }) => {
    const n = await seq.getAudioTrackCount();
    for (let k = 0; k < n; k++) if (k !== track) await soft(async () => (await seq.getAudioTrack(k)).setMute(true));
  }), null);
  return { track };
}

module.exports = { sameNameSkips, generate, startMaster, addSong, applyDeferredEffects, placeRange, keyframeTime, warpOffset, toValue, Report, Live, itemCovering, trace, batchEdit,
  _internal: { cloneReference, keepTextLayers, emptySequence, setAspect, placeMedia, placeNests, rebuildEffects, placeTextLayers } };
