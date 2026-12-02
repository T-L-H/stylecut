// Dev-only helper (live validation, PROJECT COPY only): show one object_mask UI-assist entry's sequence in the
// Timeline, put the playhead at `atSec` (default: the entry's start + 0.5 s) and select its clip — what the panel does
// before asking the Bridge — so the Object Mask click can be tried by hand or from a script.
//   require("./dev/select_for_mask.js").run(2, 11.7)
const ppro = require("premierepro");
const P = require("../src/ppro");

async function run(index, atSec = null) {
  await require("./guard").requireTestCopy();
  const r = globalThis.__full || globalThis.__lastResult;
  const u = r.uiAssist.filter((x) => x.action === "object_mask")[index];
  const proj = await ppro.Project.getActiveProject();
  const seq = await P.sequenceById(proj, u.sequenceId);
  if (typeof proj.openSequence === "function") await proj.openSequence(seq);
  await proj.setActiveSequence(seq);
  await new Promise((res) => setTimeout(res, 600));
  const track = await seq.getVideoTrack(u.trackIndex);
  let clip = null;
  for (const it of P.clipItems(track)) {
    const s = (await it.getStartTime()).seconds, e = (await it.getEndTime()).seconds;
    if (u.atSec + 0.01 >= s - 0.01 && u.atSec + 0.01 < e) clip = it;
  }
  await seq.setPlayerPosition(P.secs(atSec != null ? atSec : u.atSec + 0.5));
  ppro.TrackItemSelection.createEmptySelection((sel) => { sel.addItem(clip, true); seq.setSelection(sel); });
  globalThis.__sel = `${seq.name} V${u.trackIndex + 1} "${clip ? await clip.getName() : "none"}"`;
  return globalThis.__sel;
}

module.exports = { run };
