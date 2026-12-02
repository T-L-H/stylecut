// Dev-only probe (live validation): in/out points of subclips whose name contains `needle`. Reads only.
//   require("./dev/subclip_probe.js").run("Swoosh")
const ppro = require("premierepro");
const P = require("../src/ppro");

async function run(needle) {
  const proj = await ppro.Project.getActiveProject();
  const out = [];
  for (const e of (await P.allProjectItems(proj)).filter((x) => x.item.name.includes(needle)).slice(0, 6)) {
    const c = ppro.ClipProjectItem.cast(e.item);
    const r = [];
    for (const mt of [undefined, ppro.Constants.MediaType.AUDIO, ppro.Constants.MediaType.VIDEO]) {
      try {
        const i = await c.getInPoint(mt), o = await c.getOutPoint(mt);
        r.push(`${mt || "default"} ${i.seconds.toFixed(4)}-${o.seconds.toFixed(4)}`);
      } catch (err) { r.push(`${mt || "default"} err`); }
    }
    out.push(`${e.item.name} [${e.path.join("/")}] ${r.join("; ")}`);
  }
  globalThis.__sc = out.join("\n");
  return globalThis.__sc;
}

module.exports = { run };
