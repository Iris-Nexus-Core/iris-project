# Configuration examples

Each `*.example.json` here is a sanitized copy of a live config file. Copy it to `<name>.json` in the deployment's `config/` folder (outside git) and adjust.

* Real config files are ignored by `.gitignore`; only `*.example.json` is tracked.
* Machine-specific values use placeholders: `<PC_USER>` (Windows user folder), `<PC_HOSTNAME>`.
* Person alias groups for recall (`src/continuity/memory_search.py`) and speaker labels are site data and were removed or generalized for this export (the second speaker is called `guest`).
* Tokens, ingest tickets, tunnel URLs and notification topics are never stored in these files; they are created at run time or read from the environment.
