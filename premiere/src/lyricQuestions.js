// Lyrics without typing them in: StyleCut transcribes each song on the Mac (Whisper on the separated vocals, backend
// transcribe_song), and every line it is unsure of goes to the phone as "Is this what you sing?" (kind fix_text): the
// creator hears the line, sees what StyleCut heard, and either confirms it or types the right words. Only the part of
// the song an edit uses is asked about. Nothing waits for the answers; "Make again" uses them.
const review = require("./review");

// Returns { transcribed: bool, sent: number }.
async function askLyricQuestions(root, { productionDir, songId, runJob, fromSec = 0, toSec = null }) {
  let transcribed = false;
  try {
    const t = await runJob("transcribe_song", { productionDir, songId });
    transcribed = !t.kept;
  } catch (e) {
    return { transcribed: false, sent: 0, error: e.message };
  }
  const r = await runJob("lyric_questions", { productionDir, songId, mediaDir: review.paths(root).media, fromSec, toSec });
  let sent = 0;
  for (const q of r.questions || []) {
    const itemId = `lyric-${songId.slice(0, 8)}-${Math.round(q.startSec * 10)}`;
    const old = await review.readItem(root, itemId);
    if (old && old.state === "open") continue;
    const unsure = (q.unsureWords || []).length ? ` I'm least sure of: ${q.unsureWords.map((w) => `“${w}”`).join(", ")}.` : "";
    await review.ask(root, {
      itemId, kind: "fix_text", focus: "monitor", title: "Is this what you sing?", sequenceName: r.songName || null,
      video: q.video || undefined, options: [q.text],
      detail: `${r.songName}, at ${q.startSec.toFixed(1)}s. Listen, then fix the words if I heard them wrong.${unsure}`,
      context: { for: "lyric_fix", productionDir, songId, index: q.index, heard: q.text },
    });
    sent++;
  }
  return { transcribed, sent };
}

async function handleLyricAnswer(root, item, answer, runJob) {
  const ctx = item.context || {};
  if (answer.choice === "skip") {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: "Lyrics: kept what I heard (skipped)" };
  }
  const text = answer.choice === "fix" ? (answer.note || "").trim() : ctx.heard;
  if (!text) throw new Error("no words were typed");
  await runJob("fix_lyric_line", { productionDir: ctx.productionDir, songId: ctx.songId, index: ctx.index, text, expectText: ctx.heard });
  await review.close(root, item.itemId, "handled", answer.choice === "fix" ? `fixed: ${text}` : "confirmed");
  return { line: answer.choice === "fix" ? `Lyrics fixed: “${text}”. Make again to use it.` : `Lyrics confirmed: “${text}”` };
}

module.exports = { askLyricQuestions, handleLyricAnswer };
