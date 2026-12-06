# Capture apps

**Code:** `src/capture-apps/, src/audio-cortex/owned-apps/windows/, tools/pc-staging/`

* `capture-apps/grokbot-call-capture/` - Windows call capture: detects a call, captures and transcribes locally, local recall helper, autostart scripts.
* `capture-apps/voice-monitor/` - box-side read-only monitor of call files and live relays; flags calls that were heard but never saved; writes the live capture other subsystems tail.
* `audio-cortex/owned-apps/windows/` - IrisCapture desktop app and installer.
* `tools/pc-staging/` - PC files staged for owner-approved installation.

See also: [overview](overview.md), [decisions](../decisions/README.md).
