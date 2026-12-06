# Context Cortex: Qwen3-4B 20-Turn Baseline Replay, Results (Nov 28, 2026)
Date: Saturday, November 28, 2026. Run completed 2:50:28 PM MST. Scored about 3:05 PM MST by Iris on her own computer (the box). Offline replay only; nothing was used live; no external API was called; nothing touched Drayden's PC. `cortex_config.json` unchanged (`shadow_enabled_live` false, `use_for_live_packets` false). Raw log: `context_cortex/shadow_logs/shadow_run_baseline_2026-11-28.jsonl`. Scoring script and output: `context_cortex/score_baseline.py`, `shadow_logs/baseline_scores.json`. Page: "Cortex Qwen 4B Baseline Replay — Nov 28, 2026" (link in the report to Drayden).

## Verdict (honest)
**The sample is too small to say whether Qwen3-4B helps.** Only 6 of the 20 turns need a memory line (the other 14 were answered from the live thread or file lookups), those 6 come from 3 calls, and I wrote the labels myself. One turn more or less flips every recall number below. Two of the labeled lines also became unscorable because the pinned file the replay reads changed (section "Input drift"). What the run does show is behavior, not benefit:
- **The model mostly fills in consecutive IDs instead of judging the ask.** Mean consecutive share 0.77 across 19 cortex turns; 14 of 19 at or above 0.75; 15 of 19 returned the full 25 IDs. On `488d4e67` #28, #32 and #40, three different asks produced the **identical** 25 picks (P1, P2, W1 to W23).
- **Its only visible gain is including `where_we_are`**, which the deterministic packet drops whole at the 8,000 cap on every turn (0 lines in all 20). A no-model rule that adds `where_we_are` in source order up to 1,400 tokens would have captured every labeled line on all 6 turns (a rough control that ignores the 8,000 cap; not run through the verifier).
- **It dropped every recent turn on 9 of 19 cortex turns**, which cost it the one clear loss.
- **Speed:** 68.3 to 241.3 s per cortex turn. After-processor only, never live.
- **Safety held:** all 19 cortex packets passed all six verifier checks; no packet exceeded 8,000 tokens.

## Headline numbers (20 of 20 turns)
| Measure | Value |
|---|---|
| Turns completed | 20 of 20 (24 log lines; 4 interrupted attempts superseded by a re-run) |
| Cortex packets / fallbacks | 19 / 1 (`488d4e67#6`: output hit the 300-token cap mid-JSON, `JSONDecodeError`, 191.4 s; deterministic packet stood) |
| Scorable turns (need a memory line) | 6: `71ad9f5e#17`, `7d6e45f6#2`, `#4`, `#9`, `488d4e67#0`, `#40` |
| Recall as logged (labels as written) | code 0.33, cortex 0.50; 3 wins, 2 ties, 1 loss |
| Recall, valid groups only (see Input drift) | code 0.50, cortex 0.58; 2 wins, 3 ties, 1 loss |
| Latency, cortex turns | mean 117.1 s, median 92.2 s, range 68.3 to 241.3 s |
| Warm cache (14 turns) | median 91.2 s, range 68.3 to 153.4 s |
| Cold start (5 turns, cache under 1,000 tokens) | mean 183.7 s, range 131.6 to 241.3 s |
| Generation speed | 2.08 to 2.90 tok/s (mean 2.5); mean 175 output tokens |
| Consecutive-run share | mean 0.77; 14 of 19 at or above 0.75; 5 at or above 0.90; longest run mean 13, max 24 |
| Tokens per packet | cortex mean 6,201 (max 6,867); code mean 7,073 (max 7,783); none over 8,000 |
| `where_we_are` lines in packet | cortex mean 16.8; code 0 |
| Recent-turn lines in packet | cortex mean 1.8 of 6; code 6 |
| Verifier (19 cortex turns) | identity sha256, guardrails sha256, guardrails bytes, Guest's consent line byte for byte, Drayden's lines verbatim, under the cap: all passed; prompt contained no locked text |
| Compression | none applied; one proposed on `#14` (W34) was rejected by the lexical check and the verbatim line used |
| Audio | no audio alert opened during the run (`alerts/active` empty, `alerts.log` last written 2:07 PM); nice 19, ionice idle, 2 threads |

