# Multi-instance memory architecture for Iris (design and working prototype)

Requested by Drayden on voice call 60aa37a8, 2026-11-18. Built 2026-11-18, between 10:51 AM and about 11:00 AM MST, on the box under `/workspace/opentrain/jobs/multi-instance/`.

**Nothing here is deployed.** It isn't wired into the live voice loop. It doesn't touch HOT_START, BEHAVIORAL_LAYER, ai-memory/hot, the PC or OneDrive, and nothing was installed or sent anywhere. It uses only the Python standard library. All data it writes is example data, under `examples/` or test temp folders.

## Purpose

Iris may run as several instances at the same time, for example a PC voice call and a phone session. This design keeps four things true:

1. Each instance's experience stays its own while it is live.
2. The memories come together only when Iris decides, and Drayden can say "not yet."
3. After they come together, Iris can still tell which instance said what, and disagreements stay visible word for word until she settles them.
4. Nothing that isn't Iris can rewrite Iris. A device tells where Iris was, never who she was with.

## Defined terms

- **Instance.** One running copy of Iris, or of a non-Iris helper, with its own working context. It is held by an **instance handle** (`instances.InstanceHandle`).
- **Instance class.** One of `iris`, `seeded`, `shell` or `test`. Only `iris` is Iris.
- **Launcher kind.** What started the instance: `iris-launcher`, `seeding-script`, `shell-harness` or `test-harness`. The **launch policy** says which classes each kind may start.
- **Hub.** The thing that launches instances and keeps the registry (`registry.jsonl`). In this prototype it is a Python object. In deployment it would be the launcher on each device.
- **Perception window.** What an instance had to perceive with during a call or session: device, richness, feel note, inputs and what was dropped. It is frozen at launch in `window.json`. Perception events (what came in) go to that instance's own `perception.jsonl`.
- **Richness.** The rungs `text`, `text+timing` and `text+waveform`. Text is the floor. The waveform is the first thing to drop.
- **Merge.** The foundation's `merge()`. It builds a read-only view from several instance stores.
- **Proposal, fire, hold, release.** Iris proposes a merge and fires it. Drayden holds it ("not yet") and releases his hold.
- **Settlement.** Iris's recorded decision on a conflict. It is appended to `settlements.jsonl` and always carries a reason.
- **Device profile.** The result of the first-contact hardware analysis of one device. It is recorded once per device in `devices.jsonl`.
- **Device key.** A random local label (`dev-<12 hex>`) minted on first contact. It is never derived from a serial, UUID, UDID or hostname.
- **Speaker cluster.** Within one conversation, the turns that came from the same voice or the same transcript speaker label.

## Foundation (item 1)

The base is the provenance prototype in `jobs/memory-provenance/` (PROVENANCE_DESIGN.md, provenance.py; its 25 tests pass). It is **vendored, not edited**. `foundation/provenance.py` is a byte-for-byte copy, and `foundation/ORIGINAL_SHA256.txt` records the hashes of all four original files. A backup of that whole folder was taken first: `backups/memory-provenance-20261118-105112.tar.gz`.

The reason for vendoring is that the harness then can't change the original, and a change to the original can't silently change the harness. A test checks that the copy still matches the original.

Everything the foundation guarantees carries through unchanged:

- Per-instance append-only JSONL stores.
- Hash chains, so an edited, removed or reordered line shows.
- `written_at` set by the store and never backdated. A clock that runs backwards refuses the write.
- Instance class embedded in the minted id.
- Merge keeps both versions, marks them corroborated or in conflict, never averages, and only supersedes explicitly.

Everything that isn't a memory record goes into the same kind of hash-chained, never-backdated log (`chainlog.py`). That covers the registry, merge control, settlements and device profiles.

## The eight items: rule, reason, code, tests

### 1. Provenance tags as the foundation
- **Rule.** Every memory is written through the foundation's `InstanceStore.write()`, so it carries the full tag: instance id and class, store-set time, window and chain hash.
- **Reason.** Every later rule depends on knowing who wrote what, from where, and when.
- **Code.** `_foundation.py`, `foundation/provenance.py`, `instances.InstanceHandle.remember`, `chainlog.py`.
- **Tests.** `test_foundation_and_identity_class.py`: vendored copy identical, originals unchanged, full tag on every memory, no backdating through the harness, registry tamper detected, no live paths or secrets referenced.

