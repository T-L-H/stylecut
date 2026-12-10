// Timing questions (src/anchorQuestions.js): drums or beat, with "What you did" next to both readings; the answer
// (and any note) goes to set_anchor_rule only. Asking twice while one is open sends nothing new.
require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const review = require("../src/review");
const { askAnchorQuestions, askWordQuestions } = require("../src/anchorQuestions");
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

test("word question: Claude's reading is one option, your pick goes to set_word_choice", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-wq-"));
  const calls = [];
  const options = [{ wordStart: 4, wordCount: 1, label: "“rain” (same place in the line as in your master)", source: "position" },
                   { wordStart: 3, wordCount: 1, label: "“pouring” (Claude's reading: the word on the snare)", source: "ai" }];
  const runJob = async (name, params) => {
    calls.push([name, params]);
    if (name === "word_questions") return { questions: [{ questionId: "words-s1", slotId: "s1", songId: "s2",
      text: "Which word gets “LIGHTS”'s treatment?", why: "…", options }] };
    if (name === "set_word_choice" || name === "add_tip") return {};
    throw new Error(`unexpected job ${name}`);
  };
  assert.strictEqual(await askWordQuestions(root, { productionDir: "/p", blueprintPath: "/b", planPath: "/plan.json", runJob }), 1);
  const item = await review.readItem(root, "words-s1-s2");
  assert.strictEqual(item.kind, "choose");
  assert.deepStrictEqual(item.options, options.map((o) => o.label));
  fs.mkdirSync(review.paths(root).answers, { recursive: true });
  fs.writeFileSync(path.join(review.paths(root).answers, "words-s1-s2.json"), JSON.stringify({ itemId: "words-s1-s2",
    choice: "option:" + options[1].label, note: "the snare word, always", answeredAt: "2026-12-09T06:00:00Z" }));
  const lines = await handleAnswers(root, { runJob });
  assert.deepStrictEqual(lines, ["Words: “pouring”, as you picked on the phone. Make again to use it."]);
  assert.deepStrictEqual(calls.find((c) => c[0] === "set_word_choice")[1],
    { productionDir: "/p", songId: "s2", slotId: "s1", wordStart: 3, wordCount: 1 });
  assert.ok(calls.some((c) => c[0] === "add_tip"));
});

test("previews made in Premiere: each reading built and exported, then trimmed to the part that differs", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-pp-"));
  const planDir = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-plans-"));
  const planPaths = {};
  for (const r of ["hit", "beat"]) {
    planPaths[r] = path.join(planDir, `${r}.json`);
    fs.writeFileSync(planPaths[r], JSON.stringify({ planId: r, sequenceName: `Song Two - StyleCut preview (${r})`, placements: [] }));
  }
  const calls = [];
  const runJob = async (name, params) => {
    calls.push([name, params]);
    if (name === "replication_questions") return { questions: [{ questionId: "anchor-cut", kind: "cut", text: "Drums or beat?", why: "…" }] };
    if (name === "anchor_previews") {
      assert.strictEqual(params.plansOnly, true);
      return { planPaths, labels: { hit: ["To the drums", "x"], beat: ["To the beat", "y"] }, songName: "Song Two",
               startSec: 12, refStartSec: 10, durationSec: 8, lead: 2, differ: 3, same: false };
    }
    if (name === "trim_previews") return { made: params.clips.map((c) => c.name), failed: {} };
    throw new Error(`unexpected job ${name}`);
  };
  const built = [], exported = [];
  const premiere = { masterSequenceId: "master-seq",
    build: async (plan) => { built.push(plan.sequenceName); return `seq-${plan.planId}`; },
    exportFull: async (id, name) => { exported.push(id); return `/tmp/${name}`; } };
  assert.strictEqual(await askAnchorQuestions(root, { productionDir: "/p", blueprintPath: "/b", songId: "s2-abcdefgh", runJob, premiere }), 1);
  assert.deepStrictEqual(built, ["Song Two - StyleCut preview (hit)", "Song Two - StyleCut preview (beat)"]);
  assert.deepStrictEqual(exported, ["master-seq", "seq-hit", "seq-beat"]);
  const trim = calls.find((c) => c[0] === "trim_previews")[1].clips;
  assert.deepStrictEqual(trim.map((c) => c.startSec), [12, 14, 14]);       // song time + the lead-in before the song
  const item = await review.readItem(root, "anchor-cut");
  assert.deepStrictEqual(item.entries.map((e) => e.id), ["master", "hit", "beat"]);
  assert.match(item.detail, /Made in Premiere/);

  // Premiere refuses: the same question still goes out, with rough cuts
  const root2 = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-pp2-"));
  const failing = { ...premiere, build: async () => { throw new Error("busy"); } };
  const run2 = async (name, params) => (name === "anchor_previews" && !params.plansOnly
    ? { same: false, differ: 1, startSec: 12, songName: "Song Two", note: "Rough cut.", entries: [{ id: "hit" }, { id: "beat" }] }
    : runJob(name, params));
  assert.strictEqual(await askAnchorQuestions(root2, { productionDir: "/p", blueprintPath: "/b", songId: "s2", runJob: run2, premiere: failing }), 1);
  assert.match((await review.readItem(root2, "anchor-cut")).detail, /Rough cut/);
});
