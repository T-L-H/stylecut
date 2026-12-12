// "Reused items": clips the user marks in the reference timeline as the same in every song (an intro, an
// overlay, a logo, a lower third). The backend gives them role "reused": the same project item is placed in every
// generated sequence, either at the same position ("fixed") or following the music ("follow").
// Reads only: the reference sequence is never modified.
const P = require("./ppro");
const { ticksOf, safe } = require("./util");

// Selected track items of the sequence as [{trackKind, trackIndex, startTicks, endTicks, name, projectItemId}].
async function selectedItems(seq) {
  const sel = await seq.getSelection();
  const items = sel ? (await sel.getTrackItems()) || [] : [];
  const video = await P.videoTracks(seq);
  const out = [];
  for (const it of items) {
    const trackIndex = await safe(() => it.getTrackIndex(), null);
    const start = await safe(() => it.getStartTime(), null);
    const end = await safe(() => it.getEndTime(), null);
    const name = await safe(() => it.getName(), "");
    if (trackIndex == null || !start) continue;
    // Video or audio: is there a clip with the same start and name on that video track?
    let kind = "audio";
    const vt = video[trackIndex];
    if (vt) {
      for (const v of P.clipItems(vt)) {
        if (Math.abs((await v.getStartTime()).seconds - start.seconds) < 1e-4 && (await safe(() => v.getName(), "")) === name) {
          kind = "video";
          break;
        }
      }
    }
    const pi = await safe(() => it.getProjectItem(), null);
    out.push({
      sequenceId: seq.guid.toString(), sequenceName: await safe(() => seq.name, ""), trackKind: kind, trackIndex, startTicks: ticksOf(start), endTicks: end ? ticksOf(end) : null, name,
      projectItemId: pi ? await safe(() => pi.getId(), null) : null, timing: start.seconds < 0.5 ? "fixed" : "follow",
    });
  }
  return out;
}

// Merge new marks into the existing list (same track + start replaces).
function merge(existing, added) {
  const key = (r) => `${r.sequenceId || ""}:${r.trackKind}:${r.trackIndex}:${r.startTicks}`;
  const map = new Map((existing || []).map((r) => [key(r), r]));
  for (const r of added) map.set(key(r), { ...(map.get(key(r)) || {}), ...r });
  return [...map.values()].sort((a, b) => Number(a.startTicks) - Number(b.startTicks));
}

module.exports = { selectedItems, merge };
