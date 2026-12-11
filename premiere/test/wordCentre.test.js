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

test("the run stops after the mask steps when a mask was not made or not moved onto Opacity (run 14)", () => {
  const { _internal: { maskPhaseMissing } } = require("../src/uiassist");
  const ok = { action: "object_mask", slotId: "a", maskMade: true, assignTo: "opacity", assigned: true };
  const notMade = { action: "object_mask", slotId: "b", maskMade: false, assignTo: "opacity" };
  const notMoved = { action: "object_mask", slotId: "c", maskMade: true, assignTo: "opacity", assigned: false };
  const noEffect = { action: "object_mask", slotId: "d", maskMade: true };
  const word = { action: "set_text", slotId: "w" };
  assert.deepStrictEqual(maskPhaseMissing([ok, noEffect, word]), []);
  assert.deepStrictEqual(maskPhaseMissing([ok, notMade, notMoved, word]).map((x) => x.slotId), ["b", "c"]);
});

test("a word blurred by its transition all but its last frames is measured just before its end", async () => {
  const { _internal: { settledFrame } } = require("../src/uiassist");
  let now = 0;
  const seq = { setPlayerPosition: async (t) => { now = t.seconds != null ? t.seconds : t; }, setSelection: () => {} };
  const u = { atSec: 1.9684, endSec: 2.3354 };
  const sharpFrom = u.endSec - 3 / 59.94;
  const box = { x: 680, y: 250, width: 110, height: 60 }, m = { x: 644, y: 114, width: 177, height: 315 };
  const ask = async () => (now >= sharpFrom
    ? { status: "done", boxBefore: box, monitor: m, frontApp: "Adobe Premiere Pro 2027" }
    : { status: "needs_user", detail: "no word visible alone in the Program Monitor", frontApp: "Adobe Premiere Pro 2027" });
  const r = await settledFrame(seq, u, ask);
  assert.ok(r && !r.blank && r.t >= sharpFrom, JSON.stringify(r));
});

test("a word replacing one that fills the frame's width fills it too, inside the picture and not too tall", () => {
  const { _internal: { wordFactor } } = require("../src/uiassist");
  const m = { x: 644, y: 114, width: 177, height: 315 };
  const suicide = { x: 644, y: 260, width: 174.5, height: 34.5 };
  const yeah = { x: 682, y: 260, width: 99.5, height: 34.5 };            // at SUICIDE's letter height: 57 % wide
  const f = wordFactor(suicide, yeah, m);
  assert.ok(Math.abs(yeah.width * f - 0.92 * 177) < 0.5, String(f));     // fills the width, with a margin
  // once its shape is known, a word run off one side while scaling is sized by its letter height
  const off = { x: 700, y: 250, width: 121, height: 70 };
  assert.ok(Math.abs(70 * wordFactor(suicide, off, m, 99.5 / 34.5) - 0.92 * 177 / (99.5 / 34.5)) < 1e-6);
  assert.strictEqual(wordFactor(suicide, off, m), 0.85);                 // shape not known yet: step down
  const i = { x: 720, y: 250, width: 10, height: 34.5 };                  // one narrow letter: capped in height
  assert.ok(Math.abs(i.height * wordFactor(suicide, i, m) - 0.36 * 315) < 0.5);
  assert.ok(Math.abs(i.height * wordFactor(suicide, i, m, 10 / 34.5) - 0.36 * 315) < 0.5);
  assert.strictEqual(wordFactor(suicide, { x: 644, y: 250, width: 177, height: 50 }, m), 0.85);   // cut off: step down
  const u = { x: 680, y: 223, width: 113, height: 111 };                  // not full width: keep the letter height
  assert.ok(Math.abs(wordFactor(u, { x: 700, y: 223, width: 40, height: 55.5 }, m) - 2) < 1e-9);
});

test("a word its transition covers entirely is measured on its last frame", async () => {
  const { _internal: { settledFrame } } = require("../src/uiassist");
  let now = 0, n = 0;
  const seq = { setPlayerPosition: async (t) => { now = t.seconds; }, setSelection: () => {} };
  const u = { atSec: 9.7419, endSec: 10.0255 };
  const m = { x: 644, y: 114, width: 177, height: 315 };
  // a blurred word: a plausible box that changes every frame, sharp enough only on the last frame
  const ask = async () => ({ status: "done", monitor: m, frontApp: "Adobe Premiere Pro 2027",
    boxBefore: { x: 650, y: 250 + (n++ % 2) * 6, width: 160, height: 50 + (now > u.endSec - 1 / 60 ? 0 : 8) } });
  const r = await settledFrame(seq, u, ask);
  assert.ok(r && r.lastFrame && r.t > u.endSec - 1.5 / 60, JSON.stringify(r));
});

