// Learning Session recorder.
//
// What it can observe (Premiere 2026 UXP):
//  * listener events: project DIRTY/ACTIVATED, sequence SELECTION_CHANGED,
//    track TRACK_CHANGED/INFO_CHANGED/LOCK_CHANGED (TRACK_CHANGED also fires for
//    effect add/remove/param changes on that track), EFFECT_DROP_COMPLETE, IMPORT_MEDIA_COMPLETE
//  * project-state snapshots of the reference sequence
// What it cannot observe: undo/redo, which tool was used, mask shapes/brush strokes,
// other extensions' internal activity. Those are never claimed.
//
// Files (in <production>/Metadata/LearningSessions/<sessionId>/):
//   session.json, events.jsonl, bookmarks.jsonl, snapshots/<n>-<trigger>.json
//   capture/ (StyleCut Bridge, phase 19): screen-NNN.mov (Premiere's windows) + input.jsonl (clicks, keys, the UI
//   element under the pointer) — HOW the edit was made, on the same wall clock as the snapshots (WHAT changed).
const P = require("./ppro");
const { ppro } = P;
const storage = require("./storage");
const { takeSnapshot } = require("./snapshot");
const { probe } = require("./capabilities");
const { uuid, nowIso, debounce, stableStringify, safe } = require("./util");

class LearningSession {
  constructor(productionDir, productionId, { intervalSec = 30, eventDebounceMs = 1500, onChange, root = null, capture = true } = {}) {
    this.productionDir = productionDir;
    // data root (<root>/Productions/<id>): where the Bridge's capture queue lives
    this.root = root || productionDir.replace(/[\\/]Productions[\\/][^\\/]+[\\/]?$/, "");
    this.captureEnabled = capture;
    this.productionId = productionId;
    this.intervalSec = intervalSec;
    this.onChange = onChange || (() => {});
    this.session = null;
    this.dir = null;
    this.listeners = [];
    this.timer = null;
    this.lastHash = null;
    this.snapCount = 0;
    this.busy = false;
    this.pendingTrigger = null;
    this.scheduleEventSnapshot = debounce(() => this.snapshot("event"), eventDebounceMs);
  }

  get active() { return this.session && this.session.sessionStatus === "recording"; }

  async start(sequence) {
    const proj = await P.project();
    const sessionId = uuid();
    this.dir = storage.join(this.productionDir, "Metadata", "LearningSessions", sessionId);
    this.session = {
      schemaVersion: 1, sessionId, productionId: this.productionId, projectGuid: proj.guid.toString(),
      referenceSequenceId: sequence.guid.toString(), referenceSequenceName: sequence.name,
      startedAt: nowIso(), pausedAt: null, stoppedAt: null, sessionStatus: "recording", pauseIntervals: [],
      snapshotIntervalSec: this.intervalSec, capabilities: await probe(),
    };
    this.session.premiereVersion = this.session.capabilities.premiereVersion;
    await this._saveSession();
    await storage.saveSettings({ activeSession: { dir: this.dir, sessionId } });
    await this._attach(sequence);
    await this.snapshot("session_start");
    await this._capture("start");
    this._startTimer();
    this.onChange(this);
    return this.session;
  }

  // Re-open a session left "recording" by a crash or panel reload.
  async recover(dir) {
    this.dir = dir;
    this.session = await storage.readJson(storage.join(dir, "session.json"));
    this.snapCount = (await storage.list(storage.join(dir, "snapshots"))).length;
    if (this.session.sessionStatus === "recording") {
      this.session.sessionStatus = "interrupted";
      this.session.pauseIntervals.push({ from: this.session.lastActivityAt || this.session.startedAt, to: null, reason: "panel closed" });
      await this._saveSession();
    }
    this.onChange(this);
    return this.session;
  }

  // Carry on a stopped (not discarded) recording: it continues in the same session, as after a panel reload.
  async reopen(dir) {
    this.dir = dir;
    this.session = await storage.readJson(storage.join(dir, "session.json"));
    if (this.session.discarded) throw new Error("That recording was discarded; start a new one.");
    this.snapCount = (await storage.list(storage.join(dir, "snapshots"))).length;
    if (this.session.sessionStatus === "stopped") {
      this.session.sessionStatus = "interrupted";
      this.session.pauseIntervals.push({ from: this.session.stoppedAt || nowIso(), to: null, reason: "panel closed" });
      this.session.stoppedAt = null;
      await this._saveSession();
      await storage.saveSettings({ activeSession: { dir: this.dir, sessionId: this.session.sessionId } });
    }
    await this.resume();
    return this.session;
  }

