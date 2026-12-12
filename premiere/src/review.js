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
// place_on_song: `timeline` {audio, fromSec, toSec, beats, mode "points"|"words", marks, snapOffsetSec}.
async function ask(root, { itemId = null, kind, title, detail = null, sequenceName = null, image = null, video = null, options = null, context = null, entries = null, timeline = null }) {
  itemId = itemId || uuid();
  await storage.writeJson(storage.join(paths(root).items, `${itemId}.json`), {
    itemId, kind, title, detail, sequenceName, image, video, options, context, ...(entries ? { entries } : {}),
    ...(timeline ? { timeline } : {}),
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

module.exports = { ask, close, answered, readItem, paths };
