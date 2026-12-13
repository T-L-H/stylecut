// End-to-end test of the panel modules against the fake Premiere + the real Python backend.
// Run: cd premiere && npm test   (needs the backend venv: ../.venv/bin/python)
const { fake } = require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const path = require("path");
const fs = require("fs");
const os = require("os");
const { execFileSync } = require("child_process");

const importer = require("../src/importer");
const { takeSnapshot } = require("../src/snapshot");
const { LearningSession } = require("../src/learning");
const { generate } = require("../src/generator");
const { probe } = require("../src/capabilities");

const ROOT = path.resolve(__dirname, "../..");
const PY = path.join(ROOT, ".venv/bin/python");
const py = (args) => execFileSync(PY, args, { cwd: path.join(ROOT, "backend"), encoding: "utf-8" });
const job = (type, params) => {
  const out = JSON.parse(py(["-m", "stylecut.cli", "run", type, JSON.stringify(params)]));
  assert.strictEqual(out.state, "succeeded", JSON.stringify(out.error));
  return out.result;
};

test("import -> learning session -> analysis -> plan -> generate", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-prod-"));
  const ids = JSON.parse(py([path.join(__dirname, "make_production.py"), dir]));
  const project = new fake.__Project();
  fake.__project = project;

  // ---- import (twice: second run must not duplicate)
  const r1 = await importer.importProduction(dir);
  assert.strictEqual(r1.imported.length, 7);
  assert.deepStrictEqual(r1.missing, []);
  const r2 = await importer.importProduction(dir);
  assert.strictEqual(r2.imported.length, 0);
  assert.strictEqual(r2.skipped.length, 7);
  const prod = await importer.loadProduction(dir);
  const { map } = await importer.loadItemMap(dir, project.guid.toString());
  const all = [];
  (function walk(f) { for (const it of f.items) { if (it.type === "BIN") walk(it); else all.push(it); } })(project.root);
  const byAsset = (assetId) => all.find((i) => i.id === map[assetId]);
  const takeAsset = (key) => byAsset(prod.takes.find((t) => t.takeId === ids.takes[key]).assetId);
  const song1 = prod.songs[0], song2 = prod.songs[1];

  // ---- reference sequence: intro, wide, close (chorus), wide; song audio on A1
  const ref = new fake.__Sequence(project, "Master Edit");
  project.sequences.push(ref);
  project.active = ref;
  const v = ref.video[0], a = ref.audio[0];
  const TI = fake.__TrackItem;
  const intro = byAsset(prod.assets.find((x) => x.kind === "shared").assetId);
  intro.noAudio = true;  // a silent intro (live: its subclip must be cut without audio)
  v.items.push(new TI(v, intro, 0, 2, 5, "video"));
  v.items.push(new TI(v, takeAsset("Song_One/Wide"), 2, 10, 2, "video"));
  v.items.push(new TI(v, takeAsset("Song_One/Close"), 10, 18, 10, "video"));
  v.items.push(new TI(v, takeAsset("Song_One/Wide"), 18, 26, 18, "video"));
  a.items.push(new TI(a, byAsset(song1.audioAssetId), 2, 26, 0, "audio"));
  // text layers on V2: the chorus lyric (timed to the singing) and the song title
  const textLayer = (start, end, words) => {
    const t = new TI(ref.video[1], null, start, end, 0, "video");
    const glowText = fake.__EFFECTS["PR.ADBE Glow"]();
    t.chain.comps.push(new fake.__Component("AE.ADBE Text", "Text", [new fake.__Param("Source Text", new fake.__MogrtText(words))]), glowText);
    t.name = "Graphic";
    ref.video[1].items.push(t);
    return t;
  };
  textLayer(10, 12, "WE RUN THROUGH THE CITY LIGHTS");
  textLayer(0.5, 1.8, "Song One");
  // ---- learning session with an abandoned experiment and a retained one
  const sess = new LearningSession(dir, prod.production.productionId, { intervalSec: 3600 });
  await sess.start(ref);
  assert.ok(fake.__listeners.length >= 6, "listeners attached");
  const chorus = v.items[2];
  chorus.chain.comps.push(fake.__EFFECTS["PR.ADBE Gaussian Blur"]());   // try blur
  fake.__emit(v, fake.Constants.VideoTrackEvent.TRACK_CHANGED, { name: "x" });
  await sess.snapshot("event");
  chorus.chain.comps.pop();                                             // remove blur (abandoned)
  await sess.snapshot("event");
  const glow = fake.__EFFECTS["PR.ADBE Glow"]();
  const radius = glow.params[0];
  radius.timeVarying = true;
  radius.kfs = [new fake.__Keyframe(10, fake.TickTime.createWithSeconds(10)), new fake.__Keyframe(40, fake.TickTime.createWithSeconds(14))];
  chorus.chain.comps.push(glow);                                        // keep glow
  ref.hasMask = true;                                                   // ...and an Object Mask on the performer
  await sess.snapshot("event");
  await sess.bookmark("glow on the chorus", "technique");
  await sess.stop();
  assert.strictEqual(fake.__listeners.length, 0, "listeners detached");
  const sdir = path.join(dir, "Metadata/LearningSessions", sess.session.sessionId);
  assert.ok(fs.readFileSync(path.join(sdir, "events.jsonl"), "utf-8").includes("VideoTrackEvent.TRACK_CHANGED"));
  assert.ok(fs.readdirSync(path.join(sdir, "snapshots")).length >= 4);

  // ---- backend: session analysis
  job("analyze_session", { productionDir: dir, sessionId: sess.session.sessionId });
  const analysis = JSON.parse(fs.readFileSync(path.join(sdir, "analysis.json"), "utf-8"));
  const exp = analysis.experiments.find((e) => e.subject.includes("Gaussian Blur"));
  assert.ok(exp, JSON.stringify(analysis.experiments));
  assert.strictEqual(exp.subjectStatuses["PR.ADBE Gaussian Blur#0"], "abandoned");
  assert.strictEqual(exp.subjectStatuses["PR.ADBE Glow#0"], "retained");

  // ---- lyrics: reference from an LRC file, target aligned to Premiere's (simulated) transcript
  const lyricsMod = require("../src/lyrics");
  job("set_lyrics", { productionDir: dir, songId: song1.songId,
                      lrc: "[00:00.00]Verse words here\n[00:08.00]We run through the city lights\n[00:12.00]Hold on\n" });
  byAsset(song2.audioAssetId).__speech = JSON.stringify({ segments: [{ words: [
    ["other", 0.2], ["verse", 0.7], ["dansing", 9.7], ["in", 10.2], ["the", 10.5], ["pouring", 10.9], ["rain", 11.6],
    ["again", 14.0], ["and", 14.5], ["again", 15.0]].map(([text, s]) => ({ text, start: Math.round(s * 1000), duration: 300 })) }] });
  const tjson = await lyricsMod.songTranscriptJSON(dir, song2.audioAssetId);
  const lr = job("set_lyrics", { productionDir: dir, songId: song2.songId, transcriptJson: tjson,
                                 lyricsText: "Other verse\nDancing in the pouring rain\nAgain and again" });
  assert.strictEqual(lr.lines, 3);

  // ---- reference analysis (final snapshot tagged with asset ids)
  const assetIds = await importer.assetIdByProjectItem(dir);
  const snap = await takeSnapshot([ref], { trigger: "analysis", opts: { assetIdByProjectItem: assetIds } });
  const snapPath = path.join(dir, "Metadata/Sequences/final.json");
  fs.mkdirSync(path.dirname(snapPath), { recursive: true });
  fs.writeFileSync(snapPath, JSON.stringify(snap));
  const ar = job("analyze_reference", { productionDir: dir, songId: song1.songId, sessionId: sess.session.sessionId,
                                        snapshotPath: snapPath, sequenceId: ref.guid.toString() });
  const blueprint = JSON.parse(fs.readFileSync(ar.blueprintPath, "utf-8"));
  const roles = blueprint.slots.filter((s) => s.trackKind === "video").map((s) => s.role);
  assert.deepStrictEqual(roles, ["shared", "performance", "performance", "performance", "text", "text"]);
  const techs = JSON.parse(fs.readFileSync(ar.techniquesPath, "utf-8")).techniques;
  assert.ok(techs.some((t) => t.name === "Glow"), techs.map((t) => t.name).join(","));
  assert.ok(!techs.some((t) => t.name.includes("Blur")), "abandoned effect must not become a technique");

  // ---- plan for Song Two and generate
  const pr = job("plan_generation", { productionDir: dir, blueprintPath: ar.blueprintPath, targetSongIds: [song2.songId] });
  const plan = JSON.parse(fs.readFileSync(pr.plans[0].planPath, "utf-8"));
  const before = JSON.stringify((await takeSnapshot([ref])).sequences);
  // Strict stale mode: every wrapper dies at every transaction (worst case seen live in 27.0). The generator must
  // never touch a wrapper from before a transaction: no refused calls at all, not even ones a retry would recover.
  const walk0 = fake.__getItemsCalls;
  await require("../src/ppro").allProjectItems(project);
  const oneWalk = fake.__getItemsCalls - walk0;
  fake.__strictStale = true; fake.__staleHits = 0;
  const calls0 = fake.__getItemsCalls;
  const tx0 = project.transactions.length;
  let res;
  try { res = await generate(dir, plan, blueprint, { retryDelaysSec: [0] }); } finally { fake.__strictStale = false; }
  // Live 27.0: walking the bins while clips are edited makes Premiere refuse edits: a fixed number of walks per run
  // (start, finding the subclips, again for silent clips, their bin), never one per clip.
  assert.ok(fake.__getItemsCalls - calls0 <= 4 * oneWalk, `bins walked ${fake.__getItemsCalls - calls0} times (one walk = ${oneWalk})`);
  // Phases, not clips: a fixed handful of transactions however many clips the plan has.
  const genTx = project.transactions.slice(tx0);
  assert.ok(genTx.length <= 25, `${genTx.length} transactions: ${genTx.join(", ")}`);
  assert.strictEqual(res.failed.length, 0, JSON.stringify(res.failed));
  assert.strictEqual(fake.__staleHits, 0, `a wrapper was used after a transaction: ${fake.__staleWhere}`);
  assert.strictEqual(res.staleRetries, 0);
  const gen = project.sequences.find((s) => s.guid.toString() === res.sequenceId);
  assert.strictEqual(gen.name, "Song Two - StyleCut");
  assert.strictEqual(gen.props["stylecut.role"], "generated");
  const clips = gen.video[0].getTrackItems(1);
  assert.strictEqual(clips.length, 4);
  // chorus of Song Two starts after 6 bars at 150 bpm (9.6 s) + 2 s intro
  const ch = clips.find((c) => Math.abs(c.start - 11.6) < 1 / 30);
  assert.ok(ch, clips.map((c) => c.start).join(","));
  assert.strictEqual(ch.projectItem.master, takeAsset("Song_Two/Close")); // a subclip of the target song's own take
  assert.ok(ch.projectItem.parent.name === "Song Two - StyleCut", "subclips filed in a bin of their own");
  assert.ok(Math.abs(ch.inP - (9.6 + 2.0)) < 1 / 30, `lip-sync in point ${ch.inP}`);
  // the chorus clip gets an Object Mask: its effects wait until UI Assist made the mask (clean picture to select)
  assert.ok(!ch.chain.comps.some((c) => c.matchName === "PR.ADBE Glow"), "effects held back until the mask is made");
  const maskStep = res.uiAssist.find((u) => u.action === "object_mask");
  assert.ok(maskStep && maskStep.deferEffects, "mask step carries the held-back effects");
  await require("../src/generator").applyDeferredEffects(maskStep.sequenceId, [maskStep.deferEffects]);
  const g = ch.chain.comps.find((c) => c.matchName === "PR.ADBE Glow");
  assert.ok(g, "glow rebuilt after the mask");
  assert.strictEqual(g.params[0].kfs.length, 2, "keyframes rebuilt");
  assert.ok(!ch.chain.comps.some((c) => c.matchName === "PR.ADBE Gaussian Blur"), "abandoned blur not reproduced");
  // Object Mask: traced to the chorus clip in the reference, flagged on the generated chorus clip only
  assert.deepStrictEqual(res.uiAssist.map((u) => [u.action, Math.round(u.atSec * 30)]), [["object_mask", Math.round(11.6 * 30)]]);
  assert.ok(res.uiAssist[0].subject, "subject position attached for the click");
  // ---- text: target words at the target's sung time, styling (Glow) kept, title swapped
  const texts = gen.video[1].getTrackItems(1).map((t) => ({ start: t.start, end: t.end,
    text: t.chain.comps.find((c) => c.matchName === "AE.ADBE Text").params[0].static.getText(),
    glow: t.chain.comps.some((c) => c.matchName === "PR.ADBE Glow") }));
  const lyricLayer = texts.find((t) => t.text === "DANCING IN THE POURING RAIN");
  assert.ok(lyricLayer, JSON.stringify(texts));
  assert.ok(Math.abs(lyricLayer.start - 11.7) < 1 / 30 && Math.abs(lyricLayer.end - 16.0) < 1 / 30, JSON.stringify(lyricLayer));
  assert.ok(lyricLayer.glow, "text styling/effects kept");
  assert.ok(texts.some((t) => t.text === "Song Two"), "title replaced");
  assert.strictEqual(texts.length, 2);
  const refTexts = ref.video[1].getTrackItems(1).map((t) => t.chain.comps[2].params[0].static.getText());
  assert.deepStrictEqual(refTexts.sort(), ["Song One", "WE RUN THROUGH THE CITY LIGHTS"], "reference text untouched");
  const songClip = gen.audio[0].getTrackItems(1)[0];
  assert.strictEqual(songClip.projectItem.master, byAsset(song2.audioAssetId));
  // ---- the reference sequence is untouched
  const after = JSON.stringify((await takeSnapshot([ref])).sequences);
  assert.ok(after === before, "generation must not change the reference sequence");

  // ---- UI assist round trip with a fake StyleCut Bridge
  const { runUIAssist } = require("../src/uiassist");
  const root = path.join(dir, "root");
  const inbox = path.join(root, ".backend/uiassist/inbox"), outbox = path.join(root, ".backend/uiassist/outbox");
  const requests = [], looks = [];
  const bridge = setInterval(() => {
    if (!fs.existsSync(inbox)) return;
    for (const f of fs.readdirSync(inbox).filter((x) => x.endsWith(".json"))) {
      const req = JSON.parse(fs.readFileSync(path.join(inbox, f), "utf-8"));
      fs.unlinkSync(path.join(inbox, f));
      fs.mkdirSync(outbox, { recursive: true });
      if (req.lookOnly) {   // only looking for the frame to mask on: a person filling a fifth of the picture
        looks.push(req);
        fs.writeFileSync(path.join(outbox, `${req.requestId}.json`), JSON.stringify({ requestId: req.requestId, status: "done", detail: "person detected", subjectShare: 0.2, onPersonDetected: true }));
        continue;
      }
      requests.push(req);
      // simulate Premiere after the click: the selected clip gets a mask effect, the sequence reports a mask
      const target = gen.video[req.trackIndex].getTrackItems(1).find((c) => req.atSec >= c.start - 0.01 && req.atSec < c.end);
      target.chain.comps.push(new fake.__Component("AE.ADBE Object Mask", "Object Mask", []));
      gen.hasMask = true;
      fs.mkdirSync(outbox, { recursive: true });
      fs.writeFileSync(path.join(outbox, `${req.requestId}.json`), JSON.stringify({ requestId: req.requestId, status: "done", detail: "ok" }));
    }
  }, 50);
  try {
    await assert.rejects(runUIAssist(root, { ...res, sequenceId: ref.guid.toString() }, plan, ref.guid.toString()), /reference/);
    const ua = await runUIAssist(root, res, plan, ref.guid.toString());
    assert.strictEqual(ua[0].status, "verified", JSON.stringify(ua));
    assert.strictEqual(requests.length, 1);
    assert.strictEqual(looks.length, 6, "frames looked at before the mask click");
    assert.ok(looks.every((l) => !l.tracking), "a look never tracks");
    assert.strictEqual(requests[0].sequenceId, res.sequenceId);
    assert.notStrictEqual(requests[0].sequenceId, requests[0].referenceSequenceId);
    assert.ok(requests[0].subject && requests[0].frameWidth === 1080);
  } finally { clearInterval(bridge); }

  // ---- the master's mask was on Opacity: the mask is made first, then (after the pass's last mask) moved onto Opacity.
  // Live 27.0 (run 10): moving a mask started minutes of background work that blocked the next masks.
  {
    const sent = [];
    const bridgeA = setInterval(() => {
      if (!fs.existsSync(inbox)) return;
      for (const f of fs.readdirSync(inbox).filter((x) => x.endsWith(".json"))) {
        const req = JSON.parse(fs.readFileSync(path.join(inbox, f), "utf-8"));
        fs.unlinkSync(path.join(inbox, f));
        fs.mkdirSync(outbox, { recursive: true });
        if (req.lookOnly) {
          fs.writeFileSync(path.join(outbox, `${req.requestId}.json`), JSON.stringify({ requestId: req.requestId, status: "done", detail: "person detected", subjectShare: 0.2, onPersonDetected: true }));
          continue;
        }
        sent.push(req);
        fs.writeFileSync(path.join(outbox, `${req.requestId}.json`), JSON.stringify(req.assignOnly
          ? { requestId: req.requestId, status: "done", detail: "mask dragged onto Opacity", maskAssigned: true }
          : { requestId: req.requestId, status: "done", detail: "Object Mask created at the person detected", maskSeen: true }));
      }
    }, 50);
    try {
      const one = { ...res, uiAssist: res.uiAssist.filter((u) => u.action === "object_mask").slice(0, 1)
                                     .map((u) => ({ ...u, status: "pending", assignTo: "opacity" })) };
      const [u] = await runUIAssist(root, one, plan, ref.guid.toString());
      assert.deepStrictEqual(sent.map((r) => [!!r.assignOnly, r.assignTo]), [[false, undefined], [true, "opacity"]]);
      // every field the Bridge's request format requires (UIAssistRequest): a missing one blocked its inbox (run 11)
      for (const r of sent) for (const k of ["requestId", "action", "sequenceId", "referenceSequenceId", "slotId", "atSec", "trackIndex", "frameWidth", "frameHeight"])
        assert.ok(r[k] !== undefined && r[k] !== null, `${k} missing in ${JSON.stringify(r)}`);
      assert.ok(u.assigned && u.status === "verified" && /Opacity/.test(u.detail), JSON.stringify(u));
    } finally { clearInterval(bridgeA); }
  }

  // ---- crash recovery: every step saves the project and writes a checkpoint; after a crash (run.json still "running")
  // the panel carries on from the first step not done, and never runs a finished step again.
  {
    const { pendingResume } = require("../src/uiassist");
    const sent = [];
    const bridgeR = setInterval(() => {
      if (!fs.existsSync(inbox)) return;
      for (const f of fs.readdirSync(inbox).filter((x) => x.endsWith(".json"))) {
        const req = JSON.parse(fs.readFileSync(path.join(inbox, f), "utf-8"));
        fs.unlinkSync(path.join(inbox, f));
        fs.mkdirSync(outbox, { recursive: true });
        if (!req.lookOnly) sent.push(req);
        fs.writeFileSync(path.join(outbox, `${req.requestId}.json`), JSON.stringify(req.lookOnly
          ? { requestId: req.requestId, status: "done", detail: "person detected", subjectShare: 0.2, onPersonDetected: true }
          : req.assignOnly ? { requestId: req.requestId, status: "done", detail: "mask dragged onto Opacity", maskAssigned: true }
          : { requestId: req.requestId, status: "done", detail: "Object Mask created", maskSeen: true }));
      }
    }, 50);
    try {
      const masks = res.uiAssist.filter((u) => u.action === "object_mask").slice(0, 1);
      // run 16: this mask was made before the crash and was still waiting to be moved onto Opacity
      const done = { ...masks[0], slotId: "done-before-crash", status: "unverified", maskMade: true, assignTo: "opacity", assignPending: true };
      const todo = { ...masks[0], status: "pending", assignTo: "opacity" };
      const crashed = { ...res, uiAssist: [done, todo] };
      const proj = await require("premierepro").Project.getActiveProject();
      const saves0 = proj.saves || 0;
      // the panel died mid-run: run.json says running, the checkpoint is fresh
      fs.writeFileSync(path.join(root, ".backend", "uiassist", "run.json"), JSON.stringify({ state: "running" }));
      fs.writeFileSync(path.join(root, ".backend", "uiassist", "resume.json"),
                       JSON.stringify({ result: crashed, referenceSequenceId: ref.guid.toString(), songId: "s1", at: new Date().toISOString() }));
      const cp = await pendingResume(root);
      assert.ok(cp && cp.songId === "s1");
      await runUIAssist(root, cp.result, plan, cp.referenceSequenceId, { resume: true, resumeInfo: { songId: "s1" } });
      assert.deepStrictEqual(sent.filter((r) => !r.assignOnly).map((r) => r.slotId), [todo.slotId], "only the step not done runs again; the made mask is not made twice");
      assert.deepStrictEqual(sent.filter((r) => r.assignOnly).map((r) => r.slotId).sort(), [todo.slotId, "done-before-crash"].sort(),
                             "the mask made before the crash is moved onto Opacity too");
      assert.ok(cp.result.uiAssist.every((u) => u.assigned), JSON.stringify(cp.result.uiAssist.map((u) => [u.slotId, u.assigned, u.detail])));
      assert.ok((proj.saves || 0) - saves0 >= 2, "saved at the start and after the step");
      const run = JSON.parse(fs.readFileSync(path.join(root, ".backend", "uiassist", "run.json"), "utf-8"));
      assert.strictEqual(run.state, "done");
      assert.ok(run.resumed);
      assert.strictEqual(await pendingResume(root), null, "a finished run is not resumed again");
    } finally { clearInterval(bridgeR); }
  }

  // ---- words the API cannot read: the Bridge reads them on screen, the backend picks the new words, the Bridge types
  const wordClip = gen.video[1].getTrackItems(1)[0];
  const typedReqs = [];
  const bridgeT = setInterval(() => {
    if (!fs.existsSync(inbox)) return;
    for (const f of fs.readdirSync(inbox).filter((x) => x.endsWith(".json"))) {
      const req = JSON.parse(fs.readFileSync(path.join(inbox, f), "utf-8"));
      fs.unlinkSync(path.join(inbox, f));
      typedReqs.push(req.text);
      const box = { x: 100, y: 100, width: 200, height: 50 };
      fs.mkdirSync(outbox, { recursive: true });
      fs.writeFileSync(path.join(outbox, `${req.requestId}.json`), JSON.stringify(req.text
        ? { requestId: req.requestId, status: "done", detail: `typed "${req.text}"`, boxBefore: box, textSeen: true }
        : { requestId: req.requestId, status: "done", detail: "measured", boxBefore: box, textRead: "WE RUN" }));
    }
  }, 50);
  try {
    const word = () => ({ slotId: "w", name: "word", action: "set_text", text: null, readFirst: true, original: null,
                atSec: wordClip.start, endSec: wordClip.end, trackIndex: 1, sequenceId: res.sequenceId, status: "pending" });
    const asked = [];
    const chooseWords = async (u, seen) => { asked.push(seen); return { changed: true, text: "DANCING", kind: "lyric_words", confidence: "high", note: "" }; };
    const [u] = await runUIAssist(root, { ...res, uiAssist: [word()] }, plan, ref.guid.toString(), { chooseWords, askPhone: false });
    assert.deepStrictEqual(asked, ["WE RUN"]);
    assert.strictEqual(u.original, "WE RUN");
    assert.strictEqual(u.text, "DANCING");
    // measures (a frame where the word stands still, then reads it) before typing, and types once
    const at = typedReqs.indexOf("DANCING");
    assert.ok(at > 0 && typedReqs.slice(0, at).every((t) => t === ""), JSON.stringify(typedReqs));
    assert.strictEqual(typedReqs.filter((t) => t === "DANCING").length, 1);
    assert.strictEqual(u.status, "verified", JSON.stringify(u));
    // a word that is not sung (kept) is not typed
    typedReqs.length = 0;
    const keep = async () => ({ changed: false, text: "WE RUN", kind: "static", note: "unchanged" });
    const [k] = await runUIAssist(root, { ...res, uiAssist: [word()] }, plan, ref.guid.toString(), { chooseWords: keep, askPhone: false });
    assert.ok(typedReqs.length >= 1 && typedReqs.every((t) => t === ""), JSON.stringify(typedReqs));
    assert.strictEqual(k.status, "verified");
  } finally { clearInterval(bridgeT); }

  // ---- the watcher: a step the rules could not verify is shown to it with the Bridge's picture; "retry" runs it again
  let calls = 0;
  const bridgeW = setInterval(() => {
    if (!fs.existsSync(inbox)) return;
    for (const f of fs.readdirSync(inbox).filter((x) => x.endsWith(".json"))) {
      const req = JSON.parse(fs.readFileSync(path.join(inbox, f), "utf-8"));
      fs.unlinkSync(path.join(inbox, f));
      calls += 1;
      const first = calls === 1;   // the first time another app is in front: nothing could be read
      fs.writeFileSync(path.join(outbox, `${req.requestId}.json`), JSON.stringify({
        requestId: req.requestId, status: "done", detail: "measured", boxBefore: { x: 1, y: 1, width: 9, height: 9 },
        textRead: first ? null : "WE RUN", afterImage: `/tmp/after-${calls}.png`, frontApp: first ? "Claude" : "Adobe Premiere Pro 2027" }));
    }
  }, 50);
  try {
    const shown = [];
    const watch = async (steps) => {
      shown.push(...steps);
      return { available: true, results: Object.fromEntries(steps.map((st) => [st.id, { aiUsed: true, verdict: "not_done",
        seen: "A Claude window covers Premiere.", cause: "covered_by_other_app", recovery: "retry", tellUser: "Another app was in front." }])) };
    };
    const keep = async () => ({ changed: false, text: "WE RUN", kind: "static", note: "unchanged" });
    // refBox known (a retry keeps it), so no frame search runs first and the read below is the step's first request
    const w = { slotId: "w2", name: "word", action: "set_text", text: null, readFirst: true, atSec: wordClip.start, endSec: wordClip.end,
                refBox: { x: 1, y: 1, width: 9, height: 9 },
                trackIndex: 1, sequenceId: res.sequenceId, status: "pending" };
    const [u] = await runUIAssist(root, { ...res, uiAssist: [w] }, plan, ref.guid.toString(), { chooseWords: keep, askPhone: false, watch });
    assert.strictEqual(shown.length, 1, "only the step that failed is shown");
    assert.strictEqual(shown[0].image, "/tmp/after-1.png");
    assert.strictEqual(shown[0].frontApp, "Claude");
    assert.match(shown[0].goal, /word/);
    assert.strictEqual(u.retried, true);
    assert.strictEqual(u.status, "verified", JSON.stringify(u));
    assert.strictEqual(u.watcher.cause, "covered_by_other_app");
  } finally { clearInterval(bridgeW); }

  // ---- phone review loop: the Bridge cannot place the mask → the phone is asked to tap the performer → the mask is
  // made where the user tapped (and tracked) → the phone is asked to confirm it → approved
  const { handleAnswers } = require("../src/uiassist");
  const reviewDir = path.join(root, ".backend/review");
  const requests2 = [];
  const bridge2 = setInterval(() => {
    if (!fs.existsSync(inbox)) return;
    for (const f of fs.readdirSync(inbox).filter((x) => x.endsWith(".json"))) {
      const req = JSON.parse(fs.readFileSync(path.join(inbox, f), "utf-8"));
      fs.unlinkSync(path.join(inbox, f));
      requests2.push(req);
      const tapped = !!req.clickNorm;
      fs.writeFileSync(path.join(outbox, `${req.requestId}.json`), JSON.stringify({
        requestId: req.requestId, status: tapped ? "done" : "needs_user", maskSeen: tapped, tracked: tapped,
        detail: tapped ? "Object Mask created at the point tapped on the phone; tracked both" : "no person found",
        frameImage: `${tapped ? "mask" : "frame"}-${req.requestId}.jpg` }));
    }
  }, 50);
  const answer = (itemId, a) => {
    fs.mkdirSync(path.join(reviewDir, "answers"), { recursive: true });
    fs.writeFileSync(path.join(reviewDir, "answers", `${itemId}.json`), JSON.stringify({ itemId, answeredAt: "now", ...a }));
  };
  const item = (id) => JSON.parse(fs.readFileSync(path.join(reviewDir, "items", `${id}.json`), "utf-8"));
  try {
    const one = { ...res, uiAssist: res.uiAssist.filter((u) => u.action === "object_mask").slice(0, 1)
                                   .map((u) => ({ ...u, status: "pending", tracking: "both", assignTo: "opacity" })) };
    const ua2 = await runUIAssist(root, one, plan, ref.guid.toString());
    const u = ua2[0];
    assert.strictEqual(u.status, "unverified");
    const asked = item(u.reviewItemId);
    assert.strictEqual(asked.kind, "tap_subject");
    assert.ok(asked.image.startsWith("frame-") && asked.state === "open" && asked.context.frameSec >= u.atSec);
    assert.ok(!asked.context.referenceSequenceIds.includes(asked.context.sequenceId));
    assert.deepStrictEqual(await handleAnswers(root), []);           // nothing answered yet
    answer(u.reviewItemId, { choice: "point", point: { x: 0.8, y: 0.6 } });
    const lines = await handleAnswers(root);
    assert.match(lines[0], /mask made where you tapped and tracked/);
    const tapReq = requests2[requests2.length - 1];
    assert.deepStrictEqual(tapReq.clickNorm, { x: 0.8, y: 0.6 });
    assert.strictEqual(tapReq.tracking, "both");
    // the master's mask was on Opacity: made first (no move while other masks are still to make), then moved there
    assert.strictEqual(requests2[0].assignTo, undefined);
    assert.strictEqual(tapReq.assignTo, "opacity");   // a mask made from the phone's tap is moved at once
    assert.notStrictEqual(tapReq.sequenceId, ref.guid.toString());
    assert.strictEqual(item(u.reviewItemId).state, "handled");
    const confirmId = fs.readdirSync(path.join(reviewDir, "items")).map((f) => f.slice(0, -5))
      .find((id) => item(id).kind === "confirm" && item(id).state === "open");
    assert.ok(confirmId && item(confirmId).image.startsWith("mask-"));
    answer(confirmId, { choice: "approve" });
    assert.match((await handleAnswers(root))[0], /mask approved/);
    assert.strictEqual(item(confirmId).outcome, "approved");
    assert.deepStrictEqual(await handleAnswers(root), []);           // each answer is acted on once
  } finally { clearInterval(bridge2); }

  // ---- watch and approve: preview to the phone, "Needs changes" keeps the note, "Approve export" exports for real
  {
    const { askForApproval } = require("../src/approval");
    const preset = path.join(dir, "test.epr");
    fs.writeFileSync(preset, "<fake/>");
    const opts = { previewPreset: preset, exportOpts: { pollMs: 20, stableSec: 0.2, presetPath: preset } };
    await assert.rejects(askForApproval(root, { sequenceId: ref.guid.toString(), productionDir: dir, referenceSequenceIds: [ref.guid.toString()], ...opts }),
                         /reference sequence/);
    const a1 = await askForApproval(root, { sequenceId: res.sequenceId, productionDir: dir, songName: "Song Two",
                                            referenceSequenceIds: [ref.guid.toString()], ...opts });
    const w = item(a1.itemId);
    assert.strictEqual(w.kind, "watch_edit");
    assert.ok(fs.existsSync(path.join(reviewDir, "media", w.video)) && w.video.endsWith(".mp4"));
    assert.strictEqual(fake.__exports[fake.__exports.length - 1].type, fake.Constants.ExportType.IMMEDIATELY);
    answer(a1.itemId, { choice: "changes", note: "cut to the close-up sooner" });
    assert.match((await handleAnswers(root))[0], /changes requested/);
    assert.match(fs.readFileSync(path.join(reviewDir, "feedback.jsonl"), "utf-8"), /close-up sooner/);
    assert.ok(!fs.existsSync(path.join(dir, "Exports")), "nothing exported for a change request");
    // final export uses the real preset lookup unless one is given: give it through the item flow's defaults
    const approval = require("../src/approval");
    const a2 = await askForApproval(root, { sequenceId: res.sequenceId, productionDir: dir, referenceSequenceIds: [ref.guid.toString()], ...opts });
    answer(a2.itemId, { choice: "approve" });
    const line = await approval.handleWatchAnswer(root, item(a2.itemId), { choice: "approve" }, { finalPreset: preset, exportOpts: { pollMs: 20, stableSec: 0.2 } });
    assert.match(line, /exported to/);
    const exported = fs.readdirSync(path.join(dir, "Exports"));
    assert.strictEqual(exported.length, 1);
    assert.strictEqual(fs.statSync(path.join(dir, "Exports", exported[0])).size, 1500);
    assert.match(item(a2.itemId).outcome, /^exported: /);
    // a second approval of the same sequence never overwrites: " (2)"
    const a3 = await askForApproval(root, { sequenceId: res.sequenceId, productionDir: dir, referenceSequenceIds: [ref.guid.toString()], ...opts });
    await approval.handleWatchAnswer(root, item(a3.itemId), { choice: "approve" }, { finalPreset: preset, exportOpts: { pollMs: 20, stableSec: 0.2 } });
    assert.ok(fs.readdirSync(path.join(dir, "Exports")).some((f) => f.endsWith(" (2).mp4")));
    assert.strictEqual(item(a3.itemId).state, "handled");
  }

  // ---- "What I learned" on the phone: master preview exported (read only), one question with every decision,
  //      verdicts applied through the backend, the rest asked again with the same clips
  {
    const { askDecisionReview } = require("../src/decisionReview");
    const preset = path.join(dir, "test.epr");
    const recPath = path.join(dir, "Metadata", "DecisionRecord.json");
    const record = JSON.parse(fs.readFileSync(recPath, "utf-8"));
    assert.ok(record.decisions.length >= 3);
    const runJob = async (name, params) => job(name, params);
    // Premiere's export is faked with a real vertical movie, so the backend's shrink step runs for real
    const vertical = path.join(dir, "vertical-export.mp4");
    execFileSync("ffmpeg", ["-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=30:duration=2",
      "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", vertical]);
    fake.__exportVideo = vertical;
    const refBefore = JSON.stringify((await takeSnapshot([ref])).sequences);
    const id = await askDecisionReview(root, { productionDir: dir, record, referenceSequenceId: ref.guid.toString(), runJob,
                                               exportOpts: { pollMs: 20, stableSec: 0.2, presetPath: preset } });
    assert.strictEqual(JSON.stringify((await takeSnapshot([ref])).sequences), refBefore, "the master is only read");
    const q = item(id);
    assert.strictEqual(q.kind, "review_decisions");
    assert.strictEqual(q.entries.length, record.decisions.length);
    const masterPreview = path.join(reviewDir, "media", `master-${record.recordId}.mp4`);
    assert.ok(fs.existsSync(masterPreview));
    const dims = execFileSync("ffprobe", ["-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
      "-of", "csv=p=0", masterPreview], { encoding: "utf-8" }).trim();
    assert.strictEqual(dims, "720,1280", "a vertical edit stays vertical on the phone");
    assert.ok(!fs.readdirSync(path.join(reviewDir, "media")).some((f) => /-full-\d+\.mp4$/.test(f)), "full-size export removed");
    fake.__exportVideo = null;
    const [first, second] = q.entries;
    answer(id, { choice: "save", verdicts: { [first.id]: true, [second.id]: false } });
    assert.deepStrictEqual(await handleAnswers(root), [], "needs the backend: left for later");
    const lines = await handleAnswers(root, { runJob });
    assert.match(lines[0], /1 marked my style, 1 not my style.*still to review/);
    const after = JSON.parse(fs.readFileSync(recPath, "utf-8")).decisions;
    assert.strictEqual(after.find((d) => d.decisionId === first.id).approved, true);
    assert.strictEqual(after.find((d) => d.decisionId === second.id).approved, false);
    assert.strictEqual(item(id).state, "handled");
    const again = fs.readdirSync(path.join(reviewDir, "items")).map((f) => item(f.slice(0, -5)))
      .find((x) => x.kind === "review_decisions" && x.state === "open");
    assert.ok(again && again.entries.length === record.decisions.length - 2 && !again.entries.some((e) => e.id === first.id));
  }

  // ---- Strict or Adaptive on the phone: two rough cuts from the source files (Premiere not used), the answer sets the mode
  {
    const { askModeCompare } = require("../src/modeCompare");
    const runJob = async (name, params) => job(name, params);
    // Premiere's export is faked with a real vertical movie, so the backend's shrink step runs for real
    const vertical = path.join(dir, "vertical-export.mp4");
    execFileSync("ffmpeg", ["-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=30:duration=2",
      "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", vertical]);
    fake.__exportVideo = vertical;
    const refBefore = JSON.stringify((await takeSnapshot([ref])).sequences);
    const seqCount = project.sequences.length;
    const r = await askModeCompare(root, { productionDir: dir, blueprintPath: ar.blueprintPath, songId: song2.songId, runJob });
    assert.strictEqual(JSON.stringify((await takeSnapshot([ref])).sequences), refBefore);
    assert.strictEqual(project.sequences.length, seqCount, "no sequence is made for a preview");
    const q = fs.readdirSync(path.join(reviewDir, "items")).map((f) => item(f.slice(0, -5)))
      .find((x) => x.kind === "compare" && x.state === "open");
    assert.deepStrictEqual(q.entries.map((e) => e.id), ["adaptive", "strict"]);
    for (const e of q.entries) assert.ok(fs.existsSync(path.join(reviewDir, "media", e.video)), e.video);
    assert.match(q.detail, /Rough cut/);
    assert.ok(r.songName);
    answer(q.itemId, { choice: "option:strict" });
    assert.deepStrictEqual(await handleAnswers(root), ["Mode: Strict chosen on the phone"]);
    assert.strictEqual(item(q.itemId).state, "handled");
  }

  // ---- a 16:9 version of the same song: frame changes, clips get subject-aware Motion values
  const pr2 = job("plan_generation", { productionDir: dir, blueprintPath: ar.blueprintPath, targetSongIds: [song2.songId],
                                       aspectRatio: { width: 16, height: 9 } });
  const plan2 = JSON.parse(fs.readFileSync(pr2.plans[0].planPath, "utf-8"));
  assert.deepStrictEqual(plan2.targetFrame, { width: 1920, height: 1080 });
  fake.__strictStale = true; fake.__staleHits = 0;
  let res2;
  try { res2 = await generate(dir, plan2, blueprint, { retryDelaysSec: [0] }); } finally { fake.__strictStale = false; }
  assert.strictEqual(fake.__staleHits, 0, "a wrapper was used after a transaction (16:9)");
  assert.strictEqual(res2.failed.length, 0, JSON.stringify(res2.failed));
  const gen2 = project.sequences.find((s) => s.guid.toString() === res2.sequenceId);
  assert.strictEqual(gen2.w, 1920);
  assert.strictEqual(gen2.h, 1080);
  const perf = gen2.video[0].getTrackItems(1).find((c) => c.projectItem.master === takeAsset("Song_Two/Close"));
  const motion = perf.chain.comps.find((c) => c.matchName === "AE.ADBE Motion");
  assert.ok(Math.abs(motion.params[1].static - 177.778) < 0.01, `scale ${motion.params[1].static}`);  // cover 1920/1080
  const after2 = JSON.stringify((await takeSnapshot([ref])).sequences);
  assert.ok(after2 === before, "UI assist and the second generation must not change the reference sequence");

  // ---- the strict mode itself: a wrapper held across a transaction is refused, a fresh one works
  fake.__strictStale = true;
  try {
    const pj = await fake.Project.getActiveProject();
    const held = await pj.getSequence(fake.Guid.fromString(res.sequenceId));
    pj.lockedAccess(() => pj.executeTransaction(() => {}, "noop"));
    await assert.rejects(async () => held.getVideoTrackCount(), /no longer valid/);
    const fresh = await (await fake.Project.getActiveProject()).getSequence(fake.Guid.fromString(res.sequenceId));
    assert.ok((await fresh.getVideoTrackCount()) >= 2);
  } finally { fake.__strictStale = false; }

  const caps = await probe();
  assert.strictEqual(caps.api["ObjectMaskUtils.hasObjectMask"], true);
  assert.strictEqual(caps.events.undoRedo, false);
});

