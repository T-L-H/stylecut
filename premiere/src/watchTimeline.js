// "Watch timeline" and "something's wrong — fix it" (the editor, 2026-12-12), driven from the phone's live view.
//
// Watch: the phone asks (Bridge → .backend/watch/requests/<id>.json). During a run the panel pauses at the next step
// boundary (never mid-click), exports a small preview of the timeline the editor picked with Premiere's own encoder
// and sends it as a "watch_progress" question: "Looks good, keep going" resumes; a typed note becomes fixes. When no
// run is on it is the same without the pause.
//
// Fixes: the AI (backend fixes.py) turns what the editor typed into fixes StyleCut can make: retype a word, put a word
// back at the editor's size, redo a step, move impacts/words. They arrive as .backend/uiassist/fixes/<id>.json (from
// the supervisor for "Something's wrong", or from a watch answer); during a run the steps are done again before the run
// ends, after a run in a short pass of only those steps. Nothing new is added to the edit.
const storage = require("./storage");
const review = require("./review");
const P = require("./ppro");
const exporter = require("./exporter");
const { safe } = require("./util");

const d = (root, ...p) => storage.join(root, ".backend", ...p);
const STEP_FIXES = new Set(["retype_word", "editor_size", "redo_step"]);

async function files(dir) {
  return ((await safe(() => storage.list(dir), [])) || []).map(String).filter((f) => f.endsWith(".json")).sort();
}

// Moves <dir>/<f> into <dir>/<sub>/ (rename: works the same in UXP and node).
async function moveTo(dir, f, sub) {
  await safe(async () => {
    await storage.mkdirp(storage.join(dir, sub));
    await require("fs").rename(storage.join(dir, f), storage.join(dir, sub, `${Date.now()}-${f}`));
  }, null);
}

// The oldest watch request, taken (removed) — or null.
async function takeRequest(root) {
  const dir = d(root, "watch", "requests");
  for (const f of await files(dir)) {
    const p = storage.join(dir, f);
    const req = await safe(() => storage.readJson(p), null);
    await moveTo(dir, f, "taken");
    if (req && req.requestId) return req;
  }
  return null;
}

async function hasWork(root) {
  return (await files(d(root, "watch", "requests"))).length > 0 || (await files(d(root, "uiassist", "fixes"))).length > 0;
}

// What StyleCut says back; the phone's live view shows it.
async function reply(root, note, text, extra = {}) {
  await safe(() => storage.writeJson(d(root, "supervisor", "replies", "latest.json"),
    { at: new Date().toISOString(), note, reply: text, ...extra }), null);
}

// The timelines this run works on: its sequence and the nested ones inside it.
async function sequencesOf(proj, result) {
  const out = [];
  for (const id of [result && result.sequenceId, ...((result && result.nestSequenceIds) || [])]) {
    if (!id || out.some((s) => s.sequenceId === id)) continue;
    const seq = await safe(() => P.sequenceById(proj, id), null);
    if (seq) out.push({ sequenceId: id, name: seq.name });
  }
  return out;
}

// Exports the picked timeline and asks "watch_progress" on the phone. Returns the item id, or null.
async function serveWatch(root, req, { proj, result, runJob = null, inRun = false }) {
  const list = await sequencesOf(proj, result);
  const pick = list.find((s) => s.sequenceId === req.sequenceId) || list[0];
  if (!pick) { await reply(root, "Watch timeline", "There is no StyleCut timeline to show yet."); return null; }
  const seq = await P.sequenceById(proj, pick.sequenceId);
  const out = storage.join(review.paths(root).media, `watch-${req.requestId}.mp4`);
  const r = await exporter.exportPreview(seq, out, { runJob, timeoutSec: 900 });
  if (!r.ok) { await reply(root, "Watch timeline", `Could not make the preview of ${pick.name}: ${r.reason}.`); return null; }
  const itemId = `watch-${req.requestId}`;
  await review.ask(root, {
    itemId, kind: "watch_progress", focus: "timeline", title: `${pick.name} so far`, sequenceName: pick.name,
    detail: (inRun ? "The run is paused while you watch. " : "") +
            "This is the timeline as it is now, exported by Premiere. Looks good, or type what's wrong and StyleCut fixes it.",
    video: r.path.split("/").pop(), context: { for: "watch", requestId: req.requestId, sequenceId: pick.sequenceId, inRun },
  });
  return itemId;
}

// The fixes waiting for the panel, taken (moved to fixes/applied).
async function takeFixes(root) {
  const dir = d(root, "uiassist", "fixes");
  const out = [];
  for (const f of await files(dir)) {
    const p = storage.join(dir, f);
    const fx = await safe(() => storage.readJson(p), null);
    await moveTo(dir, f, "applied");
    if (fx && Array.isArray(fx.actions)) out.push(fx);
  }
  return out;
}

async function saveFix(root, fx) {
  const id = fx.fixId || `fix-${Date.now()}`;
  await storage.writeJson(d(root, "uiassist", "fixes", `${id}.json`), { ...fx, fixId: id, at: new Date().toISOString() });
}

