// StyleCut panel UI. Plain DOM; every button calls a real module or backend job.
const storage = require("./src/storage");
const P = require("./src/ppro");
const { Backend } = require("./src/backend");
const { LearningSession } = require("./src/learning");
const importer = require("./src/importer");
const { takeSnapshot } = require("./src/snapshot");
const { generate } = require("./src/generator");
const { probe } = require("./src/capabilities");
const { runUIAssist, requestStop, unfinishedRun, prepareCarryOn, handleAnswers } = require("./src/uiassist");
const lyricsMod = require("./src/lyrics");
const reuse = require("./src/reuse");
const { uuid } = require("./src/util");
const guide = require("./src/guide");
const productions = require("./src/productions");
const { PAGES: TOUR } = require("./src/tutorial");

const S = {
  view: "guide", tour: null, productions: [], choosing: false, settings: {}, prod: null, dir: null, backend: null, session: null,
  analysis: null, reference: null, blueprint: null, profile: null, techniques: [], plans: [],
  music: {}, busy: null, progress: 0, historyFilter: "all", mappingSong: null, caps: null, log: [],
};

// "More tools": every fine-tuning screen, in one small menu (grouped) instead of a wall of tabs.
const TOOL_GROUPS = [
  ["Footage", [["production", "Songs and takes"], ["import", "Import"], ["media", "Media"]]],
  ["Your master", [["reference", "Master and reused clips"], ["learning", "Edit recording"], ["history", "History"]]],
  ["What it learned", [["decisions", "What I learned"], ["analyze", "Analysis"], ["profile", "Style"], ["techniques", "Techniques"]]],
  ["Other songs", [["generate", "Make songs"], ["generated", "Made songs"], ["mapping", "Takes per song"], ["sync", "Sync"], ["music", "Music"]]],
  ["Help", [["diagnostics", "Diagnostics"]]],
];
const SECTIONS = [["guide", "Home"], ...TOOL_GROUPS.flatMap(([, items]) => items)];

// ---------------------------------------------------------------- helpers
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pill = (c) => `<span class="pill ${esc(c)}">${esc(String(c).replace("_", " "))}</span>`;
const fmt = (s) => (s == null ? "–" : `${Math.floor(s / 60)}:${(s % 60).toFixed(2).padStart(5, "0")}`);
const $ = (sel) => document.querySelector(sel);

// While UI Assist runs: one Stop button (ends the run after the current click; the phone and the supervisor can stop
// it the same way).
function stopButton() {
  if (S.busy !== "UI Assist") return "";
  return S.stopping ? `<div class="muted small">Stopping after the current click…</div>`
    : `<div class="actions"><button class="ghost" data-action="stop-ui-assist">Stop UI Assist</button></div>`;
}

function toast(msg, isError = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = isError ? "error" : "";
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.add("hidden"), isError ? 9000 : 4000);
}

async function task(label, fn) {
  if (S.busy) return toast(`Busy: ${S.busy}`);
  // live (2026-12-12): Resume turned into Stop under the cursor and a second click stopped the recording at once
  if (Date.now() - (S.lastTaskEnd || 0) < 1500) return;
  S.busy = label; S.progress = 0; S.progressLabel = ""; render();
  try { const r = await fn((p, step) => { S.progress = p; if (step !== undefined) S.progressLabel = step; renderProgress(); }); S.log.push({ at: new Date().toISOString(), task: label, ok: true }); return r; }
  catch (e) {
    console.error(e);
    // live finding (2026-12-09): Premiere can reject with a value that is not an Error ("failed: undefined"), so keep
    // whatever was thrown, and where it came from
    const msg = (e && e.message) || (e === undefined ? "Premiere stopped the step without saying why (no error given)" : String(e));
    toast(`${label} failed: ${msg}`, true);
    S.log.push({ at: new Date().toISOString(), task: label, ok: false, error: msg, thrown: e && e.message ? undefined : (() => { try { return JSON.stringify(e); } catch (x) { return String(e); } })(),
                 step: S.progressLabel || null, stack: String((e && e.stack) || new Error().stack || "").split("\n").slice(0, 8) });
  }
  finally { S.busy = null; S.stopping = false; S.lastTaskEnd = Date.now(); render(); writeDiagnostics(); }
}

// A JSON report Claude (or you) can read from the Mac: <root>/.backend/panel-diagnostics.json
async function writeDiagnostics() {
  try {
    const root = S.settings.root || deriveRoot(S.dir);
    if (!root) return;
    S.log = S.log.slice(-60);
    let uxpInfo = {};
    try { const u = require("uxp"); uxpInfo = { host: u.host && u.host.version, uxp: u.versions && u.versions.uxp }; } catch (e) { /* ignore */ }
    await storage.writeJson(storage.join(root, ".backend", "panel-diagnostics.json"), {
      writtenAt: new Date().toISOString(), versions: uxpInfo, view: S.view, productionDir: S.dir,
      production: S.prod ? { name: S.prod.production.name, songs: S.prod.songs.length, angles: S.prod.angles.length, takes: S.prod.takes.length } : null,
      backend: S.backend ? { transport: S.backend.transport, lastError: S.backend.lastError || null } : null,
      reference: S.reference, capabilities: S.caps, lastImport: S.lastImport || null,
      plans: S.plans.map((p) => ({ songId: p.songId, planId: p.plan && p.plan.planId, result: p.result || null })),
      session: S.session && S.session.session ? { status: S.session.session.sessionStatus, snapshots: S.session.session.snapshotCount,
        listenerErrors: S.session.session.listenerErrors || [], lastSnapshotErrors: S.session.session.lastSnapshotErrors || [] } : null,
      log: S.log,
    });
  } catch (e) { console.error("diagnostics", e); }
}

function renderProgress() {
  const bar = document.querySelector(".progress > div");
  if (bar) bar.style.width = `${Math.round(S.progress * 100)}%`;
  const step = document.querySelector(".progress-label");
  if (step) step.textContent = S.progressLabel || "";
}

const songName = (id) => (S.prod && (S.prod.songs.find((s) => s.songId === id) || {}).name) || "?";
const angleName = (id) => (S.prod && (S.prod.angles.find((a) => a.angleId === id) || {}).name) || "?";
const meta = (...p) => storage.join(S.dir, "Metadata", ...p);

async function backend() {
  if (!S.backend) {
    const root = S.settings.root || deriveRoot(S.dir);
    S.backend = new Backend(root);
    await S.backend.connect();
  }
  return S.backend;
}
// StyleCut root: <root>/Productions/<name> when a production is open, else ~/StyleCut (Bridge default).
function deriveRoot(dir) {
  const i = dir ? dir.indexOf("/Productions/") : -1;
  if (i > 0) return dir.slice(0, i);
  if (dir) return dir;
  try { return `${require("os").homedir()}/StyleCut`; } catch (e) { return ""; }
}

// The phone's productions for step 1 (src/productions.js). Re-read every few seconds while the picker is showing, so a
// production made on the phone appears without reopening the panel.
async function refreshProductions() {
  const root = (S.settings && S.settings.root) || deriveRoot(S.dir);
  try { S.productions = await productions.scan(storage, root); } catch (e) { S.productions = []; }
}
setInterval(async () => {
  if (S.view !== "guide" || S.busy || (S.prod && !S.choosing)) return;
  const before = JSON.stringify(S.productions.map((r) => [r.dir, r.updatedAt, r.takes]));
  await refreshProductions();
  if (JSON.stringify(S.productions.map((r) => [r.dir, r.updatedAt, r.takes])) !== before) render();
}, 5000);

// ---------------------------------------------------------------- data loading
async function loadProduction(dir) {
  S.dir = dir;
  // live finding (2026-12-09): switching productions kept the last one's master and plans ("Learned from Song A
  // Master" in a production that has no master yet); everything below is per production
  S.blueprint = null; S.analysis = null; S.plans = []; S.lastWarnings = []; S.unfinished = null;
  S.prod = await importer.loadProduction(dir);
  S.settings = await storage.saveSettings({ productionDir: dir });
  S.music = {};
  for (const s of S.prod.songs) {
    const p = meta("MusicAnalysis", `${s.songId}.json`);
    if (await storage.exists(p)) S.music[s.songId] = await storage.readJson(p);
  }
  // the tool's own check of what it learned from the master and what is missing (backend learn_audit)
  S.audit = (await storage.exists(meta("LearnAudit.json"))) ? await storage.readJson(meta("LearnAudit.json")) : null;
  S.lyrics = {};
  for (const s of S.prod.songs) {
    const lp = meta("Lyrics", `${s.songId}.json`);
    if (await storage.exists(lp)) S.lyrics[s.songId] = await storage.readJson(lp);
  }
  S.footageLine = null;
  const fp = meta("FootageReview", "Review.json");
  if (await storage.exists(fp)) S.footageLine = require("./src/footageReview").summaryLine(await storage.readJson(fp));
  const dp = meta("DecisionRecord.json");
  S.decisionRecord = (await storage.exists(dp)) ? await storage.readJson(dp) : null;
  refreshUnfinished().catch(() => null);
  S.decisionCounts = S.decisionRecord ? S.decisionRecord.counts : null;
  S.profile = null; S.profileHints = {};
  if (S.decisionRecord) refreshProfile().then(() => { if (S.view === "decisions") render(); });
  const ip = meta("Interpretation.json");
  S.interpretation = (await storage.exists(ip)) ? await storage.readJson(ip) : null;
  const tp = meta("Techniques.json");
  S.techniques = (await storage.exists(tp)) ? (await storage.readJson(tp)).techniques : [];
  const rp = meta("Reference.json");
  S.reference = (await storage.exists(rp)) ? await storage.readJson(rp) : null;
  if (S.reference && !S.reference.sequenceId) S.reference = null;   // "Teach a new master" left it empty
  if (S.reference && S.reference.blueprintPath && (await storage.exists(S.reference.blueprintPath))) {
    S.blueprint = await storage.readJson(S.reference.blueprintPath);
    if (S.reference.profilePath) S.profile = await storage.readJson(S.reference.profilePath);
  }
  if (S.reference && S.reference.sessionId) {
    const ap = meta("LearningSessions", S.reference.sessionId, "analysis.json");
    S.analysis = (await storage.exists(ap)) ? await storage.readJson(ap) : null;
  }
  // the songs already made and their phone approvals (src/restorePlans.js), so a reload doesn't offer "Make" again
  if (S.blueprint) S.plans = await readMadeSongs().catch(() => []);
}

async function readMadeSongs() {
  const { restorePlans } = require("./src/restorePlans");
  const readAll = async (dir) => {
    const out = [];
    for (const f of (await storage.exists(dir)) ? await storage.list(dir) : []) {
      if (String(f).endsWith(".json")) { try { out.push(await storage.readJson(storage.join(dir, f))); } catch (e) { /* mid-write */ } }
    }
    return out;
  };
  const generated = await readAll(meta("Generated"));
  const plans = {};
  for (const g of generated) {
    const pp = meta("Plans", `${g.planId}.json`);
    if (await storage.exists(pp)) plans[g.planId] = await storage.readJson(pp);
  }
  const root = S.settings.root || deriveRoot(S.dir);
  const items = root ? await readAll(require("./src/review").paths(root).items) : [];
  return restorePlans(generated, plans, items);
}

async function saveReference(patch) {
  S.reference = { ...(S.reference || {}), ...patch };
  await storage.writeJson(meta("Reference.json"), S.reference);
}

// ---------------------------------------------------------------- views
const views = {};

// Strict / Adaptive (backend decisions.py). User-directed variations come later.
const MODES = [["adaptive", "Adaptive: follows each song"], ["strict", "Strict: same cut times as master"]];
function modePicker() {
  const cur = S.settings.replicationMode || "adaptive";
  return `<select id="rep-mode" class="wide">${MODES.map(([v, l]) => `<option value="${v}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
}

// Home: four steps, one main button each (src/guide.js). Tools for fine-tuning are under "More tools".
// What StyleCut learned from the master and what it is missing, checked by the tool itself after every Learn
// (live 2026-12-12: "I can't see what has been learned and not").
function auditCard() {
  const a = S.audit;
  if (!a || (S.blueprint && a.blueprintId && a.blueprintId !== S.blueprint.blueprintId)) return "";
  const icon = { learned: "✓", partial: "◐", missing: "✗" };
  const next = { phone: "on your phone", you: "your move", auto: "", none: "" };
  const rows = [...a.items].sort((x, y) => ["missing", "partial", "learned"].indexOf(x.status) - ["missing", "partial", "learned"].indexOf(y.status));
  return `<div class="note audit"><b>What I learned · ${a.counts.learned} ✓ · ${a.counts.partial} partly · ${a.counts.missing} missing</b>
    ${a.ai && a.ai.summary ? `<div class="small">${esc(a.ai.summary)}</div>` : ""}
    ${rows.map((i) => `<div class="small audit-row ${i.status}"><span class="audit-icon">${icon[i.status] || "·"}</span>
      <span class="grow">${esc(i.say)}${i.detail && i.status !== "learned" ? ` <span class="muted">${esc(i.detail)}</span>` : ""}</span>
      ${next[i.fix] ? `<span class="muted">${next[i.fix]}</span>` : ""}</div>`).join("")}
    ${(a.ai && a.ai.extraGaps || []).map((g) => `<div class="small audit-row missing"><span class="audit-icon">✗</span><span class="grow">${esc(g.say)} <span class="muted">(AI noticed)</span></span></div>`).join("")}
  </div>`;
}

