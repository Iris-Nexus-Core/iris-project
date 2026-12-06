## Summary
<!-- What changes and why, in two or three sentences. -->

## Subsystem(s)
<!-- e.g. epicenter, closeout, voice-ownership -->

## Type
- [ ] feat  - [ ] fix  - [ ] docs  - [ ] test  - [ ] refactor  - [ ] chore

## Decision record
<!-- ADR number if this makes or changes a decision, or "none". -->

## Safety checklist
- [ ] Ships off by default, or the PR explains why not (ADR-0004)
- [ ] Live-state writers have a dry-run path and tests cannot touch live files (ADR-0011)
- [ ] `scripts/run_tests.sh` passes for the touched subsystem
- [ ] `python3 scripts/secret_scan.py` reports zero findings
- [ ] No personal data, memory contents, transcripts or credentials added
- [ ] `CHANGELOG.md` updated

## Rollback
<!-- How to revert: files, toggles, backups. -->
