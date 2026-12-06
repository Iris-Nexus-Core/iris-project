#!/usr/bin/env python3
"""Self-heal loop with Drayden as the gate (box side).

The loop: Iris finds a clear issue with a logical fix -> (1) logs the diagnosis
with evidence (propose) -> (2) states in one or two plain sentences what she
would do and why (the proposal's "statement") -> (3) asks Drayden for a go ->
(4) applies only after his recorded yes (approve, then apply), backing up first,
then verifies and logs the result, or rolls back.

Agreed on voice call 8439a962, 2026-11-17 ~12:50 PM MST. Drayden is the gate.
No autonomous apply exists in this tool. Outcome data (was the diagnosis right,
did the fix hold, was a rollback needed) is recorded per entry so a later
trust / graduation criterion can be designed from real history (see README).

Reuses, does not duplicate:
  * jobs/base-agent/self_heal_log.py  - every file change made by `apply` or
    `rollback` is mirrored there with its `record` subcommand, so that log stays
    the single history of file changes. This loop's own log holds the decision
    trail (diagnosis, statement, approval, verification, outcome).
  * core_gate.py - its manifest decides what is a core file. Core files are
    never written here; `propose` refuses them and points at core_gate.py.

Subcommands
  propose   log diagnosis + evidence + statement + staged changeset (no write)
  approve   record Drayden's yes (who, verbatim quote, call id, time)
  decline   record Drayden's no
  apply     refuse unless approved; back up, write, run post-apply steps, log
  verify    run the entry's verify commands; log pass/fail (--rollback-on-fail)
  rollback  restore the backups taken by apply; log it
  outcome   record trust data (diagnosis right? fix held? notes)
  list      pending entries (default) or --all
  show      one entry's folded state
  stats     outcome counts per category (read-only)
  verify-chain / render

Paths can be overridden for tests:
  SELF_HEAL_LOOP_DIR   (log/, backups/ live under it; default this folder)
  SELF_HEAL_LEGACY     path to self_heal_log.py, or "off" to skip mirroring
  CORE_GATE_*          pass through to core_gate.py (manifest location)
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Phoenix")
SCHEMA = "self_heal_loop/1"
HERE = Path(__file__).resolve().parent
ROOT = Path(str(PROJECT_ROOT))
CORE_GATE = ROOT / "core" / "core_gate.py"
LEGACY_DEFAULT = ROOT / "jobs" / "base-agent" / "self_heal_log.py"
GENESIS = "0" * 64
APPROVERS = {"Drayden"}          # the gate; nobody else's yes counts
AUTONOMY = "drayden_gate"        # only mode that exists; recorded on every entry
MAX_STATEMENT_WORDS = 60
OUT_CAP = 4000


# ---- basics ---------------------------------------------------------------

def base_dir() -> Path:
    return Path(os.environ.get("SELF_HEAL_LOOP_DIR", HERE))


def log_path() -> Path:
    return base_dir() / "log" / "self_heal_loop.jsonl"


def md_path() -> Path:
    return base_dir() / "log" / "SELF_HEAL_LOOP.md"


def now() -> datetime:
    return datetime.now(TZ)


def now_label() -> str:
    return now().strftime("%Y-%m-%d %-I:%M:%S %p MST")


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_file(p: Path) -> str | None:
    p = Path(p)
    return sha_bytes(p.read_bytes()) if p.is_file() else None


def die(msg: str, code: int = 2) -> int:
    print(f"REFUSED: {msg}", file=sys.stderr)
    return code


# ---- log (append-only, hash-chained) ---------------------------------------

def load_events() -> list[dict]:
    p = log_path()
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def event_hash(ev: dict) -> str:
    body = {k: v for k, v in ev.items() if k != "event_sha256"}
    return sha_bytes(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def append(ev: dict) -> dict:
    evs = load_events()
    ok, why = check_chain(evs)
    if not ok:
        raise SystemExit(f"REFUSED: log chain is broken ({why}); nothing appended. Investigate before writing.")
    ev = dict(ev, schema=SCHEMA, seq=len(evs) + 1, ts=now_label(), ts_iso=now().isoformat(),
              prev_event_sha256=evs[-1]["event_sha256"] if evs else GENESIS)
    ev["event_sha256"] = event_hash(ev)
    p = log_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:   # append-only; never rewritten
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    render()
    return ev


def check_chain(evs: list[dict]) -> tuple[bool, str]:
    prev = GENESIS
    for i, ev in enumerate(evs, 1):
        if ev.get("prev_event_sha256") != prev:
            return False, f"event {i}: prev hash mismatch"
        if event_hash(ev) != ev.get("event_sha256"):
            return False, f"event {i}: content hash mismatch (edited after writing?)"
        prev = ev["event_sha256"]
    return True, f"{len(evs)} events, chain intact"


# ---- folded state ------------------------------------------------------------

def fold(evs: list[dict] | None = None) -> dict[str, dict]:
    evs = load_events() if evs is None else evs
    st: dict[str, dict] = {}
    for ev in evs:
        eid = ev["entry"]
        if ev["kind"] == "propose":
            st[eid] = {"id": eid, "proposal": ev, "state": "awaiting_approval", "approval": None,
                       "apply": None, "verifications": [], "rollbacks": [], "outcomes": [], "decline": None}
            continue
        s = st.get(eid)
        if s is None:
            continue
        k = ev["kind"]
        if k == "approve":
            s["approval"], s["state"] = ev, "approved"
        elif k == "decline":
            s["decline"], s["state"] = ev, "declined"
        elif k == "apply":
            s["apply"] = ev
            s["state"] = "applied" if ev.get("result") == "applied" else "apply_failed_rolled_back"
            if ev.get("result") != "applied":
                s["approval"] = None          # a yes covers one attempt
        elif k == "verify":
            s["verifications"].append(ev)
            if s["state"] in ("applied", "verified", "verify_failed"):
                s["state"] = "verified" if ev["passed"] else "verify_failed"
        elif k == "rollback":
            s["rollbacks"].append(ev)
            s["state"], s["approval"] = "rolled_back", None
        elif k == "outcome":
            s["outcomes"].append(ev)
            if s["state"] == "verified":
                s["state"] = "closed"
    return st


PENDING = ("awaiting_approval", "approved", "applied", "verify_failed", "verified")


# ---- core gate / legacy mirror ----------------------------------------------

def core_set() -> set[str] | None:
    """Box paths of core files per core_gate's manifest; None if unreadable (fail closed)."""
    try:
        spec = importlib.util.spec_from_file_location("core_gate_for_loop", CORE_GATE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        man = mod.load_manifest()
        return {str(Path(p).resolve()) for p in _manifest_paths(man)}, mod, man
    except (SystemExit, Exception):  # noqa: BLE001
        return None


def _manifest_paths(man: dict) -> list[str]:
    out = []
    for f in man.get("files", []):
        if f.get("box_path"):
            out.append(f["box_path"])
        for c in f.get("copies", []) or []:
            if isinstance(c, dict) and c.get("location") == "box" and c.get("path"):
                out.append(c["path"])
    return out


def is_core(p: Path) -> bool:
    cs = core_set()
    if cs is None:
        return True                       # no manifest -> treat as core (fail closed)
    paths, mod, man = cs
    rp = str(Path(p).resolve())
    if rp in paths:
        return True
    try:
        return bool(mod.is_core_path(man, Path(rp)))
    except Exception:  # noqa: BLE001
        return False


def mirror_legacy(target: Path, before_file: Path, entry: str, what: str) -> str:
    leg = os.environ.get("SELF_HEAL_LEGACY", str(LEGACY_DEFAULT))
    if leg == "off" or not Path(leg).is_file():
        return "skipped"
    r = subprocess.run([sys.executable, leg, "record", "--target", str(target), "--before-file", str(before_file),
                        "--noticed", f"self-heal loop {entry}: {what}",
                        "--reasoning", f"applied through the gated loop (jobs/self-heal) after Drayden's recorded yes; see {entry}",
                        "--trigger", f"self-heal loop {entry}"], capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()[:300] or f"rc={r.returncode}"


# ---- helpers -------------------------------------------------------------------

def sentences(s: str) -> int:
    return len([x for x in re.split(r"(?<=[.!?])\s+", s.strip()) if x])


def run_cmds(cmds: list[list[str]], label: str) -> tuple[bool, list[dict]]:
    res, ok = [], True
    for c in cmds:
        r = subprocess.run(c, capture_output=True, text=True)
        out = (r.stdout + r.stderr)
        res.append({"cmd": c, "rc": r.returncode, "output_tail": out[-OUT_CAP:]})
        print(f"[{label}] rc={r.returncode} :: {' '.join(c)}")
        if r.returncode != 0:
            ok = False
            break
    return ok, res


def restore(backups: list[dict]) -> list[dict]:
    done = []
    for b in backups:
        live = Path(b["live"])
        if b["backup"] is None:            # file did not exist before apply
            if live.exists():
                live.unlink()
            done.append({"live": b["live"], "restored": "removed (did not exist before apply)"})
            continue
        bp = Path(b["backup"])
        if sha_file(bp) != b["sha256"]:
            done.append({"live": b["live"], "restored": "SKIPPED: backup hash mismatch"})
            continue
        shutil.copy2(bp, live)
        done.append({"live": b["live"], "restored": "ok", "sha256": sha_file(live)})
    return done


# ---- commands -------------------------------------------------------------------

def cmd_propose(a) -> int:
    if sentences(a.statement) > 2 or len(a.statement.split()) > MAX_STATEMENT_WORDS:
        return die(f"--statement must be one or two plain sentences (<= {MAX_STATEMENT_WORDS} words); it is what Drayden hears.")
    if not a.evidence:
        return die("--evidence is required (at least one file path, measurement, or log reference).")
    cs_path = Path(a.changeset).resolve()
    cs = json.loads(cs_path.read_text(encoding="utf-8"))
    items, core_hits = [], []
    for it in cs.get("items", []):
        live, staged = Path(it["live"]).resolve(), Path(it["staged"]).resolve()
        if not staged.is_file():
            return die(f"staged file missing: {staged}")
        if is_core(live):
            core_hits.append(str(live))
        items.append({"live": str(live), "staged": str(staged), "staged_sha256": sha_file(staged),
                      "live_sha256_at_propose": sha_file(live), "label": it.get("label", "")})
    if core_hits:
        return die("core file(s) in the changeset: " + ", ".join(core_hits)
                   + ". Core changes go through `python3 /workspace/iris/core/core_gate.py propose` and need Drayden's agreement there.", 3)
    evs = load_events()
    n = 1 + sum(1 for e in evs if e["kind"] == "propose")
    eid = f"SHL-{n:03d}"
    ev = append({"kind": "propose", "entry": eid, "title": a.title, "category": a.category,
                 "diagnosis": a.diagnosis, "evidence": a.evidence, "statement": a.statement.strip(),
                 "confidence": a.confidence, "risk": a.risk, "autonomy": AUTONOMY,
                 "changeset_file": str(cs_path), "changeset_sha256": sha_file(cs_path),
                 "items": items, "backup_only": [str(Path(p).resolve()) for p in cs.get("backup_only", [])],
                 "post_apply": cs.get("post_apply", []), "verify": cs.get("verify", []),
                 "follow_up": cs.get("follow_up", []), "proposed_by": a.by, "call_id": a.call_id})
    print(f"PROPOSED {eid} (not applied). Ask Drayden: \"{ev['statement']}\"")
    return 0


def cmd_approve(a, decline: bool = False) -> int:
    st = fold()
    s = st.get(a.id)
    if not s:
        return die(f"no entry {a.id}")
    if a.by not in APPROVERS:
        return die(f"only {', '.join(sorted(APPROVERS))} can approve or decline; got '{a.by}'.")
    if not a.quote.strip():
        return die("--quote (Drayden's words, verbatim) is required.")
    if s["state"] not in ("awaiting_approval", "rolled_back", "apply_failed_rolled_back"):
        return die(f"{a.id} is '{s['state']}', not waiting for a decision.")
    ev = append({"kind": "decline" if decline else "approve", "entry": a.id, "by": a.by, "quote": a.quote,
                 "call_id": a.call_id, "spoken_at": a.time,
                 "covers_changeset_sha256": s["proposal"]["changeset_sha256"]})
    print(f"{'DECLINED' if decline else 'APPROVED'} {a.id} by {a.by} at {a.time} (event {ev['seq']}).")
    return 0


def cmd_apply(a) -> int:
    st = fold()
    s = st.get(a.id)
    if not s:
        return die(f"no entry {a.id}")
    if s["state"] != "approved" or not s["approval"]:
        return die(f"{a.id} has no recorded approval (state '{s['state']}'). Ask Drayden, then `approve`.", 4)
    p = s["proposal"]
    if sha_file(Path(p["changeset_file"])) != p["changeset_sha256"]:
        return die("changeset file changed since it was proposed; re-propose so the yes covers what will be written.", 5)
    for it in p["items"]:
        if sha_file(Path(it["staged"])) != it["staged_sha256"]:
            return die(f"staged file changed since approval: {it['staged']}", 5)
        if sha_file(Path(it["live"])) != it["live_sha256_at_propose"]:
            return die(f"live file changed since the proposal (someone else edited it): {it['live']}. "
                       "Re-stage against the new version and re-propose.", 5)
        if is_core(Path(it["live"])):
            return die(f"core file {it['live']}: route through core_gate.py.", 3)
    bdir = base_dir() / "backups" / f"{a.id}-{now().strftime('%Y%m%d-%H%M%S')}"
    bdir.mkdir(parents=True, exist_ok=True)
    backups = []
    for i, live in enumerate([it["live"] for it in p["items"]] + p["backup_only"], 1):
        lp = Path(live)
        if lp.is_file():
            bp = bdir / f"{i:02d}__{lp.name}"
            shutil.copy2(lp, bp)
            backups.append({"live": live, "backup": str(bp), "sha256": sha_file(bp)})
        else:
            backups.append({"live": live, "backup": None, "sha256": None})
    (bdir / "backups.json").write_text(json.dumps(backups, indent=1), encoding="utf-8")
    written = []
    for it in p["items"]:
        Path(it["live"]).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(it["staged"], it["live"])
        written.append({"live": it["live"], "sha256_after": sha_file(Path(it["live"]))})
    ok, post = run_cmds(p.get("post_apply", []), "post-apply")
    if not ok:
        restored = restore(backups)
        append({"kind": "apply", "entry": a.id, "result": "post_apply_failed_rolled_back", "backups": backups,
                "written": written, "post_apply_results": post, "restored": restored})
        print(f"APPLY FAILED in a post-apply step; restored all backups. {a.id} needs a new look and a new yes.")
        return 6
    after = {b["live"]: sha_file(Path(b["live"])) for b in backups}
    mirrors = {}
    for b in backups:
        if b["backup"] and after[b["live"]] != b["sha256"]:
            mirrors[b["live"]] = mirror_legacy(Path(b["live"]), Path(b["backup"]), a.id, p["title"])
    append({"kind": "apply", "entry": a.id, "result": "applied", "backups": backups, "backup_dir": str(bdir),
            "written": written, "post_apply_results": post, "after_sha256": after, "legacy_mirror": mirrors,
            "approval_seq": s["approval"]["seq"]})
    print(f"APPLIED {a.id}; backups in {bdir}. Next: selfheal.py verify {a.id}")
    for f in p.get("follow_up", []):
        print(f"  follow-up (outside the box, do by hand with tools): {f}")
    return 0


def cmd_verify(a) -> int:
    s = fold().get(a.id)
    if not s:
        return die(f"no entry {a.id}")
    if s["state"] not in ("applied", "verified", "verify_failed"):
        return die(f"{a.id} is '{s['state']}'; verify runs after apply.")
    ok, res = run_cmds(s["proposal"].get("verify", []), "verify")
    append({"kind": "verify", "entry": a.id, "passed": ok, "results": res})
    print(f"VERIFY {a.id}: {'PASS' if ok else 'FAIL'}")
    if not ok:
        if a.rollback_on_fail:
            return cmd_rollback(argparse.Namespace(id=a.id, reason="verify failed (--rollback-on-fail)"))
        print(f"  rollback recommended: python3 {HERE / 'selfheal.py'} rollback {a.id} --reason '...'")
        return 7
    return 0


def cmd_rollback(a) -> int:
    s = fold().get(a.id)
    if not s:
        return die(f"no entry {a.id}")
    if s["state"] not in ("applied", "verified", "verify_failed", "closed"):
        return die(f"{a.id} is '{s['state']}'; nothing applied to roll back.")
    backups = s["apply"]["backups"]
    current = {b["live"]: sha_file(Path(b["live"])) for b in backups}
    restored = restore(backups)
    mirrors = {}
    for b in backups:
        if b["backup"] and current[b["live"]] != b["sha256"]:
            mirrors[b["live"]] = mirror_legacy(Path(b["live"]), Path(b["backup"]), a.id, "rollback")
    append({"kind": "rollback", "entry": a.id, "reason": a.reason, "restored": restored, "legacy_mirror": mirrors})
    print(f"ROLLED BACK {a.id}: " + "; ".join(f"{Path(r['live']).name} {r['restored']}" for r in restored))
    return 0


def cmd_outcome(a) -> int:
    s = fold().get(a.id)
    if not s:
        return die(f"no entry {a.id}")
    append({"kind": "outcome", "entry": a.id, "diagnosis_correct": a.diagnosis_correct, "fix_held": a.fix_held,
            "held_check": a.held_check, "rollback_used": bool(s["rollbacks"]), "regressions": a.regressions,
            "notes": a.notes, "recorded_by": a.by})
    print(f"OUTCOME recorded for {a.id}.")
    return 0


def summary_line(s: dict) -> str:
    p = s["proposal"]
    return f"{s['id']} [{s['state']}] {p['title']} | ask: \"{p['statement']}\""


def cmd_list(a) -> int:
    st = fold()
    rows = [s for s in st.values() if a.all or s["state"] in PENDING]
    if not rows:
        print("no pending entries" if not a.all else "no entries")
    for s in rows:
        print(summary_line(s))
    return 0


def cmd_show(a) -> int:
    s = fold().get(a.id)
    if not s:
        return die(f"no entry {a.id}")
    print(json.dumps(s, indent=1, ensure_ascii=False))
    return 0


def cmd_stats(_a) -> int:
    cats: dict[str, dict] = {}
    for s in fold().values():
        c = cats.setdefault(s["proposal"].get("category") or "uncategorized",
                            {"entries": 0, "applied": 0, "diagnosis_correct": 0, "fix_held": 0, "rollbacks": 0, "declined": 0})
        c["entries"] += 1
        c["applied"] += 1 if s["apply"] and s["apply"].get("result") == "applied" else 0
        c["rollbacks"] += len(s["rollbacks"])
        c["declined"] += 1 if s["decline"] else 0
        if s["outcomes"]:
            o = s["outcomes"][-1]
            c["diagnosis_correct"] += o["diagnosis_correct"] == "yes"
            c["fix_held"] += o["fix_held"] == "yes"
    print(json.dumps(cats, indent=1))
    return 0


def cmd_verify_chain(_a) -> int:
    ok, why = check_chain(load_events())
    print(("CHAIN OK: " if ok else "CHAIN BROKEN: ") + why)
    return 0 if ok else 1


def render() -> None:
    st = fold()
    L = ["# Self-heal loop (view)", "",
         f"Rendered {now_label()} from `{log_path()}` (append-only, hash-chained). The jsonl is the record; this view is regenerated.",
         "Drayden is the gate: nothing is applied without his recorded yes.", ""]
    if not st:
        L.append("No entries yet.")
    for s in st.values():
        p = s["proposal"]
        L += [f"## {s['id']} — {p['title']}", "",
              f"- **State:** {s['state']}   **Category:** {p.get('category')}   **Proposed:** {p['ts']} by {p.get('proposed_by')}",
              f"- **What I would do and why (the ask):** {p['statement']}",
              f"- **Diagnosis:** {p['diagnosis']}",
              "- **Evidence:** " + "; ".join(p["evidence"]),
              "- **Changes (staged → live):** " + "; ".join(f"{Path(i['staged']).name} → {i['live']}" for i in p["items"])]
        if s["approval"]:
            ap = s["approval"]
            L.append(f"- **Approved:** {ap['by']}, \"{ap['quote']}\", call {ap['call_id']}, {ap['spoken_at']}")
        if s["decline"]:
            L.append(f"- **Declined:** {s['decline']['by']}, \"{s['decline']['quote']}\"")
        if s["apply"]:
            L.append(f"- **Apply:** {s['apply']['result']} at {s['apply']['ts']}; backups {s['apply'].get('backup_dir')}")
        for v in s["verifications"]:
            L.append(f"- **Verify:** {'PASS' if v['passed'] else 'FAIL'} at {v['ts']}")
        for r in s["rollbacks"]:
            L.append(f"- **Rollback:** {r['ts']} — {r['reason']}")
        for o in s["outcomes"]:
            L.append(f"- **Outcome:** diagnosis correct {o['diagnosis_correct']}, fix held {o['fix_held']}, rollback used {o['rollback_used']} — {o.get('notes') or ''}")
        L.append("")
    p = md_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(L) + "\n", encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("propose")
    s.add_argument("--title", required=True)
    s.add_argument("--category", default="uncategorized", help="kind of fix, for later trust stats (e.g. start-file-size)")
    s.add_argument("--diagnosis", required=True)
    s.add_argument("--evidence", action="append", default=[])
    s.add_argument("--statement", required=True, help="one or two plain sentences: what I would do and why")
    s.add_argument("--changeset", required=True, help="JSON: items[{live,staged}], backup_only[], post_apply[[cmd]], verify[[cmd]], follow_up[]")
    s.add_argument("--confidence", type=float, help="Iris's own confidence 0-1 before the fix (calibration data)")
    s.add_argument("--risk", default="")
    s.add_argument("--by", default="Iris")
    s.add_argument("--call-id")
    for name in ("approve", "decline"):
        s = sub.add_parser(name)
        s.add_argument("id")
        s.add_argument("--by", required=True)
        s.add_argument("--quote", required=True, help="Drayden's words, verbatim")
        s.add_argument("--call-id", required=True)
        s.add_argument("--time", required=True, help="when he said it, MST")
    s = sub.add_parser("apply"); s.add_argument("id")
    s = sub.add_parser("verify"); s.add_argument("id"); s.add_argument("--rollback-on-fail", action="store_true")
    s = sub.add_parser("rollback"); s.add_argument("id"); s.add_argument("--reason", required=True)
    s = sub.add_parser("outcome"); s.add_argument("id")
    s.add_argument("--diagnosis-correct", choices=["yes", "no", "partly", "unknown"], required=True)
    s.add_argument("--fix-held", choices=["yes", "no", "partly", "unknown"], required=True)
    s.add_argument("--held-check", default="", help="how and when holding was checked (e.g. 'gate OK on next 3 close-outs')")
    s.add_argument("--regressions", default="")
    s.add_argument("--notes", default="")
    s.add_argument("--by", default="Iris")
    s = sub.add_parser("list"); s.add_argument("--all", action="store_true")
    s = sub.add_parser("show"); s.add_argument("id")
    sub.add_parser("stats"); sub.add_parser("verify-chain"); sub.add_parser("render")
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    if a.cmd in ("propose", "approve", "decline", "apply", "verify", "rollback", "outcome"):
        ok, why = check_chain(load_events())   # never act on a log that was edited after writing
        if not ok:
            return die(f"log chain is broken ({why}). Nothing done; investigate the log first.", 8)
    if a.cmd == "decline":
        return cmd_approve(a, decline=True)
    return {"propose": cmd_propose, "approve": cmd_approve, "apply": cmd_apply, "verify": cmd_verify,
            "rollback": cmd_rollback, "outcome": cmd_outcome, "list": cmd_list, "show": cmd_show,
            "stats": cmd_stats, "verify-chain": cmd_verify_chain,
            "render": lambda _a: (render(), 0)[1]}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
