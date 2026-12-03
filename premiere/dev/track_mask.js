// Dev-only helper (live validation, PROJECT COPY only): make and TRACK an Object Mask on one clip of a GENERATED
// sequence through the panel's UI-assist code (src/uiassist.js, loaded fresh) and StyleCut Bridge.
//   await __dev('track_mask').run("Nest Live Test · Nested Sequence 05", 0, 1.0, "both")
const ppro = require("premierepro");
const P = require("../src/ppro");
const { loadSrc } = require("./fresh_uiassist");

async function run(seqName, trackIndex, atSec, tracking) {
  await require("./guard").requireTestCopy();
  // generated sequences only: the generator names them after the run ("Nest Live Test …"), never a reference
  if (!seqName.startsWith("Nest Live Test")) throw new Error("only generated (Nest Live Test …) sequences");
  const proj = await ppro.Project.getActiveProject();
  const seq = (await proj.getSequences()).find((s) => s.name === seqName);
  if (!seq) throw new Error("sequence not found");
  const track = await seq.getVideoTrack(trackIndex);
  let clip = null;
  for (const it of P.clipItems(track)) {
    const s = (await it.getStartTime()).seconds, e = (await it.getEndTime()).seconds;
    if (atSec >= s && atSec < e) clip = { s, e, name: await it.getName() };
  }
  if (!clip) throw new Error("no clip there");
  const u = { slotId: "dev", name: clip.name, action: "object_mask", tracking, atSec: clip.s, endSec: clip.e, trackIndex,
              trackKind: "video", sequenceId: seq.guid.toString(), status: "pending" };
  const { runUIAssist } = loadSrc("uiassist");
  globalThis.__tm = "running";
  const out = await runUIAssist("/Users/tlh/stylecut", { sequenceId: seq.guid.toString(), uiAssist: [u] }, null, "dev-no-reference");
  return (globalThis.__tm = JSON.stringify(out.map((x) => ({ name: x.name, status: x.status, review: x.review, bridge: x.bridgeStatus,
                                                            tracked: x.tracked, onPerson: x.onPersonShare, detail: x.detail }))));
}

module.exports = { run };
