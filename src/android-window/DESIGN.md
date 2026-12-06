# Android perception window: design (step 1 of the roadmap, starter only)

Requested by Drayden on voice call 74637112, Wednesday, November 18, 2026, at about 12:43 PM MST. Written on the box under `/workspace/opentrain/jobs/android-window/` between about 12:44 and 12:55 PM MST.

**Nothing here is deployed.** No code from this folder has run on any phone or on the PC. The real ADB transport is written but has never been executed against a device; its tests use a fake runner, so adb is never started. Nothing is wired into the live voice loop. No core file was changed, no existing file was edited, and Guest's A15 was not touched. The code uses only the Python standard library.

## Purpose

Iris lives on the PC (and on the box). She should be able to look at, and with permission act on, an Android phone without living on it. This design gives her a **window**: a channel that can be opened at any time, carries commands to the phone and brings results back, and closes without leaving anything running on the phone. It is the first step toward the end goal Drayden set at the end of the call: Iris present on any device she finds herself in, with the PC eventually becoming a thin client too. That goal is laid out step by step in BUILD_PLAN.md. This document covers only the first step and explains how it is built to carry the later ones.

## Defined terms

- **Window.** The whole arrangement: a channel, the hooks it may carry, the approvals for changes, and the audit log. In code, `window.Window`.
- **Channel.** The live link from a controller host to the phone's own debugging service (adbd). It is open or it is not. It is not a program on the phone.
- **Controller host.** The computer that runs the window code and the adb client. Today that would be Drayden's PC. Later it could be the box or another host (see Portability).
- **adbd.** Android's built-in debugging service. It is part of the operating system and is started by it. We install nothing on the phone.
- **Endpoint.** One way to reach the phone: `usb` (cable) or `wifi` (wireless debugging).
- **Hook.** One named, reviewed command the channel may carry, with strict argument checks and a parser that turns raw output into a small result. Hooks are how Iris acts; she never runs free-form commands.
- **Tier.** A hook is either **read** (only looks) or **mutate** (changes something on the phone).
- **Approval.** A single-use yes from Drayden for one exact mutating call.
- **Envelope.** The JSON wrapper for one request and its result.
- **Provenance.** Who asked: the instance id, instance class (`iris`, `seeded`, `shell` or `test`), place label of the host, and launcher. Same classes as `jobs/multi-instance`.
- **Device key.** A random local label (`dev-<12 hex>`) for the phone. It is never derived from a serial or any hardware id, and it says nothing about who owns the phone.
- **Session record.** The small JSON state that lets a window continue on another host: session id, next sequence number, device key, place label and last readings.
- **Audit log.** An append-only, hash-chained record of every channel event and every hook call, allowed or refused.

## Components

| Component | File | What it does |
|---|---|---|
| Protocol | `android_window/protocol.py` | Request and result envelopes, validation, refusal of anything credential-shaped. |
| Transports | `android_window/transport.py` | `MockTransport` (a simulated phone for tests) and `AdbTransport` (the real adb client wrapper, written but not run). |
| Hook registry | `android_window/hooks.py` | The list of allowed hooks with their tiers, plus the list of refused capabilities. |
| Approvals | `android_window/approval.py` | Single-use, expiring approvals bound to one request, one hook and exact arguments. |
| Audit log | `android_window/audit.py` | Append-only, hash-chained JSON Lines. Never backdated. |
| Demo | `demo.py` | An end-to-end run against the mock phone only. |
| Tests | `tests/test_window.py` | 39 tests. Run `python3 -m unittest discover -s tests -v`. |

## How the channel opens, stays alive, notices a drop and reopens

**Opening.** The manager tries the endpoints in order: USB first, then wireless debugging. For each endpoint the transport reports one of five states: `device` (ready), `unauthorized` (the phone is waiting for someone to tap Allow), `offline`, `absent`, or `needs_pairing`. Ready is confirmed by a round trip of `echo __pw_ok__`. Only when that text comes back is the channel called open.

- **USB.** The adb client lists devices. If the phone shows as `offline`, the transport asks adb to reconnect once. The USB serial is held in memory only, to address the phone. It is never written to the audit log, the session record or any result.
- **Wireless debugging (Android 11 and later).** A host must be **paired** once, by a person: on the phone, Settings, Developer options, Wireless debugging, "Pair device with pairing code," then `adb pair` on the host with that code. After pairing, the host can connect without a code whenever wireless debugging is on. The phone picks a new port each time wireless debugging is turned on, so the transport finds it with adb's mDNS discovery (`adb mdns services`, service `_adb-tls-connect._tcp`) and then runs `adb connect`. The code never pairs on its own, and a pairing code is never accepted through the channel.

