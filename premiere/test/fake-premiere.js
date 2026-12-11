// In-memory fake of the Premiere UXP API surface StyleCut uses (shapes follow
// @adobe/premierepro 27.0.0 declarations). Only for automated tests of panel logic;
// it is NOT evidence of real Premiere behaviour. See docs/VALIDATION.md for the live checklist.
const TPS = 254016000000;
let guidCounter = 1;
const newGuid = () => `00000000-0000-4000-8000-${String(guidCounter++).padStart(12, "0")}`;

class TickTime {
  constructor(ticks = 0) { this._t = Math.round(Number(ticks)); }
  static createWithSeconds(s) { return new TickTime(s * TPS); }
  static createWithTicks(t) { return new TickTime(Number(t)); }
  get ticks() { return String(this._t); }
  get ticksNumber() { return this._t; }
  get seconds() { return this._t / TPS; }
  add(o) { return new TickTime(this._t + o._t); }
  subtract(o) { return new TickTime(this._t - o._t); }
  multiply(f) { return new TickTime(this._t * f); }
  divide(d) { return new TickTime(this._t / d); }
  equals(o) { return this._t === o._t; }
}
TickTime.TIME_ZERO = new TickTime(0);

class Guid { constructor(s) { this.s = s; } toString() { return this.s; } static fromString(s) { return new Guid(s); } }
class PointF { constructor(x = 0, y = 0) { this.x = x; this.y = y; } }
class Color { constructor(r = 0, g = 0, b = 0, a = 1) { this.red = r; this.green = g; this.blue = b; this.alpha = a; } }
class RectF { constructor() { this.width = 0; this.height = 0; } }
// Strict stale mode (opt-in, premierepro.__strictStale = true): the worst case seen live in 27.0. Every wrapper handed
// out before a transaction throws "The script object is no longer valid." when one of its methods is called after it.
// Code that passes in this mode never carries a wrapper across a transaction. Counts in premierepro.__staleHits.
let GEN = 0;
const RAW = Symbol("raw");
const unwrap = (v) => (v && v[RAW]) || v;
function wrap(v) {
  if (!premierepro.__strictStale) return v;
  if (v && typeof v.then === "function") return v.then(wrap);
  if (Array.isArray(v)) return v.map(wrap);
  if (!v || typeof v !== "object" || v[RAW] || !WRAPPED.some((C) => v instanceof C)) return v;
  const born = GEN;
  return new Proxy(v, {
    get(t, k) {
      if (k === RAW) return t;
      const val = t[k];
      if (typeof val !== "function") return val;
      return (...args) => {
        if (born !== GEN) { premierepro.__staleHits += 1; premierepro.__staleWhere = `${t.constructor.name}.${String(k)} ${new Error().stack.split("\n").slice(2, 6).join(" <- ")}`; throw new Error("The script object is no longer valid."); }
        return wrap(val.apply(t, args.map(unwrap)));
      };
    },
  });
}
// Like Premiere 27.0: creating an action outside Project.lockedAccess throws "Requires locked access".
let LOCKED = 0;
const action = (apply) => {
  if (!LOCKED) throw new Error("Requires locked access");
  return { __apply: apply };
};
class MogrtText {
  constructor(text = "", uniform = true) { this._t = text; this._u = uniform; }
  getText() { return this._t; }
  setText(t) { this._t = t; this._u = true; return true; }
  isUniformStyling() { return this._u; }
  clone() { return new MogrtText(this._t, this._u); }
}
const copyValue = (v) => (v && typeof v.clone === "function" ? v.clone() : v);

