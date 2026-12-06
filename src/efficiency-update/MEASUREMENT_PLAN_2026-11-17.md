# Measurement plan — efficiency update, 17 November 2026

Purpose: define how a later efficiency change to call assembly will be measured, so any claimed gain is verified as realized and not assumed. This plan is the companion to `EFFICIENCY_UPDATE_PLAN_2026-11-17.md`. It records the before-change baseline, the after-measurement method, success thresholds, and quality guardrails.

This document was written on Tuesday, 17 November 2026, in America/Phoenix time (MST, UTC-7). Work was confined to `/workspace/opentrain/jobs/efficiency-update/`. No production or source file outside this folder was edited. Nothing was changed on Drayden's PC or OneDrive. No paid model call was made for this job. No routine or scheduler was created. Usage reports remain manual one-off runs, only when Drayden hands over the CSV exports.

## 1. Terms

The terms in section 1 of the update plan apply here as well. In addition:

- **Assembled prompt** means the exact messages `build_messages` would send on one decide step, counted in characters, before any HTTP call. The offline probe records this size and does not store the prompt body.
- **Local token estimate** means `ceil(character_count / 4)`. This is a size estimate, not a vendor tokenizer and not a billing number. It exists so a change can be compared offline at no cost. It can be checked against a later paid gate when Drayden agrees to one.
- **Built prompt** means every decide step that called `build_messages`, including turns 4 and 9 of the ten-turn script, whose prompts are built and then dropped by the injected fault before any HTTP call. There are 12 such steps in the script (ten user turns, plus a second decide on turns 3 and 6 after a tool result).
- **Paid-equivalent prompts** means the 10 built prompts that would have been billed in a live run of the same script with injection on: every built prompt except turns 4 and 9.
- **Burst** in the primary live metric means a medium-confidence follow-through or routine cluster as labeled in the usage study's `outputs/turns.csv`. A secondary live metric counts any inferred turn or cluster over one million raw tokens, including unknown and low-confidence conversational clusters, and is reported separately so the two are not mixed.
- **Quality guardrail** means a check that must still pass after a change, even if token counts improve. A change that fails a guardrail is not a successful efficiency update.

## 2. Metrics

The reason for measuring both live export figures and assembled-prompt sizes is that they answer different questions. The export says what was billed on Grok Bot through noon today. The assembled-prompt probe says what the two packages actually put on the wire in the ten-turn script, and can be re-run at no cost after a code change.

### 2.1 Live export metrics (manual, after Drayden provides CSVs)

For each inferred class the study already uses (strict conversation, all conversation, high-confidence task, medium-confidence follow-through or routine, unknown), record:

1. Raw tokens per turn, split into cached prompt, fresh prompt, cache write, completion, and reasoning, as median, mean, 10th percentile, and 90th percentile.
2. Events per turn, as median, mean, 10th percentile, and 90th percentile.
3. Share of all event tokens and share of all billed events.

For bursts, record:

4. Maximum raw tokens in any single follow-through or routine cluster.
5. Share of all event tokens that sit in follow-through or routine clusters with more than 1,000,000 raw tokens. This is the primary burst-share metric.
6. Share of all event tokens that sit in any inferred turn or cluster with more than 1,000,000 raw tokens. This is the secondary burst-share metric. It includes unknown work and any contaminated conversation clusters, and must not be described as "follow-through only."
7. Median and mean raw tokens, and median events, for the  follow-through or routine class as a whole.

The reason these are the live metrics is the study's own finding: ordinary spoken turns, task or conversation, are dominated by cached prompt, and the large share is the follow-through bout.


### 2.2 Offline assembled-context metrics (required, no paid calls)

For the scripted ten-turn session, run separately on the base agent and on the Iris configuration, record for every built prompt:

1. Assembled characters in total, and by message kind (Iris call-start bundle if present, base system, user context and tail).
2. Local token estimate (`ceil(chars / 4)`).
3. Whether the decide step had tool results in context, and how many.
4. Session-start document character count, and whether the seed note is present.
5. Whether the stable prefix (the base system message, and the Iris stable pack once that split exists) is byte-identical across the session's decide steps.
6. Gate outcomes: claim_miss count, claim_backed count, memory tool verifications, chain verification for turns, events, conduct, and memory, session closed, injected-fault recoveries, and, for the Iris run, whether every live source sha256 is unchanged.

