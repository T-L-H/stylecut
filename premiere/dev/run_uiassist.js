// Dev-only helper (live validation): run the UI assist (StyleCut Bridge) for the last dev run_plan result, only
// steps of one action ("set_speed" or "object_mask").
//   require("./dev/run_uiassist.js").run("set_speed")
const { runUIAssist } = require("../src/uiassist");

async function run(action) {
  const r = globalThis.__lastResult;
  if (!r) throw new Error("run dev/run_plan.js first");
  const only = { ...r, uiAssist: r.uiAssist.filter((u) => u.action === action) };
  globalThis.__ua = "running";
  const out = await runUIAssist("/Users/tlh/stylecut", only, globalThis.__lastPlan, globalThis.__lastBlueprint.referenceSequenceId);
  globalThis.__ua = JSON.stringify(out.map((u) => `${u.name} ${u.action} -> ${u.status} [${u.bridgeStatus}] ${u.detail || ""}`));
  return globalThis.__ua;
}

module.exports = { run };
