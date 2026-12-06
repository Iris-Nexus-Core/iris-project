# Export sanitization

This repository is a filtered, sanitized export of a private working folder. The same deterministic rules apply to the current tree and every reconstructed snapshot.

## Included
Program files only: Python, shell, PowerShell, batch, Kotlin/Gradle, JavaScript/HTML/CSS, engineering Markdown (READMEs, design notes, plans, build notes), requirements files, and sanitized `config/*.example.json`.

## Excluded (never exported)
* Identity and values files, memory stores (`ai-memory/`), notes, consents, contemplation journals.
* Awareness Core chain and packet data, warm thread contents, epicenter buffers and closed copies, hot-cache segments.
* Call transcripts, call files, live capture, chat archives, verbatim test outputs and assembled-context samples.
* Research and study material, essays, analyzed posts.
* Voice samples and voice profile; audio, video, model weights, wheels, binaries.
* Anything about family members, other people, money, vehicles, health, job search or résumés; personal side projects.
* Virtual environments, `__pycache__`, `node_modules`, vendored third-party libraries, logs, state and runtime JSON/JSONL.
* Backup copies (`.backup-*`, `.bak*`, `.prev`, `.staged`) except as the source of reconstructed history.

## Transformations
* Owner's legal name and surname -> `the owner` / `owner`; contact details -> `<OWNER_EMAIL>`, `<OWNER_PHONE>`.
* Windows user folder -> `C:\Users\<PC_USER>`; PC host name -> `<PC_HOSTNAME>`; notification topics -> `<NTFY_TOPIC>`.
* The second household speaker label -> `guest` (code, config keys and file names, e.g. `guest_on.bat`). Other personal names -> `PersonB`..`PersonF`, `pilot` (for a helper-agent profile name). Relationship words -> `relative` / `spouse`.
* Person alias groups in `src/continuity/memory_search.py` replaced by a placeholder comment.
* In Markdown and CHANGELOG, whole lines that touch personal topics are dropped.
* Short fake test-fixture addresses -> `example.com` / `example.net` addresses.

Because of the renames, the export is internally consistent but its config keys (e.g. `guest_*`) differ from the private deployment.

## Secret scanning
`scripts/secret_scan.py` (regex) and `gitleaks` must both report zero findings before a push. Deliberately fake test fixtures are allow-listed by exact string in `scripts/secret_scan.py`; one gitleaks false positive (a dictionary key in `live_cortex/evaladj.py`) is allow-listed in `.gitleaks.toml`.
