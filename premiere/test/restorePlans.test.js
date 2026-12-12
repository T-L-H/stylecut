// src/restorePlans.js: made songs and their approvals come back after the panel reloads (live Full Test, 2026-12-12).
const test = require("node:test");
const assert = require("node:assert");
const { restorePlans, approvalLine } = require("../src/restorePlans");

const plans = { p1: { planId: "p1", targetSongId: "s2" }, p2: { planId: "p2", targetSongId: "s2" }, pe: { planId: "pe", empty: true } };
const gen = [
  { planId: "p1", targetSongId: "s2", sequenceId: "old", sequenceName: "dance - StyleCut", createdAt: "2026-12-12T11:05:00Z" },
  { planId: "p2", targetSongId: "s2", sequenceId: "new", sequenceName: "dance - StyleCut 2", createdAt: "2026-12-12T11:09:00Z",
    result: { uiAssist: [{ action: "set_speed" }] } },
  { planId: "pe", targetSongId: "s3", sequenceId: "x", createdAt: "2026-12-12T11:09:00Z" },
];

test("the newest build per song comes back, empty plans don't", () => {
  const r = restorePlans(gen, plans, []);
  assert.strictEqual(r.length, 1);
  assert.strictEqual(r[0].songId, "s2");
  assert.strictEqual(r[0].result.sequenceId, "new");
  assert.deepStrictEqual(r[0].result.uiAssist, [{ action: "set_speed" }]);
  assert.deepStrictEqual(r[0].result.failed, []);
  assert.strictEqual(r[0].approval, undefined);
});

test("approval state is read from the phone's watch_edit question", () => {
  const q = (state, outcome, at = "2026-12-12T11:12:00Z") => ({ kind: "watch_edit", state, outcome, createdAt: at, context: { sequenceId: "new" } });
  assert.strictEqual(approvalLine([q("open")], "new"), "Waiting on your phone");
  assert.strictEqual(approvalLine([q("handled", "exported: /x.mp4")], "new"), "Approved · exported");
  assert.strictEqual(approvalLine([q("handled", "changes requested: tighter cuts")], "new"), "Needs changes: tighter cuts");
  assert.strictEqual(approvalLine([q("handled", "exported: /a"), q("open", null, "2026-12-12T11:20:00Z")], "new"), "Waiting on your phone");
  assert.strictEqual(approvalLine([q("open")], "other"), null);
  assert.strictEqual(restorePlans(gen, plans, [q("handled", "exported: /x.mp4")])[0].approval, "Approved · exported");
});