views.guide = () => {
  const steps = guide.steps(S);
  const mark = (st, i) => st.state === "done" ? "✓" : String(i + 1);
  const btn = (b, cls = "") => `<button class="${cls}" ${b.advanced ? `data-advanced="${esc(b.advanced)}"` : `data-action="${esc(b.action)}"`}>${esc(b.label)}</button>`;
  const doneCount = steps.filter((x) => x.state === "done").length;
  return `<div class="stepbar">${steps.map((st) => `<span class="${st.state}"></span>`).join("")}</div>
    <div class="muted small">${doneCount} of ${steps.length} steps done</div>
    ${steps.map((st, i) => `<div class="step ${st.state}">
      <div class="step-head"><span class="badge">${mark(st, i)}</span><span class="step-title grow">${esc(st.title)}</span>
        ${st.recording ? '<span class="rec small">● Rec</span>' : ""}</div>
      ${st.state === "done" ? `<div class="step-done"><span class="muted small grow">${esc(st.detail || "")}</span>${(st.secondary || []).map((b) => `<a ${b.advanced ? `data-advanced="${esc(b.advanced)}"` : `data-action="${esc(b.action)}"`}>${esc(b.label)}</a>`).join("")}</div>` : ""}
      ${st.state !== "current" ? "" : `<div class="step-body">
        <div class="muted">${esc(st.detail || "")}</div>
        ${st.picker ? `<div class="picks">${S.productions.map((r) => `<div class="pick${r.dir === S.dir ? " on" : ""}" role="button" data-action="pick-production" data-dir="${esc(r.dir)}">
          <span class="pick-name">${esc(r.name)}${r.dir === S.dir ? ' <span class="muted small">· open now</span>' : ""}</span>
          <span class="muted small">${esc(r.detail)}${r.when ? ` · ${esc(r.when)}` : ""}</span></div>`).join("")}</div>` : ""}
        ${st.modePicker ? modePicker() : ""}
        ${st.songPicker && S.prod ? `<select id="ref-song" class="wide">${S.prod.songs.map((s) => `<option value="${s.songId}">${esc(s.name)}</option>`).join("")}</select>` : ""}
        ${st.list && st.list.length ? `<div class="list">${st.list.map((x) => `<div class="list-row"><span class="grow">${esc(x.name)}</span><span class="muted small">${esc(x.status)}</span></div>`).join("")}</div>` : ""}
        ${S.busy && st.state === "current" ? `<div class="progress"><div style="width:${S.progress * 100}%"></div></div><div class="muted small progress-label">${esc(S.progressLabel || "")}</div>${stopButton()}` : ""}
        ${st.primary || (st.secondary || []).length ? `<div class="actions">${st.primary ? btn(st.primary, "primary") : ""}${(st.secondary || []).map((b) => btn(b, "ghost")).join("")}</div>` : ""}
      </div>`}
    </div>${st.id === "teach" && st.state === "done" ? auditCard() : ""}`).join("")}
    ${S.prod && S.unfinished && !S.busy ? `<div class="note"><b>UI Assist stopped</b><div>${esc(songName(S.unfinished.songId) || "")}: ${S.unfinished.left} step(s) left. Finished steps are kept.</div>
      <div class="actions"><button class="primary" data-action="carry-on">Carry on</button></div></div>` : ""}
    ${S.prod && S.lastWarnings && S.lastWarnings.length ? `<div class="note warn-note"><b>Check these</b>${S.lastWarnings.slice(0, 6).map((w) => `<div>${esc(w)}</div>`).join("")}
      <a data-advanced="generate">Open details</a></div>` : ""}`;
};

views.production = () => {
  if (!S.prod) return `<div class="empty">Open a production folder created by StyleCut Bridge.<br><br>
    <button class="primary" data-action="open">Open Production…</button></div>`;
  const head = S.prod.angles.map((a) => `<th>${esc(a.name)}</th>`).join("");
  const rows = S.prod.songs.map((s) => `<tr><td>${esc(s.name)}</td>${S.prod.angles.map((a) => {
    const takes = S.prod.takes.filter((t) => t.songId === s.songId && t.angleId === a.angleId && t.status !== "rejected");
    const pref = takes.some((t) => t.status === "preferred");
    return `<td>${takes.length ? `${takes.length} take${takes.length > 1 ? "s" : ""}${pref ? " ★" : ""}` : '<span class="muted">—</span>'}</td>`;
  }).join("")}</tr>`).join("");
  const shared = S.prod.assets.filter((x) => x.kind === "shared").length;
  return `<div class="card"><div class="row"><b class="grow">${esc(S.prod.production.name)}</b>
      <button data-action="open">Change…</button><button data-action="reload">Reload</button></div>
    <div class="muted">${S.prod.songs.length} songs · ${S.prod.angles.length} angles · ${S.prod.takes.length} takes · ${shared} shared assets</div></div>
    <h3>Recording matrix</h3><div class="card"><table><tr><th>Song</th>${head}</tr>${rows}</table></div>`;
};

views.import = () => `<div class="card"><p>Imports every verified file into bins
  <b>StyleCut / ${esc(S.prod ? S.prod.production.name : "…")}</b>. Files already in the project are not imported again.</p>
  <div class="row"><button class="primary" data-action="import" ${S.prod ? "" : "disabled"}>Import Production</button>
  <button data-action="relink" ${S.prod ? "" : "disabled"}>Relink Moved Files</button></div></div>
  ${S.lastImport ? `<div class="card"><b>Last import</b><br>Imported ${S.lastImport.imported.length}, already present ${S.lastImport.skipped.length},
  missing ${S.lastImport.missing.length}, errors ${S.lastImport.errors.length}
  ${[...S.lastImport.missing, ...S.lastImport.errors].map((m) => `<div class="warn">${esc(m.file)}: ${esc(m.reason || m.error)}</div>`).join("")}</div>` : ""}`;

