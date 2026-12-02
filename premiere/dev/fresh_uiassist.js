// Dev-only helper (live validation): like dev/run_uiassist.js, but loads src/uiassist.js fresh from disk, so a change
// to it can be tried without reloading the plugin (UXP keeps required modules and has no require.cache to clear).
//   require("./dev/fresh_uiassist.js").run("object_mask")
const fs = require("fs");

function loadSrc(name) {
  const code = fs.readFileSync(`plugin:/src/${name}.js`, { encoding: "utf-8" });
  const module = { exports: {} };
  const req = (p) => (p.startsWith("./") ? require("../src/" + p.slice(2)) : require(p));
  new Function("module", "exports", "require", code)(module, module.exports, req);
  return module.exports;
}

async function run(action, { only = null } = {}) {
  const r = globalThis.__full || globalThis.__lastResult;
  if (!r) throw new Error("run dev/run_plan.js first");
  let list = r.uiAssist.filter((u) => u.action === action).map((u) => ({ ...u, status: "pending" }));
  if (only) list = list.filter((u, k) => only.includes(k));
  const { runUIAssist } = loadSrc("uiassist");
  globalThis.__ua = "running";
  const out = await runUIAssist("/Users/tlh/stylecut", { ...r, uiAssist: list }, globalThis.__lastPlan, globalThis.__lastBlueprint.referenceSequenceId);
  globalThis.__ua = JSON.stringify(out.map((u) => `${u.name} ${u.action} -> ${u.status} [${u.bridgeStatus}] ${u.detail || ""}`));
  return globalThis.__ua;
}

module.exports = { run, loadSrc };
