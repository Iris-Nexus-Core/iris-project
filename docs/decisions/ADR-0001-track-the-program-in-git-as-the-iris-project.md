# ADR-0001: Track the program in git as the Iris Project

* **Date:** 2026-12-05
* **Status:** Accepted
* **Source:** Approved by the owner on a live call, 2026-12-05 about 8:11 PM MST (two-repo structure; name chosen 8:16 PM MST). Supersedes decision D-01 (Git deferred), recorded in CHANGELOG 2026-11-24 "Project-root constant, paths.py"

## Context
The working folder was never under version control; the Git half of code-review Stage 2 was deferred as D-01 (CHANGELOG 2026-11-24, 11:02 AM MST). History lived in CHANGELOG.md and dated `.backup-*` / `.bak-*` copies.

## Decision
Keep the program structure in a private GitHub repository named `iris-project`, with ADRs, a conventional layout, Conventional Commits and tags. Identity, memory, chain data and personal material stay out. Pre-import history is reconstructed only from dated backups and labelled as such.

## Consequences
Diffs, reviews and rollbacks become routine. The live folder remains the runtime; the repo is a sanitized mirror until code is repackaged to run from it.
