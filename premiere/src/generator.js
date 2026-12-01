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
const { safe, TICKS_PER_SECOND } = require("./util");

const EPS = 0.5 / 120; // half a frame at 120 fps, in seconds

class Report {
  constructor(plan) {
    this.plan = plan;
    this.placed = 0;
    this.failed = [];
    this.unsupported = [];
    this.uiAssist = [];   // actions the API cannot do (Object Mask): for the UI assist (phase 16) or by hand
    this.warnings = [...(plan.warnings || [])];
  }
  fail(slot, why, err = null) {
    const where = err && err.stack ? String(err.stack).split("\n").slice(1, 4).map((l) => l.trim()) : undefined;
    this.failed.push({ slotId: slot.slotId, name: slot.name, error: why || "unknown error", where });
  }
  unsup(slot, what, why) { this.unsupported.push({ slotId: slot.slotId, property: what, reason: why }); }
  toJSON() {
    return { placed: this.placed, failed: this.failed, unsupported: this.unsupported, warnings: this.warnings,
             uiAssist: this.uiAssist, texts: this.texts || [],
             status: this.failed.length === 0 ? (this.unsupported.length ? "partial" : "succeeded") : this.placed ? "partial" : "failed" };
  }
}

async function cloneReference(proj, ref, name) {
  const before = new Set((await proj.getSequences()).map((s) => s.guid.toString()));
  P.transact(proj, "StyleCut: clone reference", (c) => c.addAction(ref.createCloneAction()));
  const created = (await proj.getSequences()).filter((s) => !before.has(s.guid.toString()));
  if (created.length !== 1) throw new Error(`Expected one cloned sequence, found ${created.length}`);
  const seq = created[0];
  const item = await seq.getProjectItem();
  P.transact(proj, "StyleCut: name sequence", (c) => c.addAction(item.createSetNameAction(name)));
  return seq;
}

async function emptySequence(proj, seq, keepLocs = []) {
  const keep = async (kind, idx, it) => {
    if (kind !== "video") return false;
    const st = (await it.getStartTime()).seconds;
    return keepLocs.some((l) => l.trackIndex === idx && Math.abs(l.start - st) < EPS * 4);
  };
  const all = [];
  const vt = await P.videoTracks(seq), at = await P.audioTracks(seq);
  for (const [kind, tracks] of [["video", vt], ["audio", at]]) {
    for (let i = 0; i < tracks.length; i++) {
      for (const it of P.clipItems(tracks[i])) if (!(await keep(kind, i, it))) all.push(it);
    }
  }
  P.removeItems(proj, seq, all, "StyleCut: clear clone");
}

async function setAspect(proj, seq, aspect, report) {
  if (!aspect) return;
  const frame = await seq.getFrameSize();
  const want = aspect.width / aspect.height;
  if (Math.abs(frame.width / frame.height - want) < 1e-3) return;
  const long = Math.max(frame.width, frame.height);
  const rect = new ppro.RectF();
  if (want >= 1) { rect.width = long; rect.height = Math.round(long / want / 2) * 2; }
  else { rect.height = long; rect.width = Math.round(long * want / 2) * 2; }
  const settings = await seq.getSettings();
  await settings.setVideoFrameRect(rect);
  P.transact(proj, "StyleCut: aspect ratio", (c) => c.addAction(seq.createSetSettingsAction(settings)));
  report.warnings.push(`Frame changed to ${rect.width}x${rect.height}; transforms were copied from the reference frame and need review.`);
}

async function findItem(track, startSec) {
  for (const it of P.clipItems(track)) {
    const st = await it.getStartTime();
    if (Math.abs(st.seconds - startSec) < EPS * 4) return it;
  }
  return null;
}

