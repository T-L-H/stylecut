// Dev-only probe for nested-sequence support (live validation). Run in the UDT console on a PROJECT COPY:
//   require("./dev/nest_probe.js").run()
// It reads the nest tree of the active project's sequences, then makes temporary copies named "NESTPROBE …" to check
// cloning, Object Mask survival and placing a sequence as a clip; everything it creates is deleted at the end.
const ppro = require("premierepro");
const P = require("../src/ppro");

const T = (s) => P.secs(s);

async function nestOf(item) {
  const pi = await item.getProjectItem();
  if (!pi) return null;
  const clip = ppro.ClipProjectItem.cast(pi);
  let seq = null;
  try { seq = clip && clip.getSequence ? await clip.getSequence() : null; } catch (e) { seq = null; }
  let isSeq = null;
  try { isSeq = clip && clip.isSequence ? await clip.isSequence() : null; } catch (e) { isSeq = "err"; }
  return { pi, isSeq, seq };
}

async function run() {
  await require("./guard").requireTestCopy();
  const out = [];
  const proj = await P.project();
  const seqs = await proj.getSequences();
  // 1. nest detection
  for (const s of seqs) {
    const n = await s.getVideoTrackCount();
    for (let i = 0; i < n; i++) {
      for (const it of P.clipItems(await s.getVideoTrack(i))) {
        const r = await nestOf(it);
        if (r && (r.seq || r.isSeq)) out.push(`nest: ${s.name} V${i + 1} "${await it.getName()}" -> ${r.seq ? r.seq.name : "?"} (isSequence ${r.isSeq})`);
      }
    }
  }
  // 2. clone a masked nest; does the copy keep the Object Mask?
  const src = seqs.find((s) => s.name === "Nested Sequence 05") || seqs.find((s) => ppro.ObjectMaskUtils.hasObjectMask(s));
  const created = [];
  const before = new Set((await proj.getSequences()).map((s) => s.guid.toString()));
  P.transactWith(proj, "probe clone", () => [src.createCloneAction()]);
  const copy = (await proj.getSequences()).find((s) => !before.has(s.guid.toString()));
  created.push(copy);
  P.transactWith(proj, "probe name", () => []);
  out.push(`clone of ${src.name}: mask on original ${ppro.ObjectMaskUtils.hasObjectMask(src)}, on copy ${ppro.ObjectMaskUtils.hasObjectMask(copy)}`);
  // nest refs inside the copy point at the ORIGINAL child?
  const v1 = P.clipItems(await copy.getVideoTrack(0))[0];
  const r1 = v1 ? await nestOf(v1) : null;
  out.push(`copy V1 clip -> ${r1 && r1.seq ? r1.seq.name + " " + r1.seq.guid.toString().slice(0, 8) : "not a nest"}`);
  // 3. place a sequence as a clip: put the copy into a fresh scratch copy of Nest 03's parent? use a new clone of Nest 03
  const n03 = seqs.find((s) => s.name === "Nested Sequence 03");
  const before2 = new Set((await proj.getSequences()).map((s) => s.guid.toString()));
  P.transactWith(proj, "probe clone 2", () => [n03.createCloneAction()]);
  const host = (await proj.getSequences()).find((s) => !before2.has(s.guid.toString()));
  created.push(host);
  const copyItem = await copy.getProjectItem();
  const vc = await host.getVideoTrackCount();
  P.transactWith(proj, "probe place nest", () => [ppro.SequenceEditor.getEditor(host).createOverwriteItemAction(copyItem, T(0), vc, 0)]);
  const placed = P.clipItems(await host.getVideoTrack(vc));
  const r2 = placed[0] ? await nestOf(placed[0]) : null;
  out.push(`placed sequence as clip: ${placed.length} item(s), points at ${r2 && r2.seq ? r2.seq.name : "?"}, ` +
    `start ${placed[0] ? (await placed[0].getStartTime()).seconds.toFixed(3) : "-"} end ${placed[0] ? (await placed[0].getEndTime()).seconds.toFixed(3) : "-"}`);
  // clean up
  for (const s of created) await proj.deleteSequence(s);
  out.push(`cleaned up ${created.length} probe sequences`);
  globalThis.__nest = out.join("\n");
  return globalThis.__nest;
}

module.exports = { run, nestOf };
