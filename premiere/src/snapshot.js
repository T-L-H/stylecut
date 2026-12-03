// Read the accessible state of a sequence into the ProjectSnapshot format
// (schemas/stylecut.schema.json#/$defs/SequenceState). Reads only; never writes.
const P = require("./ppro");
const { ppro } = P;
const { ticksOf, safe, uuid, nowIso } = require("./util");

async function readParam(param, index, errors, label) {
  const p = { index, displayName: null, timeVarying: null, value: null, keyframes: [], readable: true };
  p.displayName = await safe(() => param.displayName, null);
  p.timeVarying = await safe(() => param.isTimeVarying(), null, errors, `${label}.isTimeVarying`);
  if (p.timeVarying) {
    const times = await safe(() => param.getKeyframeListAsTickTimes(), [], errors, `${label}.keyframes`);
    for (const t of times || []) {
      // Live 27.0: one keyframe read failed now and then ("Illegal Parameter type") and worked on the next
      // snapshot, so the keyframe seemed deleted and re-added. Try once more; if it still fails, say so, and the
      // backend does not compare this parameter's keyframes for that snapshot.
      let kf = await safe(() => param.getKeyframePtr(t), null);
      if (!kf) kf = await safe(() => param.getKeyframePtr(t), null, errors, `${label}.keyframe`);
      if (!kf) { p.keyframesIncomplete = true; continue; }
      p.keyframes.push({
        ticks: ticksOf(t),
        value: normalizeValue(await safe(() => kf.value, null)),
        interpolation: await safe(() => kf.getTemporalInterpolationMode(), null),
      });
    }
  }
  const start = await safe(() => param.getStartValue(), undefined, errors, `${label}.getStartValue`);
  if (start === undefined) p.readable = false;
  else p.value = normalizeValue(start && start.value !== undefined ? start.value : start);
  // Live finding (27.0): a Type-tool graphic's "Source Text" (component AE.ADBE Text) returns null from
  // getStartValue, refuses keyframe calls and getValueAtTime throws, so its words are not readable.
  // Only Essential Graphics templates (MOGRT) hand back a MogrtText. Report it as unreadable, not as null.
  if (p.value === null && p.displayName === "Source Text") {
    p.readable = false;
    p.unreadableReason = "Type-tool text is not exposed by Premiere's API; use an Essential Graphics (MOGRT) title for lyric replacement";
  }
  return p;
}

// Values arrive as {value: x}, PointF-like [x, y], Color objects or strings. Keep plain JSON.
function normalizeValue(v) {
  if (v == null) return null;
  // MOGRT / Essential Graphics text (MogrtText): keep the words and whether styling is uniform
  if (typeof v === "object" && typeof v.getText === "function") {
    let uniform = true;
    try { uniform = v.isUniformStyling(); } catch (e) { /* older builds */ }
    // Live 27.0: after a text write some MOGRT params throw "MogrtText is encoded in a format that is not
    // supported by this version of the API" on getText(); report unreadable instead of failing the snapshot.
    try { return { __text: v.getText(), uniform }; } catch (e) { return { __textUnreadable: String(e && e.message || e) }; }
  }
  if (typeof v === "object" && "value" in v && Object.keys(v).length <= 2) return normalizeValue(v.value);
  if (Array.isArray(v)) return v.map(normalizeValue);
  if (typeof v === "object" && "red" in v && "green" in v) return { r: v.red, g: v.green, b: v.blue, a: v.alpha };
  if (typeof v === "object" && "x" in v && "y" in v) return [v.x, v.y];
  if (typeof v === "object") {
    try { return JSON.parse(JSON.stringify(v)); } catch (e) { return String(v); }
  }
  return v;
}

async function readComponents(trackItem, errors, label, opts) {
  const chain = await safe(() => trackItem.getComponentChain(), null, errors, `${label}.getComponentChain`);
  if (!chain) return [];
  const out = [];
  const n = await safe(() => chain.getComponentCount(), 0, errors, `${label}.getComponentCount`);
  for (let i = 0; i < n; i++) {
    const comp = chain.getComponentAtIndex(i);
    const c = {
      index: i,
      matchName: await safe(() => comp.getMatchName(), `unknown-${i}`, errors, `${label}.c${i}.matchName`),
      displayName: await safe(() => comp.getDisplayName(), null),
      params: [],
    };
    if (opts.params) {
      const pc = await safe(() => comp.getParamCount(), 0, errors, `${label}.c${i}.paramCount`);
      for (let k = 0; k < pc; k++) {
        const prm = await safe(() => comp.getParam(k), null, errors, `${label}.c${i}.p${k}`);
        if (prm) c.params.push(await readParam(prm, k, errors, `${label}.c${i}.p${k}`));
      }
    }
    out.push(c);
  }
  return out;
}