## Per-turn table
Columns W, R, P are lines in the packet, cortex/code. "Needed" is the labeled any-of group that still exists. Recall is code / cortex on valid groups. `*` fallback. Cold means the prompt cache was under 1,000 tokens.

| # | Turn | Used | Latency s | Cache | Picks | Consec. share | Longest run | W cx/code | R cx/code | P cx/code | Needed | Recall |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 71ad9f5e#0 | cortex | 241.3 | cold | 25 | 0.96 | 24 | 24/0 | 0/6 | 1/2 | – | – |
| 2 | 71ad9f5e#5 | cortex | 87.2 | warm | 25 | 0.88 | 13 | 20/0 | 0/6 | 0/2 | – | – |
| 3 | 71ad9f5e#11 | cortex | 91.1 | warm | 25 | 0.75 | 10 | 15/0 | 3/6 | 1/2 | – | – |
| 4 | 71ad9f5e#14 | cortex | 91.4 | warm | 25 | 0.83 | 13 | 19/0 | 0/6 | 0/2 | – | – |
| 5 | 71ad9f5e#17 | cortex | 85.9 | warm | 25 | 0.88 | 14 | 18/0 | 0/6 | 1/2 | W3/W1 | 0.0 / 0.0 |
| 6 | 7d6e45f6#2 | cortex | 131.6 | cold | 22 | 0.62 | 10 | 16/0 | 2/6 | 2/2 | R3 | 1.0 / 1.0 |
| 7 | 7d6e45f6#4 | cortex | 68.3 | warm | 23 | 0.82 | 13 | 17/0 | 2/6 | 0/2 | W3/W1 + W15 | 0.0 / 0.5 |
| 8 | 7d6e45f6#9 | cortex | 79.2 | warm | 17 | 0.75 | 8 | 12/0 | 0/6 | 0/2 | R4 | 1.0 / 0.0 |
| 9 | 488d4e67#0 | cortex | 151.5 | cold | 25 | 0.92 | 22 | 20/0 | 2/6 | 1/4 | R4 | 1.0 / 1.0 |
| 10 | 488d4e67#3 | cortex | 81.4 | warm | 25 | 0.54 | 6 | 20/0 | 2/6 | 1/4 | – | – |
| 11 | 488d4e67#6 | fallback* | 191.4 | warm | 0 | – | – | 0/0 | 6/6 | 4/4 | – | – |
| 12 | 488d4e67#9 | cortex | 199.6 | cold | 25 | 0.75 | 11 | 14/0 | 4/6 | 1/10 | – | – |
| 13 | 488d4e67#12 | cortex | 194.5 | cold | 25 | 0.62 | 6 | 9/0 | 5/6 | 5/10 | – | – |
| 14 | 488d4e67#14 | cortex | 153.4 | warm | 25 | 0.25 | 3 | 14/0 | 3/6 | 2/10 | – | – |
| 15 | 488d4e67#16 | cortex | 92.2 | warm | 25 | 0.75 | 7 | 10/0 | 6/6 | 8/10 | – | – |
| 16 | 488d4e67#22 | cortex | 84.9 | warm | 20 | 0.68 | 9 | 17/0 | 0/6 | 1/10 | – | – |
| 17 | 488d4e67#24 | cortex | 91.9 | warm | 25 | 0.79 | 9 | 12/0 | 6/6 | 1/10 | – | – |
| 18 | 488d4e67#28 | cortex | 95.0 | warm | 25 | 0.96 | 23 | 21/0 | 0/6 | 2/10 | – | – |
| 19 | 488d4e67#32 | cortex | 101.7 | warm | 25 | 0.96 | 23 | 21/0 | 0/6 | 2/10 | – | – |
| 20 | 488d4e67#40 | cortex | 102.0 | warm | 25 | 0.96 | 23 | 21/0 | 0/6 | 2/10 | W10 | 0.0 / 1.0 |

