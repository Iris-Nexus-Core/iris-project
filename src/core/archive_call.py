#!/usr/bin/env python3
"""Durable, append-only call transcript archive + per-call summaries (box side).

Archive root: /workspace/iris/ai-memory/transcripts/
  raw/               final call logs, verbatim, one per call (read-only after write)
  raw/partial/       dated snapshots of an in-progress log (never replace a final)
  raw/legacy/        older raw material (retired Call Transcript, its archive, app call JSON)
  MANIFEST.jsonl     one line per secured file (name, source, bytes, sha256, start/end, copied_at)
  summaries/SUMMARIES.md   append-only per-call summaries

Rules: nothing is ever overwritten, trimmed, or deleted. A same-named file
with different bytes is kept alongside as a .variant-<stamp> file. A summary
is appended only after its raw transcript is secured and re-verified.

End-of-call / periodic flow (3 steps):
  1. PC shell:  python C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\archive_stage.py
  2. CopyToBox  C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\outbox\\stage.zip
                -> /workspace/iris/ai-memory/transcripts/incoming/stage.zip
  3. Box:       python3 /workspace/iris/core/archive_call.py sync
     (or:       python3 /workspace/iris/core/archive_call.py secure latest)
  Summary:      python3 /workspace/iris/core/archive_call.py summary call-2026-11-13-01.txt < summary.txt
  Template:     python3 /workspace/iris/core/archive_call.py template
  Status:       python3 /workspace/iris/core/archive_call.py status
  Warm:         python3 /workspace/iris/core/archive_call.py warm call-2026-11-13-01.txt warm_note.txt
                (end-of-call step after summary: post-interaction memory capture into ai-memory/warm/;
                 verifies the archived copy's hash, then runs post_interaction_capture.capture)
  Observe:      python3 /workspace/iris/core/archive_call.py observe call-2026-11-13-01.txt [--sidecar f.turns.jsonl]
                (end-of-call step: observable-layer interaction record into ai-memory/observable/,
                 built read-only from the hash-verified archived copy; see observable_log.py)
  Guard:        python3 /workspace/iris/core/archive_call.py guard-export
                (writes incoming/secured_hashes.json = sha256 of every secured final/variant/partial;
                 CopyFromBox it to the PC context folder so archive_guard.py can prove each PC log is
                 secured before any copy to portable storage. Trigger: PC disk >= 80% used.)
  External:     python3 /workspace/iris/core/archive_call.py import-external <file> --source irisCall-apple
                (return path for non-buffer contexts: stored verbatim under raw/external/<source>/,
                 hashed, read-only, manifest kind "external"; then summary works on its printed name)
  Close-flag:   python3 /workspace/iris/core/archive_call.py close-flag call-2026-11-17-01.txt --call-id 752fb9e4
                (close-of-call flag, Discoveries item 1: writes ai-memory/hot/last_call_closed.json so the next
                 HOT_START says the previous call ENDED. Set automatically by `summary` when the summary text
                 names "call <8-hex id>"; run it by hand otherwise. See jobs/continuity/BUILD_NOTES.md.)
  Core-check:   python3 /workspace/iris/core/archive_call.py core-check
                (end-of-call: compare box core-file hashes to ai-memory/core_files_manifest.json
                 via core_gate.py check. Loud nonzero exit on unapproved drift; never auto-reverts.
                 Also runs at the end of `status`. See jobs/base-agent/BUILD_NOTES.md.)
  Digest-check: python3 /workspace/iris/core/archive_call.py digest-check [--file F]
                (LAST close-out step, after the OneDrive sync, journal fact, and
                 `python3 /workspace/iris/core/epicenter.py close --call <call8>` (added 2026-11-19,
                 about 2:38 PM MST, call 299d0f81; immediately before this step): the BOX rebuilds the
                 canonical ai-memory/hot/near_field_digest.txt with ai-memory/build_digest.py (since
                 2026-11-18 9:30 PM MST; no PC copy), and this checks its header names the newest
                 secured call log and was built after that call ended. Exit 0 OK, 1 STALE, 2 missing/
                 malformed. Also runs (report only) inside `status`. Procedure:
                 ai-memory/transcripts/README.md "Near-field digest rebuild".)
"""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
import argparse, hashlib, json, os, re, shutil, subprocess, sys, zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(f"{PROJECT_ROOT}/ai-memory/transcripts")

