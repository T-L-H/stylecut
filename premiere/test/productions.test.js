// Step 1's list of the phone's productions (src/productions.js).
const test = require("node:test");
const assert = require("node:assert");
const { rows } = require("../src/productions");

const doc = (name, updatedAt, n = {}) => ({ production: { name, updatedAt },
  songs: Array(n.songs || 0).fill({}), angles: Array(n.angles || 0).fill({}), takes: Array(n.takes || 0).fill({}),
  assets: Array(n.broll || 0).fill({ category: "broll" }) });

test("newest first, empty ones left out, counts in words", () => {
  const r = rows([
    { dir: "/a", doc: doc("Old", "2026-12-01T10:00:00Z", { songs: 2, angles: 2, takes: 4 }) },
    { dir: "/b", doc: doc("Empty", "2026-12-04T10:00:00Z") },
    { dir: "/c", doc: doc("New", "2026-12-03T10:00:00Z", { songs: 1, angles: 1, takes: 1, broll: 2 }) },
    { dir: "/d", doc: null },
  ]);
  assert.deepStrictEqual(r.map((x) => x.name), ["New", "Old"]);
  assert.strictEqual(r[0].detail, "1 song · 1 camera angle · 1 take · 2 b-roll");
  assert.strictEqual(r[1].detail, "2 songs · 2 camera angles · 4 takes");
  assert.ok(r[0].when.startsWith("Dec 3"));
});
test("same-named productions are flagged so the date tells them apart", () => {
  const r = rows([{ dir: "/a", doc: doc("iPhone Test", "2026-12-03T10:00:00Z", { songs: 2 }) },
                  { dir: "/b", doc: doc("iPhone Test", "2026-12-04T10:00:00Z", { songs: 2 }) }]);
  assert.ok(r.every((x) => x.duplicateName));
  assert.strictEqual(r[0].dir, "/b");
});
