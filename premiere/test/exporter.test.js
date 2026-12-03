// Export completion (live finding, Premiere 27.0, 2026-12-03): Premiere pauses for seconds while writing and sends no
// render events, so an export is finished only when the backend can read it (isReady) or, without a backend, after a
// longer quiet time. Previews keep the edit's own shape (Match Source), then the backend makes the phone-sized copy.
// Run: cd premiere && npm test
const { fake } = require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const fs = require("fs");
const os = require("os");
const exporter = require("../src/exporter");

const seq = { guid: { toString: () => "seq-1" }, name: "Song - StyleCut" };
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-export-"));
const preset = path.join(dir, "test.epr");
fs.writeFileSync(preset, "");

test("a pause while Premiere writes is not taken for the end of the export", async () => {
  const out = path.join(dir, "a.mp4");
  // the fake writes 1000 bytes, pauses, then 500 more; only the full file is "readable"
  const asked = [];
  const r = await exporter.exportSequence(seq, out, "final", { presetPath: preset, pollMs: 5,
    isReady: async (p) => { asked.push(fs.statSync(p).size); return fs.statSync(p).size === 1500; } });
  assert.ok(r.ok);
  assert.strictEqual(r.bytes, 1500);
  assert.ok(asked.includes(1000) || asked.length >= 1);
});

test("without a backend, a longer quiet time decides", async () => {
  const out = path.join(dir, "b.mp4");
  const t0 = Date.now();
  const r = await exporter.exportSequence(seq, out, "final", { presetPath: preset, pollMs: 5, stableSec: 0.3 });
  assert.ok(r.ok && r.bytes === 1500);
  assert.ok(Date.now() - t0 >= 300);
});

test("a backend that cannot answer falls back to the quiet time", async () => {
  const out = path.join(dir, "c.mp4");
  const r = await exporter.exportSequence(seq, out, "final", { presetPath: preset, pollMs: 5, stableSec: 0.2,
    isReady: async () => { throw new Error("backend down"); } });
  assert.ok(r.ok && r.bytes === 1500);
});

test("preview presets keep the edit's shape (never the fixed 1280x720 proxy preset)", () => {
  assert.ok(exporter.PRESETS.preview.every((p) => /Match Source/.test(p)), exporter.PRESETS.preview.join());
});

test("exportPreview: shrinks through the backend and removes the full-size file", async () => {
  const jobs = [];
  const runJob = async (name, params) => {
    jobs.push(name);
    if (name === "media_ready") return { ready: fs.statSync(params.path).size === 1500 };
    if (name === "shrink_preview") { fs.writeFileSync(params.dst, "small"); fs.unlinkSync(params.src); return { bytes: 5, width: 720, height: 1280 }; }
    throw new Error(name);
  };
  const out = path.join(dir, "preview.mp4");
  const r = await exporter.exportPreview(seq, out, { runJob, presetPath: preset, pollMs: 5 });
  assert.ok(r.ok);
  assert.strictEqual(r.path, out);
  assert.deepStrictEqual([r.width, r.height], [720, 1280]);
  assert.ok(jobs.includes("media_ready") && jobs.includes("shrink_preview"));
  assert.deepStrictEqual(fs.readdirSync(dir).filter((f) => /-full-/.test(f)), []);
  assert.ok(fake.__exports.length >= 4);
});
