// Panel side of the UI assist (docs/PLAN.md phase 16). For each clip that needs an Object Mask:
// open the generated sequence, park the playhead on the clip, select it, ask StyleCut Bridge to click,
// then VERIFY through the API (clip's effect stack changed, sequence reports an Object Mask).
// The reference sequence is never opened for editing.
const P = require("./ppro");
const { ppro } = P;
const storage = require("./storage");
const { readSequence } = require("./snapshot");
const { uuid, safe } = require("./util");
const review = require("./review");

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

// The Bridge's latest answer: its picture of Premiere after the step and the app in front go to the watcher.
let lastBridge = null;

// Claude's hands (backend stepagent.py): while the agent says it is ready, every step goes to it instead of straight to
// the Bridge; Claude runs the Bridge's routine as a tool, checks the screen and clicks to fix. It takes longer per step.
const agentIds = new Set();
async function agentReady(root) {
  const a = await safe(() => storage.readJson(storage.join(root, ".backend", "uiassist", "agent.json")), null);
  return !!(a && a.ready && Date.now() - Date.parse(a.updatedAt) < 30000);
}
async function sendToBridge(root, req) {
  const toAgent = !req.lookOnly && (await agentReady(root));
  if (toAgent) agentIds.add(req.requestId);
  await storage.writeJson(storage.join(root, ".backend", "uiassist", toAgent ? "agent-inbox" : "inbox", `${req.requestId}.json`), req);
}

// The supervisor (backend, docs/SUPERVISOR.md) watches every run from outside Premiere. The panel tells it where the
// run is (.backend/uiassist/run.json) and obeys its .backend/uiassist/control.json: {"skip": <requestId>, "reason"}
// stops waiting for that request (e.g. the Bridge lost it), so one lost step no longer holds the run for its timeout.
let runState = null;
async function journal(root, patch) {
  if (!root) return;
  runState = { ...(runState || {}), ...patch, updatedAt: new Date().toISOString() };
  await safe(() => storage.writeJson(storage.join(root, ".backend", "uiassist", "run.json"), runState), null);
}

async function supervisorSkip(outboxPath) {
  const id = String(outboxPath).split("/").pop().replace(/\.json$/, "");
  const root = String(outboxPath).split("/.backend/")[0];
  const c = await safe(() => storage.readJson(storage.join(root, ".backend", "uiassist", "control.json")), null);
  return c && c.skip === id ? (c.reason || "the supervisor stopped waiting for this step") : null;
}

// Stop: the panel's Stop button, a "Stop the run" answer on the phone and the supervisor all write
// {stop: true, stopReason, stopBy, stopAt} into uiassist/control.json; the run polls it and ends after the current
// click (run 14: a run whose masks had failed could only be ended by answering every Bridge request by hand).
async function requestStop(root, reason, by) {
  const p = storage.join(root, ".backend", "uiassist", "control.json");
  const c = (await safe(() => storage.readJson(p), null)) || {};
  await storage.writeJson(p, { ...c, stop: true, stopReason: reason, stopBy: by, stopAt: new Date().toISOString() });
}

// A signal (like AbortSignal: .aborted) that turns on when a stop asked after `since` shows up in control.json, or
// when `outer` is aborted. dispose() ends the polling.
function stopWatcher(root, since, outer, everyMs = 1000) {
  const sig = { aborted: false, reason: null };
  const check = async () => {
    if (sig.aborted) return;
    if (outer && outer.aborted) { sig.aborted = true; sig.reason = outer.reason || "cancelled"; return; }
    const c = await safe(() => storage.readJson(storage.join(root, ".backend", "uiassist", "control.json")), null);
    if (c && c.stop && (!c.stopAt || c.stopAt >= since)) { sig.aborted = true; sig.reason = `${c.stopBy || "someone"}: ${c.stopReason || "stop asked"}`; }
  };
  const timer = setInterval(check, everyMs);
  sig.check = check;
  sig.dispose = () => clearInterval(timer);
  return sig;
}

