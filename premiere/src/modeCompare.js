// Strict or Adaptive? (docs/PROTOCOL.md §4, kind "compare"). The backend plans one song both ways and renders a rough
// cut of the same part of it for each (backend draft.py: cuts and camera setups only, from the source files; Premiere
// is not used and nothing is saved). The phone plays both; the answer only sets which mode "Make N songs" uses.
const review = require("./review");
const { uuid } = require("./util");

const LABEL = { adaptive: "Adaptive", strict: "Strict" };

async function askModeCompare(root, { productionDir, blueprintPath, songId, runJob }) {
  const r = await runJob("mode_previews", { productionDir, blueprintPath, songId, mediaDir: review.paths(root).media });
  const detail = [`${r.songName}, ${r.where}.`,
    r.same ? "Both modes give the same cuts here; pick either." : "Watch both, then pick the one that feels like you.",
    r.note, ...(r.warnings || [])].join(" ");
  await review.ask(root, {
    itemId: uuid(), kind: "compare", title: "Strict or Adaptive?", detail, entries: r.entries,
    context: { for: "compare_modes", productionDir, songId },
  });
  return r;
}

// Returns { line, mode } (mode null when skipped).
async function handleModeAnswer(root, item, answer) {
  const mode = answer.choice.startsWith("option:") ? answer.choice.slice(7) : null;
  if (!LABEL[mode]) {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: "Mode: decide later (skipped on the phone)", mode: null };
  }
  await review.close(root, item.itemId, "handled", `chose ${mode}`);
  return { line: `Mode: ${LABEL[mode]} chosen on the phone`, mode };
}

module.exports = { askModeCompare, handleModeAnswer };