const exports_ = [];
const Constants = {
  TrackItemType: { EMPTY: 0, CLIP: 1, TRANSITION: 2, PREVIEW: 3, FEEDBACK: 4 },
  ProjectItemType: { BIN: "BIN", CLIP: "CLIP", COMPOUND: "COMPOUND", FILE: "FILE", ROOT: "ROOT", STYLE: "STYLE" },
  MediaType: { ANY: "ANY", DATA: "DATA", VIDEO: "VIDEO", AUDIO: "AUDIO" },
  PropertyType: { PERSISTENT: 0, NON_PERSISTENT: 1 },
  ProjectEvent: { OPENED: "p.opened", CLOSED: "p.closed", DIRTY: "p.dirty", ACTIVATED: "p.activated", PROJECT_ITEM_SELECTION_CHANGED: "p.sel" },
  SequenceEvent: { ACTIVATED: "s.act", CLOSED: "s.closed", SELECTION_CHANGED: "s.sel" },
  VideoTrackEvent: { TRACK_CHANGED: "vt.changed", INFO_CHANGED: "vt.info", LOCK_CHANGED: "vt.lock" },
  AudioTrackEvent: { TRACK_CHANGED: "at.changed", INFO_CHANGED: "at.info", LOCK_CHANGED: "at.lock" },
  OperationCompleteEvent: { EFFECT_DROP_COMPLETE: "op.drop", IMPORT_MEDIA_COMPLETE: "op.import" },
  SnapEvent: {},
  ExportType: { QUEUE_TO_AME: 0, QUEUE_TO_APP: 1, IMMEDIATELY: 2 },
};

// ---- components
class Keyframe {
  constructor(value, position = new TickTime(0)) { this._v = value; this.position = position; this._interp = 0; }
  get value() { return { value: this._v instanceof PointF ? [this._v.x, this._v.y] : this._v }; }
  set value(v) { this._v = v; }
  async getTemporalInterpolationMode() { return this._interp; }
}
class Param {
  constructor(name, value) { this.displayName = name; this.static = value; this.timeVarying = false; this.kfs = []; }
  isTimeVarying() { return this.timeVarying; }
  async getStartValue() { return this.static instanceof MogrtText ? this.static.clone() : new Keyframe(this.static); }
  getKeyframeListAsTickTimes() { return this.kfs.map((k) => k.position); }
  getKeyframePtr(t) { return this.kfs.find((k) => k.position.equals(t)); }
  createKeyframe(v) { return new Keyframe(v instanceof PointF ? [v.x, v.y] : v instanceof Color ? { r: v.red, g: v.green, b: v.blue, a: v.alpha } : v); }
  createSetValueAction(kf) { return action(() => { this.static = copyValue(kf._v); }); }
  createSetTimeVaryingAction(on) { return action(() => { this.timeVarying = on; if (!on) this.kfs = []; }); }
  createAddKeyframeAction(kf) { return action(() => { this.kfs = this.kfs.filter((k) => !k.position.equals(kf.position)).concat(kf).sort((a, b) => a.position.ticksNumber - b.position.ticksNumber); }); }
  createSetInterpolationAtKeyframeAction(t, mode) { return action(() => { const k = this.getKeyframePtr(t); if (k) k._interp = mode; }); }
}
class Component {
  constructor(matchName, displayName, params) { this.matchName = matchName; this.displayName = displayName; this.params = params; }
  async getMatchName() { return this.matchName; }
  async getDisplayName() { return this.displayName; }
  getParamCount() { return this.params.length; }
  getParam(i) { return this.params[i]; }
}
const EFFECTS = {
  "AE.ADBE Motion": () => new Component("AE.ADBE Motion", "Motion", [new Param("Position", new PointF(0.5, 0.5)), new Param("Scale", 100)]),
  "AE.ADBE Opacity": () => new Component("AE.ADBE Opacity", "Opacity", [new Param("Opacity", 100)]),
  "PR.ADBE Glow": () => new Component("PR.ADBE Glow", "Glow", [new Param("Radius", 10), new Param("Intensity", 1)]),
  "PR.ADBE Gaussian Blur": () => new Component("PR.ADBE Gaussian Blur", "Gaussian Blur", [new Param("Blurriness", 0)]),
};
class Chain {
  constructor(comps) { this.comps = comps; }
  getComponentCount() { return this.comps.length; }
  getComponentAtIndex(i) { return this.comps[i]; }
  createAppendComponentAction(c) { return action(() => this.comps.push(c)); }
  createInsertComponentAction(c, i) { return action(() => this.comps.splice(i, 0, c)); }
  createRemoveComponentAction(c) { return action(() => { this.comps = this.comps.filter((x) => x !== c); }); }
}

