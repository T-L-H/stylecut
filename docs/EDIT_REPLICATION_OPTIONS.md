# Replicating your edit on other songs: what to use (research, 2026-12-09)

This page is research and a recommendation only. **Nothing has been installed or built.** It covers four goals:
- cuts that adapt to the new song's beats;
- text animations that follow the new lyrics;
- effects that land on the new song's musical hits;
- timing that follows your movements and reactions in the new footage.

## Bottom line

Use **a combination**, with the parts in this order of importance:

1. **Audio analysis by neural models running on the Mac.** This covers beats, downbeats, separated drums and vocals, drum hits, and word-level lyric timing. These are AI models, but they're used as measuring tools: deterministic, free and offline. This is where most of the accuracy will come from.
2. **Traditional programming for your decisions.** For each cut, effect and text event in your master, StyleCut works out **what it's locked to**: the downbeat, the snare, the word "baby", the moment you turn. It then finds **the same thing** in the new song and the new take. The rules come from your own edit, statistically, and you approve them on the phone. Code applies them exactly.
3. **Computer vision for movement.** Apple Vision body, hand and face tracking runs on the Mac in StyleCut Bridge for free. It finds your gestures, turns, jumps, holds and head movements, so a cut or hit on a move can land on the matching move in the new take.
4. **Generative AI (language or vision models) only at the edges**, and optional:
   - putting the rules it found into plain words for you to approve ("in choruses you cut on the snare");
   - judging "reactions" that tracking points can't capture.

   It's never used to decide where things go.

**Why not "let an AI do the edit":**
- No available model takes a Premiere edit and returns the same edit adapted to another song.
- Language models can't place things frame-accurately, and they invent things, which conflicts with StyleCut's rule that the AI never invents creative decisions.
- Training a model on your style would need many edits by you. You make one master per production.

## 1. What the code does today, and the gaps

| Goal | Today | Gap |
|---|---|---|
| **Cuts → new beats** | `plan.py` `map_song_time`: a cut keeps its section and occurrence (e.g. 2nd chorus) and its fractional beat inside that section. It falls back to the same beat number, then to proportional scaling. The beat grid is librosa's (`music.py`), with a tempo correction; downbeats and section labels are heuristics you can correct. | It knows *where* a cut is in beats, not *what it's locked to*: a downbeat, a snare, an off-beat accent, a vocal entry, a move. The beat grid itself misses the real hits by 1–2 frames (measured below). |
| **Text → new lyrics** | `lyrics.py`: each text layer is classified as a lyric line, lyric words, the song title or static text. Timing comes from an LRC file, or from your pasted lyrics aligned to Premiere's transcript, which is weak on singing. The target line replaces the words, with line start and end. | No reliable **word-level** timing on sung vocals, so word-by-word animations can't follow the new song's words. A text layer's keyframes are copied relative to the clip's start, not to the words. Premiere 27.0 can't read Type-tool text through its API (a live finding). |
| **Effects → musical hits** | `generator.js` `keyframeTime`: effect stacks and keyframes are rebuilt at the same offset from the clip's start in source media. Adjustment layers are placed like cuts, by section and beat. | A flash or shake on a drum hit lands at the same offset from the cut, **not on the new song's hit**. Hits aren't detected for placement. `music.py` computes onsets, but nothing uses them. |
| **Timing → your movements** | Takes are locked to the song for lip-sync (`sync.py`), which works well. `video.py` and `footage.py` measure motion and faces with OpenCV. | Nothing knows your moves. A cut on your clap or turn becomes "beat 13 of the chorus" and lands wherever beat 13 falls in the new take. |
| **Your decisions** | `decisions.py` records each cut, shot, look, text, mask and transition, with section, beat, "on the beat" and evidence. `inferredObjective` is empty. | It doesn't record the *reason* a decision sits where it does. That reason is what decides where it goes in the new song. |

**Measured on your two real songs** (current librosa analysis, iPhone_Test_4): in both songs, only about 44% of the tracked beats have a strong drum hit within 150 ms. Where they do:

| Song | Median gap to the hit | More than 1 frame off (30 fps) | More than 2 frames off | Average bias |
|---|---|---|---|---|
| back to u (145 BPM) | 35 ms | 52% | 21% | 12 ms late |
| movinoug (156 BPM) | 35 ms | 58% | 22% | 36 ms late |

