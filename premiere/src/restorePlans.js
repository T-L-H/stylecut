// The songs already made, and where their phone approval stands, read back when the panel opens a production.
// Live Full Test (2026-12-12): after the panel reloaded, it offered "Make 1 song" again for a song that was made,
// approved and exported, because the made songs only lived in memory. The backend keeps one record per build
// (Metadata/Generated/<planId>.json, record_generation) and the phone's approval questions stay in the review folder.

// generated: Generated records; plans: {planId: plan}; items: review items. Returns S.plans entries, newest build per
// song (a build whose plan placed nothing is skipped).
function restorePlans(generated, plans, items) {
  const newest = new Map();
  for (const g of generated || []) {
    const plan = plans[g.planId];
    if (!plan || plan.empty || !g.sequenceId) continue;
    const cur = newest.get(g.targetSongId);
    if (!cur || String(g.createdAt) > String(cur.g.createdAt)) newest.set(g.targetSongId, { g, plan });
  }
  const out = [];
  for (const [songId, { g, plan }] of newest) {
    const result = { failed: [], uiAssist: [], ...(g.result || {}), sequenceId: g.sequenceId, sequenceName: g.sequenceName };
    const entry = { songId, plan, result };
    const approval = approvalLine(items, g.sequenceId);
    if (approval) entry.approval = approval;
    out.push(entry);
  }
  return out;
}

// The newest phone approval question about this sequence, as the panel words it.
function approvalLine(items, sequenceId) {
  const mine = (items || []).filter((it) => it && it.kind === "watch_edit" && (it.context || {}).sequenceId === sequenceId)
    .sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)));
  const it = mine[0];
  if (!it) return null;
  if (!it.state || it.state === "open") return "Waiting on your phone";
  const o = String(it.outcome || "");
  if (o.startsWith("exported")) return "Approved · exported";
  if (o.startsWith("export failed")) return "Approved · export failed";
  if (o.startsWith("changes requested")) return `Needs changes: ${o.slice("changes requested:".length).trim()}`;
  return null;
}

module.exports = { restorePlans, approvalLine };
