// Timing questions (src/anchorQuestions.js): drums or beat, with "What you did" next to both readings; the answer
// (and any note) goes to set_anchor_rule only. Asking twice while one is open sends nothing new.
require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const review = require("../src/review");
const { askAnchorQuestions } = require("../src/anchorQuestions");
const { handleAnswers } = require("../src/uiassist");

test("question with previews -> answer re-anchors the cuts and keeps the tip", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-aq-"));
  const calls = [];
  const runJob = async (name, params) => {
    calls.push([name, params]);
    if (name === "replication_questions") return { questions: [{ questionId: "anchor-cut", kind: "cut",
      text: "Are your cuts timed to the drums or to the beat?", why: "In your master: 0 on a drum hit between beats." }] };
    if (name === "anchor_previews") return { same: false, differ: 3, startSec: 12, songName: "Song Two", note: "Rough cut.",
      entries: [{ id: "master", kind: "What you did" }, { id: "hit", kind: "To the drums" }, { id: "beat", kind: "To the beat" }] };
    if (name === "set_anchor_rule") return { kind: params.kind, rule: params.rule };
    throw new Error(`unexpected job ${name}`);
  };
  const opts = { productionDir: "/p", blueprintPath: "/p/bp.json", songId: "s2", runJob };
  assert.strictEqual(await askAnchorQuestions(root, opts), 1);
  assert.strictEqual(await askAnchorQuestions(root, opts), 0);          // still open: not sent again
  const item = await review.readItem(root, "anchor-cut");
  assert.strictEqual(item.kind, "compare");
  assert.deepStrictEqual(item.entries.map((e) => e.id), ["master", "hit", "beat"]);
  fs.mkdirSync(review.paths(root).answers, { recursive: true });
  fs.writeFileSync(path.join(review.paths(root).answers, "anchor-cut.json"), JSON.stringify({ itemId: "anchor-cut",
    choice: "option:hit", note: "always on the snare", answeredAt: "2026-12-09T06:00:00Z" }));
  const lines = await handleAnswers(root, { runJob });
  assert.deepStrictEqual(lines, ["Cuts: timed to the drums, as you said on the phone. Make again to use it."]);
  const set = calls.find((c) => c[0] === "set_anchor_rule")[1];
  assert.deepStrictEqual(set, { productionDir: "/p", kind: "cut", rule: "hit", note: "always on the snare" });
  assert.strictEqual((await review.readItem(root, "anchor-cut")).state, "handled");
});
