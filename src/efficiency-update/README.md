# jobs/efficiency-update

Started 17 November 2026 as a draft-only planning job. Implementation of an approved subset began after Drayden's voice approval at 1:55 PM MST the same day.

This folder holds the efficiency update plan, the before-and-after measurement plan, the offline assembled-context probe, and the baseline files. The approved implementation itself lives in base-agent-beta (the generic job-budget module only) and in the iris-integration harness (assembly changes). No file on Drayden's PC or OneDrive was edited. No paid model call was made. No routine or scheduler was created. `usage_pipeline.py` was not touched. Iris live core and start files were not edited. Nothing was wired into the live voice loop or IrisCall.

- `EFFICIENCY_UPDATE_PLAN_2026-11-17.md` — the plan (draft text preserved; changelog appended).
- `MEASUREMENT_PLAN_2026-11-17.md` — metrics, baseline, after-measurement, thresholds, and quality guardrails (changelog appended).
- `measure_assembled_context.py` — offline probe (fake model only). After implementation it records base plus four Iris flag configurations, prefix-stability hashes (not prompt bodies), and a comparison with the 1:45 PM MST baseline.
- `baselines/assembled_context_baseline_2026-11-17-1345.md` and `.json` — pre-change probe, 1:45:03 PM MST.
- `baselines/assembled_context_after_2026-11-17-1407.md` and `.json` — official after-implementation probe, 2:07:04 PM MST. The earlier 2:05:54 PM MST markdown is retained; its companion JSON had pack bodies removed and points at the 2:07 files.
- `backups/pre-implement-2026-11-17-1358/` — copies of this folder's plans, README, and probe script taken before implementation edits.

## Changelog — 17 November 2026 (America/Phoenix, MST)

**1:55 PM MST.** Drayden approved implementing the drafted plans with these constraints: narrow the efficiency update to the Iris model (no trimming, recap, or startup changes in base-agent-beta's `model.py`, `loop.py` memory assemble, or `build_startup`); do add the generic job budget to base-agent-beta, with no "Iris" string in that package, tests, and starting defaults of 500,000 soft / 1,000,000 hard, configurable and pending his confirmation; on the Iris harness, apply the stable/rotating pack split, stop double-sending `prior_recap`, recap dropped history, and add a work pack versus a conversation pack; put the two open assembly questions in as flags defaulting off; do not change which identity files exist.

**About 1:58 PM MST.** Timestamped backups were taken of every file that was about to be edited, in `base-agent-beta/backups/efficiency-job-budget-2026-11-17-1358/`, `iris-integration/backups/efficiency-iris-assembly-2026-11-17-1358/`, and `efficiency-update/backups/pre-implement-2026-11-17-1358/`.

**About 2:00 to 2:07 PM MST.** The approved code and tests were applied. The full base-agent-beta suite ran 313 tests, all passing (10.962 s). The full iris-integration suite ran 61 tests, all passing (1.680 s). The offline probe was rerun at 2:07:04 PM MST. Official after numbers are in section form below; only these probe outputs are claimed.

### After-probe numbers (fake model, no paid call; token estimate is ceil(chars/4))

Base agent (job budget off, default; no Iris packs). Identical to the 1:45:03 PM MST baseline.

- 12 built prompts. Characters: min 2,483, median 2,850, mean 2,831, max 3,117, sum 33,970.
- Estimated tokens: min 621, median 713, mean 708, max 780, sum 8,493.
- First-turn 2,483 characters (621 est. tokens). Ten paid-equivalent built prompts: 28,271 characters (7,073 est. tokens by the same per-prompt rounding as the after JSON).

Iris, flags off (default; full pack every decide). Compared with 1:45 PM this is not a same-source comparison: HOT_START, near_field_digest, last_call_closed, and the SUMMARIES excerpt changed between the two probes (identity/values files did not). The probe reported live sources unchanged during each after run.

- Bundle 119,373 characters (stable 81,342, rotating 38,030) versus 115,912 at 1:45 PM (delta +3,461). Of that, included-file characters rose 3,251 (HOT_START +784, near_field_digest +1,177, SUMMARIES excerpt +1,290) and preamble overhead rose 210 (433 to 643) because the pack is now two messages. The first-turn user tail fell from 813 to 672 characters (−141) because `prior_recap` is no longer double-sent on the Iris path.
- 12 built prompts. Characters: min 121,714, median 122,081, mean 122,062, max 122,348, sum 1,464,742.
- Estimated tokens: min 30,429, median 30,521, mean 30,516, max 30,587, sum 366,186.
- First-turn 121,714 characters (30,429 est.) versus 118,395 (29,599 est.) at 1:45 PM (delta +3,319). Ten paid-equivalent built prompts: 1,220,581 characters (305,148 est.).
- Prefix stability: True; the stable pack was present and byte-identical on 12 of 12 decide steps (sha256 `faca0af24bd9c12295ddab81148a8720fd43411bff38a5f5118063e972158104`).

Iris, `full_pack_only_on_first_decide` on (same sources as flags off).

- 12 built prompts. Characters: min 2,531, median 2,793, mean 12,638, max 121,714, sum 151,650.
- Estimated tokens: min 633, median 699, mean 3,160, max 30,429, sum 37,913.
- First-turn still 121,714 (packs sent once). Later decide steps are base system plus user tail only. Ten paid-equivalent: 146,233 characters (36,561 est.). Sum of 12 is about 10.4% of the flags-off sum.
- Prefix stability: True when the stable pack was present (1 of 12 decide steps).

Iris, `pack=work`, `omit_identity_on_work` off, with a task brief.

- 12 built prompts. Characters: min 83,727, median 84,094, mean 84,075, max 84,361, sum 1,008,898.
- Estimated tokens: min 20,932, median 21,024, mean 21,019, max 21,091, sum 252,225.
- First-turn 83,727 (stable pack 81,342 + job brief 43 + base system 1,670 + user 672). Rotating pack omitted. Ten paid-equivalent: 840,711 characters (210,183 est.). Sum of 12 is about 68.9% of the flags-off sum.
- Prefix stability: True; stable pack present and byte-identical on 12 of 12 decide steps.

Iris, `pack=work`, `omit_identity_on_work` on, with a task brief.

- 12 built prompts. Characters: min 2,385, median 2,752, mean 2,733, max 3,019, sum 32,794.
- Estimated tokens: min 597, median 688, mean 684, max 755, sum 8,199.
- First-turn 2,385 (job brief 43 + base system 1,670 + user 672). Ten paid-equivalent: 27,291 characters (6,826 est.).
- Prefix stability is reported False because the stable pack was present on 0 of 12 decide steps. That is the flag's designed omission, not a mid-session prefix change.

### Still unstarted or blocked

- Live after-measurement from a new usage CSV waits on Drayden's next manual export.
- A paid ten-turn after-gate needs his OK; none was run.
- Any edit to live core or start files still needs `core_gate.py` and his agreement. The 12-Read call-start plan was not changed.
- Live voice-loop or IrisCall wiring was not started and still needs discussion.
- Job-budget cap values remain pending his confirmation (`caps_pending_confirmation` is true).
- Usage reports stay manual. No routine or scheduler was created.
