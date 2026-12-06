# Cognitive-architecture memory module (Findings 1, 3 and 7)

Approved for build by Drayden on voice call 8d6121ae, Tuesday, November 24, 2026, about 10:00 PM MST.
Built 2026-11-24 between about 10:01 and 10:30 PM MST. Shipped **OFF** (config/cognitive_arch.json).

## What is here

| File | What it does |
|---|---|
| `activation.py` | Finding 1 (ACT-R base-level activation as the method that computes memory weights) and Finding 3 (spreading activation, the formal recall trigger). Pure functions. |
| `surprise.py` | Finding 7 (prediction error as the summary-keeping signal). Pure functions. |
| `adapter.py` | Read-only bridge to the existing store (memory_weights.json, topics_index.json, MANIFEST, SUMMARIES.md, relay dumps) and a CLI: `status`, `weights`, `prime`, `audit`. |
| `cognitive_arch_toggle.py` | Reads config/cognitive_arch.json. Master `enabled` AND a per-finding flag. Env override `COGNITIVE_ARCH_ENABLED=1|0`. Missing config = OFF. |
| `../../tests/test_cognitive_arch.py` | 32 unit tests (top-level suite). |

## Enhancement, not replacement

The existing weighting in jobs/continuity/memory_weight.py is kept as is: distance D = calls/3 + days/7,
the 90-day importance half-life, the steps from focus (0 verbatim, 1 gist, 2 topic tag, 3 pointer only)
and the HIGH/MID importance override. The activation formula computes the weight:

    B      = ln( sum_j (D_j + 1) ** -0.5 )      one term per use/anchor of the memory
    D_eff  = exp(-(B + S) / 0.5) - 1            back onto the existing distance scale
    weight = (1 + 2 * I_eff) / (1 + D_eff)      A = ln(weight); retrieval threshold A >= ln(1/5)

With one use and no spreading, D_eff equals D exactly, so today's store (every memory has one use)
gets identical steps and weights. Tested on 200 random memories at three decay values and on the
live store. Differences only appear when a memory has extra anchors (the LEAD PRIORITY shape), when
spreading applies, or when the retrieval threshold holds a weak far memory at pointer only.

## Not connected (deliberately)

memory_weight.py render (memory_focus.md -> HOT_START), closeout.py and the live voice loop are
unchanged. `adapter.live_assess()` and `adapter.summary_keep_check()` are the seams a future hook would
call; with the toggle OFF they return the existing result or None. The store has no retrieval/use
history, so 'frequency' only counts if entries gain an optional `anchors` list (none do today).

## Deferred (no build without a talk first)

Finding 2 top-down weight, 4 Soar chunking, 5 episodic/semantic split, 6 appraisal emotion,
8 precision weighting, 9 Seth framing, 10 global workspace.

## Commands (read-only; print only)

    python3 jobs/cognitive-arch/adapter.py status
    python3 jobs/cognitive-arch/adapter.py weights [--focus "text"] [--no-threshold]
    python3 jobs/cognitive-arch/adapter.py prime "focus text" [-n 8]
    python3 jobs/cognitive-arch/adapter.py audit <call8> [--summary-file F]