test("an incomplete track item list (live 27.0: null entries while Premiere is busy) is retried, not reported", async () => {
  const { Live, Report, itemCovering } = require("../src/generator");
  fake.__project = fake.__project || new fake.__Project();
  const item = { getStartTime: async () => fake.TickTime.createWithSeconds(1), getEndTime: async () => fake.TickTime.createWithSeconds(3) };
  let calls = 0;
  const track = { getTrackItems: () => (++calls === 1 ? [item, null] : [item]) };
  const report = new Report({ warnings: [] });
  const live = new Live(null, report, { delays: [0, 0] });
  const found = await live.read("find", async () => itemCovering(track, 2));
  assert.strictEqual(found, item);
  assert.strictEqual(report.staleRetries, 1);
});

test("nested sequences (the user's one-take style): every nest is copied, rebuilt, and parents show the copies", async () => {
  const project = new fake.__Project();
  fake.__project = project;
  const TI = fake.__TrackItem, PI = fake.__ProjectItem, Seq = fake.__Sequence;
  const take = new PI("take.mov", fake.Constants.ProjectItemType.CLIP, "/m/take.mov", 120);
  take.parent = project.root; project.root.items.push(take);
  // live example: the swoosh file is shorter than its slowed clip needs (0.181 s for 60 % over 0.434 s)
  const swoosh = new PI("Swoosh.wav", fake.Constants.ProjectItemType.CLIP, "/m/Swoosh.wav", 0.4);
  swoosh.parent = project.root; project.root.items.push(swoosh);
  // reference: top shows Nest (V1, in 0); Nest holds the take (source 2 s in) and has an Object Mask
  const nest = new Seq(project, "Nested Sequence 05", 2160, 3840, 1, 1);
  nest.hasMask = true;
  nest.video[0].items.push(new TI(nest.video[0], take, 0, 10, 2, "video"));
  const top = new Seq(project, "IMG_4955", 2160, 3840, 1, 1);
  top.video[0].items.push(new TI(top.video[0], nest.projectItem, 0, 10, 0, "video"));
  project.sequences.push(nest, top);
  const snap = await takeSnapshot([top], { opts: { includeNests: true } });
  assert.deepStrictEqual(snap.sequences.map((s) => s.name), ["IMG_4955", "Nested Sequence 05"]);
  assert.strictEqual(snap.sequences[0].videoTracks[0].items[0].nestedSequenceId, nest.guid.toString());
  const before = JSON.stringify((await takeSnapshot([top], { opts: { includeNests: true } })).sequences);
  const plan = {
    planId: "p1", sequenceName: "Song Two - StyleCut", transitions: [], warnings: [],
    nests: [{ sequenceId: nest.guid.toString(), name: "Nested Sequence 05", depth: 1, hasObjectMask: true }],
    placements: [
      { slotId: "in", role: "reused", sequenceId: nest.guid.toString(), trackKind: "video", trackIndex: 0, name: "take",
        reuseProjectItemId: take.id, startSec: 0, endSec: 8, sourceInSec: 3, components: [], text: null },
      { slotId: "host", role: "nest", sequenceId: top.guid.toString(), nestedSequenceId: nest.guid.toString(),
        trackKind: "video", trackIndex: 0, name: "Nested Sequence 05", startSec: 0, endSec: 8, sourceInSec: 0,
        components: [], text: null },
      // a swoosh at 60 % (live example): cut at 0.6 x its length, then the Bridge sets the speed
      { slotId: "swoosh", role: "reused", sequenceId: top.guid.toString(), trackKind: "audio", trackIndex: 0, name: "Swoosh",
        reuseProjectItemId: swoosh.id, startSec: 2, endSec: 3, sourceInSec: 0, speed: 0.6, components: [], text: null },
    ],
  };
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sc-nest-"));
  fake.__strictStale = true; fake.__staleHits = 0;
  let res;
  try { res = await generate(dir, plan, { referenceSequenceId: top.guid.toString() }, { retryDelaysSec: [0] }); }
  finally { fake.__strictStale = false; }
  assert.deepStrictEqual(res.failed, []);
  assert.strictEqual(fake.__staleHits, 0, `a wrapper was used after a transaction: ${fake.__staleWhere}`);
  const genTop = project.sequences.find((s) => s.guid.toString() === res.sequenceId);
  const genNest = project.sequences.find((s) => s.guid.toString() === res.nestSequenceIds[0]);
  assert.strictEqual(genNest.name, "Song Two - StyleCut · Nested Sequence 05");
  assert.ok(genNest.hasMask, "the copied nest keeps the reference's Object Mask");
  const inner = genNest.video[0].getTrackItems(1);
  assert.strictEqual(inner.length, 1);
  assert.strictEqual(inner[0].projectItem.master, take);
  assert.ok(Math.abs(inner[0].inP - 3) < 1 / 30 && Math.abs(inner[0].end - 8) < 1e-6, JSON.stringify(inner[0].inP));
  const host = genTop.video[0].getTrackItems(1);
  assert.strictEqual(host.length, 1);
  assert.strictEqual(host[0].projectItem, genNest.projectItem, "the main copy shows the COPIED nest, not the reference");
  assert.ok(Math.abs(host[0].end - 8) < 1e-6);
  assert.deepStrictEqual(res.referenceSequenceIds.sort(), [top.guid.toString(), nest.guid.toString()].sort());
  const sw = genTop.audio[0].getTrackItems(1).find((c) => c.projectItem.master === swoosh);
  // cut no longer than the media from its in point (0.4 - 1 = ... in point 1 > media: nothing left) -> see below
  const sp = res.uiAssist.find((u) => u.action === "set_speed");
  assert.ok(sp && sp.speed === 0.6 && sp.trackKind === "audio" && sp.sequenceId === res.sequenceId, JSON.stringify(res.uiAssist));
  assert.ok(sw, "swoosh placed");
  // plan: 1 s at 60 % = 0.6 s of source, but the media is 0.4 s: cut to the media's end, stretched after the speed step
  assert.ok(sw.end - sw.start < 0.41 && sw.end - sw.start > 0.39, JSON.stringify([sw.start, sw.end]));
  assert.strictEqual(sp.stretchToEnd, true);
  assert.ok(!res.unsupported.some((u) => u.property === "speed"));
  const after = JSON.stringify((await takeSnapshot([top], { opts: { includeNests: true } })).sequences);
  assert.ok(after === before, "the reference and its nests are untouched");
});

