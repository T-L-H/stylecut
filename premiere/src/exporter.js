// Exports a sequence with Premiere's own encoder (UXP EncoderManager.exportSequence, "immediately" — Premiere renders
// it itself; Media Encoder is not needed). Two presets that ship with Premiere: a small H.264 MP4 for the phone
// preview and "Match Source – H.264 High Bitrate" for the approved export. Never exports a reference sequence's
// replacement or overwrites an existing file: a new name gets " (2)", " (3)"…
//
// Previews: Premiere's own small H.264 preset ("Proxy/02_H.264 MP4") is a fixed 1280x720, which stretched vertical
// edits sideways (seen live in 27.0, 2026-12-03). So a preview is exported with Match Source (the edit's own shape) and
// the backend makes the phone-sized copy (shrink_preview: long side 1280, shape kept). Without the backend the
// full-size file is sent as it is.
const ppro = require("premierepro");
const fs = require("fs");
const storage = require("./storage");

// Premiere 27.0 only (never Premiere Beta: the user's own projects live there).
const APP_CONTENTS = ["/Applications/Adobe Premiere Pro 2027/Adobe Premiere Pro 2027.app/Contents"];
const PRESETS = {
  preview: ["Settings/IngestPresets/Transcode/Match Source - H.264 High Bitrate.epr"],
  final: ["Settings/IngestPresets/Transcode/Match Source - H.264 High Bitrate.epr"],
};

async function findPreset(kind, override = null) {
  if (override && (await storage.exists(override))) return override;
  for (const c of APP_CONTENTS) {
    for (const rel of PRESETS[kind] || []) {
      const p = `${c}/${rel}`;
      if (await storage.exists(p)) return p;
    }
  }
  return null;
}

async function size(path) {
  try { const st = await fs.lstat(path); return Number(st.size || 0); } catch (e) { return -1; }
}

// "<dir>/<name>.mp4", or "<name> (2).mp4" … when taken.
async function freePath(dir, name, ext = "mp4") {
  const base = String(name).replace(/[/\\:*?"<>|]+/g, "-").replace(/\s+/g, " ").trim() || "StyleCut export";
  for (let n = 1; n < 1000; n++) {
    const p = storage.join(dir, `${base}${n > 1 ? ` (${n})` : ""}.${ext}`);
    if (!(await storage.exists(p))) return p;
  }
  throw new Error("no free file name");
}

// Exports `seq` to `outPath`. Resolves when the export is finished: `isReady(path)` (the backend can read the movie)
// once the file has stopped growing, or, without it, no growth for `stableSec`. Premiere 27.0 pauses for seconds while
// writing and sends no render events, so "stopped growing for a moment" alone handed over unfinished files.
// Returns { ok, path, bytes, seconds, preset, reason? }.
async function exportSequence(seq, outPath, kind = "final", { presetPath = null, timeoutSec = 1800, pollMs = 1000, stableSec = 10, isReady = null } = {}) {
  const preset = await findPreset(kind, presetPath);
  if (!preset) return { ok: false, reason: `no ${kind} export preset found (Premiere 27.0 presets)` };
  const em = ppro.EncoderManager;
  if (!em || typeof em.getManager !== "function") return { ok: false, reason: "this Premiere has no export API (EncoderManager)" };
  if (await storage.exists(outPath)) return { ok: false, reason: `${outPath} already exists` };
  await storage.mkdirp(outPath.slice(0, outPath.lastIndexOf("/")));
  const t0 = Date.now();
  const mgr = await em.getManager();
  const type = ppro.Constants && ppro.Constants.ExportType ? ppro.Constants.ExportType.IMMEDIATELY : undefined;
  let started;
  try { started = await mgr.exportSequence(seq, type, outPath, preset, true); }
  catch (e) { return { ok: false, reason: `export refused: ${e.message}`, preset }; }
  if (started === false) return { ok: false, reason: "Premiere did not start the export", preset };
  let last = -1, since = Date.now();
  const done = (s) => ({ ok: true, path: outPath, bytes: s, seconds: (Date.now() - t0) / 1000, preset });
  while (Date.now() - t0 < timeoutSec * 1000) {
    const s = await size(outPath);
    if (s !== last) { last = s; since = Date.now(); }
    else if (s > 0) {
      const ready = isReady ? await isReady(outPath).catch(() => null) : null;   // null: no backend to ask
      // re-read the size: the file may have grown while the backend was checking it
      if (ready === true || (ready === null && Date.now() - since >= stableSec * 1000)) return done(await size(outPath));
    }
    await new Promise((r) => setTimeout(r, pollMs));
  }
  return { ok: false, reason: `no finished file after ${timeoutSec} s`, path: outPath, preset };
}

// isReady for exportSequence through the backend's media_ready job.
function readyVia(runJob) {
  return runJob ? async (path) => Boolean((await runJob("media_ready", { path })).ready) : null;
}

// A phone preview of `seq` at `outPath`. runJob(name, params) is the backend; when it is given the full-size export
// is shrunk to `outPath` and removed. Returns exportSequence's result with `path` set to the file to send.
async function exportPreview(seq, outPath, { runJob = null, ...opts } = {}) {
  if (!runJob) return exportSequence(seq, outPath, "preview", opts);
  const full = `${outPath.replace(/\.mp4$/i, "")}-full-${Date.now()}.mp4`;
  const r = await exportSequence(seq, full, "preview", { isReady: readyVia(runJob), ...opts });
  if (!r.ok) return r;
  try {
    const s = await runJob("shrink_preview", { src: full, dst: outPath });
    return { ...r, path: outPath, bytes: s.bytes, width: s.width, height: s.height, fullBytes: r.bytes };
  } catch (e) {
    return { ...r, path: full, shrinkError: e.message };   // the full-size file still has the right shape
  }
}

module.exports = { exportSequence, exportPreview, readyVia, findPreset, freePath, PRESETS };
