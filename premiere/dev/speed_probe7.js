// Dev-only probe (live validation, test copy only): place one subclip of `mediaName` (source 0..srcSec) on a new
// audio track of `seqName` at 100 s, measure it, run ONE set_speed UI-assist step through the Bridge, measure again,
// then remove the clip and its subclip.
//   require("./dev/speed_probe.js").run("Swoosh 04 - 02.wav", "Nest Live Test", 0.26, 0.6)
const ppro = require("premierepro");
const P = require("../src/ppro");
const { runUIAssist } = require("../src/uiassist");

async function measure(seq, track, at) {
  const t = await seq.getAudioTrack(track);
  for (const x of t ? P.clipItems(t) : []) {
    const s = (await x.getStartTime()).seconds;
    if (Math.abs(s - at) < 0.02) {
      return { item: x, len: (await x.getEndTime()).seconds - s, in: (await x.getInPoint()).seconds,
               out: (await x.getOutPoint()).seconds, speed: await x.getSpeed() };
    }
  }
  return null;
}

async function run(mediaName, seqName, srcSec, speed, { extendTo = null, addEffect = null, srcStart = 0, onTrack = null, fileInto = null, at = 100 } = {}) {
  await require("./guard").requireTestCopy();
  const out = [];
  let proj = await ppro.Project.getActiveProject();
  const all = await P.allProjectItems(proj);
  const master = all.find((e) => e.item.name === mediaName && !e.path.includes("Generated"));
  const known = new Set(all.map((e) => e.item.getId()));
  let seq = (await proj.getSequences()).find((s) => s.name === seqName);
  P.transactWith(proj, "dev: speed probe subclip", () => [ppro.ClipProjectItem.cast(master.item).createSubClipAction(
    "SPEEDPROBE", P.secs(srcStart), P.secs(srcStart + srcSec), false, { takeVideo: false, takeAudio: true })]);
  proj = await ppro.Project.getActiveProject();
  const sub = (await P.allProjectItems(proj)).find((e) => !known.has(e.item.getId()) && e.item.name === "SPEEDPROBE");
  if (fileInto) {
    // like the generator: move the new subclip into a bin (path of names from the root)
    const BIN = ppro.Constants.ProjectItemType.BIN;
    let f = ppro.FolderItem.cast(await proj.getRootItem());
    for (const n of fileInto) f = ppro.FolderItem.cast((await f.getItems()).find((i) => i.type === BIN && i.name === n));
    const root = ppro.FolderItem.cast(await proj.getRootItem());
    P.transactWith(proj, "dev: speed probe file", () => [root.createMoveItemAction(sub.item, f)]);
  }
  const track = onTrack != null ? onTrack : await seq.getAudioTrackCount();
  P.transactWith(proj, "dev: speed probe place", () => [ppro.SequenceEditor.getEditor(seq).createOverwriteItemAction(sub.item, P.secs(at), 0, track)]);
  if (extendTo != null) {
    // like the generator's placement correction: stretch the end (soft subclip) to the expected length
    const m0 = await measure(seq, track, at);
    P.transactWith(proj, "dev: speed probe extend", () => [m0.item.createSetEndAction(P.secs(at + extendTo))]);
  }
  if (addEffect) {
    const m1 = await measure(seq, track, at);
    const comp = await ppro.AudioFilterFactory.createComponentByDisplayName(addEffect, m1.item);
    const chain = await m1.item.getComponentChain();
    P.transactWith(proj, "dev: speed probe effect", () => [chain.createAppendComponentAction(comp)]);
  }
  const before = await measure(seq, track, at);
  out.push(`before: len ${before && before.len.toFixed(4)} in ${before && before.in.toFixed(4)} out ${before && before.out.toFixed(4)} speed ${before && before.speed}`);
  const result = {
    sequenceId: seq.guid.toString(), referenceSequenceIds: [],
    uiAssist: [{ slotId: "probe", name: "speed probe", action: "set_speed", speed, atSec: at, endSec: at + srcSec / speed,
                 trackKind: "audio", trackIndex: track, sequenceId: seq.guid.toString(), status: "pending" }],
  };
  const ua = await runUIAssist("/Users/tlh/stylecut", result, null, "none");
  out.push(`bridge: ${ua[0].status} [${ua[0].bridgeStatus}] ${ua[0].detail}`);
  proj = await ppro.Project.getActiveProject();
  seq = (await proj.getSequences()).find((s) => s.name === seqName);
  const after = await measure(seq, track, at);
  out.push(`after: len ${after && after.len.toFixed(4)} in ${after && after.in.toFixed(4)} out ${after && after.out.toFixed(4)} speed ${after && after.speed}`);
  globalThis.__probe = out.join("\n");
  return globalThis.__probe;
}

// Remove the probe clip(s) at 100 s on the last audio track and the SPEEDPROBE subclip.
async function cleanup(seqName) {
  await require("./guard").requireTestCopy();
  let proj = await ppro.Project.getActiveProject();
  const seq = (await proj.getSequences()).find((s) => s.name === seqName);
  const items = [];
  for (let i = 0; i < await seq.getAudioTrackCount(); i++) {
    for (const x of P.clipItems(await seq.getAudioTrack(i))) {
      const pi = await x.getProjectItem();
      if ((await x.getStartTime()).seconds >= 99.9 || (pi && pi.name === "SPEEDPROBE")) items.push(x);
    }
  }
  if (items.length) P.removeItems(proj, seq, items, "dev: remove speed probe");
  proj = await ppro.Project.getActiveProject();
  const subs = (await P.allProjectItems(proj)).filter((e) => e.item.name === "SPEEDPROBE");
  const BIN = ppro.Constants.ProjectItemType.BIN;
  const acts = [];
  for (const e of subs) {
    let f = ppro.FolderItem.cast(await proj.getRootItem());
    for (const n of e.path) f = ppro.FolderItem.cast((await f.getItems()).find((i) => i.type === BIN && i.name === n));
    acts.push([f, e.item]);
  }
  if (acts.length) P.transactWith(proj, "dev: remove speed probe subclip", () => acts.map(([f, i]) => f.createRemoveItemAction(i)));
  globalThis.__probe = `removed ${items.length} clip(s), ${acts.length} subclip(s)`;
  return globalThis.__probe;
}

module.exports = { run, cleanup };