views.media = () => {
  if (!S.prod) return `<div class="empty">No production loaded.</div>`;
  const byKind = (k) => S.prod.assets.filter((a) => a.kind === k);
  const row = (a) => `<tr><td>${esc(a.originalFilename)}</td><td>${esc(a.category || "")}</td>
    <td>${a.video ? `${a.video.width}×${a.video.height} @ ${a.video.frameRate}` : ""}</td>
    <td class="${a.transferState === "verified" ? "ok" : "warn"}">${esc(a.transferState)}</td></tr>`;
  return `<div class="row"><button data-action="analyze-video">Analyze Video (scenes, black frames, subject)</button></div>
    <h3>Shared footage</h3><div class="card"><table>${byKind("shared").map((a) => row(a) +
      `<tr><td colspan="4" class="src">Assigned to: ${(a.sharedSongIds || []).map(songName).join(", ") || "all songs"}</td></tr>`).join("") || '<tr><td class="muted">None</td></tr>'}</table></div>
    <h3>Performance takes</h3><div class="card"><table>${S.prod.takes.map((t) => {
      const a = S.prod.assets.find((x) => x.assetId === t.assetId) || { originalFilename: "(no file)", transferState: "on_device" };
      return `<tr><td>${esc(songName(t.songId))} / ${esc(angleName(t.angleId))} #${t.takeNumber}</td><td>${esc(t.status)}</td><td colspan="2">${row(a).replace(/^<tr>|<\/tr>$/g, "")}</td></tr>`;
    }).join("")}</table></div>
    <h3>Song audio</h3><div class="card"><table>${byKind("song_audio").map(row).join("")}</table></div>`;
};

views.reference = () => {
  if (!S.prod) return `<div class="empty">No production loaded.</div>`;
  const r = S.reference;
  return `<div class="card"><p>The reference sequence is your hand-made master edit. StyleCut only reads it; it is never modified.</p>
    <div class="row"><span>Song</span><select id="ref-song" class="grow">${S.prod.songs.map((s) =>
      `<option value="${s.songId}" ${r && r.songId === s.songId ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select></div>
    <div class="row"><button class="primary" data-action="set-reference">Use Active Sequence as Reference</button></div>
    ${r ? `<div class="muted">Current: <b>${esc(r.sequenceName)}</b> for ${esc(songName(r.songId))}</div>` : ""}</div>
    ${r ? reusedCard(r) : ""}`;
};

// Clips that are the same in every song (intro, overlay, logo): the user marks them before analysis.
function reusedCard(r) {
  const items = r.reusedItems || [];
  const fmt = (t) => (Number(t) / 254016000000).toFixed(2);
  return `<div class="card"><b>Reused in every song</b>
    <p class="muted">Before StyleCut analyses the reference, select the clips that should appear unchanged in every
    song (an intro, an overlay, a logo, a lower third) in the reference timeline, then mark them. Everything else is
    treated as song-specific and replaced per song.</p>
    <div class="row"><button class="primary" data-action="reuse-mark">Mark Selected Clips as Reused</button>
      <button data-action="reuse-none">Nothing is reused</button></div>
    ${items.length ? `<table>${items.map((it) => {
      const k = `${it.sequenceId || ""}:${it.trackKind}:${it.trackIndex}:${it.startTicks}`;
      return `<tr><td>${esc(it.trackKind === "video" ? "V" : "A")}${it.trackIndex + 1}</td><td>${fmt(it.startTicks)}s</td>
        <td class="grow">${esc(it.name)}${it.sequenceName && it.sequenceId !== r.sequenceId ? ` <span class="muted">(in ${esc(it.sequenceName)})</span>` : ""}</td>
        <td><select data-reuse-timing="${esc(k)}"><option value="fixed" ${it.timing === "fixed" ? "selected" : ""}>same position</option>
          <option value="follow" ${it.timing !== "fixed" ? "selected" : ""}>follow the music</option></select></td>
        <td><button data-action="reuse-remove" data-key="${esc(k)}">Remove</button></td></tr>`;
    }).join("")}</table>` : ""}
    <div class="muted">${r.reusedConfirmed ? (items.length ? `${items.length} clip(s) marked as reused.` : "Confirmed: nothing is reused.")
      : '<span class="warn">Not confirmed yet.</span>'}</div></div>`;
}

views.learning = () => {
  const sess = S.session && S.session.session;
  const status = sess ? sess.sessionStatus : "none";
  const can = Boolean(S.reference);
  return `<div class="card">
    ${!can ? `<div class="warn">Choose a reference sequence first.</div>` : ""}
    <div class="row"><b class="grow">Learning Session</b><span>${status === "recording" ? '<span class="rec">● Recording</span>' : esc(status)}</span></div>
    ${sess ? `<div class="muted">Started ${esc(sess.startedAt)} · ${sess.snapshotCount || 0} snapshots</div>` : ""}
    <div class="row" style="margin-top:8px">
      <button class="primary" data-action="ls-start" ${can && (!sess || status === "stopped") ? "" : "disabled"}>Start</button>
      <button data-action="ls-pause" ${status === "recording" ? "" : "disabled"}>Pause</button>
      <button data-action="ls-resume" ${["paused", "interrupted"].includes(status) ? "" : "disabled"}>Resume</button>
      <button class="danger" data-action="ls-stop" ${sess && status !== "stopped" ? "" : "disabled"}>Stop</button></div>
    <div class="row"><input id="bm-note" class="grow" placeholder="Bookmark note (what makes this work?)">
      <select id="bm-cat"><option value="technique">technique</option><option value="effect_combination">effect combo</option>
      <option value="masking">masking</option><option value="visual_treatment">visual</option><option value="creative_decision">decision</option></select>
      <button data-action="ls-bookmark" ${sess && status !== "stopped" ? "" : "disabled"}>Bookmark</button></div></div>
    <div class="card src">Recorded: Premiere listener events (project dirty, selection, track changes, effect drops, imports) and
      snapshots of the reference sequence every ${S.session ? S.session.intervalSec : 30}s and after edits. Not observable through
      Premiere's API: undo/redo, which tool was used, mask shapes and brush strokes, other extensions' internals.
      ${sess && sess.listenerErrors ? `<div class="warn">${sess.listenerErrors.map(esc).join("<br>")}</div>` : ""}</div>`;
};

views.history = () => {
  if (!S.analysis) return `<div class="empty">Stop the Learning Session and run Analyze to build the editing history.</div>`;
  const f = S.historyFilter;
  const items = S.analysis.history.filter((h) => f === "all" ? true
    : f === "retained" ? h.retainedInFinal === true : f === "abandoned" ? h.retainedInFinal === false
    : f === "observed" ? h.observationSource === "premiere_event" : f === "inferred" ? h.observationSource === "snapshot_diff"
    : f === "bookmarks" ? h.eventType === "bookmark" : true);
  const label = { premiere_event: "observed (Premiere event)", snapshot_diff: "inferred (snapshot diff)", manual_annotation: "your bookmark", visual_capture: "visual" };
  return `<div class="row"><select id="hist-filter">${["all", "retained", "abandoned", "inferred", "observed", "bookmarks"].map((x) =>
    `<option ${x === f ? "selected" : ""}>${x}</option>`).join("")}</select><span class="muted">${items.length} entries</span></div>
    <div class="card"><table>${items.slice(-400).map((h) => `<tr><td class="muted">${esc(h.timestamp.slice(11, 19))}</td>
      <td>${esc(h.eventType.replace(/^diff\.|^premiere\./, ""))}${h.effectKey ? ` <b>${esc(h.effectKey[0])}</b>` : ""}${h.paramName ? ` · ${esc(h.paramName)}` : ""}
      ${h.detail ? `<div class="src">${esc(h.detail)}</div>` : ""}<div class="src">${esc(label[h.observationSource] || h.observationSource)}</div></td>
      <td>${h.retainedInFinal === true ? '<span class="ok">kept</span>' : h.retainedInFinal === false ? '<span class="warn">not in final</span>' : ""}</td>
      <td>${pill(h.confidence)}</td></tr>`).join("")}</table></div>
    <h3>Experiments</h3><div class="card"><table>${S.analysis.experiments.map((e) => `<tr><td>${esc(e.subject)}
      <div class="src">${esc(e.startedAt.slice(11, 19))}–${esc(e.endedAt.slice(11, 19))} · ${e.operations.length} ops</div></td>
      <td>${esc(e.experimentStatus.replace("_", " "))}</td><td>${pill(e.confidence)}</td></tr>`).join("") || '<tr><td class="muted">None detected</td></tr>'}</table></div>`;
};

views.analyze = () => `<div class="card"><p>Analysis combines the final reference sequence (what survived) with the
  Learning Session (how you got there). Abandoned experiments are never reproduced.</p>
  ${S.reference && !S.reference.reusedConfirmed ? `<div class="warn">First, on Home (step 2), mark the clips reused in every song (intro, overlays), or confirm that nothing is.</div>` : ""}
  <div class="row"><button class="primary" data-action="analyze" ${S.reference ? "" : "disabled"}>Analyze Reference</button></div>
  ${S.busy === "Analyze" ? `<div class="progress"><div style="width:${S.progress * 100}%"></div></div>` : ""}</div>
  ${S.blueprint ? `<div class="card"><b>Editing Blueprint v${S.blueprint.version}</b> · ${S.blueprint.slots.length} clips ·
    ${S.blueprint.transitions.length} transitions
    ${(S.blueprint.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("")}
    ${(S.blueprint.unsupported || []).slice(0, 30).map((u) => `<div class="bad">Unsupported: ${esc(u.property)} — ${esc(u.reason)}</div>`).join("")}</div>` : ""}
  ${S.analysis ? `<div class="card"><b>Learning Session</b> · ${JSON.stringify(S.analysis.summary.experiments)}
    ${S.analysis.warnings.map((w) => `<div class="warn">${esc(w)}</div>`).join("")}</div>` : ""}`;

views.profile = () => {
  if (!S.profile) return `<div class="empty">Analyze the reference to build a Style Profile.</div>`;
  const m = S.profile.metrics;
  const rows = [["Average shot", fmt(m.averageShotSec)], ["Median shot", fmt(m.medianShotSec)], ["Cuts / minute", m.cutsPerMinute],
    ["Cuts on the beat", m.cutsOnBeatShare != null ? `${Math.round(m.cutsOnBeatShare * 100)}%` : "–"],
    ["Rapid cuts (<1s)", m.rapidCutShare], ["Long shots (>6s)", m.longShotShare],
    ["Performance : B-roll", m.performanceToBrollRatio], ["Transitions", m.transitionCount], ["Speed changes", m.speedChanges]];
  return `<div class="card"><table>${rows.map(([k, v]) => `<tr><td class="muted">${k}</td><td>${esc(v)}</td></tr>`).join("")}</table></div>
    <h3>Angles</h3><div class="card">${Object.entries(m.angleDistribution || {}).map(([a, n]) => `${esc(angleName(a))}: ${n}`).join(" · ")}</div>
    <h3>Shot length by section</h3><div class="card">${Object.entries(m.meanShotSecBySection || {}).map(([k, v]) => `${esc(k)} ${v.toFixed(2)}s`).join(" · ")}</div>
    <div class="card src">${S.profile.caveats.map(esc).join("<br>")}</div>`;
};

views.techniques = () => {
  if (!S.techniques.length) return `<div class="empty">No techniques yet. Analyze a reference sequence with effects.</div>`;
  return S.techniques.map((t) => `<div class="card"><div class="row"><input class="grow" data-tech-name="${t.techniqueId}" value="${esc(t.name)}">
    ${t.userApproved ? '<span class="ok">approved</span>' : t.rejected ? '<span class="bad">rejected</span>' : '<span class="muted">pending</span>'}</div>
    <div class="muted">${esc(t.reproducibilityStatus.replace(/_/g, " "))} · used on ${t.usedOnClipRefs.length} clip(s)${t.establishedByFinal ? " · in final edit" : " · not in final edit"}</div>
    ${t.unsupportedProperties.length ? `<div class="warn">Not reproducible: ${t.unsupportedProperties.map(esc).join(", ")}</div>` : ""}
    <div class="row" style="margin-top:6px"><button data-action="tech-approve" data-id="${t.techniqueId}">Approve</button>
    <button data-action="tech-reject" data-id="${t.techniqueId}">Reject</button><button data-action="tech-fav" data-id="${t.techniqueId}">${t.favorite ? "★" : "☆"}</button>
    <button data-action="tech-rename" data-id="${t.techniqueId}">Save name</button></div></div>`).join("");
};

// The master's decisions (backend decisions.py), grouped by kind. Approving marks a decision as part of your style;
// "not my style" leaves it out of the songs StyleCut makes (a cut or camera setup is kept and flagged for a hand edit)
// and never lets it count as a preference. Nothing here changes Premiere.
const KIND_LABEL = { cut: "Cuts", shot: "Camera setups", look: "Effects and speed", text: "Text", mask: "Masks", transition: "Transitions" };
views.decisions = () => {
  const rec = S.decisionRecord;
  if (!rec) return `<div class="empty">Press “Learn my style” on the home screen first.</div>`;
  const ds = rec.decisions;
  const n = (f) => ds.filter(f).length;
  const filter = S.decisionFilter || "all";
  const shown = ds.filter((d) => filter === "all" || (filter === "open" ? d.approved == null : d.kind === filter));
  const ctx = (c) => [c.section, c.beatInSection != null ? `beat ${Number(c.beatInSection).toFixed(1)}` : null, c.onBeat ? "on the beat" : null]
    .filter(Boolean).join(" · ");
  return `<div class="card"><b>What StyleCut saw in “${esc(rec.referenceSequenceName || "your master")}”</b>
      <div class="muted">${ds.length} decisions · ${n((d) => d.approved === true)} approved · ${n((d) => d.approved === false)} not my style ·
        ${n((d) => d.approved == null)} to review</div>
      <div class="muted small" style="margin-top:4px">These are facts read from your edit, not guesses. Approve the ones that are your
        style; only approved decisions are ever used as your preferences. “Not my style” is left out of the songs StyleCut makes.</div>
      <div class="actions"><button class="primary" data-action="dec-to-phone">Review on my phone</button>
        <button class="ghost" data-action="dec-approve-all">Approve all ${n((d) => d.approved == null)} open</button></div></div>
    ${profileCard()}
    ${aiCard()}
    <select id="dec-filter" class="wide" style="margin:0 0 8px">${[["all", "Everything"], ["open", "To review"],
      ...Object.entries(KIND_LABEL).filter(([k]) => rec.counts[k]).map(([k, l]) => [k, `${l} (${rec.counts[k]})`])]
      .map(([v, l]) => `<option value="${v}" ${v === filter ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>
    ${shown.slice(0, 200).map((d) => `<div class="list-row dec">
      <div class="grow"><div>${esc(d.observed)}</div><div class="muted small">${esc(KIND_LABEL[d.kind] || d.kind)}${ctx(d.context || {}) ? ` · ${esc(ctx(d.context))}` : ""}</div>
        ${(S.profileHints || {})[d.decisionId] ? `<div class="small hint">↺ ${esc(S.profileHints[d.decisionId].text)}</div>` : ""}</div>
      <button class="small-btn ${d.approved === true ? "primary" : "ghost"}" data-action="dec-set" data-id="${d.decisionId}" data-v="yes" title="My style">✓</button>
      <button class="small-btn ${d.approved === false ? "danger" : "ghost"}" data-action="dec-set" data-id="${d.decisionId}" data-v="no" title="Not my style">✕</button>
    </div>`).join("")}
    ${shown.length > 200 ? `<div class="muted small">Showing 200 of ${shown.length}. Use the filter above.</div>` : ""}`;
};

// Your style across productions (backend preferences.py): built only from your own ✓ / ✕ verdicts. Each preference
// stays with the productions it came from until you choose "Use everywhere"; even then it only adds a hint.
const PREF_STATUS = { my_style: ["My style", "ok"], not_my_style: ["Not my style", "bad"], mixed: ["Mixed", "muted"] };
function profileCard() {
  const prof = S.profile;
  if (!prof) return "";
  const prefs = (prof.preferences || []).filter((p) => !p.forgotten)
    .sort((a, b) => (b.mine + b.notMine) - (a.mine + a.notMine)).slice(0, 12);
  const notes = (prof.notes || []).length;
  return `<div class="card"><div class="row"><b class="grow">Your style across productions</b><span class="muted small">v${prof.version}</span></div>
    ${!prefs.length ? `<div class="muted small">Nothing yet. Mark decisions ✓ or ✕ and the patterns show up here, with the reason.</div>`
    : prefs.map((p) => `<div class="pref"><div>${esc(p.statement)} <span class="pill ${PREF_STATUS[p.status][1]}">${PREF_STATUS[p.status][0]}</span></div>
        <div class="muted small">${esc(p.why)}</div>
        <div class="row small-gap"><span class="muted small grow">${p.scope === "everywhere" ? "Used in every production" : "This production only"}</span>
          <button class="small-btn ghost" data-action="pref-scope" data-key="${esc(p.key)}" data-v="${p.scope === "everywhere" ? "production" : "everywhere"}"
            title="${p.scope === "everywhere" ? "Keep it to the productions it came from" : "Show it as a hint in your other productions"}">${p.scope === "everywhere" ? "Only here" : "Use everywhere"}</button>
          <button class="small-btn ghost" data-action="pref-forget" data-key="${esc(p.key)}" title="Forget this preference">Forget</button></div></div>`).join("")}
    ${notes ? `<div class="muted small" style="margin-top:6px">${notes} note(s) from your phone are kept as notes, not turned into rules.</div>` : ""}</div>`;
}

async function refreshProfile() {
  try {
    const r = await (await backend()).run("editor_profile", { productionDir: S.dir });
    S.profile = r.profile;
    S.profileHints = r.hints || {};
  } catch (e) {
    S.profile = null; S.profileHints = {};
  }
}

// Optional AI reading of the master (backend reasoning.py). Always labelled unconfirmed; never used as style.
function aiCard() {
  const it = S.interpretation;
  const facts = it ? Object.fromEntries((it.facts || []).map((f) => [f.id, f.text])) : {};
  return `<div class="card"><div class="row"><b class="grow">AI reading</b><span class="muted small">optional · unconfirmed</span></div>
    ${!it ? `<div class="muted small">StyleCut works without AI. If you've set up a model, it can describe what your edit seems
      to aim for, citing only what StyleCut observed.</div>`
    : `<div class="muted small">${esc(it.status)}</div>
      ${it.objective ? `<div style="margin-top:6px">${esc(it.objective)}</div>` : ""}
      ${(it.inferences || []).map((x) => `<div class="list-row"><div class="grow">${esc(x.statement)}
        <div class="muted small">${Math.round(x.confidence * 100)}% · based on ${x.basedOn.map((b) => esc(facts[b] || b)).join("; ")}</div></div></div>`).join("")}
      ${(it.questions || []).map((q) => `<div class="small warn">? ${esc(q)}</div>`).join("")}`}
    <div class="actions"><button class="ghost" data-action="ai-read">${it && it.aiUsed ? "Ask again" : "Ask AI to explain my edit"}</button></div></div>`;
}

async function setDecisions(ids, approved) {
  await task("Save", async () => {
    const b = await backend();
    for (const id of ids) {
      const r = await b.run("approve_decision", { productionDir: S.dir, decisionId: id, approved });
      const i = S.decisionRecord.decisions.findIndex((d) => d.decisionId === id);
      if (i >= 0) S.decisionRecord.decisions[i] = r.decision;
    }
    await refreshProfile();
  });
}

views.mapping = () => {
  if (!S.blueprint) return `<div class="empty">Analyze the reference first.</div>`;
  const targets = S.prod.songs.filter((s) => s.songId !== S.blueprint.referenceSongId);
  const cur = S.mappingSong || (targets[0] && targets[0].songId);
  const plan = S.plans.find((p) => p.songId === cur && p.plan);
  return `<div class="row"><select id="map-song" class="grow">${targets.map((s) => `<option value="${s.songId}" ${s.songId === cur ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select>
    <button data-action="plan-one">Map Footage</button></div>
    ${plan ? `<div class="card"><table>${plan.plan.mapping.entries.map((e) => {
      const slot = S.blueprint.slots.find((x) => x.slotId === e.slotId) || {};
      const takes = slot.role === "performance" ? S.prod.takes.filter((t) => t.songId === cur && t.angleId === slot.angleId && t.status !== "rejected") : [];
      return `<tr><td>${esc(slot.name || e.slotId)}<div class="src">${esc(slot.role)}${slot.angleId ? " · " + esc(angleName(slot.angleId)) : ""}</div></td>
        <td>${e.status === "missing" ? `<span class="bad">missing</span>` : esc(e.status)}<div class="src">${esc(e.reason)}</div>
        ${takes.length > 1 ? `<select data-override="${e.slotId}">${takes.map((t) => `<option value="${t.takeId}" ${t.takeId === e.takeId ? "selected" : ""}>take ${t.takeNumber}${t.status === "preferred" ? " ★" : ""}</option>`).join("")}</select>` : ""}
        <button data-action="exclude" data-slot="${e.slotId}">Exclude</button></td><td>${pill(e.confidence)}</td></tr>`;
    }).join("")}</table></div>` : `<div class="empty">Click Map Footage to build the mapping for this song.</div>`}`;
};

views.sync = () => {
  if (!S.prod) return `<div class="empty">No production loaded.</div>`;
  return `<div class="card src">Offset = song position at the first video frame. Signal analysis and device clocks are compared;
    disagreements are never applied silently.</div>
    <div class="row"><button data-action="sync-all">Sync All Takes</button></div>
    <div class="card"><table>${S.prod.takes.filter((t) => t.status !== "rejected").map((t) => {
      const s = t.sync || {};
      const d = s.decision || {};
      return `<tr><td>${esc(songName(t.songId))} / ${esc(angleName(t.angleId))} #${t.takeNumber}
        ${(d.reasons || []).map((r) => `<div class="src">${esc(r)}</div>`).join("")}</td>
        <td>${s.appliedOffsetSec != null ? `${s.appliedOffsetSec.toFixed(3)}s <span class="src">${esc(s.appliedSource)}</span>` : '<span class="warn">unsynced</span>'}</td>
        <td>${d.confidence ? pill(d.confidence) : ""}</td>
        <td><input data-manual="${t.takeId}" size="6" placeholder="manual s"><button data-action="sync-one" data-id="${t.takeId}">Sync</button>
        <button data-action="calibrate" data-id="${t.takeId}" title="Use this clap-along take to measure the real headphone delay">Calibrate</button></td></tr>`;
    }).join("")}</table></div>`;
};

views.music = () => {
  if (!S.prod) return `<div class="empty">No production loaded.</div>`;
  return `<div class="row"><button data-action="music-all">Analyze All Songs</button></div>` + S.prod.songs.map((s) => {
    const a = S.music[s.songId];
    return `<div class="card"><div class="row"><b class="grow">${esc(s.name)}</b>
      ${a ? `<span>${a.tempoBpm.toFixed(1)} BPM</span><span class="muted">(alt ${a.tempoCandidates.slice(1).map((c) => c.bpm.toFixed(0)).join("/")})</span>` : ""}
      <button data-action="music-one" data-id="${s.songId}">${a ? "Re-analyze" : "Analyze"}</button></div>
      ${a ? `<table>${a.sections.map((x, i) => `<tr><td>${fmt(x.startSec)}–${fmt(x.endSec)}</td><td>${esc(x.cluster)}</td>
        <td><select data-section="${s.songId}:${i}">${["", "intro", "verse", "pre-chorus", "chorus", "bridge", "outro", "breakdown"].map((l) =>
          `<option value="${l}" ${x.label === l ? "selected" : ""}>${l || "—"}</option>`).join("")}</select></td>
        <td class="src">${x.labelSource === "user" ? "yours" : "estimate"}</td></tr>`).join("")}</table>
        <div class="src">Downbeats: ${pill(a.downbeatConfidence)} · all values are estimates until you correct them</div>` : ""}
      ${lyricsCard(s)}</div>`;
  }).join("");
};

// Lyrics per song: needed when the reference has text that follows the lyrics.
function lyricsCard(s) {
  const doc = S.lyrics && S.lyrics[s.songId];
  const text = doc ? doc.lines.map((l) => l.text).join("\n") : "";
  return `<h3>Lyrics</h3>
    <textarea data-lyrics="${s.songId}" rows="4" style="width:100%" placeholder="Paste the lyrics, one line per line">${esc(text)}</textarea>
    <div class="row"><button data-action="lyrics-transcript" data-id="${s.songId}">Time from Premiere transcript</button>
      <button data-action="lyrics-lrc" data-id="${s.songId}">Import .lrc…</button></div>
    ${doc ? `<table>${doc.lines.slice(0, 60).map((l) => `<tr><td class="muted">${fmt(l.start)}</td><td>${esc(l.text)}</td>
      <td>${pill(l.confidence)}</td></tr>`).join("")}</table>
      <div class="src">${esc(doc.source)} · ${doc.lines.length} lines${doc.matchedShare != null ? ` · ${Math.round(doc.matchedShare * 100)}% of words matched the transcript` : ""}</div>` : ""}`;
}

views.generate = () => {
  if (!S.blueprint) return `<div class="empty">Analyze a reference sequence first.</div>`;
  const targets = S.prod.songs.filter((s) => s.songId !== S.blueprint.referenceSongId);
  return `<div class="card"><b>Replicate Project for Different Songs</b>
    <div class="muted">Reference: ${esc(S.blueprint.referenceSequenceName)} · Blueprint v${S.blueprint.version}</div>
    ${targets.map((s) => `<div class="row"><input type="checkbox" data-target="${s.songId}" checked><span class="grow">${esc(s.name)}</span>
      <span class="src">${S.music[s.songId] ? "analyzed" : "no music analysis"}</span></div>`).join("")}
    ${modePicker()}
    <div class="row" style="margin-top:6px"><span>Aspect</span><select id="aspect"><option value="">Same as reference</option><option value="9:16">9:16</option>
      <option value="16:9">16:9</option><option value="1:1">1:1</option><option value="4:5">4:5</option></select>
      <label><input type="checkbox" id="fill-sections"> Fill extra sections by repeating</label></div>
    <div class="row"><button data-action="plan-all">1. Review Plans</button>
      <button class="primary" data-action="generate" ${S.plans.some((p) => p.plan) ? "" : "disabled"}>2. Generate Sequences</button></div>
    ${S.busy ? `<div class="progress"><div style="width:${S.progress * 100}%"></div></div><div class="muted progress-label">${esc(S.progressLabel || "")}</div>` : ""}</div>
    ${S.plans.map((p) => p.plan ? `<div class="card"><div class="row"><b class="grow">${esc(songName(p.songId))}</b>${pill(p.plan.confidence)}</div>
      <div class="muted">${p.plan.placements.length} clips · mapping ${esc(JSON.stringify(p.plan.mapping.summary))}</div>
      ${p.plan.warnings.map((w) => `<div class="warn">${esc(w)}</div>`).join("")}
      ${p.plan.placements.filter((x) => x.text && x.text.text !== x.text.original).map((x) =>
        `<div class="src">Text ${fmt(x.startSec)}: "${esc(x.text.original)}" → "${esc(x.text.text)}" (${esc(x.text.kind.replace("_", " "))})</div>`).join("")}
      ${p.result ? `<div class="${p.result.status === "succeeded" ? "ok" : "warn"}">Generated: ${esc(p.result.sequenceName)} (${esc(p.result.status)}),
        ${p.result.placed} placed, ${p.result.failed.length} failed, ${p.result.unsupported.length} unsupported</div>
        ${p.result.failed.map((f) => `<div class="bad">${esc(f.name || f.slotId)}: ${esc(f.error)}</div>`).join("")}
        ${(p.result.uiAssist || []).map((u) => `<div class="${u.status === "verified" ? "ok" : "warn"}">${u.action === "set_speed" ? `Speed ${Math.round(u.speed * 100)} %` : u.action === "set_text" ? `Word "${u.original || "?"}" → "${esc(u.text || "read on screen, then replaced")}"` : u.action === "replay" ? `As in your edit: ${esc(u.label || "recorded steps")}` : "Object Mask on the performer"}:
          ${esc(u.name || u.slotId)} at ${fmt(u.atSec)} — ${esc(u.status)}${u.detail ? ` (${esc(u.detail)})` : ""}${u.watcher ? `<div class="muted">Watcher: ${esc(u.watcher.tellUser || u.watcher.seen || "")}${u.retried ? " (tried again)" : ""}</div>` : ""}</div>`).join("")}
        ${S.busy === "UI Assist" ? stopButton() : (p.result.uiAssist || []).some((u) => u.status !== "verified")
          ? `<button data-action="ui-assist" data-song="${p.songId}">Run UI Assist (StyleCut Bridge clicks for you)</button>` : ""}
        ${p.result.unsupported.slice(0, 20).map((u) => `<div class="warn">${esc(u.property)}: ${esc(u.reason)}</div>`).join("")}` : ""}</div>`
      : `<div class="card muted">${esc(songName(p.songId))}: ${esc(p.skipped || "")}</div>`).join("")}`;
};

views.generated = () => {
  const done = S.plans.filter((p) => p.result);
  return done.length ? done.map((p) => `<div class="card"><b>${esc(p.result.sequenceName)}</b> · ${esc(p.result.status)}
    <div class="muted">Editable sequence in "Generated Sequences". The reference was not modified.</div>
    <div class="row"><button data-action="send-approval" data-song="${p.songId}">Send to phone to approve</button>
    ${p.approval ? `<span class="muted">${esc(p.approval)}</span>` : ""}</div></div>`).join("")
    + (done.length > 1 ? `<div class="row"><button data-action="send-approval-all">Send all to phone</button></div>` : "")
    + `<div class="muted">The phone gets a small preview. "Approve export" there exports it (H.264, match source) to the
       production's Exports folder; "Needs changes" sends your note back here.</div>`
    : `<div class="empty">Generated sequences appear here.</div>`;
};

views.diagnostics = () => `<div class="card"><div class="row"><span>StyleCut root</span>
    <input id="root" class="grow" value="${esc(S.settings.root || deriveRoot(S.dir) || "")}"><button data-action="save-root">Save</button></div>
    <div class="row"><button data-action="probe">Probe Premiere Capabilities</button><button data-action="ping">Test Backend</button></div>
    <div class="muted">Backend transport: ${esc(S.backend ? S.backend.transport : "not connected")}</div></div>
  ${S.caps ? `<div class="card"><b>Premiere ${esc(S.caps.premiereVersion)}</b> · UXP ${esc(S.caps.uxpVersion)}
    <pre>${esc(JSON.stringify(S.caps.api, null, 1))}</pre><pre>${esc(JSON.stringify(S.caps.events, null, 1))}</pre>
    ${S.caps.notes.map((n) => `<div class="warn">${esc(n)}</div>`).join("")}</div>` : ""}`;

// ---------------------------------------------------------------- actions
const actions = {
  async open() {
    const dir = await storage.pickFolder();
    if (!dir) return;
    if (!(await storage.exists(storage.join(dir, "Production.json")))) return toast("That folder has no Production.json", true);
    S.choosing = false;
    await task("Open", () => loadProduction(dir));
  },
  "pick-production": (btn) => {
    const dir = btn.dataset.dir;
    S.choosing = false;
    if (dir === S.dir) return render();
    return task("Open", () => loadProduction(dir));
  },
  "check-footage": () => task("Checking footage", async (prog) => {
    const { askFootageReview } = require("./src/footageReview");
    prog(0.05, "Measuring every take (focus, light, blur, shake, framing)");
    const r = await askFootageReview(S.settings.root || deriveRoot(S.dir), {
      productionDir: S.dir, productionName: S.prod.production.name, runJob: async (name, params) => (await backend()).run(name, params),
    });
    S.footageLine = r.line;
    toast(r.asked ? `${r.line}. Sent to your phone: Questions → Footage check.` : r.line);
  }),
  "choose-production": async () => { S.choosing = true; S.view = "guide"; S.advanced = false; await refreshProductions(); render(); },
  "choose-cancel": () => { S.choosing = false; render(); },
  reload: () => task("Reload", () => loadProduction(S.dir)),
  import: () => task("Import", async (prog) => {
    S.lastImport = await importer.importProduction(S.dir, { onProgress: prog });
    S.settings = await storage.saveSettings({ imported: { ...(S.settings.imported || {}), [S.prod.production.productionId]: new Date().toISOString() } });
    toast(`Imported ${S.lastImport.imported.length} clip(s)${S.lastImport.missing.length ? `, ${S.lastImport.missing.length} missing` : ""}`, S.lastImport.missing.length > 0);
  }),
  relink: () => task("Relink", async () => {
    const r = await importer.relinkMissing(S.dir);
    toast(`Relinked ${r.relinked.length}, failed ${r.failed.length}`);
  }),
  async "set-reference"() {
    await task("Reference", async () => {
      const proj = await P.project();
      const seq = await proj.getActiveSequence();
      if (!seq) throw new Error("Open the reference sequence in the timeline first.");
      const songId = fieldValue($("#ref-song"));
      if (!songId) throw new Error("Choose the song this reference is for.");
      await P.setProps(proj, seq, { "stylecut.role": "reference", "stylecut.songId": songId });
      const sameSeq = S.reference && S.reference.sequenceId === seq.guid.toString();
      await saveReference({ sequenceId: seq.guid.toString(), sequenceName: seq.name, songId, sessionId: null, recordSkipped: false,
                            reusedItems: sameSeq ? S.reference.reusedItems || [] : [],
                            reusedConfirmed: sameSeq ? Boolean(S.reference.reusedConfirmed) : false,
                            productionId: S.prod.production.productionId });
    });
  },
  async "ls-start"() {
    await task("Start session", async () => {
      const proj = await P.project();
      const seq = await P.sequenceById(proj, S.reference.sequenceId);
      if (!seq) throw new Error("Reference sequence not found.");
      S.session = new LearningSession(S.dir, S.prod.production.productionId, { onChange: () => onSessionChange() });
      const sess = await S.session.start(seq);
      await saveReference({ sessionId: sess.sessionId });
    });
  },
  "ls-skip": () => task("Skip recording", () => saveReference({ recordSkipped: true })),
  // A new sequence for the picked song with every camera setup lined up with the song, ready to edit by hand.
  "start-master": () => task("Start my master", async (prog) => {
    const songId = fieldValue($("#ref-song"));
    if (!songId) throw new Error("Pick the song you want to edit first.");
    const r = await (await backend()).run("starter_plan", { productionDir: S.dir, songId });
    const done = await require("./src/generator").startMaster(S.dir, r.plan, { onProgress: (p, step) => prog(p, step) });
    toast(`“${done.sequenceName}” is open: your camera setups are lined up with the song.` +
          (r.missing.length ? ` Missing: ${r.missing.join(", ")}.` : "") + " Edit it, then press “Use open sequence as master”.");
  }),
  // Start teaching from a different edit (a new style, a test master). The old master's files stay (its blueprint,
  // decisions and made songs); its Reference.json is kept next to it as Reference.before-<time>.json.
  async "new-master"() {
    await task("New master", async () => {
      if (S.reference && S.reference.sequenceId) await storage.writeJson(meta(`Reference.before-${Date.now()}.json`), S.reference);
      await storage.writeJson(meta("Reference.json"), {});
      S.reference = null; S.blueprint = null; S.profile = null; S.analysis = null;
    });
  },
  // Put the master's song on the open master (a master made before Start my master added the song).
  "add-song": () => task("Add the song", async () => {
    const proj = await P.project();
    const seq = await proj.getActiveSequence();
    if (!seq) throw new Error("Open your master in the timeline first.");
    const songId = (S.reference && S.reference.songId) || fieldValue($("#ref-song"));
    if (!songId) throw new Error("Pick the song first.");
    const r = await (await backend()).run("starter_plan", { productionDir: S.dir, songId });
    const songPl = r.plan.placements.find((p) => p.role === "song_audio");
    if (!songPl) throw new Error("This song's music file is not on the Mac.");
    const { track } = await require("./src/generator").addSong(S.dir, seq.guid.toString(), songPl);
    toast(`The song is on A${track + 1}, lined up with your takes; the other audio tracks are muted.`);
  }),
  // Carry on recording after "Stop recording" (stopped by mistake, or more to edit).
  "ls-continue": () => task("Keep recording", async () => {
    if (!S.reference || !S.reference.sessionId) throw new Error("There is no recording to continue.");
    if (S.session && ["recording", "paused", "interrupted"].includes(S.session.session && S.session.session.sessionStatus)) return;
    S.session = new LearningSession(S.dir, S.prod.production.productionId, { onChange: () => onSessionChange() });
    await S.session.reopen(meta("LearningSessions", S.reference.sessionId));
    S.analysis = null;
    toast("Recording again: carry on editing.");
  }),
  // Throw away the current recording (e.g. Premiere needs a fix first): back to "Start recording my edit".
  "ls-discard": () => task("Discard recording", async () => {
    if (S.session) await S.session.discard();
    S.session = null; S.analysis = null;
    await saveReference({ sessionId: null, recordSkipped: false });
    toast("Recording discarded. Press “Start recording my edit” when you're ready.");
  }),
  "ls-pause": () => task("Pause", () => S.session.pause()),
  "ls-resume": () => task("Resume", () => S.session.resume()),
  "ls-stop": () => task("Stop", async () => {
    await S.session.stop();
    const b = await backend();
    await b.run("analyze_session", { productionDir: S.dir, sessionId: S.session.session.sessionId });
    S.analysis = await storage.readJson(meta("LearningSessions", S.session.session.sessionId, "analysis.json"));
  }),
  "ls-bookmark": () => task("Bookmark", async () => {
    await S.session.bookmark(fieldValue($("#bm-note")), fieldValue($("#bm-cat")));
    toast("Bookmarked");
  }),
  "reuse-mark": () => task("Mark reused", async () => {
    const proj = await P.project();
    const seq = await proj.getActiveSequence();
    // the master itself, or a sequence nested in it (open the nest and select inside it)
    const ref = seq ? await P.sequenceById(proj, S.reference.sequenceId) : null;
    const tree = ref ? await takeSnapshot([ref], { trigger: "reuse", opts: { includeNests: true, params: false } }) : null;
    const ids = new Set(((tree && tree.sequences) || []).map((s) => s.sequenceId));
    if (!seq || !ids.has(seq.guid.toString())) throw new Error(`Open "${S.reference.sequenceName}" (or a nest inside it) in the timeline and select the clips there.`);
    const sel = await reuse.selectedItems(seq);
    if (!sel.length) throw new Error("Nothing is selected in the reference timeline.");
    await saveReference({ reusedItems: reuse.merge(S.reference.reusedItems, sel), reusedConfirmed: true });
    toast(`${sel.length} clip(s) marked as reused`);
  }),
  "reuse-none": () => task("Mark reused", async () => { await saveReference({ reusedItems: [], reusedConfirmed: true }); }),
  "reuse-remove": (el) => task("Mark reused", async () => {
    const items = (S.reference.reusedItems || []).filter((it) => `${it.sequenceId || ""}:${it.trackKind}:${it.trackIndex}:${it.startTicks}` !== el.dataset.key);
    await saveReference({ reusedItems: items });
  }),
  analyze: () => task("Analyze", async (prog) => {
    if (!S.reference.reusedConfirmed) {
      S.view = "reference";
      throw new Error("First mark the clips that are reused in every song (or confirm that nothing is) on Home, step 2.");
    }
    const proj = await P.project();
    const seq = await P.sequenceById(proj, S.reference.sequenceId);
    if (!seq) throw new Error("Reference sequence not found.");
    const assetIds = await importer.assetIdByProjectItem(S.dir);
    const snap = await takeSnapshot([seq], { trigger: "analysis", projectGuid: proj.guid.toString(), opts: { assetIdByProjectItem: assetIds, includeNests: true } });
    const snapPath = meta("Sequences", `${S.reference.sequenceId}-final.json`);
    await storage.writeJson(snapPath, snap);
    const b = await backend();
    if (!S.music[S.reference.songId]) {
      const m = await b.run("analyze_music", { productionDir: S.dir, songId: S.reference.songId }, (p) => prog(p * 0.4));
      S.music[S.reference.songId] = m.analysis;
    }
    // The master's own words (Whisper on its vocals, on this Mac) so text layers can be matched to the lyric sung
    // at their time; kept when the creator already gave lyrics (live 2026-12-12: the master song had none)
    if (!S.lyrics[S.reference.songId]) {
      prog(0.42, `Listening to the words of ${songName(S.reference.songId)}`);
      try { await b.run("transcribe_song", { productionDir: S.dir, songId: S.reference.songId });
            S.lyrics[S.reference.songId] = await storage.readJson(meta("Lyrics", `${S.reference.songId}.json`)); }
      catch (e) { console.warn("transcription skipped:", e && e.message); }
    }
    const r = await b.run("analyze_reference", {
      productionDir: S.dir, songId: S.reference.songId, sessionId: S.reference.sessionId || undefined,
      reusedItems: S.reference.reusedItems || [],
      snapshotPath: snapPath, sequenceId: S.reference.sequenceId,
      // transitions and Object Masks are read from the saved project file (the API cannot read them)
      projectPath: proj.path || undefined,
      blueprintId: S.blueprint ? S.blueprint.blueprintId : undefined, profileId: S.profile ? S.profile.profileId : undefined,
    }, (p) => prog(0.4 + p * 0.6));
    await saveReference({ blueprintPath: r.blueprintPath, profilePath: r.profilePath });
    S.blueprint = await storage.readJson(r.blueprintPath);
    S.profile = await storage.readJson(r.profilePath);
    S.techniques = (await storage.readJson(r.techniquesPath)).techniques;
    if (r.decisionRecordPath) { S.decisionRecord = await storage.readJson(r.decisionRecordPath); S.decisionCounts = S.decisionRecord.counts; }
    if (S.reference.sessionId) S.analysis = await storage.readJson(meta("LearningSessions", S.reference.sessionId, "analysis.json"));
    prog(0.97, "Checking what I learned and what is missing");
    try {
      S.audit = await b.run("learn_audit", { productionDir: S.dir, blueprintPath: r.blueprintPath,
        sessionId: S.reference.sessionId || undefined, reusedItems: S.reference.reusedItems || [],
        projectPath: proj.path || undefined });
    } catch (e) { console.warn("learn audit skipped:", e && e.message); }
  }),
  "tech-approve": (el) => updateTechnique(el.dataset.id, { userApproved: true, rejected: false }),
  "tech-reject": (el) => updateTechnique(el.dataset.id, { userApproved: false, rejected: true }),
  "tech-fav": (el) => updateTechnique(el.dataset.id, { favorite: !S.techniques.find((t) => t.techniqueId === el.dataset.id).favorite }),
  "tech-rename": (el) => updateTechnique(el.dataset.id, { name: document.querySelector(`[data-tech-name="${el.dataset.id}"]`).value }),
  "plan-one": () => planSongs([fieldValue($("#map-song"))]),
  "plan-all": () => planSongs(Array.from(document.querySelectorAll("[data-target]")).filter((c) => c.checked).map((c) => c.dataset.target)),
  exclude: (el) => { setOverride(S.mappingSong, el.dataset.slot, { exclude: true }); return planSongs([S.mappingSong]); },
  generate: () => task("Generate", (prog) => generateAll(prog)),
  // Make, then straight on to the Premiere-screen steps (words in Composer/Graphic text, Object Masks): StyleCut
  // Bridge clicks them, nothing for the creator to do (live 2026-12-12: "Why do I have to do things by hand?")
  "replicate-all": async () => {
    const since = new Date().toISOString();
    await actions["make-songs"]();
    const last = (S.log || []).filter((l) => l.at >= since).reverse().find((l) => l.task === "Make songs");
    if (last && last.ok) await actions["ui-assist-all"]();
  },
  "make-songs": () => task("Make songs", async (prog) => {
    const ids = guide.targetSongs(S).map((s) => s.songId);
    if (!ids.length) throw new Error("This production has only one song.");
    // Songs without lyrics are transcribed on this Mac first (backend transcribe_song: Whisper on the vocals), so
    // the words in the edit are this song's words; lines it is unsure of go to the phone after the Make.
    for (const [k, id] of ids.entries()) {
      prog(0.01 + 0.04 * k / ids.length, `Listening to the words of ${songName(id)}`);
      try { await (await backend()).run("transcribe_song", { productionDir: S.dir, songId: id }); }
      catch (e) { console.warn("transcription skipped:", e && e.message); }
    }
    prog(0.05, "Planning each song from your master");
    await doPlan(ids, (p) => prog(0.05 + p * 0.1));
    await generateAll((p, step) => prog(0.15 + p * 0.85, step));
    const res = S.plans.filter((p) => p.result);
    S.lastWarnings = S.plans.flatMap((p) => [
      ...(p.skipped ? [`${songName(p.songId)}: ${p.skipped}`] : []),
      ...(p.plan ? p.plan.warnings.map((w) => `${songName(p.songId)}: ${w}`) : []),
      ...(p.result ? p.result.failed.map((f) => `${songName(p.songId)}: ${f.name || f.slotId} — ${f.error}`) : []),
    ]);
    const empty = S.plans.filter((p) => p.plan && p.plan.empty);
    if (empty.length && !res.length) throw new Error(`Nothing from your master could be placed in ${empty.map((p) => songName(p.songId)).join(", ")}. On the phone, pick which part of the song you recorded, then make it again.`);
    toast(`${res.length} song${res.length === 1 ? "" : "s"} made${empty.length ? ` · ${empty.length} could not be made` : ""}${S.lastWarnings.length ? ` · ${S.lastWarnings.length} thing(s) to check` : ""}`);
    refreshUnfinished().catch(() => null);
  }),
  "tour-next": () => { S.tour = S.tour + 1 >= TOUR.length ? null : S.tour + 1; if (S.tour === null) tourDone(); render(); },
  "dec-set": (el) => {
    const d = S.decisionRecord.decisions.find((x) => x.decisionId === el.dataset.id);
    const want = el.dataset.v === "yes";
    return setDecisions([el.dataset.id], d && d.approved === want ? null : want);   // tap again to clear
  },
  "dec-to-phone": () => task("Send to phone", async (prog) => {
    const { askDecisionReview } = require("./src/decisionReview");
    const made = S.plans.find((p) => p.result && p.plan);
    prog(0.1, "Exporting a small preview of your master (read only)");
    await askDecisionReview(S.settings.root || deriveRoot(S.dir), {
      productionDir: S.dir, record: S.decisionRecord, referenceSequenceId: S.reference.sequenceId,
      target: made ? { sequenceId: made.result.sequenceId, songName: songName(made.songId),
                       planPath: meta("Plans", `${made.plan.planId}.json`) } : null,
      runJob: async (name, params) => (await backend()).run(name, params),
    });
    toast("Sent to your phone: open Questions in StyleCut Remote.");
  }),
  "ai-read": () => task("AI reading", async () => {
    const r = await (await backend()).run("interpret_master", { productionDir: S.dir });
    S.interpretation = await storage.readJson(r.path);
    toast(r.status, !r.aiUsed);
  }),
  "mode-compare": () => task("Compare modes", async (prog) => {
    const { askModeCompare } = require("./src/modeCompare");
    const targets = guide.targetSongs(S);
    if (!targets.length) throw new Error("Add another song first.");
    const song = targets.find((s) => !S.plans.some((p) => p.songId === s.songId && p.result)) || targets[0];
    prog(0.1, `Making two rough cuts of ${song.name} (Premiere is not used)`);
    const r = await askModeCompare(S.settings.root || deriveRoot(S.dir), {
      productionDir: S.dir, blueprintPath: S.reference.blueprintPath, songId: song.songId,
      runJob: async (name, params) => (await backend()).run(name, params),
    });
    toast(`Sent to your phone: compare Strict and Adaptive on ${r.songName}.`);
  }),
  "pref-scope": (el) => task("Save", async () => {
    await (await backend()).run("set_preference", { productionDir: S.dir, key: el.dataset.key, scope: el.dataset.v });
    await refreshProfile();
  }),
  "pref-forget": (el) => task("Forget", async () => {
    await (await backend()).run("set_preference", { productionDir: S.dir, key: el.dataset.key, forgotten: true });
    await refreshProfile();
  }),
  "dec-approve-all": () => setDecisions(S.decisionRecord.decisions.filter((d) => d.approved == null).map((d) => d.decisionId), true),
  "tour-back": () => { S.tour = Math.max(0, S.tour - 1); render(); },
  "tour-close": () => { S.tour = null; tourDone(); render(); },
  tour: () => { S.tour = 0; render(); },
  "toggle-advanced": () => { S.advanced = !S.advanced; if (!S.advanced) S.view = "guide"; render(); },
};

async function tourDone() { S.settings = await storage.saveSettings({ tutorialSeen: true }); }

async function generateAll(prog) {
    // an empty plan (backend plan_generation: nothing but audio could be placed) is not built: its warning says why
    for (const p of S.plans) if (p.plan && p.plan.empty) p.result = null;
    const ready = S.plans.filter((p) => p.plan && !p.plan.empty);
    let i = 0;
    for (const p of ready) {
      const before = p.result && p.result.sequenceId;
      const beforeNests = (p.result && p.result.nestSequenceIds) || [];
      const res = await generate(S.dir, p.plan, S.blueprint, { open: true,
        onProgress: (x, step) => prog((i + x) / ready.length, step ? `${songName(p.songId)}: ${step}` : undefined) });
      p.result = res;
      p.approval = null;
      // questions about this song's previous build (approve it, masks on it, "like this?") no longer apply (live Full
      // Test, 2026-12-12: 71 old questions stayed open on the phone)
      if (before && res && res.sequenceId && before !== res.sequenceId) {
        const root = S.settings.root || deriveRoot(S.dir);
        const gone = new Set([before, ...beforeNests]);
        if (root) await require("./src/review").withdrawWhere(root, (it) => gone.has((it.context || {}).sequenceId),
          "a newer version of this song replaced this edit").catch(() => 0);
      }
      const b = await backend();
      await b.run("record_generation", { productionDir: S.dir, planId: p.plan.planId, result: { ...res, generatedId: uuid() } });
      i += 1;
    }
}


// A stopped UI Assist run with steps left, for the "Carry on" card on Home.
async function refreshUnfinished() {
  const root = S.settings.root || (S.dir && deriveRoot(S.dir));
  let u = root ? await unfinishedRun(root, S.dir).catch(() => null) : null;
  // Run 19: after "Make 1 song" built a new sequence, the card still offered to carry on run 18 in the old one.
  // A stopped run is offered only while its sequence is still this song's newest.
  const p = u && S.plans.find((x) => x.songId === u.songId);
  if (u && p && p.result && p.result.sequenceId && u.result.sequenceId && p.result.sequenceId !== u.result.sequenceId) u = null;
  S.unfinished = u;
  render();
}

async function carryOn() {
  const u = S.unfinished;
  if (!u || S.busy) return;
  let p = S.plans.find((x) => x.songId === u.songId);
  if (!p) { p = { songId: u.songId, planId: u.planId, plan: null }; S.plans.push(p); }
  if (!p.planId) p.planId = u.planId;
  p.result = prepareCarryOn(u.result);
  S.unfinished = null;
  await uiAssistTask(p, { resume: true, referenceSequenceId: u.referenceSequenceId });
}

// After a crash the supervisor reopens Premiere and loads this panel: carry on with the run it was in the middle of.
async function resumeUIAssistIfNeeded() {
  const root = S.settings.root || (S.dir && deriveRoot(S.dir));
  if (!root) return;
  const cp = await require("./src/uiassist").pendingResume(root);
  if (!cp) return;
  if (cp.productionDir && cp.productionDir !== S.dir) { try { await loadProduction(cp.productionDir); } catch (e) { return; } }
  let p = S.plans.find((x) => x.songId === cp.songId);
  if (!p) { p = { songId: cp.songId, planId: cp.planId, plan: null }; S.plans.push(p); }
  p.result = cp.result;
  toast("Premiere stopped during UI Assist: carrying on from the first step not done.");
  await uiAssistTask(p, { resume: true, referenceSequenceId: cp.referenceSequenceId });
}

// When the creator first worked on each step's clip in the recording (learning history, by the master clip's ref),
// so UI Assist can replay the steps in the creator's own order.
function stampTaughtAt(result) {
  const hist = (S.analysis && S.analysis.history) || [];
  const first = {};
  for (const e of hist) if (e.clipId && e.timestamp && (!first[e.clipId] || e.timestamp < first[e.clipId])) first[e.clipId] = e.timestamp;
  const refOf = {};
  for (const s of (S.blueprint && S.blueprint.slots) || []) if (s.slotId && s.clipRef) refOf[s.slotId] = s.clipRef;
  for (const u of (result && result.uiAssist) || []) {
    const t = first[refOf[u.slotId] || u.slotId];
    if (t) u.taughtAt = t;
  }
}

function uiAssistTask(p, { resume = false, referenceSequenceId = S.reference && S.reference.sequenceId } = {}) {
  return task("UI Assist", async (prog) => {
    // Words Premiere's API cannot read: the Bridge reads them on screen, the backend picks this song's words.
    const chooseWords = async (u, seen) => {
      try {
        return await (await backend()).run("master_word", { productionDir: S.dir, planPath: storage.join(S.dir, "Metadata", "Plans", `${p.plan ? p.plan.planId : p.planId}.json`), slotId: u.slotId, seen });
      } catch (e) { u.detail = e.message; return null; }
    };
    const root = S.settings.root || deriveRoot(S.dir);
    // The watcher: Claude looks at the Bridge's picture of each step the rules could not verify (when ai.json allows it).
    const watch = async (steps) => (await backend()).run("watch_steps", { root, steps });
    const runJob = async (name, params) => (await backend()).run(name, params);
    stampTaughtAt(p.result);
    await runUIAssist(root, p.result, p.plan, referenceSequenceId, {
      applyDeferred: (seqId, pls) => require("./src/generator").applyDeferredEffects(seqId, pls), onProgress: prog, chooseWords, watch, resume, runJob,
                                                                     resumeInfo: { productionDir: S.dir, songId: p.songId, planId: (p.plan && p.plan.planId) || p.planId } });
    refreshUnfinished();
    const stopped = p.result.uiAssist.find((u) => /^stopped/.test(u.detail || ""));
    if (stopped) return toast(`UI Assist ${stopped.detail}. Finished steps are kept; Run UI Assist carries on.`, true);
    const left = p.result.uiAssist.filter((u) => u.status !== "verified").length;
    toast(left ? `${left} clip(s) still need attention (see list).` : "All UI assist steps verified.", left > 0);
  });
}

Object.assign(actions, {
  "send-approval": (el) => sendForApproval(S.plans.filter((x) => x.songId === el.dataset.song)),
  "send-approval-all": () => sendForApproval(S.plans.filter((x) => x.result && (!x.approval || x.approval.startsWith("Not sent") || x.approval.startsWith("Needs changes")))),
  "ui-assist": (el) => uiAssistTask(S.plans.find((x) => x.songId === el.dataset.song)),
  // every made song in turn; each run keeps its finished steps, so pressing it again carries on
  "ui-assist-all": async () => {
    for (const p of S.plans.filter((x) => x.result && (x.result.uiAssist || []).some((u) => !["verified", "skipped"].includes(u.status)))) {
      S.lastTaskEnd = 0;   // not a double click: the next song follows on purpose
      await uiAssistTask(p);
      if (p.result.uiAssist.some((u) => /^stopped/.test(u.detail || ""))) break;
      S.lastTaskEnd = 0;
      await phoneCheckSong(p);
    }
  },
  "carry-on": () => carryOn(),
  "stop-ui-assist": async () => {
    const root = S.settings.root || deriveRoot(S.dir);
    if (!root || S.busy !== "UI Assist") return;
    S.stopping = true; render();
    await requestStop(root, "Stop pressed in the StyleCut panel", "the editor");
  },
  "sync-all": () => task("Sync", async (prog) => {
    const b = await backend();
    const takes = S.prod.takes.filter((t) => t.status !== "rejected");
    for (let i = 0; i < takes.length; i++) {
      await b.run("sync_take", { productionDir: S.dir, takeId: takes[i].takeId });
      prog((i + 1) / takes.length);
    }
    S.prod = await importer.loadProduction(S.dir);
  }),
  calibrate: (el) => task("Calibrate", async () => {
    const r = await (await backend()).run("calibrate_from_take", { productionDir: S.dir, takeId: el.dataset.id });
    S.prod = await importer.loadProduction(S.dir);
    toast(r.totalLatencySec == null ? r.caveats[0]
      : `Headphone delay ${Math.round(r.totalLatencySec * 1000)} ms (reported ${Math.round(r.reportedOutputLatencySec * 1000)} ms, ${r.confidence}). Applied to takes on ${r.route}.`);
  }),
  "sync-one": (el) => task("Sync", async () => {
    const b = await backend();
    const manual = document.querySelector(`[data-manual="${el.dataset.id}"]`).value.trim();
    const params = { productionDir: S.dir, takeId: el.dataset.id };
    if (manual !== "") params.manualOffsetSec = Number(manual);
    await b.run("sync_take", params);
    S.prod = await importer.loadProduction(S.dir);
  }),
  "analyze-video": () => task("Video", async (prog) => {
    const r = await (await backend()).run("analyze_video", { productionDir: S.dir }, prog);
    const issues = Object.values(r.summary).filter((x) => x.decodeErrors || x.blackSpans).length;
    toast(`Analyzed ${r.analyzed} clip(s); ${issues} with black frames or decode errors; ${r.errors.length} failed.`, r.errors.length > 0);
  }),
  "lyrics-transcript": (el) => task("Lyrics", async () => {
    const song = S.prod.songs.find((x) => x.songId === el.dataset.id);
    if (!song.audioAssetId) throw new Error("This song has no audio file.");
    const json = await lyricsMod.songTranscriptJSON(S.dir, song.audioAssetId);
    const lyricsText = document.querySelector(`[data-lyrics="${song.songId}"]`).value.trim();
    const r = await (await backend()).run("set_lyrics", { productionDir: S.dir, songId: song.songId, transcriptJson: json,
                                                         lyricsText: lyricsText || undefined });
    S.lyrics[song.songId] = await storage.readJson(r.path);
    toast(`${r.lines} lyric lines timed${r.lowConfidenceLines ? `, ${r.lowConfidenceLines} low confidence (check them)` : ""}.`);
  }),
  "lyrics-lrc": (el) => task("Lyrics", async () => {
    const lrc = await lyricsMod.pickLrc();
    if (!lrc) return;
    const r = await (await backend()).run("set_lyrics", { productionDir: S.dir, songId: el.dataset.id, lrc });
    S.lyrics[el.dataset.id] = await storage.readJson(r.path);
    toast(`${r.lines} lyric lines imported.`);
  }),
  "music-one": (el) => task("Music", async (prog) => {
    const r = await (await backend()).run("analyze_music", { productionDir: S.dir, songId: el.dataset.id, force: true }, prog);
    S.music[el.dataset.id] = r.analysis;
  }),
  "music-all": () => task("Music", async (prog) => {
    const b = await backend();
    for (let i = 0; i < S.prod.songs.length; i++) {
      const r = await b.run("analyze_music", { productionDir: S.dir, songId: S.prod.songs[i].songId });
      S.music[S.prod.songs[i].songId] = r.analysis;
      prog((i + 1) / S.prod.songs.length);
    }
  }),
  "save-root": async () => { S.settings = await storage.saveSettings({ root: $("#root").value }); S.backend = null; render(); },
  probe: () => task("Probe", async () => { S.caps = await probe(); }),
  ping: () => task("Backend", async () => { S.backend = null; toast(`Backend reachable via ${await (await backend()).connect()}`); }),
});

const overrides = {};
function setOverride(songId, slotId, ov) {
  overrides[songId] = { ...(overrides[songId] || {}), [slotId]: ov };
}

function planSongs(songIds) {
  return task("Plan", (prog) => doPlan(songIds, prog));
}
async function doPlan(songIds, prog) {
  {
    const aspectSel = $("#aspect") ? fieldValue($("#aspect")) : "";
    const aspect = aspectSel ? { width: Number(aspectSel.split(":")[0]), height: Number(aspectSel.split(":")[1]) } : null;
    const r = await (await backend()).run("plan_generation", {
      productionDir: S.dir, blueprintPath: S.reference.blueprintPath, targetSongIds: songIds, overrides,
      aspectRatio: aspect, fillUnmatchedSections: Boolean($("#fill-sections") && $("#fill-sections").checked),
      mode: S.settings.replicationMode || "adaptive",
    }, prog);
    if (r.decisionRecordPath && (await storage.exists(r.decisionRecordPath))) {
      S.decisionRecord = await storage.readJson(r.decisionRecordPath); S.decisionCounts = S.decisionRecord.counts;
    }
    for (const res of r.plans) {
      const entry = { songId: res.songId, skipped: res.skipped, plan: res.planPath ? await storage.readJson(res.planPath) : null };
      S.plans = S.plans.filter((p) => p.songId !== res.songId).concat(entry);
    }
    // Questions while editing: anything the master can't settle goes to the phone once this task is done; nothing
    // waits for the answers.
    const first = r.plans.find((x) => x.planPath);
    if (first) setTimeout(() => askAnchorsInBackground(first.songId, r.plans.filter((x) => x.planPath).map((x) => x.planPath)), 500);
  }
}

// Preview sequences for phone questions, made with the real generator (never touching the master: generate() copies
// it) and exported read-only. Skipped while another task holds Premiere: the question then uses rough cuts.
function premierePreviewMaker(root, runJob) {
  if (!S.blueprint || !S.reference || !S.reference.sequenceId) return null;
  const { generate } = require("./src/generator");
  const exporter = require("./src/exporter");
  const P = require("./src/ppro");
  return {
    masterSequenceId: S.reference.sequenceId,
    build: async (plan) => (await generate(S.dir, plan, S.blueprint, {})).sequenceId,
    exportFull: async (sequenceId, name) => {
      const path = storage.join(require("./src/review").paths(root).media, name);
      if (await storage.exists(path)) return path;
      const seq = await P.sequenceById(await P.project(), sequenceId);
      const r = await exporter.exportSequence(seq, path, "preview", { isReady: exporter.readyVia(runJob) });
      if (!r.ok) throw new Error(`preview export failed: ${r.reason}`);
      return r.path;
    },
  };
}

// Questions while editing. They run as their own task once the current one is done (the Premiere previews edit the
// project, so they never overlap another StyleCut edit); the user can keep working meanwhile.
function askAnchorsInBackground(songId, planPaths, tries = 0) {
  if (S.busy) {
    if (tries < 150) setTimeout(() => askAnchorsInBackground(songId, planPaths, tries + 1), 2000);
    return;
  }
  const root = S.settings.root || deriveRoot(S.dir);
  const aq = require("./src/anchorQuestions");
  const runJob = async (name, params) => (await backend()).run(name, params);
  const blueprintPath = S.reference.blueprintPath;
  const masterHasWords = ((S.blueprint && S.blueprint.slots) || []).some((x) => x.role === "text");
  task("Phone questions", async (prog) => {
    prog(0.1, "Making previews of each reading in Premiere");
    let n = await aq.askAnchorQuestions(root, { productionDir: S.dir, blueprintPath, songId, runJob,
                                                premiere: premierePreviewMaker(root, runJob) });
    for (const planPath of planPaths || []) {
      const plan = await storage.readJson(planPath).catch(() => null);
      // lyrics only matter when the creator put words on screen (live Full Test, 2026-12-12: 12 "Is this what you
      // sing?" questions for a master with no text)
      if (plan && plan.targetSongId && masterHasWords) {
        const span = (plan.placements || []).map((x) => x.targetEndSec || x.endSec || 0);
        const lq = await require("./src/lyricQuestions").askLyricQuestions(root, { productionDir: S.dir, songId: plan.targetSongId, runJob,
          fromSec: 0, toSec: span.length ? Math.max(...span) : null });
        n += lq.sent;
      }
      n += await aq.askWordQuestions(root, { productionDir: S.dir, blueprintPath, planPath, runJob });
      if (plan && plan.targetSongId) {
        try { n += await require("./src/placementQuestions").askPlacementQuestions(root, { productionDir: S.dir, songId: plan.targetSongId, planPath, runJob }); }
        catch (e) { console.warn("placement questions:", e.message); }
        try { n += await require("./src/reuseQuestions").askReuseQuestions(root, { productionDir: S.dir, songId: plan.targetSongId, runJob }); }
        catch (e) { console.warn("clip reuse questions:", e.message); }
      }
    }
    if (n) toast(`Sent ${n} question${n > 1 ? "s" : ""} to your phone about your edit. Answers apply on the next Make again.`);
  });
}

async function updateTechnique(id, changes) {
  await task("Technique", async () => {
    const t = await (await backend()).run("update_technique", { productionDir: S.dir, techniqueId: id, changes });
    S.techniques = S.techniques.map((x) => (x.techniqueId === id ? t : x));
  });
}

// ---------------------------------------------------------------- render + events
function renderIndicator() {
  const rec = S.session && S.session.active;
  $("#session-indicator").classList.toggle("hidden", !rec);
}
// Session state changed: update the indicator and, on the Learning view, the view itself.
// (Live finding: renderIndicator() used to call render(), which calls renderIndicator() -> stack overflow
// as soon as the Learning view was shown; every click on it was lost.)
function onSessionChange() {
  renderIndicator();
  if (S.view === "learning" && !S.busy) render();
}

// Live finding (UXP in Premiere 27.0): a <select> with no option marked `selected` reports value undefined and
// selectedIndex -1, and every render() (task() renders before running) replaced the form the action then read.
// So form values are carried across renders, and selects are read through fieldValue().
function fieldKey(el) {
  if (el.id) return `#${el.id}`;
  for (const a of el.getAttributeNames ? el.getAttributeNames() : []) if (a.startsWith("data-")) return `[${a}="${el.getAttribute(a)}"]`;
  return null;
}
function fieldValue(el) {
  if (!el) return "";
  if (el.tagName === "SELECT") {
    if (el.value !== undefined && el.value !== null && el.value !== "") return el.value;
    const opts = [...el.querySelectorAll("option")];
    const hit = opts.find((o) => o.selected) || opts[el.selectedIndex] || null;
    return hit ? (hit.value != null ? hit.value : hit.getAttribute("value") || "") : "";
  }
  return el.value == null ? "" : el.value;
}
function setFieldValue(el, v) {
  if (el.tagName === "SELECT") {
    const opts = [...el.querySelectorAll("option")];
    const i = opts.findIndex((o) => (o.value != null ? o.value : o.getAttribute("value")) === v);
    if (i >= 0) { opts.forEach((o, k) => { o.selected = k === i; }); el.selectedIndex = i; el.value = v; }
  } else el.value = v;
}
function render() {
  if (S.advanced && S.view === "guide") S.view = "production";
  $("#nav").innerHTML = S.advanced ? `<a data-action="toggle-advanced" class="back">‹ Home</a>
    <select id="tool-pick">${TOOL_GROUPS.map(([g, items]) => `<optgroup label="${esc(g)}">${items.map(([id, label]) =>
      `<option value="${id}" ${id === S.view ? "selected" : ""}>${esc(label)}</option>`).join("")}</optgroup>`).join("")}</select>` : "";
  $("#nav").classList.toggle("hidden", !S.advanced);
  $("#bottom").classList.toggle("hidden", S.advanced);
  $("#status-line").textContent = S.busy ? `${S.busy}…` : S.prod ? S.prod.production.name : "No production open";
  $("#adv-toggle").textContent = "More tools ›";
  renderTour();
  const kept = new Map();
  if (S.renderedView === S.view) {
    for (const el of document.querySelectorAll("#view select, #view input, #view textarea")) {
      const k = fieldKey(el);
      if (k && el.type !== "checkbox") kept.set(k, fieldValue(el));
    }
  }
  try { $("#view").innerHTML = views[S.view](); } catch (e) { $("#view").innerHTML = `<div class="bad">${esc(e.message)}</div>`; }
  S.renderedView = S.view;
  for (const el of document.querySelectorAll("#view select")) {
    const opts = [...el.querySelectorAll("option")];
    if (opts.length && !opts.some((o) => o.selected)) { opts[0].selected = true; el.selectedIndex = 0; }
  }
  for (const [k, v] of kept) {
    const el = document.querySelector(`#view ${k}`);
    if (el && v !== "" && fieldValue(el) !== v) setFieldValue(el, v);
  }
  renderIndicator();
}

function renderTour() {
  const el = $("#tour");
  if (S.tour === null || S.tour === undefined) { el.classList.add("hidden"); el.innerHTML = ""; return; }
  const pg = TOUR[S.tour];
  el.classList.remove("hidden");
  el.innerHTML = `<div class="tour-card">
    <div class="tour-icon">${esc(pg.icon)}</div>
    <div class="tour-title">${esc(pg.title)}</div>
    <div class="tour-body">${esc(pg.body)}</div>
    <div class="tour-dots">${TOUR.map((_, i) => `<span class="${i === S.tour ? "on" : ""}"></span>`).join("")}</div>
    <div class="actions">${S.tour > 0 ? '<button class="ghost" data-action="tour-back">Back</button>' : '<button class="ghost" data-action="tour-close">Skip</button>'}
      <span class="grow"></span><button class="primary" data-action="tour-next">${S.tour === TOUR.length - 1 ? "Got it" : "Next"}</button></div></div>`;
}

document.addEventListener("click", (ev) => {
  const adv = ev.target.closest("[data-advanced]");
  if (adv) { S.advanced = true; S.view = adv.dataset.advanced; return render(); }
  const nav = ev.target.closest("[data-view]");
  if (nav) { S.view = nav.dataset.view; return render(); }
  const btn = ev.target.closest("[data-action]");
  if (btn && actions[btn.dataset.action]) actions[btn.dataset.action](btn);
});

document.addEventListener("change", (ev) => {
  const el = ev.target;
  if (el.id === "tool-pick") { S.view = fieldValue(el); return render(); }
  if (el.id === "dec-filter") { S.decisionFilter = fieldValue(el); render(); }
  if (el.id === "rep-mode") { storage.saveSettings({ replicationMode: fieldValue(el) }).then((x) => { S.settings = x; render(); }); }
  if (el.id === "hist-filter") { S.historyFilter = fieldValue(el); render(); }
  if (el.id === "map-song") { S.mappingSong = fieldValue(el); render(); }
  if (el.dataset && el.dataset.reuseTiming) {
    const k = el.dataset.reuseTiming, timing = fieldValue(el);
    const items = (S.reference.reusedItems || []).map((it) => (`${it.trackKind}:${it.trackIndex}:${it.startTicks}` === k ? { ...it, timing } : it));
    saveReference({ reusedItems: items });
  }
  if (el.dataset && el.dataset.override) { setOverride(S.mappingSong || fieldValue($("#map-song")), el.dataset.override, { takeId: fieldValue(el) }); }
  if (el.dataset && el.dataset.section) {
    const [songId, idx] = el.dataset.section.split(":");
    const a = S.music[songId];
    const sections = a.sections.map((s, i) => (i === Number(idx) ? { ...s, label: fieldValue(el) || null, labelSource: "user" } : s));
    task("Correct", async () => {
      const r = await (await backend()).run("correct_music", { productionDir: S.dir, songId, corrections: { sections } });
      S.music[songId] = r.analysis;
    });
  }
});

(async function init() {
  require("./src/review").setProductionName(() => S.prod && S.prod.production && S.prod.production.name);
  S.settings = await storage.loadSettings();
  if (S.settings.productionDir) {
    try { await loadProduction(S.settings.productionDir); } catch (e) { toast(`Could not reopen production: ${e.message}`, true); }
  }
  if (S.settings.activeSession && S.prod) {
    // a session was recording when the panel closed: recover it as "interrupted"
    S.session = new LearningSession(S.dir, S.prod.production.productionId, { onChange: () => onSessionChange() });
    try {
      await S.session.recover(S.settings.activeSession.dir);
      toast("Recovered an interrupted Learning Session. Resume it on Home, step 2.");
    } catch (e) { S.session = null; }
  }
  await refreshProductions();
  S.advanced = false;   // always open on Home: the four steps, one button each
  if (!S.settings.tutorialSeen) S.tour = 0;
  render();
  watchManifest();
  watchPhoneAnswers();
  // the guided test's current step, same card as on the phone (tools/e2e_walkthrough.py); hidden when none is open
  require("./src/testCard").mount(document.getElementById("test-card"), () => (S.settings && S.settings.root) || deriveRoot(S.dir));
  writeDiagnostics();
  resumeUIAssistIfNeeded().catch((e) => toast(`Could not carry on after the crash: ${e.message}`, true)).then(refreshUnfinished);
})();

// Exports a preview of each generated sequence and asks the phone to watch it (src/approval.js).
function sendForApproval(plans) {
  return task("Send to phone", async (prog) => {
    const { askForApproval } = require("./src/approval");
    const root = S.settings.root || deriveRoot(S.dir);
    let i = 0;
    for (const p of plans) {
      prog(i / plans.length, `Exporting a preview of ${p.result.sequenceName}`);
      try {
        await askForApproval(root, { sequenceId: p.result.sequenceId, productionDir: S.dir, songName: songName(p.songId),
                                     referenceSequenceIds: [S.reference && S.reference.sequenceId].filter(Boolean),
                                     runJob: async (name, params) => (await backend()).run(name, params) });
        p.approval = "Waiting on your phone";
      } catch (e) { p.approval = `Not sent: ${e.message}`; }
      i += 1;
    }
  });
}

// Answers from the phone (StyleCut Remote › Questions, through the Bridge): act on them when the panel is idle.
function watchPhoneAnswers() {
  setInterval(async () => {
    const root = S.settings && (S.settings.root || (S.dir && deriveRoot(S.dir)));
    if (!root || S.busy) return;
    if (await phoneContinue(root)) return;
    if (await idleWatchAndFixes(root)) return;
    let pending;
    try { pending = await require("./src/review").answered(root); } catch (e) { return; }
    if (!pending.length) return;
    task("Phone answers", async () => {
      const lines = await handleAnswers(root, { runJob: async (name, params) => (await backend()).run(name, params) });
      if (lines.some((l) => l.startsWith("What I learned")) && S.dir) {
        const dp = meta("DecisionRecord.json");
        if (await storage.exists(dp)) S.decisionRecord = await storage.readJson(dp);
        await refreshProfile();
      }
      const modeLine = lines.find((l) => /^Mode: (Strict|Adaptive) chosen/.test(l));
      if (modeLine) {
        S.settings.replicationMode = modeLine.includes("Strict") ? "strict" : "adaptive";
        await storage.saveSettings({ replicationMode: S.settings.replicationMode });
      }
      for (const line of lines) {
        const p = S.plans.find((x) => x.result && line.startsWith(`${x.result.sequenceName}`));
        if (!p) continue;
        p.approval = line.includes("exported to") ? "Approved · exported"
          : line.includes("export failed") ? "Approved · export failed"
          : line.includes("changes requested") ? `Needs changes: ${(line.split("—")[1] || "").trim()}` : p.approval;
      }
      if (lines.length) toast(lines.join(" · "));
    });
  }, 5000);
}

// A stopped run's "Carry on" / "Let Claude fix it" answered on the phone (the supervisor writes phone-continue.json).
async function phoneContinue(root) {
  const f = storage.join(root, ".backend", "uiassist", "phone-continue.json");
  if (!(await storage.exists(f))) return false;
  let c = null;
  try { c = await storage.readJson(f); } catch (e) { /* unreadable: dropped below */ }
  try { await storage.remove(f); } catch (e) { return false; }
  if (!c || !c.at || Date.now() - Date.parse(c.at) > 6 * 3600 * 1000) return false;
  const ua = require("./src/uiassist");
  const last = await require("./src/watchTimeline").lastRun(root);
  if (!last || !last.result) { toast("The phone said carry on, but there is no stopped run to carry on.", true); return false; }
  if (last.productionDir && last.productionDir !== S.dir) { try { await loadProduction(last.productionDir); } catch (e) { return false; } }
  let p = S.plans.find((x) => x.songId === last.songId);
  if (!p) { p = { songId: last.songId, planId: last.planId, plan: null }; S.plans.push(p); }
  if (!p.planId) p.planId = last.planId;
  const claude = c.mode === "claude_fix";
  if (claude && !(await ua.agentReady(root))) toast("Claude's hands are not on (StyleCut backend): the script does the steps.", true);
  p.result = claude ? ua.prepareClaudeFix(last.result) : prepareCarryOn(last.result);
  S.unfinished = null;
  toast(claude ? "From your phone: Claude is fixing the steps left." : "From your phone: carrying on.");
  uiAssistTask(p, { resume: true, referenceSequenceId: last.referenceSequenceId }).then(() => {
    if (p.result.uiAssist.some((u) => /^stopped/.test(u.detail || ""))) return;
    S.lastTaskEnd = 0;
    return phoneCheckSong(p);
  });
  return true;
}

// A finished song goes to the phone before the next one starts (the creator, 2026-12-12: "when one edit is done, show
// the phone the edit in case fixes are needed before the next one starts"). Approve exports it; "Needs changes" with a
// note has Claude make the fix and sends a new preview (3 rounds at most). Off with settings.phoneCheckEachSong=false.
// Live 2026-12-12: a run stopped with both masks unmade was still sent as "This song is done" (the stop check read
// another copy of the steps). A song goes to the phone only when nothing is left: no step stopped, pending, failed or
// waiting on the creator, and every mask made; the last saved run is checked too.
function songUnfinished(steps, lastRun) {
  const open = (steps || []).filter((u) => ["pending", "running", "failed", "needs_user"].includes(u.status) ||
    /^stopped/.test(u.detail || "") || (u.action === "object_mask" && u.status !== "verified"));
  if (lastRun && lastRun.state === "stopped") return open.length || 1;
  return open.length;
}
async function phoneCheckSong(p) {
  if (!p || !p.result || S.settings.phoneCheckEachSong === false) return;
  const last = await require("./src/watchTimeline").lastRun(S.settings.root || deriveRoot(S.dir)).catch(() => null);
  const sameSeq = last && last.result && last.result.sequenceId === p.result.sequenceId ? last : null;
  const left = songUnfinished(p.result.uiAssist, sameSeq);
  if (left) { toast(`${songName(p.songId)} is not finished (${left} step(s) left): it goes to your phone once it is.`, true); return; }
  return task("Check on phone", async (prog) => {
    const { askForApproval, handleWatchAnswer } = require("./src/approval");
    const review = require("./src/review");
    const root = S.settings.root || deriveRoot(S.dir);
    const name = songName(p.songId);
    const refs = [S.reference && S.reference.sequenceId].filter(Boolean);
    const runJob = async (n, params) => (await backend()).run(n, params);
    for (let round = 1; round <= 3; round++) {
      prog(0.05, `Exporting a preview of ${name} for your phone`);
      const { itemId } = await askForApproval(root, { sequenceId: p.result.sequenceId, productionDir: S.dir, songName: name,
        referenceSequenceIds: refs, runJob,
        detail: (round > 1 ? "Claude made your fix. " : "This song is done. ") + "Approve to export it, or tap Needs changes " +
          "and say what to fix: Claude makes the fix and sends it again. The next song waits for you." });
      p.approval = "Waiting on your phone";
      prog(0.3, `Waiting on your phone: approve ${name} or say what to fix (the next song waits)`);
      const af = storage.join(review.paths(root).answers, `${itemId}.json`);
      const until = Date.now() + 3 * 3600 * 1000;
      while (!(await storage.exists(af))) {
        if (S.stopping || Date.now() > until) { p.approval = "Waiting on your phone"; return; }
        await new Promise((r) => setTimeout(r, 3000));
      }
      let answer;
      try { answer = await storage.readJson(af); } catch (e) { await new Promise((r) => setTimeout(r, 1000)); answer = await storage.readJson(af); }
      const item = await review.readItem(root, itemId);
      prog(0.5, answer.choice === "approve" ? `Exporting ${name}` : `Reading your answer on ${name}`);
      const line = await handleWatchAnswer(root, item, answer, { runJob });
      toast(line);
      if (answer.choice === "approve") { p.approval = line.includes("exported to") ? "Approved · exported" : "Approved · export failed"; return; }
      if (answer.choice !== "changes" || !(answer.note || "").trim()) { p.approval = `Phone: ${answer.choice}`; return; }
      prog(0.6, `Claude is making your fix on ${name}: “${answer.note}”`);
      const proj = await P.project();
      const seq = await P.sequenceById(proj, p.result.sequenceId);
      if (seq) { if (typeof proj.openSequence === "function") await proj.openSequence(seq).catch(() => null); await proj.setActiveSequence(seq); }
      const r = await require("./src/uiassist").askClaudeFix(root, { sequenceId: p.result.sequenceId, sequenceName: p.result.sequenceName,
        note: answer.note, referenceSequenceId: refs[0] || "none" });
      if (r.status !== "done") {
        p.approval = `Needs changes: ${answer.note} (Claude: ${r.detail || r.status})`;
        toast(`Claude could not make the fix on ${name}: ${r.detail || r.status}`, true);
        return;
      }
    }
    p.approval = "Needs changes: 3 rounds of fixes done, check it yourself";
  });
}

// No run on: "Watch timeline" from the phone exports the last run's timeline (no pause needed), and the editor's typed
// fixes are made in a short pass of only those steps. Returns true when it started something.
async function idleWatchAndFixes(root) {
  const wt = require("./src/watchTimeline");
  if (!(await wt.hasWork(root))) return false;
  const runJob = async (name, params) => (await backend()).run(name, params);
  const last = await wt.lastRun(root);
  const req = await wt.takeRequest(root);
  if (req) {
    task("Watch timeline", async () => {
      const result = (last && last.result) || ((S.plans.slice().reverse().find((x) => x.result) || {}).result);
      await wt.serveWatch(root, req, { proj: await require("./src/ppro").project(), result, runJob, inRun: false });
    });
    return true;
  }
  const fixes = await wt.takeFixes(root);
  if (!fixes.length) return false;
  const changed = [], said = [];
  for (const fx of fixes) {
    const r = last && last.result ? wt.applyFix(last.result, fx) : { changed: [], places: fx.actions.some((a) => a.type === "move_places"), lines: [] };
    changed.push(...r.changed);
    const pl = r.places ? await wt.applyPlaces(root, fx, runJob).catch((e) => e.message) : null;
    said.push([fx.reply, r.changed.length ? `Redoing: ${r.lines.join(", ")}.` : "", pl || ""].filter(Boolean).join(" "));
  }
  await wt.reply(root, fixes.map((f) => f.note).join(" / "), said.join(" "));
  if (!changed.length || !last) return false;
  if (last.productionDir && last.productionDir !== S.dir) { try { await loadProduction(last.productionDir); } catch (e) { return false; } }
  let p = S.plans.find((x) => x.songId === last.songId);
  if (!p) { p = { songId: last.songId, planId: last.planId, plan: null }; S.plans.push(p); }
  if (!p.planId) p.planId = last.planId;
  p.result = last.result;
  toast(`Fixing from your phone: ${changed.length} step(s).`);
  uiAssistTask(p, { resume: true, referenceSequenceId: last.referenceSequenceId });
  return true;
}

// The Bridge writes Production.json when media arrives; UXP has no native watchers, so poll its mtime.
function watchManifest() {
  let last = null;
  setInterval(async () => {
    if (!S.dir || S.busy) return;
    try {
      const st = await require("fs").lstat(storage.join(S.dir, "Production.json"));
      const m = st.mtimeMs || (st.mtime && st.mtime.getTime && st.mtime.getTime()) || 0;
      if (last !== null && m !== last) {
        S.prod = await importer.loadProduction(S.dir);
        toast("Production updated by StyleCut Bridge (new media may be ready to import).");
        render();
      }
      last = m;
    } catch (e) { /* folder temporarily unavailable */ }
  }, 5000);
}