// The sequence a clip shows when it is a nested sequence (live 27.0: ClipProjectItem.isSequence() / getSequence()).
async function nestedSequenceOf(pi) {
  const clip = await safe(() => ppro.ClipProjectItem.cast(pi), null);
  if (!clip || !(await safe(() => clip.isSequence(), false))) return null;
  const seq = await safe(() => clip.getSequence(), null);
  return seq ? seq.guid.toString() : null;
}

async function readClip(item, kind, trackIndex, errors, opts, idCache) {
  const label = `${kind}${trackIndex}`;
  const pi = await safe(() => item.getProjectItem(), null, errors, `${label}.projectItem`);
  let projectItemId = null, mediaPath = null, nestedSequenceId = null;
  if (pi) {
    projectItemId = await safe(() => pi.getId(), null);
    nestedSequenceId = await nestedSequenceOf(pi);
    if (projectItemId && idCache.has(projectItemId)) mediaPath = idCache.get(projectItemId);
    else {
      mediaPath = await P.mediaPathOf(pi);
      if (projectItemId) idCache.set(projectItemId, mediaPath);
    }
  }
  const [start, end, inP, outP] = await Promise.all([
    safe(() => item.getStartTime(), null, errors, `${label}.start`),
    safe(() => item.getEndTime(), null, errors, `${label}.end`),
    safe(() => item.getInPoint(), null, errors, `${label}.in`),
    safe(() => item.getOutPoint(), null, errors, `${label}.out`),
  ]);
  return {
    trackKind: kind,
    trackIndex,
    name: await safe(() => item.getName(), ""),
    projectItemId,
    mediaPath,
    nestedSequenceId,
    assetId: opts.assetIdByProjectItem ? opts.assetIdByProjectItem.get(projectItemId) || null : null,
    startTicks: ticksOf(start) || "0",
    endTicks: ticksOf(end) || "0",
    inTicks: ticksOf(inP),
    outTicks: ticksOf(outP),
    speed: await safe(() => item.getSpeed(), null),
    reversed: Boolean(await safe(() => item.isSpeedReversed(), 0)),
    disabled: await safe(() => item.isDisabled(), null),
    isAdjustmentLayer: kind === "video" ? await safe(() => item.isAdjustmentLayer(), null) : false,
    components: await readComponents(item, errors, label, opts),
  };
}

async function readTrack(track, kind, errors, opts, idCache) {
  const index = await safe(() => track.getIndex(), 0);
  const items = [];
  for (const it of P.clipItems(track)) items.push(await readClip(it, kind, index, errors, opts, idCache));
  const transitions = [];
  for (const t of await safe(() => P.transitionItems(track), [], errors, `${kind}${index}.transitions`)) {
    transitions.push({
      matchName: await safe(() => t.getMatchName(), null),
      name: await safe(() => t.getName(), null),
      startTicks: ticksOf(await safe(() => t.getStartTime(), null)) || "0",
      endTicks: ticksOf(await safe(() => t.getEndTime(), null)) || "0",
    });
  }
  return { index, name: track.name, muted: await safe(() => track.isMuted(), null), items, transitions };
}

// Selected clips as locators (kind, track, start). Used to attribute Object Masks, which the API
// reports only as "present in this sequence".
async function readSelection(seq, state, errors) {
  const sel = await safe(() => seq.getSelection(), null, errors, "selection");
  const items = sel ? await safe(() => sel.getTrackItems(), [], errors, "selection.items") : [];
  const out = [];
  for (const it of items || []) {
    const trackIndex = await safe(() => it.getTrackIndex(), null);
    const startTicks = ticksOf(await safe(() => it.getStartTime(), null));
    if (trackIndex == null || startTicks == null) continue;
    const inVideo = (state.videoTracks[trackIndex] || { items: [] }).items.some((c) => c.startTicks === startTicks);
    out.push({ trackKind: inVideo ? "video" : "audio", trackIndex, startTicks });
  }
  return out;
}