// ---- project items
class ProjectItem {
  constructor(name, type, mediaPath = null, durationSec = 60) {
    this.id = newGuid(); this.name = name; this.type = type; this.mediaPath = mediaPath; this.duration = durationSec;
    this.items = []; this.parent = null; this.inP = null; this.outP = null; this.offline = false;
  }
  getId() { return this.id; }
  async getItems() { premierepro.__getItemsCalls += 1; return this.items; }
  createBinAction(name) { return action(() => { const b = new ProjectItem(name, Constants.ProjectItemType.BIN); b.parent = this; this.items.push(b); }); }
  async getMediaFilePath() { return this.mediaPath; }
  async getMedia() { return { start: TickTime.createWithSeconds(0), duration: TickTime.createWithSeconds(this.duration) }; }
  // Like 27.0: a sequence's project item reports it (nested sequences)
  async isSequence() { return Boolean(this.sequence); }
  async getSequence() { return this.sequence || null; }
  createSetInOutPointsAction(i, o) { return action(() => { this.inP = i.seconds; this.outP = o.seconds; }); }
  createClearInOutPointsAction() { return action(() => { this.inP = null; this.outP = null; }); }
  createSetNameAction(n) { return action(() => { this.name = n; if (this.sequence) this.sequence.name = n; }); }
  // Like 27.0 with soft boundaries: a new item next to the master with the range as its in/out; track items placed
  // from it report in points in master time.
  createSubClipAction(name, start, end, hard, opts = {}) {
    return action(() => {
      // Like 27.0: asking for audio from media without audio (a graphic or silent clip) creates nothing.
      if (opts.takeAudio !== false && opts.takeVideo !== false && this.noAudio) return;
      const sub = new ProjectItem(name, Constants.ProjectItemType.CLIP, this.mediaPath, this.duration);
      sub.inP = start.seconds; sub.outP = end.seconds; sub.master = this;
      sub.takeVideo = opts.takeVideo !== false; sub.takeAudio = opts.takeAudio !== false;
      sub.parent = this.parent; (this.parent || premierepro.__project.root).items.push(sub);
    });
  }
  createMoveItemAction(item, newParent) {
    return action(() => {
      const it = unwrap(item), to = unwrap(newParent);
      if (it.parent) it.parent.items = it.parent.items.filter((x) => x !== it);
      it.parent = to; to.items.push(it);
    });
  }
  async isOffline() { return this.offline; }
  async canChangeMediaPath() { return true; }
  async changeMediaFilePath(p) { this.mediaPath = p; this.offline = false; return true; }
}
const castItem = (it) => it;