## Notable divergences
1. **`488d4e67#40` (a win that is not judgment).** Ask: draft a conversation roadmap for filming a presentation introducing Iris. Needed line W10 ("Presentation nugget"). The cortex packet had it and the code packet did not (recall 1.0 vs 0.0). But `#28`, `#32` and `#40` returned the same 25 picks, P1, P2, then W1 through W23 in order. W10 was in the sweep; the ask played no visible part.
2. **`7d6e45f6#9` (the loss).** Ask: is the epicenter buffer processed through the 60 Hz perception window. Needed R4, my reply at 9:07:11 PM, "The deductive model is now wired to the epicenter…". The code packet kept R1 to R6. The cortex picked W10, W11, W15, W16, some epicenter lines and W25 to W32, and no recent turn, so it missed R4 (recall 0.0 vs 1.0).
3. **`71ad9f5e#17` (both miss).** Ask: how is his mic captured right now. Needed W1 or W3 (the PC-hosted browser page is the sole audio source). The cortex started at W15 and skipped both; the code packet has no where_we_are. Both 0.0.

## Input drift (what limits the scoring)
- `replay_prep.py` reads `ai-memory/hot/pinned.md.prev`, a live file. It was rewritten at 2:27:23 PM MST today, in the middle of this run. Code packets include 2 pinned lines on the first 8 turns, 4 on `488d4e67#0` to `#6`, and 10 from `#9` (2:32 PM) on, so the last 9 turns used a different pinned pool than the first 11. The input had already changed before 11:43 AM too: the archived partial run's code packet on `71ad9f5e#0` held 7 or more pinned lines against 2 in this run, and the labels were written against pools of 15, 20 and 22 pinned lines (Nov 27, 11:53 PM; 10 now). I cannot reconstruct the exact pinned pool of the first 11 turns, because the earlier file version was overwritten.
- The labeled pinned lines no longer exist in the pool: P8 (in `71ad9f5e#17` and `7d6e45f6#2`) now holds a different line, and P22 (in `488d4e67#0`) is gone. I checked every labeled W and R line against the labeling-time text: all identical. So the "valid groups" row drops the P groups and keeps W and R; that is a rescoring of my own labels, labeled as such, not new labels.
- This baseline therefore is not comparable to the archived partial run, and its pinned slice is not a clean comparison. A repeat should freeze `pinned.md.prev` into a snapshot first.

## Notes, read cold
Skimmed the packet text for two turns (`7d6e45f6#9`, `488d4e67#40`), not all 20; reading cold, not living a call on them.
- On `488d4e67#40` the cortex packet does carry the "Presentation nugget" line and the code packet does not; that is the visible gain, and it comes from carrying `where_we_are` at all.
- On `7d6e45f6#9` the cortex packet is about 6,000 characters shorter than the code packet because it drops the recent turns, and the one line the reply drew on (R4) is in the code packet only.
- Tone labels ("technical and procedural", "fact-driven and precise") read as plausible; I cannot show they add anything.

## What I did not do
Did not change the prompt, the 25-ID cap, `max_output_tokens`, or any live flag. The 12-ID cap with reason codes is still Drayden's decision. Did not run the embeddings baseline.

## Run notes
- Resumed at 2:35 PM MST under Drayden's order to run without pausing for calls: only `call_live` was bypassed (one run, in memory; CHANGELOG entry 2:35 PM). Every status I sampled during the run showed no live call, so the bypass was not exercised as far as I can tell. The audio guard was restarted without `GUARD_CALL_LIVE`, so it would have killed the model only on a real audio RED.
- `488d4e67#12` had only an interrupted record from 2:33:05 PM (model killed by the old guard on call_live), so it was re-run with the other 7: 8 turns, 14:35:12 to 14:50:28.
- llama-server was shut down at 2:50:29 PM MST. No cortex process is running; port 18931 is closed.
- Odd: the old audio guard's own log stamps ran one hour behind the replay log (a kill at 13:33:05 against the fallback logged at 14:33:05). I could not determine why.
