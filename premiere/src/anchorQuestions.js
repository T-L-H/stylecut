// "Are your cuts timed to the drums or to the beat?" (backend anchors.py; docs/EDIT_REPLICATION_OPTIONS.md §6).
// When the master can't tell, the backend renders the same part of a new song under each reading, next to the same
// part of the master ("What you did"), and the phone shows them (kind "compare"). Asking never blocks: songs are
// planned with the beat (what StyleCut did before) until the creator answers; the answer re-anchors every decision of
// that kind and "Make again" uses it. A note typed on the phone is kept as a tip for the AI layer.
const review = require("./review");
const storage = require("./storage");

const LABEL = { hit: "to the drums", beat: "to the beat" };

// One open question per kind at a time (item id anchor-<kind>). Returns the number of questions sent.
// premiere (optional): { build(plan) -> sequenceId, exportFull(sequenceId, name) -> path, masterSequenceId }. With it,
// each reading is made in Premiere as a preview sequence (named "… StyleCut preview (to the drums)") with every effect,
// text and transition, exported, and trimmed to the part that differs; without it (or if that fails) the backend draws
// quick rough cuts from the source files.
async function askAnchorQuestions(root, { productionDir, blueprintPath, songId, runJob, premiere = null }) {
  const q = await runJob("replication_questions", { productionDir });
  let sent = 0;
  for (const question of q.questions || []) {
    if (question.topic === "technique") {
      // "Use Black & White on the Close setup in new songs?" (backend transfer.py): the creator decides where
      // a technique they used goes in new songs; nothing is reused beyond the master's copy until they say so
      const tid = question.questionId;
      const prev = await review.readItem(root, tid);
      if (prev && prev.state === "open") continue;
      await review.ask(root, { itemId: tid, kind: "choose", focus: "monitor", title: question.text, detail: question.why,
                               options: question.options.map((o) => o.label),
                               context: { for: "technique", productionDir, key: question.key, options: question.options } });
      sent++;
      continue;
    }
    if (question.topic === "anchor_moves") {
      // "When a beat and one of your moves happen together…" (backend movement.py / anchors.py): a plain choice
      const mid = question.questionId;
      const prev = await review.readItem(root, mid);
      if (prev && prev.state === "open") continue;
      await review.ask(root, { itemId: mid, kind: "choose", focus: "monitor", title: question.text,
                               detail: `${question.why} Until you answer, they stay on the music.`,
                               options: question.options.map((o) => o.label),
                               context: { for: "anchor_rule", productionDir, kind: question.kind, songId, options: question.options } });
      sent++;
      continue;
    }
    const itemId = `anchor-${question.kind}`;
    const old = await review.readItem(root, itemId);
    if (old && old.state === "open") continue;
    let r = null;
    if (premiere) {
      try { r = await premierePreviews(root, { productionDir, blueprintPath, songId, kind: question.kind }, runJob, premiere); }
      catch (e) { r = null; console.warn("Premiere previews failed, using rough cuts:", e && e.message); }
    }
    if (!r) r = await runJob("anchor_previews", { productionDir, blueprintPath, songId, kind: question.kind,
                                                  mediaDir: review.paths(root).media });
    if (r.same) continue;   // both readings give the same edit in this song: nothing to ask yet
    const lean = question.aiLean && question.aiLean.lean !== "unclear"
      ? `Claude's reading (unconfirmed): ${LABEL[question.aiLean.lean]}. ${question.aiLean.reason}` : null;
    const detail = [`${question.why}`, lean, `${r.songName}, from ${Math.round(r.startSec)}s: ${r.differ} moment(s) differ.`,
      "Watch What you did, then pick the reading that matches it. You can add a note.", r.note, ...(r.warnings || [])]
      .filter(Boolean).join(" ");
    await review.ask(root, { itemId, kind: "compare", focus: "timeline", title: question.text, detail, entries: r.entries,
                             context: { for: "anchor_rule", productionDir, kind: question.kind, songId } });
    sent++;
  }
  return sent;
}

