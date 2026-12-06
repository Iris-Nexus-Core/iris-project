# Self-heal loop (gated)

## Purpose

This loop is how Iris fixes something in her own setup without fixing it behind Drayden's back. When she finds a fault, she writes down what is wrong and the evidence, says in one or two plain sentences what she would change and why, and asks Drayden. Nothing changes until his yes is recorded. Then the change is applied with a backup taken first, checked, and logged, and it can be undone in one command. Drayden is the gate.

Agreed on voice call 8439a962, 2026-11-17 (about 12:52 PM MST).

## Where it lives

- `selfheal.py`: the command-line tool.
- `log/self_heal_loop.jsonl`: the log. One JSON event per line, never edited, hash-chained.
- `log/SELF_HEAL_LOOP.md`: the same log rendered for reading, rebuilt after every event.
- `backups/<ID>-<time>/`: the pre-apply copy of every file an entry changed, with `backups.json` (paths and sha256).
- `staging/<ID>-<name>/`: the prepared change for one entry (patched files, a candidate output, an apply and a rollback script).
- `tests/test_selfheal.py`: tests (run `python3 -m unittest discover -s tests`).

## Terms

- **Entry**: one fault and its fix, with an ID such as `SHL-001`. All events for it share the ID.
- **Diagnosis**: what is wrong, in plain words, with at least one piece of evidence (a file, a measurement, a log line).
- **Statement**: the one or two sentences Iris says to Drayden to ask for the go: what she would do and why.
- **Changeset**: a JSON file listing each live file and its staged replacement, files to back up only (because a step will rebuild them), steps to run after copying, checks to verify the result, and follow-up steps outside the box.
- **Approval**: Drayden's yes, recorded with his words, the call ID and the time.
- **Apply**: back up, copy the staged files over the live ones, run the post-apply steps.
- **Verify**: run the checks and record pass or fail.
- **Rollback**: put every backed-up file back, checked by sha256.
- **Outcome**: recorded later: was the diagnosis right, did the fix hold, how that was checked, any regressions.

## The steps

```
python3 selfheal.py propose --title ... --category ... --diagnosis ... --evidence ... [--evidence ...] \
        --statement "One or two sentences." --changeset staging/<ID>/changeset.json [--confidence 0-1] [--risk ...]
python3 selfheal.py list                     # what is waiting for Drayden, with the statement to say
python3 selfheal.py approve SHL-001 --by Drayden --quote "his words" --call-id <call> --time "<time MST>"
python3 selfheal.py decline SHL-001 --by Drayden --quote "his words" --call-id <call> --time "<time MST>"
python3 selfheal.py apply SHL-001            # refuses without a recorded approval
python3 selfheal.py verify SHL-001 [--rollback-on-fail]
python3 selfheal.py rollback SHL-001 --reason "..."
python3 selfheal.py outcome SHL-001 --diagnosis-correct yes|no|partly|unknown --fix-held yes|no|partly|unknown --held-check "..."
python3 selfheal.py show SHL-001 | stats | verify-chain | render
```

## The rules, and why each one exists

1. **Apply refuses unless Drayden's approval is recorded for this entry (exit 4).** The point of the loop is that he decides what changes in Iris's setup. A rule that only lives in a prompt can be forgotten; a check in the tool cannot.
2. **Only Drayden can approve, and the approval must carry his words, the call ID and the time.** A bare "approved" flag could be set by anyone, including Iris. His quoted words tie the yes to a moment that can be checked against the call transcript.
3. **A yes covers one attempt.** After a rollback or a failed apply, the entry needs a new yes. He agreed to a specific change at a specific time; a second try after something went wrong is a new decision.
4. **The statement must be one or two sentences, at most 60 words.** It is what Iris says out loud on a call. If the fix cannot be said that briefly, it is not yet understood well enough to ask for.
5. **The diagnosis needs at least one piece of evidence.** A fix built on a guess can make things worse; the evidence lets Drayden, or a later reader, check the reasoning.
6. **Apply refuses if a staged file, a live file or the changeset changed since the proposal (exit 5).** He said yes to what he was shown. If someone edited the live file in between, copying the staged one over it would erase that edit; if the staged file changed, he would be getting something he did not see.
7. **Every live file is backed up before it is touched, including files a post-apply step will rebuild.** A rollback is only possible if the old bytes exist, and a sha256 for each backup proves the restore is exact.
8. **If a post-apply step fails, the tool restores everything by itself (exit 6).** A half-applied change is worse than either state. Restoring the known-good state is not a new decision, so it needs no new yes.
9. **Core files are refused (exit 3) and must go through `core_gate.py`.** Iris's core identity files (listed in `ai-memory/core_files_manifest.json`) already have their own gate, which records Drayden's agreement for each change to them. Two routes to the same files would let one bypass the other. If the manifest cannot be read, every file is treated as core, so a broken manifest blocks changes instead of allowing them.
10. **The log is append-only and hash-chained; the tool refuses to act on a broken chain (exit 8).** Each event carries the hash of the one before it, so an edited or deleted line shows up in `verify-chain`. An approval that was edited into the log after the fact would otherwise look real.
11. **There is no autonomous apply.** There is no flag that skips the approval. Earning more autonomy is a later decision for Drayden, made from the outcome records below, not something the tool grants itself.

