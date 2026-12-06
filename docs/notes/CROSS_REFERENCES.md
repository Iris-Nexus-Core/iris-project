# Cross-references (code side)

How code-side work is identified so that external research records can point at it. Nothing in this repository points outward to research records.

| Element | Source | Notes |
|---|---|---|
| Commit SHA | GitHub (platform) | Cite the full SHA when referring to observed behaviour. |
| Tag `vX.Y.Z` | GitHub tag (platform), versioning scheme (Iris) | Tag every release that external records may cite. |
| Issue / PR `#N` | GitHub (platform) | Work items and reviews. |
| `ADR-NNNN` | `docs/decisions/` (Iris) | Engineering reason for a decision; never cites research records. |
| Labels | GitHub labels (platform), vocabulary (Iris) | Subsystem: `voice-ownership`, `context-packager`, `epicenter`, `continuity-recall`, `closeout`, `thread-holder`, `perception-audio`, `android`, `capture-apps`, `self-heal`. Kind: `bug`, `enhancement`, `docs`, `test`, `adr`, `safety`. Status: `draft`, `active`, `closed`, `superseded`. |

Rules (Iris):
1. References are one-way: external records may cite a SHA, tag, ADR or issue here; this repository never cites them.
2. Never reference a branch name from outside; branches move.
3. Personal data, transcripts and memory contents never enter this repository.
