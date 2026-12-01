# StyleCut Apple apps

> **Status: written in a Linux container without a Swift toolchain — not yet compiled.**
> Expect a round of compile fixes in Xcode. The design is fixed by `../docs/PROTOCOL.md` and mirrors
> the tested Python logic in `../backend/stylecut/production.py`.

```
StyleCutKit/   Swift package shared by both apps: models (schema mirror), ProductionStore, ManifestMerge,
               wire protocol + NWProtocolFramer + TLS-PSK parameters, ChunkLedger, hashing, pairing, Organizer.
               `swift test` runs its XCTests (no device needed).
Remote/        iOS app: productions, songs/angles, angle-first matrix, recorder (AirPods playback + camera/mic,
               host-clock sync metadata), takes (preferred/reject/shared), Camera Roll, transfer client, AirDrop export.
Bridge/        macOS app: pairing QR (Keychain), Bonjour TLS-PSK listener, resumable SHA-256-verified receiver,
               production folder organisation, Production.json owner (merge), backend launcher, AirDrop import.
project.yml    XcodeGen spec → `brew install xcodegen && xcodegen` → StyleCut.xcodeproj
```

## First steps on the Mac

1. `cd apple/StyleCutKit && swift test` — fix compile errors until green.
2. `cd apple && xcodegen && open StyleCut.xcodeproj`; set your Team for signing on both targets.
3. **Audio-routing prototype on a real iPhone + AirPods (risk R1):** run StyleCut Remote, record a take with
   AirPods connected, and check: the route label says Out: AirPods / In: iPhone Microphone, the song is
   audible in the AirPods, the take's sound is the room (not the music), and `sync_take` on the Mac gives an
   offset that agrees with the device metadata.
4. Run Bridge, pair via QR, send takes, kill Wi-Fi mid-transfer, confirm resume + verification.

## Not implemented yet (tracked in docs/PLAN.md)

- Calibration routine for Bluetooth latency (spec 5.4) — sync currently relies on signal analysis + metadata.
- Background transfer continuation (`BGProcessingTask`); transfers resume when the app is foregrounded.
- Angle reference images (picker + display on the recording screen); the model field exists.
- Optional macOS screen capture during Learning Sessions (ScreenCaptureKit).
- Bridge "Unassigned" UI for packages without a manifest (files are kept in `Unassigned/`).
