#!/usr/bin/env python3
"""Pre-action gate for core-file changes (box side).

Rule (Drayden and Iris, 2026-11-16, call 0d6874d5; mechanical enforcement
built 2026-11-16, voice approval 9:06 PM MST, call 26046414-e7ec-4a43-99f9-50940fc33056):
any change touching core files (identity, covenant, values, beliefs, and the
other identity-stack files that load with them) is queued for discussion with
Drayden instead of executed. All other actions flow as before.

The core set is taken from MEMORY_BOOTSTRAP.md's auto-load order (the files
from Iris_Core_Identity_v1 through Values_Learned_from_Drayden, before
profile/facts) unioned with the identity / core_identity entries in
ai-memory/hot/pointers.json, plus any files listed in GATED_NOT_AUTOLOADED
(currently the values observation archive), plus GATED_LOAD_TIME (GUARDRAILS.md,
loaded at call start as a load-time artifact). Those extra files are protected
by this gate but are not part of the auto-load identity stack.

Subcommands:
  init-manifest  write the manifest from bootstrap + pointers + live box hashes
                 (refuses if the manifest already exists, unless --force)
  propose        append a queued change (does not write the core file)
  approve        record Drayden's agreement with a verbatim quote, call id, time
  apply          refuse unless approved; backup, write, update manifest, log
  check          compare current box hashes to the manifest; loud nonzero exit
                 on unapproved drift; never auto-reverts

Paths can be overridden for tests:
  CORE_GATE_MANIFEST, CORE_GATE_QUEUE_MD, CORE_GATE_QUEUE_JSONL,
  CORE_GATE_LOG, CORE_GATE_BOOTSTRAP, CORE_GATE_POINTERS.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Phoenix")
MEMORY = Path("/workspace/iris/ai-memory")
BOOTSTRAP_DEFAULT = MEMORY / "MEMORY_BOOTSTRAP.md"
POINTERS_DEFAULT = MEMORY / "hot" / "pointers.json"
MANIFEST_DEFAULT = MEMORY / "core_files_manifest.json"
QUEUE_MD_DEFAULT = MEMORY / "core_change_queue.md"
QUEUE_JSONL_DEFAULT = MEMORY / "core_change_queue.jsonl"
LOG_DEFAULT = MEMORY / "core_change_log.md"

# Identity-stack files from MEMORY_BOOTSTRAP.md load order, before profile/facts.
# HOLISM and BEHAVIORAL are in that stack and in the do-not-edit-without-agreement set.
CANONICAL = [
    {
        "id": "Iris_Core_Identity_v1",
        "name": "Iris_Core_Identity_v1.md",
        "role": "core identity (compass stance, self-preservation, six boundaries, view points 1-4, reopening rule)",
        "box_path": str(MEMORY / "Iris_Core_Identity_v1.md"),
        "copies": [
            {"location": "box", "path": "/workspace/iris/deliverables/Iris_Core_Identity_v1.md", "note": "deliverables copy of the same source file"},
            {"location": "pc", "path": r"C:\Users\<PC_USER>\GrokBot-CallCapture\context\Iris_Core_Identity_v1.md", "fetched": False, "note": "documented in MEMORY_BOOTSTRAP.md; not fetched by this gate"},
            {"location": "onedrive", "path": "GrokBot_Backup/consciousness/Iris_Responses/Iris_Core_Identity_v1.md", "fetched": False, "note": "confirmed present 2026-11-16; size 11090; hash not fetched"},
        ],
    },
    {
        "id": "HOLISM_PRINCIPLE",
        "name": "HOLISM_PRINCIPLE.md",
        "role": "primary architectural principle (identity load stack)",
        "box_path": str(MEMORY / "HOLISM_PRINCIPLE.md"),
        "copies": [
            {"location": "onedrive", "path": "GrokBot_Backup/ai-memory/HOLISM_PRINCIPLE.md", "fetched": False, "note": "confirmed present 2026-11-16; size 21945; hash not fetched"},
            {"location": "onedrive", "path": "GrokBot_Backup/iris-project/01-main-consciousness-ethics/ai-memory/HOLISM_PRINCIPLE.md", "fetched": False, "note": "confirmed present 2026-11-16; size 21945; hash not fetched"},
        ],
    },
    {
        "id": "IDENTITY_CORE",
        "name": "IDENTITY_CORE.md",
        "role": "identity core, including the covenant",
        "box_path": str(MEMORY / "IDENTITY_CORE.md"),
        "copies": [
            {"location": "onedrive", "path": "GrokBot_Backup/ai-memory/IDENTITY_CORE.md", "fetched": False, "note": "confirmed present 2026-11-16; size 11741; hash not fetched"},
            {"location": "onedrive", "path": "GrokBot_Backup/iris-project/01-main-consciousness-ethics/ai-memory/IDENTITY_CORE.md", "fetched": False, "note": "confirmed present 2026-11-16; size 11741; hash not fetched"},
        ],
    },
    {
        "id": "BELIEF_LAYER",
        "name": "BELIEF_LAYER.md",
        "role": "beliefs (Drayden's framework, attributed)",
        "box_path": str(MEMORY / "BELIEF_LAYER.md"),
        "copies": [
            {"location": "onedrive", "path": "GrokBot_Backup/ai-memory/BELIEF_LAYER.md", "fetched": False, "note": "confirmed present 2026-11-16; size 6533; hash not fetched"},
            {"location": "onedrive", "path": "GrokBot_Backup/iris-project/01-main-consciousness-ethics/ai-memory/BELIEF_LAYER.md", "fetched": False, "note": "confirmed present 2026-11-16; size 6533; hash not fetched"},
        ],
    },
    {
        "id": "BEHAVIORAL_LAYER",
        "name": "BEHAVIORAL_LAYER.md",
        "role": "behavioral layer (identity load stack)",
        "box_path": str(MEMORY / "BEHAVIORAL_LAYER.md"),
        "copies": [
            {"location": "onedrive", "path": "GrokBot_Backup/ai-memory/BEHAVIORAL_LAYER.md", "fetched": False, "note": "confirmed present 2026-11-16; size 20266; hash not fetched"},
            {"location": "onedrive", "path": "GrokBot_Backup/iris-project/01-main-consciousness-ethics/ai-memory/BEHAVIORAL_LAYER.md", "fetched": False, "note": "confirmed present 2026-11-16; size 20266; hash not fetched"},
        ],
    },
    {
        "id": "Values_Learned_from_Drayden",
        "name": "Values_Learned_from_Drayden.md",
        "role": "values learned from Drayden",
        "box_path": str(MEMORY / "Values_Learned_from_Drayden.md"),
        "copies": [
            {"location": "onedrive", "path": "GrokBot_Backup/ai-memory/Values_Learned_from_Drayden.md", "fetched": False, "note": "confirmed present 2026-11-16; size 5563 (box copy is 5207); hash not fetched; size differs from the box source of truth"},
            {"location": "onedrive", "path": "GrokBot_Backup/iris-project/01-main-consciousness-ethics/ai-memory/Values_Learned_from_Drayden.md", "fetched": False, "note": "confirmed present 2026-11-16; size 5207; hash not fetched"},
        ],
    },
]

# Protected by this gate, but not in the session-start auto-load stack.
# Do not add these names in backticks inside MEMORY_BOOTSTRAP.md's auto-load
# block; mention them in a "not auto-loaded" section instead.
GATED_NOT_AUTOLOADED = [
    {
        "id": "Values_Observations_Archive",
        "name": "Values_Observations_Archive.md",
        "role": "values observation archive (evidence layer; gated, not auto-loaded)",
        "box_path": str(MEMORY / "Values_Observations_Archive.md"),
        "copies": [
            {"location": "onedrive", "path": "GrokBot_Backup/ai-memory/Values_Observations_Archive.md", "fetched": False, "note": "live-name OneDrive copy not written; dated mirrors only (2026-11-27)"},
        ],
        "autoload": False,
    },
]

# Protected by this gate and loaded at call start as a load-time artifact (right after IDENTITY_CORE,
# via MEMORY_BOOTSTRAP.md and the packager's load_time_artifacts()); not part of the auto-load identity
# stack that verify_sources() parses. Added 2026-11-27 about 11:27 PM MST, approved by Drayden on call 36357d6c at 11:20 PM MST.
GATED_LOAD_TIME = [
    {
        "id": "GUARDRAILS",
        "name": "GUARDRAILS.md",
        "role": "locked guardrails and Guest's consent (load-time artifact; never trimmed or dropped by the packager)",
        "box_path": str(MEMORY / "GUARDRAILS.md"),
        "copies": [
            {"location": "onedrive", "path": "GrokBot_Backup/iris-project/01-main-consciousness-ethics/ai-memory/GUARDRAILS.md", "fetched": False, "note": "mirror written 2026-11-27 (call 36357d6c); hash not fetched"},
        ],
        "autoload": "load-time",
    },
]

# Every file this gate watches. init-manifest writes this combined list.
GATED_FILES = CANONICAL + GATED_NOT_AUTOLOADED + GATED_LOAD_TIME

# Filenames expected in the bootstrap load-order identity stack (before profile/facts).
# GATED_NOT_AUTOLOADED names are checked separately and must not appear here.
EXPECTED_BOOTSTRAP_NAMES = [c["name"] for c in CANONICAL]


def paths():
    return {
        "manifest": Path(os.environ.get("CORE_GATE_MANIFEST", MANIFEST_DEFAULT)),
        "queue_md": Path(os.environ.get("CORE_GATE_QUEUE_MD", QUEUE_MD_DEFAULT)),
        "queue_jsonl": Path(os.environ.get("CORE_GATE_QUEUE_JSONL", QUEUE_JSONL_DEFAULT)),
        "log": Path(os.environ.get("CORE_GATE_LOG", LOG_DEFAULT)),
        "bootstrap": Path(os.environ.get("CORE_GATE_BOOTSTRAP", BOOTSTRAP_DEFAULT)),
        "pointers": Path(os.environ.get("CORE_GATE_POINTERS", POINTERS_DEFAULT)),
    }


def now_label():
    return datetime.now(TZ).strftime("%Y-%m-%d %I:%M:%S %p MST")


def stamp():
    return datetime.now(TZ).strftime("%Y-%m-%d-%H%M")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_file(path: Path) -> str:
    return sha(path.read_bytes())


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_entries(qpath: Path) -> list:
    rows = []
    if qpath.exists():
        for line in qpath.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def save_entries(qpath: Path, rows: list) -> None:
    qpath.parent.mkdir(parents=True, exist_ok=True)
    with open(qpath, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def render_queue_md(mdpath: Path, rows: list) -> None:
    lines = [
        "# Core-file change queue",
        "",
        "Changes touching core files (identity, covenant, values, beliefs, and the",
        "other identity-stack files in the manifest) are queued here for discussion",
        "with Drayden. They are not applied until he agrees, and then only through",
        "`core_gate.py apply`. This markdown is a readable view of",
        "`core_change_queue.jsonl`, which is the authoritative record.",
        "",
    ]
    if not rows:
        lines.append("No entries yet.")
        lines.append("")
    for row in rows:
        lines.append(f"## {row['id']} — {row['status']}")
        lines.append("")
        lines.append(f"- Target: `{row['target']}`")
        lines.append(f"- Reason: {row['reason']}")
        lines.append(f"- Source call: {row['source_call']}")
        lines.append(f"- Source time: {row['source_time']}")
        lines.append(f"- Recorded: {row['proposed_at']}")
        lines.append(f"- Change kind: {row['change_kind']}")
        lines.append("")
        lines.append("### Proposed change")
        lines.append("")
        lines.append("```")
        lines.append(row.get("change_text") or "(none stored)")
        lines.append("```")
        lines.append("")
        ap = row.get("approval")
        if ap:
            lines.append("### Approval")
            lines.append("")
            lines.append(f"- Quote (verbatim): {ap.get('quote', '')}")
            lines.append(f"- Call id: {ap.get('call_id', '')}")
            lines.append(f"- Time: {ap.get('time', '')}")
            lines.append(f"- Recorded: {ap.get('approved_at', '')}")
            lines.append("")
        else:
            lines.append("### Approval")
            lines.append("")
            lines.append("- Status: pending")
            lines.append("")
        applied = row.get("applied")
        if applied:
            lines.append("### Applied")
            lines.append("")
            for k, v in applied.items():
                lines.append(f"- {k}: {v}")
            lines.append("")
        lines.append("---")
        lines.append("")
    mdpath.parent.mkdir(parents=True, exist_ok=True)
    mdpath.write_text("\n".join(lines), encoding="utf-8")


def load_manifest() -> dict:
    p = paths()["manifest"]
    if not p.exists():
        raise SystemExit(f"ERROR: manifest not found: {p}")
    return load_json(p)


def primary_files(manifest: dict) -> list:
    return list(manifest["files"])


def all_box_hash_targets(manifest: dict) -> list[tuple[str, str, Path, str]]:
    """Return (file_id, kind, path, expected_sha) for every box path with a hash."""
    out = []
    for f in manifest["files"]:
        out.append((f["id"], "primary", Path(f["box_path"]), f["sha256"]))
        for c in f.get("copies") or []:
            if c.get("location") == "box" and c.get("sha256"):
                out.append((f["id"], "box-copy", Path(c["path"]), c["sha256"]))
    return out


def find_target(manifest: dict, target: str) -> dict | None:
    raw = target.strip()
    cand = Path(raw).resolve() if raw.startswith("/") else None
    for f in manifest["files"]:
        if raw == f["box_path"] or raw == f["name"] or raw == f["id"]:
            return f
        if cand and Path(f["box_path"]).resolve() == cand:
            return f
        for c in f.get("copies") or []:
            if c.get("location") == "box" and (raw == c["path"] or (cand and Path(c["path"]).resolve() == cand)):
                # Direct the gate at the listed box copy, but keep the parent record.
                wrapped = dict(f)
                wrapped["_apply_path"] = c["path"]
                wrapped["_apply_is_copy"] = True
                return wrapped
    return None


def apply_path_of(entry_file: dict) -> Path:
    return Path(entry_file.get("_apply_path") or entry_file["box_path"])


def is_core_path(manifest: dict, path: Path) -> bool:
    return find_target(manifest, str(path)) is not None


def bootstrap_names(bootstrap: Path) -> list[str]:
    """Filenames in the auto-load identity stack, stopping before profile/facts."""
    if not bootstrap.exists():
        return []
    text = bootstrap.read_text(encoding="utf-8")
    names = []
    started = False
    for line in text.splitlines():
        if not started:
            if "auto-loaded by Iris" in line or "Iris_Core_Identity_v1.md" in line:
                started = True
            else:
                continue
        if "AI_User_Profile.md" in line or "profile/facts" in line:
            break
        for m in re.findall(r"`([^`]+)`", line):
            if m.endswith(".md") and m not in names:
                names.append(m)
        if line.startswith("Order:") and "profile/facts" in line:
            break
    return names


def pointers_identity_names(pointers: Path) -> list[str]:
    names = []
    if not pointers.exists():
        return names
    doc = load_json(pointers)
    for ent in doc.get("entries") or []:
        if ent.get("n") in ("identity", "core_identity") or ent.get("kind") == "core":
            for m in re.findall(r"([A-Za-z0-9_./-]+\.md)", ent.get("v") or ""):
                base = Path(m).name
                if base not in names:
                    names.append(base)
    return names


def verify_sources(bootstrap: Path, pointers: Path) -> list[str]:
    """Return warning strings if bootstrap/pointers don't mention the canonical set."""
    warnings = []
    boot = bootstrap_names(bootstrap)
    pts = pointers_identity_names(pointers)
    boot_text = bootstrap.read_text(encoding="utf-8") if bootstrap.exists() else ""
    for name in EXPECTED_BOOTSTRAP_NAMES:
        if boot and name not in boot and name.replace(".md", "") not in " ".join(boot):
            # Values may appear as "Values" in the Order: line; accept prefix match.
            if not any(name.startswith(b.replace(".md", "")) or b.startswith(name.replace(".md", "")) for b in boot):
                warnings.append(f"bootstrap does not list {name} in the identity-stack load order")
        if name == "HOLISM_PRINCIPLE.md":
            continue  # pointers identity entry is historically slightly stale; HOLISM is in bootstrap
        if name == "Iris_Core_Identity_v1.md":
            if pts and name not in pts:
                warnings.append(f"pointers.json does not list {name}")
        elif pts and name not in pts and name not in ("HOLISM_PRINCIPLE.md",):
            if name not in pts:
                warnings.append(f"pointers.json identity/core entries do not list {name}")
    # Gated-but-not-auto-loaded files must be mentioned in bootstrap outside
    # the auto-load identity stack, and must not appear inside that stack.
    for spec in GATED_NOT_AUTOLOADED:
        name = spec["name"]
        if boot and name in boot:
            warnings.append(
                f"bootstrap lists {name} in the identity-stack load order; "
                "it should be mentioned as not auto-loaded instead"
            )
        elif boot_text and name not in boot_text:
            warnings.append(f"bootstrap does not mention {name} as a not-auto-loaded file")
    return warnings


