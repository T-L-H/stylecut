// The productions StyleCut Bridge received from the phone (<root>/Productions/*/Production.json), as the rows the
// panel's first step offers: newest first, empty ones left out, same-named ones told apart by date. Pure except
// `scan`, which reads the folders.

function shortDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d)) return "";
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const h = d.getHours(), m = String(d.getMinutes()).padStart(2, "0");
  return `${months[d.getMonth()]} ${d.getDate()}, ${h % 12 || 12}:${m} ${h < 12 ? "am" : "pm"}`;
}

const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;

function rows(found) {
  const out = found
    .filter(({ doc }) => doc && doc.production)
    .map(({ dir, doc }) => ({
      dir,
      name: doc.production.name || "Untitled",
      songs: (doc.songs || []).length,
      angles: (doc.angles || []).length,
      takes: (doc.takes || []).length,
      broll: (doc.assets || []).filter((a) => a.category === "broll").length,
      updatedAt: doc.production.updatedAt || doc.production.createdAt || "",
    }))
    .filter((r) => r.songs || r.angles || r.takes || r.broll)
    .sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)));
  const counts = {};
  for (const r of out) counts[r.name] = (counts[r.name] || 0) + 1;
  for (const r of out) {
    const bits = [plural(r.songs, "song"), plural(r.angles, "camera angle"), plural(r.takes, "take")];
    if (r.broll) bits.push(`${r.broll} b-roll`);
    r.detail = bits.join(" · ");
    r.when = shortDate(r.updatedAt);
    r.duplicateName = counts[r.name] > 1;
  }
  return out;
}

async function scan(storage, root) {
  if (!root) return [];
  const base = storage.join(root, "Productions");
  const found = [];
  for (const name of await storage.list(base)) {
    const dir = storage.join(base, name);
    const pj = storage.join(dir, "Production.json");
    try {
      if (await storage.exists(pj)) found.push({ dir, doc: await storage.readJson(pj) });
    } catch (e) { /* a folder being written right now: skip it this time */ }
  }
  return rows(found);
}

module.exports = { rows, scan, shortDate };