async function waitForResult(outboxPath, timeoutMs, signal) {
  const id = String(outboxPath).split("/").pop().replace(/\.json$/, "");
  const viaAgent = agentIds.has(id);
  if (viaAgent) timeoutMs = Math.max(3 * timeoutMs, 600000);   // Claude looks, runs the routine, checks and fixes
  const end = Date.now() + timeoutMs;
  const root = String(outboxPath).includes("/.backend/") ? String(outboxPath).split("/.backend/")[0] : null;
  if (root && runState) await journal(root, { waitingFor: id, waitingSince: new Date().toISOString(), waitMs: timeoutMs });
  let n = 0;
  while (Date.now() < end) {
    if (signal && signal.aborted) {
      // Run 19 (ROCVK): on a stop the panel stopped waiting and put the hidden tracks back while the Bridge was still
      // typing a word; its clicks and its closing "v" (Selection tool) landed in another word, and the Type tool was
      // left on for the next run. A request the Bridge has not taken is withdrawn; one it is doing is waited for.
      const inbox = root && storage.join(root, ".backend", "uiassist", viaAgent ? "agent-inbox" : "inbox", `${id}.json`);
      if (inbox && (await storage.exists(inbox))) {
        await safe(() => storage.remove(inbox), null);
        if (!(await storage.exists(outboxPath))) return { status: "failed", detail: "cancelled" };
      }
      const until = Math.max(end, Date.now() + 30000);
      while (Date.now() < until) {
        if (await storage.exists(outboxPath)) { lastBridge = await storage.readJson(outboxPath); return { ...lastBridge, stoppedAfter: true }; }
        await new Promise((r) => setTimeout(r, 500));
      }
      return { status: "failed", detail: "cancelled" };
    }
    if (await storage.exists(outboxPath)) { lastBridge = await storage.readJson(outboxPath); return lastBridge; }
    if (root && ++n % 4 === 0) {
      const why = await supervisorSkip(outboxPath);
      if (why) return { status: "failed", detail: `supervisor: ${why}`, supervisor: true };
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  return { status: "failed", detail: "StyleCut Bridge did not answer (is UI assist enabled?)" };
}

// ---- set_text: new words for a Type-tool word graphic (the API cannot read or write its Source Text) ----
// Live 27.0 (short2_1 copy): with the other tracks visible, clicks in the Program Monitor hit the full-frame
// adjustment layers above the words; so every other video track is hidden while the Bridge types, and the word is
// then also the only thing drawn (on black), which lets the Bridge measure its box. Clip selection handles would add
// to that box, so the clip is deselected before each measurement.
async function textScaleParams(item) {
  const chain = await item.getComponentChain();
  for (let i = 0; i < chain.getComponentCount(); i++) {
    const c = chain.getComponentAtIndex(i);
    if ((await safe(() => c.getMatchName(), "")) !== "AE.ADBE Text") continue;
    const ps = [];
    for (let k = 0; k < c.getParamCount(); k++) ps.push(c.getParam(k));
    const scale = ps.find((p) => p.displayName === "Scale");
    const hscale = ps.find((p) => p.displayName === "Horizontal Scale");
    const position = ps.find((p) => p.displayName === "Position");
    return scale ? { scale, hscale, position } : null;
  }
  return null;
}

// A point param's value as [x, y] (PointF, {value: PointF} or an array), or null.
async function paramPoint(param) {
  let v = await safe(() => param.getStartValue(), null);
  for (let k = 0; k < 3 && v && !Array.isArray(v) && !("x" in v) && v.value !== undefined; k++) v = v.value;
  if (Array.isArray(v) && v.length >= 2 && v.every((n) => typeof n === "number")) return [v[0], v[1]];
  if (v && typeof v.x === "number" && typeof v.y === "number") return [v.x, v.y];
  return null;
}

// How far to move a word so its centre lands on the editor's word centre, as a change of its Text › Position.
// gain: screen points per position unit on each axis, measured by a small probe move (the word sits inside a
// graphic and a clip that are both scaled, so the ratio is not known in advance). Pure, for tests.
function centreMove(ref, now, gain) {
  const cx = (b) => b.x + b.width / 2, cy = (b) => b.y + b.height / 2;
  const dx = cx(ref) - cx(now), dy = cy(ref) - cy(now);
  return { dx, dy, ux: gain && Math.abs(gain.x) > 1e-9 ? dx / gain.x : 0, uy: gain && Math.abs(gain.y) > 1e-9 ? dy / gain.y : 0 };
}

async function paramNumber(param) {
  const v = await safe(() => param.getStartValue(), null);
  const n = v && v.value !== undefined ? (v.value.value !== undefined ? v.value.value : v.value) : v;
  return typeof n === "number" ? n : null;
}

// The word's own track is switched on while the Bridge reads and types (in case its output was off), and every track
// is put back as it was afterwards.
async function soloTrack(seq, keep) {
  const was = [];
  const n = await seq.getVideoTrackCount();
  for (let i = 0; i < n; i++) {
    const t = await seq.getVideoTrack(i);
    was.push(await safe(() => t.isMuted(), false));
    if (i !== keep && !was[i]) await safe(() => t.setMute(true), null);
    if (i === keep && was[i]) await safe(() => t.setMute(false), null);
  }
  return async () => {
    for (let i = 0; i < n; i++) {
      const t = await seq.getVideoTrack(i);
      if (i !== keep && !was[i]) await safe(() => t.setMute(false), null);
      if (i === keep && was[i]) await safe(() => t.setMute(true), null);
    }
  };
}

// Every video layer of the sequence as "track|start|end" (to see what a Bridge step added).
async function videoLayerKeys(seq) {
  const keys = new Set();
  const n = await safe(() => seq.getVideoTrackCount(), 0);
  for (let t = 0; t < n; t++) {
    for (const it of P.clipItems(await seq.getVideoTrack(t))) {
      keys.add(`${t}|${(await it.getStartTime()).seconds.toFixed(4)}|${(await it.getEndTime()).seconds.toFixed(4)}`);
    }
  }
  return keys;
}

async function newVideoLayers(seq, before) {
  const out = [];
  const n = await safe(() => seq.getVideoTrackCount(), 0);
  for (let t = 0; t < n; t++) {
    for (const it of P.clipItems(await seq.getVideoTrack(t))) {
      const k = `${t}|${(await it.getStartTime()).seconds.toFixed(4)}|${(await it.getEndTime()).seconds.toFixed(4)}`;
      if (!before.has(k)) out.push(it);
    }
  }
  return out;
}

const deselect = (seq) => ppro.TrackItemSelection.createEmptySelection((sel) => seq.setSelection(sel));

// A box that can be a word drawn in the Program Monitor's picture (not a strip at its edge, not the whole picture).
function wordBoxOk(b, m) {
  if (!b || !(b.width > 0) || !(b.height > 0)) return false;
  if (!m) return true;
  if (b.height < 0.02 * m.height || b.height > 0.6 * m.height) return false;
  return b.y > m.y + 4 && b.y + b.height < m.y + m.height - 4;
}

// Two measurements of one word, two frames apart, agree: the word is not moving there.
function sameBox(a, b, tol = 1.5) {
  return !!a && !!b && ["x", "y", "width", "height"].every((k) => Math.abs(a[k] - b[k]) <= tol);
}

// Live short2 (STARVING): the word was measured in the middle of its time, while its transition still blurred it
// into streaks, so nothing could be sized or clicked. Look for a frame where the word stands still (the same box two
// frames later) and can be a word, the way an editor scrubs to where the word has landed. Returns {t, box, capture}.
async function settledFrame(seq, u, ask) {
  // Live short2 (STARVING, JUSTICE at 59.94 fps): a VR Spherical Blur transition covered the word for all but its
  // last 3 frames, so a frame just before its end is tried right after the middle; frames compared 2 frames apart.
  const len = u.endSec - u.atSec, step = 2 / 60;
  const times = [0.5, -1, 0.7, 0.35, 0.85, 0.2].map((f) => (f < 0 ? u.endSec - 2.6 / 60 : u.atSec + len * f));
  let tried = 0, blank = 0;
  for (const t of times) {
    if (t < u.atSec || t + step >= u.endSec) continue;
    deselect(seq);
    await seq.setPlayerPosition(P.secs(t));
    await new Promise((r) => setTimeout(r, 1000));
    const a = await ask("");
    const away = (r) => r.frontApp && !/Premiere/i.test(r.frontApp);   // another app covered the monitor
    if (!away(a)) { tried += 1; if (a.status === "needs_user" && /no word visible/.test(a.detail || "")) blank += 1; }
    if (a.status !== "done" || away(a) || !wordBoxOk(a.boxBefore, a.monitor || u.monitor)) continue;
    await seq.setPlayerPosition(P.secs(t + step));
    await new Promise((r) => setTimeout(r, 1000));
    const b = await ask("");
    if (b.status === "done" && !away(b) && sameBox(a.boxBefore, b.boxBefore)) {
      await seq.setPlayerPosition(P.secs(t));
      await new Promise((r) => setTimeout(r, 800));
      if (a.monitor) u.monitor = a.monitor;
      return { t, box: a.boxBefore, capture: a.afterImage };
    }
  }
  // Live short2 (JUSTICE): its 17-frame transition covered all 17 frames of the word, so it never stood still; on its
  // last frame the blur is almost gone. Measured once there, if what is seen can be a word.
  const last = u.endSec - 1.2 / 60;
  if (last > u.atSec) {
    deselect(seq);
    await seq.setPlayerPosition(P.secs(last));
    await new Promise((r) => setTimeout(r, 1000));
    const a = await ask("");
    const away = a.frontApp && !/Premiere/i.test(a.frontApp);
    if (!away) { tried += 1; if (a.status === "needs_user" && /no word visible/.test(a.detail || "")) blank += 1; }
    if (a.status === "done" && !away && wordBoxOk(a.boxBefore, a.monitor || u.monitor)) {
      if (a.monitor) u.monitor = a.monitor;
      return { t: last, box: a.boxBefore, capture: a.afterImage, lastFrame: true };
    }
  }
  // Live short2 (V5/V7 "Mister Horse Adjustment"): a layer that draws nothing at any point of its time when shown alone
  // has no word of its own; its effects (a shake, mirrors) act on the words under it.
  if (tried >= 3 && blank === tried) return { blank: true };
  return null;
}
const boxW = (b) => (b ? b.width : 0), boxH = (b) => (b ? b.height : 0);

// Live (short2, seen by the watcher): words blended into the footage (Opacity › Blend Mode 18, Hard Mix) are invisible
// on black, so a word shown alone could not be read or clicked. While the Bridge works on it the word is drawn Normal;
// the editor's blend mode is put back afterwards (and checked).
async function normalBlend(proj, item) {
  const chain = item ? await item.getComponentChain() : null;
  if (!chain) return async () => {};
  for (let i = 0; i < chain.getComponentCount(); i++) {
    const c = chain.getComponentAtIndex(i);
    if ((await safe(() => c.getMatchName(), "")) !== "AE.ADBE Opacity") continue;
    let blend = null;
    for (let k = 0; k < c.getParamCount(); k++) {
      const p = c.getParam(k);
      if (p.displayName === "Blend Mode") { blend = p; break; }
    }
    if (!blend) return async () => {};
    const was = await paramNumber(blend);
    if (was == null || was === 0 || (await safe(() => blend.isTimeVarying(), false))) return async () => {};
    const set = async (v) => safe(() => P.transactWith(proj, "StyleCut: blend mode while typing", () =>
      [blend.createSetValueAction(blend.createKeyframe(v), true)]), null);
    await set(0);
    return async () => { await set(was); };
  }
  return async () => {};
}

// Whether a word measured as `a` before a scale by `f` and `b` after it changed size on screen as asked: each side
// moved at least half of the way it should (run 18: a cropped word grew in height but not in width).
function responded(a, b, f) {
  if (!a || !b || boxW(a) <= 0 || boxH(a) <= 0) return false;
  const half = (r) => (f > 1 ? r - 1 >= 0.5 * (f - 1) : 1 - r >= 0.5 * (1 - f) || f >= 1);
  if (f > 1) return half(boxW(b) / boxW(a)) && half(boxH(b) / boxH(a));
  // shrinking a word cut off at a side: its width may barely change while the cut-off part comes in; the height must
  return half(boxH(b) / boxH(a));
}

// Puts a word's size and place back as the editor left them.
async function restoreFit(proj, tp, start) {
  if (!tp || !start) return;
  await P.transactWith(proj, "StyleCut: restore word", () => [
    ...(start.scale != null ? [tp.scale.createSetValueAction(tp.scale.createKeyframe(start.scale), true)] : []),
    ...(start.hscale != null && tp.hscale ? [tp.hscale.createSetValueAction(tp.hscale.createKeyframe(start.hscale), true)] : []),
    ...(start.position && tp.position ? [tp.position.createSetValueAction(tp.position.createKeyframe(new ppro.PointF(start.position[0], start.position[1])), true)] : []),
  ]);
}

// How much to scale the new word (box b) to match the editor's word (ref), both measured in the Program Monitor (m).
// Live short2: the creator sized every word to the frame's width (U 111 pt tall, DONT 64, SUICIDE 34 in a 315 pt
// frame), so where the editor's word fills the width the new one fills it too (YEAH for SUICIDE was left 57 % wide
// at SUICIDE's letter height), no taller than the tallest the editor used (a lone letter: about a third of the frame).
// Otherwise the new word keeps the editor's letter height, no wider than the frame allows.
// Run 6: filled to 98.5 % the words touched the edges ("cut off", said the watcher); the editor's words keep a margin.
function fillTarget(ref, m) {
  if (!ref || !m || boxW(ref) < 0.9 * m.width) return null;
  return { width: Math.min(boxW(ref), 0.92 * m.width), maxHeight: Math.max(boxH(ref), 0.36 * m.height) };
}
// A box that touches the left or right edge of the picture is cut off there: its real width is unknown.
const touchesSide = (b, m) => !!m && (b.x <= m.x + 1.5 || b.x + b.width >= m.x + m.width - 1.5);
// `aspect`: the new word's width / height, measured while it was wholly inside the picture. Run 6: the word grows
// from its corner anchor, so it ran off one side while scaling and the width-based step bounced between too big and
// shrinking; with the aspect known the target is set by the letter height, which the sides never cut off.
function wordFactor(ref, b, m, aspect = null) {
  if (!ref || !b || boxH(b) <= 0 || boxW(b) <= 0) return null;
  const fill = fillTarget(ref, m);
  const f = wordFactorRaw(ref, b, m, aspect, fill);
  // Run 17 (AND): a stale aspect kept a word that ran off the side at that size. A word cut off at a side is never
  // left as it is or grown: shrink by the aspect's target when that shrinks it (run 6), else a step.
  if (m && touchesSide(b, m) && !(f < 0.98)) return 0.85;
  return f;
}
function wordFactorRaw(ref, b, m, aspect, fill) {
  if (fill) {
    if (aspect > 0) return Math.min(fill.width / aspect, fill.maxHeight) / boxH(b);
    // not yet seen whole: shrink by a step and re-measure
    if (touchesSide(b, m) || boxW(b) >= 0.995 * m.width) return 0.85;
    let f = fill.width / boxW(b);
    if (boxH(b) * f > fill.maxHeight) f = fill.maxHeight / boxH(b);
    return f;
  }
  const maxW = m ? Math.max(boxW(ref), 0.9 * m.width) : null;
  // Run 17 (YEAH for a tall "I"): the letter height made the word wider than the frame and the rounds bounced
  // between too wide and shrinking. With the aspect known the target height is set directly.
  if (aspect > 0 && maxW) return Math.min(boxH(ref), maxW / aspect) / boxH(b);
  let f = boxH(ref) / boxH(b);
  const clipped = m && boxW(b) >= 0.97 * m.width;
  if (maxW && (clipped || boxW(b) * f > maxW)) f = Math.min(f, clipped ? 0.75 : maxW / boxW(b));
  return f;
}

async function setTextStep(root, proj, seq, u, base, signal, chooseWords = null) {
  const ask = async (text) => {
    const requestId = uuid();
    await sendToBridge(root, { ...base, requestId, text });
    return waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${requestId}.json`), 120000, signal);
  };
  if (u.template) {
    // A template's words (Premiere refused the API write): Claude types them in the template's text field and checks
    // the Program Monitor. The API cannot read them back, so Claude's check is the proof.
    const r = await ask(u.text);
    u.bridgeStatus = r.status; u.detail = r.detail;
    u.status = r.status === "done" && r.agent && r.agent.used ? "verified" : r.status === "done" ? "unverified" : r.status;
    return;
  }
  const restore = await soloTrack(seq, u.trackIndex);
  const restoreBlend = await normalBlend(proj, await clipAt(seq, u.trackIndex, u.atSec + 0.01));
  try {
    deselect(seq);
    // live (short2): after 0.8 s the footage was sometimes still drawn behind the word (Premiere had not redrawn)
    await new Promise((r) => setTimeout(r, 1500));
    if (!u.refBox) {
      const still = await settledFrame(seq, u, ask);
      if (still && still.blank) {
        // Live 2026-12-12 (Effects_Test): all 24 such layers were Mister Horse transition/adjustment layers; marked
        // "unverified" they looked like failures and "Let Claude fix it" redid every one for nothing.
        u.status = "verified";
        u.noOwnWord = true;
        u.notWords = true;
        u.detail = "a transition layer, not words (nothing shows on it alone at 5 points of its time): kept and retimed, " +
          "nothing to type";
        return;
      }
      if (still) {
        u.frameSec = still.t; u.refBox = still.box; u.refCapture = u.refCapture || still.capture;
        if (still.lastFrame) u.note = "its transition covers the whole word, so it was measured on its last frame";
      }
      else u.note = "no frame where the editor's word stands still was found; measured in the middle of its time";
    }
    if (u.readFirst && !u.text) {
      // The master's words, read on screen (this layer still shows them), then this song's words for that spot.
      const seen = await ask("");
      // Live 2026-12-12 (Effects Test): 24 "Graphic" layers on V5-V7 were Mister Horse transition layers (Transform,
      // Mirror, Lens Distortion and a hidden text layer) that animate the words below them; alone they show nothing.
      // They carry no words: kept and retimed with the edit, nothing to type.
      if (seen.status !== "done" && /no word visible alone/i.test(seen.detail || "")) {
        u.status = "verified";
        u.notWords = true;
        u.detail = "a transition layer, not words (nothing shows on it alone): kept and retimed, nothing to type";
        return;
      }
      if (seen.status !== "done" || !seen.textRead) {
        u.status = "unverified";
        u.detail = seen.status !== "done" ? seen.detail : "could not read the word on screen (stylised font?): type it by hand";
        return;
      }
      u.refBox = seen.boxBefore;
      u.refCapture = u.refCapture || seen.afterImage;
      const pick = chooseWords ? await chooseWords(u, seen.textRead) : null;
      u.original = seen.textRead;
      if (!pick) { u.status = "unverified"; u.detail = `read "${seen.textRead}"; no words chosen for this song`; return; }
      if (!pick.changed) {
        u.status = "verified";
        u.detail = pick.text ? `"${seen.textRead}" kept (${pick.note})` : `"${seen.textRead}": ${pick.note}; check it`;
        if (!pick.text) u.status = "unverified";
        return;
      }
      u.text = pick.text;
      u.readFirst = false;
      u.chosen = { kind: pick.kind, confidence: pick.confidence, note: pick.note };
    }
    if (!u.refCapture && !u.refBox) {
      // a picture of the editor's word alone, before typing: the watcher compares the new word's size with it
      const pre = await ask("");
      if (pre.status === "done") { u.refCapture = pre.afterImage; u.refBox = u.refBox || pre.boxBefore; }
    }
    // Run 17 (EATING): another app came to the front for a moment and the word was skipped ("Premiere lost focus;
    // nothing was typed"). Nothing was changed, so ask again, up to twice, after a pause.
    let typed = await ask(u.text);
    for (let k = 0; k < 2 && typed.status !== "done" && /lost focus/i.test(typed.detail || ""); k++) {
      if (signal && signal.aborted) break;
      await new Promise((r) => setTimeout(r, 4000));
      typed = await ask(u.text);
    }
    if (typed.status !== "done" || !typed.boxBefore) { u.status = "unverified"; u.detail = typed.detail; u.bridgeStatus = typed.status; return; }
    // The reference word's box: kept from a first attempt, so a retry never measures an already-changed word.
    u.refBox = u.refBox || typed.boxBefore;
    u.bridgeStatus = typed.status;
    // Live: a box measured right after typing was between the old and the new word (Premiere had not finished
    // drawing the new frame), so the fit came out 9 % wide. A box counts only when two measurements agree.
    const measure = async () => {
      deselect(seq);
      let last = null;
      for (let k = 0; k < 5; k++) {
        await new Promise((r) => setTimeout(r, 1000));
        const m = await ask("");
        const b = m.status === "done" ? m.boxBefore : null;
        if (m.monitor) u.monitor = m.monitor;
        if (b && last && Math.abs(b.width - last.width) <= 1 && Math.abs(b.height - last.height) <= 1) return b;
        last = b;
      }
      return last;
    };
    let box = await measure();
    const clip = await clipAt(seq, u.trackIndex, u.atSec + 0.01);
    const tp = clip ? await textScaleParams(clip) : null;
    // The word's size and place as the editor left them, kept from the first attempt. A retry (the watcher saw the
    // word wrong) starts from them again, never from a word an earlier attempt blew up or moved (run 18).
    if (tp && !u.fitStart) {
      u.fitStart = { scale: await paramNumber(tp.scale), hscale: tp.hscale ? await paramNumber(tp.hscale) : null,
                     position: tp.position ? await paramPoint(tp.position) : null };
    } else if (tp && u.fitStart && u.retried) {
      await restoreFit(proj, tp, u.fitStart);
      box = await measure();
    }
    // The new word keeps the master word's letter height (its font size). Live (short2): fitting it into the old
    // word's box ("I" -> "MAMA,") shrank it to 14 %; a longer word is simply wider, as when the editor typed it.
    // ...but never wider than the frame allows: the editor's words stay inside the picture (live short2: HOMELESS at
    // the letter height of ROCK ran off both sides). The cap is the wider of the master word and 90 % of the frame.
    const maxW = u.monitor ? Math.max(boxW(u.refBox), 0.9 * u.monitor.width) : null;
    let aspect = null;
    const factor = (b) => {
      // the latest whole measurement wins (run 17: a first, too-narrow aspect was kept and AND ran off the side)
      if (b && u.monitor && !touchesSide(b, u.monitor) && boxH(b) > 0) aspect = boxW(b) / boxH(b);
      return wordFactor(u.refBox, b, u.monitor, aspect);
    };
    // Live short2 (after the panel moved): the "reference word" was a 46x9 strip at the monitor's bottom edge and the
    // "new word" the whole monitor; fitting by that ratio set every word's scale to 0. A box that cannot be a word is
    // not used, and no round may change the size by more than 3x either way.
    const plausible = (b) => {
      if (!b || boxH(b) <= 0 || boxW(b) <= 0) return false;
      const m = u.monitor;
      if (!m) return true;
      if (boxH(b) < 0.02 * m.height || boxH(b) > 0.6 * m.height) return false;
      return b.y > m.y + 4 && b.y + boxH(b) < m.y + m.height - 4;
    };
    const bad = !plausible(u.refBox) ? "the editor's word" : !plausible(box) ? "the new word" : null;
    const fit = bad ? null : factor(box);
    if (bad) u.detail = `${typed.detail}; ${bad} could not be measured on screen, so its size was left as in the editor's layer`;
    let scaled = null;
    if (u.keepEditorSize && tp && u.fitStart) {
      await restoreFit(proj, tp, u.fitStart);
      box = await measure();
      u.sizeNote = u.sizeByEditor ? "put back at the editor's own size, as asked on the phone"
                                  : "the watcher saw the fitted word wrong twice, so it is left at the editor's own size: check it";
    } else if (fit && tp && Math.abs(fit - 1) > 0.02) {
      const animated = await safe(() => tp.scale.isTimeVarying(), false);
      let now = await paramNumber(tp.scale);
      let hnow = tp.hscale ? await paramNumber(tp.hscale) : null;
      if (animated || now == null) {
        u.detail = `${typed.detail}; the word's scale is animated, so fit it by hand (×${fit.toFixed(2)})`;
      } else {
        // Up to 7 rounds: scale by the measured factor, measure again (the text scales about its own anchor).
        // Run 18 (RATHER): the clip crops the word, so growing it never made what shows wider; every round asked for
        // more and the word ended many times too big, showing only "TH". A round counts only if the word on screen
        // grew (or shrank) by at least half of what was asked, in both directions; otherwise the last size that
        // responded is put back and the rounds stop. The size never goes past 4x or under 1/4 of the editor's.
        const start = now;
        for (let round = 0; round < 7; round++) {
          const f = plausible(box) ? factor(box) : null;
          if (!f || Math.abs(f - 1) <= 0.02 || f < 1 / 3 || f > 3) break;
          if (start && (now * f > 4 * start || now * f < start / 4)) { u.sizeNote = "the size it asked for was over 4x the editor's, so it stopped"; break; }
          const prev = { s: now, h: hnow, box };
          scaled = now * f;
          const h = hnow != null ? hnow * f : null;
          const setScale = (sv, hv) => P.transactWith(proj, "StyleCut: fit word", () => [
            tp.scale.createSetValueAction(tp.scale.createKeyframe(sv), true),
            ...(hv != null ? [tp.hscale.createSetValueAction(tp.hscale.createKeyframe(hv), true)] : []),
          ]);
          await setScale(scaled, h);
          now = scaled; hnow = h;
          box = await measure();
          if (!responded(prev.box, box, f)) {
            await setScale(prev.s, prev.h);
            now = prev.s; hnow = prev.h; scaled = prev.s === start ? null : prev.s;
            box = await measure();
            u.sizeNote = "the word stopped changing size on screen (cropped or masked), so it was left at the last size that showed";
            break;
          }
        }
      }
    }
    // Run 21: HOMELESS and SLEEPING ended cut off at both sides ("OMELES"): measured through the frame's edges the
    // word looked as wide as the frame, so the fit thought it was done, and the editor's own size (the watcher's
    // fallback) is far too big for a word twice as long. The creator's words are always whole inside the picture:
    // while the word touches a side it is made smaller in steps, measured on screen each time, then centred below.
    if (tp && box && u.monitor && plausible(box) && touchesSide(box, u.monitor) && !(await safe(() => tp.scale.isTimeVarying(), false))) {
      let s = await paramNumber(tp.scale), h = tp.hscale ? await paramNumber(tp.hscale) : null;
      const before = s;
      for (let r = 0; r < 8 && s && box && plausible(box) && touchesSide(box, u.monitor); r++) {
        s *= 0.85; if (h != null) h *= 0.85;
        await P.transactWith(proj, "StyleCut: fit word inside the frame", () => [
          tp.scale.createSetValueAction(tp.scale.createKeyframe(s), true),
          ...(h != null ? [tp.hscale.createSetValueAction(tp.hscale.createKeyframe(h), true)] : []),
        ]);
        box = await measure();
      }
      if (s !== before) {
        scaled = s;
        u.sizeNote = `${u.sizeNote ? `${u.sizeNote}; ` : ""}it ran off the side of the frame, so it was made smaller until the whole word shows`;
      }
    }
    // Live short2 (the editor, 2026-12-10): shrinking a word to fit pulled it off centre. The creator's Type-tool words
    // have their anchor at the text's origin (Anchor Point 0,0), so Scale shrinks them towards that corner. The word
    // is moved so its centre is where the centre of the editor's word was.
    let moved = null;
    if (tp && tp.position && box && plausible(box) && plausible(u.refBox)) {
      const animatedPos = await safe(() => tp.position.isTimeVarying(), false);
      let p = await paramPoint(tp.position);
      const setPos = (q) => P.transactWith(proj, "StyleCut: centre word", () => [
        tp.position.createSetValueAction(tp.position.createKeyframe(new ppro.PointF(q[0], q[1])), true)]);
      const off = () => { const m = centreMove(u.refBox, box, null); return Math.max(Math.abs(m.dx), Math.abs(m.dy)); };
      if (animatedPos || !p) {
        if (off() > 3) u.detail = `${u.detail || typed.detail}; the word is ${off().toFixed(0)} pt off the editor's centre and its position is animated: centre it by hand`;
      } else if (off() > 1.5) {
        const start = p.slice();
        // probe: a small move, to learn how far one unit of Position moves the word on screen
        const unit = Math.max(Math.abs(p[0]), Math.abs(p[1])) <= 1.5 ? 0.01 : 10;
        const probe = [p[0] + unit, p[1] + unit];
        await setPos(probe);
        const after = await measure();
        const cx = (b) => b.x + b.width / 2, cy = (b) => b.y + b.height / 2;
        const gain = after && plausible(after) ? { x: (cx(after) - cx(box)) / unit, y: (cy(after) - cy(box)) / unit } : null;
        if (!gain || Math.abs(gain.x) < 0.05 || Math.abs(gain.y) < 0.05) {
          await setPos(start);
          box = await measure();
          u.detail = `${u.detail || typed.detail}; could not tell how the word moves, so it was not centred`;
        } else {
          p = probe; box = after;
          for (let round = 0; round < 3; round++) {
            const m = centreMove(u.refBox, box, gain);
            if (Math.max(Math.abs(m.dx), Math.abs(m.dy)) <= 1.5) break;
            const next = [p[0] + m.ux, p[1] + m.uy];
            await setPos(next);
            const b = await measure();
            if (!b || !plausible(b)) { await setPos(p); box = await measure(); break; }
            p = next; box = b;
          }
          moved = { from: start, to: p };
        }
      }
    }
    // Fitted: the new word's letters are as tall as the master word's (±4 %); or, where the editor's word fills the
    // frame's width, the new word fills it too (±4 %, inside the picture) or stands at the tallest the rule allows.
    const rw = boxW(box) / boxW(u.refBox), rh = boxH(box) / boxH(u.refBox);
    const capped = maxW && box && boxW(box) >= maxW * 0.9 && boxW(box) <= maxW * 1.02 && rh < 0.96;
    const fill = fillTarget(u.refBox, u.monitor);
    const fits = box && (fill
      ? (Math.abs(boxW(box) / fill.width - 1) <= 0.04 || Math.abs(boxH(box) / fill.maxHeight - 1) <= 0.04) && !touchesSide(box, u.monitor)
      : ((rh <= 1.04 && rh >= 0.96) || capped) && !(u.monitor && boxW(box) >= 0.97 * u.monitor.width));
    u.fit = { reference: u.refBox, now: box, factor: fit, scale: scaled, moved };
    const miss = box ? centreMove(u.refBox, box, null) : null;
    const centred = !miss || Math.max(Math.abs(miss.dx), Math.abs(miss.dy)) <= 3;
    u.status = typed.textSeen && fits && centred ? "verified" : "unverified";
    // Run 17: "THAN 265 % of the reference word" read as a fault, but the rule (fill the width / keep the letter
    // height) makes a short word in a wide slot taller and a long word wider. Say which rule the size follows.
    const sizeNote = !box ? "size not measured"
      : fill ? `fills ${(boxW(box) / u.monitor.width * 100).toFixed(0)} % of the frame's width, as the editor's word does (${(rh * 100).toFixed(0)} % of its height)`
      : capped ? `letters ${(rh * 100).toFixed(0)} % of the editor's height, as wide as the frame allows`
      : `letters ${(rh * 100).toFixed(0)} % of the editor's height (${(rw * 100).toFixed(0)} % of its width)`;
    u.detail = `${u.detail || typed.detail}; ${sizeNote}${u.sizeNote ? ` (${u.sizeNote})` : ""}` +
      (scaled != null ? ` (text scale set to ${scaled.toFixed(1)})` : "") +
      (miss ? (centred ? (moved ? "; centred on the editor's word" : "") : `; ${Math.max(Math.abs(miss.dx), Math.abs(miss.dy)).toFixed(0)} pt off the editor's centre`) : "");
  } finally {
    await restoreBlend();
    await restore();
  }
}

// ---- replay: UI-only work recorded in the master edit's Learning Session (phase 19 step 3) ----
// The Bridge performs the recipe's semantic steps (menu paths, shortcuts, typed text, clicks found by their label or
// as a point of the Program Monitor's picture) on the clip the panel selected. Checked like this:
//  * the recipe changed something the API sees (expect.changes): this clip's track must change;
//  * UI-only (expect.screen): the Bridge must have done every step and seen the screen change; the user confirms the
//    result on the phone, so the status stays "unverified" with review = true.
async function replayStep(root, seq, u, req, signal) {
  const kind = u.trackKind || "video";
  const trackState = async () => {
    const st = (await readSequence(seq)).state;
    return JSON.stringify((kind === "audio" ? st.audioTracks : st.videoTracks)[u.trackIndex]);
  };
  const before = await trackState();
  const requestId = uuid();
  await sendToBridge(root, { ...req, requestId, action: "replay", steps: u.steps || [] });
  const res = await waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${requestId}.json`), 180000, signal);
  u.bridgeStatus = res.status;
  u.stepsDone = res.stepsDone;
  u.detail = res.detail;
  // The replay must have stayed on this sequence (a recorded step could switch the Timeline elsewhere).
  const front = await safe(async () => (await P.project()).getActiveSequence(), null);
  if (!front || front.guid.toString() !== seq.guid.toString()) {
    u.status = "failed";
    u.detail = `${res.detail}; the Timeline is no longer on ${seq.name}: check what the replay changed`;
    return;
  }
  if (res.status !== "done") { u.status = res.status === "needs_user" ? "unverified" : res.status; return; }
  await new Promise((r) => setTimeout(r, 1500));
  const changed = (await trackState()) !== before;
  const expect = u.expect || {};
  if (expect.changes && expect.changes.length) {
    u.status = changed ? "verified" : "unverified";
    u.detail = `${res.detail}; ${changed ? "the clip changed as in the master edit" : "nothing changed on the clip"}`;
  } else {
    u.status = "unverified";
    u.review = true;
    u.detail = `${res.detail}; ${res.screenChanged ? "the screen changed" : "the screen did not change"}` +
      (changed ? ", and the clip changed" : "") + " — confirm on the phone";
  }
}

// What a step is for, in words the watcher (and the editor) understand.
function goalOf(u) {
  const where = `on the clip "${u.name || u.slotId}" at ${Number(u.atSec || 0).toFixed(2)} s (video track ${u.trackIndex + 1})`;
  if (u.action === "set_speed") return `set the speed ${where} to ${Math.round(u.speed * 100)} % in Clip › Speed/Duration`;
  if (u.action === "object_mask") return u.maskImage
    ? `add an Object Mask on the performer ${where}: the picture is the Program Monitor after the mask was made and tracked; done when a dotted outline (with a red tint) surrounds the performer, who may stand partly outside the frame, and not something else such as the couch`
    : `add an Object Mask on the performer ${where} (an "Object Mask" entry in Effect Controls and, in the Program Monitor, a dotted outline around the performer, who may stand partly outside the frame; the red tint shows only while the mask is being made, not after tracking)`;
  if (u.action === "set_text") return u.text ? `replace the word shown ${where} with "${u.text}", same font and style, alone in the Program Monitor`
    : `show the word ${where} alone in the Program Monitor so it can be read`;
  return `replay the editor's recorded steps ${where}`;
}

// The watcher (an AI that sees the Bridge's picture of Premiere after each step) checks every step as soon as it is
// done: done or not, why, whether a new word's size matches the editor's word, and whether running the step again is
// likely to work. A step it says to retry runs again at once (once). Its sentence goes next to the step for the editor.
// It judges clicks only: it never changes what is made.
async function runUIAssist(root, result, plan, referenceSequenceId, opts = {}) {
  const watchStep = opts.watch ? async (u) => {
    if (!u.capture) return false;
    if (u.status === "verified" && u.action !== "set_text") return false;   // speeds and masks verified by Premiere's API
    if (u.status === "verified" && u.action === "set_text" && !u.text) return false;   // a word kept as it is
    const id = u.slotId + ":" + u.action + ":" + u.atSec;
    let r;
    try {
      // Run 7: in a picture of the whole window the Program Monitor was too small to see the mask on a performer half
      // out of frame ("a small purple object"); the Bridge's close-up of the monitor shows it.
      r = await opts.watch([{ id, goal: goalOf(u), bridgeDetail: u.detail, frontApp: u.frontApp, status: u.status,
                              image: u.maskImage || u.capture, before: u.action === "set_text" ? u.refCapture : undefined }]);
    } catch (e) { return false; }
    const w = r && r.available ? (r.results || {})[id] : null;
    if (!w || !w.aiUsed) return false;
    u.watcher = { verdict: w.verdict, seen: w.seen, cause: w.cause, recovery: w.recovery, sizeLooks: w.sizeLooks, tellUser: w.tellUser };
    if (w.verdict !== "done" && u.status === "verified") u.status = "unverified";   // e.g. a word clearly too small
    // A tracked mask whose outline the watcher sees around the performer (Vision found only a "foreground object":
    // a dark performer half out of frame) is verified by that look; no phone question needed.
    if (w.verdict === "done" && u.action === "object_mask" && u.tracked && u.maskImage && (!u.assignTo || u.assigned)) { u.status = "verified"; u.review = false; }
    // never for a mask already made: running the step again would add a second mask on the clip
    if (w.verdict !== "done" && w.recovery === "retry" && !u.retried && !(u.action === "object_mask" && u.maskImage)) {
      u.retried = true;
      u.status = "pending";
      if (u.action === "set_text" && !u.text) u.readFirst = true;
      return true;
    }
    // Run 18: a word the watcher still sees wrong after the retry (it called the blown-up RATHER "too_small") is put back at the editor's own size
    // (with the new text): never left worse than the editor's layer. One more pass, which only types and restores.
    if (w.verdict !== "done" && u.action === "set_text" && u.text && u.retried && !u.keepEditorSize && u.fitStart) {
      u.keepEditorSize = true;
      u.status = "pending";
      return true;
    }
    return false;
  } : null;
  const since = new Date().toISOString();
  const stop = root ? stopWatcher(root, since, opts.signal) : opts.signal;
  try {
    await runPass(root, result, plan, referenceSequenceId, { ...opts, watchStep, signal: stop });
  } finally {
    if (stop && stop.dispose) stop.dispose();
  }
  if (stop && stop.aborted) {
    for (const u of result.uiAssist || []) if (u.status === "pending") { u.status = "skipped"; u.detail = `stopped (${stop.reason})`; }
  }
  if (root) await saveLastRun(root, result, referenceSequenceId, opts.resumeInfo, stop && stop.aborted ? "stopped" : "done");
  return result.uiAssist;
}

// Crash recovery (docs/SUPERVISOR.md): after every step the project is saved and the run's state is written to
// .backend/uiassist/resume.json, so when Premiere crashes the supervisor reopens it, loads the panel, and the panel
// carries on from the first step not done (resume): finished steps are never run again (a second mask on a clip).
const RESUME_WINDOW_MS = 45 * 60 * 1000;
// The Premiere version this panel runs in. Run 20: after a crash, UXP Developer Tools loaded the panel into Premiere
// Beta (26.2), which was also open; a run is only ever carried on in the Premiere it started in.
function hostVersion() {
  try { const u = require("uxp"); return (u.host && u.host.version) || null; } catch (e) { return null; }
}
async function checkpoint(root, proj, result, referenceSequenceId, info) {
  if (!root) return;
  let saved = false;
  if (proj && typeof proj.save === "function") saved = !!(await safe(() => proj.save(), false));
  await safe(() => storage.writeJson(storage.join(root, ".backend", "uiassist", "resume.json"), {
    ...(info || {}), referenceSequenceId, projectPath: proj && proj.path, result, savedProject: saved, host: hostVersion(), at: new Date().toISOString() }), null);
  await journal(root, { projectPath: proj && proj.path, savedAt: new Date().toISOString(), savedProject: saved });
}

// The last run's steps, kept after it ends (stopped or done) so Home can offer "Carry on" (run 17: after a stop and a
// crash reload the panel no longer knew the run, and the 34 word steps left could not be reached).
async function saveLastRun(root, result, referenceSequenceId, info, state) {
  await safe(() => storage.writeJson(storage.join(root, ".backend", "uiassist", "last-run.json"), {
    ...(info || {}), referenceSequenceId, result, state, host: hostVersion(), at: new Date().toISOString() }), null);
}

// Steps a carry-on would run: not reached (pending) or not run because the run stopped (skipped). Unverified steps
// were run and wait for the editor's check, so they are left alone.
const leftToDo = (u) => u.status === "pending" || u.status === "skipped";

// The stopped run of this production with steps left, or null (none while a run is on).
async function unfinishedRun(root, productionDir) {
  const run = await safe(() => storage.readJson(storage.join(root, ".backend", "uiassist", "run.json")), null);
  if (run && run.state === "running") return null;
  const last = await safe(() => storage.readJson(storage.join(root, ".backend", "uiassist", "last-run.json")), null);
  if (!last || !last.result || (productionDir && last.productionDir && last.productionDir !== productionDir)) return null;
  if (last.host && hostVersion() && last.host !== hostVersion()) return null;
  const left = (last.result.uiAssist || []).filter(leftToDo).length;
  return left ? { ...last, left } : null;
}

// Marks the steps left to do as pending, so a resume pass runs exactly those (masks already made stay as they are).
function prepareCarryOn(result) {
  for (const u of result.uiAssist || []) if (leftToDo(u)) { u.status = "pending"; u.detail = undefined; }
  return result;
}

// "Let Claude fix it" on the phone: the steps that failed or need checking are done again too (by Claude's hands).
function prepareClaudeFix(result) {
  for (const u of result.uiAssist || []) {
    if (u.notWords || u.noOwnWord) { u.status = "verified"; continue; }   // a transition layer: checked, nothing to type
    // a mask that exists but is not on Opacity yet is only moved (the run's carried pass); made again it would be a
    // second mask on the clip
    if (maskAlreadyMade(u) && u.assignTo && !u.assigned) continue;
    if (["failed", "needs_user", "unverified"].includes(u.status)) { u.status = "pending"; u.detail = undefined; }
  }
  return prepareCarryOn(result);
}

// The run to carry on after a crash, if any: run.json still says "running" (the panel died mid-run) and the
// checkpoint is recent. Returns the checkpoint or null.
async function pendingResume(root) {
  const run = await safe(() => storage.readJson(storage.join(root, ".backend", "uiassist", "run.json")), null);
  const cp = await safe(() => storage.readJson(storage.join(root, ".backend", "uiassist", "resume.json")), null);
  if (!run || run.state !== "running" || !cp || !cp.result) return null;
  if (cp.host && hostVersion() && cp.host !== hostVersion()) return null;   // another Premiere (Beta): never act there
  if (Date.now() - Date.parse(cp.at) > RESUME_WINDOW_MS) return null;
  if (!(cp.result.uiAssist || []).some((u) => u.status === "pending" || (u.assignPending && !u.assigned))) return null;
  return cp;
}

async function runPass(root, result, plan, referenceSequenceId, { onProgress, signal, askPhone = true, chooseWords = null, watchStep = null, resume = false, resumeInfo = null, runJob = null, applyDeferred = null } = {}) {
  const proj = await P.project();
  // Never the reference or any of its nested sequences (nests: each entry names the copied sequence it lives in).
  const refs = new Set([referenceSequenceId, ...(result.referenceSequenceIds || [])]);
  if (refs.has(result.sequenceId)) throw new Error("Refusing to act on the reference sequence");
  if (!(await P.sequenceById(proj, result.sequenceId))) throw new Error("Generated sequence not found");
  // resume: only steps never finished (status still "pending"); a fresh run also retries unverified ones.
  // A mask already made on its clip is never made again (a second mask would stack on the first): it is only moved
  // onto Opacity if that is still to do (run 16: masks 1 and 2 were made, Premiere crashed tracking mask 3, and after
  // the resume only mask 3 was moved, so two of the three performers were not cut out).
  const all = result.uiAssist || [];
  // In the order the creator did it in the recording (taughtAt: when they first worked on that clip; live
  // 2026-12-12 "they should probably do it in order of the screen recording"); steps with no recorded time keep
  // their place after those.
  const all0 = result.uiAssist || [];
  const items = all0.map((u, i) => [u, i])
    .filter(([u]) => !maskAlreadyMade(u) && (resume ? u.status === "pending" : u.status !== "verified"))
    .sort(([a, i], [b, j]) => (a.taughtAt || "\uffff").localeCompare(b.taughtAt || "\uffff") || i - j)
    .map(([u]) => u);
  const carried = all.filter((u) => maskAlreadyMade(u) && u.assignTo && !u.assigned);
  let textMisses = 0;
  const prevRuns = runState && runState.resumes ? runState.resumes : 0;
  runState = null;
  // A new run on another sequence: the mask questions of earlier runs are about edits that are gone (live, after run
  // 22: 54 of them were still open on the phone).
  if (!resume) {
    const mine = new Set([result.sequenceId, ...(result.nestSequenceIds || [])]);
    await safe(() => review.withdrawWhere(root, (it) => {
      const c = it.context || {};
      return (c.for === "mask_check" || c.for === "object_mask") && c.sequenceId && !mine.has(c.sequenceId);
    }, "a newer run replaced this edit"), 0);
  }
  await journal(root, { runId: uuid(), state: "running", startedAt: new Date().toISOString(), sequenceId: result.sequenceId,
                        steps: items.length, step: 0, resumed: !!resume, resumes: resume ? prevRuns + 1 : 0, paused: false });
  // the timelines this run works on, for "Watch timeline" on the phone
  await journal(root, { sequences: await safe(() => require("./watchTimeline").sequencesOf(proj, result), []) });
  await checkpoint(root, proj, result, referenceSequenceId, resumeInfo);
  try {
  // masks made earlier (before a crash, or in an earlier run) but not on Opacity yet, and no mask left to make: move
  // them now; otherwise they are moved with the masks of this pass, after the last one
  if (carried.length && !items.some((u) => u.action === "object_mask")) {
    await assignMasks(root, proj, carried, refs, referenceSequenceId, signal);
    await checkpoint(root, proj, result, referenceSequenceId, resumeInfo);
    const missing = maskPhaseMissing(carried);
    if (missing.length) {
      const why = `stopped early: ${missing.length} Object Mask(s) not on Opacity (${missing.map((x) => x.name || x.slotId).join(", ")})`;
      for (const x of items) if (x.status === "pending" || !x.status) { x.status = "skipped"; x.detail = why; }
      await journal(root, { stoppedEarly: why });
      items.length = 0;
    }
  }
  for (let i = 0; ; i++) {
    if (signal && signal.aborted) break;
    // between two steps (and once after the last): the editor's fixes and "Watch timeline" from the phone
    if (root) await safe(() => require("./watchTimeline").betweenSteps(root, { proj, result, items, index: i, signal, runJob, journal }), null);
    if (i >= items.length || (signal && signal.aborted)) break;
    const u = items[i];
    await journal(root, { step: i + 1, action: u.action, slotId: u.slotId, atSec: u.atSec, stepSince: new Date().toISOString(),
                          waitingFor: null, done: items.slice(0, i).map((x) => x.status) });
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
    // set_text: the middle of the word's time, where it is fully on screen
    let frameSec = u.action === "set_text" ? (u.atSec + u.endSec) / 2 : u.atSec + Math.min(0.5, (u.endSec - u.atSec) / 2);
    await seq.setPlayerPosition(P.secs(frameSec));
    ppro.TrackItemSelection.createEmptySelection((sel) => { sel.addItem(clip, true); seq.setSelection(sel); });
    // live: the first step right after opening a sequence found Clip › Speed/Duration greyed out; let it settle
    await new Promise((r) => setTimeout(r, 500));
    const before = u.action === "object_mask" ? JSON.stringify((await readSequence(seq)).state.videoTracks[u.trackIndex]) : null;
    const hadMask = await safe(() => ppro.ObjectMaskUtils.hasObjectMask(seq), false);
    // The mask is made on the clean picture (the creator: masks first, look after), and a blend mode is part of the
    // look: live 2026-12-12 (Effects_Test remake), with the dancer on Hard Mix the Object Mask tool showed no
    // highlight and made no mask in 8 clicks. Drawn Normal while the mask is made; the creator's blend comes back after.
    const restoreMaskBlend = u.action === "object_mask" && !u.assignOnly ? await normalBlend(proj, clip) : null;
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
      sequenceName: seq.name, trackKind: kind, clipName: u.name || null, template: u.template || null,
      original: u.original || null,
      referenceSequenceName: u.template && referenceSequenceId ? await safe(async () => {
        const r = await P.sequenceById(proj, referenceSequenceId); return r ? r.name : null; }, null) : null,
    };
    if (u.action === "object_mask" && u.tracking) {
      // Track the new mask as the master edit did (Tracker ◀▶ / ▶ / ◀); the Bridge watches "<project> Masks/" for the data.
      req.tracking = u.tracking;
      req.projectPath = proj.path;
      req.clipSec = u.endSec - u.atSec;
    }
    // The master's mask was attached to Opacity (cuts the clip out to the person): the Bridge drags it there too, but
    // only once every mask is made (assignMasks below). Live 27.0 (run 10): right after a mask was moved onto
    // Opacity, Premiere worked in the background for minutes and the Object Mask tool ignored clicks on other clips.
    // Tracking runs ~10–12× the clip length (live: 13 s clip in ~150 s); give the Bridge time to finish.
    // Run 15: the Bridge now gives the Object Mask tool's analysis up to 4 minutes before tracking starts.
    const maskExtra = u.action === "object_mask" ? 240000 : 0;
    const waitMs = (req.tracking ? Math.min(1800, Math.max(180, req.clipSec * 25)) * 1000 + 120000 : 120000) + maskExtra;
    lastBridge = null;
    const keepPicture = () => { if (lastBridge) { u.capture = lastBridge.afterImage || u.capture; u.frontApp = lastBridge.frontApp || u.frontApp; } };
    if (u.action === "replay") {
      await replayStep(root, seq, u, req, signal);
      keepPicture();
      if (watchStep && (await watchStep(u))) { i--; continue; }
      // Run 20: these steps never saved; Premiere crashed 56 min after the last save and 40 words were lost
      await checkpoint(root, proj, result, referenceSequenceId, resumeInfo);
      if (onProgress) onProgress((i + 1) / items.length);
      if (signal && signal.aborted) break;
      continue;
    }
    if (u.action === "set_text") {
      // Three words in a row not done: something is wrong for all of them (live short2: 36 words were all shrunk to
      // nothing). The rest wait for the editor instead of being changed the same way.
      if (textMisses >= 3) { u.status = "skipped"; u.detail = "stopped: the 3 words before this one could not be done; check them first"; continue; }
      const layersBefore = await videoLayerKeys(seq);
      await setTextStep(root, proj, seq, u, { ...req, atSec: u.atSec }, signal, chooseWords);
      keepPicture();
      // Live short2: where the Type tool's click found no word to edit, Premiere made a new text layer there (on a new
      // track, 5 s long) and the words went into it. Anything new is removed and the step counts as not done.
      const extra = await newVideoLayers(seq, layersBefore);
      if (extra.length) {
        const removed = await safe(() => P.removeItems(proj, seq, extra, "StyleCut: remove text layer made by mistake"), false);
        u.status = "failed";
        u.detail = `Premiere made a new text layer instead of editing the word (${extra.length}); ` +
          (removed ? "it was removed. " : "it could not be removed, delete it by hand. ") + (u.detail || "");
      }
      if (u.noOwnWord) { if (onProgress) onProgress((i + 1) / items.length); continue; }   // not a miss: nothing to type
      if (watchStep && (await watchStep(u))) { i--; continue; }
      textMisses = u.status === "failed" || (u.watcher && u.watcher.verdict !== "done") ? textMisses + 1 : 0;
      await checkpoint(root, proj, result, referenceSequenceId, resumeInfo);
      if (onProgress) onProgress((i + 1) / items.length);
      if (signal && signal.aborted) break;
      continue;
    }
    // Live short2 (2026-12-10): in Nested Sequence 05 the clip to mask was on V1 and the layer on V2 covered all of
    // it, so the Object Mask tool was clicking a picture that was not the selected clip's. Only the clip's own track is
    // shown while the Bridge masks it (the way set_text shows only the word); every track is put back afterwards.
    const restoreTracks = u.action === "object_mask" ? await safe(() => soloTrack(seq, u.trackIndex), null) : null;
    if (restoreTracks) await new Promise((r) => setTimeout(r, 800));
    // Live short2 (2026-12-10): at 90 % of the clip the performer was half out of frame and dark, and the mask went on
    // the couch. Like an editor scrubbing to where the subject is clear, the Bridge first only looks at a few frames;
    // the mask is made on the frame where the person fills most of the picture, then the next best ones.
    let frames = null;
    if (u.action === "object_mask") {
      const look = async () => {
        const id = uuid();
        await storage.writeJson(storage.join(root, ".backend", "uiassist", "inbox", `${id}.json`), { ...req, requestId: id, lookOnly: true, tracking: undefined });
        return waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${id}.json`), 60000, signal);
      };
      frames = await rankMaskFrames(seq, u, look, signal);
      if (frames.length) {
        frameSec = frames[0].t;
        await seq.setPlayerPosition(P.secs(frameSec));
        await new Promise((r) => setTimeout(r, 1200));
      }
    }
    await sendToBridge(root, req);
    let res = await waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${requestId}.json`), waitMs, signal);
    if (res.status === "needs_user" && /not available/i.test(res.detail || "")) {
      // live: the first step right after opening a sequence found the clip unselected; select it again and ask once more
      await new Promise((r) => setTimeout(r, 1000));
      const again = await clipAt(seq, u.trackIndex, u.atSec + 0.01, kind);
      if (again) ppro.TrackItemSelection.createEmptySelection((sel) => { sel.addItem(again, true); seq.setSelection(sel); });
      await new Promise((r) => setTimeout(r, 800));
      const retryId = uuid();
      await sendToBridge(root, { ...req, requestId: retryId });
      res = await waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${retryId}.json`), 120000, signal);
    }
    // live: a capture once missed the Program tab label ("not visible") on the one frame where the performer was lit;
    // like a dark frame, look at the next frame rather than give up
    const retryFrame = (r) => r.status === "needs_user" && (/no person found|Program Monitor not visible/i.test(r.detail || "") || r.maskSeen === false);
    if (u.action === "object_mask" && retryFrame(res)) {
      // live: the frame half a second into a nest clip was almost black (the person lit up later); look at other
      // frames of the clip before giving up, the way an editor scrubs to a frame where the subject is clear.
      const len = u.endSec - u.atSec;
      const next = frames && frames.length > 1 ? frames.slice(1, 4).map((f) => f.t) : [0.5, 0.25, 0.75, 0.9].map((f) => u.atSec + len * f);
      for (const t of next) {
        if (signal && signal.aborted) break;
        frameSec = t;
        await seq.setPlayerPosition(P.secs(frameSec));
        await new Promise((r) => setTimeout(r, 1200));
        const tryId = uuid();
        await sendToBridge(root, { ...req, requestId: tryId });
        res = await waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${tryId}.json`), waitMs, signal);
        if (!retryFrame(res)) break;
      }
    }
    if (restoreTracks) await safe(restoreTracks, null);
    u.bridgeStatus = res.status;
    u.detail = res.detail;
    if (u.action === "object_mask" && res.maskSeen && res.frameImage) u.maskImage = storage.join(root, ".backend", "review", "media", res.frameImage);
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
      if (u.tracking) {
        // Tracking asked for: verified only when Premiere wrote the tracking data AND the mask outline stayed on the
        // person while it tracked (median share of the outline on the detected person).
        u.tracked = !!res.tracked;
        u.onPersonShare = res.onPersonShare != null ? res.onPersonShare : null;
        u.onPersonDetected = res.onPersonDetected === true;
        const onPerson = u.onPersonShare != null && u.onPersonShare >= 0.6;
        // Verified: tracked, and the outline sat on a person Vision detected. Measured only against the foreground
        // subject (dark performer: no person detected; the red overlay can pull that subject towards the mask), or not
        // measured at all: tracked but for the user to confirm on the phone.
        if (u.status === "verified" && !(u.tracked && onPerson && u.onPersonDetected)) u.status = "unverified";
        if (u.tracked && !(onPerson && u.onPersonDetected)) u.review = true;
      }
      if (u.assignTo && res.maskSeen && res.maskAssigned === true) u.assigned = true;   // Claude already put it on Opacity
      else if (u.assignTo && res.maskSeen) u.assignPending = true;   // moved onto Opacity after the last mask (assignMasks)
      u.maskMade = res.maskSeen === true;
      // Claude looked at Effect Controls and the Program Monitor and checked each part (backend stepagent checked_facts):
      // made, tracked when asked, on Opacity when asked. The Bridge's outline measure may be missing (it did the clicks).
      if (res.checkedBy === "claude" && res.status === "done" && res.maskSeen && (!u.tracking || u.tracking === "none" || res.tracked)
          && (!u.assignTo || u.assigned)) { u.status = "verified"; u.review = false; }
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
    keepPicture();
    if (watchStep && (await watchStep(u))) { i--; continue; }
    if (u.action === "object_mask" && !(items[i + 1] && items[i + 1].action === "object_mask")) {
      await assignMasks(root, proj, items.filter((x) => x.assignPending).concat(carried.filter((x) => !x.assigned)), refs, referenceSequenceId, signal);
    }
    if (u.action === "object_mask" && (u.status !== "verified" || u.review) && askPhone) {
      await askAboutMask(root, u, res, { sequenceId: seqId, sequenceName: seq.name, frameSec, referenceSequenceIds: [...refs] });
    }
    if (restoreMaskBlend) await safe(restoreMaskBlend, null);
    // the clip's effects, held back so the mask was made on the plain picture (generator: deferEffects); added
    // whether or not the mask worked, so the edit looks right either way
    if (u.action === "object_mask" && u.deferEffects && !u.effectsApplied && applyDeferred) {
      try {
        // Live 2026-12-12 (back to u): the dancers came out plain black and white with "effectsApplied" set, because
        // the report Premiere's rebuild returns was never read. Applied only when nothing failed or was left out.
        // Motion/Opacity/Time Remapping were set with the clip; copied again over the mask they reset the blend mode
        const look = (u.deferEffects.components || []).filter((c) => !["AE.ADBE Motion", "AE.ADBE Opacity", "AE.ADBE Time Remapping"].includes(c.matchName));
        const rep = await applyDeferred(u.sequenceId, [{ ...u.deferEffects, components: look }]);
        u.effectsReport = rep ? { failed: rep.failed || [], unsupported: rep.unsupported || [], warnings: (rep.warnings || []).slice(0, 10) } : null;
        const bad = rep ? [...(rep.failed || []), ...(rep.unsupported || [])] : [];
        u.effectsApplied = bad.length === 0;
        if (bad.length) {
          u.detail = `${u.detail || ""} · ${bad.length} of its look effects did not take (` +
            bad.slice(0, 3).map((b) => b.reason || b.property || JSON.stringify(b)).join("; ") + ")";
          if (u.status === "verified") u.status = "unverified";
        }
      }
      catch (e) { u.detail = `${u.detail || ""} · its effects could not be added (${e.message}); add them by hand`.trim(); }
    }
    await checkpoint(root, proj, result, referenceSequenceId, resumeInfo);
    if (onProgress) onProgress((i + 1) / items.length);
    if (signal && signal.aborted) break;
    // Run 14: masks 2 and 3 were not made, yet the run went on through 50 word steps (an hour) before anyone could
    // act. The masks are the heart of the edit (three performers in one take): when the mask steps are over and one
    // is missing or still not on Opacity, stop here; the rest wait for the next run.
    if (u.action === "object_mask" && !(items[i + 1] && items[i + 1].action === "object_mask")) {
      const missing = maskPhaseMissing(items.slice(0, i + 1).concat(carried));
      if (missing.length) {
        const why = `stopped early: ${missing.length} Object Mask(s) not made or not on Opacity (${missing.map((x) => x.name || x.slotId).join(", ")})`;
        for (const x of items.slice(i + 1)) if (x.status === "pending" || !x.status) { x.status = "skipped"; x.detail = why; }
        await journal(root, { stoppedEarly: why });
        break;
      }
    }
  }
  } finally {
    const count = {};
    for (const x of items) count[x.status] = (count[x.status] || 0) + 1;
    await journal(root, { state: signal && signal.aborted ? "cancelled" : "done", waitingFor: null, finishedAt: new Date().toISOString(), result: count,
                          stoppedBy: signal && signal.aborted ? signal.reason || "cancelled" : undefined });
  }
  return result.uiAssist;
}

