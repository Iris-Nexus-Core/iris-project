# Architecture decision records

Format: one file per decision, `ADR-NNNN-title.md`, with date, status, context, decision, consequences and the CHANGELOG source it was derived from. Numbers are never reused; a changed decision gets a new ADR that supersedes the old one.

| ADR | Title | Date | Status |
|---|---|---|---|
| [ADR-0001](ADR-0001-track-the-program-in-git-as-the-iris-project.md) | Track the program in git as the Iris Project | 2026-12-05 | Accepted |
| [ADR-0002](ADR-0002-one-project-root-constant-paths-py.md) | One project-root constant (paths.py) | 2026-11-24 | Accepted |
| [ADR-0003](ADR-0003-close-out-driver-replaces-manual-close-outs-after-side-by-si.md) | Close-out driver replaces manual close-outs after side-by-side parity | 2026-11-24 | Accepted |
| [ADR-0004](ADR-0004-new-behaviour-ships-off-behind-a-config-toggle.md) | New behaviour ships off behind a config toggle | 2026-11-24 | Accepted |
| [ADR-0005](ADR-0005-two-stage-close-out-critical-path-plus-deferred-queue.md) | Two-stage close-out: critical path plus deferred queue | 2026-11-28 | Accepted |
| [ADR-0006](ADR-0006-recall-first-hot-cache-of-verbatim-records.md) | Recall-first hot cache of verbatim records | 2026-11-28 | Accepted |
| [ADR-0007](ADR-0007-rebuild-the-epicenter-at-each-chain-commit-carry-bounded-rec.md) | Rebuild the epicenter at each chain commit; carry bounded recent_raw | 2026-12-05 | Accepted |
| [ADR-0008](ADR-0008-two-way-linkage-between-epicenter-and-packet-flag-don-t-refu.md) | Two-way linkage between epicenter and packet; flag, don't refuse | 2026-12-05 | Accepted |
| [ADR-0009](ADR-0009-read-only-epicenter-open-read-at-app-call-start.md) | Read-only epicenter open-read at app call start | 2026-12-05 | Accepted |
| [ADR-0010](ADR-0010-store-the-owner-s-words-uncapped-drop-whole-entries-to-fit-b.md) | Store the owner's words uncapped; drop whole entries to fit byte caps | 2026-12-05 | Accepted |
| [ADR-0011](ADR-0011-dry-runs-can-never-write-the-live-epicenter.md) | Dry runs can never write the live epicenter | 2026-12-05 | Accepted |
| [ADR-0012](ADR-0012-rename-the-packet-file-to-awareness-chain-json-with-legacy-f.md) | Rename the packet file to awareness_chain.json with legacy fallback | 2026-12-05 | Accepted |
| [ADR-0013](ADR-0013-carry-chat-stretches-into-the-chain-archive-bookmark-close-o.md) | Carry chat stretches into the chain: archive, bookmark, close-out, catch-up | 2026-12-05 | Accepted |
| [ADR-0014](ADR-0014-the-60-hz-timing-window-stays-off.md) | The 60 Hz timing window stays off | 2026-12-05 | Accepted |
| [ADR-0015](ADR-0015-pre-merge-parity-check-practice.md) | Pre-merge parity check practice | 2026-11-24 | Accepted |

Dates are America/Phoenix (MST). ADRs were written on 2026-12-05 from the CHANGELOG entries they cite; they describe decisions already made, not new ones.