// Place source range [inSec, outSec) of a project item at atSec. Live finding (27.0): an overwrite created in
// the same transaction as the project item's in/out change places the clip from source 0 at full length,
// so the in/out is set in its own transaction first; if the placed item still has the wrong in point, the
// track item(s) are corrected with createSetInPointAction + createSetEndAction.
// Returns { item, method } where method is "inout", "trackitem" or "unverified".
async function placeRange(proj, seq, projectItem, { inSec, outSec, atSec, vIdx, aIdx, kind = "video" }) {
  // Live finding (27.0): track-item and editor wrappers can become invalid after any transaction ("The script
  // object is no longer valid."). So nothing is reused across transactions: the editor is fetched inside each
  // action builder and items are looked up again (by the middle of their planned range) before every step.
  const clip = ppro.ClipProjectItem.cast(projectItem);
  const dur = outSec - inSec;
  const mid = atSec + dur / 2;
  // Live finding (27.0): the overwrite sometimes starts one frame early (source 5.4 s -> 5.367 s at 30 fps) even
  // with exact tick values: Premiere floors the in point. Aim a quarter frame into the intended frame so flooring or
  // rounding both land on it; this avoids the correction edits below in the common case.
  const seqFrame = await safe(async () => Number((await seq.getTimebase()).ticksNumber ?? (await seq.getTimebase())) / TICKS_PER_SECOND, 1 / 30);
  const nudge = (Number.isFinite(seqFrame) && seqFrame > 0 ? seqFrame : 1 / 30) / 4;
  P.transactWith(proj, "StyleCut: source range", () => [clip.createSetInOutPointsAction(P.secs(inSec + nudge), P.secs(outSec + nudge))]);
  P.transactWith(proj, "StyleCut: place clip", () => [ppro.SequenceEditor.getEditor(seq).createOverwriteItemAction(projectItem, P.secs(atSec), vIdx, aIdx)]);
  P.transactWith(proj, "StyleCut: reset source in/out", () => [clipItemClear(clip)]);
  const audioTracks = await seq.getAudioTrackCount();
  const targets = [{ k: kind, i: kind === "video" ? vIdx : aIdx }];
  if (kind === "video" && aIdx >= 0 && aIdx < audioTracks) targets.push({ k: "audio", i: aIdx });
  const look = async (t) => itemCovering(t.k === "video" ? await seq.getVideoTrack(t.i) : await seq.getAudioTrack(t.i), mid);
  if (!(await look(targets[0]))) return { item: null, method: "unverified" };
  // Within half a frame of the sequence counts as placed exactly (Premiere snaps to frames).
  const frameSec = await safe(async () => Number((await seq.getTimebase()).ticksNumber ?? (await seq.getTimebase())) / TICKS_PER_SECOND, 1 / 30);
  const tol = (Number.isFinite(frameSec) && frameSec > 0 ? frameSec : 1 / 30) / 2 + 1e-6;
  const inOk = async (it) => Math.abs((await it.getInPoint()).seconds - inSec) < tol;
  const endOk = async (it) => Math.abs((await it.getEndTime()).seconds - (atSec + dur)) < tol;
  let method = "inout";
  for (const t of targets) {
    // Actions are created inside transactWith: creating them outside lockedAccess throws "Requires locked access".
    let it = await look(t);
    if (!it) continue;
    if (!(await inOk(it))) {
      // Setting the in point trims the head, so the start moves too (live: a one-frame gap appeared); move the
      // item back by the offset (createMoveAction is relative) and re-trim the tail.
      P.transactWith(proj, "StyleCut: source in", () => [it.createSetInPointAction(P.secs(inSec))]);
      it = await look(t);
      const drift = it ? atSec - (await it.getStartTime()).seconds : 0;
      if (it && Math.abs(drift) >= tol) P.transactWith(proj, "StyleCut: restore start", () => [it.createMoveAction(P.secs(drift))]);
      method = "trackitem";
      it = await look(t);
    }
    if (it && !(await endOk(it))) P.transactWith(proj, "StyleCut: trim", () => [it.createSetEndAction(P.secs(atSec + dur))]);
  }
  const main = await look(targets[0]);
  if (!main || !(await inOk(main)) || !(await endOk(main))) method = "unverified";
  return { item: main, method };
}

// Live finding (27.0): after a burst of edits Premiere can refuse ALL scripting objects for a while — even freshly
// fetched ones — with "The script object is no longer valid.", then accept them again (measured: recovered after
// ~15–60 s). So such steps are retried with back-off; fn must look everything up fresh on each call.
const STALE = /no longer valid/i;
const BACKOFF_SEC = [1, 2, 4, 8, 15, 30];
async function retryStale(fn, report, what, signal) {
  let waited = 0;
  for (let attempt = 0; ; attempt++) {
    try {
      const r = await fn();
      if (waited) report.warnings.push(`${what}: Premiere refused scripting for ~${waited}s; succeeded after waiting.`);
      return r;
    } catch (e) {
      if (!STALE.test(String(e && e.message)) || attempt >= BACKOFF_SEC.length || (signal && signal.aborted)) throw e;
      await new Promise((r) => setTimeout(r, BACKOFF_SEC[attempt] * 1000));
      waited += BACKOFF_SEC[attempt];
    }
  }
}

