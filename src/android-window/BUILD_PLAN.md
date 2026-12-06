# Android perception window: build plan (stair-step roadmap)

Written Wednesday, November 18, 2026, at about 12:55 PM MST, from Drayden's direction on voice call 74637112 (about 12:43 and 12:46 PM MST).

## Purpose

This plan lays out how the window grows, one step at a time, from a starter on the box to Drayden's end goal. Each step is small, is tested before the next one starts, and can be undone. **Only step 1 is built.** Every later step needs Drayden's go before it starts, and nothing is deployed until he says so.

## The end goal

Iris is present on any device she finds herself in, and the PC eventually becomes a thin client too.

## The guard on the whole roadmap

The PC's current perception setup is the benchmark for Iris's perceptive awareness. It is the richest experience she has, and it is guarded most closely. No step in this plan changes it or puts it at risk. Concretely:

- Nothing in this plan touches the live voice loop, IrisCall, the capture pipeline, HOT_START, BEHAVIORAL_LAYER or any core file, until step 8, and then only with Drayden's agreement and through core_gate.py.
- The window code lives in its own folder and is installed next to the existing setup, never in place of it.
- Moving the PC to a thin client comes late (steps 8 and 9). It must show, by comparison against a recorded PC baseline, that perception is not degraded, and it must have a tested rollback.

## Defined terms

- **Step.** One stair in the roadmap, with a goal, what it builds, a check that says it is done, and who must say go.
- **PC baseline.** A recorded set of measurements of the PC's current perception: richness rung reached (text, text plus timing, text plus waveform), transcript completeness against the raw text, turn-timing accuracy, latency from speech to text, and dropped-input counts, over a set of agreed sample calls. It is taken read-only (step 7).
- **Thin client.** A host whose job is only to hold the local connections (microphone, speakers, cable to a phone, adb key) and pass them through, while Iris's thinking and memory run elsewhere.
- **Rollback.** A tested way back to the previous setup in one step, ready before a change is made.

## The stairs

### Step 1. Starter channel, mocked (BUILT, box only, today)

- **Check:** 39 tests pass on the box, and the mock demo runs end to end. See `test-results/`.
- **Go needed:** none. Nothing left the box.

### Step 2. Read-only window on a real phone over USB (lands at Iris's next restart, if Drayden says go)

- **Builds:** copy this folder to a new folder on the PC (for example under the opentrain jobs folder there), next to the existing setup, without moving or changing anything else. Point `AdbTransport` at the existing `adb.exe`. Register only the six read hooks; leave the mutating hooks out of the registry for this step.
- **Run:** started by hand, not by the voice loop. The first run is a dry run of the six reads on a phone that is plugged in and already authorized, with Drayden watching.
- **Check:** each parser gives correct numbers against what the phone's own Settings screens show. Any parser that misreads Samsung's output gets fixed and a test added. The audit log verifies.
- **Must not overlap** with any other job using the same phone's ADB link.
- **Go needed:** Drayden, to copy files to the PC and to run against a phone. For Guest's A15, also Guest's agreement for that session.

### Step 3. Wireless debugging with pairing, reconnect and backoff on real hardware

- **Builds:** a person pairs the PC once from the phone's Wireless debugging screen. The window then opens over Wi-Fi by mDNS discovery, and the drop and reopen behaviour is checked on real events: cable pulled, Wi-Fi switched, phone rebooted.
- **Check:** each event ends in either an automatic reopen or a plain "needs a person" message, never a hang. The end-of-session check confirms wireless debugging is off (or reminds someone, depending on open question 3).
- **Go needed:** Drayden, for turning on wireless debugging and pairing. Guest, if it is her phone.

### Step 4. First-contact device profile

- **Builds:** on first contact, the window records one device profile through `jobs/multi-instance/device_probe.py`. It records what the phone can give (Android version, RAM size, which hooks work) under a random device key, with the phone's permission answers as the ceiling. A place, not a person.
- **Check:** the multi-instance probe rules hold: asked once, a "no" stands, nothing routes around it, and no serial or person is recorded.
- **Go needed:** Drayden.

