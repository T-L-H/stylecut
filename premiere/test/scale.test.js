// Scale test: 8 songs x 4 camera setups (docs/REQUIREMENTS_2026-12.md, roadmap item 6), fake Premiere + the real backend.
// One master edit of Song One, then every other song in Adaptive (generated) and Strict (planned), with one decision
// marked "not my style". Checks what matters at scale: each song uses only its own takes, cuts land on that song's
// beats, the rejected effect never appears, a missing camera setup is reported (never filled with another song's
// footage), the master is never changed, and the work stays a fixed number of transactions per song.
// Run: cd premiere && npm test
const { fake } = require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const fs = require("fs");
const os = require("os");
const { execFileSync } = require("child_process");

const importer = require("../src/importer");
const { takeSnapshot } = require("../src/snapshot");
const { generate } = require("../src/generator");

const ROOT = path.resolve(__dirname, "../..");
const PY = path.join(ROOT, ".venv/bin/python");
const py = (args) => execFileSync(PY, args, { cwd: path.join(ROOT, "backend"), encoding: "utf-8", maxBuffer: 64 << 20 });
const job = (type, params) => {
  const out = JSON.parse(py(["-m", "stylecut.cli", "run", type, JSON.stringify(params)]));
  assert.strictEqual(out.state, "succeeded", JSON.stringify(out.error));
  return out.result;
};
const FRAME = 1 / 30;
const LEAD = 2.0;   // the shared intro before the song