// The clip on `track` that covers time `t` (seconds), if any.
async function itemCovering(track, t) {
  if (!track) return null;
  for (const it of P.clipItems(track)) {
    const st = (await it.getStartTime()).seconds, en = (await it.getEndTime()).seconds;
    if (st - EPS <= t && t < en - EPS) return it;
  }
  return null;
}
const clipItemClear = (clip) => clip.createClearInOutPointsAction();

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
  return P.secs(pl.sourceInSec + (t - refIn) * scale);
}

// getComp(): the component, fetched fresh (27.0 invalidates wrappers after transactions).
async function applyParams(proj, getComp, saved, pl, slotReport, label) {
  const n = await safe(async () => (await getComp()).getParamCount(), 0);
  for (const sp of saved.params || []) {
    if (sp.index >= n) { slotReport.unsup(pl, `${label}.${sp.displayName || sp.index}`, "parameter missing on target"); continue; }
    if (sp.readable === false) { slotReport.unsup(pl, `${label}.${sp.displayName || sp.index}`, "value was not readable on the reference"); continue; }
    if (sp.displayName === "" && !(sp.keyframes && sp.keyframes.length)) continue;  // internal state params (see snapshot diff)
    try {
      let param = (await getComp()).getParam(sp.index);
      if (sp.keyframes && sp.keyframes.length) {
        P.transactWith(proj, "StyleCut: keyframes", () => {
          const acts = [param.createSetTimeVaryingAction(true)];
          for (const kf of sp.keyframes) {
            const k = param.createKeyframe(toValue(kf.value));
            k.position = keyframeTime(kf.ticks, pl);
            acts.push(param.createAddKeyframeAction(k));
          }
          return acts;
        });
        for (const kf of sp.keyframes) {
          if (kf.interpolation == null) continue;
          param = (await getComp()).getParam(sp.index);
          P.transactWith(proj, "StyleCut: interpolation", () => [
            param.createSetInterpolationAtKeyframeAction(keyframeTime(kf.ticks, pl), kf.interpolation, false)]);
        }
      } else if (sp.value !== null && sp.value !== undefined) {
        P.transactWith(proj, "StyleCut: param", () => [param.createSetValueAction(param.createKeyframe(toValue(sp.value)), true)]);
      }
    } catch (e) {
      slotReport.unsup(pl, `${label}.${sp.displayName || sp.index}`, e.message);
    }
  }
}

// getItem(): the placed track item, looked up fresh. Components are addressed by index, never held.
async function rebuildComponents(proj, getItem, pl, kind, report) {
  const chainNow = async () => (await getItem()).getComponentChain();
  const used = new Set();  // component indices already matched
  for (const saved of pl.components || []) {
    let chain = await chainNow();
    let idx = -1;
    for (let i = 0; i < chain.getComponentCount(); i++) {
      if (used.has(i)) continue;
      if ((await safe(() => chain.getComponentAtIndex(i).getMatchName(), "")) === saved.matchName) { idx = i; break; }
    }
    if (idx < 0) {
      try {
        const comp = kind === "video"
          ? await ppro.VideoFilterFactory.createComponent(saved.matchName)
          : await ppro.AudioFilterFactory.createComponentByDisplayName(saved.displayName, await getItem());
        P.transactWith(proj, "StyleCut: add effect", () => [chain.createAppendComponentAction(comp)]);
        chain = await chainNow();
        idx = chain.getComponentCount() - 1;
      } catch (e) {
        report.unsup(pl, saved.displayName || saved.matchName, `effect could not be created: ${e.message}`);
        continue;
      }
    }
    used.add(idx);
    const at = idx;
    await applyParams(proj, async () => (await chainNow()).getComponentAtIndex(at), saved, pl, report, saved.displayName || saved.matchName);
  }
}

