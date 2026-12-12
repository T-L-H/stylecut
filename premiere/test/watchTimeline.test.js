require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const review = require("../src/review");
const wt = require("../src/watchTimeline");

test("a typed fix marks only the named steps to be done again, never a mask already made", async () => {
  const result = { uiAssist: [
    { slotId: "w1", action: "set_text", atSec: 1.2, text: "COUCH", status: "verified" },
    { slotId: "w2", action: "set_text", atSec: 2.0, text: "RATHER", status: "verified" },
    { slotId: "m1", action: "object_mask", atSec: 0, status: "verified", maskImage: "/m.jpg" }] };
  const fx = { note: "COUCHES, and RATHER is cut off", actions: [
    { type: "retype_word", stepId: "S1", slotId: "w1", action: "set_text", atSec: 1.2, text: "COUCHES" },
    { type: "editor_size", stepId: "S2", slotId: "w2", action: "set_text", atSec: 2.0 },
    { type: "redo_step", stepId: "S3", slotId: "m1", action: "object_mask", atSec: 0 },
    { type: "move_places" }] };
  const r = wt.applyFix(result, fx);
  assert.deepStrictEqual(r.changed.map((u) => u.slotId), ["w1", "w2"]);
  assert.strictEqual(result.uiAssist[0].text, "COUCHES");
  assert.strictEqual(result.uiAssist[1].keepEditorSize, true);
  assert.deepStrictEqual(result.uiAssist.map((u) => u.status), ["pending", "pending", "verified"]);
  assert.ok(r.places);
});

test("between steps: fixes join the run's queue and a watch request pauses until the phone answers", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-watch-"));
  const done = { slotId: "w1", action: "set_text", atSec: 1.2, text: "COUCH", status: "verified" };
  const result = { uiAssist: [done, { slotId: "w2", action: "set_text", atSec: 2, text: "B", status: "pending" }] };
  const items = [result.uiAssist[1]];
  await wt.saveFix(root, { fixId: "f1", note: "COUCHES", reply: "Retyping.", actions: [
    { type: "retype_word", slotId: "w1", action: "set_text", atSec: 1.2, text: "COUCHES" }] });
  const jr = [];
  const journal = async (_r, x) => jr.push(x);
  await wt.betweenSteps(root, { proj: null, result, items, index: 0, signal: null, runJob: null, journal });
  assert.deepStrictEqual(items.map((u) => u.slotId), ["w2", "w1"]);   // the done word is queued again at the end
  assert.strictEqual(items[1].text, "COUCHES");
  assert.ok(!fs.existsSync(path.join(root, ".backend", "uiassist", "fixes", "f1.json")));
  const said = JSON.parse(fs.readFileSync(path.join(root, ".backend", "supervisor", "replies", "latest.json")));
  assert.match(said.reply, /Retyping\. Redoing: retype "COUCHES"/);
  assert.strictEqual(await wt.hasWork(root), false);
});

test("a watch answer: looks good closes it; a typed note goes to the AI and is saved as a fix", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-watch-"));
  const id = await review.ask(root, { itemId: "watch-r1", kind: "watch_progress", title: "t", context: { for: "watch", inRun: true } });
  const item = await review.readItem(root, id);
  const ok = await wt.handleWatchAnswer(root, item, { choice: "resume" }, null);
  assert.match(ok.line, /looks good/);
  const id2 = await review.ask(root, { itemId: "watch-r2", kind: "watch_progress", title: "t", context: { for: "watch" } });
  const runJob = async (name, p) => {
    assert.strictEqual(name, "fix_from_note");
    return { understood: true, reply: "Retyping COUCH as COUCHES.", actions: [{ type: "retype_word", slotId: "w1", action: "set_text", atSec: 1.2, text: "COUCHES" }], info: { songId: "s" } };
  };
  const out = await wt.handleWatchAnswer(root, await review.readItem(root, id2), { choice: "fix", note: "COUCH should be COUCHES" }, runJob);
  assert.match(out.line, /Retyping COUCH as COUCHES/);
  const fixes = await wt.takeFixes(root);
  assert.strictEqual(fixes.length, 1);
  assert.strictEqual(fixes[0].note, "COUCH should be COUCHES");
});