// ---- timeline
class TrackItem {
  constructor(track, projectItem, startSec, endSec, inSec, kind) {
    this.track = track; this.projectItem = projectItem; this.start = startSec; this.end = endSec; this.inP = inSec;
    this.speed = 1; this.disabled = false; this.kind = kind; this.name = projectItem ? projectItem.name : "item";
    this.chain = new Chain(kind === "video" ? [EFFECTS["AE.ADBE Motion"](), EFFECTS["AE.ADBE Opacity"]()] : []);
    this.matchName = null; this.transitions = [];
  }
  async getStartTime() { return TickTime.createWithSeconds(this.start); }
  async getEndTime() { return TickTime.createWithSeconds(this.end); }
  async getInPoint() { return TickTime.createWithSeconds(this.inP); }
  async getOutPoint() { return TickTime.createWithSeconds(this.inP + (this.end - this.start) * this.speed); }
  async getDuration() { return TickTime.createWithSeconds(this.end - this.start); }
  async getName() { return this.name; }
  async getMatchName() { return this.matchName; }
  async getProjectItem() { return this.projectItem; }
  async getSpeed() { return this.speed; }
  async isSpeedReversed() { return 0; }
  async isDisabled() { return this.disabled; }
  async isAdjustmentLayer() { return false; }
  async getTrackIndex() { return this.track.index; }
  async getComponentChain() { return this.chain; }
  // Like 27.0: an end at or before the item's current start is refused when the action is made.
  createSetEndAction(t) { if (t.seconds <= this.start) throw new Error("Invalid parameter."); return action(() => { this.end = t.seconds; }); }
  createSetStartAction(t) { return action(() => { this.start = t.seconds; }); }
  createSetInPointAction(t) { return action(() => { this.inP = t.seconds; }); }
  // Relative, like Premiere 27.0: moves the item BY t.
  createMoveAction(t) { return action(() => { this.start += t.seconds; this.end += t.seconds; }); }
  createSetDisabledAction(d) { return action(() => { this.disabled = d; }); }
  createAddVideoTransitionAction(tr, opts) {
    return action(() => {
      const d = opts ? opts.duration.seconds : 1;
      const atStart = opts ? opts.applyToStart : true;
      const t = new TrackItem(this.track, null, atStart ? this.start : this.end - d, atStart ? this.start + d : this.end, 0, "transition");
      t.matchName = tr.matchName; t.name = tr.matchName;
      this.track.transitions.push(t);
    });
  }
}
class Track {
  constructor(seq, kind, index) { this.seq = seq; this.kind = kind; this.index = index; this.name = `${kind[0].toUpperCase()}${index + 1}`; this.items = []; this.transitions = []; this.muted = false; this.id = index; }
  async getIndex() { return this.index; }
  async isMuted() { return this.muted; }
  async setMute(m) { this.muted = m; return true; }
  getTrackItems(type) {
    if (type === Constants.TrackItemType.TRANSITION) return this.transitions.slice();
    return this.items.slice().sort((a, b) => a.start - b.start);
  }
  // overwrite semantics: remove/trim anything overlapping [s, e)
  overwrite(item) {
    const out = [];
    for (const it of this.items) {
      if (it.end <= item.start || it.start >= item.end) { out.push(it); continue; }
      if (it.start < item.start) { it.end = item.start; out.push(it); }
      else if (it.end > item.end) { it.inP += item.end - it.start; it.start = item.end; out.push(it); }
    }
    out.push(item);
    this.items = out;
  }
}
class Sequence {
  constructor(project, name, w = 1080, h = 1920, nv = 2, na = 2) {
    this.project = project; this.guid = new Guid(newGuid()); this.name = name; this.w = w; this.h = h;
    this.video = Array.from({ length: nv }, (_, i) => new Track(this, "video", i));
    this.audio = Array.from({ length: na }, (_, i) => new Track(this, "audio", i));
    this.props = {}; this.hasMask = false; this.markers = [];
    this.projectItem = new ProjectItem(name, Constants.ProjectItemType.CLIP); this.projectItem.sequence = this;
  }
  async getVideoTrackCount() { return this.video.length; }
  async getAudioTrackCount() { return this.audio.length; }
  async getVideoTrack(i) { return this.video[i]; }
  async getAudioTrack(i) { return this.audio[i]; }
  async getFrameSize() { const r = new RectF(); r.width = this.w; r.height = this.h; return r; }
  async getTimebase() { return String(TPS / 30); }
  async getEndTime() { return TickTime.createWithSeconds(Math.max(0, ...[...this.video, ...this.audio].flatMap((t) => t.items.map((i) => i.end)))); }
  async getPlayerPosition() { return this.playhead || TickTime.createWithSeconds(3); }
  async setPlayerPosition(t) { this.playhead = t; return true; }
  setSelection(sel) { this.selection = sel; return true; }
  async getProjectItem() { return this.projectItem; }
  async getSelection() { const s = new TrackItemSelection(); s.items = [this.video[0].items[0]].filter(Boolean); return s; }
  async getSettings() { return { rect: null, async setVideoFrameRect(r) { this.rect = r; return true; } }; }
  createSetSettingsAction(settings) { return action(() => { if (settings.rect) { this.w = settings.rect.width; this.h = settings.rect.height; } }); }
  createCloneAction() {
    return action(() => {
      const c = new Sequence(this.project, `${this.name} Copy`, this.w, this.h, this.video.length, this.audio.length);
      c.hasMask = this.hasMask;
      for (const [src, dst] of [[this.video, c.video], [this.audio, c.audio]]) {
        src.forEach((t, i) => {
          dst[i].name = t.name;
          for (const it of t.items) {
            const n = new TrackItem(dst[i], it.projectItem, it.start, it.end, it.inP, it.kind);
            n.chain = cloneChain(it.chain);
            n.name = it.name;
            dst[i].items.push(n);
          }
        });
      }
      this.project.sequences.push(c);
    });
  }
}
class TrackItemSelection {
  constructor() { this.items = []; }
  // Like Premiere 27.0: the selection is only valid inside the callback.
  static createEmptySelection(cb) { const s = new TrackItemSelection(); cb(s); s.dead = true; return true; }
  addItem(it) { if (this.dead) throw new Error("The script object is no longer valid."); this.items.push(unwrap(it)); return true; }
  removeItem(it) { this.items = this.items.filter((x) => x !== it); return true; }
  async getTrackItems() { return this.items; }
}
function cloneChain(chain) {
  return new Chain(chain.comps.map((cp) => new Component(cp.matchName, cp.displayName, cp.params.map((p) =>
    Object.assign(new Param(p.displayName, copyValue(p.static)), { timeVarying: p.timeVarying, kfs: p.kfs.slice() })))));
}
class SequenceEditor {
  constructor(seq) { this.seq = seq; }
  static getEditor(seq) { return wrap(new SequenceEditor(unwrap(seq))); }
  createCloneTrackItemAction(item, timeOffset, vOff, aOff, alignToVideo, isInsert) {
    return action(() => {
      const track = item.track;
      const n = new TrackItem(track, item.projectItem, item.start + timeOffset.seconds, item.end + timeOffset.seconds, item.inP, item.kind);
      n.chain = cloneChain(item.chain);
      n.name = item.name;
      track.overwrite(n);
    });
  }
  createOverwriteItemAction(pi, time, vIdx, aIdx) {
    return action(() => {
      const s = time.seconds;
      const inP = pi.inP != null ? pi.inP : 0;
      // a nested sequence lasts as long as its contents
      const full = pi.sequence ? Math.max(0, ...[...pi.sequence.video, ...pi.sequence.audio].flatMap((t) => t.items.map((i) => i.end))) : pi.duration;
      const dur = (pi.outP != null ? pi.outP : full) - inP;
      const hasVideo = !/\.(wav|mp3|aif|m4a)$/i.test(pi.mediaPath || "") && pi.takeVideo !== false;
      if (hasVideo) {
        while (this.seq.video.length <= vIdx) this.seq.video.push(new Track(this.seq, "video", this.seq.video.length));
        this.seq.video[vIdx].overwrite(new TrackItem(this.seq.video[vIdx], pi, s, s + dur, inP, "video"));
      }
      if (pi.takeAudio === false) { this.seq.project.dirty = true; return; }
      while (this.seq.audio.length <= aIdx) this.seq.audio.push(new Track(this.seq, "audio", this.seq.audio.length));
      this.seq.audio[aIdx].overwrite(new TrackItem(this.seq.audio[aIdx], pi, s, s + dur, inP, "audio"));
      this.seq.project.dirty = true;
    });
  }
  createRemoveItemsAction(sel) {
    if (sel.dead) throw new Error("The script object is no longer valid.");
    return action(() => { for (const it of sel.items) it.track.items = it.track.items.filter((x) => x !== it); });
  }
}