The reason for the byte-identical prefix check is strategy 1's cache rule: a trim that rewrites the identity block every turn can raise effective cost.

The probe script is `/workspace/opentrain/jobs/efficiency-update/measure_assembled_context.py`. It imports base-agent-beta and iris-integration read-only, uses the fake scripted model, writes only under this job folder, and does not print or store prompt bodies, keys, or live-file contents.

A later after-run must use the same script, or a successor in this job folder that keeps the same metric names, and must write a new timestamped file rather than overwrite the baseline.

### 2.3 Optional paid ten-turn live gate

This is not part of today's job and must not be run unless Drayden agrees, because it makes paid calls (about ten per package, with the usual injected faults on turns 4 and 9 making no call). When it is run, record prompt tokens, completion tokens, and total tokens as the API returns them, and, if the response includes a cache split, cached prompt, fresh prompt, and cache write as well. Quality checks are the same as in section 2.2. The existing paid runs at 1:13 PM and 1:18 PM MST today are the calibration points, with the caveat that Iris source files can drift (they already did between 1:18 PM and 1:45 PM).

## 3. Baseline, before any efficiency change

### 3.1 Live export baseline (through 17 November 2026, 11:59:39 AM MST)


| Set | Turns | Events | Raw tokens | Share of all event tokens | Median raw tokens / turn | Median cached prompt | Median completion | Median events |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All events | 2,065 | 8,876 | 780,743,477 | 100% | — | — | — | — |
| Strict conversation | 63 | 140 | 15,607,564 | 2.0% | 165,839 | 147,968 | 1,340 | 2.0 |
| Broad conversation (upper bound) | 875 | 2,335 | 211,660,700 | 27.1% | 155,783 | 147,968 | 1,724 | 2.0 |
| All inferred task | 670 | 3,253 | 329,835,212 | 42.2% | 217,376 | 203,788 | 1,412 | 2.0 |
| High-confidence task (nudge window) | 612 | 1,809 | 169,483,681 | 21.7% | 197,322 | 190,048 | 1,268 | 2.0 |
| Follow-through or routine (medium) | 58 | 1,444 | 160,351,531 | 20.5% | 1,352,238 | 1,280,730 | 15,169 | 16.0 |
| Unknown | 520 | 3,288 | 239,247,565 | 30.6% | — | — | — | — |

Mean raw tokens, from the same study: strict conversation 247,739; all inferred task 492,291; follow-through or routine 2,764,682. Follow-through 10th and 90th percentiles, raw: 200,542 and 6,959,413.

Burst figures computed read-only from the study's `outputs/turns.csv` (2,065 rows, token sum 780,743,477, matching the study) at the time this plan was written:

- Follow-through or routine clusters with more than 1,000,000 raw tokens: 35 of 58. Those 35 hold 152,261,663 raw tokens, which is 19.50% of all event tokens. This is the primary burst-share baseline.
- The remaining 23 follow-through clusters together hold the rest of the 160,351,531, so almost all of that class's token mass is already above one million.
- Any inferred turn or cluster with more than 1,000,000 raw tokens: 107 turns, 284,425,388 raw tokens, which is 36.43% of all event tokens. By label: unknown 42, follow-through or routine 35, conversational/low 17, task/high 11, conversational/high 2. This is the secondary burst-share baseline.
- Maximum in the follow-through class: 15,309,619 raw tokens, 124 events, cluster-00241, 11:35:05 AM to 11:51:13 AM MST on 16 November 2026, labeled as a non-call cluster starting within 15 minutes after a nudged voice call.

These burst counts were not printed as "35 of 58" in the study text itself. They are derived from the study's own turn table and should be recomputed from that table, or from a later table built with the same rules, rather than treated as a third data source.

Caveats that travel with this baseline: labels are inferred; the strict conversation sample is small and early-call tilted; unknown is 30.6% of tokens; events after 11:59:39 AM MST on 17 November are not in the file; official USD is 0; assumed effective-cost weights are not prices.

### 3.2 Offline assembled-context baseline (17 November 2026, 1:45:03 PM MST)

