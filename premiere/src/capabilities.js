// Capability probe: records what this Premiere build actually exposes, so the
// UI and the Learning Session never claim more than is available.
const { ppro } = require("./ppro");

function has(obj, path) {
  let o = obj;
  for (const k of path.split(".")) {
    if (o == null || !(k in Object(o))) return false;
    o = o[k];
  }
  return o != null;
}

async function probe() {
  const uxp = require("uxp");
  const c = {
    premiereVersion: (uxp.host && uxp.host.version) || "unknown",
    uxpVersion: (uxp.versions && uxp.versions.uxp) || "unknown",
    checkedAt: new Date().toISOString(),
    api: {},
    events: {},
    notes: [],
  };
  const api = {
    "Project.getActiveProject": "Project.getActiveProject",
    "Sequence.clone": "Constants.TrackItemType", // presence of constants namespace
    "SequenceEditor.getEditor": "SequenceEditor.getEditor",
    "VideoFilterFactory.createComponent": "VideoFilterFactory.createComponent",
    "TransitionFactory.createVideoTransition": "TransitionFactory.createVideoTransition",
    "Markers.getMarkers": "Markers.getMarkers",
    "Metadata.getProjectMetadata": "Metadata.getProjectMetadata",
    "Properties.getProperties": "Properties.getProperties",
    "ObjectMaskUtils.hasObjectMask": "ObjectMaskUtils.hasObjectMask",
    "EventManager.addEventListener": "EventManager.addEventListener",
    "EventManager.addGlobalEventListener": "EventManager.addGlobalEventListener",
    "AddTransitionOptions": "AddTransitionOptions",
  };
  for (const [label, path] of Object.entries(api)) c.api[label] = has(ppro, path);
  const C = ppro.Constants || {};
  for (const group of ["ProjectEvent", "SequenceEvent", "VideoTrackEvent", "AudioTrackEvent", "OperationCompleteEvent", "SnapEvent"]) {
    c.events[group] = C[group] ? Object.keys(C[group]) : [];
  }
  c.events.undoRedo = false; // not in the 27.0 API surface
  c.notes.push(
    "Object Mask: presence only (ObjectMaskUtils.hasObjectMask). Mask shapes, tracking and brush history are not exposed.",
    "No undo/redo or per-parameter change events: parameter edits are inferred by diffing snapshots.",
    "Track items have no persistent id: StyleCut matches clips across snapshots itself.",
    "Clip speed is readable but has no setter: speed changes cannot be reproduced automatically.",
    "Transition settings cannot be read: only type (match name), position and duration are captured.");
  return c;
}

module.exports = { probe };