async function premierePreviews(root, ctx, runJob, premiere) {
  const r = await runJob("anchor_previews", { ...ctx, mediaDir: review.paths(root).media, plansOnly: true });
  if (r.same) return { same: true };
  const media = review.paths(root).media;
  const tag = `${ctx.songId.slice(0, 8)}-${ctx.kind}-${Math.round(r.startSec * 10)}`;
  const clips = [], entries = [];
  const masterFull = await premiere.exportFull(premiere.masterSequenceId, `anchor-master-full-${tag}.mp4`);
  clips.push({ src: masterFull, startSec: r.refStartSec + r.lead, durationSec: r.durationSec, name: `anchor-master-${tag}.mp4` });
  entries.push({ id: "master", kind: "What you did", title: "Your master edit, same part of the song", video: `anchor-master-${tag}.mp4`,
                 context: `Made in Premiere · ${Math.round(r.refStartSec)}s` });
  for (const rule of ["hit", "beat"]) {
    const plan = await storage.readJson(r.planPaths[rule]);
    const seqId = await premiere.build(plan);
    const full = await premiere.exportFull(seqId, `anchor-${rule}-full-${tag}.mp4`);
    clips.push({ src: full, startSec: r.startSec + r.lead, durationSec: r.durationSec, name: `anchor-${rule}-${tag}.mp4` });
    entries.push({ id: rule, kind: r.labels[rule][0], title: r.labels[rule][1], video: `anchor-${rule}-${tag}.mp4`,
                   context: `${r.songName} · made in Premiere (sequence “${plan.sequenceName}”) · ${Math.round(r.startSec)}s` });
  }
  const t = await runJob("trim_previews", { mediaDir: media, clips });
  if (Object.keys(t.failed || {}).length) throw new Error(`trimming failed: ${JSON.stringify(t.failed)}`);
  return { entries, songName: r.songName, startSec: r.startSec, differ: r.differ, same: false,
           note: "Made in Premiere: effects, text and transitions included.", warnings: [] };
}

async function handleAnchorAnswer(root, item, answer, runJob) {
  const ctx = item.context || {};
  const picked = answer.choice.startsWith("option:") ? answer.choice.slice(7) : null;
  const what = ctx.kind === "text" ? "Text" : "Cuts";
  if (ctx.options) {   // the moves question: options carry their rule id
    const opt = ctx.options.find((o) => o.label === picked || o.id === picked);
    if (!opt) {
      await review.close(root, item.itemId, "handled", "skipped");
      return { line: `${what}: moves question left for later` };
    }
    await runJob("set_anchor_rule", { productionDir: ctx.productionDir, kind: ctx.kind, rule: opt.id, note: answer.note || null });
    await review.close(root, item.itemId, "handled", `follows ${opt.label.toLowerCase()}`);
    return { line: `${what}: follow ${opt.label.toLowerCase()} where a beat and a move happen together, as you said on the phone. Make again to use it.`, rule: opt.id };
  }
  const rule = picked;
  if (!LABEL[rule]) {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: `${what}: timing question left for later` };
  }
  await runJob("set_anchor_rule", { productionDir: ctx.productionDir, kind: ctx.kind, rule, note: answer.note || null });
  await review.close(root, item.itemId, "handled", `timed ${LABEL[rule]}`);
  return { line: `${what}: timed ${LABEL[rule]}, as you said on the phone. Make again to use it.`, rule };
}

async function handleTechniqueAnswer(root, item, answer, runJob) {
  const ctx = item.context || {};
  const picked = answer.choice.startsWith("option:") ? answer.choice.slice(7) : null;
  const opt = (ctx.options || []).find((o) => o.label === picked || o.id === picked);
  if (!opt) {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: "Technique question left for later" };
  }
  const r = await runJob("set_technique_answer", { productionDir: ctx.productionDir, key: ctx.key, answer: opt.id, note: answer.note || null });
  await review.close(root, item.itemId, "handled", opt.label);
  return { line: `${r.name}: ${opt.label.toLowerCase()}, as you said on the phone. Make again to use it.` };
}

// "Which word gets the treatment?" for texts that show only some words of the sung line. Options: the master's
// position in the line and, when AI is set up, Claude's reading of the master's logic. Plans use the master's
// position until the creator picks.
async function askWordQuestions(root, { productionDir, blueprintPath, planPath, runJob }) {
  const r = await runJob("word_questions", { productionDir, blueprintPath, planPath });
  let sent = 0;
  for (const q of r.questions || []) {
    const itemId = `${q.questionId}-${q.songId}`.replace(/[^A-Za-z0-9_-]/g, "_");
    const old = await review.readItem(root, itemId);
    if (old && old.state === "open") continue;
    await review.ask(root, { itemId, kind: "choose", focus: "monitor", title: q.text, detail: q.why, options: q.options.map((o) => o.label),
                             context: { for: "word_choice", productionDir, songId: q.songId, slotId: q.slotId, options: q.options } });
    sent++;
  }
  return sent;
}

async function handleWordAnswer(root, item, answer, runJob) {
  const ctx = item.context || {};
  const label = answer.choice.startsWith("option:") ? answer.choice.slice(7) : null;
  const opt = (ctx.options || []).find((o) => o.label === label);
  if (!opt) {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: "Word choice: kept the same place in the line (skipped)" };
  }
  await runJob("set_word_choice", { productionDir: ctx.productionDir, songId: ctx.songId, slotId: ctx.slotId,
                                    wordStart: opt.wordStart, wordCount: opt.wordCount });
  if (answer.note) await runJob("add_tip", { productionDir: ctx.productionDir, topic: "words", note: answer.note });
  await review.close(root, item.itemId, "handled", `picked ${label}`);
  return { line: `Words: ${label.split(" (")[0]}, as you picked on the phone. Make again to use it.` };
}

module.exports = { askAnchorQuestions, handleAnchorAnswer, handleTechniqueAnswer, askWordQuestions, handleWordAnswer };
