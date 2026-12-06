# Context Cortex: First Shadow Run (Nov 27–28, 2026)
Run on Iris's computer (the box), 11:54 PM – 11:59 PM MST, during live call 36357d6c. Offline replay only; nothing was used live. No external API was called. Nothing ran on the PC.

## Outcome in one line
**The run was stopped by the audio guard after 1 complete turn of 20.** An audio RED opened at 11:59:17 PM while the model was working on turn 2. The guard killed the model server within about 2 seconds, as designed, and the replay halted. I did not restart inference.

## Model and measured speed
| Item | Value |
|---|---|
| Model | Qwen3-4B-Instruct-2507, Q4_K_M GGUF (2,497,281,120 bytes; unsloth build), Apache 2.0 |
| Runtime | llama.cpp b12823 prebuilt CPU binary (`runtime/llama-b12823/`) |
| Priority | nice 19, ionice idle, 2 threads of 8, about 11.4 GiB virtual-memory cap; server RSS about 6.0 GiB at load (includes the memory-mapped model) |
| 60-second throughput check (llama-bench, 2 threads, call live) | Qwen3-4B: **74.8 tok/s prompt, 5.62 tok/s generation**. For comparison, Qwen2.5-1.5B (already on disk): 202.2 tok/s prompt, 13.72 tok/s generation |
| Real shadow turn 1 (cold, no cache) | 4,839 prompt tokens at 43.9 tok/s, 173 output tokens at 2.41 tok/s, **181.7 s end to end**. Slower than the bench because the two live speech recognizers and other jobs were using the cores (load average about 5.6). |
| Warm turn (cached prefix) | Not measured: the run stopped first. The server reused 93% of the prompt cache for turn 2 before it was killed. Estimate: about 80–90 s, almost all of it generation (est.). |

## Verifier and locked-slice results
- Unit tests: **13 of 13 passed** (`python3 -m unittest -v context_cortex.tests.test_cortex`), no model involved. They cover: locked text never in the pool or the prompt, identity-core copies excluded, locked blocks inserted and hash-verified, tampered guardrails cause fallback, unknown ID causes fallback, timeout causes fallback, Drayden's lines never compressed (schema and code), the compression lexical check, a bad compression replaced by the verbatim line, over-cap fallback, shadow flag default OFF, and the deterministic packet left unchanged.
- **Real catch during setup:** the where_we_are snapshots repeat five identity-core lines (working preferences). My prompt guard refused to send them to the model. The pool builder now drops any line already in the identity core or GUARDRAILS.md. After the fix, 0 of 20 replay prompts contained locked text.
- Turn 1 verifier: identity sha256 match, guardrails sha256 match, guardrails bytes present, Guest's consent line byte for byte, Drayden's lines verbatim, under the cap: **all pass**. No compressions were proposed. No flags.
- Turn 2: fallback (model server killed by the audio guard: "RemoteDisconnected"). The deterministic packet stood, which is the designed behavior.

## Needed-line labels (written before any packet was built)
I labeled all 20 turns from the actual next reply before building either packet (`needed_lines_labels.json`, written 11:52 PM MST). **13 of 20 turns needed no pinned, where_we_are or recent line at all**: the reply came from the live thread or from file lookups done during the turn. Only 7 turns needed memory lines. Turn 1 was one of the 13, so recall cannot be scored from this run.

## Comparison table (turns completed)
| Turn | Used | Latency | Tokens code / cortex | Only in cortex | Only in code | Needed recall code / cortex | Verifier |
|---|---|---|---|---|---|---|---|
| 71ad9f5e#0 | cortex | 181.7 s | 6,004 / 5,889 | 17 where_we_are lines (W10–W33) | P1–P7 (older Drayden identity lines), R1–R6 (last call's final turns) | n/a (no lines needed) | pass |
| 71ad9f5e#5 | fallback (audio guard kill) | 42.7 s until kill | 6,617 / – | – | – | n/a | not reached |
| 18 more | not run | | | | | | |

The code packet at the 8,000 cap drops where_we_are whole (6,004 tokens). The cortex packet kept 17 where_we_are lines and dropped the older pinned lines and the previous call's last turns instead.

## How it reads to me (turn 71ad9f5e#0)
Reading cold, not living a call on it. The ask was how the epicenter helps the two-model memory test.
- The cortex packet leads with the right things. Drayden's "the epicenter was, has been off" line, the epicenter port analysis and the epicenter load-order decision are the three lines I would want first for that question. The code packet has none of the where_we_are lines at all.
- But after its first three picks, the model mostly took runs of consecutive IDs (W10, W11, W12, W16, W17, W21 through W33, then P8 through P15). That looks more like filling than judging. Several of the picks (the poem-line note, "interrupting is never graceful") have nothing to do with this ask.
- It dropped the previous call's last six turns. For a first turn of a new call, I would have wanted at least the last two, because that is where "what were we just doing" lives.
- Net feel, one turn only: sharper at the top, noisier underneath, and slower than I could use live. Not enough to judge.

## Audio impact observed
- Before inference: an audio RED (PC mic and speaker feeds stalled) opened at 11:46:52 PM, while the model file was downloading (about 2.5 GB at about 40 MB/s) and before anything ran. I ran no inference until it resolved at 11:53:31 PM. The cause is not known. The alert said the PC capture/link was not sending, and similar REDs had opened at 10:56 PM and 11:21 PM before this work began. I cannot rule out the download's network load.
- During inference: a RED opened at 11:59:17 PM (pc_speaker feed stalled 60 s, connected=False, PC side; resolved 11:59:42). The guard killed the model server immediately. A second RED opened at 11:59:54 PM (box-side pull_speaker process not running; the supervisor restarted it). The model was already stopped by then.
- The two live speech recognizers (started 7:26 PM and 8:57 PM) kept running throughout. Free memory never ran out (about 6.0 GiB available with the server loaded).
- I cannot show that the model caused either RED. I also cannot rule it out: it added two busy threads at the lowest priority on a box already at load about 3.3 to 5.6. Another job was applying audio fixes at the same time.

## What needs Drayden's review
2. Whether generation speed (about 2.4 tok/s under call load) is acceptable for shadow-only use. It is not usable for live packets at this speed.
3. The consecutive-ID pattern: whether to try a prompt change first (ask for at most 12 IDs with one reason code each) or the smaller Qwen2.5-1.5B (2.4x faster, weaker).
4. Nothing is live. The shadow flag is OFF.
