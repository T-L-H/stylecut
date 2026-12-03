// Exports a sequence with Premiere's own encoder (UXP EncoderManager.exportSequence, "immediately" — Premiere renders
// it itself; Media Encoder is not needed). Two presets that ship with Premiere: a small H.264 MP4 for the phone
// preview and "Match Source – H.264 High Bitrate" for the approved export. Never exports a reference sequence's
// replacement or overwrites an existing file: a new name gets " (2)", " (3)"…
const ppro = require("premierepro");
const fs = require("fs");
const storage = require("./storage");

// Premiere 27.0 only (never Premiere Beta: the user's own projects live there).
const APP_CONTENTS = ["/Applications/Adobe Premiere Pro 2027/Adobe Premiere Pro 2027.app/Contents"];
const PRESETS = {
  preview: ["Settings/IngestPresets/Proxy/02_H.264 MP4.epr"],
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

// Exports `seq` to `outPath`. Resolves when the file exists and has stopped growing.
// Returns { ok, path, bytes, seconds, preset, reason? }.
async function exportSequence(seq, outPath, kind = "final", { presetPath = null, timeoutSec = 1800, pollMs = 1000 } = {}) {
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
  let last = -1, stable = 0;
  while (Date.now() - t0 < timeoutSec * 1000) {
    const s = await size(outPath);
    if (s > 0 && s === last) { if (++stable >= 2) return { ok: true, path: outPath, bytes: s, seconds: (Date.now() - t0) / 1000, preset }; }
    else stable = 0;
    last = s;
    await new Promise((r) => setTimeout(r, pollMs));
  }
  return { ok: false, reason: `no finished file after ${timeoutSec} s`, path: outPath, preset };
}

module.exports = { exportSequence, findPreset, freePath, PRESETS };
