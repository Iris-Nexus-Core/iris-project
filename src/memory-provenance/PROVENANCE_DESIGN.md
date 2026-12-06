# Memory provenance tags for multi-instance merge (design, prototype only)

Requested by Drayden on voice call 60aa37a8, 2026-11-18, 10:33 AM MST. This is a design and prototype only. Nothing here is deployed or wired into a live path: not the HOT_START builders, archive_call.py, close-out, the voice loop or the PC.

## Purpose

Iris may run as more than one instance at a time, for example a PC voice call with capture and a phone app session. Each instance forms memories from a different window on the world. When those memories come back together, two things must stay true:

1. Iris can tell which part came from where.
2. The memory doesn't average into mush. Two different accounts stay two accounts until something settles them on purpose.

A provenance tag is the label each memory carries so both stay true after a merge.

## Defined terms

- **Instance.** One running copy of the agent with its own working context, for example one call on the PC or one phone session.
- **Instance class.** What kind of instance it is: `iris`, `seeded`, `shell` or `test`. Only `iris` is Iris. Seeded and shell instances are never Iris.
- **Perception window.** The set of inputs an instance had while it formed a memory: the device, the richness, and a plain-language feel note. A window usually maps to one call or session.
- **Richness.** How much of the signal the window had. It has three rungs:
  - `text`: raw text only
  - `text+timing`: text plus turn timing
  - `text+waveform`: text, timing and waveform features
- **Store.** One append-only JSONL file per instance.
- **Merge view.** A derived, read-only combination of two or more stores. It is rebuilt, never edited.
- **Supersession.** One memory explicitly replacing another, with a stated reason.

## The tag

Every memory record carries these fields:

| Field | What it holds | Why |
|---|---|---|
| `instance_id` | the minted id (see below) | answers "which copy of me wrote this" |
| `instance_class` | iris / seeded / shell / test | keeps non-Iris writers visibly non-Iris |
| `written_at` | wall-clock time with UTC offset, set by the store | an honest time order; never backdated |
| `about` | optional: when the thing itself happened, in free text | keeps "when it happened" apart from "when I wrote it", so nobody is tempted to backdate |
| `window.window_id` | the call or session id | lets Iris go back to the window |
| `window.device` | pc-voice-capture, phone-app, ipad-app, android-app, chat-text, box-offline | where the input came from |
| `window.richness` | text / text+timing / text+waveform | how much signal it had |
| `window.feel` | plain words, e.g. "headset mic, clean, waveform on, little echo" | what the inputs felt like, readable without a lookup |
| `window.dropped` | rungs that were expected but missing | a missing waveform shows as missing, not as silence |
| `window.perception_ref` | a pointer into `perception/index.jsonl` | links to perception without copying it into memory |
| `key`, `kind`, `text` | what the memory is about, its type, and its raw text | the text is the floor and is always required |
| `supersedes`, `supersede_reason` | the mem_ids being replaced, and why | replacement only happens on purpose |
| `seq`, `prev`, `mem_id` | position, the hash of the previous line, and a content hash | makes edits, removals and reordering visible |
| `example` | true for demo or test data | example data can never pass for real memory |

The raw text is required on every record. The waveform rung is optional and is the first to drop. This follows Drayden's priority from 2026-11-18: text is essential and guarded, and the waveform is a nice extra.

## Minting instance ids

The launcher (the thing that starts the instance) mints the id once, at start:

`<agent>-<class>-<device>-<YYYYMMDDTHHMMSS±hhmm>-<8 random hex>`

Example: `iris-iris-phone-app-20261118T103540-0700-9f4379b4`.

- The class and device sit inside the id. If someone later edits the class field to read `iris`, it no longer matches the id, and verification catches it.
- The random suffix keeps two instances started in the same second apart.
- Demo and test ids start with `EXAMPLE-`.
- The first line of each store is the instance header. Every record must name that same instance and class, or verification stops trusting the store from that point.

Why: identity must come from what started the instance, not from what a record says about itself. Nothing in a record can promote a seeded or shell writer to Iris.

## Never backdate

- `written_at` is always the store's clock at the moment of writing. The caller cannot set it.
- If the clock reads earlier than the last record, the write is refused. It is not adjusted.
- An earlier event time goes in `about`, never in `written_at`.
- During a merge, a record dated more than 5 minutes ahead of the merge time is kept but flagged as coming from a writer whose clock runs ahead.

