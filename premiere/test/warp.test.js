// Keyframe time-warp (backend anchors.time_warp): keyframes follow the beats inside a clip.
const { fake } = require("./shims"); // eslint-disable-line no-unused-vars
const test = require("node:test");
const assert = require("node:assert");
const { warpOffset } = require("../src/generator");

test("without a warp, keyframes scale evenly", () => {
  assert.strictEqual(warpOffset(2, null, 1.5), 3);
});

test("a keyframe on the master's 2nd beat lands on this song's 2nd beat", () => {
  // master beats 0.5 s apart; target's first beat comes late (0.6 s), then 0.4 s apart
  const warp = [[0, 0], [0.5, 0.6], [1.0, 1.0], [1.5, 1.4], [2.0, 1.8]];
  assert.ok(Math.abs(warpOffset(0.5, warp, 0.9) - 0.6) < 1e-9);
  assert.ok(Math.abs(warpOffset(1.25, warp, 0.9) - 1.2) < 1e-9);
  assert.ok(Math.abs(warpOffset(2.5, warp, 0.9) - (1.8 + 0.5 * 0.9)) < 1e-9);   // past the end: even scaling
});
