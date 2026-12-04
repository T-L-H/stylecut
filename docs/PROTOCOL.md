# StyleCut Protocols (v1)

Three links, all local:

```
 iPhone (Remote) ──TLS-PSK over Wi-Fi, Bonjour──▶ Mac (Bridge) ──files──▶ Production folder
                                                       │ launches              ▲   ▲
                                                       ▼                       │   │
                                              Python backend ◀──HTTP/file queue── Premiere panel (UXP)
```

## 1. iPhone ⇄ Bridge transfer protocol

### Discovery
- Bridge advertises `_stylecut._tcp` (Network framework `NWListener.service`), TXT: `v=1`, `id=<bridgeId>`, `name=<Mac name>`.
- iPhone browses with `NWBrowser(for: .bonjour(type: "_stylecut._tcp", domain: nil))`.
- Info.plist (iOS): `NSLocalNetworkUsageDescription`, `NSBonjourServices = ["_stylecut._tcp"]`.

### Pairing (once per device)
1. Bridge → "Pair iPhone" shows a QR code: `stylecut://pair?v=1&bridge=<bridgeId>&secret=<base64url 32 random bytes>&host=<name>`.
2. iPhone scans it with its own camera view (`AVCaptureMetadataOutput`, `.qr`). The 256-bit secret never
   travels over the network and cannot be brute-forced like a short PIN.
3. Both store `secret` in the Keychain keyed by `bridgeId` (Mac also stores the `deviceId` the phone presents).
4. Fallback when the camera is unavailable: an 8-word code (base32 of the same secret) can be typed.
5. Bridge can revoke a device (deletes its key) from Devices.