test("phone: Carry on redoes the steps not reached; Let Claude fix it also the failed ones; steps go to Claude when ready", async () => {
  const ua = require("../src/uiassist");
  const steps = () => ({ uiAssist: [{ status: "verified" }, { status: "failed", detail: "x" }, { status: "unverified" }, { status: "skipped" }, { status: "pending" },
    { status: "unverified", noOwnWord: true }] });
  assert.deepStrictEqual(ua.prepareCarryOn(steps()).uiAssist.map((u) => u.status), ["verified", "failed", "unverified", "pending", "pending", "unverified"]);
  const fixed = ua.prepareClaudeFix(steps()).uiAssist;
  assert.deepStrictEqual(fixed.map((u) => u.status), ["verified", "pending", "pending", "pending", "pending", "verified"], "a transition layer is not redone");
  assert.strictEqual(fixed[1].detail, undefined);
  const made = ua.prepareClaudeFix({ uiAssist: [{ action: "object_mask", status: "unverified", maskMade: true, assignTo: "opacity" }] }).uiAssist;
  assert.strictEqual(made[0].status, "unverified", "a made mask is only moved onto Opacity, never made twice");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "sc-hands-"));
  fs.mkdirSync(path.join(root, ".backend", "uiassist"), { recursive: true });
  const agentFile = path.join(root, ".backend", "uiassist", "agent.json");
  assert.strictEqual(await ua.agentReady(root), false);
  fs.writeFileSync(agentFile, JSON.stringify({ ready: true, updatedAt: new Date().toISOString() }));
  assert.strictEqual(await ua.agentReady(root), true);
  fs.writeFileSync(agentFile, JSON.stringify({ ready: true, updatedAt: new Date(Date.now() - 60000).toISOString() }));
  assert.strictEqual(await ua.agentReady(root), false, "a stale heartbeat means the agent is down");
  const off = await ua.askClaudeFix(root, { sequenceId: "s", sequenceName: "S", note: "bigger words" });
  assert.strictEqual(off.status, "needs_user", "no Claude: the fix is left to the creator");
  fs.writeFileSync(agentFile, JSON.stringify({ ready: true, updatedAt: new Date().toISOString() }));
  const pending = ua.askClaudeFix(root, { sequenceId: "s", sequenceName: "S", note: "bigger words" });
  await new Promise((r) => setTimeout(r, 300));
  const inbox = path.join(root, ".backend", "uiassist", "agent-inbox");
  const [f] = fs.readdirSync(inbox);
  const req = JSON.parse(fs.readFileSync(path.join(inbox, f), "utf8"));
  assert.strictEqual(req.action, "fix"); assert.strictEqual(req.note, "bigger words");
  fs.mkdirSync(path.join(root, ".backend", "uiassist", "outbox"), { recursive: true });
  fs.writeFileSync(path.join(root, ".backend", "uiassist", "outbox", f), JSON.stringify({ requestId: req.requestId, status: "done" }));
  assert.strictEqual((await pending).status, "done");
});

test("Opacity's two Blend Mode settings: only the creator's choice is copied", () => {
  const { sameNameSkips } = require("../src/generator");
  const skip = sameNameSkips([{ index: 0, displayName: "Opacity", value: 100 }, { index: 1, displayName: "Blend Mode", value: 18 },
                              { index: 2, displayName: "Blend Mode", value: 0 }]);
  assert.deepStrictEqual([...skip], [2]);
});