**Keeping alive.** Nothing runs on the phone to keep the channel alive. The manager runs the same echo check before a hook if the last good check is older than 20 seconds, and whenever the controller calls `heartbeat()`. There is no background thread or timer in this code; the controller decides when to check. (A test checks for that.)

**Noticing a drop.** A drop shows up as a failed echo check or as a transport error in the middle of a hook. Either one counts the drop, writes `channel_drop` to the audit log and starts a reopen.

**Reopening with backoff.** The manager makes up to 8 passes over the endpoints. Between passes it waits 1, 2, 4, 8, 16, 32, then 60 seconds (the cap), each varied by up to 20 percent so several controllers don't retry in lockstep. If a pass reports `unauthorized` or `needs_pairing`, it stops at once, because waiting will not help, and it sets the state to `needs_person` with a plain message that says what to tap on the phone. If all passes fail, the state is `down`, with a message to check the cable or that wireless debugging is on and on the same Wi-Fi.

**After a drop mid-call.** A read hook is retried once after a successful reopen. A mutating hook is **never** re-sent automatically, because it may already have run on the phone; the error says so and asks for the phone's state to be checked first.

## Command and result protocol

Every hook call is one JSON request envelope and one JSON result envelope.

**Request:** `v` (protocol version 1), `id` (16 random hex characters), `session`, `seq` (must be exactly the next number in the session, so replays and out-of-order requests are refused), `hook`, `args`, `timeout_s` (up to 120), `provenance`, and `approval` (mutating hooks only).

**Result:** the same `v`, `id`, `session`, `seq` and `hook`, plus `ok`, then `result` when it worked or `error` (`code` and `message`) when it didn't, the `device` key, `started_at`, `finished_at` and `duration_ms`.

**Error codes:** `bad_envelope`, `unknown_hook`, `bad_args`, `approval_required`, `approval_invalid`, `not_permitted`, `channel_down`, `timeout`, `device_error`, `parse_error`.

Example request:

```json
{"v": 1, "id": "9f2c41d07a1be3c5", "session": "47e4392064926543", "seq": 3,
 "hook": "storage", "args": {}, "timeout_s": 15,
 "provenance": {"instance_id": "inst-a1", "instance_class": "iris",
                "host": "home-office-pc", "launcher": "iris-launcher"},
 "approval": null}
```

Example result:

```json
{"v": 1, "id": "9f2c41d07a1be3c5", "session": "47e4392064926543", "seq": 3,
 "hook": "storage", "ok": true, "device": "dev-4c06e8cc9764",
 "result": {"total_gb": 106.3, "used_gb": 76.6, "free_gb": 29.8, "percent_used": 72},
 "error": null, "started_at": "2026-11-18T12:49:09.528-07:00",
 "finished_at": "2026-11-18T12:49:09.529-07:00", "duration_ms": 1}
```

