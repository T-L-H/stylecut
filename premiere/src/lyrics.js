// Lyrics timing from Premiere's own on-device speech-to-text (Transcript API, Premiere 2026).
// The panel fetches the song's transcript; the backend aligns the user's lyrics to it
// (job "set_lyrics"). Singing transcribes less reliably than speech, so lines carry a confidence.
const P = require("./ppro");
const { ppro } = P;
const { loadItemMap } = require("./importer");

async function songTranscriptJSON(productionDir, audioAssetId, { language } = {}) {
  const proj = await P.project();
  const { map } = await loadItemMap(productionDir, proj.guid.toString());
  const pid = map[audioAssetId];
  if (!pid) throw new Error("Import the production first (song audio is not in this project).");
  const item = (await P.allProjectItems(proj)).find((e) => e.item.getId() === pid);
  if (!item) throw new Error("Song audio project item not found.");
  const clip = ppro.ClipProjectItem.cast(item.item);
  if (!ppro.Transcript.hasTranscript(clip)) {
    const ok = await ppro.Transcript.transcribeClipProjectItem(clip, language ? { language } : undefined);
    if (!ok) throw new Error("Premiere could not transcribe the song (check the language pack in Preferences > Transcription).");
  }
  const json = await ppro.Transcript.exportToJSON(clip);
  if (!json) throw new Error("Premiere returned an empty transcript.");
  return json;
}

function readTextFile(file) { return file.read({ format: require("uxp").storage.formats.utf8 }); }

async function pickLrc() {
  const { storage } = require("uxp");
  const f = await storage.localFileSystem.getFileForOpening({ types: ["lrc", "txt"] });
  return f ? readTextFile(f) : null;
}

module.exports = { songTranscriptJSON, pickLrc };