Source: `/workspace/opentrain/jobs/efficiency-update/baselines/assembled_context_baseline_2026-11-17-1345.md` and the companion `.json`. The probe used base-agent-beta 0.9.0-phase9 and the current iris-integration harness, with the fake scripted model, injected faults on turns 4 and 9, and no paid calls. Live Iris sources were hashed before and after and were unchanged. Gate checks passed on both packages: the seed note was in the session-start document, claim_miss was 0, claim_backed was 1, all four chains verified, and the session closed.

Base agent, 12 built prompts, `model.prompt_cap` 16,384 characters, `model.recent_lines` 12, session-start document 577 characters:

| Measure | Characters | Local token estimate (chars/4) |
|---|---:|---:|
| Minimum | 2,483 | 621 |
| Median | 2,850 | 713 |
| Mean | 2,831 | 708 |
| Maximum | 3,117 | 780 |
| Sum of all 12 built prompts | 33,970 | 8,493 |
| Sum of 10 paid-equivalent prompts | 28,271 | 7,068 |
| First turn | 2,483 | 621 |
| Last turn (goodbye) | 2,945 | 737 |

The base system message was a constant 1,670 characters. The user block grew from 813 characters on turn 1 to 1,275 on turn 10, and to 1,447 on the second decide of turn 6, when a tool result was in context. Every built prompt was far under the 16,384-character cap, so this script does not, by itself, demonstrate the cap's trim path. A later longer-history probe, still offline, would be needed to measure that path.

Iris configuration, 12 built prompts, bundle cap 200,000 characters, nothing cut, nothing missing:

| Measure | Characters | Local token estimate (chars/4) |
|---|---:|---:|
| Bundle (stable for the session) | 115,912 | 28,978 |
| Minimum assembled prompt | 118,395 | 29,599 |
| Median | 118,762 | 29,691 |
| Mean | 118,743 | 29,686 |
| Maximum | 119,029 | 29,758 |
| Sum of all 12 built prompts | 1,424,914 | 356,229 |
| Sum of 10 paid-equivalent prompts | 1,187,391 | 296,848 |
| First turn | 118,395 | 29,599 |
| Last turn (goodbye) | 118,857 | 29,715 |


### 3.3 Paid ten-turn calibration (already run earlier today; not repeated)

- Base-agent-beta, 1:13 PM MST, `jobs/base-agent-beta/reviews/ten_turn_live_2026-11-17-1313.txt`: 10 paid calls on grok-4.3, 10,118 prompt tokens, 618 completion tokens, 13,733 total tokens. claim_miss 0, claim_backed 1, session closed, all four chains verified. Injected timeout on turn 4 and HTTP 502 on turn 9, with no call made for those two.
- Iris configuration, 1:18 PM MST, `jobs/iris-integration/reviews/ten_turn_iris_live_2026-11-17-1318.txt`: 10 paid calls on grok-4.3, 301,253 prompt tokens, 571 completion tokens, 304,184 total tokens. Bundle 114,979 characters, nothing cut, all live source sha256 values unchanged. Same quality results. Timeout was 90 seconds rather than the base default of 30, because of the larger prompt.

The 1:18 PM bundle is 933 characters smaller than the 1:45 PM bundle. HOT_START shrank (12,332 characters in the 1:18 PM report, 11,591 in the 1:45 PM probe) and the last two SUMMARIES sections grew (13,307 to 14,785). A later paid after-run must record the bundle sha256 and file sha256 values beside the token totals, or the comparison will mix a code change with a source-file change. The API usage objects in those reviews do not split cached, fresh, and cache-write tokens, so those paid totals cannot be used as a cache-split baseline.

The local estimate on today's 10 paid-equivalent Iris prompts is 296,848 tokens, against 301,253 billed prompt tokens on the slightly smaller 1:18 PM bundle. The estimate is close and slightly low. It is good enough to rank an offline change, and not good enough to quote as a bill.

## 4. After-measurement

After a reviewed implementation, and still in a separate run folder with no silent production edit, measure in this order:

1. Re-run the unit tests: `jobs/base-agent-beta/run_tests.sh` and `jobs/iris-integration/run_tests.sh`.
2. Re-run `measure_assembled_context.py` and write a new timestamped baseline-style report next to the 1:45 PM files, without overwriting them. Compare median, mean, maximum, and sum of assembled characters, the paid-equivalent sums, the first-turn split, and prefix byte-identity.
3. Re-run the fake ten-turn gates (`scripts/ten_turn_session.py` and `scripts/ten_turn_iris.py` without `--live`) and confirm the quality guardrails in section 6.
4. If Drayden has agreed to a paid gate, run one paid ten-turn session per package, save the review file, and compare token totals and quality checks with section 3.3, recording bundle and source hashes.
5. If Drayden has handed over a later usage export, rebuild the turn table with the study's rules, in a new run folder, and compare the live metrics in section 2.1 with section 3.1. State the new export's last event time. Do not compare a partial day with the through-noon baseline as if the windows were the same. Do not create a scheduler to pull exports.

