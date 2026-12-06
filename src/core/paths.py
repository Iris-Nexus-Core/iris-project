"""Project-root constant for the Iris project (code review roadmap, Stage 2).

Purpose: one place that names the project root, so scripts stop repeating the
literal folder path. A later folder move then needs no edits in converted scripts.

PROJECT_ROOT is the folder that holds this file, resolved through symlinks
(today /workspace/iris; /workspace/opentrain is a symlink to it). Setting the
environment variable IRIS_PROJECT_ROOT to a non-empty path overrides it, which
lets tests point scripts at a scratch copy.

Derived constants are only the folders that many scripts share. Personal data
(tax, wage, resume, career) and the usage CSVs deliberately get no constant here.

How a script uses it:
  * a top-level script (same folder as this file):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from paths import PROJECT_ROOT
  * a script in a subfolder: load this file by its location with the short
    snippet in the CHANGELOG.md entry of 2026-11-24 (paths.py), so no sys.path
    change is needed and a same-named paths.py elsewhere
    (for example under branches/pilot-agent) can never be picked up by mistake.

Added 2026-11-24 (approved by Drayden on call 946137bc, 10:58 AM MST).
Git, the other half of Stage 2, is deferred (decision D-01).
"""
import os
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _root() -> Path:
    env = os.environ.get("IRIS_PROJECT_ROOT", "").strip()
    return Path(env).expanduser() if env else _HERE


PROJECT_ROOT: Path = _root()
AI_MEMORY: Path = PROJECT_ROOT / "ai-memory"
TRANSCRIPTS: Path = AI_MEMORY / "transcripts"
HOT: Path = AI_MEMORY / "hot"
JOBS: Path = PROJECT_ROOT / "jobs"
CORE: Path = PROJECT_ROOT / "core"                      # Stage 7 (2026-11-24): trunk scripts
BRANCHES: Path = PROJECT_ROOT / "branches"              # Stage 7: base-agent-beta, pilot-agent, pilot-agent-backups
PC_STAGING: Path = PROJECT_ROOT / "tools" / "pc-staging"  # Stage 7: pc, pc-new, pending-pc

IS_IRIS_PATHS = True  # marker so a loader can tell this file from other paths.py files

__all__ = ["PROJECT_ROOT", "AI_MEMORY", "TRANSCRIPTS", "HOT", "JOBS", "CORE", "BRANCHES", "PC_STAGING"]
