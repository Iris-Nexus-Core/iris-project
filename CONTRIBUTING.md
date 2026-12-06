# Contributing to the Iris Project

## Branches
* `main` holds stable, reviewed code. Do not commit to it directly.
* Branch from `main` and name the branch by intent:
  * `feature/<short-name>` for new capability
  * `fix/<short-name>` for bug fixes
  * `docs/<short-name>` for documentation and ADRs
  * `chore/<short-name>` for tooling and housekeeping
* An optional long-lived `develop` branch may be introduced later; until then feature branches merge straight into `main`.

## Commits
Use [Conventional Commits](https://www.conventionalcommits.org/): `type(scope): summary`.
Types: `feat`, `fix`, `docs`, `test`, `refactor`, `perf`, `chore`, `build`, `ci`. Scope is the subsystem folder, e.g. `feat(epicenter): ...`, `fix(closeout): ...`.
Reconstructed history uses the prefixes `history:` and `import:`; do not use them for new work.

## Pull requests
* Open a PR into `main` using the PR template. Link the ADR when the change makes or changes an architectural decision.
* Every PR must pass `scripts/run_tests.sh` for the touched subsystem and `python3 scripts/secret_scan.py` with zero findings.
* Behaviour changes ship **off by default** behind a config toggle unless the PR says why not (ADR-0004).
* Anything that writes live state (chain, packet, epicenter, memory) needs a dry-run path and a guard that keeps tests away from live files (ADR-0011).

## Releases
Tag `vMAJOR.MINOR.PATCH` on `main` and add a release entry to `CHANGELOG.md`.

## Never commit
Identity, values or memory files; chain or packet data; transcripts; audio; personal data; `.env` files, tokens, keys, passwords, tunnel URLs or notification topics. `.gitignore` blocks the common cases; the secret scan is the backstop.