### Transport security
- `NWParameters(tls:)` with TLS 1.2 PSK cipher suite `TLS_PSK_WITH_AES_128_GCM_SHA256` (the pattern used in
  Apple's "Building a custom peer-to-peer protocol" sample): `sec_protocol_options_add_pre_shared_key`
  with the identity = `deviceId` and key = `HKDF-SHA256(secret, salt: bridgeId, info: "stylecut-psk-v1")`.
- Unpaired devices cannot complete the handshake; nothing is sent in clear.

### Framing
`NWProtocolFramer` with an 8-byte header: `type: UInt32` (big-endian), `length: UInt32`, then payload.
Control messages carry UTF-8 JSON; `chunk` carries binary.

| type | name | direction | payload |
|---|---|---|---|
| 1 | `hello` | both | `{protocolVersion:1, deviceId, appVersion, role:"remote"|"bridge"}` |
| 2 | `manifest` | phone→mac | full `ProductionManifest` (schema) |
| 3 | `manifestAck` | mac→phone | `{productionId, merged:true, assetsKnown:[assetId…]}` |
| 4 | `offer` | phone→mac | `{transferId, assetId, productionId, sha256, byteSize, chunkSize, originalFilename, take?:Take}` |
| 5 | `offerReply` | mac→phone | `{transferId, status:"accept"|"duplicate"|"reject", haveChunks:[int], reason?}` |
| 6 | `chunk` | phone→mac | binary: `transferId(16 bytes UUID) · index:UInt32 · bytes` |
| 7 | `chunkAck` | mac→phone | `{transferId, index}` (sent every 16 chunks and at the end) |
| 8 | `complete` | phone→mac | `{transferId}` |
| 9 | `verified` | mac→phone | `{transferId, ok:Bool, sha256, relativePath?, error?}` |
| 10 | `error` | both | `{code, message, transferId?}` |
| 11 | `ping`/`pong` | both | `{}` keep-alive every 10 s |
| 12 | `reviewList` | mac→phone | `{items:[ReviewItem]}` open questions, newest first (panel `context` stripped) |
| 13 | `reviewMediaRequest` | phone→mac | `{itemId, name}` — `name` must be the item's `image` or `video` |
| 14 | `reviewMedia` | mac→phone | binary: `UInt16 headerLen · JSON {itemId,name} · file bytes` |
| 15 | `reviewAnswer` | phone→mac | `ReviewAnswer {itemId, choice, point?, note?, answeredAt, deviceId}` |
| 16 | `reviewAnswerAck` | mac→phone | `{itemId, ok, reason?}` |

### Transfer rules
- `chunkSize` default 4 MiB. The phone computes SHA-256 of the file before offering (streaming).
- Bridge writes to `<production>/.incoming/<transferId>.partial` + `<transferId>.json` (received-chunk bitmap).
  On reconnect the `offerReply.haveChunks` lets the phone send only missing chunks (**resume**).
- On `complete`: Bridge hashes the partial file; **only if it matches** it moves the file to the destination
  derived from IDs (`Songs/<Song>/<Angle>/…`, `Shared/<category>/…`), sets `relativePath`, `sha256`,
  `byteSize`, `transferState:"verified"`, probes media metadata, and replies `verified{ok:true}`.
  On mismatch: delete the partial, reply `verified{ok:false}`; the phone retries (max 3) then marks `failed`.
- **Duplicate detection:** if an asset with the same `sha256` already exists, reply `duplicate`.
- The phone **never deletes** anything automatically. Camera Roll copies remain until the user deletes them.
- Transfers are queued on disk on the phone (`TransferJob` records) and survive app restarts.
  iOS suspends sockets in the background; the queue resumes when the app is foregrounded (optionally via
  `BGProcessingTask`).

### Manifest merge (Bridge is the only writer of `Production.json` on the Mac)
- Structural fields (songs, angles, takes, names, order, notes, preferred/rejected status, sync metadata
  captured on the device) come from the phone.
- Mac-owned fields are preserved: `relativePath`, `sha256`, `byteSize`, `transferState`, `video`, `audio`,
  `premiereProjectItemIds`, `sync.measured/applied*/decision/manualOffsetSec`, `referenceStatus`,
  `replicationStatus`, music fields (`durationSec`, `bpm`).
- Entities missing from the phone's manifest are never deleted on the Mac; they move to `detached`.

### AirDrop fallback
The phone can export a package `Name.stylecutpkg` (a zip, stored, no compression):
```
manifest.json            # ProductionManifest
media/<assetId>.<ext>    # one file per exported asset
```
Bridge → "Import Package…" (or drop on its window) merges the manifest, verifies each file's SHA-256
against the manifest, and files it exactly like a network transfer. Without a manifest, files go to
`Unassigned/` and the Bridge asks the user to assign song/angle per file.

## 2. Panel ⇄ Backend

HTTP/JSON on `127.0.0.1:47820`, bearer token from `~/StyleCut/.backend/server.json` (mode 0600).
Fallback: file queue `~/StyleCut/.backend/queue/inbox/<jobId>.json` → `outbox/<jobId>.json`.

| Endpoint | Purpose |
|---|---|
| `GET /health` | liveness (no auth) |
| `GET /jobs/types` | list job types |
| `POST /jobs {type, params}` → `{jobId}` | submit |
| `GET /jobs/<id>` | `{state: queued|running|succeeded|failed|cancelled, progress 0..1, result|error}` |
| `POST /jobs/<id>/cancel` | cooperative cancel |

Job types: `probe_media`, `hash_file`, `analyze_music`, `correct_music`, `sync_take`, `analyze_session`,
`analyze_reference`, `update_technique`, `plan_generation`, `record_generation`
(see `backend/stylecut/workflows.py` for params).

## 3. Bridge → Panel notifications

UXP cannot run native background watchers. The panel polls `Production.json`'s modification time
(`fs.lstat`) every 5 s while open and reloads when it changes; new verified media then shows up in
Import. The Bridge never edits the Premiere project.

## 4. Phone review loop (Premiere asks, the iPhone answers)

Plain files under `<Bridge root>/.backend/review/` so the UXP panel and the Bridge can both use them:

- `items/<itemId>.json` — written by the panel (`premiere/src/review.js` `ask`): `{itemId, kind, title, detail,
  sequenceName, image?, video?, options?, context, state:"open", createdAt}`. `kind` is `confirm` (approve / reject /
  skip), `tap_subject` (point / skip), `choose` (`option:<x>` / skip), `watch_edit` (approve / changes + note), `review_decisions` or `compare` (below).
  The panel later sets `state` to `handled` (+ `outcome`) or `withdrawn`.
- `media/<name>` — frames and previews the item names. The Bridge saves Program Monitor frames here itself when an
  Object Mask fails or needs a look (`frame-<requestId>.jpg`, `mask-<requestId>.jpg`).
- `answers/<itemId>.json` — written once by the Bridge (`ReviewStore.record`), which refuses unknown, closed or
  already answered items and answers the kind does not accept; a `point` must be inside 0…1 (top-left origin, of the
  item's image).

The Bridge rereads `items/` every 2 s and sends `reviewList` to every paired, connected phone when it changes; the
phone fetches media it lacks and shows a local notification for new items. The panel polls `answers/` every 5 s
(when idle) and acts: a tapped point re-runs the Object Mask with `clickNorm` (the point in the calibrated monitor
view) and asks a new `confirm` with the mask picture; approve / reject / skip are recorded as the item's outcome.
Reference sequences are never touched by an answer.

**Watch and approve** (`watch_edit`, panel `src/approval.js`): the panel exports a small H.264 preview of a generated
sequence with Premiere's own encoder (`EncoderManager.exportSequence`, "immediately", preset
`IngestPresets/Proxy/02_H.264 MP4.epr` of Premiere 27.0) to `media/preview-<itemId>.mp4`, then writes the item
(`video` = that file, `context.for = "watch_edit"`). The phone plays it. `approve` → the panel exports the sequence
with `IngestPresets/Transcode/Match Source - H.264 High Bitrate.epr` to `<production>/Exports/<sequence name>.mp4`
(never overwrites: " (2)"…; never a reference sequence); `changes` (note required) → the note is appended to
`review/feedback.jsonl` and nothing in Premiere changes.

**Preview files** (all kinds above): Premiere exports with Match Source (the edit's own shape; its small H.264 preset
is a fixed 1280x720 and stretches vertical edits) to `<name>-full-<ms>.mp4`; the backend job `shrink_preview`
writes the phone copy `<name>.mp4` (long side 1280, shape kept) and deletes the full file. An export counts as finished
when `media_ready` (ffprobe) can read it; Premiere 27.0 pauses while writing and sends no render events.

**What I learned** (`review_decisions`, panel `src/decisionReview.js`): the master is exported once as a preview to
`media/master-<recordId>.mp4` (export only reads it) and, when a generated song exists, that song to
`media/song-<sequenceId>.mp4`. The backend job `decision_previews` cuts a short clip around each decision (1.5 s
before to 2.5 s after, 640 px high, shared per moment: `dec-m<t×10>.mp4` in the master, `dec-t<t×10>.mp4` in the
song). The item carries `entries: [{id, kind, title, context?, video?, targetVideo?, targetLabel?, approved?, hint?}]` and
`mediaNames` (every clip the phone may fetch). The phone answers `choice:"save"` with `verdicts: {decisionId: bool}`
(non-empty, only ids from `entries`) or `skip`. The panel runs `approve_decision` for each verdict (true = my style,
false = not my style), closes the item, and asks a new item with the entries still open. `hint` is set when the same
pattern was marked in another production and the user chose "Use everywhere" for it (backend `preferences.py`); it
is information only, never an answer.

**Strict or Adaptive?** (`compare`, panel `src/modeCompare.js`): the item's `entries` are the previews to compare
(`{id, kind (label), title, context?, video}`); the phone shows one at a time with a switch and answers
`option:<entry id>` or `skip`. For the replication mode the backend job `mode_previews` plans one song both ways (no
plan is saved) and renders a rough cut of the same part of the song for each straight from the source files
(`backend/stylecut/draft.py`: top visible clip per moment over the song audio; effects, text, masks and transitions are
not drawn, and the item says so). Premiere is not used. The answer only sets which mode "Make N songs" uses.

**Footage check** (`footage_review`, panel `src/footageReview.js`): the backend job `review_footage` measures every
take of the production (calibration takes skipped; per-take cache in `Metadata/FootageReview/<takeId>.json`, summary in
`Metadata/FootageReview/Review.json`) and, with `mediaDir`, cuts `fr-<findingId>.mp4` (1 s either side, ≤ 8 s). The
item's `entries` are the findings (`kind` = "Category · Technical/Suggestion", `hint` = why it is listed last,
`approved` = the earlier answer). The phone answers `save` with `verdicts: {findingId: bool}` (true = useful, false =
not an issue for me) or `skip`; the panel runs `footage_feedback`, which only records the answers. Nothing about a
take, the production or Premiere changes.

## 5. Take audio tracks

StyleCut Remote takes (`.mov`) carry two audio tracks: **0 = "iPhone mic"** (the built-in microphone; the AirPods
mic is never used) and **1 = "Song"** — the app's own playback (song or calibration clicks) copied digitally from
its audio engine, placed at the reported output latency (`sync.songTrackShiftSec`). The Mac's `sync_take`
correlates track 1 with the song file and applies that offset minus the calibration part (`appliedSource:
"song_track"`); the mic correlation and the device clocks stay as checks.
