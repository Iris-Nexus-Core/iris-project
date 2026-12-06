# Android

**Code:** `src/android-window/, src/android-text-uplink/, src/audio-cortex/owned-apps/android/`

* `android-window/` - a reviewed command window to a phone over adb: named hooks (read or mutate), single-use approval for each mutating call, hash-chained audit log, random device key. Real transport written, exercised only with a fake runner; not deployed.
* `android-text-uplink/` - text-only phone -> PC relay -> box path (2026-11-19), with recovery scripts that redact tunnel hosts.
* `audio-cortex/owned-apps/android/` - Kotlin capture app that streams framed features to the box ingest with an expiring ticket.

See also: [overview](overview.md), [decisions](../decisions/README.md).
