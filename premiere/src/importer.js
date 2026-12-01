// Import a StyleCut production into the open Premiere project.
// Bins: StyleCut/<Production>/{Songs/<Song>/{Audio,<Angle>}, Shared/<category>, Reference Sequences, Generated Sequences}
// Identity: assetId <-> Premiere project item id is kept in
// <production>/Metadata/PremiereItems.json keyed by project guid (no guessing of XMP formats).
const P = require("./ppro");
const { ppro } = P;
const storage = require("./storage");

async function loadProduction(dir) {
  return storage.readJson(storage.join(dir, "Production.json"));
}

async function loadItemMap(dir, projectGuid) {
  const p = storage.join(dir, "Metadata", "PremiereItems.json");
  const doc = (await storage.exists(p)) ? await storage.readJson(p) : {};
  return { doc, path: p, map: doc[projectGuid] || {} };
}

async function saveItemMap(state, projectGuid) {
  state.doc[projectGuid] = state.map;
  await storage.writeJson(state.path, state.doc);
}

function destinationBins(prod, asset) {
  if (asset.kind === "shared") return ["Shared", asset.category || "other"];
  if (asset.kind === "song_audio") {
    const song = prod.songs.find((s) => s.audioAssetId === asset.assetId);
    return song ? ["Songs", song.name, "Audio"] : ["Unassigned"];
  }
  if (asset.kind === "performance") {
    const take = prod.takes.find((t) => t.assetId === asset.assetId);
    if (take) {
      const song = prod.songs.find((s) => s.songId === take.songId);
      const angle = prod.angles.find((a) => a.angleId === take.angleId);
      if (song && angle) return ["Songs", song.name, angle.name];
    }
  }
  return ["Unassigned"];
}

// Returns {imported, skipped, missing, errors}. Never imports the same asset twice.
async function importProduction(dir, { onProgress } = {}) {
  const prod = await loadProduction(dir);
  const proj = await P.project();
  const pguid = proj.guid.toString();
  const state = await loadItemMap(dir, pguid);
  const existing = await P.allProjectItems(proj);
  const byId = new Map(existing.map((e) => [e.item.getId(), e.item]));
  const byPath = new Map();
  for (const e of existing) {
    const mp = await P.mediaPathOf(e.item);
    if (mp) byPath.set(mp, e.item);
  }
  const root = await P.findOrCreateBin(proj, await proj.getRootItem(), "StyleCut");
  const prodBin = await P.findOrCreateBin(proj, root, prod.production.name);
  await P.findOrCreateBin(proj, prodBin, "Reference Sequences");
  await P.findOrCreateBin(proj, prodBin, "Generated Sequences");

  const report = { imported: [], skipped: [], missing: [], errors: [] };
  const candidates = prod.assets.filter((a) => ["performance", "shared", "song_audio"].includes(a.kind));
  let n = 0;
  for (const asset of candidates) {
    n += 1;
    if (onProgress) onProgress(n / candidates.length);
    if (!asset.relativePath || !["verified", "imported_manually"].includes(asset.transferState)) {
      report.missing.push({ assetId: asset.assetId, file: asset.originalFilename, reason: "not transferred/verified yet" });
      continue;
    }
    const path = storage.join(dir, asset.relativePath);
    const known = state.map[asset.assetId];
    if (known && byId.has(known)) { report.skipped.push(asset.assetId); continue; }
    if (byPath.has(path)) {
      state.map[asset.assetId] = byPath.get(path).getId();
      report.skipped.push(asset.assetId);
      continue;
    }
    if (!(await storage.exists(path))) {
      report.missing.push({ assetId: asset.assetId, file: asset.relativePath, reason: "file not found" });
      continue;
    }
    try {
      let bin = prodBin;
      for (const name of destinationBins(prod, asset)) bin = await P.findOrCreateBin(proj, bin, name);
      const ok = await proj.importFiles([path], true, ppro.ProjectItem.cast(bin), false);
      if (!ok) throw new Error("importFiles returned false");
      const items = await bin.getItems();
      let found = null;
      for (const it of items) if ((await P.mediaPathOf(it)) === path) { found = it; break; }
      if (!found) throw new Error("imported item not found in bin");
      state.map[asset.assetId] = found.getId();
      byPath.set(path, found);
      report.imported.push(asset.assetId);
    } catch (e) {
      report.errors.push({ assetId: asset.assetId, file: asset.relativePath, error: e.message });
    }
  }
  await saveItemMap(state, pguid);
  return report;
}

// Relink offline items whose file moved inside the production folder.
async function relinkMissing(dir) {
  const prod = await loadProduction(dir);
  const proj = await P.project();
  const state = await loadItemMap(dir, proj.guid.toString());
  const items = new Map((await P.allProjectItems(proj)).map((e) => [e.item.getId(), e.item]));
  const out = { relinked: [], failed: [] };
  for (const asset of prod.assets) {
    const id = state.map[asset.assetId];
    if (!id || !items.has(id) || !asset.relativePath) continue;
    const clip = ppro.ClipProjectItem.cast(items.get(id));
    if (!clip || !(await clip.isOffline())) continue;
    const path = storage.join(dir, asset.relativePath);
    try {
      if (!(await clip.canChangeMediaPath())) throw new Error("Premiere does not allow changing this item's path");
      const ok = await clip.changeMediaFilePath(path, false);
      (ok ? out.relinked : out.failed).push({ assetId: asset.assetId, path });
    } catch (e) {
      out.failed.push({ assetId: asset.assetId, path, error: e.message });
    }
  }
  return out;
}

// projectItemId -> assetId, used to label clips in snapshots.
async function assetIdByProjectItem(dir) {
  const proj = await P.project();
  const state = await loadItemMap(dir, proj.guid.toString());
  return new Map(Object.entries(state.map).map(([assetId, pid]) => [pid, assetId]));
}

module.exports = { loadProduction, importProduction, relinkMissing, assetIdByProjectItem, loadItemMap };