def _hot_cache():
    """Hot memory cache (2026-11-28): the tree's hot_cache/hot_cache.py when present; None in test/scratch trees. Never raises."""
    try:
        f = Path(PROJECT_ROOT) / "hot_cache" / "hot_cache.py"
        if not f.is_file():
            return None
        sp = _ilu.spec_from_file_location("hot_cache_mod", f); m = _ilu.module_from_spec(sp); sp.loader.exec_module(m)
        return m
    except Exception:
        return None


def hot_cache_line(call8=None, log=None):
    """'- Cache: <pointer>' line for a SUMMARIES block (appends the full transcript to the hot cache first); '' if unavailable."""
    m = _hot_cache()
    try:
        return m.cache_line(call8, Path(log).name if log else None) if m else ""
    except Exception:
        return ""


def hot_cache_sync():
    m = _hot_cache()
    try:
        if m:
            n = m.sync()
            print(f"HOT CACHE: {n['new']} new, {n['have']} already cached (hot_cache/hc status)")
    except Exception as e:  # best effort: the cache never blocks archiving
        print(f"HOT CACHE: sync skipped ({type(e).__name__}: {e})")

RAW = ROOT / "raw"
PARTIAL = RAW / "partial"
LEGACY = RAW / "legacy"
MANIFEST = ROOT / "MANIFEST.jsonl"
SUMMARIES = ROOT / "summaries" / "SUMMARIES.md"
DEFAULT_ZIP = ROOT / "incoming" / "stage.zip"
STAMP_RE = re.compile(rb"^(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M \w+)\s+(?:You|Bot|Them|System):", re.M)
REQUIRED = ["Intent", "Decisions", "Open threads", "Feel of the call", "Side conversations", "Personal/contentious"]


def _write_stamp():
    """core/write_stamp.py, found next to this script's tree (stamps: real MST time at write, never backdated)."""
    import importlib.util as _u
    for _d in Path(__file__).resolve().parents:
        _f = _d / "core" / "write_stamp.py"
        if _f.is_file():
            _s = _u.spec_from_file_location("iris_write_stamp", _f); _m = _u.module_from_spec(_s); _s.loader.exec_module(_m)
            return _m
    raise ImportError("core/write_stamp.py not found")


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def span(data):
    m = STAMP_RE.findall(data)
    if not m:
        return None, None
    return m[0].decode(), m[-1].decode()


