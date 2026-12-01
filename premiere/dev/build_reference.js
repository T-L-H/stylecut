// Dev-only helper for live validation (docs/VALIDATION.md): builds the "Song A Master" reference edit
// from the Demo production. Run in the UXP Developer Tools console:
//   await require("./dev/build_reference").build()
// The Type-tool text layer is added by hand afterwards (the API cannot create graphics).
const P = require("../src/ppro");
const { ppro } = P;

const NAME = "Song A Master";
const SEG = 4;          // alternate angles every 4 s
const PREROLL = 2;      // takes start 2 s before the music
const SONG_AT = 2;      // song starts at 2 s in the sequence

async function findItem(proj, name) {
  const all = await P.allProjectItems(proj);
  const hit = all.find((x) => x.item.name === name);
  if (!hit) throw new Error(`project item not found: ${name}`);
  return hit.item;
}

async function findBin(proj, names) {
  let folder = await proj.getRootItem();
  for (const n of names) {
    const items = await folder.getItems();
    const b = items.find((i) => i.type === ppro.Constants.ProjectItemType.BIN && i.name === n);
    if (!b) return null;
    folder = ppro.FolderItem.cast(b);
  }
  return folder;
}

async function itemAt(track, startSec) {
  for (const it of P.clipItems(track)) {
    if (Math.abs((await it.getStartTime()).seconds - startSec) < 0.02) return it;
  }
  return null;
}

const methodLog = [];
async function overwrite(proj, seq, projectItem, inSec, outSec, atSec, vIdx, aIdx, kind = "video") {
  const { placeRange, Live, Report } = require("../src/generator");
  const live = new Live(seq.guid.toString(), new Report({ warnings: [] }));
  const { method } = await placeRange(live, projectItem.getId(), { inSec, outSec, atSec, vIdx, aIdx, kind });
  methodLog.push(`${projectItem.name}@${atSec}:${method}`);
}

async function build() {
  const log = [];
  const proj = await P.project();
  const existing = (await proj.getSequences()).find((s) => s.name === NAME);
  if (existing) throw new Error(`"${NAME}" already exists; not touching it.`);

  const intro = await findItem(proj, "City_Intro.mov");
  const song = await findItem(proj, "Demo_Song_A.wav");
  const wide = await findItem(proj, "Demo_Song_A_Wide_T1.mov");
  const close = await findItem(proj, "Demo_Song_A_Close_T1.mov");
  const bin = await findBin(proj, ["StyleCut", "Demo", "Reference Sequences"]);

  // Sequence settings come from the intro clip: 1080x1920, 30 fps.
  const introClip = ppro.ClipProjectItem.cast(intro);
  P.transactWith(proj, "dev: intro in/out", () => [introClip.createSetInOutPointsAction(P.secs(0), P.secs(SONG_AT))]);
  const seq = await proj.createSequenceFromMedia(NAME, [intro], bin || undefined);
  P.transactWith(proj, "dev: intro clear", () => [introClip.createClearInOutPointsAction()]);
  if (!seq) throw new Error("createSequenceFromMedia returned nothing");
  log.push(`sequence ${seq.name} ${seq.guid}`);

  const v1 = await seq.getVideoTrack(0);
  const introItem = await itemAt(v1, 0);
  if (introItem) {
    const end = (await introItem.getEndTime()).seconds;
    if (Math.abs(end - SONG_AT) > 0.02) P.transactWith(proj, "dev: trim intro", () => [introItem.createSetEndAction(P.secs(SONG_AT))]);
    log.push(`intro end ${(await introItem.getEndTime()).seconds}`);
  } else log.push("intro not found on V1");

  // Song on A1 at 2 s (audio-only item: video index is ignored).
  const songDur = 37;
  await overwrite(proj, seq, song, 0, songDur, SONG_AT, 0, 0, "audio");

  // Takes: camera audio goes to A2 (muted later by hand).
  const takeDur = 38.5;
  const end = Math.min(SONG_AT + songDur, takeDur);
  let i = 0;
  for (let t = SONG_AT; t < end - 1e-6; t += SEG, i++) {
    const segEnd = Math.min(t + SEG, end);
    const src = t - SONG_AT + PREROLL;             // take source time = song time + pre-roll
    await overwrite(proj, seq, i % 2 ? close : wide, src, src + (segEnd - t), t, 0, 1);
    log.push(`${i % 2 ? "Close" : "Wide"} ${t}-${segEnd} src ${src}`);
  }

  // Gaussian Blur on the second take clip (Close, 6–10 s).
  const blurTarget = await itemAt(v1, SONG_AT + SEG);
  if (blurTarget) {
    const names = await ppro.VideoFilterFactory.getMatchNames();
    const mn = names.find((n) => /Gaussian Blur/i.test(n));
    log.push(`blur match name ${mn}`);
    const comp = await ppro.VideoFilterFactory.createComponent(mn);
    const chain = await blurTarget.getComponentChain();
    P.transactWith(proj, "dev: blur", () => [chain.createAppendComponentAction(comp)]);
    const blur = chain.getComponentAtIndex(chain.getComponentCount() - 1);
    const p0 = blur.getParam(0);
    P.transactWith(proj, "dev: blurriness", () => [p0.createSetValueAction(p0.createKeyframe(25), true)]);
  }
  return log.concat(methodLog.splice(0));
}

module.exports = { build };
