// Dev-only probe (live validation, PROJECT COPY only, read-only): for each transition cut on one video track, list the
// clips that end and start at the cut in the reference sequence and in the generated one: in/out points, length and
// the media's own length, to see whether the generated clips have the frames a centred transition needs.
//   require("./dev/transition_handles_probe.js").run("Song A Master", "Nest Live Test", 1, [0.701, 4.604, 7.44, 11.51, 4.237])
const ppro = require("premierepro");
const P = require("../src/ppro");

async function around(seq, track, cut) {
  const t = await seq.getVideoTrack(track);
  const rows = [];
  for (const x of t ? P.clipItems(t) : []) {
    const s = (await x.getStartTime()).seconds, e = (await x.getEndTime()).seconds;
    if (Math.abs(e - cut) > 0.02 && Math.abs(s - cut) > 0.02) continue;
    const pi = await x.getProjectItem();
    let media = null;
    try { const m = await ppro.ClipProjectItem.cast(pi).getMedia(); media = m && m.duration ? m.duration.seconds : null; } catch (err) { media = "err"; }
    rows.push(`${Math.abs(e - cut) <= 0.02 ? "out" : "in "} "${await x.getName()}" ${s.toFixed(3)}-${e.toFixed(3)} ` +
      `src ${(await x.getInPoint()).seconds.toFixed(3)}-${(await x.getOutPoint()).seconds.toFixed(3)} media ${typeof media === "number" ? media.toFixed(3) : media} ` +
      `pi "${pi ? pi.name : "?"}" speed ${await x.getSpeed()}`);
  }
  return rows;
}

async function run(refName, genName, track, cuts) {
  await require("./guard").requireTestCopy();
  const proj = await ppro.Project.getActiveProject();
  const seqs = await proj.getSequences();
  const ref = seqs.find((s) => s.name === refName), gen = seqs.find((s) => s.name === genName);
  const out = [];
  for (const c of cuts) {
    out.push(`cut ${c}`);
    for (const r of await around(ref, track, c)) out.push(`  ref ${r}`);
    for (const r of await around(gen, track, c)) out.push(`  gen ${r}`);
  }
  globalThis.__th = out.join("\n");
  return globalThis.__th;
}

module.exports = { run };