Library-standard beat accuracy (±70 ms) still allows 2 frames of error, and an editor often notices that on a flash or a hard cut. **Locking to the actual hit, not just the beat grid, is the single biggest precision gain available.**

The proxy here is crude: hits were detected on the drum-like part of the full mix. A separated drum track would be more precise.

## 2. The core idea: what each decision is locked to

1. **Collect candidates.** For every cut, effect keyframe, text appearance and transition in the master, list the nearby things it could be locked to, each with its distance in milliseconds:

   | Kind | Examples | Detector |
   |---|---|---|
   | Grid | beat, downbeat, half-beat, bar start, section start | Beat This! (or librosa as a fallback) plus section analysis |
   | Hit | kick, snare, clap, cymbal crash, drop or energy jump | Hits found on the separated drum track, plus loudness |
   | Lyric | line start, a specific word, a held note's end | Your lyrics aligned to the separated vocals |
   | Movement | a gesture's peak, a clap, a turn, a jump, a pause, head snap, mouth open | Apple Vision body, hand and face tracking on the take |
   | Picture | a flash in the source, your own scene change | OpenCV (in place today) |

2. **Choose the explanation that fits the whole edit**, not each event alone. For example, if 9 of 11 chorus cuts sit within 15 ms of a snare, "chorus cuts are on the snare" is a rule with strong evidence. Each event gets its most likely anchor and a confidence.
3. **Ask when it's unclear.** "Was this cut on the snare or on the word 'tonight'?" goes to the phone as a question, using the same kind of review screen as the Footage check. Your answer becomes an approved decision and goes into your preferences. This is how StyleCut learns, and the only way.
4. **Rebuild in the target.**
   - Map the time as today (section, then beat) to get a search window.
   - Within that window, find the **same kind of anchor**: the nearest snare, the corresponding word, the matching move in the target take.
   - Place the event there, frame-snapped.
   - Keyframes are time-warped between anchors. For example, a word-by-word text animation stretches so each keyframe lands on the new song's word; a shake's peak lands on the new hit, with its decay kept.
   - When no matching anchor exists, it falls back to the beat with lower confidence and says so. Nothing is invented.

This builds on the Decision Record (`decisions.py`): each decision gains an `anchor`, a `confidence` and alternatives. Everything stays explainable ("placed on the snare at 1:02.413, 11 ms from the beat"). Both Strict and Adaptive modes keep working: Strict ignores anchors, Adaptive uses them.

## 3. Options per part

Cost is $0 for everything local. Disk and time are for this Mac (M4, 16 GB, Python 3.10, **about 24 GB of free disk**). Time and accuracy figures marked "est." are my estimates, to be measured.

### Beats and downbeats
| Option | Accuracy | Complexity | Notes |
|---|---|---|---|
| librosa (current) | Weakest. Its tempo is quantised (fixed in code); downbeats are a heuristic; about 23 ms steps. | Already in place | Keep as the fallback |
| **Beat This! (CPJKU, 2024)** | Recent state of the art for beats and especially downbeats. In one comparison it was about 2.7 times faster and used half the memory of madmom. Weak on rubato and classical music. | Low to medium: PyTorch plus a model of about 80 MB (est.); an ONNX version exists | **Recommended.** MIT licence. |
| madmom | Still wins some beat benchmarks | Medium to high: old and hard to install on current Python | Second opinion only |
| All-In-One (allin1) | Beats plus *named* sections (verse, chorus) | High: heavy dependencies, hard on a Mac | Section names are tempting, but your corrections already cover them |

### Separating drums and vocals (for hits and lyrics)
| Option | Accuracy | Complexity | Notes |
|---|---|---|---|
| **Your own stems from your music software** | Exact | None, if you export them | **Best of all.** These are your own songs (LANDR masters), so with stems no separation is needed and drum hits are exact. |
| htdemucs (Meta) | Good; separates drums well | Low: pip, about 80 MB model; roughly 1–2 minutes per song on the M4 (est.) | Recommended if there are no stems |
| BS-RoFormer / Mel-RoFormer (via audio-separator) | Best vocal quality (about +1 dB over htdemucs in 2026 comparisons) | Medium: models of several hundred MB, slower | Worth it only if lyric timing on htdemucs vocals isn't good enough |

