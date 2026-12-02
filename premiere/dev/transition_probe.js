// Dev-only probe (live validation): what the transition API offers. Reads only.
//   require("./dev/transition_probe.js").run()
const ppro = require("premierepro");

const keys = (o) => {
  const ks = [];
  for (let p = o; p && p !== Object.prototype; p = Object.getPrototypeOf(p)) ks.push(...Object.getOwnPropertyNames(p));
  return [...new Set(ks)];
};

async function run() {
  const out = [];
  out.push("AddTransitionOptions: " + keys(new ppro.AddTransitionOptions()).join(","));
  const names = await ppro.TransitionFactory.getVideoTransitionMatchNames();
  out.push(`video transitions: ${names.length}; Mettle: ${names.filter((n) => /Mettle/.test(n)).join(", ")}`);
  out.push("TransitionFactory: " + keys(ppro.TransitionFactory).join(","));
  const tr = ppro.TransitionFactory.createVideoTransition("AE.Mettle SkyBox Mobius Zoom");
  out.push("VideoTransition: " + keys(tr).join(","));
  const proj = await ppro.Project.getActiveProject();
  out.push(`project path: ${proj.path}; project keys with path/save: ${keys(proj).filter((k) => /path|save|dirty/i.test(k)).join(",")}`);
  globalThis.__tr = out.join("\n");
  return globalThis.__tr;
}

module.exports = { run };
