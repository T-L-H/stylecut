// The guided test's current step, shown in the panel too (tools/e2e_walkthrough.py, tools/iphone_walkthrough.py).
// The test script writes each step as a review item (context.for = "walkthrough"); the phone shows it as a card, and
// so does the panel, so a step done at the Mac can be answered at the Mac. Either place writes the same answer file
// (review/answers/<itemId>.json); the script reads it and closes the item, which takes the card off both.
// mount(el, getRoot) is the only thing main.js needs: it polls, draws the card into el, and hides el when no step is
// open. getRoot() returns the StyleCut folder (or null until it is known).
const storage = require("./storage");
const review = require("./review");

const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// The open test step that nobody has answered yet (newest first), or null.
async function current(root) {
  const p = review.paths(root);
  const answered = new Set((await storage.list(p.answers)).map(String));
  const open = [];
  for (const f of await storage.list(p.items)) {
    if (!String(f).endsWith(".json") || answered.has(String(f))) continue;
    let it;
    try { it = await storage.readJson(storage.join(p.items, f)); } catch (e) { continue; }   // mid-write
    // only "Looks right / Not right" steps: tapping on a picture or watching an edit stays on the phone
    if (it && it.state === "open" && it.kind === "confirm" && it.context && it.context.for === "walkthrough") open.push(it);
  }
  open.sort((a, b) => String(b.createdAt).localeCompare(String(a.createdAt)));
  return open[0] || null;
}

// Same answer the phone writes (StyleCutKit ReviewAnswer). choice: "approve" | "reject" | "skip".
async function answer(root, itemId, choice, note = "") {
  const a = { itemId, choice, answeredAt: new Date().toISOString().replace(/\.\d+Z$/, "Z"), deviceId: "premiere-panel" };
  if (note && note.trim()) a.note = note.trim();
  await storage.writeJson(storage.join(review.paths(root).answers, `${itemId}.json`), a);
  return a;
}

function html(item, folded = false) {
  if (!item) return "";
  if (folded) {
    return `<div class="test-card folded"><span class="test-tag">Test step</span><span class="test-title">${esc(item.title)}</span>` +
      `<button class="ghost small-btn" data-test="show">Show</button></div>`;
  }
  return `<div class="test-card">
    <div class="test-head"><span class="test-tag">Test step</span><button class="ghost small-btn" data-test="hide">Hide</button></div>
    <div class="test-title">${esc(item.title)}</div>
    <div class="test-detail">${esc(item.detail)}</div>
    <textarea class="test-note" placeholder="Note (needed for Not right)" rows="2"></textarea>
    <div class="test-buttons">
      <button class="primary" data-test="approve">Looks right</button>
      <button data-test="reject">Not right</button>
      <button class="ghost" data-test="skip">Skip for now</button>
    </div>
    <div class="test-hint">Same card as on your phone: answer here or there.</div>
  </div>`;
}

function mount(el, getRoot, { intervalMs = 3000 } = {}) {
  const rootOf = () => (typeof getRoot === "function" ? getRoot() : getRoot);
  let shownId = null, folded = false, busy = false;
  async function refresh() {
    if (busy) return;
    let item = null;
    try { const r = rootOf(); item = r ? await current(r) : null; } catch (e) { /* no review folder yet */ }
    const id = item ? item.itemId : null;
    if (id === shownId && el.dataset.folded === String(folded)) return;   // keep what is typed in the note
    if (id !== shownId) folded = false;                                   // a new step opens by itself
    shownId = id;
    el.dataset.folded = String(folded);
    el.innerHTML = html(item, folded);
    el.style.display = item ? "" : "none";
  }
  el.addEventListener("click", async (ev) => {
    const b = ev.target && ev.target.closest ? ev.target.closest("[data-test]") : null;
    if (!b || !shownId) return;
    const what = b.getAttribute("data-test");
    if (what === "hide" || what === "show") { folded = what === "hide"; el.dataset.folded = ""; return refresh(); }
    const noteEl = el.querySelector(".test-note");
    const note = noteEl ? noteEl.value : "";
    if (what === "reject" && !note.trim()) { if (noteEl) { noteEl.focus(); noteEl.placeholder = "Say what was wrong first"; } return; }
    busy = true;
    try { await answer(rootOf(), shownId, what, note); el.innerHTML = `<div class="test-card"><div class="test-title">Sent. The next step comes in a moment.</div></div>`; }
    finally { busy = false; }
  });
  refresh();
  const timer = setInterval(refresh, intervalMs);
  return { refresh, stop: () => clearInterval(timer) };
}

module.exports = { current, answer, html, mount };
