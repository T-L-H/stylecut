// Dev-only helper (live validation): delete a generated test sequence, its copied nests ("<name> · …"), its subclip
// bin StyleCut/Generated/<name>, and any of its subclips left next to their takes. Never touches other sequences.
//   require("./dev/cleanup.js").run("Nest Live Test")
const ppro = require("premierepro");
const P = require("../src/ppro");

async function run(name) {
  await require("./guard").requireTestCopy();
  if (!name || /Song A Master/.test(name)) throw new Error("refusing");
  const proj = await ppro.Project.getActiveProject();
  let n = 0;
  for (const s of (await proj.getSequences()).filter((s) => s.name === name || s.name.startsWith(`${name} · `))) {
    await proj.deleteSequence(s);
    n += 1;
  }
  const BIN = ppro.Constants.ProjectItemType.BIN;
  const kid = async (f, x) => {
    if (!f) return null;
    const b = (await f.getItems()).find((i) => i.type === BIN && i.name === x);
    return b ? ppro.FolderItem.cast(b) : null;
  };
  const root = ppro.FolderItem.cast(await proj.getRootItem());
  const gen = await kid(await kid(root, "StyleCut"), "Generated");
  const bin = await kid(gen, name);
  if (bin) P.transactWith(proj, "dev: remove test bin", () => [gen.createRemoveItemAction(bin)]);
  const loose = (await P.allProjectItems(proj)).filter((e) => e.item.name.startsWith(`${name} · `));
  const acts = [];
  for (const e of loose) {
    let f = root;
    for (const x of e.path) f = await kid(f, x);
    if (f) acts.push([f, e.item]);
  }
  if (acts.length) P.transactWith(proj, "dev: remove loose subclips", () => acts.map(([f, i]) => f.createRemoveItemAction(i)));
  globalThis.__c = `${name}: ${n} sequence(s), bin ${Boolean(bin)}, loose ${loose.length}`;
  return globalThis.__c;
}

module.exports = { run };