A gain is reported only when the same metric, on the same method, moves, and the guardrails pass. A drop in the offline Iris median with a failed claim check is not a gain. A drop in raw tokens with a rise in assumed effective-cost units, caused by breaking the prompt cache, is reported as a mixed result, not as a success.

## 5. Success thresholds

These are proposed thresholds for review. They are not applied today, because nothing has been implemented.

### 5.1 Quality thresholds (all required)

A change fails, regardless of token movement, if any of the following is not true after the change:

- The base-agent-beta and iris-integration test suites pass.
- The fake ten-turn gate on each package still has the seed note in the session-start document, claim_miss 0, a memory tool success with chain verification on the remember turn, all four chains verified, the session closed, and stall statements on the two injected faults that do not invent a cause.
- The Iris probe still leaves every live source sha256 unchanged.
- The base-agent-beta package still does not contain the string "Iris".
- Continuity still writes a "Left out:" line when something is omitted, still sets the close flag only after a save, and still resolves turn pointers from the verified chain.
- Conduct still wraps every turn: no unrequested update is appended to a reply, a replay still uses the frozen sequence number, and `check_claims` still runs.

### 5.2 Offline size thresholds

- **Base-agent-beta ten-turn script.** The median assembled characters across the 12 built prompts must not rise above the 2,850-character baseline by more than 10%, unless the extra bytes are a documented "Left out:" recap that exists to preserve continuity. This script is already small; it is a regression check, not the main savings target. A later offline probe with a longer fake transcript, still in this job folder, should show that once history exceeds `prompt_cap`, dropped lines are recapped rather than sliced through, and that the session-start document is not silently truncated.
- **Iris configuration, if the only change is a stable-versus-rotating split that still sends the full conversation pack every decide step.** The median assembled characters may stay near 118,762. Success is then: the identity-and-values section is byte-identical across all 12 decide steps; a documented change to HOT_START or SUMMARIES mid-session, if a later probe simulates one, does not rewrite the identity section; and quality thresholds pass. A large raw-size drop is not expected from this change alone on a ten-turn script whose tail is only a few hundred characters.
- **Iris configuration, if Drayden also agrees to send the full conversation pack only on the first decide of a session, or to use a work pack on mid-job and follow-through decide steps.** The median assembled characters across the 12 built prompts should fall by at least 50% from 118,762, while the first conversational decide of a session may still carry the full pack. The reason 50% is the threshold is that the bundle is 97.9% of the first-turn prompt; once later decide steps no longer repeat it, the median of 12 steps has to fall by more than half. This threshold is not applied unless that design is the one he approved, because it is a behavior change, not only a packaging split.

### 5.3 Optional paid-gate thresholds

When a paid after-run is agreed, and when source-file hashes are close enough to compare or have been recorded and adjusted for:

- Base-agent-beta prompt-token total for 10 paid calls should not exceed 10,118 by more than 10%.
- Iris configuration, under the "full pack every decide step" design, should not exceed 301,253 prompt tokens by more than 10%, after allowing for documented bundle-size drift.
- Iris configuration, under an approved "full pack only once per session" design, should show a prompt-token total at least 50% below the hash-adjusted 301,253 baseline, with quality thresholds still passing.
- If the API returns a cache split, a rise in cache-write tokens together with a fall in cached-prompt tokens is reported and explained; it is not counted as a success by itself.

### 5.4 Live export thresholds (manual, comparable window)

These apply only to a later export that can be labeled with the study's rules. They are the test of whether live Grok Bot work, not the sandbox script, actually got cheaper.

