// "Are your cuts timed to the drums or to the beat?" (backend anchors.py; docs/EDIT_REPLICATION_OPTIONS.md §6).
// When the master can't tell, the backend renders the same part of a new song under each reading, next to the same
// part of the master ("What you did"), and the phone shows them (kind "compare"). Asking never blocks: songs are
// planned with the beat (what StyleCut did before) until the creator answers; the answer re-anchors every decision of
// that kind and "Make again" uses it. A note typed on the phone is kept as a tip for the AI layer.
const review = require("./review");

const LABEL = { hit: "to the drums", beat: "to the beat" };

// One open question per kind at a time (item id anchor-<kind>). Returns the number of questions sent.
async function askAnchorQuestions(root, { productionDir, blueprintPath, songId, runJob }) {
  const q = await runJob("replication_questions", { productionDir });
  let sent = 0;
  for (const question of q.questions || []) {
    const itemId = `anchor-${question.kind}`;
    const old = await review.readItem(root, itemId);
    if (old && old.state === "open") continue;
    const r = await runJob("anchor_previews", { productionDir, blueprintPath, songId, kind: question.kind,
                                                mediaDir: review.paths(root).media });
    if (r.same) continue;   // both readings give the same edit in this song: nothing to ask yet
    const detail = [`${question.why}`, `${r.songName}, from ${Math.round(r.startSec)}s: ${r.differ} moment(s) differ.`,
      "Watch What you did, then pick the reading that matches it. You can add a note.", r.note, ...(r.warnings || [])].join(" ");
    await review.ask(root, { itemId, kind: "compare", title: question.text, detail, entries: r.entries,
                             context: { for: "anchor_rule", productionDir, kind: question.kind, songId } });
    sent++;
  }
  return sent;
}

async function handleAnchorAnswer(root, item, answer, runJob) {
  const ctx = item.context || {};
  const rule = answer.choice.startsWith("option:") ? answer.choice.slice(7) : null;
  const what = ctx.kind === "text" ? "Text" : "Cuts";
  if (!LABEL[rule]) {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: `${what}: timing question left for later` };
  }
  await runJob("set_anchor_rule", { productionDir: ctx.productionDir, kind: ctx.kind, rule, note: answer.note || null });
  await review.close(root, item.itemId, "handled", `timed ${LABEL[rule]}`);
  return { line: `${what}: timed ${LABEL[rule]}, as you said on the phone. Make again to use it.`, rule };
}

module.exports = { askAnchorQuestions, handleAnchorAnswer };