test("a stop asked by the panel, the phone or the supervisor ends the run; an older stop does not (run 14)", async () => {
  const fs = require("fs"), os = require("os"), path = require("path");
  const { requestStop, _internal: { stopWatcher } } = require("../src/uiassist");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-stop-"));
  fs.mkdirSync(path.join(root, ".backend", "uiassist"), { recursive: true });
  const ctl = path.join(root, ".backend", "uiassist", "control.json");
  // a stop left over from an earlier run is ignored
  fs.writeFileSync(ctl, JSON.stringify({ skip: "abc", stop: true, stopAt: "2020-01-01T00:00:00.000Z" }));
  const sig = stopWatcher(root, new Date().toISOString(), null, 60000);
  await sig.check();
  assert.strictEqual(sig.aborted, false);
  await requestStop(root, "Stop pressed in the StyleCut panel", "the editor");
  await sig.check();
  sig.dispose();
  assert.strictEqual(sig.aborted, true);
  assert.match(sig.reason, /the editor: Stop pressed/);
  assert.strictEqual(JSON.parse(fs.readFileSync(ctl, "utf8")).skip, "abc");   // the supervisor's skip is kept
});

test("a stopped run is offered to carry on with only the steps it did not reach (run 17)", async () => {
  const fs = require("fs"), os = require("os"), path = require("path");
  const { unfinishedRun, prepareCarryOn } = require("../src/uiassist");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-carry-"));
  const ua = path.join(root, ".backend", "uiassist");
  fs.mkdirSync(ua, { recursive: true });
  const steps = [
    { action: "object_mask", status: "verified", maskMade: true },
    { action: "set_text", status: "unverified", detail: "typed, not readable" },
    { action: "set_text", status: "skipped", detail: "stopped (the editor: Stop pressed)" },
    { action: "set_text", status: "pending" },
  ];
  fs.writeFileSync(path.join(ua, "last-run.json"), JSON.stringify({ productionDir: "/p", songId: "s", planId: "pl",
    referenceSequenceId: "ref", state: "stopped", result: { uiAssist: steps } }));
  fs.writeFileSync(path.join(ua, "run.json"), JSON.stringify({ state: "cancelled" }));
  const u = await unfinishedRun(root, "/p");
  assert.strictEqual(u.left, 2);
  assert.strictEqual(await unfinishedRun(root, "/other"), null, "another production's run is not offered");
  prepareCarryOn(u.result);
  assert.deepStrictEqual(u.result.uiAssist.map((x) => x.status), ["verified", "unverified", "pending", "pending"]);
  fs.writeFileSync(path.join(ua, "run.json"), JSON.stringify({ state: "running" }));
  assert.strictEqual(await unfinishedRun(root, "/p"), null, "nothing to offer while a run is on");
});

test("a word that runs off a side is shrunk first, and a known shape sets a capped word's height (run 17)", () => {
  const { _internal: { wordFactor } } = require("../src/uiassist");
  const m = { x: 638, y: 107, width: 177, height: 315 };
  // AND: fills the width in the master, ran off the right side with a stale aspect
  const and = { x: 640, y: 250, width: 176, height: 71 };
  assert.strictEqual(wordFactor({ x: 640, y: 250, width: 174, height: 58 }, and, m, 1.6), 0.85);
  // YEAH in the slot of a tall narrow word: letter height would be far wider than the frame; with its aspect known
  // the word lands at the frame's 90 % cap in one step
  const ref = { x: 700, y: 200, width: 62, height: 111 }, yeah = { x: 660, y: 240, width: 100, height: 36 };
  const f = wordFactor(ref, yeah, m, 100 / 36);
  assert.ok(Math.abs(yeah.width * f - 0.9 * 177) < 1e-6);
});

test("a word that stops growing on screen (cropped) is caught; a normal scale counts (run 18)", () => {
  const { _internal: { responded } } = require("../src/uiassist");
  const a = { x: 0, y: 0, width: 80, height: 40 };
  assert.ok(responded(a, { x: 0, y: 0, width: 118, height: 59 }, 1.5), "grew as asked");
  assert.ok(!responded(a, { x: 0, y: 0, width: 82, height: 60 }, 1.5), "RATHER: taller but no wider (cropped)");
  assert.ok(!responded(a, { x: 0, y: 0, width: 80, height: 40 }, 1.4), "nothing changed");
  assert.ok(responded(a, { x: 0, y: 0, width: 79, height: 34 }, 0.85), "shrinking a cut-off word: the height counts");
});
