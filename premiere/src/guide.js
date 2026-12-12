// The panel's home screen: four steps, each with one main button. Pure (state in, steps out) so it is tested in
// node; main.js renders it. Everything the steps do is also reachable under "Advanced tools".
//   1 Pick the production and bring in its footage   2 Teach your style   3 Make the other songs   4 Approve on your phone

function targetSongs(S) {
  if (!S.prod) return [];
  const ref = (S.blueprint && S.blueprint.referenceSongId) || (S.reference && S.reference.songId);
  return S.prod.songs.filter((s) => s.songId !== ref);
}

function reviewLabel(rec) {
  const open = rec.decisions.filter((d) => d.approved == null).length;
  return open ? `Review ${open}` : "What I learned";
}

function steps(S) {
  const prod = S.prod;
  const imported = Boolean(prod && S.settings && (S.settings.imported || {})[prod.production.productionId]);
  const sess = S.session && S.session.session;
  const recording = Boolean(sess && ["recording", "paused", "interrupted"].includes(sess.sessionStatus));
  const targets = targetSongs(S);
  const results = (S.plans || []).filter((p) => p.result);
  const made = targets.filter((s) => results.some((p) => p.songId === s.songId));
  const approvals = results.map((p) => p.approval || "");
  const sent = approvals.filter((a) => a && !a.startsWith("Not sent")).length;
  const approved = approvals.filter((a) => a.startsWith("Approved · exported")).length;

  const out = [];

  // 1 ─ footage: first ask which production from the phone (also when switching)
  out.push(!prod || S.choosing
    ? { id: "footage", title: "Which production?", state: "current", picker: true,
        detail: (S.productions || []).length ? "Pick the shoot you recorded on your phone."
          : "Nothing from your phone yet. Record on the phone with StyleCut Bridge running on this Mac, and it shows up here.",
        primary: null,
        secondary: [...(prod ? [{ action: "choose-cancel", label: `Keep ${prod.production.name || "this one"}` }] : []),
                    { action: "open", label: "Choose a folder…" }] }
    : { id: "footage", title: "Bring in your footage", state: imported ? "done" : "current",
        detail: `${prod.production.name ? `${prod.production.name} · ` : ""}${prod.songs.length} songs · ${prod.angles.length} camera setups · ${prod.takes.length} takes`
          + (S.footageLine ? ` · Footage check: ${S.footageLine}` : ""),
        primary: imported ? null : { action: "import", label: "Import into Premiere" },
        secondary: [...(imported ? [{ action: "import", label: "Import new takes" }] : []),
                    ...(prod.takes.length ? [{ action: "check-footage", label: S.footageLine ? "Check footage again" : "Check footage" }] : []),
                    { action: "choose-production", label: "Switch production" }] });

  // 2 ─ teach
  const teach = { id: "teach", title: "Teach your style" };
  if (!prod) Object.assign(teach, { state: "todo", detail: "Edit one song by hand. That edit becomes your master." });
  else if (S.blueprint) Object.assign(teach, { state: "done",
    detail: `Learned from "${S.blueprint.referenceSequenceName}"` + (S.decisionCounts ? ` · ${S.decisionCounts.cut || 0} cuts, ${S.decisionCounts.look || 0} looks` : ""),
    secondary: [...(S.decisionRecord ? [{ advanced: "decisions", label: reviewLabel(S.decisionRecord) }] : []),
                { action: "analyze", label: "Learn again" }, { action: "new-master", label: "Teach a new master" }] });
  else if (!S.reference) Object.assign(teach, { state: imported ? "current" : "todo",
    detail: "Edit one song by hand, open it in the timeline, pick its song, then:",
    songPicker: true, primary: { action: "set-reference", label: "Use open sequence as master" },
    secondary: [{ action: "start-master", label: "Start my master (lines up your takes)" }] });
  else if (recording) Object.assign(teach, { state: "current", recording: true,
    detail: "Recording how you edit. Work as usual in Premiere, then stop.",
    primary: ["paused", "interrupted"].includes(sess.sessionStatus) ? { action: "ls-resume", label: "Resume recording" }
                                                                    : { action: "ls-stop", label: "Stop recording" },
    secondary: [{ action: "add-song", label: "Add the song" }, { action: "ls-discard", label: "Discard this recording" }] });
  else if (!S.reference.sessionId && !S.reference.recordSkipped) Object.assign(teach, { state: "current",
    detail: `Master: "${S.reference.sequenceName}". Start recording, then edit it the way you normally would.`,
    primary: { action: "ls-start", label: "Start recording my edit" },
    secondary: [{ action: "ls-skip", label: "I already edited it" }, { action: "new-master", label: "Pick a different master" }] });
  else if (!S.reference.reusedConfirmed) Object.assign(teach, { state: "current",
    detail: "Select any clips that appear unchanged in every song (intro, logo, overlay, background), then mark them. Inside a nest? Open the nest and select them there.",
    primary: { action: "reuse-mark", label: "Mark selected as reused" },
    secondary: [{ action: "reuse-none", label: "Nothing is reused" },
                ...(S.reference.sessionId ? [{ action: "ls-continue", label: "Keep recording" }] : [])] });
  else Object.assign(teach, { state: "current",
    detail: `Master: "${S.reference.sequenceName}".` + (S.reference.sessionId ? " Your edit session was recorded." : ""),
    primary: { action: "analyze", label: "Learn my style" },
    secondary: S.reference.sessionId ? [{ action: "ls-continue", label: "Keep recording" }]
                                     : [{ action: "ls-start", label: "Record how I edit first" }] });
  out.push(teach);

  // 3 ─ replicate (then the Premiere steps the API can't do: the Bridge types the words, redoes masks; live
  // 2026-12-12 these sat "pending" behind a button in the advanced view)
  const assistLeft = (S.plans || []).reduce((n, p) => n + ((p.result && p.result.uiAssist) || [])
    .filter((u) => !["verified", "skipped"].includes(u.status)).length, 0);
  out.push({ id: "replicate", title: "Make the other songs",
    state: !S.blueprint ? "todo" : made.length === targets.length && targets.length && !assistLeft ? "done" : "current",
    detail: !S.blueprint ? "One new, editable sequence per song. Your master is never changed."
      : made.length ? `${made.length} of ${targets.length} song${targets.length === 1 ? "" : "s"} made`
        + (assistLeft ? ` · ${assistLeft} step${assistLeft === 1 ? "" : "s"} left in Premiere (words, masks): StyleCut Bridge clicks them for you, hands off the Mac meanwhile` : "")
      : `${targets.length} song${targets.length === 1 ? "" : "s"} to make`,
    modePicker: Boolean(S.blueprint),
    primary: S.blueprint && targets.length && made.length < targets.length
      ? { action: "replicate-all", label: `Make ${targets.length - made.length} song${targets.length - made.length === 1 ? "" : "s"}` }
      : assistLeft ? { action: "ui-assist-all", label: `Finish in Premiere (${assistLeft} steps)` } : null,
    secondary: !S.blueprint || !targets.length ? []
      : [...(made.length ? [{ action: "replicate-all", label: "Make again" }] : []), { action: "mode-compare", label: "Compare on phone" }] });

  // 4 ─ approve
  out.push({ id: "approve", title: "Approve on your phone",
    state: !results.length ? "todo" : approved === results.length ? "done" : "current",
    detail: !results.length ? "Watch each new edit on your phone. Approve exports it; “Needs changes” sends a note back."
      : sent ? `${sent} sent · ${approved} approved` : `${results.length} ready to send`,
    primary: results.length && sent < results.length ? { action: "send-approval-all", label: `Send ${results.length - sent} to phone` } : null,
    list: results.map((p) => ({ name: p.result.sequenceName, status: p.approval || "Not sent yet" })) });

  // only the first unfinished step is "current"
  let seen = false;
  for (const s of out) {
    if (s.state === "done") continue;
    if (seen) { s.state = "todo"; } else { s.state = "current"; seen = true; }
  }
  return out;
}

module.exports = { steps, targetSongs };
