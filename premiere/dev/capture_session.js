// Dev-only helper (live validation, PROJECT COPY only): run a Learning Session with StyleCut Bridge's screen + input
// capture on a GENERATED sequence (never the reference), into a dev production folder, so phase 19 can be checked.
// Loads src/learning.js fresh from disk.
//   await require("./dev/capture_session.js").start("aaa59fdd")   … edit in Premiere …   await ….stop()
const ppro = require("premierepro");
const { loadSrc } = require("./fresh_uiassist");

const DIR = "/Users/tlh/stylecut/.backend/dev_capture/prod";

async function start(seqIdPrefix) {
  await require("./guard").requireTestCopy();
  const proj = await ppro.Project.getActiveProject();
  const seq = (await proj.getSequences()).find((s) => String(s.guid).startsWith(seqIdPrefix));
  if (!seq) throw new Error("sequence not found");
  const { LearningSession } = loadSrc("learning");
  const ls = new LearningSession(DIR, "devcap", { root: "/Users/tlh/stylecut", intervalSec: 15 });
  await ls.start(seq);
  globalThis.__cap = ls;
  return (globalThis.__capInfo = `session ${ls.session.sessionId} on ${seq.name}`);
}

async function stop() {
  const ls = globalThis.__cap;
  if (!ls) throw new Error("no capture session");
  await ls.stop();
  return (globalThis.__capInfo = `stopped ${ls.session.sessionId}: ${ls.snapCount} snapshots, dir ${ls.dir}`);
}

module.exports = { start, stop };