// Marks the steps a fix names to be done again, with its change. Returns { changed: [steps], places: bool, lines }.
function applyFix(result, fx) {
  const changed = [], lines = [];
  let places = false;
  for (const a of fx.actions || []) {
    if (a.type === "move_places") { places = true; continue; }
    if (!STEP_FIXES.has(a.type)) continue;
    const u = ((result && result.uiAssist) || []).find((x) => x.slotId === a.slotId && x.action === a.action && Math.abs((x.atSec || 0) - (a.atSec || 0)) < 0.01);
    if (!u) { lines.push(`${a.stepId}: not in this run`); continue; }
    if (u.action === "object_mask" && u.maskImage) { lines.push(`${a.stepId}: the mask is already made (fix it in Premiere)`); continue; }
    if (a.type === "retype_word") { u.text = a.text; u.keepEditorSize = false; lines.push(`retype "${a.text}"`); }
    if (a.type === "editor_size") { u.keepEditorSize = true; u.sizeByEditor = true; lines.push(`${u.text || "word"} at your size`); }
    if (a.type === "redo_step") lines.push(`redo ${String(u.action).replace(/_/g, " ")}`);
    // a word done again starts from the size and place the editor left (uiassist: restoreFit on a retry)
    u.retried = !!u.fitStart;
    u.status = "pending";
    u.detail = `fix from the phone: ${fx.note}`;
    if (!changed.includes(u)) changed.push(u);
  }
  return { changed, places, lines };
}

async function applyPlaces(root, fx, runJob) {
  const info = fx.info || {};
  if (!runJob || !info.productionDir || !info.songId) return null;
  const r = await runJob("placement_fix", { productionDir: info.productionDir, songId: info.songId, note: fx.note });
  return r.understood ? `${r.reply} (used on the next Make)` : r.reply;
}

// A watch answer with a typed note: the AI's fixes, saved for the panel to make. Returns the reply.
async function fixFromNote(root, note, runJob) {
  if (!runJob) return "No backend to read it.";
  const fx = await runJob("fix_from_note", { root, note });
  if (fx.understood && (fx.actions || []).length) await saveFix(root, { note, reply: fx.reply, actions: fx.actions, info: fx.info || {} });
  await reply(root, note, fx.reply || (fx.understood ? "On it." : "I could not tell what to change."), { understood: !!fx.understood });
  return fx.reply;
}

// Between two steps of a run: make the editor's fixes (steps already done are queued again at the end of this run) and
// serve a watch request, paused until the editor answers (or stops the run; after 20 min it carries on).
async function betweenSteps(root, { proj, result, items, index, signal, runJob, journal }) {
  const take = async () => {
    for (const fx of await takeFixes(root)) {
      const { changed, places, lines } = applyFix(result, fx);
      for (const u of changed) if (!items.slice(index).includes(u)) items.push(u);
      const pl = places ? await safe(() => applyPlaces(root, fx, runJob), null) : null;
      if (changed.length || pl) await reply(root, fx.note, [fx.reply, changed.length ? `Redoing: ${lines.join(", ")}.` : "", pl || ""].filter(Boolean).join(" "));
      await journal(root, { steps: items.length });
    }
  };
  await take();
  const req = await takeRequest(root);
  if (!req) return;
  await journal(root, { paused: true, pauseNote: "making a preview of the timeline", waitingFor: null });
  const itemId = await safe(() => serveWatch(root, req, { proj, result, runJob, inRun: true }), null);
  if (itemId) {
    await journal(root, { pauseNote: "you are watching the timeline" });
    const until = Date.now() + 20 * 60 * 1000;
    let answered = null;
    while (Date.now() < until && !(signal && signal.aborted)) {
      const a = (await safe(() => review.answered(root), [])).find((x) => x.item.itemId === itemId);
      if (a) { answered = a; break; }
      await journal(root, { paused: true });   // fresh, so the supervisor does not call it a stall
      await new Promise((r) => setTimeout(r, 2000));
    }
    if (answered) await handleWatchAnswer(root, answered.item, answered.answer, runJob);
    else { await review.close(root, itemId, "withdrawn", "no answer: carried on"); await reply(root, "Watch timeline", "No answer for 20 minutes, so the run carried on."); }
  }
  await journal(root, { paused: false, pauseNote: null });
  await take();
}

async function handleWatchAnswer(root, item, answer, runJob) {
  const note = String(answer.note || "").trim();
  if (answer.choice === "fix" && note) {
    const r = await fixFromNote(root, note, runJob);
    await review.close(root, item.itemId, "handled", `fix: ${note}`);
    return { line: `Watch: "${note}" → ${r || "sent to the AI"}` };
  }
  await review.close(root, item.itemId, "handled", "looks good");
  if (item.context && item.context.inRun) await reply(root, "Watch timeline", "Carrying on.");
  return { line: `Watch: ${item.sequenceName || "timeline"} looks good` };
}

async function lastRun(root) {
  return safe(() => storage.readJson(d(root, "uiassist", "last-run.json")), null);
}

module.exports = { takeRequest, hasWork, serveWatch, takeFixes, saveFix, applyFix, applyPlaces, fixFromNote, betweenSteps,
                   handleWatchAnswer, sequencesOf, lastRun, reply };
