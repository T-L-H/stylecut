// Panel side of the UI assist (docs/PLAN.md phase 16). For each clip that needs an Object Mask:
// open the generated sequence, park the playhead on the clip, select it, ask StyleCut Bridge to click,
// then VERIFY through the API (clip's effect stack changed, sequence reports an Object Mask).
// The reference sequence is never opened for editing.
const P = require("./ppro");
const { ppro } = P;
const storage = require("./storage");
const { readSequence } = require("./snapshot");
const { uuid, safe } = require("./util");

async function clipAt(seq, trackIndex, atSec, kind = "video") {
  const track = kind === "audio" ? await seq.getAudioTrack(trackIndex) : await seq.getVideoTrack(trackIndex);
  if (!track) return null;
  for (const it of P.clipItems(track)) {
    const s = (await it.getStartTime()).seconds, e = (await it.getEndTime()).seconds;
    if (atSec >= s - 0.01 && atSec < e) return it;
  }
  return null;
}

async function motionValues(item) {
  const chain = await item.getComponentChain();
  for (let i = 0; i < chain.getComponentCount(); i++) {
    const c = chain.getComponentAtIndex(i);
    if ((await safe(() => c.getDisplayName(), "")) !== "Motion" && !/Motion/i.test(await safe(() => c.getMatchName(), ""))) continue;
    const params = [];
    for (let k = 0; k < c.getParamCount(); k++) params.push(c.getParam(k));
    const pos = params.find((p) => p.displayName === "Position") || params[0];
    const scale = params.find((p) => p.displayName === "Scale") || params[1];
    const pv = await safe(() => pos.getStartValue(), null);
    const sv = await safe(() => scale.getStartValue(), null);
    const unwrap = (v) => (v && v.value !== undefined ? (v.value.value !== undefined ? v.value.value : v.value) : null);
    return { position: unwrap(pv), scale: unwrap(sv) };
  }
  return { position: null, scale: null };
}

async function waitForResult(outboxPath, timeoutMs, signal) {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    if (signal && signal.aborted) return { status: "failed", detail: "cancelled" };
    if (await storage.exists(outboxPath)) return storage.readJson(outboxPath);
    await new Promise((r) => setTimeout(r, 500));
  }
  return { status: "failed", detail: "StyleCut Bridge did not answer (is UI assist enabled?)" };
}