  async pause() {
    if (!this.active) return;
    this._detach();
    this._stopTimer();
    await this.snapshot("manual");
    await this._capture("pause");
    this.session.sessionStatus = "paused";
    this.session.pausedAt = nowIso();
    this.session.pauseIntervals.push({ from: this.session.pausedAt, to: null });
    await this._saveSession();
    this.onChange(this);
  }

  async resume() {
    if (!this.session || !["paused", "interrupted"].includes(this.session.sessionStatus)) return;
    const proj = await P.project();
    const seq = await P.sequenceById(proj, this.session.referenceSequenceId);
    if (!seq) throw new Error("Reference sequence no longer exists.");
    const open = this.session.pauseIntervals.find((p) => !p.to);
    if (open) open.to = nowIso();
    this.session.sessionStatus = "recording";
    this.session.pausedAt = null;
    await this._saveSession();
    await this._attach(seq);
    await this.snapshot("manual");
    // an interrupted session (panel reload) has no running capture: start a new segment set for the same folder
    await this._capture(open && open.reason === "panel closed" ? "start" : "resume");
    this._startTimer();
    this.onChange(this);
  }

  async stop() {
    if (!this.session) return null;
    if (this.active) await this.snapshot("session_stop");
    this._detach();
    this._stopTimer();
    await this._capture("stop");
    this.session.sessionStatus = "stopped";
    this.session.stoppedAt = nowIso();
    await this._saveSession();
    await storage.saveSettings({ activeSession: null });
    this.onChange(this);
    return this.session;
  }

  // Stop and set the recording aside: nothing is learned from it (its files stay, marked discarded).
  async discard() {
    if (!this.session) return;
    if (this.session.sessionStatus !== "stopped") {
      this._detach();
      this._stopTimer();
      await this._capture("stop");
      this.session.stoppedAt = nowIso();
    }
    this.session.sessionStatus = "stopped";
    this.session.discarded = true;
    await this._saveSession();
    await storage.saveSettings({ activeSession: null });
    this.onChange(this);
  }

  async bookmark(note, category = "creative_decision") {
    if (!this.session) throw new Error("No Learning Session.");
    const proj = await P.project();
    const seq = await P.sequenceById(proj, this.session.referenceSequenceId);
    const snap = await this.snapshot("bookmark", { force: true });
    const position = seq ? await safe(() => seq.getPlayerPosition(), null) : null;
    const selected = [];
    if (seq) {
      const sel = await safe(() => seq.getSelection(), null);
      const items = sel ? await safe(() => sel.getTrackItems(), []) : [];
      for (const it of items || []) {
        selected.push({
          trackIndex: await safe(() => it.getTrackIndex(), null),
          startTicks: String((await safe(() => it.getStartTime(), { ticks: "0" })).ticks),
          name: await safe(() => it.getName(), ""),
        });
      }
    }
    const b = {
      bookmarkId: uuid(), sessionId: this.session.sessionId, timestamp: nowIso(),
      sequenceId: this.session.referenceSequenceId, clipId: null, clipLocators: selected,
      playerPositionTicks: position ? String(position.ticks) : null,
      snapshotId: snap ? snap.snapshotId : null, category, note: note || "",
    };
    await storage.appendJsonLine(storage.join(this.dir, "bookmarks.jsonl"), b);
    this.onChange(this);
    return b;
  }