### Drum hits and musical accents
| Option | Accuracy | Complexity |
|---|---|---|
| **Onset detection on the drum stem (librosa, already installed), split into low, mid and high bands for kick, snare and hats** | Good on stems: about 5–15 ms (est.) | Low |
| A drum-transcription model (e.g. ADTOF) | Labelled kick, snare and hats | Medium; only if the band split confuses them |
| Energy and novelty for drops and impacts (`music.py` already has loudness) | Good for big moments | Low |

### Lyrics, word by word
| Option | Accuracy | Complexity | Notes |
|---|---|---|---|
| Premiere transcript plus your lyrics (current) | Weak on singing; good enough for lines | In place | Keep as the fallback |
| Whisper or WhisperX transcription | Transcription errors on singing, ad-libs and held notes | Medium | Not needed: you already have the words |
| **Forced alignment of your own lyrics to the separated vocals** (wav2vec2 / MMS character aligner in torchaudio) | The best fit: the words are known, only the timing is found. Typically within 50–100 ms per word on clean vocals (est.); held notes and ad-libs are the hard part. | Medium: PyTorch plus about 1 GB model | **Recommended.** Each word carries a confidence; low ones are asked about or fixed in a tap-to-correct screen. |
| An LRC file with word timings | Exact if you have one | None | Already supported |

### Movements and reactions
| Option | What it gives | Complexity | Notes |
|---|---|---|---|
| **Apple Vision (in StyleCut Bridge, Swift)**: body pose (19 joints), hand pose, face landmarks | Gesture peaks (wrist speed), claps (hands meeting), turns (shoulder width collapsing or face lost), jumps (hips), holds, head snaps, mouth open | Medium. Free; uses the M4's built-in AI hardware; fast enough for every frame of every take (est.). The Bridge is already a Swift app. | **Recommended.** No downloads; nothing leaves the Mac. |
| MediaPipe Pose (Python) | Similar landmarks | Medium | Alternative if it has to run in the backend |
| YOLO pose models | Strong | Medium | **AGPL licence**: a problem for a product you might sell |
| OpenCV motion (current) | How much movement there is, not which body part | In place | Keep for shake and blur |
| A vision language model on frames (see `VISION_MODEL_OPTIONS.md`) | "A surprised reaction", "leans into the camera" | Low effort, cents per production, uploads frames | Optional, for reactions tracking points miss |

### Understanding your decisions
| Option | Role | Cost |
|---|---|---|
| **Statistics over anchors (code)** | Finds your rules with evidence and counts; repeatable; testable | $0 |
| A language model (Claude through `reasoning.py`, or local) | Turns the found rules into plain sentences and good questions; must cite the decision ids (already enforced) | Cents per production; optional |
| An end-to-end AI editor (research: CutClaw, BEAT, editing transfer) | Research prototypes; not reliable to the frame; invents | Not recommended |

## 4. Recommended order (each step usable on its own)

| Step | What | Visible result | Complexity | Cost |
|---|---|---|---|---|
| 1 | Separated stems (or yours) + hits on the drum stem + Beat This! beats and downbeats; librosa as fallback | Cuts and effect hits on the real hit, not about 1 frame off | Medium | $0 · about 1.5 GB of software and models |
| 2 | Anchors in the Decision Record + rule finding + phone questions for unclear ones | "In choruses you cut on the snare (9 of 11)" shown to you for approval | Medium | $0 |
| 3 | Placement by anchor in `plan.py`, and keyframes time-warped between anchors (generator) | Flashes and shakes land on the new song's hits | Medium to high | $0 |
| 4 | Forced alignment of your lyrics on the separated vocals; word-anchored text keyframes | Word-by-word text follows the new song's words | Medium | $0 · about 1 GB model |
| 5 | Apple Vision movement events per take (Bridge), as anchors | A cut on your clap lands on your clap in the new take | Medium to high | $0 |
| 6 | Optional: a language model to phrase the rules; a vision model for reactions | Plain-language summary; "reaction" anchors | Low | Cents |

**Constraints to plan for:**
- **Free disk space.** 24 GB is free, and PyTorch plus the models need about 2.5–3 GB.
- **Premiere 27.0 can't read Type-tool text through its API.** That path already uses a Bridge recipe; word timing still applies.
- **The Premiere API sometimes reports success before an edit is actually applied** (reported for 26.3). The generator already batches and verifies.

## 5. How to know it works (before trusting it)

