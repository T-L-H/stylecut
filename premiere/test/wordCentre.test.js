// A word shrunk to fit is moved back so its centre is where the editor's word was (its anchor is the text's origin,
// so Scale alone pulls it towards a corner).
require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const { _internal: { centreMove } } = require("../src/uiassist");

test("the move to the editor's centre follows the measured gain on each axis", () => {
  const ref = { x: 680, y: 220, width: 113, height: 111 };          // centre 736.5, 275.5
  const now = { x: 650, y: 250, width: 80, height: 40 };            // centre 690, 270
  const m = centreMove(ref, now, { x: 500, y: -250 });             // y axis runs the other way on screen
  assert.ok(Math.abs(m.dx - 46.5) < 1e-9 && Math.abs(m.dy - 5.5) < 1e-9);
  assert.ok(Math.abs(m.ux - 0.093) < 1e-9 && Math.abs(m.uy + 0.022) < 1e-9);
});

test("without a gain nothing is moved", () => {
  const m = centreMove({ x: 0, y: 0, width: 10, height: 10 }, { x: 5, y: 5, width: 10, height: 10 }, null);
  assert.strictEqual(m.ux, 0);
  assert.strictEqual(m.uy, 0);
});

const { _internal: { wordBoxOk, sameBox } } = require("../src/uiassist");

test("a word is measured only where it stands still and can be a word", () => {
  const m = { x: 644, y: 114, width: 177, height: 315 };
  assert.ok(wordBoxOk({ x: 680, y: 223, width: 113, height: 111 }, m));
  assert.ok(!wordBoxOk({ x: 644, y: 114, width: 177, height: 315 }, m));      // the whole picture (a blur)
  assert.ok(!wordBoxOk({ x: 462, y: 425, width: 46, height: 4 }, m));         // a strip at the edge
  assert.ok(sameBox({ x: 1, y: 2, width: 3, height: 4 }, { x: 2, y: 2, width: 3, height: 5 }));
  assert.ok(!sameBox({ x: 1, y: 2, width: 3, height: 4 }, { x: 9, y: 2, width: 3, height: 4 }));
});

test("a layer that shows nothing alone at every point of its time is not typed into, and is not a miss", async () => {
  const path = require("path"), fs = require("fs"), os = require("os");
  // settledFrame is internal; exercise it through its contract with a fake Bridge
  const { _internal: { settledFrame } } = require("../src/uiassist");
  const seq = { setPlayerPosition: async () => {}, setSelection: () => {} };
  const ask = async () => ({ status: "needs_user", detail: "no word visible alone in the Program Monitor", frontApp: "Adobe Premiere Pro 2027" });
  const r = await settledFrame(seq, { atSec: 2.49, endSec: 2.75 }, ask);
  assert.deepStrictEqual(r, { blank: true });
  const covered = async () => ({ status: "needs_user", detail: "no word visible alone", frontApp: "Claude" });
  assert.strictEqual(await settledFrame(seq, { atSec: 2.49, endSec: 2.75 }, covered), null);
});

test("the mask is made on the frame where the person fills most of the picture", async () => {
  const { _internal: { rankMaskFrames } } = require("../src/uiassist");
  rankMaskFrames.settleMs = 0;
  const at = [];
  const seq = { setPlayerPosition: async (t) => { at.push(t); } };
  // 6 looks: nothing, a small person, a big foreground object, a big person, a dark frame, a small object
  const answers = [
    { status: "done", subjectShare: 0 },
    { status: "done", subjectShare: 0.05, onPersonDetected: true },
    { status: "done", subjectShare: 0.15, onPersonDetected: false },
    { status: "done", subjectShare: 0.12, onPersonDetected: true },
    { status: "failed", detail: "cancelled" },
    { status: "done", subjectShare: 0.02, onPersonDetected: false },
  ];
  let i = 0;
  const r = await rankMaskFrames(seq, { atSec: 0, endSec: 10 }, async () => answers[i++]);
  assert.strictEqual(at.length, 6);
  assert.deepStrictEqual(r.map((f) => Math.round(f.t * 10) / 10), [5.5, 4, 2.5, 8.5]);
  assert.ok(r[0].person);
});
