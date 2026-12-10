// Thin, verified wrapper over require("premierepro") (types: @adobe/premierepro 27.0.0).
// Every call used here exists in those declarations; see docs/CAPABILITIES.md.
const ppro = require("premierepro");

async function project() {
  const p = await ppro.Project.getActiveProject();
  if (!p) throw new Error("No active Premiere project.");
  return p;
}

// Run actions as one undoable transaction. `build` receives the CompoundAction
// and must only call compound.addAction(...). Returns true on success.
function transact(proj, label, build) {
  let ok = false;
  proj.lockedAccess(() => {
    ok = proj.executeTransaction((compound) => { build(compound); }, label);
  });
  if (!ok) throw new Error(`Premiere rejected transaction: ${label}`);
  return ok;
}

// Same, but actions are created inside lockedAccess (required when action
// creation reads project state).
function transactWith(proj, label, makeActions) {
  let ok = false;
  proj.lockedAccess(() => {
    const actions = makeActions().filter(Boolean);
    if (!actions.length) { ok = true; return; }
    ok = proj.executeTransaction((compound) => { for (const a of actions) compound.addAction(a); }, label);
  });
  if (!ok) throw new Error(`Premiere rejected transaction: ${label}`);
  return ok;
}

// Whole ticks: createWithSeconds(5.4) lands a hair under frame 162 and Premiere floors it to frame 161
// (live 27.0: generated in points one frame early). 254016000000 ticks per second.
const secs = (s) => ppro.TickTime.createWithTicks(String(Math.round(s * 254016000000)));
const ticks = (t) => ppro.TickTime.createWithTicks(String(t));

// Live finding (2026-12-09): with another project active, Premiere rejects with a bare string ("Sequence not found
// with the guid provided") and the panel showed "failed: undefined". Say what to do instead.
async function sequenceById(proj, guidString) {
  let seq = null, why = null;
  try { seq = await proj.getSequence(ppro.Guid.fromString(guidString)); } catch (e) { why = e; }
  if (seq) return seq;
  let projName = null;
  try { projName = proj && proj.name; } catch (e) { /* ignore */ }
  const err = new Error(`A sequence StyleCut needs (your master or a made song) is not in the open project${projName ? ` "${projName}"` : ""}. `
    + "Open the project that has it (Window › Projects), then try again.");
  err.cause = why;
  throw err;
}

async function videoTracks(seq) {
  const n = await seq.getVideoTrackCount();
  const out = [];
  for (let i = 0; i < n; i++) out.push(await seq.getVideoTrack(i));
  return out;
}

async function audioTracks(seq) {
  const n = await seq.getAudioTrackCount();
  const out = [];
  for (let i = 0; i < n; i++) out.push(await seq.getAudioTrack(i));
  return out;
}

// Live finding (27.0): right after a big transaction (effects appended to 26 clips) getTrackItems can return null
// entries for items Premiere is still updating. That is the same transient "busy" state as a refused wrapper, so it is
// reported the same way and callers that retry stale objects retry it.
function clipItems(track) {
  const items = track.getTrackItems(ppro.Constants.TrackItemType.CLIP, false) || [];
  if (items.some((x) => x == null)) throw new Error("The script object is no longer valid. (Premiere returned an incomplete track item list)");
  return items;
}

function transitionItems(track) {
  return track.getTrackItems(ppro.Constants.TrackItemType.TRANSITION, false) || [];
}

// Walk the bin tree. Returns [{item, path:[binNames]}].
async function allProjectItems(proj) {
  const out = [];
  async function walk(folder, path) {
    const items = await folder.getItems();
    for (const it of items) {
      if (it.type === ppro.Constants.ProjectItemType.BIN) {
        await walk(ppro.FolderItem.cast(it), path.concat(it.name));
      } else {
        out.push({ item: it, path });
      }
    }
  }
  await walk(await proj.getRootItem(), []);
  return out;
}

async function mediaPathOf(projectItem) {
  try {
    const clip = ppro.ClipProjectItem.cast(projectItem);
    return clip ? await clip.getMediaFilePath() : null;
  } catch (e) {
    return null;
  }
}

async function findOrCreateBin(proj, parentFolder, name) {
  const items = await parentFolder.getItems();
  const found = items.find((i) => i.type === ppro.Constants.ProjectItemType.BIN && i.name === name);
  if (found) return ppro.FolderItem.cast(found);
  transact(proj, `StyleCut: create bin ${name}`, (c) => c.addAction(parentFolder.createBinAction(name, false)));
  const again = (await parentFolder.getItems()).find((i) => i.type === ppro.Constants.ProjectItemType.BIN && i.name === name);
  if (!again) throw new Error(`Could not create bin ${name}`);
  return ppro.FolderItem.cast(again);
}

// Remove track items from a sequence as one transaction. Live finding (27.0): the TrackItemSelection handed to
// createEmptySelection's (synchronous) callback is only valid inside it; using it afterwards throws "The script
// object is no longer valid." So the selection is filled and the remove action executed within the callback.
function removeItems(proj, seq, items, label) {
  if (!items.length) return true;
  const editor = ppro.SequenceEditor.getEditor(seq);
  let err = null;
  ppro.TrackItemSelection.createEmptySelection((sel) => {
    try {
      for (const it of items) sel.addItem(it, true);
      transact(proj, label, (c) => c.addAction(editor.createRemoveItemsAction(sel, false, ppro.Constants.MediaType.ANY)));
    } catch (e) { err = e; }
  });
  if (err) throw err;
  return true;
}

// StyleCut values stored on the project or a sequence (persist with the .prproj).
async function getProp(owner, name) {
  const props = await ppro.Properties.getProperties(owner);
  return props.hasValue(name) ? props.getValue(name) : null;
}
async function setProps(proj, owner, values) {
  const props = await ppro.Properties.getProperties(owner);
  transactWith(proj, "StyleCut: tag", () =>
    Object.entries(values).map(([k, v]) => props.createSetValueAction(k, String(v), ppro.Constants.PropertyType.PERSISTENT)));
}

module.exports = {
  ppro, project, transact, transactWith, secs, ticks, sequenceById, videoTracks, audioTracks, clipItems,
  transitionItems, allProjectItems, mediaPathOf, findOrCreateBin, getProp, setProps, removeItems,
};
