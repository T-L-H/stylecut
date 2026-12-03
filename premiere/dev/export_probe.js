// Dev-only (PROJECT COPY only): what the export API looks like in this Premiere, and optionally export one GENERATED
// sequence through src/exporter.js.
//   await __dev('export_probe').api()
//   await __dev('export_probe').run("Nest Live Test · Nested Sequence 05", "preview")
// (run() exports at full size; the panel's previews go through exporter.exportPreview + the backend's shrink_preview)
const ppro = require("premierepro");

async function api() {
  const em = ppro.EncoderManager;
  const out = {
    EncoderManager: typeof em,
    statics: em ? Object.getOwnPropertyNames(em).join(",") : null,
    ExportType: ppro.Constants && ppro.Constants.ExportType ? JSON.stringify(ppro.Constants.ExportType) : null,
  };
  try {
    const m = em && (await em.getManager());
    out.manager = m ? Object.getOwnPropertyNames(Object.getPrototypeOf(m)).join(",") : null;
    out.ameInstalled = m && typeof m.isAMEInstalled !== "undefined" ? String(await m.isAMEInstalled) : null;
  } catch (e) { out.managerError = e.message; }
  return (globalThis.__ep = JSON.stringify(out));
}

async function run(seqName, kind = "preview") {
  const proj = await require("./guard").requireTestCopy();
  const seq = (await proj.getSequences()).find((s) => s.name === seqName);
  if (!seq) throw new Error("sequence not found");
  const { loadSrc } = require("./fresh_uiassist");
  const exporter = loadSrc("exporter");
  globalThis.__ep = "running";
  const outPath = `/Users/tlh/stylecut/.backend/review/media/dev-${kind}.mp4`;
  const r = await exporter.exportSequence(seq, outPath, kind);
  return (globalThis.__ep = JSON.stringify(r));
}

module.exports = { api, run };
