// Watch-and-approve loop (docs/PROTOCOL.md §4): a generated sequence is exported as a small preview, sent to the
// phone as a watch_edit question, and only an "Approve export" answer exports it for real (Match Source H.264) into
// "<production>/Exports/". "Needs changes" keeps the note as feedback for the panel (and later learning); nothing in
// Premiere is changed by an answer. Reference sequences are never exported from here.
const P = require("./ppro");
const storage = require("./storage");
const review = require("./review");
const exporter = require("./exporter");
const { uuid } = require("./util");

// Asks the phone to watch `sequenceId`. Returns { itemId, preview } or throws with the reason.
async function askForApproval(root, { sequenceId, productionDir, songName = null, referenceSequenceIds = [], previewPreset = null, exportOpts = {}, runJob = null, detail = null }) {
  if (referenceSequenceIds.includes(sequenceId)) throw new Error("Refusing: that is a reference sequence");
  const proj = await P.project();
  const seq = await P.sequenceById(proj, sequenceId);
  if (!seq) throw new Error("sequence not found");
  const itemId = uuid();
  const name = `preview-${itemId}.mp4`;
  const r = await exporter.exportPreview(seq, storage.join(review.paths(root).media, name), { presetPath: previewPreset, runJob, ...exportOpts });
  if (!r.ok) throw new Error(`preview export failed: ${r.reason}`);
  const video = r.path.slice(r.path.lastIndexOf("/") + 1);
  await review.ask(root, {
    itemId, kind: "watch_edit", title: `Watch ${songName || seq.name}`,
    detail: detail || "Approve to export it to the production's Exports folder, or say what should change.",
    sequenceName: seq.name, video,
    context: { for: "watch_edit", sequenceId, sequenceName: seq.name, productionDir, referenceSequenceIds, previewBytes: r.bytes },
  });
  return { itemId, preview: r };
}

// Acts on one answered watch_edit item. Returns a line for the panel.
async function handleWatchAnswer(root, item, answer, { finalPreset = null, exportOpts = {}, runJob = null } = {}) {
  const ctx = item.context || {};
  const what = ctx.sequenceName || item.title;
  if (answer.choice === "changes") {
    await storage.appendJsonLine(storage.join(root, ".backend", "review", "feedback.jsonl"), {
      at: new Date().toISOString(), itemId: item.itemId, sequenceId: ctx.sequenceId, sequenceName: ctx.sequenceName,
      productionDir: ctx.productionDir, note: answer.note || "", source: "phone" });
    await review.close(root, item.itemId, "handled", `changes requested: ${answer.note || ""}`);
    return `${what}: changes requested on the phone — “${answer.note || ""}”`;
  }
  if (answer.choice !== "approve") {
    await review.close(root, item.itemId, "handled", answer.choice);
    return `${what}: ${answer.choice}`;
  }
  if ((ctx.referenceSequenceIds || []).includes(ctx.sequenceId)) {
    await review.close(root, item.itemId, "handled", "refused: reference sequence");
    return `${what}: not exported (reference sequence)`;
  }
  const proj = await P.project();
  const seq = await P.sequenceById(proj, ctx.sequenceId);
  if (!seq) { await review.close(root, item.itemId, "handled", "failed: sequence not found"); return `${what}: sequence not found — not exported`; }
  const dir = storage.join(ctx.productionDir || storage.join(root, "Productions", "Unsorted"), "Exports");
  await storage.mkdirp(dir);
  const out = await exporter.freePath(dir, seq.name);
  const r = await exporter.exportSequence(seq, out, "final", { presetPath: finalPreset, isReady: exporter.readyVia(runJob), ...exportOpts });
  if (!r.ok) { await review.close(root, item.itemId, "handled", `export failed: ${r.reason}`); return `${what}: approved, but the export failed (${r.reason})`; }
  await review.close(root, item.itemId, "handled", `exported: ${r.path}`);
  return `${what}: approved on the phone — exported to ${r.path}`;
}

module.exports = { askForApproval, handleWatchAnswer };