def load_manifest():
    rows = []
    if MANIFEST.exists():
        for line in MANIFEST.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def append_manifest(row):
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    with open(MANIFEST, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_new(path, data):
    """Create path exclusively (never overwrite), make read-only, re-verify."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(path, 0o444)
    if sha(path.read_bytes()) != sha(data):
        raise SystemExit(f"VERIFY FAILED after write: {path}")


def stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def store(name, data, kind, source, extra=None):
    """Store bytes under the archive per the never-overwrite rules. Returns status str."""
    h = sha(data)
    rows = load_manifest()
    if kind == "legacy":
        dest = LEGACY / name
        if dest.exists():
            if sha(dest.read_bytes()) == h:
                return f"legacy already secured: {name}"
            dest = dest.with_name(f"{dest.name}.variant-{stamp()}")
            kind = "legacy-variant"
    elif kind == "final":
        dest = RAW / name
        if dest.exists():
            if sha(dest.read_bytes()) == h:
                return f"already secured: {name}"
            dest = RAW / f"{Path(name).stem}.variant-{stamp()}.txt"
            kind = "variant"
    elif kind == "external":
        dest = RAW / "external" / name
        if any(r["kind"] == "external" and r["sha256"] == h for r in rows):
            return f"already secured (same sha256): {name}"
    else:  # partial snapshot of an in-progress log
        prior = [r for r in rows if r.get("name") == name and r["kind"] in ("partial", "final", "variant")]
        if prior and prior[-1]["sha256"] == h:
            return f"unchanged since last snapshot: {name}"
        if any(r["kind"] == "final" and r["sha256"] == h for r in prior):
            return f"already secured: {name}"
        dest = PARTIAL / f"{Path(name).stem}.partial-{stamp()}.txt"
    write_new(dest, data)
    start, end = span(data)
    row = {"filename": str(dest.relative_to(ROOT)), "name": name, "kind": kind,
           "source_path": source, "bytes": len(data), "sha256": h,
           "call_start": start, "call_end": end, "copied_at": now()}
    if extra:
        row.update(extra)
    append_manifest(row)
    return f"SECURED {kind}: {row['filename']} ({len(data)} bytes, sha256 {h[:12]}...)"


def ingest(zip_path, only=None):
    zp = Path(zip_path)
    if not zp.exists():
        raise SystemExit(f"zip not found: {zp} (CopyToBox outbox\\stage.zip there first)")
    zbytes = zp.read_bytes()
    zsha = sha(zbytes)
    ok = True
    with zipfile.ZipFile(zp) as z:
        man = json.loads(z.read("manifest.json"))
        entries = man["entries"]
        logs = [e for e in entries if e["arcname"].startswith("logs/")]
        if only == "latest":
            logs = sorted(logs, key=lambda e: e["arcname"])[-1:]
            entries = logs
        elif only:
            entries = [e for e in logs if Path(e["arcname"]).name == only]
            if not entries:
                raise SystemExit(f"{only} not in staged zip")
        newest = max((e["arcname"] for e in logs), default="")
        print(f"# zip {zp} sha256 {zsha[:12]}... staged_at {man['staged_at']} host {man['host']}")
        for e in entries:
            data = z.read(e["arcname"])
            if len(data) != e["bytes"] or sha(data) != e["sha256"]:
                print(f"HASH MISMATCH, not stored: {e['arcname']}")
                ok = False
                continue
            extra = {"pc_mtime": e.get("mtime"), "staged_at": man["staged_at"], "zip_sha256": zsha}
            if e["arcname"].startswith("legacy/"):
                msg = store(e["arcname"][len("legacy/"):], data, "legacy", e["source_path"], extra)
            else:
                # Final if capture wrote '# Ended', or a newer log exists (logs from
                # before the end marker existed, 2026-11-11, have no marker).
                kind = "final" if (e["ended"] or e["arcname"] < newest) else "partial"
                msg = store(Path(e["arcname"]).name, data, kind, e["source_path"], extra)
            print(msg)
    print("OK: all staged files verified and secured" if ok else "FAILED: see mismatches above")
    return 0 if ok else 2


def adopt(paths, into):
    """Copy box-local legacy files/dirs into raw/legacy/<into>/ (copy, never move)."""
    for p in map(Path, paths):
        files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
        for f in files:
            rel = f.name if p.is_file() else str(f.relative_to(p))
            data = f.read_bytes()
            print(store(f"{into}/{rel}", data, "legacy", str(f)))
    print("OK")
    return 0


def import_external(path, source):
    """Return path: copy a transcript from another context (e.g. Apple/IrisCall) into raw/external/."""
    src = Path(path)
    if not src.is_file():
        raise SystemExit(f"not a file: {src}")
    label = re.sub(r"[^A-Za-z0-9._-]+", "-", source).strip("-") or "external"
    data = src.read_bytes()
    dup = [r for r in load_manifest() if r["kind"] == "external" and r["sha256"] == sha(data)]
    if dup:
        print(f"already secured (same sha256): {dup[-1]['name']}\nsummary name: {dup[-1]['name']}")
        return 0
    name = f"{label}/{stamp()}-{re.sub(r'[^A-Za-z0-9._-]+', '-', src.name)}"
    print(store(name, data, "external", str(src.resolve()), {"source_label": label}))
    print(f"summary name: {name}")
    return 0


def secured_entry(name):
    rows = [r for r in load_manifest() if r.get("name") == name and r["kind"] in ("final", "variant", "partial", "external")]
    if not rows:
        return None
    finals = [r for r in rows if r["kind"] in ("final", "variant")]
    r = (finals or rows)[-1]
    f = ROOT / r["filename"]
    if not f.exists() or sha(f.read_bytes()) != r["sha256"]:
        raise SystemExit(f"REFUSED: archived copy of {name} missing or fails hash check")
    return r


def summary(name, src):
    text = (Path(src).read_text(encoding="utf-8") if src and src != "-" else sys.stdin.read()).strip()
    r = secured_entry(name)
    if not r:
        raise SystemExit(f"REFUSED: {name} is not secured in the archive yet. Run sync/secure first.")
    missing = [k for k in REQUIRED if k.lower() not in text.lower()]
    if missing:
        raise SystemExit(f"REFUSED: summary missing fields: {', '.join(missing)} (see: template)")
    _m = re.search(r"\bcall ([0-9a-f]{8})\b", text)
    cache = hot_cache_line(_m.group(1) if _m else None, r["filename"])
    block = (f"\n## {name} | {r['call_start']} to {r['call_end']}\n"
             f"- Source: transcripts/{r['filename']} | sha256 {r['sha256']} | {r['bytes']} bytes | {r['kind']}\n"
             f"{cache}"
             f"- Summary appended: {now()}\n"
             f"{_write_stamp().block_stamp('core/archive_call.py summary', prefix='- ')}\n\n{text}\n\n---\n")
    SUMMARIES.parent.mkdir(parents=True, exist_ok=True)
    with open(SUMMARIES, "a", encoding="utf-8") as f:
        f.write(block)
    print(f"APPENDED summary for {name} (source {r['filename']}, {r['kind']})")
    if r["kind"] == "partial":
        print("NOTE: summarized from a partial snapshot; run sync after capture writes '# Ended' to secure the final.")
    else:
        m = re.search(r"\bcall ([0-9a-f]{8})\b", text)
        if m:
            close_flag_cmd(name, m.group(1))
        else:
            print(f"NOTE: no 'call <8-hex id>' in the summary; set the close flag with: archive_call.py close-flag {name} --call-id <id>")
    return 0


def close_flag_cmd(name, call_id, ended=None):
    """Close-of-call flag (jobs/continuity/close_flag.py). Never fails the step that called it silently."""
    sys.path.insert(0, f"{PROJECT_ROOT}/jobs/continuity")
    try:
        import close_flag
        d, n, line = close_flag.set_flag(call_id, name, ended)
    except (ImportError, SystemExit) as e:
        print(f"WARNING: close flag NOT set for {name}: {e}")
        return 1
    print(f"CLOSE FLAG SET: call {d['call_id']} ended {d['ended_at']} ({n} bytes) -> rebuild HOT_START to show it")
    return 0


def warm(name, src, turns, surface):
    """End-of-call trigger for the post-interaction capture (warm/README.md)."""
    note = (Path(src).read_text(encoding="utf-8") if src and src != "-" else sys.stdin.read())
    r = secured_entry(name)
    if not r:
        raise SystemExit(f"REFUSED: {name} is not secured in the archive yet. Run sync/secure first.")
    if not SUMMARIES.exists() or f"## {name} |" not in SUMMARIES.read_text(encoding="utf-8"):
        print(f"NOTE: no SUMMARIES.md block for {name} yet; the warm note is captured anyway.")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import post_interaction_capture as pic
    row = pic.capture(pic.DEFAULT_WARM, ROOT / r["filename"], name, surface, note, turns)
    print(f"WARM captured {name}: {row['turns']} turns, notes kept {row['notes_kept']}, "
          f"rolled off {row['notes_rolled_off']} -> {pic.DEFAULT_WARM}")
    return 0


def observe(name, sidecar, surface):
    """End-of-call trigger for the observable-layer log (observable/README.md)."""
    r = secured_entry(name)
    if not r:
        raise SystemExit(f"REFUSED: {name} is not secured in the archive yet. Run sync/secure first.")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import observable_log as ol
    rec, out, n = ol.backfill(ol.DEFAULT_DIR, ROOT / r["filename"], name, surface, sidecar)
    print(ol.headline(rec))
    print(f"OBSERVED {name} -> {out} ({n} bytes)" if out else f"NOT WRITTEN: {n}")
    return 0


TEMPLATE = """**Intent:** what Drayden wanted from this call, one or two lines.
**Decisions:** - each decision made, with who decided.
**Open threads:** - each unresolved item / pending answer.
**Feel of the call:** tone, any mood shift, and Iris's passing self-descriptions or metaphors (for example "less tip-of-the-tongue and more like reaching into a drawer I built"), quoted verbatim from the relay text, never invented or embellished (or "none").
**Side conversations:** gist of guest-side or muted-time substance, even when Iris was muted or asked to listen quietly, including what she confirmed hearing (or "none").
**Personal/contentious:** where anything personal or disputed came up and where it landed (or "none")."""


def status():
    rows = load_manifest()
    have = {r["name"] for r in rows if r["kind"] in ("final", "variant")}
    summed = set(re.findall(r"^## (\S+) \|", SUMMARIES.read_text(encoding="utf-8"), re.M)) if SUMMARIES.exists() else set()
    print(f"manifest rows: {len(rows)}; finals: {len(have)}; partial snapshots: "
          f"{sum(r['kind']=='partial' for r in rows)}; external: {sum(r['kind']=='external' for r in rows)}; legacy: {sum(r['kind'].startswith('legacy') for r in rows)}")
    print("finals without summary:", ", ".join(sorted(have - summed)) or "none")
    print("guard: PC disk check = python C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\archive_guard.py "
          "(read-only; WARN >= 70% used, offload TRIGGER >= 80% used; copy-only, never deletes). "
          "Refresh its proof list with: archive_call.py guard-export, then CopyFromBox "
          + str(GUARD_EXPORT) + " -> C:\\Users\\<PC_USER>\\GrokBot-CallCapture\\context\\secured_hashes.json")
    print("core-file gate: python3 /workspace/iris/core/archive_call.py core-check "
          "(also below; see /workspace/iris/core/core_gate.py)")
    digest_check(rows=rows)  # report only; status exit code stays the core-check result
    return core_check()


GUARD_EXPORT = ROOT / "incoming" / "secured_hashes.json"


CORE_GATE = Path(f"{PROJECT_ROOT}/core/core_gate.py")


def core_check():
    """Run core_gate.py check against the core-file manifest. Never reverts files."""
    r = subprocess.run([sys.executable, str(CORE_GATE), "check"])
    return r.returncode


# Near-field digest close-out check (Drayden, call 1c68b566, 2026-11-17 2:31 AM MST).
# Since 2026-11-18 ~9:30 PM MST (Drayden, voice call c772f89e) the digest is built ON THE BOX by
# ai-memory/build_digest.py and hot/near_field_digest.txt is the canonical call-start copy (no PC copy, no CopyToBox).
# A digest built from relay text names "relay-<id8>" (preferred when a relay dump exists,
# even if a covering official/whisper log is also secured; otherwise the official log).
DIGEST_COPY = Path(f"{PROJECT_ROOT}/ai-memory/hot/near_field_digest.txt")
DIGEST_BUILT_RE = re.compile(r"^# Built: (\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M)", re.M)
DIGEST_CALL_RE = re.compile(r"^# Current call log: (call-\d{4}-\d{2}-\d{2}-\d+\.txt|relay-[0-9a-f]{8})", re.M)
CALL_NAME_RE = re.compile(r"^call-\d{4}-\d{2}-\d{2}-\d+\.txt$")
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M")
LAST_CLOSED = Path(f"{PROJECT_ROOT}/ai-memory/hot/last_call_closed.json")


def _local_dt(s):
    """'2026-11-17 2:27:31 AM' (optionally + ' MST') -> naive datetime, or None."""
    try:
        return datetime.strptime(" ".join(s.split()[:3]), "%Y-%m-%d %I:%M:%S %p")
    except (ValueError, AttributeError):
        return None


COVER_SLACK_S = 180  # official log vs its own relay is the same call, not a later one


def _near(a, b, slack=COVER_SLACK_S):
    return bool(a and b and abs((a - b).total_seconds()) <= slack)


def _relay_ends():
    """{'relay-<id8>': end datetime} from SUMMARIES '## relay-<id8> | start to end' headers."""
    out = {}
    if not SUMMARIES.exists():
        return out
    for m in re.finditer(r"^## (relay-[0-9a-f]{8}) \|(.*)$", SUMMARIES.read_text(encoding="utf-8", errors="replace"), re.M):
        stamps = _STAMP.findall(m.group(2).partition(" to ")[2]) or _STAMP.findall(m.group(2))
        if stamps:
            out[m.group(1)] = _local_dt(stamps[-1])
    return out


def _last_closed():
    try:
        return json.loads(LAST_CLOSED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def digest_check(path=None, rows=None, last_closed="default", relay_ends=None):
    """Report whether the canonical box digest is current. Returns 0 OK, 1 STALE, 2 missing/malformed."""
    f = Path(path) if path else DIGEST_COPY
    if not f.exists():
        print(f"digest-check: MISSING {f}. Close-out last step: python3 /workspace/iris/ai-memory/build_digest.py, then rerun.")
        return 2
    data = f.read_bytes()
    text = data.decode("utf-8", "replace")
    b, c = DIGEST_BUILT_RE.search(text), DIGEST_CALL_RE.search(text)
    if not (b and c):
        print(f"digest-check: MALFORMED {f} ({len(data)} B): no '# Built:' or '# Current call log:' header")
        return 2
    built, call = _local_dt(b.group(1)), c.group(1)
    live = rows is None  # live run: real MANIFEST, SUMMARIES relay blocks and close flag; tests pass their own
    rows = load_manifest() if rows is None else rows
    if last_closed == "default":
        last_closed = _last_closed() if live else None
    if relay_ends is None:
        relay_ends = _relay_ends() if live else {}
    calls = [r for r in rows if r.get("kind") in ("final", "variant", "partial") and CALL_NAME_RE.match(r.get("name", ""))]
    newest = max((r["name"] for r in calls), default=None)
    print(f"digest-check: {f.name} {len(data)} B sha256 {sha(data)}; built {b.group(1)}; names {call}; newest secured call log {newest or 'none'}")
    problems = []
    if not 1024 <= len(data) <= 16384:
        problems.append(f"size {len(data)} B outside 1-16 KB")
    log_end = lambda n: max([e for e in (_local_dt(r.get("call_end")) for r in calls
                                         if r["name"] == n and r.get("kind") in ("final", "variant")) if e], default=None)
    lc = last_closed
    lc_end = _local_dt((lc or {}).get("ended_at")) if lc else None
    if call.startswith("relay-"):
        r_end = relay_ends.get(call) or (lc_end if lc and (lc.get("log") == call or call == f"relay-{lc.get('call_id') or ''}") else None)
        n_end = log_end(newest) if newest else None
        if r_end is None:
            problems.append(f"no end time found for {call} (no SUMMARIES relay block, close flag elsewhere)")
        else:
            # A covering official log of the same call is not "newer" (relay is preferred, 2026-11-23).
            if n_end and n_end > r_end and not _near(n_end, r_end):
                problems.append(f"digest names {call} (ended {r_end:%Y-%m-%d %I:%M:%S %p}) but {newest} ended later")
            if built and built < r_end:
                problems.append(f"built before {call} ended ({r_end:%Y-%m-%d %I:%M:%S %p})")
    else:
        if newest and call < newest:
            problems.append(f"digest names {call} but {newest} is newer")
        if newest and call == newest:
            e = log_end(newest)
            if e and built and built < e:
                problems.append(f"built before {newest} ended ({e:%Y-%m-%d %I:%M:%S %p})")
    if lc and lc.get("log") and lc.get("log") != call and lc_end:
        named_end = (relay_ends.get(call) if call.startswith("relay-") else log_end(call))
        cid = lc.get("call_id") or ""
        same_call = (call == f"relay-{cid}") or (
            (call.startswith("relay-") or str(lc.get("log", "")).startswith("relay-"))
            and (call.startswith("call-") or str(lc.get("log", "")).startswith("call-"))
            and _near(lc_end, named_end)
        )
        if named_end and lc_end > named_end and not same_call:
            problems.append(f"last_call_closed.json says {lc.get('log')} (call {lc.get('call_id', '?')}) closed later")
    if problems:
        print("digest-check: STALE - " + "; ".join(problems) + ". Rerun python3 /workspace/iris/ai-memory/build_digest.py.")
        return 1
    print("digest-check: OK")
    return 0


def guard_export():
    """Write the list of secured PC-log hashes for archive_guard.py (staging file, not archive)."""
    rows = load_manifest()
    out = {}
    for r in rows:
        if r["kind"] in ("final", "variant", "partial"):
            f = ROOT / r["filename"]
            if f.exists() and sha(f.read_bytes()) == r["sha256"]:
                out.setdefault(r["name"], []).append({"sha256": r["sha256"], "kind": r["kind"]})
    doc = {"generated_at": now(), "source": "box archive MANIFEST.jsonl (re-verified)", "secured": out}
    GUARD_EXPORT.parent.mkdir(parents=True, exist_ok=True)
    GUARD_EXPORT.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    print(f"WROTE {GUARD_EXPORT} ({len(out)} log names, {sum(len(v) for v in out.values())} verified hashes)")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync", help="secure every staged log not yet archived (finals + partial snapshots)")
    s.add_argument("--zip", default=str(DEFAULT_ZIP))
    s = sub.add_parser("secure", help="secure one staged log by name, or 'latest'")
    s.add_argument("name"); s.add_argument("--zip", default=str(DEFAULT_ZIP))
    s = sub.add_parser("adopt", help="copy box-local legacy files/dirs into raw/legacy/<into>/")
    s.add_argument("paths", nargs="+"); s.add_argument("--into", required=True)
    s = sub.add_parser("summary", help="append a summary block (file or stdin) for a secured log")
    s.add_argument("name"); s.add_argument("file", nargs="?", default="-")
    s = sub.add_parser("import-external", help="return path: secure a transcript from another context (append-only, hashed)")
    s.add_argument("file"); s.add_argument("--source", required=True, help="label, e.g. irisCall-apple")
    s = sub.add_parser("warm", help="end-of-call post-interaction memory capture (Iris's short note, file or stdin)")
    s.add_argument("name"); s.add_argument("file", nargs="?", default="-")
    s.add_argument("--turns", type=int, default=6); s.add_argument("--surface", default="voice-pc")
    s = sub.add_parser("observe", help="end-of-call observable-layer interaction record (read-only backfill)")
    s.add_argument("name"); s.add_argument("--sidecar"); s.add_argument("--surface", default="voice-pc")
    sub.add_parser("template"); sub.add_parser("status"); sub.add_parser("guard-export")
    sub.add_parser("core-check", help="compare box core-file hashes to the manifest (never reverts)")
    s = sub.add_parser("digest-check", help="last close-out step: verify the canonical box near-field digest is current")
    s.add_argument("--file")
    s = sub.add_parser("close-flag", help="set the close-of-call flag for a secured call (Discoveries item 1)")
    s.add_argument("name"); s.add_argument("--call-id", required=True); s.add_argument("--ended")
    a = ap.parse_args()
    if a.cmd == "sync":
        rc = ingest(a.zip)
        hot_cache_sync()
        return rc
    if a.cmd == "secure":
        return ingest(a.zip, only=a.name)
    if a.cmd == "adopt":
        return adopt(a.paths, a.into)
    if a.cmd == "summary":
        return summary(a.name, a.file)
    if a.cmd == "import-external":
        return import_external(a.file, a.source)
    if a.cmd == "warm":
        return warm(a.name, a.file, a.turns, a.surface)
    if a.cmd == "observe":
        return observe(a.name, a.sidecar, a.surface)
    if a.cmd == "guard-export":
        return guard_export()
    if a.cmd == "core-check":
        return core_check()
    if a.cmd == "digest-check":
        return digest_check(a.file)
    if a.cmd == "close-flag":
        if not secured_entry(a.name):
            raise SystemExit(f"REFUSED: {a.name} is not secured in the archive yet. Run sync/secure first.")
        return close_flag_cmd(a.name, a.call_id, a.ended)
    if a.cmd == "template":
        print(TEMPLATE); return 0
    return status()


if __name__ == "__main__":
    sys.exit(main())
