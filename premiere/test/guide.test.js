// The panel's home screen steps (src/guide.js): one current step at a time, the right main button for each state.
const test = require("node:test");
const assert = require("node:assert");
const { steps } = require("../src/guide");
const { PAGES } = require("../src/tutorial");

const songs = [1, 2, 3].map((i) => ({ songId: `s${i}`, name: `Song ${i}` }));
const prod = { production: { productionId: "p" }, songs, angles: [{ angleId: "a" }], takes: [] };
const base = () => ({ prod, settings: { imported: { p: "x" } }, plans: [] });
const cur = (S) => steps(S).filter((s) => s.state === "current").map((s) => [s.id, s.primary && s.primary.action]);

test("no production: asks which production from the phone first", () => {
  const st = steps({ prod: null, settings: {}, plans: [], productions: [{ dir: "/x" }] })[0];
  assert.strictEqual(st.title, "Which production?");
  assert.ok(st.picker && st.state === "current" && !st.primary);
  assert.deepStrictEqual(st.secondary.map((b) => b.action), ["open"]);
  assert.match(steps({ prod: null, settings: {}, plans: [], productions: [] })[0].detail, /Nothing from your phone yet/);
});
test("an open production can be switched, and switching can be cancelled", () => {
  const S = { prod: { ...prod, production: { productionId: "p", name: "Shoot" } }, settings: { imported: { p: "x" } }, plans: [] };
  assert.ok(steps(S)[0].secondary.some((b) => b.action === "choose-production"));
  S.choosing = true;
  const st = steps(S)[0];
  assert.ok(st.picker && st.state === "current");
  assert.deepStrictEqual(st.secondary[0], { action: "choose-cancel", label: "Keep Shoot" });
});
test("production not imported: import first", () => {
  assert.deepStrictEqual(cur({ prod, settings: {}, plans: [] }), [["footage", "import"]]);
});
test("teach: master → record → reused → learn, and a running session offers stop", () => {
  const S = base();
  assert.deepStrictEqual(cur(S), [["teach", "set-reference"]]);
  S.reference = { sequenceName: "M", songId: "s1" };
  assert.deepStrictEqual(cur(S), [["teach", "ls-start"]]);
  assert.strictEqual(steps(S)[1].secondary[0].action, "ls-skip");
  S.reference.recordSkipped = true;
  assert.deepStrictEqual(cur(S), [["teach", "reuse-mark"]]);
  S.reference.reusedConfirmed = true;
  assert.deepStrictEqual(cur(S), [["teach", "analyze"]]);
  assert.strictEqual(steps(S)[1].secondary[0].action, "ls-start");
  S.session = { session: { sessionStatus: "recording" } };
  assert.deepStrictEqual(cur(S), [["teach", "ls-stop"]]);
});
test("replicate and approve count the other songs only", () => {
  const S = base();
  S.reference = { songId: "s1", reusedConfirmed: true };
  S.blueprint = { referenceSongId: "s1", referenceSequenceName: "M" };
  assert.deepStrictEqual(cur(S), [["replicate", "replicate-all"]]);
  assert.strictEqual(steps(S)[2].primary.label, "Make 2 songs");
  S.plans = [{ songId: "s2", result: { sequenceName: "A" } }, { songId: "s3", result: { sequenceName: "B" } }];
  assert.deepStrictEqual(cur(S), [["approve", "send-approval-all"]]);
  S.plans[0].approval = "Waiting on your phone";
  assert.strictEqual(steps(S)[3].primary.label, "Send 1 to phone");
  S.plans.forEach((p) => { p.approval = "Approved · exported"; });
  assert.deepStrictEqual(cur(S), []);
  assert.ok(steps(S).every((s) => s.state === "done"));
});
test("tutorial pages are short and complete", () => {
  assert.ok(PAGES.length >= 5);
  for (const p of PAGES) assert.ok(p.title && p.body && p.body.length < 400, p.title);
});
test("after learning, the teach step links to the decisions still to review", () => {
  const S = base();
  S.reference = { songId: "s1", reusedConfirmed: true };
  S.blueprint = { referenceSongId: "s1", referenceSequenceName: "M" };
  S.decisionRecord = { decisions: [{ approved: null }, { approved: true }, { approved: null }] };
  const link = steps(S)[1].secondary[0];
  assert.deepStrictEqual(link, { advanced: "decisions", label: "Review 2" });
  S.decisionRecord.decisions.forEach((d) => { d.approved = false; });
  assert.strictEqual(steps(S)[1].secondary[0].label, "What I learned");
});

test("step 1 offers a footage check once there are takes, and shows its last result", () => {
  const S = { prod: { ...prod, takes: [{ takeId: "t" }] }, settings: { imported: { p: "x" } }, plans: [] };
  assert.ok(steps(S)[0].secondary.some((b) => b.action === "check-footage" && b.label === "Check footage"));
  S.footageLine = "2 takes checked · no technical findings";
  assert.match(steps(S)[0].detail, /Footage check: 2 takes checked/);
  assert.strictEqual(steps(S)[0].secondary.find((b) => b.action === "check-footage").label, "Check footage again");
  assert.ok(!steps({ ...S, prod }).find((x) => x.id === "footage").secondary.some((b) => b.action === "check-footage"));
});
