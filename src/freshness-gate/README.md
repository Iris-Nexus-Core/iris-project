# Freshness gate (standalone, read-only)

Built 2026-11-17 by Iris at Drayden's direction (proposal 2, `proposals/Round_2026-11-17.md`).

## Purpose
The next call starts by loading HOT_START and then the near-field digest. If either is out of date,
the call starts from an old view of the conversation, and nothing in the load itself says so. This gate
answers one question at close-out: "Will the next call load current memory?" It answers OK (exit 0) or
names exactly what is stale and why (exit 1 or 2).

## Terms
- **Digest**: `ai-memory/hot/near_field_digest.txt`, the canonical digest built on the box by `ai-memory/build_digest.py`
  (since 2026-11-18 ~9:30 PM MST, Drayden, voice call c772f89e). Before that it was `hot/near_field_digest.pc.txt`, a copy of the
  PC's `context\near_field_digest.txt` (both retired; the .pc.txt file is kept as history). A digest built from relay text names `relay-<id8>`.
- **Start view pointer**: the `start_view:` line in `ai-memory/hot/HOT_START.txt`, which says what to read first.
- **Old view**: `hot_window_start.txt` (~24-33 KB), replaced as the start load on 2026-11-14 8:32 PM MST.
- **Secured call log**: a call log recorded in `ai-memory/transcripts/MANIFEST.jsonl`.

## Usage
    python3 -B /workspace/iris/jobs/freshness-gate/freshness_gate.py            # real check, exit 0/1/2
    python3 -B .../freshness_gate.py --dry-run                                       # report only, always exit 0
    python3 -B .../freshness_gate.py --pc-copy F | --expect-sha S --expect-size N     # optional byte match against a second copy
All paths can be overridden (`--digest`, `--hot-start`, `--manifest`, `--summaries`, `--last-closed`, `--pc-copy`).

## Checks and the reason for each
| ID | Check | Why |
|----|-------|-----|
| D1 | digest exists (exit 2) | A missing digest means the next call has no near-field memory. |
| D2 | `# Built:` and `# Current call log:` headers readable (exit 2) | Without them freshness cannot be judged at all. |
| D3 | size 1,024-16,384 B | A tiny or oversized file signals a failed or runaway build. |
| D4 | digest names the newest call in MANIFEST **and** in SUMMARIES.md (numeric sequence order); a `relay-<id8>` digest fails if a secured log or SUMMARIES entry ended after the relay call | The Nov 15 fault: the digest named a two-day-old call. |
| D5 | Built time is after the named call's end (MANIFEST, SUMMARIES header, close flag; latest wins) | A build taken mid-call misses the last turns. |
| D6 | digest names the call in `last_call_closed.json` (a relay close flag that ended after the digest's call fails) | Close-out recorded a call as closed; the digest must include it. |
| T1 | Built time not in the future | Catches a wrong clock or a hand-edited header. |
| H1 | HOT_START exists, <= 16,384 B; warns at 90% | Over the cap, the tail can be cut at load. |
| H2 | HOT_START `start_view` names `near_field_digest.txt` and not `hot_window_start.txt` | The Nov 17 finding: the pointer still named the old view. |
| H3 | `start_view` does not read the retired PC copies (`PC Read`, `context\HOT_START.txt`, `context\near_field_digest.txt`) | 2026-11-18: call start reads the box copies only. |
| X1 | optional: digest matches a second copy by bytes, or a given sha/size | Only when supplied; no warning otherwise (no PC copy since 2026-11-18). |

## Read-only guarantee
The module only opens files for reading; no writes, moves, subprocesses, or network. A test asserts that
fixture files are byte- and mtime-identical after a run, and another scans the source for write calls.
Run with `python3 -B` to avoid writing a `.pyc` cache.

## Tests
    cd /workspace/iris/jobs/freshness-gate && python3 -B -m unittest discover -s tests -v
24 tests, temp fixtures only (fresh, stale-by-sequence, the Nov 15 replay, behind SUMMARIES, partial newer
log, numeric 99/100 order, missing, malformed, missing HOT_START, wrong pointer, absent pointer, cap,
hash/size mismatch, built-before-call-end, future Built, dry run, read-only).

## Other files
- `eval_existing_digest_check.py` / `eval_existing_output.txt`: read-only probe of the existing
  `archive_call.py digest-check` against the same scenarios.
- `dry_run_2026-11-17.txt`: dry-run report against the real `/workspace/iris` state.

## Not wired
Nothing calls this gate yet. Wiring it into close-out is proposed in
`proposals/Freshness_Gate_Closeout_Wiring_PROPOSAL_2026-11-17.md` for Drayden's approval.

## Unclosed-calls check and relay-only close-out (added 2026-11-18, Drayden's chat request 9:51 AM MST)

Four calls (4dc4af9c, f1bb41f1, b9504860, 2de6b802) went unclosed overnight on Nov 17-18. Two tools close that gap.
Backups of the files beside them: /workspace/iris/backups/closeout-safeguard-2026-11-18-0958/. No core file changed.

- `unclosed_calls.py` (read-only; config `unclosed_calls.json`). Run at the start of any call or build:
  `python3 /workspace/iris/jobs/freshness-gate/unclosed_calls.py [--strict] [--pc-list names.txt] [--json]`
  Lists every app relay call (voice-calls JSON) and every secured PC final log since `since` that has no SUMMARIES.md
  close-out; exit 1 if any. `--pc-list` (PC `Get-ChildItem logs -Name` output) also fails on PC logs not yet secured.
  Listed but not failing unless `--strict`: LIVE (partial only), FRAGMENT (no agent line and no app call overlapping),
  PENDING (relay-only block not yet topped up). Waivers live in the config and print on every run.
- `relay_closeout.py` (append-only): `dump <id8> [--from-file f]` -> transcripts/relay/<id8>.relay.txt (read-only, hashed);
  `summary <id8> f|-` -> `## relay-<id8> |` block marked "relay-only, PC log pending" (same fields as archive_call.py template, including Feel of the call and Side conversations; sets the close flag);
  `topup <id8> <pc-log> [note|-]` after `archive_call.py sync` -> `## <pc-log> |` block with "- Top-up of relay-<id8>:";
  `pending` lists relay blocks still waiting.
- Tests: `python3 -B -m unittest tests/test_unclosed_calls.py -v` (15 tests, incl. a read-only replay that proves the
  overnight miss would have been caught).
