# Movement analysis and learned techniques (2026-12-12)

Two additions:

- **Movements.** StyleCut now sees how the performer moves, so an edit the creator timed to a gesture lands on the same gesture in a new take.
- **Learned techniques.** StyleCut now learns *where* the creator uses each technique, so it can reuse that technique in songs with a different shape.

Neither one gives StyleCut creative control. Every value, step and rule comes from the creator's own master, and anything the master can't settle becomes a question on the phone.

## 1. Movement and performance analysis

### Options weighed

| Option | Runs | Cost | What it gives | Decision |
|---|---|---|---|---|
| **Apple Vision** (body pose with 19 joints, hand pose with 21 joints × 2, face landmarks) | On the Mac, using the Neural Engine | Free | Joint positions at 15 fps. A 30 s take takes about 18 s | **Used.** `apple/StyleCutKit/Sources/stylecut-vision` (CLI; JSON to stdout) |
| MediaPipe (pose, hands, face mesh) | Local | Free, but needs a model download (needs your OK) | About what Vision gives, plus a denser face | Not needed: Vision already covers it |
| OpenCV frame difference | Local | Free | Only "something moved sharply" | **Fallback** when the Vision tool isn't built |
| Claude / other vision AI on frames | Cloud | Paid per frame. Frames leave the Mac | Labels such as "she points at the camera" | Not used. The actions needed are geometric, and local pose finds them more precisely and frame-accurately |

### What is detected (`backend/stylecut/movement.py`)

Each movement is measured against that take's own baseline:

- **Arms and hands:** a sharp stop (accent), a clap, pointing (with its direction, including "at the camera"), hands up or a hand up, a wave.
- **Hand shape:** open hand, fist, two fingers.
- **Turning:** a body turn, turning around, turning to the camera, a head turn, a nod.
- **Distance and height:** stepping toward or away from the camera, a jump, a drop.
- **Face:** mouth open, smile, brows up, eyes closed.

These were checked against real frames of Full Test (dance, Close T1). The hands up at 14.6 s, the point at 4.6 s, the nod at 11.2 s and the accent at 3.2 s are all correct.

Results are cached in `Metadata/Movement/<takeId>.json` and re-measured when the file or VERSION changes. In song time, every movement also says what it **reacts to**: a drum hit or a sung word shortly before it.

### How it connects to editing

There is a new anchor type, `move`, in `anchors.py`:

- An edit with nothing musical under it, but on a movement, is anchored to that movement with the creator's exact offset (for example "1 frame after a clap").
- In a new take, the same movement is looked for near the edit's place. A related movement is accepted, with a note: "used both hands up instead".
- If the movement isn't there, the edit falls back to the music, with a note. A movement is never made up.
- When a beat and a movement happen together, the master decides which one wins: `anchorRules[kind].moves`, either `free_only` or `always`. If the master can't tell, the phone asks: "When a beat and one of your moves happen together, which do your cuts follow?"
- Keyframes inside a clip (a zoom punch timed to a clap) follow the matching movement in the new take, through the clip's time warp (`move_warp`).

## 2. Learning techniques so they transfer (`backend/stylecut/transfer.py`)

### What the system had before

Recordings were already turned into recipes: API changes, built-in Bridge actions, and replayable UI steps, each with a target clip and a check. The blueprint copied the master clip by clip into each new song. Impacts (`impacts.py`) were the only technique with a learned *placement rule* ("on a bar start, every N bars"), and it was written by hand. Every other technique was replayed where it had been, or not at all.

### What it does now

For every technique in the master, StyleCut builds four things:

- **Template:** the creator's exact values. Types are effect chains, layer chains, keyframed parameters (keyframes stored in beats from the start, or in seconds from a movement), speed, and recorded UI recipes.
- **Examples:** each moment it was used, with the facts at that moment: section, first beat of a section, bar start, bar in the phrase, beat, drum hit, line or word start, movement, camera setup, cut, start or end of the edit. Copies stacked at the same moment count once.
- **Rule:** the fewest facts (at most two) that every example shares and that best separate the examples from all the places where the creator did *not* use it. The rule shows its evidence, for example "used at 3 of the 3 places in your master that are on a bar start", and the creator's rate ("every 2nd").
- **Relationships:** a technique that always comes a fixed time after another one is part of it ("0.27 s after the swoosh"), and goes wherever that one goes.

On the short2 master, without being told, it finds the impact structure:

- the root layer on every bar start;
- a second hit 0.27 s later;
- lens bends, mirror moves and scale moves inside them.

That is the same rule impacts.py was written to follow.

### Who decides

- A rule the master shows clearly (2 or more uses, and every place that fits has it) is used in new songs of the same production, at the creator's rate, with the creator's values. The plan says why at each placement ("your rule: …").
- Anything less becomes a phone question: "Use Black & White on the Close setup in new songs?" The answers are **Yes, there**, **Only where my master has it** or **Don't reuse it**. Answers are kept when the master is learned again.
- A rule is never "anywhere": a technique with no pattern is not reused.
- Graphic and text layers are learned, but they are placed by the existing impact and lyric builders, so nothing is placed twice.
- Speed changes only go on b-roll, so lip sync is never broken.
- **Library:** every learned technique is filed in `~/StyleCut/Library/Techniques` with where it came from. Other productions only use the ones the creator approved.

### Files and jobs

- `Metadata/LearnedTechniques.json` is written with the Decision Record.
- Jobs: `learn_techniques`, `set_technique_answer`, `analyze_movement`.
- Phone questions: `replication_questions`, with topic `technique` or `anchor_moves`. The panel sends them in `anchorQuestions.js`.

### Not covered yet

- Recipes (UI-only steps) transfer only when the recording tied them to a clip. Steps on no clip stay with the master.
- A new song gets a technique only on footage clips that are already in its plan. A technique never creates a new clip.
- Rules use at most two facts. "Every chorus, but only on the close angle, and only after a clap" would need three.
