// Dev-only (test copy): run ONE set_speed UI-assist step on an existing clip, then measure it.
//   require("./dev/speed_one.js").run("Nest Live Test", 2, 0.0334, 0.6)
const ppro = require("premierepro");
const P = require("../src/ppro");
const { runUIAssist } = require("../src/uiassist");

async function run(seqName, audioTrack, atSec, speed) {
  await require("./guard").requireTestCopy();
  const proj = await ppro.Project.getActiveProject();
  const seq = (await proj.getSequences()).find((s) => s.name === seqName);
  const result = { sequenceId: seq.guid.toString(), referenceSequenceIds: [],
    uiAssist: [{ slotId: "one", name: "one", action: "set_speed", speed, atSec, endSec: atSec + 0.434, trackKind: "audio",
                 trackIndex: audioTrack, sequenceId: seq.guid.toString(), status: "pending" }] };
  const ua = await runUIAssist("/Users/tlh/stylecut", result, null, "none");
  const t = await seq.getAudioTrack(audioTrack);
  let m = "";
  for (const x of P.clipItems(t)) {
    const s = (await x.getStartTime()).seconds;
    if (Math.abs(s - atSec) < 0.02) m = `len ${((await x.getEndTime()).seconds - s).toFixed(4)} speed ${await x.getSpeed()}`;
  }
  globalThis.__one = `${ua[0].status} [${ua[0].bridgeStatus}] ${ua[0].detail} || ${m}`;
  return globalThis.__one;
}

module.exports = { run };
