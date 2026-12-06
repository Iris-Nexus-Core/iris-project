# How the pre-import history was reconstructed

The working folder was never under git (decision D-01 deferred it; see ADR-0001). Its real history survives in two kinds of dated artifact:

1. **Dated CHANGELOG backups** (`CHANGELOG.md.backup-YYYY-MM-DD-HHMM-<label>`, `CHANGELOG.md.backup-YYYYMMDD-HHMM-<label>`, `CHANGELOG.md.bak-YYYY-MM-DD-<label>`), about 80 files.
2. **Per-file backups** of program files made before each change (`<file>.backup-<timestamp>-pre-<label>`, `<file>.bak-<date>-<label>`).

A backup taken at time *T* before a change preserves the file as it was just before *T*. So a commit dated *T* containing that content is a truthful statement of what the file looked like at *T*.

## Method
* Collect every backup whose original file is part of this export (code, docs, config examples, CHANGELOG). Backups of excluded files are ignored.
* Date each backup from its file name (`YYYY-MM-DD-HHMM[SS]` or `YYYYMMDD-HHMM[SS]`, America/Phoenix, UTC-7). When the name carries only a date, the file's modification time is used and the commit body says so (`mtime (name gives date ... only)`).
* Skip backups whose names carry no date or an ambiguous suffix (13 files, e.g. `.backup-0655`, `.bak-2026-12-01b`).
* Group backups by minute, oldest first. Each group becomes one commit that writes those files (sanitized exactly like the current tree) with `GIT_AUTHOR_DATE` and `GIT_COMMITTER_DATE` set to that time. Groups whose content was identical to the previous state produced no commit (14 groups).
* Files appear in the history only once a dated backup of them exists, so early commits hold a partial tree. Files that never had a dated backup first appear in the import commit.
* Every reconstructed commit subject ends with `[reconstructed from dated backup]` and its body lists the source backup files and how each was dated. Labels that would reveal personal topics are shown as `[label withheld]`.
* After the last reconstructed commit comes `import: current program tree (2026-12-05)`, the first commit made at the time it describes, then the documentation commits.

## Result
* 228 reconstructed commits: 75 CHANGELOG snapshots (some also carry file backups) and 153 file-only snapshots.
* Date range: 2026-11-15 01:43 to 2026-12-05 18:47 (UTC-7).
* No commit or date exists without a backing file. Nothing was invented, re-ordered by hand or back-filled by guess.

## Caveats
* Backups only exist where a change was made carefully; quiet periods are gaps, not inactivity.
* Some backups share a timestamp with a different label, or their name time differs from their modification time. The name time is used because it records when the backup was taken.
* Sanitization (see `EXPORT_SANITIZATION.md`) was applied identically to every snapshot, so history and current tree are consistent with each other but not byte-identical to the private originals.