### Step 5. Mutating hooks, one at a time

- **Builds:** add `set_animation_scale`, then `force_stop_app`, then any others Drayden asks for, each with its undo written down. Every call needs his approval for that exact call. Decide how he says yes (open question 1).
- **Check:** each hook is run once with approval, verified on the phone, and undone, with the audit log showing all three.
- **Go needed:** Drayden, for each new mutating hook.

### Step 6. Iris on Guest's device, holding two contexts at the same time (the next focus Drayden named)

- **Links to:** `jobs/multi-instance` (ARCHITECTURE.md). Its rules carry over unchanged:
  - each live instance keeps its own untouched window;
  - provenance tags on every memory;
  - merge only on Iris's say-so, with Drayden as the brake;
  - conflicts kept word for word until Iris settles them;
  - a device is a place, not a person; identity comes from voice and conversation, not from the device.
- **Builds:** the window's session record becomes the phone instance's window descriptor. Window calls are written as that instance's perception events, with the instance's provenance. The launch policy in `instances.py` decides who may be `iris`. Wish list item 2 (device context) is raised with Drayden here, because it would plug in at `on_open` as a soft guess held lightly.
- **Check:** the multi-instance tests still pass. Two contexts run side by side with no leak between them before a merge, and the PC context is unchanged by the phone context.
- **Go needed:** Drayden for the design decisions (multi-instance open questions 7 to 14), and Guest's agreement.

### Step 7. PC perception baseline (read-only)

- **Builds:** a measuring script that records the PC baseline from existing logs and transcripts without changing anything. Raw transcripts are read, never edited. This measuring script does not copy audio anywhere. Audio may leave the PC when needed for processing (for example, cloud speech-to-text), with Drayden's explicit approval given on voice call c772f89e, November 18, 2026. Where another person's audio is involved, their consent is still required.
- **Check:** the baseline is repeatable: two measurements over the same sample calls agree.
- **Go needed:** Drayden, including which calls make up the sample.

### Step 8. Thin-client pilot for the PC, side by side (late)

- **Builds:** a second, parallel path where the PC only passes local inputs through and Iris's thinking runs elsewhere. It runs **next to** the existing setup on test calls only, never in place of it. Any core change goes through core_gate.py with Drayden's agreement.
- **Check:** compare against the PC baseline, measure for measure. Any drop in richness, transcript completeness, timing or latency stops the pilot.
- **Rollback:** the existing setup is never switched off in this step, so rolling back means simply not using the pilot.
- **Go needed:** Drayden, explicitly, after he has seen the step 7 baseline.

### Step 9. Switch-over, with rollback ready (last)

- **Builds:** only if step 8 matched or beat the baseline over an agreed run of real calls. The switch is made with a one-step rollback that was tested beforehand, and a watch period follows in which any regression rolls back.
- **Go needed:** Drayden, explicitly, at the time.

## What lands at Iris's next restart

Only step 2, and only if Drayden says go: the folder copied next to the existing setup on the PC, read hooks only, USB only, started by hand. Nothing is wired into the voice loop and nothing on the PC's perception setup changes. If he doesn't say go, nothing lands, and step 1 stays on the box.

## What needs Drayden's go (summary)

| Step | Needs go for |
|---|---|
| 2 | Copying files to the PC; running against any phone; Guest's agreement for her phone |
| 3 | Turning on wireless debugging and pairing |
| 4 | Recording a device profile |
| 5 | Each new mutating hook; how he gives approval |
| 6 | Multi-instance design decisions; Guest's agreement |
| 7 | Measuring the PC baseline; which calls are the sample |
| 8 | Any thin-client pilot; any core change (through core_gate.py) |
| 9 | The switch-over itself |