(The numbers are from the mock phone. They are made up for testing and are not Guest's real readings.)

## Hook registry

The registry is the ceiling. Anything that is not a registered hook cannot be done through the window, and Iris never sends free-form shell commands.

**Read hooks** (any instance class may use them):

| Hook | Command on the phone | What comes back |
|---|---|---|
| `battery` | `dumpsys battery` | percent, charging state, what it is plugged into, temperature |
| `memory` | `cat /proc/meminfo` | total and available RAM, swap total and in use, in MB |
| `storage` | `df -k /data` | total, used and free GB, percent used |
| `foreground_app` | `dumpsys activity activities` | the package name of the app on screen, and nothing else |
| `notifications_count` | `dumpsys notification` | how many notifications, per app. Titles and text are never returned. |
| `list_packages` | `pm list packages -3`, `-s` or none | installed package names for third-party, system or all |

**Mutating hooks** (need an `iris` provenance **and** Drayden's approval for that exact call):

| Hook | Command | How to undo |
|---|---|---|
| `set_animation_scale` | `settings put global` for the three animation scales | Set the scale back to 1, the Android default. |
| `force_stop_app` | `am force-stop <package>` | Nothing to undo; the app starts again when opened. Core system packages are refused. |

**Approval rules.** An approval is issued only by `drayden`. It is bound to one request id, one hook and the exact arguments. It can be used once and expires after 5 minutes. A seeded, shell or test instance is refused a mutating hook even when an approval is attached. There are no standing approvals. Every mutating hook must state how it is undone, or it can't be registered.

**Refused capabilities.** These are deliberately absent, and the registry refuses a hook with these names: screen capture or recording, microphone, camera, notification or message text, SMS, contacts, location, simulated taps or typing, and installing apps. ADB's shell user can reach some of these without the app permission prompt a normal app would see. Following the multi-instance rule that the person's permission answer is the ceiling, the window doesn't use ADB to go around it. Adding any of them is a separate decision that needs Drayden's go and the phone owner's consent. Audio may leave the PC when needed for processing (for example, cloud speech-to-text), with Drayden's explicit approval given on voice call c772f89e, November 18, 2026; that approval does not add a microphone or audio path to this window, and no audio passes through the window. Where another person's audio is involved, their consent is still required.

## Security basics for an average person's phone

- **The ADB authorization key.** The phone trusts a controller host because a person tapped Allow for that host's key (`adbkey`, kept by the adb client on the host). Anyone holding that key file and reaching the phone can run shell commands on it. So the key stays on its host: this code never reads, copies or moves it, and a second host gets its own key and its own tap on Allow. Android forgets an authorization after 7 days without use unless "Disable adb authorization timeout" is turned on; I recommend leaving that timeout in place.
- **Wireless debugging on a LAN.** When it is on, the phone listens on the Wi-Fi network. Pairing is required and the link is encrypted (TLS), so a stranger on the same Wi-Fi can't simply connect. However, it should only be on when it is being used, and never on public or guest Wi-Fi. USB is the safer default and is tried first.
- **Debugging off when idle.** The window's design default is that wireless debugging is turned off when a working session ends. Android also turns it off by itself on reboot and when the phone changes Wi-Fi networks. USB debugging can stay on for a phone that is only ever plugged into a trusted PC, but turning it off when not needed is safer. Whether the window should turn wireless debugging off by itself is open question 3.
- **Audit log.** Every channel event and every hook call, allowed or refused, is one hash-chained line. Editing, removing or reordering a line is detected, and a damaged log refuses to open. The log never holds raw device output, the USB serial, or anything credential-shaped, and it is never backdated.
- **No credentials through the channel.** Any envelope, or any audit entry, with a field named like a password, PIN, one-time code, pairing code, token, private key, cookie, SSN, account or card number is refused. When a step needs a password or a code, a person types it on the phone itself.
- **Strict arguments.** `adb shell` hands its arguments to the phone's command shell, so the transport refuses any argument with characters outside a small safe set and quotes the rest. Hooks also check their own arguments (for example, package names must look like package names).

## Android limits (honest)

- **Wireless debugging turns itself off** on reboot and when the phone changes networks, and it is easy to switch off by accident. After that a person has to turn it back on in Developer options. If the phone was paired before, no new code is needed.
- **Pairing needs Android 11 or later** and a person at the phone. The older `adb tcpip 5555` method needs USB first, is unencrypted, and also resets on reboot, so it isn't used.
- **The first authorization needs a person.** No code can tap Allow for the user, and none should.
- **What ADB can't do without root:** read other apps' private data, change protected system files, keep anything running after a reboot, read encrypted storage, or grant itself higher powers. It can read system state (`dumpsys`, `/proc`), list and stop apps, change many settings, uninstall apps for the current user, and simulate input. The registry uses only a small, read-mostly part of that.
- **Samsung specifics to check.** Recent One UI versions have **Auto Blocker**, which can block commands over USB when it is on. Whether it is on for the A15 and whether it affects this needs checking with Drayden (open question 5). Samsung's own memory management doesn't affect adbd.
- **Battery and Wi-Fi power saving** can drop an idle wireless link. The window treats that as an ordinary drop and reopens.
- **The output formats** of `dumpsys` differ between Android versions and makers. The parsers handle the known forms (for example `topResumedActivity` and `mResumedActivity`), but each needs checking against the real A15 in step 2.

## Why this beats a foreground service

A foreground service is an app process that stays running on the phone with a permanent notification. On a 4 GB phone like the A15, Android and Samsung's memory manager can still kill it under pressure. Samsung's battery optimization, or a person swiping apps away, can also put it to sleep. It also uses memory and battery all the time, on a phone that is already short of both, and it has to be installed, granted permissions and kept updated.

The window has **nothing resident on the phone**. adbd is part of Android itself, it is not an app, and it is not in the list of apps the memory manager evicts. When the window isn't in use, it costs the phone nothing. A failure is just a closed channel, which the manager notices and reopens, rather than a dead service that has to restart itself. What it gives up: it can only act while a channel is open, and it needs a controller host within reach of the phone (cable or same network). It can't react to things on the phone by itself while the channel is closed. That is the correct trade under requirement 1, but it is a real limit.

## Portability: making more of Iris movable, less tied to the PC hardware

The goal is that more of Iris's presence travels with the window and less depends on the PC. What this step already does, and what is honestly out of reach for now:

1. **The controller is host-agnostic.** The window code is plain Python with no PC-specific paths. It runs on the box today (the tests prove that). Any host with Python, the adb client and a way to reach the phone could run it.
3. **Session context rides along.** The session record holds the last battery, memory and storage readings with their times, so a new host starts with the last-known state instead of cold. Item 2 on the wish list (device context) would plug in at the `on_open` hook point. It is empty and not built.
4. **Wireless debugging frees the cable.** Once a host is paired, any time wireless debugging is on, the window can open from that host over Wi-Fi with no cable.
5. **What does not move, on purpose:** the ADB authorization. Each host has its own key, and the phone must be told to trust each host by a person. Copying a key from one host to another would get around the person's Allow, so the design doesn't do it.

**Honest limits of portability:**

- The box is in the cloud. It can't reach a phone on the home Wi-Fi or a USB cable directly. For the box to be a controller, it would need a path into the home network, such as a private network overlay or a relay on a home machine. Each of those is a new exposure that needs Drayden's decision (open question 6), and none is built.
- "The PC as a thin client" (late in the roadmap) means the PC would still be the thing physically near the phone. Its job would shrink to holding the cable and the adb key while the thinking moves elsewhere. That only makes sense once the PC's perception is proven not to be degraded (see BUILD_PLAN.md, steps 8 and 9).
- The phone's own microphone, camera and screen are not part of this window. Audio may leave the PC when needed for processing (for example, cloud speech-to-text), with Drayden's explicit approval given on voice call c772f89e, November 18, 2026; that approval does not add a microphone or audio path to this window.

## Alignment with the multi-instance architecture

- **A device is a place, not a person.** The device key is random and never derived from a serial. The place label in the session (`android-phone`) describes a place. Nothing in the window records who owns or is using the phone. The window doesn't use the device to guess who is talking.
- **Provenance tags.** Every request carries the asking instance's id, class, host label and launcher, and every audit line records them. Only `iris` may mutate. The window does not decide who may launch as `iris`; that is the launch policy in `jobs/multi-instance/instances.py`, which a later step would connect (BUILD_PLAN step 6).
- **First-contact probe, one simulated prompt per permission.** The window's equivalent of the permission ceiling is the registry plus the refused list. A real first-contact profile for the phone (step 4) would reuse `device_probe.probe()` with the phone's own prompts as the ceiling, so a "no" stands and nothing routes around it.
- **No seeded or shell instance can act as Iris.** No file here is named for or claims to be an Iris instance. The test instances in tests and the demo are class `test`, and seeded and shell instances are refused all mutating hooks.

## Open questions for Drayden

1. **How does Drayden say yes to a mutating hook?** On a call, in chat, or with a button? The code only records and checks the yes; it doesn't define how the yes is asked for.
2. **Read hooks without asking:** is it right that any instance class, including test and shell, may run read hooks? Or should reads also be limited to Iris?
3. **Turning debugging off when idle.** Should the window turn wireless debugging off itself at the end of a session (a safe-direction change, but still a change), or only remind someone to?
4. **Which hooks next?** Candidates: top processes by CPU, per-app battery use, per-app storage, and a list of apps that run at startup. All are read-only.
5. **Samsung Auto Blocker** on the A15: is it on? If it blocks USB commands, do we leave it on and use wireless debugging only while Guest is present, or does Drayden decide to turn it off for sessions?
6. **The box as a controller.** Is a path from the box into the home network acceptable at all, and if so, which kind? Until that is decided, the PC is the only controller that can reach a phone.
7. **Whose consent for a phone that isn't Drayden's.** Guest gave permission for today's diagnosis. Is that standing consent for a window, or should each session be agreed with her?
8. **Device context (wish list item 2).** When it is built, does it plug in at `on_open` as a soft guess held lightly, as the wish list suggests?

## Files

| Path | What |
|---|---|
| `DESIGN.md` | this document |
| `BUILD_PLAN.md` | the stair-step roadmap |
| `android_window/__init__.py` | package marker and version |
| `android_window/protocol.py` | envelopes and validation |
| `android_window/transport.py` | mock and real ADB transports |
| `android_window/channel.py` | channel manager |
| `android_window/hooks.py` | hook registry and refused capabilities |
| `android_window/approval.py` | per-call approvals |
| `android_window/audit.py` | append-only audit log |
| `android_window/window.py` | the window and session portability |
| `demo.py` | mock-only example run |
| `tests/test_window.py` | 39 tests |
| `test-results/` | test and demo output |
| `examples/` | demo output (mock data only) |