async function runUIAssist(root, result, plan, referenceSequenceId, { onProgress, signal } = {}) {
  const proj = await P.project();
  // Never the reference or any of its nested sequences (nests: each entry names the copied sequence it lives in).
  const refs = new Set([referenceSequenceId, ...(result.referenceSequenceIds || [])]);
  if (refs.has(result.sequenceId)) throw new Error("Refusing to act on the reference sequence");
  if (!(await P.sequenceById(proj, result.sequenceId))) throw new Error("Generated sequence not found");
  const items = (result.uiAssist || []).filter((u) => u.status !== "verified");
  for (let i = 0; i < items.length; i++) {
    const u = items[i];
    const seqId = u.sequenceId || result.sequenceId;
    if (refs.has(seqId)) { u.status = "refused"; u.detail = "points at a reference sequence"; continue; }
    const seq = await P.sequenceById(proj, seqId);
    if (!seq) { u.status = "failed"; u.detail = "sequence not found"; continue; }
    // Live 27.0: setActiveSequence alone left another sequence in the Timeline panel, so Clip › Speed/Duration had
    // nothing selected. openSequence shows it in the Timeline (a tab) before the Bridge acts.
    if (typeof proj.openSequence === "function") await safe(() => proj.openSequence(seq), null);
    await proj.setActiveSequence(seq);
    await new Promise((r) => setTimeout(r, 600));
    // Never let the Bridge act while another sequence is in front: its Clip menu acts on whatever is selected there.
    const front = await safe(() => proj.getActiveSequence(), null);
    if (!front || front.guid.toString() !== seqId) { u.status = "failed"; u.detail = "could not bring the generated sequence to the Timeline"; continue; }
    const frame = await seq.getFrameSize();
    const kind = u.trackKind || "video";
    const clip = await clipAt(seq, u.trackIndex, u.atSec + 0.01, kind);
    if (!clip) { u.status = "failed"; u.detail = "clip not found"; continue; }
    await seq.setPlayerPosition(P.secs(u.atSec + Math.min(0.5, (u.endSec - u.atSec) / 2)));
    ppro.TrackItemSelection.createEmptySelection((sel) => { sel.addItem(clip, true); seq.setSelection(sel); });
    // live: the first step right after opening a sequence found Clip › Speed/Duration greyed out; let it settle
    await new Promise((r) => setTimeout(r, 500));
    const before = u.action === "object_mask" ? JSON.stringify((await readSequence(seq)).state.videoTracks[u.trackIndex]) : null;
    const hadMask = await safe(() => ppro.ObjectMaskUtils.hasObjectMask(seq), false);
    const m = kind === "video" ? await motionValues(clip) : { position: null, scale: null };
    const normalised = Array.isArray(m.position) && Math.max(Math.abs(m.position[0]), Math.abs(m.position[1])) <= 1.5;
    const positionPx = Array.isArray(m.position)
      ? (normalised ? { x: m.position[0] * frame.width, y: m.position[1] * frame.height } : { x: m.position[0], y: m.position[1] })
      : null;
    const requestId = uuid();
    const req = {
      requestId, action: u.action, sequenceId: seqId, referenceSequenceId, slotId: u.slotId,
      atSec: u.atSec, trackIndex: u.trackIndex,
      subject: u.subject ? { x: u.subject.center[0], y: u.subject.center[1] } : null,
      sourceWidth: u.sourceSize ? u.sourceSize[0] : null, sourceHeight: u.sourceSize ? u.sourceSize[1] : null,
      scalePercent: typeof m.scale === "number" ? m.scale : 100, positionPx,
      frameWidth: frame.width, frameHeight: frame.height,
      speed: u.action === "set_speed" ? u.speed : undefined,
    };
    await storage.writeJson(storage.join(root, ".backend", "uiassist", "inbox", `${requestId}.json`), req);
    let res = await waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${requestId}.json`), 120000, signal);
    if (res.status === "needs_user" && /not available/i.test(res.detail || "")) {
      // live: the first step right after opening a sequence found the clip unselected; select it again and ask once more
      await new Promise((r) => setTimeout(r, 1000));
      const again = await clipAt(seq, u.trackIndex, u.atSec + 0.01, kind);
      if (again) ppro.TrackItemSelection.createEmptySelection((sel) => { sel.addItem(again, true); seq.setSelection(sel); });
      await new Promise((r) => setTimeout(r, 800));
      const retryId = uuid();
      await storage.writeJson(storage.join(root, ".backend", "uiassist", "inbox", `${retryId}.json`), { ...req, requestId: retryId });
      res = await waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${retryId}.json`), 120000, signal);
    }
    const retryFrame = (r) => r.status === "needs_user" && (/no person found/i.test(r.detail || "") || r.maskSeen === false);
    if (u.action === "object_mask" && retryFrame(res)) {
      // live: the frame half a second into a nest clip was almost black (the person lit up later); look at other
      // frames of the clip before giving up, the way an editor scrubs to a frame where the subject is clear.
      const len = u.endSec - u.atSec;
      for (const f of [0.5, 0.25, 0.75, 0.9]) {
        if (signal && signal.aborted) break;
        await seq.setPlayerPosition(P.secs(u.atSec + len * f));
        await new Promise((r) => setTimeout(r, 1200));
        const tryId = uuid();
        await storage.writeJson(storage.join(root, ".backend", "uiassist", "inbox", `${tryId}.json`), { ...req, requestId: tryId });
        res = await waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${tryId}.json`), 120000, signal);
        if (!retryFrame(res)) break;
      }
    }
    u.bridgeStatus = res.status;
    u.detail = res.detail;
    if (u.action === "set_speed" && res.status === "done") {
      // Verified through the API: the clip at this spot now plays at the requested speed and has its planned length.
      await new Promise((r) => setTimeout(r, 800));
      let now = await clipAt(seq, u.trackIndex, u.atSec + 0.01, kind);
      let end = now ? (await now.getEndTime()).seconds : null;
      // The media was shorter than the slowed clip needs (live: a 0.181 s swoosh at 60 % for 0.434 s): like the
      // reference, the clip runs past the end of its media, so stretch it to its planned end now.
      const frame = 1 / 120;
      if (now && u.stretchToEnd && end != null && end < u.endSec - frame) {
        const it = now;
        await safe(async () => P.transactWith(proj, "StyleCut: clip length after speed", () => [it.createSetEndAction(P.secs(u.endSec))]), null);
        now = await clipAt(seq, u.trackIndex, u.atSec + 0.01, kind);
        end = now ? (await now.getEndTime()).seconds : null;
      }
      const sp = now ? await safe(() => now.getSpeed(), null) : null;
      const lengthOk = end != null && Math.abs(end - u.endSec) < 1 / 30;
      u.status = sp != null && Math.abs(sp - u.speed) < 0.01 && lengthOk ? "verified" : "unverified";
      u.detail = `speed ${sp != null ? sp.toFixed(3) : "?"}, ends at ${end != null ? end.toFixed(3) : "?"} s (planned ${u.endSec.toFixed(3)} s)`;
    } else if (u.action === "object_mask" && res.maskSeen != null) {
      // The Bridge saw a new "Object Mask (NN)" appear in Effect Controls for the clip the panel selected. The API only
      // tells whether a sequence has any mask (and a copied nest already reports the reference's), so this is the check.
      // A mask made on a foreground object that is not a detected person may sit on the wrong thing (live: a couch).
      u.status = res.maskSeen && !/no person detected/i.test(res.detail || "") ? "verified" : "unverified";
    } else if (u.action === "object_mask" && !res.clickedAt && res.status !== "done") {
      u.status = "unverified";  // the Bridge clicked nothing (no person found, Premiere not in front, …)
    } else if (res.status === "done" || res.status === "needs_user") {
      await new Promise((r) => setTimeout(r, 1500));
      const after = JSON.stringify((await readSequence(seq)).state.videoTracks[u.trackIndex]);
      const hasMask = await safe(() => ppro.ObjectMaskUtils.hasObjectMask(seq), false);
      // Verified only if Premiere itself shows a change on this clip's track (and a mask exists).
      u.status = hasMask && (after !== before || !hadMask) ? "verified" : "unverified";
    } else {
      u.status = res.status;  // refused / failed
    }
    if (onProgress) onProgress((i + 1) / items.length);
    if (signal && signal.aborted) break;
  }
  return result.uiAssist;
}

module.exports = { runUIAssist };
