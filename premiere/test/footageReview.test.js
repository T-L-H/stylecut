// Footage check (src/footageReview.js): the panel asks the phone with the backend's findings, and the phone's answers
// go to footage_feedback only. Nothing else is touched.
require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const review = require("../src/review");
const { askFootageReview, handleFootageAnswer, summaryLine } = require("../src/footageReview");
const { handleAnswers } = require("../src/uiassist");

const entries = [{ id: "t1:soft_focus:3.2", kind: "Focus · Technical", title: "Soft focus 0:03.2–0:06.0", video: "fr-a.mp4" },
                 { id: "s1:same_shot_size", kind: "Shot variety · Suggestion", title: "Every angle is a medium shot" }];

test("check → phone question → answers become feedback only", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-fr-"));
  const calls = [];
  const runJob = async (name, params) => {
    calls.push([name, params]);
    if (name === "review_footage") return { counts: { takes: 2, technical: 1, suggestion: 1 }, entries };
    if (name === "footage_feedback") return { recorded: Object.keys(params.verdicts).length };
    throw new Error(`unexpected job ${name}`);
  };
  const r = await askFootageReview(root, { productionDir: "/p", productionName: "Shoot", runJob });
  assert.strictEqual(r.line, "2 takes checked · 1 technical finding · 1 suggestion");
  assert.ok(r.asked);
  assert.strictEqual(calls[0][1].mediaDir, review.paths(root).media);
  const [file] = fs.readdirSync(review.paths(root).items);
  const item = JSON.parse(fs.readFileSync(path.join(review.paths(root).items, file), "utf-8"));
  assert.strictEqual(item.kind, "footage_review");
  assert.strictEqual(item.title, "Footage check: Shoot");
  assert.deepStrictEqual(item.entries, entries);
  assert.match(item.detail, /Advice only/);

  // the phone answers (as the Bridge writes it); handleAnswers routes it here
  fs.mkdirSync(review.paths(root).answers, { recursive: true });
  fs.writeFileSync(path.join(review.paths(root).answers, file), JSON.stringify({ itemId: item.itemId, choice: "save",
    answeredAt: "2026-12-04T06:00:00Z", verdicts: { "t1:soft_focus:3.2": true, "s1:same_shot_size": false } }));
  const lines = await handleAnswers(root, { runJob });
  assert.deepStrictEqual(lines, ["Footage check: 1 useful, 1 not an issue (2 saved)"]);
  assert.deepStrictEqual(calls.map((c) => c[0]), ["review_footage", "footage_feedback"]);
  assert.strictEqual((await review.readItem(root, item.itemId)).state, "handled");
});

test("nothing to show: no phone question; skip is just closed", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-fr-"));
  const r = await askFootageReview(root, { productionDir: "/p", runJob: async () => ({ counts: { takes: 0 }, entries: [] }) });
  assert.strictEqual(r.asked, false);
  assert.strictEqual(r.line, "No takes on this Mac to check yet");
  assert.strictEqual(summaryLine({ counts: { takes: 1, technical: 0 } }), "1 take checked · no technical findings");
  const id = await review.ask(root, { kind: "footage_review", title: "x", context: { for: "footage_review" } });
  const out = await handleFootageAnswer(root, { itemId: id, context: {} }, { choice: "skip" }, async () => { throw new Error("no job on skip"); });
  assert.strictEqual(out.line, "Footage check: skipped on the phone");
});