test("8 songs x 4 camera setups: master once, every other song made, rules hold at scale", async () => {
  const t0 = Date.now();
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-scale-"));
  const ids = JSON.parse(py([path.join(__dirname, "make_production.py"), dir, "--scale"]));
  const project = new fake.__Project();
  fake.__project = project;

  const r1 = await importer.importProduction(dir);
  assert.strictEqual(r1.imported.length, 8 + 31 + 1, "8 songs, 31 takes (Song Seven has no Top take), 1 intro");
  assert.deepStrictEqual(r1.missing, []);
  const prod = await importer.loadProduction(dir);
  const { map } = await importer.loadItemMap(dir, project.guid.toString());
  const all = [];
  (function walk(f) { for (const it of f.items) { if (it.type === "BIN") walk(it); else all.push(it); } })(project.root);
  const byAsset = (assetId) => all.find((i) => i.id === map[assetId]);
  // project item -> { songId, angle name } for every take
  const angleName = Object.fromEntries(prod.angles.map((a) => [a.angleId, a.name]));
  const owner = new Map(prod.takes.map((t) => [byAsset(t.assetId), { songId: t.songId, angle: angleName[t.angleId] }]));
  const take = (songIdx, angle) => byAsset(prod.takes.find((t) => t.songId === prod.songs[songIdx].songId
    && angleName[t.angleId] === angle).assetId);

  // ---- the master: Song One (120 bpm, verse/chorus/verse/chorus, 32 s), a cut every 2 bars cycling the 4 setups,
  //      Glow on the chorus clips, a Gaussian Blur tried on one verse clip
  const ref = new fake.__Sequence(project, "Master Edit");
  project.sequences.push(ref);
  project.active = ref;
  const TI = fake.__TrackItem;
  const v = ref.video[0], a = ref.audio[0];
  const intro = byAsset(prod.assets.find((x) => x.kind === "shared").assetId);
  intro.noAudio = true;
  v.items.push(new TI(v, intro, 0, LEAD, 5, "video"));
  const ANG = ["Wide", "Close", "Side", "Top"];
  for (let k = 0; k < 8; k++) {
    const songT = 4 * k;
    const c = new TI(v, take(0, ANG[k % 4]), LEAD + songT, LEAD + songT + 4, songT + 2, "video");
    if ((songT >= 8 && songT < 16) || songT >= 24) c.chain.comps.push(fake.__EFFECTS["PR.ADBE Glow"]());
    if (k === 5) c.chain.comps.push(fake.__EFFECTS["PR.ADBE Gaussian Blur"]());
    v.items.push(c);
  }
  a.items.push(new TI(a, byAsset(prod.songs[0].audioAssetId), LEAD, LEAD + 32, 0, "audio"));

  const assetIds = await importer.assetIdByProjectItem(dir);
  const snap = await takeSnapshot([ref], { trigger: "analysis", opts: { assetIdByProjectItem: assetIds } });
  const snapPath = path.join(dir, "Metadata/Sequences/final.json");
  fs.mkdirSync(path.dirname(snapPath), { recursive: true });
  fs.writeFileSync(snapPath, JSON.stringify(snap));
  const ar = job("analyze_reference", { productionDir: dir, songId: prod.songs[0].songId, snapshotPath: snapPath,
                                        sequenceId: ref.guid.toString() });
  const blueprint = JSON.parse(fs.readFileSync(ar.blueprintPath, "utf-8"));
  assert.strictEqual(blueprint.slots.filter((s) => s.role === "performance").length, 8);

  // ---- the user's verdicts: the blur is "not my style", every glow is
  const rec = JSON.parse(fs.readFileSync(ar.decisionRecordPath, "utf-8"));
  const looks = rec.decisions.filter((d) => d.kind === "look");
  assert.strictEqual(looks.length, 5, looks.map((d) => d.observed).join(" | "));
  for (const d of looks) {
    job("approve_decision", { productionDir: dir, decisionId: d.decisionId, approved: !/Blur/.test(d.observed) });
  }
  const before = JSON.stringify((await takeSnapshot([ref])).sequences);

  // ---- Adaptive: plan and make all seven other songs
  const targets = prod.songs.slice(1);
  const pr = job("plan_generation", { productionDir: dir, blueprintPath: ar.blueprintPath,
                                      targetSongIds: targets.map((s) => s.songId) });
  assert.strictEqual(pr.plans.length, 7);
  const tGen = Date.now();
  for (const [i, s] of targets.entries()) {
    const planInfo = pr.plans[i];
    const plan = JSON.parse(fs.readFileSync(planInfo.planPath, "utf-8"));
    const music = ids.music[s.songId];
    const tx0 = project.transactions.length;
    const res = await generate(dir, plan, blueprint, { retryDelaysSec: [0] });
    const where = `${s.name}`;
    assert.strictEqual(res.failed.length, 0, `${where}: ${JSON.stringify(res.failed)}`);
    assert.ok(project.transactions.length - tx0 <= 25, `${where}: ${project.transactions.length - tx0} transactions`);
    const gen = project.sequences.find((x) => x.guid.toString() === res.sequenceId);
    assert.strictEqual(gen.name, `${s.name} - StyleCut`);
    const clips = gen.video[0].getTrackItems(1).filter((c) => c.projectItem && c.projectItem.master !== intro && c.projectItem !== intro);
    assert.ok(clips.length >= 3, `${where}: ${clips.length} clips`);
    for (const c of clips) {
      const o = owner.get(c.projectItem.master || c.projectItem);
      assert.ok(o, `${where}: clip at ${c.start} is not a take`);
      assert.strictEqual(o.songId, s.songId, `${where}: clip at ${c.start} uses ${o.angle} from another song`);
      const songT = c.start - LEAD;
      const nearest = music.beatTimes.reduce((b, x) => (Math.abs(x - songT) < Math.abs(b - songT) ? x : b), Infinity);
      assert.ok(Math.abs(nearest - songT) <= FRAME + 1e-6, `${where}: cut at ${songT.toFixed(3)}s is off the beat (${nearest})`);
      assert.ok(!c.chain.comps.some((x) => x.matchName === "PR.ADBE Gaussian Blur"), `${where}: the rejected blur came back`);
      assert.ok(c.end <= LEAD + music.durationSec + FRAME, `${where}: clip runs past the song`);
    }
    assert.ok(clips.some((c) => c.chain.comps.some((x) => x.matchName === "PR.ADBE Glow")), `${where}: glow missing`);
    const song = gen.audio[0].getTrackItems(1)[0];
    assert.strictEqual(song.projectItem.master || song.projectItem, byAsset(s.audioAssetId), `${where}: wrong song audio`);
    if (s.name === "Song Seven") {
      assert.ok(planInfo.warnings.some((w) => /Slot/.test(w)), `Song Seven: missing Top setup not reported: ${planInfo.warnings}`);
      assert.ok(!clips.some((c) => owner.get(c.projectItem.master || c.projectItem).angle === "Top"));
    }
    if (s.name === "Song Four") {
      // the master's intro clip lasts until the verse starts; here that is after the song's own one-bar intro
      const verse = music.sections.find((x) => x.label === "verse");
      const introPl = plan.placements.find((p) => p.role === "shared");
      assert.ok(Math.abs(introPl.endSec - (LEAD + verse.startSec)) <= FRAME, `Song Four intro ends at ${introPl.endSec}`);
    }
    if (s.name === "Song Three") {
      // no second verse (a bridge instead): the master's second-verse clips are left out and say why
      assert.ok(planInfo.warnings.some((w) => /no second verse/.test(w)), `Song Three: ${planInfo.warnings}`);
    }
    const blurSlot = blueprint.slots.find((x) => (x.components || []).some((c) => /Blur/.test(c.matchName)));
    const blurPl = plan.placements.find((p) => p.slotId === blurSlot.slotId);
    if (blurPl) assert.ok(blurPl.warnings.some((w) => /not your style/.test(w)), `${where}: leaving out the blur is not reported`);
    // nothing placed with no length, and clips on a track never overlap
    const vids = plan.placements.filter((p) => p.trackKind === "video" && p.trackIndex === 0).sort((x, y) => x.startSec - y.startSec);
    for (const [k, p] of vids.entries()) {
      assert.ok(p.endSec - p.startSec >= FRAME * 0.99, `${where}: zero-length clip ${p.name}`);
      if (k) assert.ok(vids[k - 1].endSec <= p.startSec + 1e-6, `${where}: overlap at ${p.startSec}`);
    }
  }
  const genSec = (Date.now() - tGen) / 1000;
  assert.strictEqual(JSON.stringify((await takeSnapshot([ref])).sequences), before, "the master must never change");
  assert.strictEqual(project.sequences.filter((x) => x.props["stylecut.role"] === "generated").length, 7);

  // ---- Strict: the master's own cut times in every song, trimmed (never stretched) where a song is shorter
  const ps = job("plan_generation", { productionDir: dir, blueprintPath: ar.blueprintPath,
                                      targetSongIds: targets.map((s) => s.songId), mode: "strict" });
  const refStarts = blueprint.slots.filter((x) => x.role === "performance").map((x) => x.start.absSec);
  for (const [i, s] of targets.entries()) {
    const plan = JSON.parse(fs.readFileSync(ps.plans[i].planPath, "utf-8"));
    const perf = plan.placements.filter((p) => p.role === "performance");
    const dur = ids.music[s.songId].durationSec;
    for (const p of perf) {
      assert.ok(refStarts.some((t) => Math.abs(t - p.startSec) <= FRAME), `${s.name} strict: ${p.startSec} is not a master cut time`);
      assert.ok(p.endSec <= LEAD + dur + FRAME, `${s.name} strict: runs past the song`);
    }
    assert.strictEqual(perf.length, refStarts.filter((t) => t - LEAD < dur).length
      - (s.name === "Song Seven" ? refStarts.filter((t, k) => k % 4 === 3 && t - LEAD < dur).length : 0), `${s.name} strict clip count`);
  }

  // ---- the style profile sees the verdicts (one production: nothing used elsewhere yet)
  const prof = job("editor_profile", { productionDir: dir });
  const blur = prof.profile.preferences.find((p) => /Blur/.test(p.statement));
  assert.ok(blur && blur.status === "not_my_style" && blur.scope === "production", JSON.stringify(prof.profile.preferences));
  assert.deepStrictEqual(prof.hints, {});

  const total = (Date.now() - t0) / 1000;
  // fake Premiere is instant: this guards against work that grows badly with the number of songs, not real speed
  console.log(`scale: 7 songs generated in ${genSec.toFixed(2)} s (fake Premiere), whole test ${total.toFixed(1)} s`);
  assert.ok(genSec < 30, `generation took ${genSec.toFixed(1)} s for 7 songs`);
});
