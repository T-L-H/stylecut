// Dev-only probe (live validation): which calls exist to show a sequence in the Timeline panel. Reads only.
//   require("./dev/sequence_probe.js").run()
const ppro = require("premierepro");

const keys = (o) => {
  const ks = [];
  for (let p = o; p && p !== Object.prototype; p = Object.getPrototypeOf(p)) ks.push(...Object.getOwnPropertyNames(p));
  return [...new Set(ks)];
};

async function run() {
  const proj = await ppro.Project.getActiveProject();
  const seq = (await proj.getSequences())[0];
  const pick = (ks) => ks.filter((k) => /open|active|timeline|select|show|focus|player/i.test(k)).join(",");
  const out = [
    `PROJECT: ${pick(keys(proj))}`,
    `SEQUENCE: ${pick(keys(seq))}`,
    `ppro: ${pick(Object.keys(ppro))}`,
    `active now: ${((await proj.getActiveSequence()) || {}).name}`,
  ];
  globalThis.__k = out.join("\n");
  return globalThis.__k;
}

module.exports = { run };