class Project {
  constructor() {
    this.guid = new Guid(newGuid()); this.name = "Test.prproj"; this.sequences = []; this.active = null;
    this.root = new ProjectItem("root", Constants.ProjectItemType.ROOT); this.inLock = false; this.transactions = [];
  }
  async getActiveSequence() { return this.active; }
  async setActiveSequence(s) { this.active = s; return true; }
  async save() { this.saves = (this.saves || 0) + 1; return true; }
  async getSequences() { return this.sequences.slice(); }
  async getSequence(g) { return this.sequences.find((s) => s.guid.toString() === g.toString()) || null; }
  async getRootItem() { return this.root; }
  async importFiles(paths, suppress, bin) {
    for (const p of paths) {
      const it = new ProjectItem(p.split("/").pop(), Constants.ProjectItemType.CLIP, p, 120);
      it.parent = bin; bin.items.push(it);
    }
    return true;
  }
  lockedAccess(cb) { this.inLock = true; LOCKED++; try { cb(); } finally { this.inLock = false; LOCKED--; } }
  executeTransaction(cb, label) {
    if (!this.inLock) throw new Error("executeTransaction outside lockedAccess");
    const actions = [];
    cb({ addAction: (a) => { actions.push(a); return true; }, get empty() { return actions.length === 0; } });
    for (const a of actions) a.__apply();
    this.transactions.push(label);
    GEN += 1;
    return true;
  }
}

