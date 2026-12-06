# SHL-001: what moved out of HOT_START, and where it is now

Nothing was deleted. Every line that left HOT_START is still in the table file it was built from; the live HOT_START keeps every line until the apply runs, and the apply backs it up first. `python3 verify_moved.py` checks this line by line (output: `data_moved_check.txt`: 115 live lines; 84 kept or blank; 25 moved to a pointer; 6 headers reworded; 0 lost).

## Moved behind a one-line pointer (the full text is unchanged in its source)

| What left HOT_START | Bytes, about | Where it is now | Pointer line in the candidate |
|---|---|---|---|
| where_we_are `### Design decisions` (6 items: Base vs Iris; patent intention; beta values; BH-20 hard rule; recovery shape; call-start order) | 850 | `ai-memory/hot/where_we_are.md` (unchanged) | `# Also in hot/where_we_are.md (read it when the topic comes up): Design decisions (6 items)` |
| 11 SERVER CALLS rows: recall_search, archive_stage, archive_copy, archive_sync, archive_summary, archive_status, archive_import, portable_self, usage_check, iris_responses, routines | 2,500 | `ai-memory/hot/server_calls.json` (unchanged); `hot_tables.py show server_calls` | `# Also in hot/server_calls.json (...): recall_search, ...` |
| 7 TOOL PATTERNS rows: pc_find_scoped, path_lookup, box_rg_unscoped, wakeparent_abort, executor_vs_inline, archive_3step, recall_memory_broad | 1,750 | `ai-memory/hot/tool_patterns.json` (unchanged); `hot_tables.py show tool_patterns` | `# Also in hot/tool_patterns.json (...): pc_find_scoped, ...` |

Kept in full: pc_python, hot_build, digest_rebuild (server calls used at call start or close-out), start_view (moved up into START HERE), ps_quoting and pc_shell_batch (the two PC Shell lessons).

## Moved up (same text, earlier position)

- start_view line: from SERVER CALLS (line 86 of 115) to START HERE, line 6. Its format is unchanged, so the freshness gate's H2 check still reads it.
- Last call recap: from a `# Last call recap:` comment on line 34 to `- last_call_recap:` on line 8. Same text.
- PRESENT SHAPE: lines 10-18. WHERE WE ARE and Open threads: lines 20-33.

## Moved down

- STANDING RULES, PREFERENCES, PATHS: after CONTINUITY (lines 53-75). Text unchanged.

## Added

- `## START HERE` heading and `- read_plan:` pointer line (about 250 B) to MEMORY_BOOTSTRAP's new "Call-start read plan" section.
- "call-start rows" wording in the two table headers.

## When it would shrink further (only if a future close-out overruns the caps)

The patched builder collapses, in this order, before it refuses: Philosophical threads to a pointer, then the two kept tool-pattern rows, then the three kept server-call rows. Each collapsed section is still in its table file. If the file is still over, it refuses and leaves the previous HOT_START in place, as today.

## Why the order matters even though the candidate fits one Read

In the live file, the recap (line 34), PRESENT SHAPE (36), Open threads (56) and start_view (86) all sit in the part a cut Read drops (it keeps about lines 1-33 and the last 12). In the candidate they are on lines 6-33, so they survive even if the file ever overruns again.