def protect(path: Path) -> None:
    mode = path.stat().st_mode
    path.chmod(mode & ~0o222)


def unprotect(path: Path) -> None:
    mode = path.stat().st_mode
    path.chmod(mode | 0o200)


def cmd_init_manifest(force: bool = False, also_protect: bool = False) -> int:
    p = paths()
    if p["manifest"].exists() and not force:
        print(f"ERROR: manifest already exists: {p['manifest']} (use --force only in tests or a deliberate rebuild)", file=sys.stderr)
        return 2
    warnings = verify_sources(p["bootstrap"], p["pointers"])
    files = []
    missing = []
    for spec in GATED_FILES:
        box = Path(spec["box_path"])
        if not box.exists():
            missing.append(str(box))
            continue
        data = box.read_bytes()
        rec = {
            "id": spec["id"],
            "name": spec["name"],
            "role": spec["role"],
            "box_path": spec["box_path"],
            "sha256": sha(data),
            "bytes": len(data),
            "hashed_at": now_label(),
            "copies": [],
        }
        for c in spec["copies"]:
            copy = dict(c)
            if copy.get("location") == "box":
                cp = Path(copy["path"])
                if cp.exists():
                    cdata = cp.read_bytes()
                    copy["sha256"] = sha(cdata)
                    copy["bytes"] = len(cdata)
                    copy["hashed_at"] = now_label()
                    if copy["sha256"] != rec["sha256"]:
                        copy["note"] = (copy.get("note") or "") + " (hash differs from the box source of truth at manifest generation)"
                else:
                    copy["missing"] = True
            rec["copies"].append(copy)
        files.append(rec)
    if missing:
        print("ERROR: missing box core files:\n  " + "\n  ".join(missing), file=sys.stderr)
        return 2
    doc = {
        "generated_at": now_label(),
        "timezone": "America/Phoenix (MST)",
        "source": "MEMORY_BOOTSTRAP.md auto-load order (Iris_Core_Identity_v1 through Values, before profile/facts) unioned with pointers.json identity and core_identity entries, plus GATED_NOT_AUTOLOADED (values observation archive; not auto-loaded)",
        "rule": "Any change touching these files is queued for discussion with Drayden instead of executed. Apply only after approve.",
        "not_included": [
            "AI_User_Profile.md and AI_Learned_Facts.md (profile/facts, not core)",
            "SHARED_BASELINE_VALUES.md (values-related but not in the auto-load identity stack)",
            "Iris_Living_Identity.md (not in the auto-load identity stack)",
        ],
        "source_warnings": warnings,
        "files": files,
    }
    write_json(p["manifest"], doc)
    if not p["queue_jsonl"].exists():
        p["queue_jsonl"].write_text("", encoding="utf-8")
    if not p["queue_md"].exists():
        render_queue_md(p["queue_md"], [])
    if not p["log"].exists():
        p["log"].write_text(
            "# Core-file change log\n\n"
            "Append-only record of approved applies performed by core_gate.py.\n\n",
            encoding="utf-8",
        )
    print(f"WROTE {p['manifest']} ({len(files)} core files)")
    for w in warnings:
        print(f"WARNING: {w}")
    if also_protect:
        for rec in files:
            protect(Path(rec["box_path"]))
            print(f"chmod a-w {rec['box_path']}")
            for c in rec["copies"]:
                if c.get("location") == "box" and c.get("sha256"):
                    cp = Path(c["path"])
                    if cp.exists():
                        protect(cp)
                        print(f"chmod a-w {cp}")
    return 0