  // Take a snapshot of the reference sequence; skip writing when nothing changed.
  async snapshot(trigger, { force = false } = {}) {
    if (!this.session) return null;
    if (this.busy) { this.pendingTrigger = trigger; return null; }
    this.busy = true;
    try {
      const proj = await P.project();
      const seq = await P.sequenceById(proj, this.session.referenceSequenceId);
      if (!seq) {
        await this._event("session.reference_missing", {}, "presence_only");
        return null;
      }
      // includeNests: creators nest the whole edit (to zoom it all at the end) and keep editing inside the nest
      const snap = await takeSnapshot([seq], { sessionId: this.session.sessionId, trigger, projectGuid: this.session.projectGuid,
                                               opts: { includeNests: true } });
      const hash = stableStringify(snap.sequences);
      const always = ["session_start", "session_stop", "bookmark"].includes(trigger);
      if (!force && !always && hash === this.lastHash) return null;
      this.lastHash = hash;
      this.snapCount += 1;
      const name = `${String(this.snapCount).padStart(5, "0")}-${trigger}.json`;
      await storage.writeJson(storage.join(this.dir, "snapshots", name), snap);
      this.session.lastActivityAt = snap.timestamp;
      this.session.snapshotCount = this.snapCount;
      await this._saveSession();
      if (snap.completeness.errors.length) this.session.lastSnapshotErrors = snap.completeness.errors.slice(0, 20);
      // track count may have changed: re-attach track listeners
      if (this.active) await this._attach(seq);
      this.onChange(this);
      return snap;
    } finally {
      this.busy = false;
      if (this.pendingTrigger) {
        const t = this.pendingTrigger;
        this.pendingTrigger = null;
        setTimeout(() => this.snapshot(t), 0);
      }
    }
  }

  async _event(type, detail, completeness = "partial", eventType = null) {
    if (!this.session) return;
    await storage.appendJsonLine(storage.join(this.dir, "events.jsonl"), {
      eventId: uuid(), sessionId: this.session.sessionId, timestamp: nowIso(), eventType: eventType || `premiere.${type}`,
      sequenceId: this.session.referenceSequenceId, clipId: null, trackId: detail.trackId || null,
      beforeState: null, afterState: detail.payload || null, observationSource: "premiere_event",
      confidence: "high", completeness, detail: detail.text || "",
    });
  }

  // The clips selected right now, as locators (the recipes built from the recording need the clip that UI-only work
  // such as a menu command was done to; it changes nothing the snapshots would show).
  async _selectionEvent(label, extra, e) {
    const selection = await this._readSelection();
    this.lastSelection = JSON.stringify(selection);
    await this._event(label, { ...extra, payload: { ...(summarize(e) || {}), selection } }, "partial");
  }

  async _readSelection() {
    const proj = await P.project();
    const seq = await P.sequenceById(proj, this.session.referenceSequenceId);
    const selection = [];
    const sel = seq ? await safe(() => seq.getSelection(), null) : null;
    const items = sel ? await safe(() => sel.getTrackItems(), []) : [];
    for (const it of items || []) {
      const trackIndex = await safe(() => it.getTrackIndex(), null);
      const start = await safe(() => it.getStartTime(), null);
      if (trackIndex == null || !start) continue;
      // video or audio: is there a clip starting here on that video track?
      const vt = await safe(() => seq.getVideoTrack(trackIndex), null);
      let inVideo = false;
      for (const v of vt ? P.clipItems(vt) : []) {
        if (String((await safe(() => v.getStartTime(), { ticks: "" })).ticks) === String(start.ticks)) { inVideo = true; break; }
      }
      selection.push({ trackKind: inVideo ? "video" : "audio", trackIndex, startTicks: String(start.ticks) });
    }
    return selection;
  }

  _on(target, name, label, extra = {}) {
    const h = (e) => {
      if (!this.active) return;
      if (/SELECTION_CHANGED/.test(label)) {
        this._selectionEvent(label, extra, e)
          .catch((err) => { this.writeErrors = (this.writeErrors || 0) + 1; console.error("StyleCut: event not recorded", err); });
        return;
      }
      this._event(label, { ...extra, payload: summarize(e) }, "presence_only")
        .catch((err) => { this.writeErrors = (this.writeErrors || 0) + 1; console.error("StyleCut: event not recorded", err); });
      this.scheduleEventSnapshot();
    };
    try {
      if (target === "global") ppro.EventManager.addGlobalEventListener(name, h);
      else ppro.EventManager.addEventListener(target, name, h);
      this.listeners.push({ target, name, h });
    } catch (e) {
      this.session.listenerErrors = (this.session.listenerErrors || []).concat(`${label}: ${e.message}`);
    }
  }