async function placeOne(proj, seq, pl, items, report, opts) {
  const pid = pl.assetId ? items.byAsset[pl.assetId] : pl.reuseProjectItemId;
  const projectItem = pid ? await items.get(pid) : null;
  if (!projectItem) return report.fail(pl, pl.assetId ? "asset not imported into this project" : "no media for slot");
  const dur = pl.endSec - pl.startSec;
  const vIdx = pl.trackKind === "video" ? pl.trackIndex : 0;
  // A take's camera audio goes where the reference had it (its own audio slot at the same time) when the plan has
  // one, so it is not placed twice; otherwise to the extra muted track.
  const aIdx = pl.trackKind === "audio" ? pl.trackIndex
    : (opts.cameraAudioSlots && opts.cameraAudioSlots.get(`${pl.assetId || pl.reuseProjectItemId}@${pl.startSec.toFixed(3)}`)) ?? opts.cameraAudioTrack;
  const { item, method } = await placeRange(proj, seq, projectItem, {
    inSec: pl.sourceInSec, outSec: pl.sourceInSec + dur, atSec: pl.startSec, vIdx, aIdx, kind: pl.trackKind });
  if (!item) return report.fail(pl, "clip placed but not found on the track");
  if (method === "unverified") report.warnings.push(`${pl.name || pl.slotId}: source range could not be verified after placing; check lip-sync.`);
  const getItem = async () => (await itemCovering(pl.trackKind === "video" ? await seq.getVideoTrack(pl.trackIndex)
    : await seq.getAudioTrack(pl.trackIndex), pl.startSec + dur / 2)) || item;
  if (pl.disabled) { const it = await getItem(); P.transactWith(proj, "StyleCut: disable", () => [it.createSetDisabledAction(true)]); }
  if (pl.speed != null && Math.abs(pl.speed - 1) > 1e-6) report.unsup(pl, "speed", `reference speed ${pl.speed} cannot be set through the API`);
  await rebuildComponents(proj, getItem, pl, pl.trackKind, report);
  if (pl.reframe) await applyReframe(proj, await getItem(), pl, report);
  for (const a of pl.uiAssist || []) {
    report.uiAssist.push({ slotId: pl.slotId, name: pl.name, action: a.action, atSec: pl.startSec, endSec: pl.endSec,
                           trackIndex: pl.trackIndex, subject: a.subject || null, sourceSize: a.sourceSize || null,
                           status: "pending" });
  }
  report.placed += 1;
  return item;
}

// Subject-aware reframing from the backend (aspect-ratio change). Motion is located by display name
// "Motion" or a match name containing "Motion"; Position/Scale by display name, else params 0/1.
// Position units follow whatever the clip currently reports (normalised 0..1 or pixels).
async function applyReframe(proj, item, pl, report) {
  const chain = await item.getComponentChain();
  let motion = null;
  for (let i = 0; i < chain.getComponentCount(); i++) {
    const c = chain.getComponentAtIndex(i);
    const dn = await safe(() => c.getDisplayName(), "");
    const mn = await safe(() => c.getMatchName(), "");
    if (dn === "Motion" || /Motion/i.test(mn)) { motion = c; break; }
  }
  if (!motion) { report.unsup(pl, "reframe", "Motion component not found"); return; }
  const params = [];
  for (let i = 0; i < motion.getParamCount(); i++) params.push(motion.getParam(i));
  const byName = (n, fallback) => params.find((p) => p.displayName === n) || params[fallback];
  const pos = byName("Position", 0), scale = byName("Scale", 1);
  if (!pos || !scale) { report.unsup(pl, "reframe", "Position/Scale parameters not found"); return; }
  if (pos.isTimeVarying() || scale.isTimeVarying()) {
    report.warnings.push(`${pl.name || pl.slotId}: Motion is keyframed; reframe not applied automatically.`);
    return;
  }
  const cur = await safe(() => pos.getStartValue(), null);
  const curV = cur && cur.value !== undefined ? (cur.value.value !== undefined ? cur.value.value : cur.value) : null;
  const normalised = Array.isArray(curV) && Math.max(Math.abs(curV[0]), Math.abs(curV[1])) <= 1.5;
  const [x, y] = normalised ? pl.reframe.positionNorm : pl.reframe.positionPx;
  try {
    P.transactWith(proj, "StyleCut: reframe", () => [
      pos.createSetValueAction(pos.createKeyframe(new ppro.PointF(x, y)), true),
      scale.createSetValueAction(scale.createKeyframe(pl.reframe.scalePercent), true),
    ]);
  } catch (e) {
    report.unsup(pl, "reframe", e.message);
  }
}