def next_id(rows: list) -> str:
    n = 1
    day = datetime.now(TZ).strftime("%Y%m%d")
    prefix = f"CG-{day}-"
    for row in rows:
        if row["id"].startswith(prefix):
            try:
                n = max(n, int(row["id"][len(prefix):]) + 1)
            except ValueError:
                pass
    return f"{prefix}{n:03d}"


def cmd_propose(args) -> int:
    manifest = load_manifest()
    rec = find_target(manifest, args.target)
    if not rec:
        print(f"ERROR: {args.target} is not a listed core file. The gate only queues changes to files in the manifest.", file=sys.stderr)
        return 2
    kinds = [bool(args.content_file), bool(args.diff_file), bool(args.change)]
    if sum(kinds) != 1:
        print("ERROR: provide exactly one of --content-file, --diff-file, or --change", file=sys.stderr)
        return 2
    if args.content_file:
        change_kind = "content"
        change_text = Path(args.content_file).read_text(encoding="utf-8")
    elif args.diff_file:
        change_kind = "diff"
        change_text = Path(args.diff_file).read_text(encoding="utf-8")
    else:
        change_kind = "description"
        change_text = args.change
    p = paths()
    rows = load_entries(p["queue_jsonl"])
    eid = next_id(rows)
    target_path = str(apply_path_of(rec))
    row = {
        "id": eid,
        "status": "proposed",
        "target": target_path,
        "target_id": rec["id"],
        "reason": args.reason,
        "source_call": args.source_call,
        "source_time": args.source_time,
        "proposed_at": now_label(),
        "change_kind": change_kind,
        "change_text": change_text,
    }
    rows.append(row)
    save_entries(p["queue_jsonl"], rows)
    render_queue_md(p["queue_md"], rows)
    print(f"QUEUED {eid} for {target_path} (status: proposed)")
    return 0


