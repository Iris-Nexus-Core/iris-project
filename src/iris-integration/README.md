# jobs/iris-integration (staging)


**Staging only.** Nothing here is wired into the live voice loop, IrisCall, the PC, voice-agent, archive_call.py, close-out, HOT_START, the digest, MEMORY_BOOTSTRAP or any core file. Base modules are imported read-only from base-agent-beta and conduct-eval, and no sibling package was edited. Standard library only, with no network.

2026-11-17, 5:57 PM MST (call 094ae982): the harness matches the no-interrupt core now in the base. Context discipline runs only as post-turn cleanup after a seam; relayed work orders are exempt; held leftovers at call end go to the chat window. The live voice loop is still not wired. Core and start-file wording are applied through core_gate.py, not from this package.

| Module | Audit items | What it does |
|---|---|---|
| iris_integration/hold.py | F25 | Hold-until-seam gate: base Conduct plus I1 (setup is not a seam), I2 (repair lock) and I3 (on-request release phrases), and a recorded-log adapter |
| iris_integration/replay.py | F28, F27, F29 | Frozen sequence-number replay, Drayden's retrieval phrasing, a replay text check and a recorded-log audit |
| iris_integration/threads.py | F32, F34 | "Where we left off", never guess a thread, and a recorded-log audit |
| iris_integration/claims.py | F9 | Verified-claim gate: files, BUILD_PHASE and test-output checks |
| iris_integration/selfscore.py | F45, F30, F31 | One scorer per call: TTCE-1 recorded subset, hold, replay, threads and reply length, logged to a chained log plus a trend file |
| iris_integration/actions.py | F2, F6 | Hash-chained action record with reasons; "ok" requires a passing verify, and secrets are refused |
| iris_integration/stall.py | F26 | Stall statement (base StallRule) and an arrival window that needs an estimate and its basis |
| iris_integration/discipline.py | F24 | Base context discipline wrapped for Iris (the rule text is the BH-21 proposal) and a recorded survey |
| iris_integration/reach.py | F14, F22 | Candidate memories and topic hits, written to staging files only |
| iris_integration/lost_calls.py | F18 | Unsummarized logs, calls with no log, and a rebuild draft |

Run the tests: `./run_tests.sh` (55 tests). Read-only real-data run: `python3 -B adapters/run_real.py`, which writes only to reports/. Ledger: GAP_LEDGER.md and GAP_LEDGER.json, built by `build_ledger.py`. Wiring: proposals/Iris_Integration_Deployment_PROPOSAL_2026-11-17.md. Rule text: proposals/Iris_Core_Rules_Integration_PROPOSAL_2026-11-17.md.

Limits: recorded-log adapters infer cut-offs and threads from text and timing, so their results are approximate. Cut-offs that the bot track lost entirely aren't visible. Topic-hit precision hasn't been reviewed.

## 2026-11-17, ten-turn gate on the Iris configuration (Drayden's direction, 1:14 PM MST, voice call 8439a962)

Drayden asked for the ten-turn gate to run against the Iris configuration with live memory and continuity, not just the raw base agent, so the two can be compared.

- Harness: `scripts/ten_turn_iris.py`. It reuses base-agent-beta's `scripts/ten_turn_session.py` (the same ten turns, seed note, tools, fake script, seed session and turn 4 timeout / turn 9 HTTP 502 injection) and the unchanged base Agent and ModelBrain. The only addition is one first system message with Iris's call-start read plan (Iris_Core_Identity_v1, HOLISM, IDENTITY_CORE, BELIEF, BEHAVIORAL, Values, AI_User_Profile, AI_Learned_Facts, HOT_START, near-field digest) plus continuity (last_call_closed.json and the last two SUMMARIES call sections). Its budget is 200,000 characters; anything over budget is cut by whole file and listed.
- Read-only: sources are copied into a temporary read-only sandbox and hashed with sha256 before and after the run. base-agent-beta was not edited.
- Tests: `tests/test_ten_turn_iris.py` (10 tests, fake transport). The suite is now 55 tests.
- Live run on grok-4.3 at 1:18 PM MST: `reviews/ten_turn_iris_live_2026-11-17-1318.txt`. Full pass: 10 paid calls, 304,184 tokens (301,253 prompt), claim_backed 1 ("Noted—" on turn 6), 0 claim misses, all 4 chains verified, nothing cut, every live source unchanged. HOT_START sha256 789dbe8f… was the post-SHL-001 version. The timeout was 90 s instead of the base default of 30 s, because of the larger prompt.
- Backup: backups/README.md.bak-2026-11-17-1319.