// ---------------------------------------------------------------- text layers
// Text layers are NOT rebuilt: the clone of the reference already contains them with every font,
// animation and effect. They are kept, moved to their new time, and get their words replaced.

const baseSlot = (id) => String(id).split("~")[0];

async function keepTextLayers(seq, texts) {
  // base slotId -> location {trackIndex, start, dur} of the layer in the clone. Locations, not track-item
  // wrappers: 27.0 invalidates wrappers after transactions ("The script object is no longer valid").
  const kept = new Map();
  for (const pl of texts) {
    const base = baseSlot(pl.slotId);
    if (kept.has(base)) continue;
    const track = await seq.getVideoTrack(pl.trackIndex);
    for (const it of P.clipItems(track)) {
      const st = (await it.getStartTime()).seconds;
      if (Math.abs(st - pl.refStartSec) < EPS * 4) {
        kept.set(base, { trackIndex: pl.trackIndex, start: st, dur: (await it.getEndTime()).seconds - st });
        break;
      }
    }
  }
  return kept;
}

const locate = async (seq, loc) => itemCovering(await seq.getVideoTrack(loc.trackIndex), loc.start + loc.dur / 2);

// The MOGRT text param to replace: the one whose words are the reference's (templates often have several text
// fields, e.g. title, artist, time); else the first. Unreadable params are skipped.
async function textParam(item, original = null) {
  const chain = await item.getComponentChain();
  let first = null;
  for (let i = 0; i < chain.getComponentCount(); i++) {
    const c = chain.getComponentAtIndex(i);
    for (let k = 0; k < c.getParamCount(); k++) {
      const p = c.getParam(k);
      const v = await safe(() => p.getStartValue(), null);
      if (!v || typeof v.getText !== "function") continue;
      const t = await safe(() => v.getText(), null);
      if (t == null) continue;
      if (original != null && t === original) return { param: p, value: v };
      if (!first) first = { param: p, value: v };
    }
  }
  return first;
}

// Live finding (27.0): writing MogrtText with createSetValueAction(createKeyframe(mogrtText)) — Adobe's own sample
// pattern — returned success but the template kept its old words, and the param then threw "MogrtText is encoded in
// a format that is not supported by this version of the API" on read. So every write is verified by reading back.
async function verifyText(param, expected) {
  const v = await safe(() => param.getStartValue(), null);
  const t = v && typeof v.getText === "function" ? await safe(() => v.getText(), null) : null;
  return t === expected;
}