// The mask steps of a pass that did not end as the master: no mask made, or (where the editor attached it to an
// effect) made but not moved there.
function maskAlreadyMade(u) {
  return u.action === "object_mask" && (u.maskMade === true || !!u.maskImage);
}

function maskPhaseMissing(list) {
  return list.filter((x) => x.action === "object_mask" && (!x.maskMade || (x.assignTo && !x.assigned)));
}

// The frames of a clip to mask on, best first: the Bridge only looks (no click) and says how much of the picture the
// subject fills; a detected person counts double a foreground object. Frames with nothing found are left out.
const MASK_LOOK_POINTS = [0.1, 0.25, 0.4, 0.55, 0.7, 0.85];
// `look()` asks the Bridge to look at the frame at the playhead and returns its answer.
async function rankMaskFrames(seq, u, look, signal) {
  const len = u.endSec - u.atSec, out = [];
  for (const f of MASK_LOOK_POINTS) {
    if (signal && signal.aborted) break;
    const t = u.atSec + len * f;
    await seq.setPlayerPosition(P.secs(t));
    await new Promise((r) => setTimeout(r, rankMaskFrames.settleMs));
    const r = await look();
    if (!r || r.status !== "done" || !(r.subjectShare > 0)) continue;
    out.push({ t, share: r.subjectShare, person: r.onPersonDetected === true, score: r.subjectShare * (r.onPersonDetected ? 2 : 1) });
  }
  return out.sort((a, b) => b.score - a.score);
}
rankMaskFrames.settleMs = 1000;