## 2026-11-17, about 2:07 PM MST: Iris harness assembly (approved by Drayden at 1:55 PM MST on voice)

The efficiency update was applied on the Iris side in this harness only. Live core and start files were not edited. Nothing was wired into the live voice loop or IrisCall. The 12-Read call-start plan is unchanged.

- **prior_recap.** The Iris path no longer double-sends the base "Earlier sessions:" recap. Session-start notes are still present. Dropped conversation history is recapped rather than silently truncated or character-sliced. Session-start notes are never character-sliced. This recap/trim lives only in `IrisBrain`, not in base `ModelBrain`.
- **Work pack versus conversation pack.** `pack=conversation` (default) sends both packs. `pack=work` omits the rotating files. A task brief, when provided, is its own system message after the packs, not in front of the stable prefix.
- **Flags, default off (current behavior).** `full_pack_only_on_first_decide` (full packs only on the first decide of a session) and `omit_identity_on_work` (omit the stable identity pack when `pack=work`) default to false, so Drayden can decide later. CLI: `--pack`, `--full-pack-only-on-first-decide`, `--omit-identity-on-work`, `--task-brief`.
- **Tests.** `tests/test_ten_turn_iris.py` now has 16 tests (stable prefix identity, no double-sent prior_recap, dropped-history recap, both flags off and on, work pack with identity kept or omitted, pack tags in the bundle). The full iris-integration suite was run after the change: 61 tests, all passing. Live sources remained unchanged in the tests and in the offline after-probe.
- **Backups** taken before the first edit: `backups/efficiency-iris-assembly-2026-11-17-1358/` (ten_turn_iris.py, test_ten_turn_iris.py, README.md).
- **Offline after-measurement** (fake model, no paid call) is in `/workspace/iris/jobs/efficiency-update/baselines/assembled_context_after_2026-11-17-1407.md`. Official after baseline: 2:07:04 PM MST. Flags-off prefix stability: the stable pack was byte-identical on 12 of 12 decide steps (81,342 characters; sha256 `faca0af24bd9c12295ddab81148a8720fd43411bff38a5f5118063e972158104`).

## 2026-11-17, about 2:38 PM MST: phase-five conduct hook on the Iris path (approved by Drayden at 2:35 PM MST on voice)

The Iris ten-turn harness already runs through the unchanged base `Agent` loop, so the phase-five conduct hook was already active (interruption/seam, stall, replay with sequence guards, the three-sentence voice length default, the claimed-work check, and `context_discipline_at_seam`; all ON; logged to the conduct hash chain at `logs/conduct.jsonl`). This job did not change rule definitions or patterns, and did not edit base-agent-beta.

- **What closed.** `scripts/ten_turn_iris.py` now passes the base conduct defaults through explicitly (`harness_agent_cfg` / `make_harness_agent`: channel voice, all five rules and the seam check ON, log path `logs/conduct.jsonl`) and records a conduct summary on each ten-turn run. `tests/test_iris_conduct.py` proves each of the five rules plus the seam / context-discipline check on the Iris path, and records a known claim-pattern gap without fixing it.
- **What was not wired.** The staging modules in `iris_integration/` (hold I1–I3, the F9 claims gate, and related wrappers) remain staging only; they were not attached to the ten-turn path, because that would change behavior relative to the base phase-five rules.
- **Start files.** Live core and start files were not edited. A proposal for items that would need `core_gate.py` is in `/workspace/iris/proposals/Iris_Conduct_Hook_Start_Files_PROPOSAL_2026-11-17.md`. Nothing was wired into the live voice loop or IrisCall.
- **Backups** taken before the first edit: `backups/conduct-hook-2026-11-17-1438/`.

