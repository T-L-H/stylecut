// "What I learned" on the phone (docs/PROTOCOL.md §4, kind review_decisions). The master is exported once as a small
// preview (reading it only — export never changes a sequence), the backend cuts a few seconds around each decision,
// and, when a generated song exists, the same moment in that song, so the user sees what a decision would carry over
// before saying "my style" / "not my style". Answers are applied with the backend's approve_decision job; decisions
// the user has not answered yet come back in a new question with the same clips.
const P = require("./ppro");
const storage = require("./storage");
const review = require("./review");
const exporter = require("./exporter");
const { uuid } = require("./util");

// Exports `seq` as a preview into review/media once per key (the file name); returns the path or throws.
async function previewOf(root, seq, name, exportOpts = {}, runJob = null) {
  const path = storage.join(review.paths(root).media, name);
  if (await storage.exists(path)) return path;
  const r = await exporter.exportPreview(seq, path, { runJob, ...exportOpts });
  if (!r.ok) throw new Error(`preview export failed: ${r.reason}`);
  return r.path;
}

// runJob(name, params) → backend result. target: { sequenceId, songName, planPath } of one generated song, or null.
async function askDecisionReview(root, { productionDir, record, referenceSequenceId, target = null, runJob, exportOpts = {} }) {
  if (!record || !record.decisions.length) throw new Error("Nothing learned yet. Press “Learn my style” first.");
  const proj = await P.project();
  const master = await P.sequenceById(proj, referenceSequenceId);
  if (!master) throw new Error("The master sequence is not in this project.");
  const masterVideo = await previewOf(root, master, `master-${record.recordId}.mp4`, exportOpts, runJob);
  let t = null;
  if (target && target.sequenceId) {
    const seq = await P.sequenceById(proj, target.sequenceId);
    if (seq) t = { video: await previewOf(root, seq, `song-${target.sequenceId}.mp4`, exportOpts, runJob), songName: target.songName, planPath: target.planPath };
  }
  const r = await runJob("decision_previews", { productionDir, mediaDir: review.paths(root).media, masterVideo, target: t });
  return ask(root, r.entries, { productionDir, recordId: record.recordId, total: r.total });
}

async function ask(root, entries, { productionDir, recordId, total }) {
  const open = entries.filter((e) => e.approved == null).length;
  return review.ask(root, {
    itemId: uuid(), kind: "review_decisions", title: "What I learned from your master",
    detail: `${open} of ${total} decisions to review. Watch each one, then say whether it's your style.`,
    entries, context: { for: "review_decisions", productionDir, recordId },
  });
}

// One answered review_decisions item → approve_decision per verdict. Returns { line, changed }.
async function handleDecisionAnswer(root, item, answer, runJob) {
  const ctx = item.context || {};
  if (answer.choice !== "save" || !answer.verdicts) {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: "What I learned: skipped on the phone", changed: 0 };
  }
  let mine = 0, notMine = 0;
  for (const [decisionId, v] of Object.entries(answer.verdicts)) {
    await runJob("approve_decision", { productionDir: ctx.productionDir, decisionId, approved: Boolean(v) });
    if (v) mine += 1; else notMine += 1;
  }
  await review.close(root, item.itemId, "handled", `${mine} my style, ${notMine} not my style`);
  const rest = (item.entries || []).filter((e) => !(e.id in answer.verdicts) && e.approved == null);
  if (rest.length) await ask(root, rest, { productionDir: ctx.productionDir, recordId: ctx.recordId, total: (item.entries || []).length });
  return { line: `What I learned: ${mine} marked my style, ${notMine} not my style on the phone${rest.length ? ` · ${rest.length} still to review` : ""}`,
           changed: mine + notMine };
}

module.exports = { askDecisionReview, handleDecisionAnswer };
