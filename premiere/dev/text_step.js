// Dev-only helper (live validation, PROJECT COPY only): run one UI-assist "set_text" step on a generated sequence:
// the Bridge types `text` into the Type-tool word at `atSec` on video track `track`, and the panel fits it to the
// reference word's size. Loads src/uiassist.js fresh from disk.
//   require("./dev/text_step.js").run("aaa59fdd", "IMG_4955", 1, 1.068, 3.536, "OK", "YES")
const ppro = require("premierepro");
const { loadSrc } = require("./fresh_uiassist");

async function run(seqIdPrefix, referenceName, track, atSec, endSec, original, text) {
  await require("./guard").requireTestCopy();
  globalThis.__ts = "running";
  const proj = await ppro.Project.getActiveProject();
  const seqs = await proj.getSequences();
  const seq = seqs.find((s) => String(s.guid).startsWith(seqIdPrefix));
  const ref = seqs.find((s) => s.name === referenceName);
  if (!seq || !ref) throw new Error("sequence not found");
  const seqId = String(seq.guid), refId = String(ref.guid);
  if (seqId === refId) throw new Error("refusing: that is the reference");
  const entry = { slotId: "dev-word", name: "word", action: "set_text", text, original, atSec, endSec, trackIndex: track,
                  sequenceId: seqId, status: "pending" };
  const { runUIAssist } = loadSrc("uiassist");
  await runUIAssist("/Users/tlh/stylecut", { sequenceId: seqId, uiAssist: [entry], referenceSequenceIds: [] }, null, refId);
  globalThis.__ts = JSON.stringify({ status: entry.status, bridge: entry.bridgeStatus, detail: entry.detail, fit: entry.fit });
  return globalThis.__ts;
}

// Measure only: hide the other tracks, deselect, ask the Bridge for the word's box, restore the tracks.
async function measure(seqIdPrefix, track, atSec) {
  await require("./guard").requireTestCopy();
  globalThis.__tm = "running";
  const P = require("../src/ppro");
  const storage = require("../src/storage");
  const proj = await ppro.Project.getActiveProject();
  const seq = (await proj.getSequences()).find((s) => String(s.guid).startsWith(seqIdPrefix));
  await proj.setActiveSequence(seq);
  await seq.setPlayerPosition(P.secs(atSec));
  const n = await seq.getVideoTrackCount();
  const hidden = [];
  for (let i = 0; i < n; i++) { const t = await seq.getVideoTrack(i); if (i !== track && !(await t.isMuted())) { await t.setMute(true); hidden.push(i); } }
  try {
    ppro.TrackItemSelection.createEmptySelection((sel) => seq.setSelection(sel));
    await new Promise((r) => setTimeout(r, 1500));
    const id = `m${Date.now()}`;
    const frame = await seq.getFrameSize();
    await storage.writeJson(`/Users/tlh/stylecut/.backend/uiassist/inbox/${id}.json`, { requestId: id, action: "set_text", sequenceId: String(seq.guid),
      referenceSequenceId: "none", slotId: "dev-measure", atSec, trackIndex: track, frameWidth: frame.width, frameHeight: frame.height, text: "" });
    const out = `/Users/tlh/stylecut/.backend/uiassist/outbox/${id}.json`;
    for (let k = 0; k < 120 && !(await storage.exists(out)); k++) await new Promise((r) => setTimeout(r, 500));
    globalThis.__tm = JSON.stringify((await storage.readJson(out)).boxBefore);
  } finally {
    for (const i of hidden) await (await seq.getVideoTrack(i)).setMute(false);
  }
  return globalThis.__tm;
}

module.exports = { run, measure };
