// Dev-only probe (live validation, PROJECT COPY only): the components and parameter values of the Type-tool word
// graphic at `atSec` on video track `track` of the ACTIVE sequence, to see what the API tells about its words and
// which transform can fit a new word to the reference size. Read-only.
//   require("./dev/word_probe.js").run(1.5, 1)
const ppro = require("premierepro");
const P = require("../src/ppro");
const { normalizeValue } = require("../src/snapshot");

async function run(atSec, track) {
  await require("./guard").requireTestCopy();
  const proj = await ppro.Project.getActiveProject();
  const seq = await proj.getActiveSequence();
  const t = await seq.getVideoTrack(track);
  let it = null;
  for (const x of P.clipItems(t)) {
    const s = (await x.getStartTime()).seconds, e = (await x.getEndTime()).seconds;
    if (atSec >= s && atSec < e) it = x;
  }
  if (!it) return (globalThis.__wp = "no clip");
  const out = [`${seq.name} V${track + 1} "${await it.getName()}"`];
  const chain = await it.getComponentChain();
  for (let i = 0; i < chain.getComponentCount(); i++) {
    const c = chain.getComponentAtIndex(i);
    const ps = [];
    for (let k = 0; k < c.getParamCount(); k++) {
      const p = c.getParam(k);
      let v;
      try { const sv = await p.getStartValue(); v = normalizeValue(sv && sv.value !== undefined ? sv.value : sv); } catch (e) { v = `ERR ${e.message}`; }
      ps.push(`${k}:${p.displayName}=${JSON.stringify(v)}`);
    }
    out.push(`[${i}] ${await c.getDisplayName()} (${await c.getMatchName()}) ${ps.join(" | ")}`);
  }
  globalThis.__wp = out.join("\n");
  return globalThis.__wp;
}

module.exports = { run };
