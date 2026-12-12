require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const review = require("../src/review");
const { askPlacementQuestions, handlePlacementAnswer } = require("../src/placementQuestions");

test("impacts and words go to the phone on the song's timeline; taps and picks are saved for the next Make", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-place-"));
  const calls = [];
  const runJob = async (name, params) => {
    calls.push([name, params]);
    if (name === "placement_questions") return { songName: "movinoug", audio: "place-a.mp4", fromSec: 16, toSec: 29, beats: [16.2, 16.6], questions: [
      { questionId: "emphasis", mode: "points", key: "emphasis", offsetSec: -0.007, title: "Where do you want the impact?", detail: "d",
        marks: [{ t: 18.49 }, { t: 21.58 }] },
      { questionId: "words", mode: "words", key: "words", offsetSec: 0, title: "Which words go on screen?", detail: "w",
        marks: [{ t: 16.44, end: 16.8, text: "YEAH", on: true }, { t: 16.9, end: 17, text: "I'D", on: false }] }] };
    if (name === "save_placement") return params.mode === "words" ? { picked: params.words.filter((w) => w.on) } : { times: params.taps.map((t) => t + 0.01) };
    throw new Error(name);
  };
  const sent = await askPlacementQuestions(root, { productionDir: "/p", songId: "song-abcdefgh", planPath: "/plan.json", runJob });
  assert.strictEqual(sent, 2);
  const imp = await review.readItem(root, "place-song-abc-emphasis");
  assert.strictEqual(imp.kind, "place_on_song");
  assert.deepStrictEqual([imp.timeline.mode, imp.timeline.audio, imp.timeline.marks.length, imp.timeline.snapOffsetSec], ["points", "place-a.mp4", 2, -0.007]);
  assert.strictEqual(imp.focus, "timeline");
  // open questions are not sent twice
  assert.strictEqual(await askPlacementQuestions(root, { productionDir: "/p", songId: "song-abcdefgh", planPath: "/plan.json", runJob }), 0);
  const out = await handlePlacementAnswer(root, imp, { choice: "save", times: [19.0, 22.1] }, runJob);
  assert.match(out.line, /19\.01s, 22\.11s/);
  const save = calls.find((c) => c[0] === "save_placement")[1];
  assert.deepStrictEqual([save.key, save.taps, save.offsetSec], ["emphasis", [19.0, 22.1], -0.007]);
  const words = await review.readItem(root, "place-song-abc-words");
  const w = await handlePlacementAnswer(root, words, { choice: "save", words: [{ start: 16.44, text: "YEAH", on: true }, { start: 16.9, text: "I'D", on: false }] }, runJob);
  assert.match(w.line, /Words: 1 on screen/);
  // answered questions stand: not asked again
  assert.strictEqual(await askPlacementQuestions(root, { productionDir: "/p", songId: "song-abcdefgh", planPath: "/plan.json", runJob }), 0);
});

test("after an answer a 'like this?' sketch is asked; a fix goes to the AI and a new sketch comes back", async () => {
  const { askLikeThis, handleLikeThisAnswer } = require("../src/placementQuestions");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-like-"));
  let n = 0, understood = true;
  const runJob = async (name, params) => {
    if (name === "placement_preview") { n++; return { songName: "movinoug", summary: "3 words on screen, 1 impact, 0 sounds", note: "Rough sketch.",
      entries: [{ id: "master", kind: "Your edit", title: "t", video: "like-master.mp4" }, { id: "yours", kind: "Like this?", title: "t", video: `like-${n}.mp4` }] }; }
    if (name === "placement_fix") return understood ? { understood: true, reply: "Moved the impact to 20.0s.", changed: ["emphasis"] }
                                                  : { understood: false, reply: "Your edit has no glow, so I can't add one.", changed: [] };
    throw new Error(name);
  };
  const id1 = await askLikeThis(root, { productionDir: "/p", songId: "song-abcdefgh", key: "emphasis" }, runJob);
  const it1 = await review.readItem(root, id1);
  assert.deepStrictEqual([it1.kind, it1.title, it1.entries.length], ["like_this", "Like this?", 2]);
  const out = await handleLikeThisAnswer(root, it1, { choice: "fix", note: "impact one beat later" }, runJob);
  assert.match(out.line, /Moved the impact/);
  assert.strictEqual((await review.readItem(root, id1)).state, "handled");
  const items = fs.readdirSync(path.join(root, ".backend", "review", "items")).filter((f) => f.startsWith("like-"));
  const open = items.map((f) => JSON.parse(fs.readFileSync(path.join(root, ".backend", "review", "items", f)))).filter((i) => i.state === "open");
  assert.strictEqual(open.length, 1);
  assert.strictEqual(open[0].title, "Like this now?");
  assert.match(open[0].detail, /^Moved the impact/);
  // a note asking for something new: nothing is added, the "where do you want it?" questions open again
  await review.ask(root, { itemId: "place-song-abc-emphasis", kind: "place_on_song", title: "Where?", detail: "Tap.", context: {} });
  await review.close(root, "place-song-abc-emphasis", "handled", "2 places");
  understood = false;
  const o2 = await handleLikeThisAnswer(root, open[0], { choice: "fix", note: "add a glow" }, runJob);
  assert.match(o2.line, /no glow/);
  const re = await review.readItem(root, "place-song-abc-emphasis");
  assert.strictEqual(re.state, "open");
  assert.match(re.detail, /^You said: "add a glow"/);
  assert.match((await handleLikeThisAnswer(root, re, { choice: "approve" }, runJob)).line, /approved/);
});

test("clips not from the shoot: the phone picks same clip / this song's footage / leave out", async () => {
  const { askReuseQuestions, handleReuseAnswer } = require("../src/reuseQuestions");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-reuse-"));
  const saved = [];
  const runJob = async (name, params) => {
    if (name === "reuse_questions") return { songName: "movinoug", questions: [{ questionId: "clip-1", slotId: "clip-1", title: "Use \"snap.mp4\" again?",
      detail: "d", video: "reuse-clip-1.mp4", current: null, options: [{ label: "Use the same clip", choice: "same" },
        { label: "Use movinoug footage (Front, take 1)", choice: "take", takeId: "t1" }, { label: "Leave it out", choice: "exclude" }] }] };
    if (name === "save_reuse") { saved.push(params); return {}; }
    throw new Error(name);
  };
  assert.strictEqual(await askReuseQuestions(root, { productionDir: "/p", songId: "song-abcdefgh", runJob }), 1);
  const it = await review.readItem(root, "reuse-song-abc-clip-1");
  assert.deepStrictEqual([it.kind, it.video, it.options.length], ["choose", "reuse-clip-1.mp4", 3]);
  const out = await handleReuseAnswer(root, it, { choice: "option:Use movinoug footage (Front, take 1)" }, runJob);
  assert.match(out.line, /movinoug footage/);
  assert.deepStrictEqual([saved[0].choice, saved[0].takeId, saved[0].slotId], ["take", "t1", "clip-1"]);
  assert.strictEqual(await askReuseQuestions(root, { productionDir: "/p", songId: "song-abcdefgh", runJob }), 0);
});
