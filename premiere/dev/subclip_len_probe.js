// Dev-only probe (live validation, PROJECT COPY only): cut subclips of a media item with known ranges, place each on
// a new track of the test sequence far past its end, and report the placed lengths; everything it adds is removed.
//   require("./dev/subclip_len_probe.js").run("Swoosh 04 - 02.wav", "Nest Live Test")
const ppro = require("premierepro");
const P = require("../src/ppro");

async function run(mediaName, seqName) {
  await require("./guard").requireTestCopy();
  const out = [];
  let proj = await ppro.Project.getActiveProject();
  const all = await P.allProjectItems(proj);
  const master = all.find((e) => e.item.name === mediaName && !e.path.includes("Generated"));
  if (!master) throw new Error("media not found");
  const seq = (await proj.getSequences()).find((s) => s.name === seqName);
  const known = new Set(all.map((e) => e.item.getId()));
  const cases = [[0, 0.26], [0, 0.5], [0.1, 0.36]];
  const clip = ppro.ClipProjectItem.cast(master.item);
  P.transactWith(proj, "dev: probe subclips", () => cases.map(([a, b], k) =>
    clip.createSubClipAction(`PROBE ${k}`, P.secs(a), P.secs(b), false, { takeVideo: false, takeAudio: true })));
  proj = await ppro.Project.getActiveProject();
  const fresh = (await P.allProjectItems(proj)).filter((e) => !known.has(e.item.getId()));
  const aCount = await seq.getAudioTrackCount();
  const placed = [];
  for (const [k, [a, b]] of cases.entries()) {
    const sub = fresh.find((e) => e.item.name === `PROBE ${k}`);
    if (!sub) { out.push(`case ${k}: subclip not created`); continue; }
    const at = 100 + 10 * k;
    P.transactWith(proj, "dev: probe place", () => [ppro.SequenceEditor.getEditor(seq).createOverwriteItemAction(sub.item, P.secs(at), 0, aCount)]);
    const tr = await seq.getAudioTrack(aCount);
    const it = tr ? P.clipItems(tr).find((x) => true) : null;
    const items = tr ? P.clipItems(tr) : [];
    for (const x of items) {
      const s = (await x.getStartTime()).seconds;
      if (Math.abs(s - at) < 0.01) {
        const e = (await x.getEndTime()).seconds;
        out.push(`case ${k} asked ${a}-${b} (${(b - a).toFixed(3)} s): placed ${(e - s).toFixed(4)} s, in ${(await x.getInPoint()).seconds.toFixed(4)}, speed ${await x.getSpeed()}`);
        placed.push(x);
      }
    }
    void it;
  }
  // clean up: remove placed items and the probe subclips
  if (placed.length) P.removeItems(proj, seq, placed, "dev: remove probe items");
  proj = await ppro.Project.getActiveProject();
  const subs = (await P.allProjectItems(proj)).filter((e) => /^PROBE \d$/.test(e.item.name));
  const BIN = ppro.Constants.ProjectItemType.BIN;
  const acts = [];
  for (const e of subs) {
    let f = ppro.FolderItem.cast(await proj.getRootItem());
    for (const n of e.path) f = ppro.FolderItem.cast((await f.getItems()).find((i) => i.type === BIN && i.name === n));
    acts.push([f, e.item]);
  }
  if (acts.length) P.transactWith(proj, "dev: remove probe subclips", () => acts.map(([f, i]) => f.createRemoveItemAction(i)));
  out.push(`removed ${placed.length} items, ${acts.length} subclips; master ${master.path.join("/")}`);
  globalThis.__sl = out.join("\n");
  return globalThis.__sl;
}

module.exports = { run };
