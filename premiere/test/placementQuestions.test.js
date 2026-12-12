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
