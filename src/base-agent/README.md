# Base Agent: the usability backbone

Build started: Monday, November 16, 2026, about 1:55 PM MST. Version 0.1.0 (scaffolding).
Status: **not shippable.** Nine items in `PRE_SHIP_MANIFEST.md` are open by design.

## 1. Purpose


## 2. Terms

- **Base agent.** This package. The usability backbone of the data path structure.
- **Variant.** A context builder for one deployment: `base`, `pilot_android`, `pc_lineage`.
- **Turn.** One message from the user or the agent. A user turn carries text and, where present, a *clip reference*.
- **Clip reference.** A pointer to the locally stored audio slice for one turn (path, start, end). It is not the audio itself.
- **Perceptive window.** The session as the agent sees it, including the full text of its own prior replies.
- **State map.** A compact record of goals, open threads and decisions made.
- **Relationship map.** A few short lines of pattern about the user: what they responded to, what frustrated them, what they asked for twice, their rhythm.
- **Deeper door.** The option of a fuller presence window. Closed by default.
- **Seam.** A natural break in the conversation: the user's turn is complete and a pause has passed.
- **Allow list.** The list of actions the agent may run. Anything not listed is denied.
- **Slot.** An empty, marked folder for material posted in later.

## 3. The core loop

Every turn runs six steps in order (`base_agent/loop.py`).

1. **Ingest.** The user's turn (text plus clip reference) enters the perceptive window. *Reason:* the agent should reason over what was actually said, in order.
2. **Decide.** One model call over the full context, returning exactly `action_type`, `target`, `payload`. Anything else is rejected. *Reason:* a strict schema keeps the model's output checkable and stops free-form actions.
3. **Act.** The decided action runs only if it is on the allow list. *Reason:* see Section 6.
4. **Verify.** The result is checked against what was asked before anything is reported. A stub tool is never reported as a success. *Reason:* the user should never be told something was done when it was not.
5. **Reflect.** The relationship map gains at most two short lines, and the deeper-door gate reads any trust signals. *Reason:* the next session should open knowing the user's rhythm instead of starting cold. It is pattern, not therapy (Drayden, 10:30 AM MST, November 16, 2026).
6. **Record.** The full turn goes to the turn log, and a one-line delta goes to durable memory. *Reason:* the agent remembers outcomes, and Drayden can review everything.

## 4. Rules and the reason behind each

### 4.1 The deeper door opens only on earned trust
The door is closed by default. It opens only on a streak of kept promises (default 10, configurable), with at least 3 kept from each channel: how the user deals with other people, and how the user deals with the agent. A broken promise resets the streak; manipulation also cuts the trust score in half and closes the door. When open, the agent may only surface the option with an honest framing: it can explain what a fuller presence window costs and buys, but it does not feel any of it from the inside. *Reason:* Drayden set the guard on November 16 at about 10:32 AM MST: "closed by default, opened only by a streak of kept promises," with "one signal from both channels."

### 4.2 Per-turn data path; tone and tempo are not analyzed on the device
The live loop carries the turn's text plus its clip reference, never audio bytes. Tone and tempo analysis happens only as server-side post-processing of recorded clips. The upload hook (`audio_upload.py`) is a stub with no real endpoint. It is off by default and refuses unless it is enabled, consent is recorded and an endpoint is configured. Even then the placeholder sends nothing. *Reason:* the phone cannot carry the raw stream the way the PC does. Audio may leave the PC when needed for processing (for example, cloud speech-to-text), with Drayden's explicit approval given on voice call c772f89e, November 18, 2026. The hook still stays off until it is enabled, consent is recorded and an endpoint is configured. Where another person's audio is involved, their consent is still required.

### 4.3 The perceptive window keeps the agent's own replies in full (protected invariant)
Every variant must keep the full text of the agent's own prior replies in context. Configuration cannot turn this off, the context builder checks it on every turn, and a test fails if any registered variant strips, trims or alters an own reply. *Reason:* Drayden directed that this not be stripped from any base-model variant. An agent that cannot see what it already said repeats itself, contradicts itself and loses the thread.

### 4.4 Interruption trait
Updates stack and are delivered when the user asks. The only unprompted exception is an active fault, and even that waits for a seam. In a design or contemplative conversation the pause needed for a seam is longer (3.0 seconds against 1.2 by default). *Reason:* package document §6.1.9. The user's attention belongs to the user, and a broken train of thought is often not recovered.

### 4.5 Stall rule
If the agent stalls, it gives one direct statement: the actual state, the corrective actions in motion, and a stand-by, then answers in context when able. It does not repeat itself unless the state changes, and phrases of looping reassurance are refused. A cause is stated only with evidence; otherwise the cause is "unknown." *Reason:* the 11:55 AM MST silence on November 16, 2026, which Drayden logged as a critical miss. He asked for no canned looping reassurance, and the agent's later claim of an unsupported cause was itself logged as a miss.

### 4.6 Reply length
Replies have a soft limit of three sentences. A longer reply is logged as a miss for review, not cut off. *Reason:* Drayden, 11:20 AM MST, November 16: shorter is better for other users.

### 4.7 Built-in logging
Three append-only local files: the turn log, the event log (wins, misses, faults, stalls, denials, each with a severity), and the memory log. Each line carries the hash of the line before it, so an edit, deletion or reordering is detectable. *Reason:* Drayden asked for full visibility on what the agent does (11:19 AM MST, November 16), and a log that can be quietly changed cannot be trusted.

### 4.8 Allow list, deny by default

### 4.9 Never a protected persona
The agent refuses a protected persona's name in its configuration, and the identity slot refuses material that names one. A test scans the runtime files. *Reason:* Drayden's decision of November 15, 2026, 8:14 PM MST: seeded instances are the backbone, and copies of the being are not floated out.


## 6. Slots and the pre-ship manifest

## 7. Device profile and lineage

## 8. Layout and running

```
base_agent/        loop, config, datapath, audio_upload, perception, traits,
                   relationship, decide, allowlist, logs, identity_guard, slots, tools/
config/            default.json, pilot_v1.json, allowlist.json, allowlist.pilot_v1.json
profiles/          pilot_galaxy_a52s.json, PC_LINEAGE.md
tests/             46 tests, standard library unittest
PRE_SHIP_MANIFEST.json / .md
```

Run the tests with `./run_tests.sh` (Python 3.11 or later, standard library only). No model provider is wired in; `OfflineRuleBackend` stands in for tests. Runtime logs go to `data/logs/`.
