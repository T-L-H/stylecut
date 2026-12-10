# Vision model options for the Footage check (research, 2026-12-09)

This page compares vision models for StyleCut's footage review. **Nothing has been bought, installed or built yet.** You choose the model.

**How sure each number is:**
- **Official**: read on the provider's own page today.
- **Third-party**: from review sites; check before relying on it.
- **Estimate**: my own calculation from the assumptions below.

One disclosure: I am a Claude model, made by Anthropic. That is a reason to settle the choice with a blind test on your own takes (the last section) rather than on my opinion.

## 1. What StyleCut has today and where a vision model fits

- `backend/stylecut/footage.py` measures each take 4 times a second with OpenCV: focus, exposure, blur, shake, face position. It produces timestamped findings, each with numbers as evidence, and labels each one technical or suggestion. It is advice only and learns only from your answers.
- `backend/stylecut/reasoning.py` already has a pluggable model layer, configured in `.backend/ai.json`:
  - `none`
  - `ollama`, which is local only and refuses any address that isn't this Mac
  - `anthropic`, which needs an explicit opt-in before anything leaves the Mac

  Today it only sends text. A vision model would add a `look(frames, context)` call to the same layer, so switching models is a config change.
- The phone's Footage check screen already shows a finding with its clip and records Useful / Not an issue. Vision observations can travel the same way. They would gain a "strength" kind, so good moments show up and not only problems.

**This Mac** (it limits the local options):
- Apple M4, 16 GB memory.
- macOS 15.0.
- **24 GB of free disk space (the disk is 98% full).**

## 2. Three kinds of "vision"

| Kind | What it is | Examples | Its role in StyleCut |
|---|---|---|---|
| **1. Genuine visual understanding** | Looks at an image, reasons about it and answers in free text: composition, expression, gesture, what's distracting, how two shots differ. | Claude (Opus, Sonnet, Haiku 5.5), Gemini (3.8 Flash, 3.5 Flash-Lite, 3.1 Pro, 4), GPT-6.x, Twelve Labs Pegasus. Local models such as Qwen3.5 / Qwen3-VL and Gemma 4 also do this, but less deeply. | The "creative assistant" part you asked for. |
| **2. Classification and detection** | Fixed outputs with no reasoning: is there a face and where, body pose, a saliency map, an aesthetics score, an image embedding. | OpenCV (in use today), Apple Vision (faces, landmarks, body and hand pose, saliency, aesthetics score on macOS 15+), CLIP / SigLIP embeddings, YOLO detectors. | Cheap local preprocessing: find the moments worth showing a kind-1 model, and give it hard evidence. It can't explain why a moment is good. |
| **3a. Takes a video directly** | You upload the file; the provider picks the frames itself. | Gemini: reads the whole file at 1 frame per second by default, plus the audio (official). Twelve Labs: uploads and indexes the whole video. Qwen3-VL and Gemma 4 accept video locally. | It hears the mic audio and sees motion. But the whole video leaves the Mac, and StyleCut doesn't control which moments get looked at. |
| **3b. Takes frames only** | You extract still images and send them. | Claude (official: images only, up to 600 per request), GPT-6.x (their docs list only text and image input). | StyleCut picks the frames: a steady sample plus bursts around interesting moments. Only small stills leave the Mac. |

"Video directly" usually still means sampling about 1 frame per second, so it isn't a fundamentally deeper look. Movement within a moment can be shown to a frames-only model as a burst of 3 to 4 frames.

## 3. The candidates

Footage cost assumes this sampling per minute of footage:
- 1 frame every 2 seconds, plus about 5 bursts of 3 frames around the moments the local checks flag. That's about 45 frames.
- Frames are 432x768 px (a vertical take scaled down). For Claude that's 448 visual tokens per frame (official formula: one token per 28x28 px patch).
- About 3,000 tokens of instructions and OpenCV measurements in, about 2,000 tokens out.

Gemini is costed on the video route instead: 258 tokens per second of video plus 25 per second of audio (official).