  async _attach(seq) {
    this._detach();
    const C = ppro.Constants;
    const proj = await P.project();
    this._on(proj, C.ProjectEvent.DIRTY, "ProjectEvent.DIRTY");
    this._on(seq, C.SequenceEvent.SELECTION_CHANGED, "SequenceEvent.SELECTION_CHANGED");
    const vts = await P.videoTracks(seq);
    vts.forEach((t, i) => {
      for (const ev of ["TRACK_CHANGED", "INFO_CHANGED", "LOCK_CHANGED"]) {
        if (C.VideoTrackEvent[ev] !== undefined) this._on(t, C.VideoTrackEvent[ev], `VideoTrackEvent.${ev}`, { trackId: `video:${i}` });
      }
    });
    const ats = await P.audioTracks(seq);
    ats.forEach((t, i) => {
      for (const ev of ["TRACK_CHANGED", "INFO_CHANGED", "LOCK_CHANGED"]) {
        if (C.AudioTrackEvent[ev] !== undefined) this._on(t, C.AudioTrackEvent[ev], `AudioTrackEvent.${ev}`, { trackId: `audio:${i}` });
      }
    });
    for (const ev of ["EFFECT_DROP_COMPLETE", "IMPORT_MEDIA_COMPLETE"]) {
      if (C.OperationCompleteEvent[ev] !== undefined) this._on("global", C.OperationCompleteEvent[ev], `OperationCompleteEvent.${ev}`);
    }
  }

  _detach() {
    for (const { target, name, h } of this.listeners) {
      try {
        if (target === "global") ppro.EventManager.removeGlobalEventListener(name, h);
        else ppro.EventManager.removeEventListener(target, name, h);
      } catch (e) { /* listener target may be gone */ }
    }
    this.listeners = [];
  }

  _startTimer() {
    this._stopTimer();
    this.timer = setInterval(() => this.snapshot("interval"), this.intervalSec * 1000);
    // Premiere 27.0 sends no SELECTION_CHANGED event (live 2026-12-02), so the selection is checked every second;
    // a change is logged as a "panel.selection_changed" event. Recipes need it: a menu command such as a clip label
    // changes nothing the snapshots show, and the selected clip is what it was done to.
    this.lastSelection = null;
    this.selTimer = setInterval(() => {
      if (this.selBusy || !this.active) return;
      this.selBusy = true;
      this._pollSelection().catch(() => {}).finally(() => { this.selBusy = false; });
    }, 1000);
  }

  _stopTimer() {
    if (this.timer) clearInterval(this.timer);
    if (this.selTimer) clearInterval(this.selTimer);
    this.timer = null;
    this.selTimer = null;
  }

  async _pollSelection() {
    const selection = await this._readSelection();
    const key = JSON.stringify(selection);
    if (key === this.lastSelection) return;
    const first = this.lastSelection === null;
    this.lastSelection = key;
    if (first && !selection.length) return;
    await this._event("SelectionPoll.selection_changed", { payload: { selection } }, "partial", "panel.selection_changed");
  }

  // Ask StyleCut Bridge to start/pause/resume/stop its screen + input capture for this session. Never blocks the
  // session: without the Bridge the session still records snapshots and events.
  async _capture(command) {
    if (!this.captureEnabled || !this.session) return;
    const sequenceNames = command === "pause" || command === "stop" ? undefined : await this._sequenceNames();
    await safe(() => storage.writeJson(storage.join(this.root, ".backend", "capture", "inbox", `${Date.now()}-${command}.json`),
      { command, sessionId: this.session.sessionId, dir: this.dir, sequenceNames }), null);
  }

  // The Bridge names the Timeline panel by the sequence names its tabs show.
  async _sequenceNames() {
    return safe(async () => (await (await P.project()).getSequences()).map((s) => s.name).filter(Boolean).slice(0, 200), []);
  }

  async _saveSession() {
    await storage.writeJson(storage.join(this.dir, "session.json"), this.session);
  }
}

// Keep only plain, serialisable fields from an event object.
function summarize(e) {
  if (!e || typeof e !== "object") return null;
  const out = {};
  for (const k of ["name", "id", "state", "type", "path"]) {
    try { if (e[k] !== undefined && typeof e[k] !== "object") out[k] = e[k]; } catch (err) { /* getter threw */ }
  }
  return out;
}

module.exports = { LearningSession };