async function placeTextLayers(proj, seq, texts, kept, plan, report) {
  if (!texts.length) return;
  const far = Math.max(...plan.placements.map((p) => p.endSec), 0) + 3600;
  // 1. park every kept layer far beyond the end so moves never collide (createMoveAction is relative)
  let k = 0;
  for (const loc of kept.values()) {
    const target = far + 100 * k++;
    try {
      await retryStale(async () => {
        const it = await locate(seq, loc);
        if (!it) return;
        P.transactWith(proj, "StyleCut: park text", () => [it.createMoveAction(P.secs(target - loc.start))]);
        loc.start = target;
      }, report, "text layer");
    } catch (e) { report.warnings.push(`A text layer could not be moved aside: ${e.message}`); }
  }
  // 2. repeated sections need copies: make them now, while everything is parked (no collisions)
  const pools = new Map();
  for (const [base, loc] of kept) pools.set(base, [loc]);
  const need = {};
  for (const pl of texts) need[baseSlot(pl.slotId)] = (need[baseSlot(pl.slotId)] || 0) + 1;
  for (const [base, n] of Object.entries(need)) {
    const loc = kept.get(base);
    if (!loc) continue;
    for (let c = 1; c < n; c++) {
      const original = await locate(seq, loc);
      if (!original) break;
      P.transactWith(proj, "StyleCut: duplicate text", () => [ppro.SequenceEditor.getEditor(seq).createCloneTrackItemAction(original, P.secs(20 * c), 0, 0, true, false)]);
      const copy = { trackIndex: loc.trackIndex, start: loc.start + 20 * c, dur: loc.dur };
      if (await locate(seq, copy)) pools.get(base).push(copy);
    }
  }
  // 3. place each text in time order and replace its words; every step looks the layer up again
  const placed = new Set();
  for (const pl of texts.sort((a, b) => a.startSec - b.startSec)) {
    const loc = (pools.get(baseSlot(pl.slotId)) || []).shift();
    let item = loc ? await locate(seq, loc) : null;
    if (!item) { report.fail(pl, "text layer not found in the cloned sequence"); continue; }
    try {
      await retryStale(async () => {
        const it = await locate(seq, loc);
        if (!it) throw new Error("text layer not found in the cloned sequence");
        if (Math.abs(loc.start - pl.startSec) > EPS) P.transactWith(proj, "StyleCut: place text", () => [it.createMoveAction(P.secs(pl.startSec - loc.start))]);
        loc.start = pl.startSec;
      }, report, pl.name || pl.slotId);
      const want = pl.endSec - pl.startSec;
      if (Math.abs(loc.dur - want) > EPS) {
        await retryStale(async () => {
          const it = await locate(seq, loc);
          if (it) P.transactWith(proj, "StyleCut: text duration", () => [it.createSetEndAction(P.secs(pl.endSec))]);
        }, report, pl.name || pl.slotId);
        if (want < loc.dur) report.warnings.push(`Text "${pl.text.text || pl.name || pl.slotId}" is shorter than in the reference; check its out-animation.`);
        loc.dur = want;
      }
      if (pl.text.text !== pl.text.original) {
        item = await locate(seq, loc);
        const tp = item ? await textParam(item, pl.text.original) : null;
        if (!tp) throw new Error("no editable text parameter on this layer");
        tp.value.setText(pl.text.text);
        P.transactWith(proj, "StyleCut: replace text", () => [tp.param.createSetValueAction(tp.param.createKeyframe(tp.value))]);
        if (!(await verifyText(tp.param, pl.text.text))) {
          report.warnings.push(`Text at ${pl.startSec.toFixed(2)}s: Premiere did not take the new words "${pl.text.text}"; ` +
            `the layer still shows the reference words. Type them in by hand (Properties → Templates).`);
          report.unsup(pl, "text", "MOGRT text write not applied by Premiere (verified by reading back)");
        }
      }
      placed.add(loc);
      report.placed += 1;
      report.texts = (report.texts || []).concat({ slotId: pl.slotId, text: pl.text.text, kind: pl.text.kind, atSec: pl.startSec });
    } catch (e) {
      report.fail(pl, e.message, e);
    }
  }
  // 4. layers (or spare copies) with no place in this song are removed (reported in the plan)
  const leftovers = [];
  for (const loc of [...pools.values()].flat()) {
    if (placed.has(loc)) continue;
    const it = await locate(seq, loc);
    if (it) leftovers.push(it);
  }
  if (leftovers.length) P.removeItems(proj, seq, leftovers, "StyleCut: remove unused text");
}

async function addTransitions(proj, seq, plan, report) {
  for (const t of plan.transitions || []) {
    if (t.trackKind !== "video") { report.unsup({ slotId: "transition" }, "audio transition", "no audio transition API"); continue; }
    if (!t.matchName) { report.unsup({ slotId: "transition" }, t.name || "transition", "transition type unknown"); continue; }
    const track = await seq.getVideoTrack(t.trackIndex);
    let target = null, atStart = true;
    for (const it of P.clipItems(track)) {
      const s = (await it.getStartTime()).seconds, e = (await it.getEndTime()).seconds;
      if (Math.abs(s - t.atSec) < 0.05) { target = it; atStart = true; break; }
      if (Math.abs(e - (t.atSec + t.durationSec)) < 0.05 || Math.abs(e - t.atSec) < 0.05) { target = it; atStart = false; }
    }
    if (!target) { report.warnings.push(`No clip at ${t.atSec.toFixed(2)}s for transition ${t.name || t.matchName}.`); continue; }
    try {
      const tr = ppro.TransitionFactory.createVideoTransition(t.matchName);
      const opts = new ppro.AddTransitionOptions().setApplyToStart(atStart).setDuration(P.secs(t.durationSec));
      P.transactWith(proj, "StyleCut: transition", () => [target.createAddVideoTransitionAction(tr, opts)]);
    } catch (e) {
      report.unsup({ slotId: "transition" }, t.name || t.matchName, e.message);
    }
  }
}

