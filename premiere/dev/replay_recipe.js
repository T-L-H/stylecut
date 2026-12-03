// Dev-only helper (live validation, PROJECT COPY only): replay one recipe recorded in a dev Learning Session
// (premiere/dev/capture_session.js + backend analyze_session) on a clip of a GENERATED sequence, through the same
// panel code the generator's UI assist uses (src/uiassist.js, loaded fresh).
//   await __dev('replay_recipe').run("aaa59fdd", "<analysis.json path>", "Label", 1, 9.0)
const ppro = require("premierepro");
const P = require("../src/ppro");
const { loadSrc } = require("./fresh_uiassist");

async function run(seqIdPrefix, analysisPath, labelMatch, trackIndex, atSec) {
  await require("./guard").requireTestCopy();
  const proj = await ppro.Project.getActiveProject();
  const seq = (await proj.getSequences()).find((s) => String(s.guid).startsWith(seqIdPrefix));
  if (!seq) throw new Error("sequence not found");
  const analysis = await require("../src/storage").readJson(analysisPath);
  const recipe = ((analysis.capture || {}).recipes || []).find((r) => r.kind !== "undo" && r.label.includes(labelMatch));
  if (!recipe) throw new Error(`no recipe matching ${labelMatch}`);
  const track = await seq.getVideoTrack(trackIndex);
  let clip = null;
  for (const it of P.clipItems(track)) {
    const s = (await it.getStartTime()).seconds, e = (await it.getEndTime()).seconds;
    if (atSec >= s && atSec < e) clip = { s, e, name: await it.getName() };
  }
  if (!clip) throw new Error("no clip there");
  const seqId = seq.guid.toString();
  const u = { slotId: "dev", name: clip.name, action: "replay", recipeId: recipe.recipeId, label: recipe.label,
              steps: recipe.steps, expect: recipe.expect, atSec: clip.s, endSec: clip.e, trackIndex, trackKind: "video",
              sequenceId: seqId, status: "pending" };
  const { runUIAssist } = loadSrc("uiassist");
  globalThis.__rp = "running";
  const out = await runUIAssist("/Users/tlh/stylecut", { sequenceId: seqId, uiAssist: [u] }, null, "dev-no-reference");
  return (globalThis.__rp = JSON.stringify(out.map((x) => ({ name: x.name, status: x.status, review: x.review, bridge: x.bridgeStatus,
                                                            stepsDone: x.stepsDone, detail: x.detail }))));
}

module.exports = { run };
