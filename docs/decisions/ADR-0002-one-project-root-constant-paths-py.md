# ADR-0002: One project-root constant (paths.py)

* **Date:** 2026-11-24
* **Status:** Accepted
* **Source:** CHANGELOG 2026-11-24, 11:02 AM to 11:09 AM MST, "Project-root constant, paths.py"; 3:54 PM "paths.py fallback loader"

## Context
Scripts spelled out the project folder literally; one folder move edited 370 lines.

## Decision
`paths.py` holds `PROJECT_ROOT` (overridable by `IRIS_PROJECT_ROOT`) and a few shared derived folders. Subfolder scripts load it by location so a same-named file elsewhere cannot be picked up. Personal-data folders get no constant.

## Consequences
Folder moves need no edits in converted scripts; tests can point at a scratch copy. Some scripts still hard-code paths (tracked).
