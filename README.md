# Iris Project

Software for **Iris**, a persistent AI colleague that runs on a Linux box alongside a Windows PC and an Android phone. This repository holds the *program structure only*: code, architecture, decision records, engineering notes, tests and the change history. It is maintained as an ordinary engineering project.

> **What is not here.** Identity and values files, memory contents, the Awareness Core chain and packet data, the warm thread, epicenter buffer contents, call transcripts, research material, voice samples, personal material and every credential are deliberately excluded. Code that *reads or writes* those stores is included; the data is not. See [`docs/notes/EXPORT_SANITIZATION.md`](docs/notes/EXPORT_SANITIZATION.md).

## Architecture overview

```mermaid
flowchart LR
  subgraph PC[Windows PC]
    CAP[Capture apps<br/>call capture, IrisCapture]
    PCH[pc_host / audio features]
  end
  subgraph Phone[Android]
    AW[android-window]
    TU[text uplink]
    OA[owned capture app]
  end
  subgraph Box[Linux box]
    VM[voice monitor<br/>live capture]
    VO[voice ownership<br/>adapter, triage, TTS]
    CP[context packager<br/>api_loop, awareness_core_*]
    EP[epicenter<br/>buffer + closeout rebuild]
    CH[(Awareness Core chain<br/>packet, not in repo)]
    CO[close-out<br/>driver, queue, buffer]
    CR[continuity and recall<br/>memory_search, hot cache]
    TH[thread holder<br/>warm thread demon]
    TB[thinking box<br/>beat loop]
    PE[perception / audio<br/>cortex, enrich, supervisor]
    SH[self-heal<br/>keepalive, gated fixes]
  end
  CAP --> VM
  PCH --> PE
  OA --> PE
  TU --> VO
  AW --> VO
  VM --> EP
  VM --> TB
  VO --> CP
  CP <--> CH
  CP --> EP
  EP --> CH
  CO --> CH
  CO --> CR
  CR --> CP
  TH --> CR
  PE --> TB
  SH -.watches.-> VM
  SH -.watches.-> TH
```

Full narrative: [`docs/architecture/overview.md`](docs/architecture/overview.md).

## Subsystems

| Subsystem | Where | Doc |
|---|---|---|
| Voice relay / voice ownership | `src/voice-ownership/` (adapter, launcher, triage, tts, voice_layer, interrupt, live_cortex, context_cortex, shadow_*) | [voice-ownership](docs/architecture/voice-ownership.md) |
| Context packager | `src/voice-ownership/context_packager/` | [context-packager](docs/architecture/context-packager.md) |
| Epicenter | `src/core/epicenter*.py`, `src/epicenter-daemon/`, `src/epicenter-lifecycle/` | [epicenter](docs/architecture/epicenter.md) |
| Continuity and recall | `src/continuity/`, `src/hot-cache/`, `src/freshness-gate/`, `src/rolling-follower/`, `src/memory-provenance/` | [continuity-recall](docs/architecture/continuity-recall.md) |
| Close-out | `src/core/closeout.py`, `closeout_queue.py`, `src/closeout-driver/`, `src/closeout-buffer/`, `src/call-start-watcher/` | [closeout](docs/architecture/closeout.md) |
| Thread holder | `src/thread-holder/` | [thread-holder](docs/architecture/thread-holder.md) |
| Perception and audio | `src/perception/`, `src/perception-split/`, `src/audio-cortex/`, `src/audio-enrich/`, `src/audio-supervisor/`, `src/thinking-box/`, `src/cognitive-arch/` | [perception-audio](docs/architecture/perception-audio.md) |
| Android | `src/android-window/`, `src/android-text-uplink/`, `src/audio-cortex/owned-apps/android/` | [android](docs/architecture/android.md) |
| Capture apps | `src/capture-apps/`, `src/audio-cortex/owned-apps/windows/`, `tools/pc-staging/` | [capture-apps](docs/architecture/capture-apps.md) |
| Self-heal | `src/self-heal/`, `src/box-keepalive/` | [self-heal](docs/architecture/self-heal.md) |
| Base agent and evaluation | `src/base-agent/`, `src/conduct-eval/`, `src/iris-integration/`, `src/multi-instance/`, `src/anti-interruption-toggle/` | [overview](docs/architecture/overview.md#supporting-modules) |
| Measurement and planning | `src/efficiency-update/`, `src/load-probe/`, `src/context-regression/`, `src/roadmap-sweep/`, `src/mm-artifact/` | [overview](docs/architecture/overview.md#supporting-modules) |

## How to run

The code is a mirror of a live working folder. It was not repackaged for this first import, so modules still locate each other the way they do in production:

* `src/core/paths.py` defines `PROJECT_ROOT`. Set `IRIS_PROJECT_ROOT` to a working copy laid out like production (`core/`, `jobs/<subsystem>/`, `config/`, `ai-memory/`). In production `src/core` maps to `core/`, `src/<subsystem>` to `jobs/<subsystem>`, and `config/*.example.json` to `config/*.json`.
* Many scripts still hold absolute production paths (`/workspace/iris/...`, `/workspace/voice-monitor/...`). They are kept as-is so the history stays diff-able against the live tree; making them configuration is tracked in the roadmap. Windows-side paths use the placeholder `C:\Users\<PC_USER>\...`.
* Python 3.11+; most modules use the standard library only. Per-module requirements sit next to the module (`requirements*.txt`) where they exist.
* Tests: `scripts/run_tests.sh` runs every `test_*.py` it finds with `unittest`, each in its own process. Some tests need the production layout and will skip or fail outside it; see [`tests/README.md`](tests/README.md).
* Copy `config/*.example.json` to real config files outside the repo. Never commit real config, tokens or state.

## Repository conventions

* `main` is the stable branch; work happens on `feature/*`, `fix/*` or `docs/*` branches merged by pull request. Commits follow Conventional Commits. Releases are tagged `vX.Y.Z`. See [`CONTRIBUTING.md`](CONTRIBUTING.md).
* Architecture decisions are recorded as numbered ADRs in [`docs/decisions/`](docs/decisions/).
* `CHANGELOG.md` is the running engineering log carried over from the working folder (newest first, sanitized).
* History before the import commit is **reconstructed from dated backup files**, and every such commit says so. Method: [`docs/notes/HISTORY_RECONSTRUCTION.md`](docs/notes/HISTORY_RECONSTRUCTION.md).
* Run `python3 scripts/secret_scan.py` (and `gitleaks`) before every push. Nothing personal and no credential belongs in this repo.

## License

Proprietary. Copyright (c) 2026 the Iris project. All rights reserved. See [`LICENSE`](LICENSE).