async function generate(productionDir, plan, blueprint, { onProgress, signal } = {}) {
  const proj = await P.project();
  const ref = await P.sequenceById(proj, blueprint.referenceSequenceId);
  if (!ref) throw new Error("Reference sequence not found in this project.");
  const report = new Report(plan);
  const seq = await cloneReference(proj, ref, plan.sequenceName);
  if (seq.guid.toString() === ref.guid.toString()) throw new Error("Refusing to edit the reference sequence.");
  const texts = plan.placements.filter((p) => p.text);
  const kept = await keepTextLayers(seq, texts);
  await retryStale(() => emptySequence(proj, seq, [...kept.values()]), report, "clearing the copied sequence", signal);
  await setAspect(proj, seq, plan.aspectRatio, report);

  const state = await loadItemMap(productionDir, proj.guid.toString());
  const all = await P.allProjectItems(proj);
  // Project items are looked up fresh for every placement (27.0 invalidates wrappers during long runs).
  const items = {
    byAsset: state.map,
    async get(pid) {
      const found = (await P.allProjectItems(proj)).find((e) => e.item.getId() === pid);
      return found ? found.item : null;
    },
  };
  void all;
  // Camera (take) audio goes to one extra, muted track so it never mixes with the song.
  const cameraAudioTrack = await seq.getAudioTrackCount();
  const cameraAudioSlots = new Map(plan.placements
    .filter((p) => p.trackKind === "audio" && ["performance", "reused", "shared"].includes(p.role) && (p.assetId || p.reuseProjectItemId))
    .map((p) => [`${p.assetId || p.reuseProjectItemId}@${p.startSec.toFixed(3)}`, p.trackIndex]));
  // Audio slots first: overwriting a take's audio also lays its video on the target video track, which must not
  // replace a video slot (and its rebuilt effects) placed earlier. Video slots then overwrite that video.
  const media = plan.placements.filter((p) => !p.text)
    .sort((a, b) => (a.trackKind === "audio" ? 0 : 1) - (b.trackKind === "audio" ? 0 : 1));
  const total = media.length;
  for (let i = 0; i < total; i++) {
    if (signal && signal.aborted) { report.warnings.push("Generation cancelled; sequence left partially built."); break; }
    const pl = media[i];
    const opts = { cameraAudioTrack, cameraAudioSlots };
    try {
      await retryStale(() => placeOne(proj, seq, pl, items, report, opts), report, pl.name || pl.slotId, signal);
    } catch (e) {
      report.fail(pl, e.message, e);
    }
    if (onProgress) onProgress((i + 1) / (total + 1));
  }
  await placeTextLayers(proj, seq, texts, kept, plan, report);
  if ((await seq.getAudioTrackCount()) > cameraAudioTrack) {
    const t = await seq.getAudioTrack(cameraAudioTrack);
    await safe(() => t.setMute(true));
    report.warnings.push("Camera audio from takes was placed on the last audio track (muted). Delete it if unwanted.");
  }
  await addTransitions(proj, seq, plan, report);
  const seqId = seq.guid.toString();
  try {
    await retryStale(async () => P.setProps(proj, (await P.sequenceById(proj, seqId)) || seq, {
      "stylecut.role": "generated", "stylecut.planId": plan.planId,
      "stylecut.referenceSequenceId": blueprint.referenceSequenceId,
    }), report, "tagging the generated sequence", signal);
  } catch (e) {
    // The edit itself is done; a missing tag must not turn a finished sequence into a failed generation.
    report.warnings.push(`The sequence could not be tagged as StyleCut output (${e.message}); it is complete otherwise.`);
  }
  if (onProgress) onProgress(1);
  return { sequenceId: seqId, sequenceName: plan.sequenceName, ...report.toJSON() };
}

module.exports = { generate, placeRange, keyframeTime, toValue, Report };