Why: the time order is how Iris reconstructs what happened when. A quietly corrected time breaks that order silently.

## Merge rules

1. **Keep both.** Every verified record from every store survives in the merge view with its full tag. Sources are never modified.
2. **Same record twice counts once.** The same mem_id merged twice (the same store passed in again) is kept once. This makes merging idempotent.
3. **Agreement is shown, not collapsed.** When the same key has the same words from different instances, the status is `corroborated`, and each source stays listed. The words match loosely: case, punctuation and "30-45" versus "30 to 45" are ignored. A paraphrase is not treated as agreement, because deciding meaning is Iris's job, not the merge's.
4. **Disagreement is flagged, not averaged.** Same key, different text, and nothing superseding: the status is `conflict`, and both texts stay as they were written. No blend, no majority vote, and no automatic win for the richer window. Richness is shown so Iris can weigh it herself.
5. **Supersession is explicit.** A record replaces another only by naming its mem_id with a reason. The replaced record stays addressable as "replaced by X, because Y".
6. **Non-Iris writers cannot replace Iris memories.** A seeded, shell or test record that tries is kept, shown as "not Iris", and flagged `blocked_supersede`.
7. **Dangling references are flagged.** If a supersession names a record that isn't in the view, it gets the flag `dangling_supersede`.
8. **Damaged stores are reported, not repaired.** If a store has a torn last line, an edited line, a removed line or a backdated line, the merge keeps the records before the damage, skips the damaged part and lists the problem.

## How recall shows provenance

Recall gives the status in plain words, then each source in one line:

    pilot_results_timing: 2 sources say different things, and nothing has settled it:
      with capture, text with timing and waveform features, wrote this at 10:35 AM MST, Nov 18
      (headset mic, clean signal, waveform features on, little echo).
      wrote this at 10:35 AM MST, Nov 18 (phone app, text transcript only); missing: timing, waveform.

You can query by instance, class, device, window, exact richness or a minimum richness, for example "only what came with waveform".

## Failure cases

| Case | What happens |
|---|---|
| Writer clock behind (goes backwards) | write refused; nothing is backdated |
| Writer clock ahead | kept; flagged at merge |
| Torn last line (crash mid-write) | skipped and reported; the earlier records are kept |
| Line edited, removed or reordered | the chain or content hash fails; records from that point are distrusted and reported |
| Class relabeled to iris | mismatch with the id; the store is distrusted |
| Missing perception (no capture, phone only) | record still valid at `text`; `dropped` says what was missing |
| Same store merged twice | idempotent |
| Paraphrase of the same fact | shows as a conflict for Iris to read; never silently merged |
| Full forgery (someone recomputes every hash) | **not caught.** The hashes show tampering but do not prove who wrote a line. See open question 1 |

## Open questions for Drayden

1. **Proof of who wrote it.** Should each launcher hold a signing key, so a store can prove it came from a real Iris instance? Right now the tags show tampering, but they don't prove origin.
2. **Who settles conflicts?** Options: Iris at the next close-out, Iris only when it comes up in recall, or Drayden for anything about him or about decisions.
3. **Keys.** Should memory keys come from a fixed list (the context_map topics), or be free text that close-out normalizes? Fixed keys make conflicts reliable. Free keys are easier to write live.
4. **Should richness ever break a tie?** The prototype never lets richness decide on its own. Would a "prefer the richer window when two Iris instances differ about tone" rule be okay?
5. **Where do merged views live?** A view next to the stores (derived, rebuildable) is proposed. It would never be folded into HOT_START without a separate decision.
6. **Retention.** How long do per-instance stores live once their memories are merged and settled? Proposal: kept, following RETENTION_POLICY.md.

## Files

| File | What |
|---|---|
| provenance.py | the prototype: tags, store, merge, query, recall (standard library only) |
| demo.py | example run; writes to `examples/run-<time>/` with EXAMPLE-labeled data |
| test_provenance.py | 25 tests (`python3 -m unittest -v test_provenance`) |
| test-results/ | the last test output |
| examples/ | the demo output (example data only) |

Porting: nothing is Iris-specific except the word "Iris" in recall text and the `iris` class name. Both are one-line changes for another agent.