- **Round trip:** generate the master's *own* song from its blueprint. Every cut, hit and word should land within 1 frame of the master. This is free and automatic.
- **Your judgment:** for one other song, make (or keep) a hand edit of a short section. Measure how far StyleCut's cuts and hits land from yours. Target: 90% within 1 frame and 100% within 2.
- **Beat and lyric checks:** tap-along beats on 2–3 of your songs, and 20 checked words per song. Run every detector against them, and keep a detector only if it beats the current one.

## 6. The full system: precise tools, an AI that understands, and you deciding (agreed 2026-12-09)

What's being built is **a personal editing assistant made of three layers**. It is not a new neural network trained from scratch: that would need thousands of your edits and wouldn't be more accurate. What makes it unique is **your memory layer**: every decision you made or approved, with its evidence, used as rules and examples. It improves with every production because your answers accumulate, not because a model is retrained. It never makes creative decisions and never generates footage.

| Layer | Job | Built from |
|---|---|---|
| **1. Detection tools** (precise, local, free) | Measure: beats, drum hits, word timings, the people in the frame and who is who, your moves, every change in Premiere | Section 3 tools + Apple Vision + the existing Learning Session capture and snapshots |
| **2. Understanding** (AI: a model that reads text and frames) | Explain what each master decision is *for* and what its equivalent is in the new song: which words get the treatment, which hit is "the drop", which person was masked, what an unfamiliar trick does | Claude or Gemini through `reasoning.py`, given the facts from layer 1 and your memory. It must cite the facts it used (already enforced). Cents per song. |
| **3. You** (phone) | Approve, correct, or explain. Every answer is stored and asked again only if the situation changes | The existing phone review loop |

**Your edit, not a "better" one (your rule, 2026-12-09):** StyleCut only uses the tools and techniques you used, the way you used them. It never adds an effect, transition or tool you didn't use, and never "improves" your editing. Precise detection is only for finding your reference points:
- If your cut sits 2 frames after the snare, the new song's cut sits 2 frames after its snare.
- If your text comes in early, it comes in just as early.

Each anchor stores your exact offset from it, and that offset is reproduced. The preview options on the phone are only different readings of what *you* did, never alternatives StyleCut made up.

**Rules that don't change:** layer 2 only proposes. Code (layer 1 facts plus your rules) places every edit to the frame. A proposal goes into Premiere only when it's backed by your master, an approved rule, or your answer, and the uncertain ones are asked first.

