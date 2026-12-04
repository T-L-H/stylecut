// "Footage check" (docs/PROTOCOL.md §4, kind footage_review). The backend job review_footage measures every take
// (focus, exposure, light, blur, shake, faces, framing, shot variety) and cuts a short clip per finding; the phone
// shows them and the creator answers "useful" / "not an issue for me". Advice only: nothing here rejects, re-rates,
// moves or edits a take, and the answers only change how findings are listed next time (backend footage_feedback).
const review = require("./review");
const { uuid } = require("./util");

function summaryLine(r) {
  const c = r.counts || {};
  if (!c.takes) return "No takes on this Mac to check yet";
  const parts = [`${c.takes} take${c.takes === 1 ? "" : "s"} checked`];
  parts.push(c.technical ? `${c.technical} technical finding${c.technical === 1 ? "" : "s"}` : "no technical findings");
  if (c.suggestion) parts.push(`${c.suggestion} suggestion${c.suggestion === 1 ? "" : "s"}`);
  return parts.join(" · ");
}

// runJob(name, params) → backend result. Returns { result, line, asked }.
async function askFootageReview(root, { productionDir, productionName, runJob, force = false }) {
  const r = await runJob("review_footage", { productionDir, mediaDir: review.paths(root).media, force });
  const line = summaryLine(r);
  if (!(r.entries || []).length) return { result: r, line, asked: false };
  await ask(root, r.entries, { productionDir, productionName, line });
  return { result: r, line, asked: true };
}

async function ask(root, entries, { productionDir, productionName, line }) {
  return review.ask(root, {
    itemId: uuid(), kind: "footage_review", title: `Footage check${productionName ? `: ${productionName}` : ""}`,
    detail: `${line}. Advice only: you choose your takes.`,
    entries, context: { for: "footage_review", productionDir },
  });
}

// One answered footage_review item → footage_feedback. Returns { line }.
async function handleFootageAnswer(root, item, answer, runJob) {
  const ctx = item.context || {};
  if (answer.choice !== "save" || !answer.verdicts) {
    await review.close(root, item.itemId, "handled", "skipped");
    return { line: "Footage check: skipped on the phone" };
  }
  const r = await runJob("footage_feedback", { productionDir: ctx.productionDir, verdicts: answer.verdicts });
  const vals = Object.values(answer.verdicts);
  const useful = vals.filter(Boolean).length;
  await review.close(root, item.itemId, "handled", `${useful} useful, ${vals.length - useful} not an issue`);
  return { line: `Footage check: ${useful} useful, ${vals.length - useful} not an issue (${r.recorded} saved)` };
}

module.exports = { askFootageReview, handleFootageAnswer, summaryLine };