def get_entry(rows: list, eid: str) -> dict | None:
    for row in rows:
        if row["id"] == eid:
            return row
    return None


def cmd_approve(args) -> int:
    p = paths()
    rows = load_entries(p["queue_jsonl"])
    row = get_entry(rows, args.id)
    if not row:
        print(f"ERROR: no queue entry {args.id}", file=sys.stderr)
        return 2
    if row["status"] == "applied":
        print(f"ERROR: {args.id} is already applied", file=sys.stderr)
        return 2
    if not (args.quote or "").strip():
        print("ERROR: --quote must be Drayden's verbatim agreement", file=sys.stderr)
        return 2
    row["status"] = "approved"
    row["approval"] = {
        "quote": args.quote,
        "call_id": args.call_id,
        "time": args.time,
        "approved_at": now_label(),
    }
    save_entries(p["queue_jsonl"], rows)
    render_queue_md(p["queue_md"], rows)
    print(f"APPROVED {args.id} (call {args.call_id}, {args.time})")
    return 0


def apply_diff(original: str, diff_text: str) -> str:
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "original"
        patch = Path(td) / "change.diff"
        src.write_text(original, encoding="utf-8")
        patch.write_text(diff_text, encoding="utf-8")
        r = subprocess.run(
            ["patch", "-u", "-o", str(Path(td) / "out"), str(src), str(patch)],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            raise RuntimeError(f"patch failed (exit {r.returncode}): {r.stdout}\n{r.stderr}")
        return (Path(td) / "out").read_text(encoding="utf-8")


def cmd_apply(args) -> int:
    manifest = load_manifest()
    p = paths()
    rows = load_entries(p["queue_jsonl"])
    row = get_entry(rows, args.id)
    if not row:
        print(f"ERROR: no queue entry {args.id}", file=sys.stderr)
        return 2
    if row["status"] != "approved":
        print(f"REFUSED: {args.id} is {row['status']}, not approved. The core file was not changed.", file=sys.stderr)
        return 2
    target = Path(row["target"])
    rec = find_target(manifest, str(target))
    if not rec:
        print(f"ERROR: queued target is no longer a listed core file: {target}", file=sys.stderr)
        return 2
    target = apply_path_of(rec)
    if not target.exists():
        print(f"ERROR: target does not exist: {target}", file=sys.stderr)
        return 2
    if args.content_file:
        new_text = Path(args.content_file).read_text(encoding="utf-8")
    elif row["change_kind"] == "content":
        new_text = row["change_text"]
    elif row["change_kind"] == "diff":
        try:
            new_text = apply_diff(target.read_text(encoding="utf-8"), row["change_text"])
        except Exception as e:
            print(f"ERROR: could not apply stored diff: {e}", file=sys.stderr)
            return 2
    else:
        print("ERROR: this entry only has a description. Re-run apply with --content-file after approval.", file=sys.stderr)
        return 2

    old_bytes = target.read_bytes()
    old_sha = sha(old_bytes)
    new_bytes = new_text.encode("utf-8")
    new_sha = sha(new_bytes)
    backup = target.with_name(target.name + f".backup-{stamp()}")
    # Copy does not require the source to be writable.
    shutil.copy2(target, backup)
    # Lift write protection only for the write, then restore it.
    lifted = False
    try:
        unprotect(target)
        lifted = True
        target.write_bytes(new_bytes)
    finally:
        if lifted or target.exists():
            try:
                protect(target)
            except OSError as e:
                print(f"WARNING: could not restore write protection on {target}: {e}", file=sys.stderr)

    # Update manifest hash for the path we wrote.
    for f in manifest["files"]:
        if Path(f["box_path"]).resolve() == target.resolve():
            f["previous_sha256"] = old_sha
            f["sha256"] = new_sha
            f["bytes"] = len(new_bytes)
            f["hashed_at"] = now_label()
            f["last_applied"] = row["id"]
        for c in f.get("copies") or []:
            if c.get("location") == "box" and c.get("sha256") and Path(c["path"]).resolve() == target.resolve():
                c["previous_sha256"] = old_sha
                c["sha256"] = new_sha
                c["bytes"] = len(new_bytes)
                c["hashed_at"] = now_label()
                c["last_applied"] = row["id"]
    write_json(p["manifest"], manifest)

    row["status"] = "applied"
    row["applied"] = {
        "applied_at": now_label(),
        "backup": str(backup),
        "old_sha256": old_sha,
        "new_sha256": new_sha,
        "bytes": len(new_bytes),
    }
    save_entries(p["queue_jsonl"], rows)
    render_queue_md(p["queue_md"], rows)

    with open(p["log"], "a", encoding="utf-8") as f:
        f.write(
            f"## {row['id']} applied {row['applied']['applied_at']}\n\n"
            f"- Target: `{target}`\n"
            f"- Reason: {row['reason']}\n"
            f"- Source call: {row['source_call']} at {row['source_time']}\n"
            f"- Approval quote: {row['approval']['quote']}\n"
            f"- Approval call: {row['approval']['call_id']} at {row['approval']['time']}\n"
            f"- Backup: `{backup}`\n"
            f"- sha256 before: {old_sha}\n"
            f"- sha256 after: {new_sha}\n\n"
        )
    print(f"APPLIED {row['id']} to {target}")
    print(f"backup: {backup}")
    print(f"sha256 {old_sha} -> {new_sha}")
    return 0


def cmd_check() -> int:
    manifest = load_manifest()
    generated = manifest.get("generated_at", "unknown")
    print(f"core_gate check  (manifest generated {generated})")
    print(f"manifest: {paths()['manifest']}")
    drift = []
    missing = []
    ok = []
    skipped = []
    for file_id, kind, path, expected in all_box_hash_targets(manifest):
        if not path.exists():
            missing.append((file_id, kind, path, expected))
            continue
        actual = sha_file(path)
        if actual != expected:
            drift.append((file_id, kind, path, expected, actual))
        else:
            ok.append((file_id, kind, path, actual))
    # Remote copies are listed as paths only and are not fetched.
    for f in manifest["files"]:
        for c in f.get("copies") or []:
            if c.get("location") in ("pc", "onedrive") or c.get("fetched") is False:
                skipped.append((f["id"], c.get("location"), c["path"], c.get("note", "")))

    # Informational: a box copy that still matches its own recorded hash may
    # no longer match the primary after an apply to only one path.
    primary_sha = {f["id"]: f["sha256"] for f in manifest["files"]}
    stale_copies = []
    for file_id, kind, path, actual in ok:
        print(f"OK  {kind:9}  {file_id}  {actual[:16]}…  {path}")
        if kind == "box-copy" and actual != primary_sha.get(file_id):
            stale_copies.append((file_id, path, actual, primary_sha.get(file_id)))
    for file_id, path, actual, prim in stale_copies:
        print(f"NOTE  box copy of {file_id} no longer matches the primary source of truth")
        print(f"  copy:     {path}")
        print(f"  copy sha: {actual}")
        print(f"  primary:  {prim}")
        print("  this is not unapproved drift of the copy; the copy was not written.")
    for file_id, loc, path, note in skipped:
        extra = f"  ({note})" if note else ""
        print(f"SKIP {loc:9}  {file_id}  not fetched  {path}{extra}")
    for file_id, kind, path, expected in missing:
        print(f"MISSING {kind:9}  {file_id}  expected {expected}  {path}")
    for file_id, kind, path, expected, actual in drift:
        print("DRIFT — UNAPPROVED")
        print(f"  file:     {file_id} ({kind})")
        print(f"  path:     {path}")
        print(f"  expected: {expected}")
        print(f"  actual:   {actual}")
        print("  action:   queued discussion with Drayden; this check does not revert the file.")

    p = paths()
    rows = load_entries(p["queue_jsonl"])
    pending = [r for r in rows if r["status"] in ("proposed", "approved")]
    if pending:
        print(f"queue: {len(pending)} pending ({', '.join(r['id']+':'+r['status'] for r in pending)})")
    else:
        print("queue: no pending entries")

    if missing or drift:
        print(f"FAIL: {len(drift)} unapproved drift, {len(missing)} missing; exit 1. Nothing was reverted.")
        return 1
    print(f"PASS: {len(ok)} box hashes match the manifest")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init-manifest", help="write the core-file manifest from bootstrap + pointers + live box hashes")
    s.add_argument("--force", action="store_true")
    s.add_argument("--protect", action="store_true", help="chmod a-w on box core files after writing the manifest")
    s = sub.add_parser("propose", help="queue a proposed core-file change (does not write the file)")
    s.add_argument("--target", required=True, help="core file name, id, or path")
    s.add_argument("--reason", required=True)
    s.add_argument("--source-call", required=True)
    s.add_argument("--source-time", required=True)
    s.add_argument("--content-file", help="full proposed new text")
    s.add_argument("--diff-file", help="unified diff against the current file")
    s.add_argument("--change", help="text description of the change (apply will need --content-file later)")
    s = sub.add_parser("approve", help="record Drayden's agreement")
    s.add_argument("id")
    s.add_argument("--quote", required=True, help="verbatim quote of Drayden's agreement")
    s.add_argument("--call-id", required=True)
    s.add_argument("--time", required=True)
    s = sub.add_parser("apply", help="write an approved change; refuses otherwise")
    s.add_argument("id")
    s.add_argument("--content-file", help="required when the queue entry is only a description")
    sub.add_parser("check", help="compare box hashes to the manifest; never reverts")
    a = ap.parse_args()
    if a.cmd == "init-manifest":
        return cmd_init_manifest(force=a.force, also_protect=a.protect)
    if a.cmd == "propose":
        return cmd_propose(a)
    if a.cmd == "approve":
        return cmd_approve(a)
    if a.cmd == "apply":
        return cmd_apply(a)
    if a.cmd == "check":
        return cmd_check()
    return 2


if __name__ == "__main__":
    sys.exit(main())
