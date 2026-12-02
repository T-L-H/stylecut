// Dev-only helper for live validation: read-only snapshot of every sequence in the ACTIVE project, written to
// <repo>/.backend/<name>_snapshot.json. Run in the UXP Developer Tools console:
//   require("./dev/snapshot_dump.js").run("short2")
// Reads only (snapshot.js never writes to Premiere).
const ppro = require("premierepro");
const { takeSnapshot } = require("../src/snapshot");
const storage = require("../src/storage");

async function run(name = "project") {
  const t0 = Date.now();
  const proj = await ppro.Project.getActiveProject();
  const seqs = await proj.getSequences();
  const snap = await takeSnapshot(seqs, { trigger: "manual" });
  const path = `/Users/tlh/stylecut/.backend/${name}_snapshot.json`;
  await storage.writeJson(path, snap);
  const out = `project ${proj.name} | ${seqs.length} sequences: ${seqs.map((s) => s.name).join(", ")} | ` +
    `${Date.now() - t0} ms | errors ${snap.completeness.errors.length} | ${path}`;
  globalThis.__dump = out;
  return out;
}

module.exports = { run };