const listeners = [];
const premierepro = {
  Project: { getActiveProject: async () => wrap(premierepro.__project) },
  TickTime, Guid, PointF, Color, RectF, Constants, SequenceEditor, TrackItemSelection,
  FolderItem: { cast: castItem }, ProjectItem: { cast: castItem }, ClipProjectItem: { cast: castItem },
  __strictStale: false, __staleHits: 0, __getItemsCalls: 0,
  VideoFilterFactory: {
    createComponent: async (m) => { if (!EFFECTS[m]) throw new Error(`unknown effect ${m}`); return EFFECTS[m](); },
    getMatchNames: async () => Object.keys(EFFECTS),
  },
  AudioFilterFactory: { createComponentByDisplayName: async (n) => new Component(`audio.${n}`, n, []) },
  TransitionFactory: { createVideoTransition: (m) => ({ matchName: m }), getVideoTransitionMatchNames: async () => ["AE.ADBE Cross Dissolve New"] },
  AddTransitionOptions: class { constructor() { this.applyToStart = true; this.duration = TickTime.createWithSeconds(1); }
    setApplyToStart(v) { this.applyToStart = v; return this; } setDuration(t) { this.duration = t; return this; } },
  Markers: { getMarkers: async (seq) => ({ getMarkers: () => seq.markers }) },
  Properties: {
    getProperties: async (owner) => ({
      hasValue: (k) => k in owner.props, getValue: (k) => owner.props[k],
      createSetValueAction: (k, v) => action(() => { owner.props[k] = v; }),
    }),
  },
  // Export: writes a small fake movie after a moment (in two parts, like a growing render).
  EncoderManager: {
    getManager: async () => ({
      exportSequence: async (seq, type, out, preset, full) => {
        exports_.push({ sequenceId: seq.guid.toString(), type, out, preset, full });
        const nodeFs = require("fs");
        // a real movie when a test sets __exportVideo (so the backend can read it), otherwise placeholder bytes
        const real = module.exports.__exportVideo;
        if (real) setTimeout(() => nodeFs.copyFileSync(real, out), 10);
        else {
          setTimeout(() => nodeFs.writeFileSync(out, Buffer.alloc(1000)), 10);
          setTimeout(() => nodeFs.appendFileSync(out, Buffer.alloc(500)), 40);
        }
        return true;
      },
    }),
  },
  __exports: exports_,
  ObjectMaskUtils: { hasObjectMask: (s) => Boolean(s.hasMask) },
  MogrtText,
  Transcript: {
    hasTranscript: (pi) => Boolean(pi.__transcript),
    transcribeClipProjectItem: async (pi) => { pi.__transcript = pi.__transcript || pi.__speech || "{}"; return true; },
    exportToJSON: async (pi) => pi.__transcript || "",
  },
  EventManager: {
    addEventListener: (target, name, h) => listeners.push({ target, name, h }),
    removeEventListener: (target, name, h) => { const i = listeners.findIndex((l) => l.target === target && l.name === name && l.h === h); if (i >= 0) listeners.splice(i, 1); },
    addGlobalEventListener: (name, h) => listeners.push({ target: "global", name, h }),
    removeGlobalEventListener: (name, h) => { const i = listeners.findIndex((l) => l.target === "global" && l.name === name && l.h === h); if (i >= 0) listeners.splice(i, 1); },
  },
  __listeners: listeners,
  __emit(target, name, payload = {}) { for (const l of listeners.slice()) if (l.target === target && l.name === name) l.h(payload); },
  __EFFECTS: EFFECTS, __Param: Param, __Keyframe: Keyframe, __TrackItem: TrackItem, __ProjectItem: ProjectItem,
  __Sequence: Sequence, __Project: Project, __Component: Component, __MogrtText: MogrtText,
};

// Project items are left out: live, Premiere hands out the same wrapper for an item on every lookup and the generator
// keeps them for a run (re-walking the bins during edits is what breaks; tests count getItems calls instead).
const WRAPPED = [Project, Sequence, Track, TrackItem, Chain, Component, Param, SequenceEditor];

module.exports = premierepro;
