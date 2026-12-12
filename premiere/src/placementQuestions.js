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
    return { line: `Words: ${r.picked.length} on screen, as you picked on the phone.${fixes} Make again to use them.` };
  }
  const taps = answer.times || [];
  const r = await runJob("save_placement", { productionDir: ctx.productionDir, songId: ctx.songId, mode: "points", key: ctx.key,
                                             taps, offsetSec: ctx.offsetSec || 0, label: ctx.label });
  await review.close(root, item.itemId, "handled", `${r.times.length} places`);
  const at = r.times.map((t) => `${t.toFixed(2)}s`).join(", ") || "nowhere";
  return { line: `${ctx.label || "Impact"} → ${at} (on the beat), as you tapped on the phone. Make again to use it.` };
}

module.exports = { askPlacementQuestions, handlePlacementAnswer };