## Relation to the earlier tools

- `jobs/base-agent/self_heal_log.py` is reused, not replaced. Every apply and rollback is also recorded there with its `record` command (the before file is the backup), so the older log stays complete. Set `SELF_HEAL_LEGACY=off` to skip this (tests only).
- That older tool has `heal --apply`, which writes non-core files at Iris's discretion without asking. That conflicts with the gate agreed on 2026-11-17. Recommendation for Drayden: retire `heal --apply`, or make it call this loop. It was not changed here, because changing it was not asked for.
- `core_gate.py` stays the only route for core files: `python3 /workspace/iris/core_gate.py propose --target <file> ...`, then his approval there, then `core_gate.py apply`.

## Toward earned trust (design note only; nothing is implemented)

Each entry keeps what a later trust decision would need: `category` (kind of fault), `confidence` (Iris's own estimate, 0 to 1, when proposing; compared later with the outcome to see whether her confidence is calibrated), and, from `outcome`, `diagnosis_correct`, `fix_held`, `held_check` (how holding was checked, for example "3 close-outs"), `regressions`, and `rollback_used` (derived from the log). `selfheal.py stats` counts these per category.

A possible criterion, for Drayden to accept, change or reject later: in one category, after at least 10 closed entries, all with the diagnosis correct and the fix held over at least 3 close-outs, none rolled back and none with regressions, he could choose to let that one category be applied first and told after. Core files would never be part of this. Until he decides, every entry asks first.

## Exit codes

0 ok; 1 not found or broken chain on `verify-chain`; 2 bad input; 3 core file (use core_gate); 4 no approval; 5 something changed since the proposal; 6 post-apply failed and was rolled back; 7 verify failed; 8 the log chain is broken (nothing done).

## Environment (tests and staging)

`SELF_HEAL_LOOP_DIR` (log and backups folder), `SELF_HEAL_LEGACY` (path to self_heal_log.py, or `off`), `CORE_GATE_MANIFEST` (core manifest), plus the older tool's `SELF_HEAL_LOG`, `SELF_HEAL_MD`, `SELF_HEAL_TRACKED`.

## Notes on entries (append-only; selfheal.py has no note subcommand, so notes that are not outcomes go here)

### SHL-001, note added 2026-11-17 1:22 PM MST at close-out of voice call 8439a962 (not an outcome)
- Drayden's framing of his approval (PC log call-2026-11-17-08.txt, 1:15:46-1:15:59 PM MST, plus the inbound text of the same words): the approval "shouldn't break that chain of knowing that that was a self-healing exercise and I merely just didn't see anything wrong with it and didn't get in the way because I saw no red flags to catch." His yes counts as the gate doing its job, not as the fix being his rather than Iris's.
- His staging of the result (1:16:27-1:16:48 PM MST): initial win now; the next call start verifies it (HOT_START loads in full in one Read); the longer stability test (3 close-outs) gives further reinforcement. Iris (1:16:51): "Next call confirms the load. Three close outs prove it holds."
- Status at this note: applied 1:15:10 PM and verify PASS 1:15:12 PM (self_heal_loop.jsonl seq 3-4). First close-out rebuild after apply (8439a962): HOT_START 11,575 B raw / 12,205 rendered, under 13,000 / 13,800; that is close-out 1 of 3. Outcome not recorded yet; record it with `selfheal.py outcome SHL-001 ...` after the third close-out.

- SHL-001 next-call verification (2026-11-17 1:31 PM MST, call b06f7e52): HOT_START (built 13:22, 90 lines) was read in one Read with every line shown and nothing dropped. The initial win is confirmed. The outcome is still pending after 3 close-outs (1 of 3 done).


### SHL-001, note added 2026-11-17 1:46 PM MST at close-out of voice call b06f7e52 (not an outcome)
- Close-out 2 of 3 after apply. The next-call load check, done at the start of this call (1:31 PM MST), already confirmed HOT_START (built 13:22, 90 lines) was read in one Read with every line shown and nothing dropped. The initial win holds.
- This close-out rebuild: HOT_START 12,359 B raw / 13,010 rendered, under the 13,000 / 13,800 caps; 93 lines. That is close-out 2 of 3.
- Outcome not recorded yet; record it with `selfheal.py outcome SHL-001 ...` after the third close-out. Do not run outcome now.


### SHL-001, note added 2026-11-17 2:13 PM MST at close-out of voice call 065c1c83 (close-out 3 of 3)
- Close-out 3 of 3 after apply. This rebuild: HOT_START 11,498 B raw / 12,142 rendered, under the 13,000 / 13,800 caps; 92 lines, all shown in one Read. freshness_gate.py OK (2 R1 warnings only; the H1 near-cap warning from close-out 2 is gone).
- The fix has held across all three close-outs (8439a962, b06f7e52, 065c1c83) and the next-call start of b06f7e52 at 1:31 PM: full one-Read each time, caps respected, gate OK.
- Outcome recorded 2026-11-17 2:13:21 PM MST with `selfheal.py outcome SHL-001` (seq 5): diagnosis_correct yes, fix_held yes. Chain verify OK, 5 events. event_sha256 89e7270bad91070f7b9e592ac644d5ba15fbe469047f0bc76fbd75b48f50283c.