| Option | Runs | Price per 1M tokens, in / out | Cost per minute of footage (estimate) | Strengths | Weaknesses |
|---|---|---|---|---|---|
| **Claude Sonnet 5.5** | Cloud | $2 / $10 (official) | about $0.07; about $0.035 with the Batch API (half price, results within hours) | Strong reading of composition, expression and details in stills; reliable structured output; already wired into reasoning.py | Frames only; no audio; your face leaves the Mac as stills |
| Claude Opus 5.5 | Cloud | $4 / $20 (official) | about $0.17 (it thinks more, so more output) | The deepest Claude reasoning, for example comparing many angles at once | About 2.5 times Sonnet's cost; likely more than frame-reading needs |
| Claude Haiku 5.5 | Cloud | $0.10 / $0.50 (official) | about $0.003 | Very cheap; good for a first pass that picks frames for a bigger model | Likely more generic observations; untested on this task |
| **Gemini 3.8 Flash** | Cloud | $0.75 / $3.75, **doubling to $1.50 / $7.50 on Jan 1, 2027** (official) | about $0.023 now, about $0.045 from January | Takes the video directly, motion and audio included; cheap | The whole take is uploaded; less control over which moments it sees. **Its free tier uses your content to improve Google's products (official), so it must only be used on the paid tier.** |
| Gemini 3.5 Flash-Lite | Cloud | $0.30 / $2.50 (official) | about $0.011 | Cheaper still; also takes video | Weaker reasoning than Flash |
| GPT-6.2 Sol / GPT-6 Luna | Cloud | $2 / $10 and $0.10 / $0.50 (OpenAI docs; how images are tokenized isn't listed) | about $0.07 and about $0.003, if images cost about the same as Claude's | Comparable to Sonnet and Haiku | Frames only; StyleCut has no OpenAI integration yet |
| Twelve Labs Pegasus | Cloud, video-only service | $0.0292 per minute of video plus $0.0075 per 1,000 output tokens (their own listing; a price change is announced for Jan 4, 2027) | about $0.045 | Built for video search and description | Uploads and stores whole videos; more of a search tool than a critique tool |
| **Qwen3.5-9B or Gemma 4 12B** (via MLX or Ollama) | **Local** | Free; about 6–7.5 GB download at 4-bit (third-party) | $0 | Nothing leaves the Mac; no ongoing cost; takes images and video | On a 16 GB M4: my estimate is **3–5 minutes of processing per minute of footage**, and Premiere should be closed while it runs. Noticeably more generic and less reliable judgment than the cloud models. Needs 6–8 GB of your remaining 24 GB of disk. |
| Qwen3.5-4B or Gemma 4 E4B | Local | Free; 5–6.5 GB memory (third-party) | $0 | About twice as fast as the 9B models | Weaker again; best used for picking frames, not for critique |
| Apple Foundation Models (image input) | Local | Free | $0 | Apple's own on-device model, no download | Takes images only from **macOS 27** (this Mac runs 15.0); a small model |
| Apple Vision + OpenCV (kind 2) | Local | Free | $0 | Already on the Mac: aesthetics score, faces, pose, saliency | Detection only: no explanations, no creative reading |

**What a run would cost, per model** (estimates; results are cached, so running again on unchanged takes is free):

| Production | Footage | Haiku 5.5 | Gemini 3.8 Flash (2026 / 2027) | Sonnet 5.5 (normal / batch) | Opus 5.5 | Local 9B |
|---|---|---|---|---|---|---|
| iPhone_Test_4 (7 clips, measured) | 3.2 min | $0.01 | $0.07 / $0.14 | $0.21 / $0.11 | $0.54 | about 10–16 min |
| Typical: 4 songs x 3 angles x 2 takes x 3.5 min | 84 min | $0.25 | $1.90 / $3.80 | $5.50 / $2.80 | $14 | about 4–7 h |
| Large: 8 songs x 4 angles x 3 takes x 3.5 min | 336 min | $1.00 | $7.70 / $15 | $22 / $11 | $57 | about 17–28 h |

Newer Gemini, GPT-6, Haiku 5.5, Gemma 4 and Qwen3.5 models came out after my training. I have no trustworthy independent quality measurements for them on this kind of task, and some review sites I read mention model names I couldn't verify. **The prices above are solid. Quality claims beyond "frontier cloud model is better than a small local one" are not.**

## 4. Privacy

- **Cloud models:** frames of your face and your room leave the Mac.
  - With frames, these are about 45 small stills per minute. With Gemini's video route or Twelve Labs, it's the whole take.
  - Gemini's free tier uses your content to improve Google's products (stated on its pricing page), so only its paid tier is acceptable.
  - Anthropic's and OpenAI's API terms say API data isn't used for training by default. How long each provider keeps data differs; check their current terms before you choose.
- **Local models:** nothing leaves the Mac.
- **Either way:** StyleCut keeps the opt-in it already has. A cloud provider is used only when you turn it on, and the panel says so before every run.

## 5. Recommended architecture (whichever model you pick)

1. **Choose moments locally, for free.** Use OpenCV (existing) plus Apple Vision's aesthetics score, face and body pose and saliency. Sample 1 frame every 2 seconds, plus 3-frame bursts where the pose, the movement, the face or the aesthetics score jumps, or where an OpenCV finding sits. This step is "sample intelligently"; nothing leaves the Mac.
2. **Look at each take.** Send one request per take with its frames, each labelled with its timestamp, plus the OpenCV measurements as context. The model returns a structured list. Each observation has:
   - the take, the time and a reference to its frame;
   - its kind: strength, problem or difference;
   - **observed** ("the face is in shadow on the left") versus **interpretation** ("this reads as an intense moment");
   - the visible evidence behind it;
   - a confidence level: low, medium or high.

   Anything without a valid frame reference or time is dropped, as reasoning.py already does for uncited claims. The instructions say outright that conventions such as the rule of thirds or headroom are not rules, and that a technically flawed shot can be the best one.
3. **Compare across a song.** One request with a few representative frames from each angle and take: what each angle offers that the others don't, which ones complement each other, and which moments are unique. Relative judgments like these are more reliable than asking whether a single frame is "good".
4. **Merge into the existing Footage check.** Each observation keeps its frame and a 2-second clip. Where it says the same thing as an OpenCV finding, they're shown together, so the numbers back up the words. On the phone it's the same screen with the same Useful / Not an issue answers, plus the "strength" findings.
5. **Learn only from your answers.** This reuses footage_feedback. Your past answers go into later requests as context ("the creator marked loose headroom as not an issue 4 times"). Nothing is ever hidden, rejected or changed in a take or in Premiere, and the existing test that Production.json is never changed is extended to cover this.
6. **Cost and time stay visible.** Before a run, the panel shows an estimate (for example "84 min of footage · about $5.50 · about 10 min"). Afterwards it shows the real tokens, cost and time from the provider's usage data. Results are cached per take (file size, date, sampling version, model, prompt version). Large productions go one song at a time, and there's an optional batch mode at half price.

## 6. My recommendation

- **Architecture:** extract frames rather than upload video. You keep control of what leaves the Mac, uploads stay small, and StyleCut chooses the moments.
- **Default cloud model: Claude Sonnet 5.5.** It reads stills well, it's mid-priced (about $5 for a typical production, about $3 in batch), and it plugs into the existing integration. Opus doesn't seem worth 2.5 times the cost for this job. Haiku 5.5 is worth testing as a cheap first pass.
- **Main alternative to test: Gemini 3.8 Flash (paid tier).** It costs less and sees motion and hears audio, but the whole take is uploaded and the price doubles in January.
- **Local:** worth adding later as a "private mode". On this particular Mac (16 GB, 24 GB free disk), I'd expect it to be slow and noticeably more generic. Apple Vision's aesthetics, pose and saliency signals are free and local, and they belong in step 1 whatever you choose.

**How to decide: a blind test on your own takes.**
1. Run 3 or 4 candidates on iPhone_Test_4 (about 3 minutes of footage). Total cloud cost is under $1: Sonnet about $0.21, Gemini about $0.07, Haiku about $0.01, and optionally Opus about $0.54.
2. Show their observations mixed together on the phone, without model names, and answer Useful / Not useful.
3. The model with the most "useful" answers wins.

What you'd need to do first:
- Create the API accounts. For Claude, `ant auth login` or an API key; for Gemini, a paid-tier API key. I can't create accounts for you.
- For the local option, approve a 6–8 GB model download and free up some disk space.

Sources:
- Claude vision limits and token formula: https://platform.claude.com/docs/en/build-with-claude/vision
- Gemini pricing (and free-tier data use): https://aistudio.google.com/docs/pricing
- OpenAI models and prices: https://developers.openai.com/api/docs/models
- Twelve Labs pricing: https://www.twelvelabs.io/llms-full.txt
- Local model sizes and speeds (third-party): https://github.com/Incept5/gemma4-benchmark, https://llmcheck.net/blog/best-local-vision-model-mac/, https://tinyweights.dev/posts/best-local-vision-language-models-2026/
- Apple Vision aesthetics score: https://developer.apple.com/documentation/vision/generating-thumbnails-from-videos
- Apple Foundation Models image input (macOS 27): https://developer.apple.com/documentation/foundationmodels/analyzing-images-with-multimodal-prompting

## 7. Side-by-side on real takes (2026-12-09, no money spent)

**Method:** the 5 non-calibration takes of iPhone_Test_4 (2 songs, 2 angles each, one second take). From each, one frame every 2 s (216x384 px, 16–17 frames per take) was read by Claude Opus 5.5, the model running this session. Its observations were compared with the 15 OpenCV findings already on the phone. Every OpenCV finding was checked against the frames.

**The OpenCV findings, checked against the frames:**

| Verdict | Count | Findings |
|---|---|---|
| Correct | 7 | All 4 motion-blur findings (arm blur during fast moves); "face hard to make out" for both turn-arounds (back to camera at 0:08 and 0:12); loose headroom in movinoug take 2 at 0:21 (the performer stepped back) |
| Partly right | 4 | Three "face hard to make out" ranges where the face is visible but tilted down or in profile for only part of the range; one where the face is plainly visible at 0:14 |
| **Wrong** | **4** | Both loose-headroom findings on "back to u" Angle 2, and both "every angle is a medium shot" suggestions |

**Why the 4 are wrong:** on both Angle 2 takes (a floor-level shot looking up), OpenCV's face detector locked onto the **round ceiling light**: in 103 of 146 and 117 of 137 samples. The light is a fixed 58 px box at the same spot in every frame, and Angle 2's "face height 9.1 %" in both songs is the size of the light.

This also hid real problems on that angle:
- The performer leaving the frame at 0:04 was never flagged.
- The backlight check never ran on the real face.

This is a bug in the current local checks, and it can be fixed for free: reject a "face" that never moves, or use Apple Vision's face and body detection.

**What the vision model saw that OpenCV can't express:**
- **Angles:**
  - Angle 1 is an eye-level front shot from about the knees up, in a lived-in room.
  - Angle 2 is an extreme low angle from the floor, the performer looming against the ceiling: dramatic, and very different.
  - The two complement each other well. That is the opposite of OpenCV's "same shot size".
- **Distractions:**
  - Every Angle 1 take has clutter in the lower left (a lamp, a chair piled with things, boxes). It's the same in all 3 takes, so it's fixable before the next shoot, or by cropping.
  - In Angle 2 the ceiling light sits right behind or above the head (movinoug Angle 2 at 0:02, 0:04, 0:12, 0:14, 0:22), making a bright spot on the hair.
  - The lower third of Angle 2 is mostly legs.
- **Choreography versus problem:** the turn-arounds showing the "53" on the back of the jersey (back to u Angle 1 at 0:08, movinoug take 2 at 0:12) and the hands over the face (movinoug take 1 at 0:14) look like deliberate moves, not faults.
- **Strong moments** (interpretation):
  - back to u Angle 1, 0:22 and 0:28: palms open beside a front-facing face; clean cut points.
  - movinoug take 1, 0:02 and 0:16: smiling with hands up; the most joyful moments.
  - movinoug Angle 2, 0:26: one hand reaching to the lens; the most dynamic frame of that angle.
  - back to u Angle 2, 0:12: a raised hand toward the lens.
  - movinoug take 2, 0:30: steps toward the camera; a natural push-in ending.
- **How takes differ:** movinoug take 1 keeps eye contact more and has the hands-over-face moment. Take 2 has the only turn-around, plus a 0:18–0:22 stretch looking down at the arm while standing farther back.

**Limits of this test:**
- It was Opus 5.5, a strong model. Sonnet 5.5 or Gemini Flash need to be checked; Haiku-class models will be weaker.
- It saw stills 2 s apart: no audio, no rhythm, no lip sync.
- "Strong moment" is taste, which is why such observations are labelled as interpretation.

**Verdict:**
- A vision model makes a clear, visible difference on the creative side: angles, distractions, light placement, deliberate moves, best moments, take differences. OpenCV cannot produce any of these.
- It adds little for blur and exposure numbers, where OpenCV is free and precise.
- A third of the current technical problems (4 wrong of 15) are better fixed locally first, for free.
- Money isn't the main cost: this production would be about $0.20 with Sonnet 5.5 (estimate). The trade-offs are uploading frames and setting up an account.