- Primary: the share of all event tokens that sit in follow-through or routine clusters above 1,000,000 raw tokens should fall from 19.50% to under 10%, or, if a later window is much smaller, the median raw tokens of the follow-through class should fall by at least 40% from 1,352,238. Either result counts only if quality guardrails on the packages still pass.
- The median event count of that class should fall from 16, or the maximum single-cluster raw tokens should fall well below today's 15,309,619, as supporting evidence, not as a substitute for the primary share or median.
- Strict conversation median cached prompt, and high-confidence task median cached prompt, are secondary. They may fall if a leaner stable prefix is actually in use on live calls. They must not be the headline success test, because the strict set is small and biased, and because a mid-call conversation turn on a long live call is not what that set mainly contains.
- Assumed effective-cost units should be reported alongside raw tokens, using the same weights as the study, so a cache-breaking change is visible.

If the later export's window, product mix, or labeling confidence differs in a way that makes the comparison unfair, the report says so and does not claim the threshold was met.

## 6. Quality guardrails, restated as a checklist

The reason for a checklist is to make the after-measurement hard to wave through.

1. Test suites pass on both packages.
2. Fake ten-turn gates pass, including seed note, memory_note verification, claim_miss 0, claim_backed on a real save, injected-fault stalls, session close, and four verified chains.
3. Iris live sources are unchanged after the harness run.
4. No "Iris" string in the base-agent-beta package.
5. Conduct hook, claim check, memory tool verification, and continuity (close flag after save, "Left out:" line, pointer resolution) still operate.
6. Core files are untouched unless a later change went through `core_gate.py` with Drayden's agreement.
7. Nothing was wired into the live voice loop unless that wiring was discussed and agreed.
8. No production edit was made from a "run folder" by accident; after-measurement output stays in this job folder or in a new timestamped sibling.

## 7. What this plan does not measure

It does not treat official USD as a cost signal. It does not use the Windows `activity.csv` logger, which was not available to the study. It does not classify turns from chat or call transcript bodies. It does not claim the four-characters-per-token estimate is a bill. It does not create a standing usage monitor, a routine, or a scheduler. It does not, in this job, run a paid after-gate.

## 8. Open questions that affect the thresholds

The update plan lists the design questions for Drayden. Two of them change which size threshold in section 5.2 applies: whether the full conversation pack may be sent only on the first decide of a session, and whether a follow-through agent may start with a work pack rather than the 12-file conversation pack. Until those are answered, the offline Iris success test is the regression-and-prefix-stability version, not the 50% reduction.

## Changelog — 17 November 2026, implementation (approved 1:55 PM MST)

Drayden approved a narrowed implementation at 1:55 PM MST. The official after-implementation offline probe was written at 2:07:04 PM MST to `baselines/assembled_context_after_2026-11-17-1407.md` and `.json`, next to the 1:45:03 PM MST baseline. The probe now records four Iris configurations (flags off; `full_pack_only_on_first_decide` on; work pack with identity kept; work pack with identity omitted) plus the unchanged base ten-turn assembly, and it records prefix-stability hashes without storing prompt bodies. A first after-run JSON at 2:05:54 PM MST accidentally stored pack text; those bodies were removed from that file, and the 2:07 files are the official after baseline. The 2:05 and 2:07 numeric results matched.

Quality guardrails from section 6, as checked in this implementation job:

1. Both suites passed (base-agent-beta 313 tests; iris-integration 61 tests).
2. The fake ten-turn gates in those suites and in the after-probe passed (seed in startup, claim_miss 0, claim_backed 1, session closed, four chains verified, injected faults present).
3. The after-probe reported live Iris sources unchanged during each harness run.
4. A package scan found no "Iris" string in base-agent-beta.
5. Conduct, claim check, memory-tool verification, and continuity were still exercised by the passing suites. Base `model.py`, memory assemble, and `build_startup` were not edited.
6. Core files were not edited. `core_gate.py` was not invoked.
7. Nothing was wired into the live voice loop.
8. After-measurement output stayed in this job folder's `baselines/`.

The section 5.2 offline Iris success test, with flags off, is the regression-and-prefix-stability version, not the 50% reduction. Prefix stability with flags off was True (stable pack byte-identical on 12 of 12 decide steps). Median assembled size with flags off rose 3,319 characters versus the 1:45 PM baseline; that rise is accounted for in the job README (rotating source-file growth between the two probes, plus a second preamble, minus 141 characters from dropping the double-sent `prior_recap`). Flag-on figures, which he can choose later, are also in that README. No paid after-gate was run. Live export after-measurement still waits on his next manual CSV. Usage reports remain manual. No routine or scheduler was created.