async function readSequence(seq, opts = {}) {
  opts = { params: true, ...opts };
  const errors = [];
  const idCache = new Map();
  const frame = await safe(() => seq.getFrameSize(), null, errors, "frameSize");
  const markers = [];
  const ms = await safe(async () => (await ppro.Markers.getMarkers(seq)).getMarkers(), [], errors, "markers");
  for (const m of ms || []) {
    markers.push({
      name: await safe(() => m.getName(), ""), startTicks: ticksOf(await safe(() => m.getStart(), null)) || "0",
      durationTicks: ticksOf(await safe(() => m.getDuration(), null)) || "0",
      comments: await safe(() => m.getComments(), ""), colorIndex: await safe(() => m.getColorIndex(), 0),
    });
  }
  const props = {};
  for (const k of ["stylecut.role", "stylecut.planId", "stylecut.referenceSequenceId"]) {
    const v = await safe(() => P.getProp(seq, k), null);
    if (v != null) props[k] = v;
  }
  const state = {
    sequenceId: seq.guid.toString(),
    name: seq.name,
    frameWidth: frame ? frame.width : null,
    frameHeight: frame ? frame.height : null,
    timebase: await safe(() => seq.getTimebase(), null, errors, "timebase"),
    endTicks: ticksOf(await safe(() => seq.getEndTime(), null)),
    hasObjectMask: await safe(() => ppro.ObjectMaskUtils.hasObjectMask(seq), null, errors, "hasObjectMask"),
    videoTracks: [],
    audioTracks: [],
    markers,
    properties: props,
  };
  for (const t of await P.videoTracks(seq)) state.videoTracks.push(await readTrack(t, "video", errors, opts, idCache));
  for (const t of await P.audioTracks(seq)) state.audioTracks.push(await readTrack(t, "audio", errors, opts, idCache));
  state.selection = await readSelection(seq, state, errors);
  return { state, errors };
}

async function takeSnapshot(sequences, { sessionId = null, trigger = "manual", projectGuid = null, opts = {} } = {}) {
  const snap = {
    snapshotId: uuid(), sessionId, timestamp: nowIso(), trigger, projectGuid,
    sequences: [], completeness: { errors: [], unreadable: [] },
  };
  // opts.includeNests: nested sequences are read too (recursively, each once), so the backend can rebuild them.
  const queue = [...sequences];
  const seen = new Set();
  while (queue.length) {
    const seq = queue.shift();
    const id = seq.guid.toString();
    if (seen.has(id)) continue;
    seen.add(id);
    const { state, errors } = await readSequence(seq, opts);
    if (opts.includeNests) {
      const proj = await ppro.Project.getActiveProject();
      for (const t of [...state.videoTracks, ...state.audioTracks]) {
        for (const c of t.items) {
          if (c.nestedSequenceId && !seen.has(c.nestedSequenceId)) {
            const nest = await safe(() => P.sequenceById(proj, c.nestedSequenceId), null);
            if (nest) queue.push(nest);
          }
        }
      }
    }
    snap.sequences.push(state);
    snap.completeness.errors.push(...errors.map((e) => `${state.name}: ${e}`));
    // Live finding (27.0): getTrackItems(TRANSITION) throws "Cannot convert undefined or null to object" as soon
    // as a track holds a transition, and track items have no transition getter, so transitions are unreadable.
    for (const e of errors) {
      const m = /^(video|audio)(\d+)\.transitions:/.exec(e);
      if (m) snap.completeness.unreadable.push(`${state.name}: transitions on ${m[1]} track ${Number(m[2]) + 1} (Premiere's API cannot list them; recreate by hand)`);
    }
    // ...and when it does return transition items, match name, name and times are all unreadable.
    for (const [kind, tracks] of [["video", state.videoTracks], ["audio", state.audioTracks]]) {
      for (const t of tracks || []) {
        const blind = (t.transitions || []).filter((x) => !x.matchName && x.startTicks === "0" && x.endTicks === "0");
        if (blind.length) snap.completeness.unreadable.push(`${state.name}: ${blind.length} transition(s) on ${kind} track ${t.index + 1} without readable type or position (recreate by hand)`);
      }
    }
  }
  return snap;
}

module.exports = { readSequence, takeSnapshot, normalizeValue };