### Several people in the frame
- **Detect:** Apple Vision person masks (up to 4 people) and body tracking per take, so each person is followed through the take.
- **Identify:** match people across takes and angles by appearance (Apple Vision image fingerprints). The AI layer checks hard cases ("the person in the red hoodie at back left").
- **Understand the master:** for each person, what was done to them: Object Mask (who and when), blur, darken, crop, placed in front of or behind text.
- **Replicate:** the same treatment on the same person in the new take. If identity or position is unclear, the phone asks: "This person was masked in your master. Which one is it here?" with a frame to tap (it extends today's "Tap the performer").

### New tricks you haven't described yet
The Learning Session already records *how* the master was made: screen video, clicks and menus, keys, and the before/after of every change (`capture.py`, `recipes.py` sort each one into API / built-in action / replay). On top of that:
1. **Notice the unfamiliar.** Any change or action pattern that isn't a known decision kind becomes a "new trick".
2. **Understand it.** The AI layer reads the screen-recording frames around the actions, the menus used and the before/after values. It writes what it thinks the trick does and what it's timed to (from the anchors in section 2).
3. **Ask once.** The phone gets the screen clip and its reading: "You duplicated the clip, added Gaussian Blur and lowered opacity on beat 1 of each chorus. A glow on the drop? Name it?" You confirm, correct or explain in your own words.
4. **Reuse.** It becomes a named technique with a recipe (API rebuild when Premiere exposes it, otherwise a verified replay) and anchor rules. It's used in the next generation, and asked about again only in a new situation.

### Questions while it edits
Generation works through the song in order. When a step is below the confidence threshold, it **sends the question to the phone and carries on** with everything that doesn't depend on the answer, so nothing is blocked. Each question shows:
- the frame or clip;
- what it would do and why;
- the alternatives.

When the answer arrives, the remaining work is applied. Nothing uncertain is ever applied without an answer. Answers go to the memory layer, so the same question isn't asked twice.

### See it on the phone: real Premiere previews with options (added 2026-12-09)
When StyleCut is unsure how to repeat something, it doesn't ask in words alone. It **builds the moment in Premiere and shows it**:
1. **Build the options.** For the uncertain moment (a few seconds around it), StyleCut makes 2–3 versions in a scratch sequence, one per reading: for example "flash on the snare" / "flash on the word 'up'" / "flash on your clap". It uses the real effects, text and masks. Scratch sequences never touch your master or the reference, and are removed once answered.
2. **Show it next to your master.** Premiere exports small previews; the existing exporter and `shrink_preview` already do this live on 27.0. The phone shows **"What you did"** (that moment of your master) next to each option, with the same switch as the existing Strict/Adaptive compare screen.
3. **Answer however suits you:**
   - pick an option;
   - "None of these", plus a typed or dictated tip ("the flash should hit on the 'hey', and shorter");
   - "Do it like this every time", which turns the answer into a rule.
4. **Tips become fixes you can see.** The AI reads your tip together with the facts (hits, words, moves) and proposes the concrete change, for example "move to 1:02.41 (the word 'hey'), shorten 6 → 3 frames". StyleCut builds that version and sends it back. Nothing goes into the real sequence until you pick it.
5. **Remembered.** The chosen option and your tip go into the memory layer with their evidence, so the next song doesn't ask again.

It runs alongside generation, so questions build up on the phone while StyleCut keeps working, and you can answer away from the computer. Premiere has to stay open on the Mac for previews to be built. Each short preview takes seconds to export. The existing pieces this builds on:
- the phone's compare screen (`compare`);
- watch and approve with a note (`watch_edit`);
- clips cut around each decision (`decision_previews`).

Step 6 of the revised order ("questions during generation") now includes these previews.

### Revised order
| Step | What |
|---|---|
| 1 | **Done 2026-12-09.** Hits and better beats: `backend/stylecut/rhythm.py`, results in VALIDATION_RESULTS.md "Beats and drum hits". |
| 2 | **Done 2026-12-09.** Anchors in the Decision Record + rule finding + phone questions (`anchors.py`, `anchorQuestions.js`) |
| 3 | **Done 2026-12-09.** Placement by anchor (exact offset kept) + keyframe time-warp (`timeWarp`, `generator.js warpOffset`) |
| 4 | **Done 2026-12-09.** Word timing from the vocal stem (`lyrics.refine_words`) + Claude's word proposal asked on the phone (`word_questions`) |
| 5 | **Started 2026-12-09** on Claude Sonnet 5.5: reads the anchor facts and tips, proposes with citations (`read_anchors`, `choose_words`). Not yet: reading frames. |
| 6 | **Partly done 2026-12-09.** Questions go to the phone right after planning, never blocking; each shows What you did next to each reading. Previews are rough cuts from the source files (real footage and cuts, no effects), not yet Premiere-made. Tips are kept (`Tips.jsonl`) and given to Claude; rebuilding a preview from a tip is not done. |
| 7 | Movement anchors (Apple Vision in the Bridge) |
| 8 | **Several people**: detection, identity across takes, per-person treatment |
| 9 | **New tricks**: notice → understand → ask → reuse |

## Sources
- Beat This! vs madmom: speed, memory and accuracy notes: https://github.com/shanikn/Chords_Recognizer/pull/4 · https://github.com/thecrateapp/crate/pull/395 · https://arxiv.org/pdf/2605.12287
- Beat-tracking benchmark disagreement: https://arxiv.org/pdf/2611.11137
- Source separation in 2026 (htdemucs vs BS-RoFormer): https://aistemsplitter.org/blog/htdemucs-vs-bs-roformer-vs-spleeter-2026-benchmark · https://github.com/openmirlab/bs-roformer-infer · https://arxiv.org/pdf/2609.04224
- Lyric alignment tools: https://github.com/mikezzb/lyrics-sync · https://github.com/wickeddoc/syncalong · https://arxiv.org/pdf/2606.18466
- Edit transfer and beat-matching research: https://arxiv.org/pdf/2105.06988 · https://arxiv.org/pdf/2303.01884 · https://arxiv.org/pdf/2609.12769
- Premiere UXP API changes and known issues: https://developer.adobe.com/premiere-pro/uxp/changelog · https://forums.creativeclouddeveloper.com/t/premiere-26-3-api-updates/12009
