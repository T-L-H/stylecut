// Phone review loop, panel side (docs/PROTOCOL.md §4). The panel asks questions by writing
// <root>/.backend/review/items/<itemId>.json; StyleCut Bridge sends open ones to the paired iPhone and writes the
// answer to answers/<itemId>.json; the panel then acts on it and marks the item handled (with what happened).
// Media (frames, previews) lives in review/media/ — the Bridge saves Program Monitor frames there itself.
const storage = require("./storage");
const { uuid } = require("./util");

function paths(root) {
  const d = storage.join(root, ".backend", "review");
  return { items: storage.join(d, "items"), answers: storage.join(d, "answers"), media: storage.join(d, "media") };
}

// kind: "confirm" | "tap_subject" | "choose" | "watch_edit" | "review_decisions" | "place_on_song". Returns the itemId.
// focus: the part of Premiere the question is about ("timeline" | "monitor" | "panel" | "effects"); the phone's live
// mirror lights it up. place_on_song: `timeline` {audio, fromSec, toSec, beats, mode "points"|"words", marks, snapOffsetSec}.
// The open production's name, stamped on every question so the phone can say which shoot it is about (live Full Test,
// 2026-12-12: 73 open questions on the phone, none saying which production they came from). main.js sets it once.
let productionName = () => null;
function setProductionName(fn) { productionName = typeof fn === "function" ? fn : () => null; }
function stampedName() { try { return productionName() || null; } catch (e) { return null; } }

async function ask(root, { itemId = null, kind, title, detail = null, sequenceName = null, image = null, video = null, options = null, context = null, entries = null, timeline = null, focus = null }) {
  itemId = itemId || uuid();
  // asked again under the same id ("Decide later", "like this?" again): an earlier answer must not answer it
  try { const a = storage.join(paths(root).answers, `${itemId}.json`); if (await storage.exists(a)) await storage.remove(a); } catch (e) { /* none */ }
  await storage.writeJson(storage.join(paths(root).items, `${itemId}.json`), {
    itemId, kind, title, detail, sequenceName, image, video, options, context, ...(entries ? { entries } : {}),
    ...(timeline ? { timeline } : {}),
    ...(focus ? { focus } : {}),
    ...(stampedName() ? { productionName: stampedName() } : {}),
    state: "open", createdAt: new Date().toISOString(),
  });
  return itemId;
}

async function readItem(root, itemId) {
  try { return await storage.readJson(storage.join(paths(root).items, `${itemId}.json`)); } catch (e) { return null; }
}

// state: "handled" (acted on; `outcome` says how) or "withdrawn" (no longer applies; the phone stops showing it).
async function close(root, itemId, state, outcome = null) {
  const it = await readItem(root, itemId);
  if (!it) return;
  await storage.writeJson(storage.join(paths(root).items, `${itemId}.json`), { ...it, state, outcome, closedAt: new Date().toISOString() });
}

// Items the phone has answered and the panel has not acted on yet: [{ item, answer }].
async function answered(root) {
  const out = [];
  for (const f of await storage.list(paths(root).answers)) {
    if (!String(f).endsWith(".json")) continue;
    const id = String(f).slice(0, -5);
    const item = await readItem(root, id);
    if (!item || (item.state && item.state !== "open")) continue;
    try { out.push({ item, answer: await storage.readJson(storage.join(paths(root).answers, f)) }); } catch (e) { /* mid-write */ }
  }
  return out;
}

// Withdraw every open item `pred(item)` picks (questions about an edit that is gone stop showing on the phone).
async function withdrawWhere(root, pred, outcome = "no longer applies") {
  let n = 0;
  for (const f of await storage.list(paths(root).items)) {
    if (!String(f).endsWith(".json")) continue;
    const it = await readItem(root, String(f).slice(0, -5));
    if (!it || (it.state && it.state !== "open")) continue;
    if (pred(it)) { await close(root, it.itemId, "withdrawn", outcome); n++; }
  }
  return n;
}

module.exports = { ask, close, answered, readItem, paths, withdrawWhere, setProductionName };
