require("./shims");
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const review = require("../src/review");
const { askLyricQuestions, handleLyricAnswer } = require("../src/lyricQuestions");

test("unsure lyric lines go to the phone; a typed fix is applied with the line's timing", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "stylecut-lyr-"));
  const calls = [];
  const runJob = async (name, params) => {
    calls.push([name, params]);
    if (name === "transcribe_song") return { lines: 3, unsure: [1] };
    if (name === "lyric_questions") return { songName: "movinoug", questions: [
      { index: 1, text: "get me any courage", startSec: 3.2, endSec: 4.8, video: "lyric-1.mp4", unsureWords: ["any", "courage"] }] };
    if (name === "fix_lyric_line") return { index: 1, text: params.text };
    throw new Error(name);
  };
  const r = await askLyricQuestions(root, { productionDir: "/p", songId: "song-abcdefgh", runJob, toSec: 13 });
  assert.deepStrictEqual(r, { transcribed: true, sent: 1 });
  assert.strictEqual(calls[1][1].toSec, 13);
  const item = await review.readItem(root, "lyric-song-abc-32");
  assert.strictEqual(item.kind, "fix_text");
  assert.deepStrictEqual(item.options, ["get me any courage"]);
  assert.match(item.detail, /“any”, “courage”/);
  // asked again while open: not sent twice
  assert.strictEqual((await askLyricQuestions(root, { productionDir: "/p", songId: "song-abcdefgh", runJob })).sent, 0);
  const out = await handleLyricAnswer(root, item, { choice: "fix", note: " get me in the cards " }, runJob);
  assert.match(out.line, /get me in the cards/);
  const fix = calls.find((c) => c[0] === "fix_lyric_line")[1];
  assert.deepStrictEqual([fix.index, fix.text, fix.expectText], [1, "get me in the cards", "get me any courage"]);
  // no transcriber: nothing is asked, the Make goes on
  const none = await askLyricQuestions(root, { productionDir: "/p", songId: "s2", runJob: async () => { throw new Error("not installed"); } });
  assert.strictEqual(none.sent, 0);
});
