// Dev-only helper (live validation): run a saved GenerationPlan against the active project, optionally save the
// project afterwards (ONLY on a project copy: the backend then reads the result back from the .prproj).
//   require("./dev/run_plan.js").run("/Users/tlh/stylecut/.backend/nest_live_plan.json", ".../nest_live_blueprint.json", { save: true })
const ppro = require("premierepro");
const storage = require("../src/storage");
const { generate } = require("../src/generator");

async function run(planPath, blueprintPath, { save = false, settleSec = 15 } = {}) {
  await require("./guard").requireTestCopy();
  globalThis.__run = "running";
  await new Promise((r) => setTimeout(r, settleSec * 1000));
  const plan = await storage.readJson(planPath);
  const blueprint = await storage.readJson(blueprintPath);
  const t0 = Date.now();
  const r = await generate("/Users/tlh/stylecut/.backend/dev_run", plan, blueprint, {});
  globalThis.__lastResult = r; globalThis.__lastPlan = plan; globalThis.__lastBlueprint = blueprint;
  const out = { ms: Date.now() - t0, placed: r.placed, transitionsAdded: r.transitionsAdded, transitionsKept: r.transitionsKept,
    failed: r.failed.map((f) => `${f.name}: ${String(f.error).slice(0, 80)}`),
    unsup: r.unsupported.map((u) => `${u.property}: ${String(u.reason).slice(0, 60)}`),
    uiAssist: r.uiAssist.map((u) => `${u.name}@${u.sequenceId && u.sequenceId.slice(0, 6)} V${u.trackIndex + 1}`),
    stale: r.staleRetries, status: r.status, warnings: r.warnings };
  if (save) {
    const proj = await ppro.Project.getActiveProject();
    out.saved = await proj.save();
    out.projectPath = proj.path;
  }
  globalThis.__run = JSON.stringify(out);
  return out;
}

module.exports = { run };