// Moves each made mask onto the effect the editor attached theirs to (Opacity: the clip is cut out to the performer,
// so the copies below show through), one clip at a time, after every mask of the pass is made. Without the move the
// mask masks nothing and the step is not done.
async function assignMasks(root, proj, list, refs, referenceSequenceId, signal) {
  for (const u of list) {
    if (signal && signal.aborted) return;
    u.assignPending = false;
    const seqId = u.sequenceId;
    let res = null;
    if (!refs.has(seqId)) {
      const seq = await P.sequenceById(proj, seqId);
      if (typeof proj.openSequence === "function") await safe(() => proj.openSequence(seq), null);
      await proj.setActiveSequence(seq);
      await new Promise((r) => setTimeout(r, 600));
      const clip = await clipAt(seq, u.trackIndex, u.atSec + 0.01, "video");
      if (clip) {
        ppro.TrackItemSelection.createEmptySelection((sel) => { sel.addItem(clip, true); seq.setSelection(sel); });
        await new Promise((r) => setTimeout(r, 800));
        const id = uuid();
        const frame = await seq.getFrameSize();   // required by the Bridge's request format (run 11: without it, unreadable)
        await sendToBridge(root, {
          requestId: id, action: "object_mask", assignOnly: true, assignTo: u.assignTo, sequenceId: seqId,
          referenceSequenceId, slotId: u.slotId, atSec: u.atSec, trackIndex: u.trackIndex, sequenceName: seq.name,
          frameWidth: frame.width, frameHeight: frame.height });
        res = await waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${id}.json`), 180000, signal);   // the Bridge retries the drag while Premiere is busy (run 13)
      }
    }
    u.assigned = !!(res && res.maskAssigned === true);
    if (u.assigned) {
      u.detail = `${u.detail || ""}; ${res.detail}`;
      // the watcher saw the outline on the performer and it is tracked: done now that it acts on Opacity
      if (u.watcher && u.watcher.verdict === "done" && u.tracked && u.maskImage) { u.status = "verified"; u.review = false; }
    } else {
      u.status = "unverified";
      u.detail = `${u.detail || ""}; the mask is still under Unassigned Masks: drag it onto Opacity in Effect Controls` +
        (res && res.detail ? ` (${res.detail})` : "");
    }
  }
}

// What the phone is asked when an Object Mask needs the user (no babysitting at the Mac): the frame the Bridge saw.
//  - no mask could be made → "tap the performer" (the Bridge then masks at that point and tracks it);
//  - a mask made but not proven on a detected person → "is the mask on the performer?".
async function askAboutMask(root, u, res, where) {
  if (!res.frameImage) return;
  const context = { for: null, slotId: u.slotId, name: u.name, sequenceId: where.sequenceId, trackIndex: u.trackIndex,
                    atSec: u.atSec, endSec: u.endSec, frameSec: where.frameSec, tracking: u.tracking || null,
                    assignTo: u.assignTo || null, referenceSequenceIds: where.referenceSequenceIds };
  if (!res.maskSeen) {
    u.reviewItemId = await review.ask(root, { kind: "tap_subject", focus: "monitor", title: "Tap the performer for the Object Mask",
      detail: `${u.name}: StyleCut could not find the performer on this frame.`, sequenceName: where.sequenceName,
      image: res.frameImage, context: { ...context, for: "object_mask" } });
  } else {
    u.reviewItemId = await review.ask(root, { kind: "confirm", focus: "monitor", title: "Is the mask on the performer?",
      detail: `${u.name}: ${res.tracked ? "masked and tracked" : "masked (not tracked)"} — the red area is the mask.`,
      sequenceName: where.sequenceName, image: res.frameImage, context: { ...context, for: "mask_check" } });
  }
  u.detail = `${u.detail || ""} — asked on the phone`;
}

// Makes an Object Mask where the user tapped on the phone (0…1 of the frame the Bridge showed), on that same frame,
// and tracks it as planned. Returns the Bridge's result.
const TAP_FRESH_MS = 20 * 60 * 1000;
async function maskAtPoint(root, ctx, point, signal) {
  const proj = await P.project();
  if ((ctx.referenceSequenceIds || []).includes(ctx.sequenceId)) throw new Error("Refusing to act on the reference sequence");
  const seq = await P.sequenceById(proj, ctx.sequenceId);
  if (!seq) throw new Error("sequence not found");
  if (typeof proj.openSequence === "function") await safe(() => proj.openSequence(seq), null);
  await proj.setActiveSequence(seq);
  await new Promise((r) => setTimeout(r, 600));
  const front = await safe(() => proj.getActiveSequence(), null);
  if (!front || front.guid.toString() !== ctx.sequenceId) throw new Error("could not bring the generated sequence to the Timeline");
  const clip = await clipAt(seq, ctx.trackIndex, ctx.atSec + 0.01);
  if (!clip) throw new Error("clip not found");
  await seq.setPlayerPosition(P.secs(ctx.frameSec));
  ppro.TrackItemSelection.createEmptySelection((sel) => { sel.addItem(clip, true); seq.setSelection(sel); });
  await new Promise((r) => setTimeout(r, 800));
  const frame = await seq.getFrameSize();
  const requestId = uuid();
  const req = { requestId, action: "object_mask", sequenceId: ctx.sequenceId, referenceSequenceId: (ctx.referenceSequenceIds || [])[0] || "none",
                slotId: ctx.slotId || "phone", atSec: ctx.atSec, trackIndex: ctx.trackIndex, frameWidth: frame.width, frameHeight: frame.height,
                sequenceName: seq.name, clickNorm: { x: point.x, y: point.y } };
  if (ctx.tracking) { req.tracking = ctx.tracking; req.projectPath = proj.path; req.clipSec = ctx.endSec - ctx.atSec; }
  if (ctx.assignTo) req.assignTo = ctx.assignTo;
  const waitMs = req.tracking ? Math.min(1800, Math.max(180, req.clipSec * 25)) * 1000 + 120000 : 120000;
  await sendToBridge(root, req);
  return waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${requestId}.json`), waitMs, signal);
}

// Acts on the phone's answers; returns one line per answer for the panel to show.
async function handleAnswers(root, { signal, runJob = null } = {}) {
  const lines = [];
  for (const { item, answer } of await review.answered(root)) {
    const ctx = item.context || {};
    const what = ctx.name || item.title;
    if (ctx.for === "review_decisions") {
      if (!runJob) continue;   // needs the backend; left for the panel's next pass
      try { lines.push((await require("./decisionReview").handleDecisionAnswer(root, item, answer, runJob)).line); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`${what}: ${e.message}`); }
      continue;
    }
    if (ctx.for === "footage_review") {
      if (!runJob) continue;   // needs the backend; left for the panel's next pass
      try { lines.push((await require("./footageReview").handleFootageAnswer(root, item, answer, runJob)).line); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`Footage check: ${e.message}`); }
      continue;
    }
    if (ctx.for === "walkthrough" || ctx.for === "supervisor") continue;   // read by tools / the backend's supervisor   // the guided iPhone test (tools/iphone_walkthrough.py) reads these itself
    if (ctx.for === "technique") {
      if (!runJob) continue;   // needs the backend; left for the panel's next pass
      try { lines.push((await require("./anchorQuestions").handleTechniqueAnswer(root, item, answer, runJob)).line); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`Technique question: ${e.message}`); }
      continue;
    }
    if (ctx.for === "anchor_rule") {
      if (!runJob) continue;   // needs the backend; left for the panel's next pass
      try { lines.push((await require("./anchorQuestions").handleAnchorAnswer(root, item, answer, runJob)).line); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`Timing question: ${e.message}`); }
      continue;
    }
    if (ctx.for === "lyric_fix") {
      if (!runJob) continue;
      try { lines.push((await require("./lyricQuestions").handleLyricAnswer(root, item, answer, runJob)).line); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`Lyrics: ${e.message}`); }
      continue;
    }
    if (ctx.for === "placement") {
      if (!runJob) continue;
      try { lines.push((await require("./placementQuestions").handlePlacementAnswer(root, item, answer, runJob)).line); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`Placement: ${e.message}`); }
      continue;
    }
    if (ctx.for === "watch") {
      lines.push((await require("./watchTimeline").handleWatchAnswer(root, item, answer, runJob)).line);
      continue;
    }
    if (ctx.for === "clip_reuse") {
      if (!runJob) continue;
      try { lines.push((await require("./reuseQuestions").handleReuseAnswer(root, item, answer, runJob)).line); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`Clip: ${e.message}`); }
      continue;
    }
    if (ctx.for === "like_this") {
      if (!runJob) continue;
      try { lines.push((await require("./placementQuestions").handleLikeThisAnswer(root, item, answer, runJob)).line); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`Like this: ${e.message}`); }
      continue;
    }
    if (ctx.for === "word_choice") {
      if (!runJob) continue;
      try { lines.push((await require("./anchorQuestions").handleWordAnswer(root, item, answer, runJob)).line); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`Word choice: ${e.message}`); }
      continue;
    }
    if (ctx.for === "compare_modes") {
      lines.push((await require("./modeCompare").handleModeAnswer(root, item, answer)).line);
      continue;
    }
    if (ctx.for === "watch_edit") {
      try { lines.push(await require("./approval").handleWatchAnswer(root, item, answer, { runJob })); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`${what}: ${e.message}`); }
      continue;
    }
    if (answer.choice === "skip") { await review.close(root, item.itemId, "handled", "skipped"); lines.push(`${what}: skipped on the phone`); continue; }
    if (ctx.for === "object_mask" && answer.choice === "point" && answer.point) {
      // Live 2026-12-12: a tap answered at 01:47 was acted on at 03:04, after the song was remade and both masks were
      // made by Claude: a second mask went on a dancer that already had one. A tap is used only while it is fresh.
      const when = [answer.answeredAt, item.createdAt].map((t) => Date.parse(t || "")).find((t) => !Number.isNaN(t));
      if (when != null && Date.now() - when > TAP_FRESH_MS) {
        await review.close(root, item.itemId, "handled", "not used: answered too long ago (the song may have changed since)");
        lines.push(`${what}: your tap was too old to use (nothing changed)`);
        continue;
      }
      let res;
      try { res = await maskAtPoint(root, ctx, answer.point, signal); }
      catch (e) { await review.close(root, item.itemId, "handled", `failed: ${e.message}`); lines.push(`${what}: ${e.message}`); continue; }
      await review.close(root, item.itemId, "handled", `${res.status}: ${res.detail}`);
      if (res.maskSeen) {
        // show the user the mask where they tapped (tracked as in the master edit) and let them confirm it
        await askAboutMask(root, { slotId: ctx.slotId, name: ctx.name, trackIndex: ctx.trackIndex, atSec: ctx.atSec, endSec: ctx.endSec,
                                   tracking: ctx.tracking, assignTo: ctx.assignTo }, res,
                           { sequenceId: ctx.sequenceId, sequenceName: item.sequenceName, frameSec: ctx.frameSec,
                             referenceSequenceIds: ctx.referenceSequenceIds });
        lines.push(`${what}: mask made where you tapped${res.tracked ? " and tracked" : ""} — confirm it on the phone`);
      } else {
        lines.push(`${what}: no mask where you tapped (${res.detail})`);
      }
      continue;
    }
    if (ctx.for === "mask_check") {
      const ok = answer.choice === "approve";
      await review.close(root, item.itemId, "handled", ok ? "approved" : `rejected${answer.note ? `: ${answer.note}` : ""}`);
      lines.push(`${what}: mask ${ok ? "approved" : "rejected — fix it in Premiere"} on the phone${answer.note ? ` (“${answer.note}”)` : ""}`);
      continue;
    }
    await review.close(root, item.itemId, "handled", `${answer.choice}${answer.note ? `: ${answer.note}` : ""}`);
    lines.push(`${item.title}: ${answer.choice} on the phone`);
  }
  return lines;
}

// A fix the creator asked for on the phone after watching a finished song ("make the words bigger"): Claude makes it
// in Premiere (backend StepAgent, action "fix"). Returns the Bridge-shaped result; needs_user when Claude is off.
async function askClaudeFix(root, { sequenceId, sequenceName, note, referenceSequenceId = "none", signal = null }) {
  if (!(await agentReady(root))) return { status: "needs_user", detail: "Claude's hands are not on: make the fix by hand" };
  const requestId = uuid();
  await sendToBridge(root, { requestId, action: "fix", slotId: "phone-fix", sequenceId, sequenceName, referenceSequenceId, note, atSec: 0, trackIndex: 0 });
  return waitForResult(storage.join(root, ".backend", "uiassist", "outbox", `${requestId}.json`), 900000, signal);
}

module.exports = { runUIAssist, requestStop, unfinishedRun, prepareCarryOn, prepareClaudeFix, agentReady, askClaudeFix, handleAnswers, maskAtPoint, pendingResume, _internal: { responded, stopWatcher, maskPhaseMissing, maskAlreadyMade, centreMove, wordBoxOk, sameBox, settledFrame, rankMaskFrames, wordFactor } };
