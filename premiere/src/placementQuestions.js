// "Where do you want it?" on the phone (backend placements.py). For each new song StyleCut proposes where the
// creator's impacts go (the master's bar rule) and which sung words go on screen; the phone shows the song's timeline
// with the proposal and the creator taps where they want each impact (snapped to the beat on the Mac) or ticks and
// fixes the words. Answers are stored per song and used by the next Make; nothing new is added to the edit.
const review = require("./review");

// Returns the number of questions sent.
async function askPlacementQuestions(root, { productionDir, songId, planPath, runJob }) {
  const r = await runJob("placement_questions", { productionDir, songId, planPath, mediaDir: review.paths(root).media });
  let sent = 0;
  for (const q of r.questions || []) {
    const itemId = `place-${songId.slice(0, 8)}-${q.questionId}`.replace(/[^A-Za-z0-9_-]/g, "_");
    const old = await review.readItem(root, itemId);
    if (old && old.state === "open") continue;
    // answered before: the answer stands; "Decide later" (skipped) is asked again on the next Make
    if (old && old.state === "handled" && old.outcome !== "skipped") continue;
    await review.ask(root, {
      itemId, kind: "place_on_song", focus: "timeline", title: q.title, detail: q.detail, sequenceName: r.songName,
      timeline: { audio: r.audio, fromSec: r.fromSec, toSec: r.toSec, beats: r.beats || [], mode: q.mode,
                  marks: q.marks, snapOffsetSec: q.offsetSec || 0 },
      context: { for: "placement", productionDir, songId, key: q.key, mode: q.mode, offsetSec: q.offsetSec || 0,
                 label: q.title },
    });
    sent++;
  }
  return sent;
}

async function handlePlacementAnswer(root, item, answer, runJob) {
  const ctx = item.context || {};
  if (answer.choice === "skip") {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: `${ctx.label || "Placement"}: kept StyleCut's places (skipped)` };
  }
  if (ctx.mode === "words") {
    const words = answer.words || [];
    const r = await runJob("save_placement", { productionDir: ctx.productionDir, songId: ctx.songId, mode: "words", key: "words", words });
    await review.close(root, item.itemId, "handled", `${r.picked.length} words picked`);
    const lf = r.lyrics || {};
    const fixes = lf.fixed || lf.added ? ` Lyrics fixed: ${lf.fixed || 0} word(s) corrected, ${lf.added || 0} added.` : "";
    const like = await safeLike(root, ctx, runJob);
    return { line: `Words: ${r.picked.length} on screen, as you picked on the phone.${fixes} Make again to use them.${like}` };
  }
  const taps = answer.times || [];
  const r = await runJob("save_placement", { productionDir: ctx.productionDir, songId: ctx.songId, mode: "points", key: ctx.key,
                                             taps, offsetSec: ctx.offsetSec || 0, label: ctx.label });
  await review.close(root, item.itemId, "handled", `${r.times.length} places`);
  const at = r.times.map((t) => `${t.toFixed(2)}s`).join(", ") || "nowhere";
  const like = await safeLike(root, ctx, runJob);
  return { line: `${ctx.label || "Impact"} → ${at} (on the beat), as you tapped on the phone. Make again to use it.${like}` };
}

// "Like this?": after an answer, a rough sketch of this song with where the creator put things, next to the same
// sketch of their master (backend placement_preview). One open per song: a newer one replaces it.
async function askLikeThis(root, { productionDir, songId, key = null, reply = null }, runJob) {
  const r = await runJob("placement_preview", { productionDir, songId, key, mediaDir: review.paths(root).media });
  await review.withdrawWhere(root, (it) => it.kind === "like_this" && (it.context || {}).songId === songId, "a newer sketch replaced it");
  const itemId = `like-${songId.slice(0, 8)}-${Date.now()}`;
  const said = reply ? `${reply} ` : "";
  await review.ask(root, {
    itemId, kind: "like_this", focus: "monitor", sequenceName: r.songName,
    title: reply ? "Like this now?" : "Like this?",
    detail: `${said}A rough sketch of ${r.songName} with ${r.summary}, next to your edit drawn the same way ` +
            "(plain font: your masks, fonts and effects come from Premiere). Looks right, or say what to fix.",
    entries: r.entries,
    context: { for: "like_this", productionDir, songId, key },
  });
  return itemId;
}

async function safeLike(root, ctx, runJob) {
  try { await askLikeThis(root, { productionDir: ctx.productionDir, songId: ctx.songId, key: ctx.key }, runJob); return " A \"like this?\" sketch is on your phone."; }
  catch (e) { return ` (No sketch: ${e.message})`; }
}

// The answer to "like this?": approve keeps it; a fix note goes to the AI (placement_fix), which may only move the
// creator's impacts and choose or spell the words, then a new sketch is asked; without the AI, or a note it cannot
// turn into places, the "where do you want it?" questions open again with the note on them.
async function handleLikeThisAnswer(root, item, answer, runJob) {
  const ctx = item.context || {};
  if (answer.choice === "approve") {
    await review.close(root, item.itemId, "handled", "approved");
    return { line: `Like this: approved on the phone. Make again to build it in Premiere.` };
  }
  if (answer.choice !== "fix" || !String(answer.note || "").trim()) {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: "Like this: decided later." };
  }
  const note = String(answer.note).trim();
  const f = await runJob("placement_fix", { productionDir: ctx.productionDir, songId: ctx.songId, note });
  await review.close(root, item.itemId, "handled", f.understood ? `fixed: ${f.changed.join(", ")}` : "reopened");
  if (f.understood && (f.changed || []).length) {
    await askLikeThis(root, { productionDir: ctx.productionDir, songId: ctx.songId, key: ctx.key, reply: f.reply || "Changed." }, runJob);
    return { line: `Like this: "${note}" → ${f.reply || "changed"} (${f.changed.join(", ")}). A new sketch is on your phone.` };
  }
  const n = await reopenPlacements(root, ctx.songId, note, f.reply);
  return { line: `Like this: "${note}" — ${String(f.reply || "I could not change it myself").replace(/\.+$/, "")}. ${n} "where do you want it?" question(s) are open again on your phone.` };
}

async function reopenPlacements(root, songId, note, reply) {
  let n = 0;
  for (const f of await require("./storage").list(review.paths(root).items)) {
    const id = String(f).replace(/\.json$/, "");
    if (!id.startsWith(`place-${songId.slice(0, 8)}-`)) continue;
    const it = await review.readItem(root, id);
    if (!it || it.kind !== "place_on_song" || it.state === "open") continue;
    const base = String(it.detail || "").replace(/^You said: .*?\n\n/s, "");
    await review.ask(root, { ...it, detail: `You said: "${note}"${reply ? ` — ${reply}` : ""}\n\n${base}` });
    n++;
  }
  return n;
}

module.exports = { askPlacementQuestions, handlePlacementAnswer, askLikeThis, handleLikeThisAnswer };
