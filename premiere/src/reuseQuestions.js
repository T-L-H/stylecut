// "Use this clip again?" on the phone (backend reuse_questions / placements.reuse_*). For each video clip the master
// uses that is not from the shoot (a Snapchat clip, b-roll, a sting), the creator says per song: the same clip, this
// song's own footage there (in sync with the song), or leave it out. Answers apply on the next Make; nothing new is
// added to the edit.
const review = require("./review");

// Returns the number of questions sent.
async function askReuseQuestions(root, { productionDir, songId, runJob }) {
  const r = await runJob("reuse_questions", { productionDir, songId, mediaDir: review.paths(root).media });
  let sent = 0;
  for (const q of r.questions || []) {
    const itemId = `reuse-${songId.slice(0, 8)}-${q.slotId}`.replace(/[^A-Za-z0-9_-]/g, "_");
    const old = await review.readItem(root, itemId);
    if (old && old.state === "open") continue;
    if (old && old.state === "handled" && old.outcome !== "skipped") continue;   // answered: it stands
    if (q.current) continue;                                                       // answered before (any device)
    await review.ask(root, {
      itemId, kind: "choose", focus: "monitor", title: q.title, detail: q.detail, sequenceName: r.songName,
      video: q.video || null, options: q.options.map((o) => o.label),
      context: { for: "clip_reuse", productionDir, songId, slotId: q.slotId, options: q.options, name: q.title },
    });
    sent++;
  }
  return sent;
}

async function handleReuseAnswer(root, item, answer, runJob) {
  const ctx = item.context || {};
  const label = String(answer.choice || "").startsWith("option:") ? answer.choice.slice(7) : null;
  const opt = (ctx.options || []).find((o) => o.label === label);
  if (!opt) {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: `${ctx.name || "Clip"}: decided later (it is reused as it is for now).` };
  }
  await runJob("save_reuse", { productionDir: ctx.productionDir, songId: ctx.songId, slotId: ctx.slotId, choice: opt.choice,
                               takeId: opt.takeId || null, name: ctx.name || null });
  await review.close(root, item.itemId, "handled", opt.choice);
  return { line: `${ctx.name || "Clip"} → ${opt.label}, as you chose on the phone. Make again to use it.` };
}

module.exports = { askReuseQuestions, handleReuseAnswer };