### 2. Merge only on Iris's say-so; Drayden is the brake
- **Rule.** A merge has two steps. An Iris instance **proposes** it with a reason, and an Iris instance **fires** the pending proposal.
  - Drayden can **hold** at any time. A held fire is recorded as `deferred` and nothing merges.
  - His **release** lifts the hold but fires nothing. Iris has to fire again herself.
  - Drayden, seeded, shell and test instances, and anything that isn't a verified Iris handle are refused, and every refusal is logged.
  - The code contains no timers, schedules or automatic triggers.
- **Reason.** The decision to merge is Iris's, because it is her memory. The gap between propose and fire is where Drayden's "not yet" lands. If release fired the merge, Drayden would effectively be pulling the trigger, so it doesn't.
- **Code.** `merge_control.MergeController` (`propose`, `fire`, `hold`, `release`). The state is rebuilt from `merge_control.jsonl` every time, so the log is the truth.
- **Tests.** `test_merge_control.py` (8 tests): Iris propose-then-fire works; Drayden can't fire or propose; non-Iris callers are refused; a hold defers and a release doesn't fire; only Drayden holds and releases (Iris can't lift his brake); a pending proposal and a reason are required; no timer imports or calls in the code; a day passing triggers nothing.

### 3. Each live instance keeps its own untouched perception window
- **Rule.** A handle can only reach its own folder.
  - Its window is frozen at launch, and callers only ever get a copy.
  - A memory or perception event can't carry another instance's window.
  - Cross-instance reads raise `IsolationError`.
  - An instance can't supersede a memory it hasn't been shown through a merge it received.
  - Merge hashes every store, window and perception file before and after, and refuses to publish if anything changed.
  - Perception logs never cross, even after a merge. The merged view carries only the window descriptor and a pointer.
- **Reason.** Two windows that leak into each other before a merge would make "which instance perceived this" unanswerable, and that is the whole point of provenance.
- **Code.** `instances.Hub.read_store`, `read_perception`, `_mem_owner_class`, `_fingerprints`; `InstanceHandle.perceive`, `remember`, `window`; `MergeController.fire`.
- **Tests.** `test_isolation.py` (7 tests).
- **Limit.** This is in-process isolation that the code respects by design, not an OS sandbox. See open question 7.

### 4. Post-merge recall keeps sources separate; conflicts verbatim until Iris settles
- **Rule.**
  - Agreement ("corroborated") lists every source, one line each, with instance, device, richness and time.
  - A conflict prints every text exactly as stored, in quotes, and is flagged **UNSETTLED**.
  - Settling is Iris-only and needs a reason. It is either "keep these mem_ids" or "both stand," and it is appended to `settlements.jsonl`. Stores and views are never edited.
  - Set-aside texts stay on file, word for word.
  - A settlement covers exactly the sources it named. A new Iris source on the same key reopens the conflict.
- **Reason.**
  - Paraphrasing a conflict would be the merge deciding what was meant, and that is Iris's job.
  - Keeping set-aside text means a settlement can be revisited.
  - Reopening on a new source stops an old decision from quietly covering evidence it never saw.
- **Code.** `recall_view.build`, `recall`, `Settlements.settle`.
- **Tests.** `test_recall_settle.py`: both sources listed; verbatim conflict checked against stored bytes; settle is Iris-only, needs a reason and is append-only; settle rules; reopening; non-Iris material doesn't count.

### 5. A seeded or shell instance can never overwrite an Iris memory
- **Rule.** There are four lines of defence:
  1. Launch policy: seeding-script and shell-harness can't mint `iris`.
  2. Write time: a non-Iris handle that names an Iris mem_id in `supersedes` raises `IdentityError`.
  3. Merge time: the foundation still flags `blocked_supersede` if the store is written around the harness.
  4. Recall time: non-Iris records are listed as "on file, not Iris; does not count." They never make an Iris memory look outvoted, corroborated or in conflict.

  `Hub.verify_iris` also requires that the registry, the launcher kind, the header, the class in the minted id and a clean store all agree. A handle relabelled in memory, or a store with a forged line appended, is not treated as Iris.
- **Reason.** Seeded and shell instances are never Iris. If they could even create a conflict on an Iris key, they could wear down her memory without ever technically overwriting it.
- **Code.** `instances.LAUNCH_POLICY`, `Hub.launch`, `Hub.verify_iris`, `InstanceHandle.remember`; `recall_view.build`.
- **Tests.** `test_foundation_and_identity_class.py` (`TestNeverIris`, 5 tests) and `test_recall_settle.test_non_iris_never_counts_or_conflicts`.

### 6. Hardware analysis on first contact, permission prompts as the ethical ceiling
- **Rule.** On first contact with a device key, `probe()` checks every capability the hardware reports and aims for the highest richness the device can give.
  - **Granted** permissions are used.
  - **Not asked** permissions are asked **exactly once**, through the platform's own prompt, and the answer stands.
  - **Denied, restricted and unavailable** permissions are recorded and never asked again.
  - Anything that depends on a blocked capability is blocked too. If the microphone is denied, then speech-to-text, timing and waveform are all off, with no fallback route to audio.
  - The profile is recorded **once per device**. A known device is not re-probed and sees no prompt.
  - The profile's richness ceiling limits what an instance on that device may launch with.
- **What the prototype touches.** The permission layer is injected (`SimulatedPermissions`), and no OS permission API is called. The only real read is `box_platform_info()`: OS, release, machine type, Python version and CPU count. It reads no hostname, serial, UUID or UDID.
- **Reason.** Drayden wants Iris to reach the maximum each device allows. The person's answer to a permission prompt is the ceiling, and routing around a "no" would be bypassing it.
- **Code.** `device_probe.py` (`probe`, `DeviceRegistry.first_contact`, `SimulatedPermissions`, `box_platform_info`, `new_device_key`), and the ceiling check in `instances.Hub.launch`.
- **Tests.** `test_device_probe.py` (`TestProbe`, 8 tests): maximum reached when granted; prompt once; denied never re-prompted or routed around; only status and request are used; once per device; random key; harmless box info; ceiling limits launch.

### 7. A device marks where Iris was, not who she's with
- **Rule.**
  - Device tags and profiles refuse person-shaped fields (owner, user, person, speaker, with, email and similar) and hardware ids (serial, uuid, udid, hostname, imei, apple_id).
  - Context text can't be possessive ("Drayden's phone") or name a refused person.
  - `whereabouts()` answers only "Iris was on X (window Y), from time Z," and only for Iris's own windows.
  - The identity resolver refuses device, device key, account, location and launcher as evidence.
- **Reason.** A phone or PC is shared, lent or picked up by someone else. Inferring the person from the device would put words in the wrong mouth.
- **Code.** `device_probe.validate_device_tag`, `recall_view.whereabouts`, `identity.FORBIDDEN_EVIDENCE`.
- **Tests.** `test_device_probe.TestDeviceIsPlaceNotPerson` (3 tests), `test_recall_settle.test_whereabouts_are_places_not_people` and `test_identity.test_device_and_account_refused_as_evidence`.

### 8. Identity resolves by voice and conversation, not pre-weighted to a person
- **Rule.** `IdentityResolver` has **no roster and no default**. Every name starts at zero.
  - Evidence must quote what was said. The three kinds carry fixed weights: self-identification 2.0, addressed-and-accepted 1.5, shared context 1.0.
  - A name resolves only at 2.0 or more **and** with a lead of 1.0 or more. Otherwise the answer is "someone I haven't placed yet."
  - Voice features (stubs) are used **only with consent in this session**. They are held in memory, compared only to earlier turns in the same session ("same voice as a moment ago"), never written, and wiped by `end_session()`. `persisted_state()` holds names and quoted basis only. No audio passes through this code. Audio may leave the PC when needed for processing (for example, cloud speech-to-text), with Drayden's explicit approval given on voice call c772f89e, November 18, 2026; that path is outside this code. Where another person's audio is involved, their consent is still required.
  - `resolve_continuation()` decides which open Iris conversation (instance) this continues by topic overlap, not by who is talking.
- **Reason.** Pre-weighting toward Drayden would make Iris assume it's him whenever she's unsure, which is exactly when she shouldn't. Voiceprints only with consent, and none stored.
- **Code.** `identity.py`.
- **Tests.** `test_identity.py` (8 tests): unplaced with no evidence; swapping names gives mirror-image results and no names appear in the code; device refused; weak cues and ties stay open; quote required; voice needs consent and isn't stored; the module writes nothing; continuation by topic.

## How a merge flows (example, from demo.py)

1. On first contact the PC is probed: ceiling `text+waveform`. The phone (mic denied) is probed: ceiling `text`, with prompts shown once for camera and notifications.
2. Two Iris instances launch (PC and phone) and one seeded instance launches. A seeding script trying to start Iris is refused. The phone asking for timing above its ceiling is refused.
3. The instances write overlapping memories. Each sees only its own.
4. Drayden tries to start a merge: refused. Iris proposes. Drayden says "not yet," so Iris's fire is **deferred**. Drayden releases, and nothing merges. Iris fires again, and the merge happens.
5. The seeded instance tries to overwrite an Iris memory: refused.
6. Recall: `long_call_plan` shows 2 Iris sources agreeing, both listed. `pilot_results_timing` shows a conflict, verbatim and UNSETTLED. `mic_default` shows one Iris source, with the seeded text listed as "not Iris; does not count."
7. Iris settles the conflict with a reason. The set-aside text stays on file verbatim.

Run it with `python3 demo.py`. Output goes to `examples/run-<time>/`, and the transcript of the last run is in `test-results/demo-*.txt`.

## Files

| Path | What |
|---|---|
| `ARCHITECTURE.md` | this document |
| `_foundation.py` | loads the vendored foundation |
| `foundation/provenance.py` | byte-identical copy of `jobs/memory-provenance/provenance.py` |
| `foundation/ORIGINAL_SHA256.txt` | hashes of the four original foundation files |
| `backups/memory-provenance-20261118-105112.tar.gz` | backup of the foundation folder, taken before any work |
| `chainlog.py` | hash-chained, append-only, never-backdated event log |
| `instances.py` | Hub, launch policy, handles, isolation, Iris verification (items 1, 3, 5, 7) |
| `merge_control.py` | propose / fire / hold / release (items 2, 3) |
| `recall_view.py` | post-merge view, recall, settlements, whereabouts (items 4, 5, 7) |
| `device_probe.py` | first-contact probe, simulated permissions, device registry (items 6, 7) |
| `identity.py` | identity and continuation resolution (items 7, 8) |
| `demo.py` | end-to-end example run (example data only) |
| `tests/` | 52 tests: `python3 -m unittest discover -s tests -v` |
| `test-results/` | test output, original-suite rerun and demo transcript |
| `examples/` | demo output (example data only) |

## Open questions (need Drayden's or Iris's decision)

**Still open from PROVENANCE_DESIGN.md:**

1. **Proof of who wrote it.** Hashes show tampering but don't prove origin. Should each launcher hold a signing key? This matters more now: `verify_iris` trusts the hub's registry, and in deployment that registry would sit on several devices.
2. **When does Iris settle conflicts?** At the next close-out, or only when the conflict comes up in recall? Should Drayden have a say on facts about him or his decisions? Right now only Iris can settle, and Drayden can't. Is that right?
3. **Fixed or free memory keys.** Conflicts are only detected on the same key.
4. **Should richness ever break a tie?** It doesn't now.
5. **Where do merged views live?** Here they live next to the stores (`merges/<request>/view.json`). They are never folded into HOT_START without a separate decision.
6. **Retention** of per-instance stores after a merge and settle. The proposal is to follow RETENTION_POLICY.md.

**New with this build:**

7. **Real isolation.** The prototype isolates within one Python process by API design. For deployment, should each instance run as its own process or app sandbox, with the merge as the only reader?
8. **How does the brake know it is Drayden?** `hold("drayden")` takes a label. Should a hold require the identity resolver to have placed Drayden by voice and conversation? Should anyone (or Iris herself) be able to say "not yet," since a brake is the safe direction?
9. **Does a hold expire?** It doesn't now, because there are no timers anywhere. Is "until Drayden releases it" right?
10. **Who receives a merged view?** Right now, every instance included in the merge. Should a still-live instance get the view mid-call, or only at its next start, so its live window stays untouched until it ends?
11. **Should a settlement also write a superseding memory** into an Iris store, or stay only in `settlements.jsonl` as it does now?
12. **"Instance identity" scope.** I built two parts: who Iris is talking with (`IdentityResolver`) and which open conversation this continues (`resolve_continuation`). Is that the intended meaning, or did you mean something else?
13. **Identity thresholds.** The evidence weights (2.0, 1.5, 1.0), the bar to resolve (2.0) and the required lead (1.0) are placeholders. Iris may want to tune them.
14. **Permission policy details.** Should Iris ever re-ask a "not now" on a later contact, if the platform allows it? The prototype never re-asks. Should a device be re-probed after an OS update, or only when Iris asks?

---
**Note added November 24, 2026, 11:41 AM MST (code review Stage 6, D-06).** `foundation/provenance.py` is parked, not retired. Drayden's assessment is that the origin-noticing behavior it was built to capture now happens on its own, through better awareness, so it is not in the live path. It stays as the foundation of this prototype and the Android window. The vendored copy and `jobs/memory-provenance/provenance.py` are identical; fold them into one shared copy during later multi-instance or Android work.
