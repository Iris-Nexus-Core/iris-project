# Iris Project: architecture overview

Iris runs across three machines:

* **Linux box** (primary). Holds the project tree, the chain and memory stores (not in this repo), the daemons and almost all code.
* **Windows PC**. Runs capture apps, the audio feature host and staged helpers. Changes to the PC are staged in `tools/pc-staging/` and installed only with the owner's approval.
* **Android phone**. Reached through a reviewed command window (adb) and a text uplink; an owned capture app can stream audio features.

## Data flow in one call

1. A voice call happens in the Grok Bot app. The **voice monitor** (`src/capture-apps/voice-monitor`) writes every relayed line and reply to `live-capture/day-*.jsonl` within seconds.
2. The **thread holder** (`src/thread-holder`) tails that capture into an append-only, weighted warm thread; the **epicenter daemon** and **rolling follower** keep short-term buffers fresh.
3. At call start, `src/core/epicenter_open.py` prints the epicenter, the current chain packet and a raw window into the agent's context, read-only (ADR-0009).
4. The **context packager** (`src/voice-ownership/context_packager`) assembles what the voice path sees, under named levers and caps.
5. At call end, the **Awareness Core** commit (`awareness_core_chat.py` / `awareness_core_app_voice.py`) advances the chain packet by one cycle; the epicenter is rebuilt inside the same write lock and linked both ways (ADR-0007, ADR-0008). The **close-out** pipeline runs its critical path and queues deferred steps (ADR-0005).
6. **Continuity and recall** (`memory_search.py`, `recall.py`, the hot cache) answer "where were we" questions recall-first from verbatim records (ADR-0006).
7. **Self-heal** and **box keepalive** watch the daemons; fixes go through a gated, approve-first loop.

## Design rules that recur
* New behaviour ships **off** behind a config toggle (ADR-0004).
* Live-state writers have dry-run paths; tests cannot reach live files (ADR-0011).
* A mismatch is surfaced as a flag, not a hard failure, when refusing would lose data (ADR-0008).
* One project-root constant, `paths.py` (ADR-0002).

## Supporting modules
* `base-agent/` - reusable agent backbone (scaffolding, v0.1.0, not shippable).
* `conduct-eval/` - scored turn-taking evaluation protocol (TTCE-1).
* `iris-integration/`, `multi-instance/`, `memory-provenance/` - staging modules for integration, instance identity and provenance.
* `anti-interruption-toggle/` - scaffold toggle and branch comparison.
* `efficiency-update/`, `load-probe/`, `context-regression/` - measurement plans and probes.
* `roadmap-sweep/` - read-only weekly overseer of docs, tests and coverage.
* `mm-artifact/`, `canonical-move/`, `capture-venv-migration/` - one-off migrations and investigations.
