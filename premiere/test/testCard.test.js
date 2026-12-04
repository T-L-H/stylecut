// The guided test's step card in the panel: finds the open step, answers it like the phone does.
// Run: cd premiere && npm test
require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const fs = require("fs");
const os = require("os");
const card = require("../src/testCard");

const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-testcard-"));
const items = path.join(root, ".backend", "review", "items");
const answers = path.join(root, ".backend", "review", "answers");
fs.mkdirSync(items, { recursive: true });
fs.mkdirSync(answers, { recursive: true });
const put = (id, extra) => fs.writeFileSync(path.join(items, `${id}.json`), JSON.stringify({
  itemId: id, kind: "confirm", title: `Step ${id}`, detail: "Do <this>", state: "open",
  createdAt: "2026-12-04T10:00:00Z", context: { for: "walkthrough" }, ...extra }));

test("shows only the open, unanswered test step, newest first", async () => {
  put("e2e-a", { createdAt: "2026-12-04T10:00:00Z" });
  put("e2e-b", { createdAt: "2026-12-04T10:05:00Z" });
  put("e2e-old", { state: "handled", createdAt: "2026-12-04T11:00:00Z" });
  put("other", { context: { for: "watch_edit" }, createdAt: "2026-12-04T12:00:00Z" });
  assert.strictEqual((await card.current(root)).itemId, "e2e-b");
  fs.writeFileSync(path.join(answers, "e2e-b.json"), "{}");          // the phone answered it
  assert.strictEqual((await card.current(root)).itemId, "e2e-a");
});

test("answers in the phone's format", async () => {
  await card.answer(root, "e2e-a", "reject", "  the bins were unsorted ");
  const a = JSON.parse(fs.readFileSync(path.join(answers, "e2e-a.json"), "utf8"));
  assert.strictEqual(a.itemId, "e2e-a");
  assert.strictEqual(a.choice, "reject");
  assert.strictEqual(a.note, "the bins were unsorted");
  assert.match(a.answeredAt, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/);
  assert.strictEqual(await card.current(root), null);
});

test("the card escapes the step text and has the three answers", () => {
  const h = card.html({ itemId: "x", title: "8 · Into <Premiere>", detail: "a & b" });
  assert.ok(h.includes("8 · Into &lt;Premiere&gt;") && h.includes("a &amp; b"));
  for (const c of ["approve", "reject", "skip", "hide"]) assert.ok(h.includes(`data-test="${c}"`));
  assert.ok(card.html({ itemId: "x", title: "t" }, true).includes('data-test="show"'));
  assert.strictEqual(card.html(null), "");
});
