# Owned apps: protocol reuse and assumptions to reconcile (task IRI-81 sibling)

Written November 27, 2026, about 6:01 PM MST (America/Phoenix), voice call 7af6abd8. Nothing in the sibling's files
(`jobs/audio-cortex/capture_source.py`, `browser_ingest.py`, `web/`, `cortex_tunnel.py`, `config/audio_cortex.json`)
was edited.

## Reused exactly (no change)
- Frame format: `capture_source.FRAME_FORMAT` (int16 LE, 16 kHz, mono, 20 ms = 320 samples).
- Wire protocol v1 from the `browser_ingest.py` docstring: `wss://<host>/ws`; `auth` text first (ticket never in
  the URL); server `ready`/`state` with `accepting`/`reason`; client `capture` / `capture_stop`; `tping`/`tpong`
  and `clock` (min-RTT of last 8); binary `<uint32 LE seq><float64 LE client epoch ms><int16 LE samples>`; close
  codes 4400/4401/4409/4410 (the apps never reconnect after 4401 or 4410).
- Tickets: `browser_ingest.mint_ticket` / `verify_ticket` / `rotate_secret` (HMAC-SHA256), imported, not copied.
- Ring, FrameFanout, Guest switch (`guest_here` in `config/thinking_box.json`, fail closed), keepalive 20/60.
- Proof: test `TestCompatWithSiblingBrowserIngest` runs the Windows app against the UNMODIFIED
  `BrowserCaptureSource` and it accepts the app's mic frames.

## Assumptions / additions the sibling should reconcile
- **A1 auth extension.** The apps add `"source": "owned_app.windows" | "owned_app.android"` and
  `"stream": "mic" | "outbound"` to the `auth` message, and `source`/`stream` to `capture`. The sibling server
  ignores unknown keys, so this is backward compatible.
- **A2 outbound as a second connection.** The outbound tap is its own WebSocket with `stream: "outbound"`. The
  sibling's server allows ONE connection per ingest (4409 busy / 4410 replaced), so pointing an outbound link at
  `browser_ingest.py` would collide with the mic link. That is why the Windows default is
  `outbound_same_ingest: true` only against `owned_app_ingest.py`, which keeps one connection per (source, stream).
- **A3 separate ingest and port.** `owned-apps/box/owned_app_ingest.py` listens on 127.0.0.1:18798 (fan-out, mic
  only, 18799 when `route_to_recognizer`). Option: fold its routing into `browser_ingest.py` later and drop 18798.
- **A4 separate secret.** `owned-apps/box/secrets/owned_app_secret.txt`, default ticket life 30 days (a resident
  app cannot re-mint every 6 h). Revoke with `owned_app_ingest.py rotate`; browser tickets are unaffected.
- **A5 selector.** `SourceSelector.set_active("owned_app")` currently raises "owned_app is not implemented", and
  `capture_source.OwnedAppCaptureSource` is a stub. The owned-app selector reads the same `active_source` plus a
  new optional block `owned_app_capture` in `config/audio_cortex.json` (absent = disabled):
  `{"enabled": false, "active_platform": "windows", "outbound_enabled": true, "listen_port": 18798,
  "route_to_recognizer": false, "fanout_port": 18799, "ticket_ttl_seconds": 2592000}`.
  Reconcile: let `set_active` accept `owned_app`, and replace the stub with
  `owned_app_ingest.OwnedAppCaptureSource.windows` / `.android` (same start/stop/status/on_frames).
- **A6 aec flag.** Native capture reports `aec: false` (WASAPI raw / AudioRecord VOICE_RECOGNITION have no echo
  cancellation). The sibling's `allow_echo_cancel_off` must stay true or the server refuses the `capture` message.
  The Android app can turn echo cancellation on (VOICE_COMMUNICATION source) and then reports `aec: true`.
- **A7 call-open signal.** Protocol v1 has no call-open message. The apps open devices when the server says
  `accepting: true`; the box decides when to accept. Optional: a `"call_open": true` key in `state` (the Windows
  app already honours it when `require_call_open` is set), or the local `CALL_OPEN` hook file on Windows.
- **A8 no Origin.** Native clients send no Origin header; `owned_app_ingest.py` refuses any request that has one
  (browsers are not served on this port).
- **A9 address.** The apps take any `https://` / `wss://` base URL in settings. No address publishing exists for
  18798; `cortex_tunnel.py` publishes 18797 only, and the sibling recorded the box's Cloudflare tunnel as BLOCKED by
  box egress on 2026-11-27. Until some route exists, neither app can reach the box from outside.

## Update 2026-11-27 about 7:00 PM MST: the PC-hosted host (task IRI-81/82 flip)
- **A9 answered.** Address publishing now exists, in the other direction: the PC host (`../pc_host.py`, port 8790) is published by a PC quick tunnel and the box pulls from `/pull`. The apps connect to the host's `/ws` (protocol v1, the `/ws` path both apps already use), not to `owned_app_ingest.py`.
- **A2 still applies** to the host: one `/ws` connection at a time, so no second outbound connection on the same host.
- **New A10 ticket scope.** The host mints its own page-scope tickets from its own secret on the PC; tickets from `owned_app_ingest.py` are not valid there. The pull ticket is a different scope (derived key) and is only for the box.
- **New A11 gate.** The host sends `accepting: true` only while the box is pulling and accepting and the PC `GUEST_HERE` file is absent; before that, apps see standby (`reason` text) and keep devices closed. No call-open message yet (A7 unchanged).
- Files edited by the flip (backups `*.backup-2026-11-27-18xx-pre-pc-hosted`): `browser_ingest.py` (ticket scope, `gate` and `pull_handler` hooks, source `pc_hosted_pull`). New: `pc_host.py`, `pc_hosted_pull.py`, `cortex_seal.py`. Nothing under `owned-apps/` code was edited.
