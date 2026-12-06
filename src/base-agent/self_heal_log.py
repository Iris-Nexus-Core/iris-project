#!/usr/bin/env python3
"""Self-healing module log (box side).

Build item 4 of the agreed sequence: "Next structure improvement run:
self-healing module log" (Drayden, 2026-11-16 ~3:32 PM MST). Approved to
build together with item 3 on the voice call at 10:15 PM MST, call 902b72aa.

Rules from the notes: every self-healing entry captures what changed (the
unified diff) AND what was noticed that prompted it (the reasoning), as
richly as possible. Self-healing is at Iris's discretion; no hidden repairs;
this logging is part of standard logging.

Core-gate integration: a self-heal whose target is a core file (any file in
core_files_manifest.json) is routed to `core_gate.py propose` and is NEVER
applied by this tool, even with --apply. The log records the routing and the
gate's queue id.

Subcommands:
  heal         propose a repair; with --apply, back up and write a non-core file
  record       log a repair already made by hand (diff from a backup to now)
  track        add a non-core file to the tracked list (hash baseline)
  acknowledge  log a change made by another process to a tracked file and
               re-baseline it (still an entry; nothing is silent)
  check        flag tracked files whose current hash has no log entry
  verify       verify the append-only hash chain
  render       rewrite the markdown view from the jsonl

Every entry: id, timestamp (America/Phoenix), target, unified diff,
noticed, reasoning, trigger source, before and after sha256, backup path,
status / gate status, previous-entry hash and own entry hash (chain).

Paths can be overridden for tests:
  SELF_HEAL_LOG, SELF_HEAL_MD, SELF_HEAL_TRACKED, SELF_HEAL_CORE_GATE
  (path to core_gate.py). core_gate's own CORE_GATE_* overrides pass through.
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import argparse
import difflib
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Phoenix")
SCHEMA = "self_heal_log/1"
ROOT = Path(str(PROJECT_ROOT))
MEMORY = ROOT / "ai-memory"
LOG_DEFAULT = MEMORY / "self_heal_log.jsonl"
MD_DEFAULT = MEMORY / "self_heal_log.md"
TRACKED_DEFAULT = MEMORY / "self_heal_tracked.json"
GATE_DEFAULT = ROOT / "core" / "core_gate.py"
GENESIS = "0" * 64
MAX_DIFF_CHARS = 200_000


def paths() -> dict[str, Path]:
    return {
        "log": Path(os.environ.get("SELF_HEAL_LOG", LOG_DEFAULT)),
        "md": Path(os.environ.get("SELF_HEAL_MD", MD_DEFAULT)),
        "tracked": Path(os.environ.get("SELF_HEAL_TRACKED", TRACKED_DEFAULT)),
        "gate": Path(os.environ.get("SELF_HEAL_CORE_GATE", GATE_DEFAULT)),
    }


def now() -> datetime:
    return datetime.now(TZ)


def now_label() -> str:
    return now().strftime("%Y-%m-%d %-I:%M:%S %p MST")


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_file(p: Path) -> str | None:
    return sha_bytes(p.read_bytes()) if p.exists() else None


def read_text(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.exists() else ""


def unified(before: str, after: str, target: str) -> str:
    d = "".join(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f"a/{target}", tofile=f"b/{target}"))
    if len(d) > MAX_DIFF_CHARS:
        d = d[:MAX_DIFF_CHARS] + f"\n... [diff truncated at {MAX_DIFF_CHARS} chars; full before/after via backup_path and target]\n"
    return d


# ---- core gate ------------------------------------------------------------

def _gate_module():
    gp = paths()["gate"]
    spec = importlib.util.spec_from_file_location("core_gate_for_self_heal", gp)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # module import only; reads env at call time
    return mod


def is_core(target: Path) -> bool:
    gate = _gate_module()
    try:
        manifest = gate.load_manifest()
    except SystemExit:
        # No manifest: fail closed (treat as core) rather than risk a write.
        return True
    return gate.is_core_path(manifest, target)


def route_to_gate(target: Path, new_text: str, reason: str, call_id: str | None) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile("w", suffix=".proposed", delete=False, encoding="utf-8") as f:
        f.write(new_text)
        tmp = f.name
    try:
        cmd = [sys.executable, str(paths()["gate"]), "propose", "--target", str(target),
               "--reason", reason, "--source-call", call_id or "self-heal",
               "--source-time", now_label(), "--content-file", tmp]
        r = subprocess.run(cmd, capture_output=True, text=True, env=os.environ.copy())
    finally:
        os.unlink(tmp)
    out = (r.stdout + r.stderr).strip()
    qid = None
    for tok in out.split():
        if tok.startswith("CG-"):
            qid = tok
            break
    return {"returncode": r.returncode, "output": out, "queue_id": qid}


# ---- log ------------------------------------------------------------------

def load_entries() -> list[dict[str, Any]]:
    p = paths()["log"]
    rows = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def entry_hash(row: dict[str, Any]) -> str:
    body = {k: v for k, v in row.items() if k != "entry_sha256"}
    return sha_bytes(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def next_id(rows: list[dict[str, Any]]) -> str:
    prefix = f"SH-{now().strftime('%Y%m%d')}-"
    n = 1
    for r in rows:
        if r["id"].startswith(prefix):
            try:
                n = max(n, int(r["id"][len(prefix):]) + 1)
            except ValueError:
                pass
    return f"{prefix}{n:03d}"


def append(row: dict[str, Any]) -> dict[str, Any]:
    rows = load_entries()
    row = dict(row)
    row["schema"] = SCHEMA
    row["id"] = next_id(rows)
    row["seq"] = len(rows) + 1
    row["ts"] = now_label()
    row["ts_iso"] = now().isoformat()
    row["prev_entry_sha256"] = rows[-1]["entry_sha256"] if rows else GENESIS
    row["entry_sha256"] = entry_hash(row)
    p = paths()["log"]
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:  # append-only; never rewritten
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    render()
    return row


def render() -> None:
    rows = load_entries()
    L = ["# Self-healing log (view)", "",
         f"Rendered {now_label()} from `{paths()['log']}` (append-only, hash-chained). "
         "This view is regenerated; the jsonl is the record.", ""]
    if not rows:
        L.append("No entries yet.")
    for r in rows:
        L += [f"## {r['id']} · {r['ts']} · {r['kind']} · {r['status']}",
              f"- Target: `{r.get('target')}`" + (" (CORE: routed to core gate, not applied)" if r.get("target_is_core") else ""),
              f"- Trigger: {r.get('trigger_source') or '-'}" + (f" · call {r['call_id']}" if r.get("call_id") else ""),
              f"- Noticed: {r.get('noticed') or '-'}",
              f"- Reasoning: {r.get('reasoning') or '-'}",
              f"- Before sha256: {r.get('before_sha256') or '-'} · After sha256: {r.get('after_sha256') or '-'}"]
        if r.get("backup_path"):
            L.append(f"- Backup: `{r['backup_path']}`")
        if r.get("core_gate"):
            L.append(f"- Core gate: {r['core_gate'].get('queue_id') or '-'} (exit {r['core_gate'].get('returncode')})")
        if r.get("diff"):
            L += ["", "```diff", r["diff"].rstrip("\n"), "```"]
        else:
            L.append("- Diff: (none)")
        L.append("")
    p = paths()["md"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(L) + "\n", encoding="utf-8")


# ---- tracked files --------------------------------------------------------

def load_tracked() -> dict[str, Any]:
    p = paths()["tracked"]
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"schema": "self_heal_tracked/1", "files": {}}


def save_tracked(doc: dict[str, Any]) -> None:
    p = paths()["tracked"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def set_baseline(target: Path, sha: str | None, entry_id: str) -> None:
    doc = load_tracked()
    key = str(target)
    if key in doc["files"]:
        doc["files"][key]["sha256"] = sha
        doc["files"][key]["last_entry"] = entry_id
        doc["files"][key]["updated_at"] = now_label()
        save_tracked(doc)


def require_reasoning(args) -> str | None:
    if not (args.noticed or "").strip():
        return "--noticed is required (what was noticed that prompted this)"
    if not (args.reasoning or "").strip():
        return "--reasoning is required (why this change fixes it)"
    if not (args.trigger or "").strip():
        return "--trigger is required (where it was noticed: call, test, check, close-out...)"
    return None


def backup(target: Path) -> Path:
    b = target.with_name(f"{target.name}.selfheal-backup-{now().strftime('%Y-%m-%d-%H%M%S')}")
    n = 1
    while b.exists():
        b = target.with_name(f"{target.name}.selfheal-backup-{now().strftime('%Y-%m-%d-%H%M%S')}-{n}")
        n += 1
    shutil.copy2(target, b)
    return b


# ---- commands -------------------------------------------------------------

def cmd_heal(args) -> int:
    err = require_reasoning(args)
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2
    target = Path(args.target).resolve()
    new_text = Path(args.content_file).read_text(encoding="utf-8")
    before_text = read_text(target)
    before_sha = sha_file(target)
    diff = unified(before_text, new_text, str(target))
    base = {"kind": "heal", "target": str(target), "trigger_source": args.trigger,
            "noticed": args.noticed, "reasoning": args.reasoning, "call_id": args.call_id,
            "diff": diff, "before_sha256": before_sha}
    if is_core(target):
        gate = route_to_gate(target, new_text,
                             f"self-heal (routed): noticed: {args.noticed} | reasoning: {args.reasoning}",
                             args.call_id)
        row = append(dict(base, target_is_core=True, status="routed_to_core_gate",
                          after_sha256=sha_file(target), applied=False,
                          gate_status="proposed" if gate["returncode"] == 0 else "gate_error",
                          core_gate=gate))
        print(f"CORE FILE: routed to core_gate propose ({gate['queue_id'] or 'no id'}); NOT applied. Logged {row['id']}.")
        return 0 if gate["returncode"] == 0 else 3
    if not diff:
        row = append(dict(base, target_is_core=False, status="no_change", after_sha256=before_sha,
                          applied=False, gate_status="not_core"))
        print(f"no change: proposed content equals current. Logged {row['id']}.")
        return 0
    if not args.apply:
        row = append(dict(base, target_is_core=False, status="proposed", after_sha256=before_sha,
                          applied=False, gate_status="not_core"))
        print(f"PROPOSED (not applied; rerun with --apply). Logged {row['id']}.")
        return 0
    bpath = backup(target) if target.exists() else None
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(new_text, encoding="utf-8")
    after_sha = sha_file(target)
    row = append(dict(base, target_is_core=False, status="applied", after_sha256=after_sha,
                      applied=True, gate_status="not_core", backup_path=str(bpath) if bpath else None))
    set_baseline(target, after_sha, row["id"])
    print(f"APPLIED {target} (backup {bpath}). Logged {row['id']}.")
    return 0


def cmd_record(args) -> int:
    err = require_reasoning(args)
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2
    target = Path(args.target).resolve()
    before_file = Path(args.before_file)
    diff = unified(read_text(before_file), read_text(target), str(target))
    base = {"kind": "record", "target": str(target), "trigger_source": args.trigger,
            "noticed": args.noticed, "reasoning": args.reasoning, "call_id": args.call_id,
            "diff": diff, "before_sha256": sha_file(before_file), "after_sha256": sha_file(target),
            "backup_path": str(before_file.resolve())}
    if is_core(target):
        row = append(dict(base, target_is_core=True, status="refused_core", applied=None,
                          gate_status="core_file_edited_outside_gate"))
        print(f"REFUSED: {target} is a core file. Core changes go through core_gate.py; "
              f"run `archive_call.py core-check`. Logged {row['id']} for transparency.", file=sys.stderr)
        return 3
    row = append(dict(base, target_is_core=False, status="recorded", applied=True, gate_status="not_core"))
    set_baseline(target, base["after_sha256"], row["id"])
    print(f"RECORDED {target}. Logged {row['id']}.")
    return 0


def cmd_track(args) -> int:
    doc = load_tracked()
    added = []
    for raw in args.path:
        target = Path(raw).resolve()
        if not target.exists():
            print(f"ERROR: not found: {target}", file=sys.stderr)
            return 2
        if is_core(target):
            print(f"ERROR: {target} is a core file; core files are covered by core_gate check, not this list.", file=sys.stderr)
            return 3
        doc["files"][str(target)] = {"sha256": sha_file(target), "added_at": now_label(),
                                     "updated_at": now_label(), "last_entry": None, "note": args.note}
        added.append(str(target))
    save_tracked(doc)
    for a in added:
        print(f"TRACKED {a}")
    return 0


def cmd_acknowledge(args) -> int:
    target = Path(args.path).resolve()
    doc = load_tracked()
    if str(target) not in doc["files"]:
        print(f"ERROR: {target} is not tracked", file=sys.stderr)
        return 2
    if not (args.reason or "").strip():
        print("ERROR: --reason is required", file=sys.stderr)
        return 2
    prev = doc["files"][str(target)]["sha256"]
    diff = unified(read_text(Path(args.before_file)), read_text(target), str(target)) if args.before_file else ""
    row = append({"kind": "acknowledge", "target": str(target), "target_is_core": False,
                  "status": "acknowledged", "trigger_source": args.trigger or "check",
                  "noticed": f"tracked file hash changed ({(prev or '-')[:12]}… -> {(sha_file(target) or '-')[:12]}…) without a self-heal entry",
                  "reasoning": args.reason, "call_id": args.call_id, "diff": diff,
                  "diff_note": None if diff else "no before-file supplied; diff not reconstructable",
                  "before_sha256": prev, "after_sha256": sha_file(target), "applied": None,
                  "gate_status": "not_core", "backup_path": str(Path(args.before_file).resolve()) if args.before_file else None})
    set_baseline(target, row["after_sha256"], row["id"])
    print(f"ACKNOWLEDGED {target}; re-baselined. Logged {row['id']}.")
    return 0


def cmd_check(_args) -> int:
    doc = load_tracked()
    files = doc.get("files", {})
    flagged = []
    print(f"self_heal check  ({len(files)} tracked non-core files; list: {paths()['tracked']})")
    for key, meta in sorted(files.items()):
        cur = sha_file(Path(key))
        if cur is None:
            flagged.append(key)
            print(f"MISSING   {key}")
        elif cur != meta.get("sha256"):
            flagged.append(key)
            print(f"UNLOGGED  {key}  baseline {str(meta.get('sha256'))[:12]}…  now {cur[:12]}…  (no self-heal entry for this change)")
        else:
            print(f"OK        {key}")
    chain_ok, msg = verify_chain()
    print(f"chain: {msg}")
    if flagged or not chain_ok:
        print(f"FLAG: {len(flagged)} tracked file(s) changed without a log entry" + ("" if chain_ok else "; log chain broken"))
        print("Fix by logging it: `self_heal_log.py record --before-file <backup> ...` if it was a repair, or "
              "`self_heal_log.py acknowledge --path ... --reason ...` if another process made it. Nothing is reverted.")
        return 1
    print("PASS: every tracked file matches its last logged state")
    return 0


def verify_chain() -> tuple[bool, str]:
    rows = load_entries()
    prev = GENESIS
    for r in rows:
        if r.get("prev_entry_sha256") != prev:
            return False, f"broken at {r.get('id')} (prev hash mismatch)"
        if entry_hash(r) != r.get("entry_sha256"):
            return False, f"broken at {r.get('id')} (entry altered)"
        prev = r["entry_sha256"]
    return True, f"OK ({len(rows)} entries)"


def cmd_verify(_args) -> int:
    ok, msg = verify_chain()
    print(f"chain: {msg}")
    return 0 if ok else 1


def cmd_render(_args) -> int:
    render()
    print(f"rendered {paths()['md']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def why(s):
        s.add_argument("--noticed", required=True, help="what was noticed that prompted the repair")
        s.add_argument("--reasoning", required=True, help="why this change fixes it")
        s.add_argument("--trigger", required=True, help="source: call id/turn, test, check, close-out...")
        s.add_argument("--call-id")

    s = sub.add_parser("heal", help="propose (or --apply) a repair")
    s.add_argument("--target", required=True)
    s.add_argument("--content-file", required=True, help="full proposed new text")
    s.add_argument("--apply", action="store_true", help="write it (non-core only; core files always route to the gate)")
    why(s)
    s = sub.add_parser("record", help="log a repair already made (diff from a backup)")
    s.add_argument("--target", required=True)
    s.add_argument("--before-file", required=True)
    why(s)
    s = sub.add_parser("track", help="add non-core files to the tracked list")
    s.add_argument("path", nargs="+")
    s.add_argument("--note")
    s = sub.add_parser("acknowledge", help="log another process's change to a tracked file and re-baseline")
    s.add_argument("--path", required=True)
    s.add_argument("--reason", required=True)
    s.add_argument("--before-file")
    s.add_argument("--trigger")
    s.add_argument("--call-id")
    sub.add_parser("check", help="flag tracked files changed without a log entry")
    sub.add_parser("verify", help="verify the hash chain")
    sub.add_parser("render", help="rewrite the markdown view")
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    return {"heal": cmd_heal, "record": cmd_record, "track": cmd_track, "acknowledge": cmd_acknowledge,
            "check": cmd_check, "verify": cmd_verify, "render": cmd_render}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
