#!/usr/bin/env python3
"""Freshness gate for Iris's call-start memory (near-field digest + HOT_START pointer).

Purpose
    Close-out is not finished until the memory that the NEXT call will load is current.
    This gate checks that, and fails loudly when it is not. It was written after the
    near-field digest went stale on 2026-11-15 (the PC slept, the --watch rebuilder died,
    and nothing said so for about two days). See
    /workspace/iris/research/Stale_Memory_Case_Study_2026-11-17.md.

Read-only
    The gate only opens files for reading. It never writes, moves, rebuilds, or deletes
    anything, and it makes no network calls. Fixing a failure is a human-approved step
    (the box rebuild in ai-memory/transcripts/README.md "Near-field digest rebuild").
    Since 2026-11-18 ~9:30 PM MST (Drayden, voice call c772f89e) the canonical digest is built on the box by
    ai-memory/build_digest.py into ai-memory/hot/near_field_digest.txt, and HOT_START is read from the box only.
    A digest built from relay text (phone/Android call, or no secured PC log yet) names "relay-<id8>".

Exit codes
    0  OK      every check passed (warnings may still be printed)
    1  STALE   at least one check found stale or inconsistent memory
    2  MISSING the digest or HOT_START is missing or has no usable header
    --dry-run prints the same report but always exits 0, stating the exit code it would have used.

Checks (each failure names the file, what is stale, and why)
    D1 digest present            D5 digest built after the named call ended
    D2 digest header readable    D6 digest names the call in last_call_closed.json
    D3 digest size 1-16 KB       H1 HOT_START present, at most 13,000 B (warn at 90%)
    D4 digest names the newest   H2 HOT_START start_view points at near_field_digest.txt,
       call in MANIFEST and         not at the old hot_window_start.txt view
       in SUMMARIES.md           H3 start_view reads the box copies, not the retired PC context-folder copies
       (relay-<id8>: no secured  X1 digest matches a second copy byte for byte (only when supplied)
        PC log or SUMMARIES block ended after the relay call)
                                 T1 digest Built time is not in the future
    R1 every call-start file fits one Read: rendered size ('%6d|' + line + newline per line)
       at most 13,800 B. HOT_START or the digest over that FAILS (a Read would silently drop
       their middle); any other call-start file over it WARNS and prints the offset/limit pages
       to read it in. Measured 2026-11-17 (jobs/load-probe): 13,850 rendered B shown in full,
       14,022 cut to about the first 33 and last 12 lines. --call-start-files overrides the list
       (comma-separated; 'none' turns the extra files off).
"""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
import argparse, hashlib, json, re, sys
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(f"{PROJECT_ROOT}/ai-memory")
DEFAULTS = {
    "digest": BASE / "hot/near_field_digest.txt",  # canonical box digest (was the PC staging copy near_field_digest.pc.txt)
    "hot_start": BASE / "hot/HOT_START.txt",
    "manifest": BASE / "transcripts/MANIFEST.jsonl",
    "summaries": BASE / "transcripts/summaries/SUMMARIES.md",
    "last_closed": BASE / "hot/last_call_closed.json",
}
HOT_START_CAP = 13000  # was 16384; lowered by self-heal SHL-001 (a 16 KB file loses its middle in one Read)
READ_FMT_LIMIT = 13800  # largest rendered size one Read shows in full, with margin under the measured 13,850
PAGE_BUDGET = 13000     # each offset/limit page stays under this rendered size
CALL_START_FILES = [BASE / n for n in ("Iris_Core_Identity_v1.md", "HOLISM_PRINCIPLE.md", "IDENTITY_CORE.md", "GUARDRAILS.md", "BELIEF_LAYER.md",
                                       "BEHAVIORAL_LAYER.md", "Values_Learned_from_Drayden.md", "AI_User_Profile.md",
                                       "AI_Learned_Facts.md", "MEMORY_BOOTSTRAP.md")]
# Load-in redesign (2026-11-28 10:20 PM MST, call 77659293): the session timeline pages and the 10-exchange epicenter
# are call-start Reads too; each must fit one Read.
CALL_START_FILES += [BASE / "hot" / "timeline" / f"page_{i}.md" for i in range(1, 6)] + [BASE / "hot" / "epicenter.md"]
TIMELINE_VIEW = "timeline/page_1"
DIGEST_MIN, DIGEST_MAX = 1024, 16384
OLD_VIEW = "hot_window_start.txt"
NEW_VIEW = "near_field_digest.txt"

BUILT_RE = re.compile(r"^# Built: (\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M)", re.M)
CALL_RE = re.compile(r"^# Current call log: (call-\d{4}-\d{2}-\d{2}-\d+\.txt|relay-[0-9a-f]{8})", re.M)
RELAY_HDR_RE = re.compile(r"^## (relay-[0-9a-f]{8}) \|(.*)$", re.M)
STAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M")
PC_START_PATHS = ("context\\HOT_START.txt", "context\\near_field_digest.txt", "PC Read")
CALL_NAME_RE = re.compile(r"^call-(\d{4}-\d{2}-\d{2})-(\d+)\.txt$")
SUMMARY_HDR_RE = re.compile(
    r"^## (call-\d{4}-\d{2}-\d{2}-\d+\.txt) \| (\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M)(?: MST)? to "
    r"(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M)", re.M)


def parse_local(s):
    """'2026-11-17 5:52:13 AM' or '... AM MST' -> naive datetime (Arizona, no DST), else None."""
    if not s:
        return None
    try:
        return datetime.strptime(" ".join(str(s).split()[:3]), "%Y-%m-%d %I:%M:%S %p")
    except ValueError:
        return None


def call_key(name):
    """Sort key that orders call logs by date, then by numeric sequence (so -100 > -99)."""
    m = CALL_NAME_RE.match(name or "")
    return (m.group(1), int(m.group(2))) if m else ("", -1)


def fmt(dt):
    return dt.strftime("%Y-%m-%d %I:%M:%S %p MST").replace(" 0", " ") if dt else "unknown"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_bytes(p):
    with open(p, "rb") as fh:
        return fh.read()


def load_manifest(p):
    rows = []
    if not p or not Path(p).exists():
        return rows
    with open(p, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return rows


def load_summaries(p):
    """Return {call name: latest end datetime} from SUMMARIES.md headers."""
    out = {}
    if not p or not Path(p).exists():
        return out
    text = read_bytes(p).decode("utf-8", "replace")
    for m in SUMMARY_HDR_RE.finditer(text):
        end = parse_local(m.group(3))
        if end and (m.group(1) not in out or end > out[m.group(1)]):
            out[m.group(1)] = end
    return out


def load_relay_ends(p):
    """Return {'relay-<id8>': end datetime} from SUMMARIES.md relay-only block headers."""
    out = {}
    if not p or not Path(p).exists():
        return out
    for m in RELAY_HDR_RE.finditer(read_bytes(p).decode("utf-8", "replace")):
        stamps = STAMP_RE.findall(m.group(2).partition(" to ")[2]) or STAMP_RE.findall(m.group(2))
        if stamps and parse_local(stamps[-1]):
            out[m.group(1)] = parse_local(stamps[-1])
    return out


class Report:
    def __init__(self):
        self.fails, self.warns, self.infos, self.code = [], [], [], 0

    def fail(self, check, msg, code=1):
        self.fails.append(f"[{check}] {msg}")
        self.code = max(self.code, code)

    def warn(self, check, msg):
        self.warns.append(f"[{check}] {msg}")

    def info(self, msg):
        self.infos.append(msg)


def check_hot_start(path, r):
    p = Path(path)
    if not p.exists():
        r.fail("H1", f"HOT_START MISSING at {p}. The next call has no pointer table to load.", 2)
        return
    data = read_bytes(p)
    text = data.decode("utf-8", "replace")
    r.info(f"HOT_START: {p} {len(data)} B sha256 {sha256(data)}")
    if len(data) > HOT_START_CAP:
        r.fail("H1", f"HOT_START is {len(data)} B, over its {HOT_START_CAP} B cap; the tail may be cut at load.")
    elif len(data) >= 0.9 * HOT_START_CAP:
        r.warn("H1", f"HOT_START is {len(data)} B, {HOT_START_CAP - len(data)} B under its {HOT_START_CAP} B cap "
                     f"({100 * len(data) / HOT_START_CAP:.1f}%).")
    lines = [l for l in text.splitlines() if l.lstrip("- ").startswith("start_view:")]
    if not lines:
        r.fail("H2", f"HOT_START has no 'start_view:' line in {p}; cannot tell what the next call loads first.")
        return
    fields = [f.strip() for f in lines[0].split("|")]
    action = fields[1] if len(fields) > 1 else ""
    if OLD_VIEW in action:
        r.fail("H2", f"HOT_START start_view points at the old view ({OLD_VIEW}) instead of {NEW_VIEW}: "
                     f"'{action}'. This is the exact pointer fault found on 2026-11-17.")
    elif NEW_VIEW not in action and "rolling_summary.md" not in action and TIMELINE_VIEW not in action:
        # rolling layers since 2026-11-27 (call e478032b); session timeline pages since 2026-11-28 (call 77659293)
        r.fail("H2", f"HOT_START start_view does not name {NEW_VIEW} as the call-start read: '{action}'.")
    stale = [x for x in PC_START_PATHS if x in action]
    if stale:
        r.fail("H3", f"HOT_START start_view still reads the retired PC copy ({', '.join(stale)}): '{action}'. "
                     f"Since 2026-11-18 call start reads the box hot/HOT_START.txt and hot/near_field_digest.txt.")


def rendered_size(data):
    """Bytes as the Read tool shows the file: '%6d|' + line + newline for each line."""
    lines = data.decode("utf-8", "replace").splitlines()
    return sum(len(f"{i:6d}|".encode()) + len(l.encode()) + 1 for i, l in enumerate(lines, 1)), lines


def page_plan(lines, budget=PAGE_BUDGET):
    """(offset, limit) pages whose rendered size each stays under budget."""
    pages, start, acc = [], 1, 0
    for i, l in enumerate(lines, 1):
        b = len(f"{i:6d}|".encode()) + len(l.encode()) + 1
        if acc and acc + b > budget:
            pages.append((start, i - start))
            start, acc = i, 0
        acc += b
    pages.append((start, len(lines) - start + 1))
    return pages


def check_read_limit(args, r):
    must = [("HOT_START", args.hot_start), ("digest", args.digest)]
    if args.call_start_files.strip().lower() == "none":
        extra = []
    elif args.call_start_files.strip():
        extra = [x.strip() for x in args.call_start_files.split(",") if x.strip()]
    else:
        extra = [str(x) for x in CALL_START_FILES]
    for label, path in must + [(Path(x).name, x) for x in extra]:
        p = Path(path)
        if not p.exists():
            if (label, path) not in must:
                r.warn("R1", f"call-start file not found: {p}; its Read size was not checked.")
            continue
        size, lines = rendered_size(read_bytes(p))
        if size <= READ_FMT_LIMIT:
            continue
        pages = "; ".join(f"offset {o} limit {n}" for o, n in page_plan(lines))
        if (label, path) in must:
            r.fail("R1", f"{label} renders to {size} B in a Read, over the {READ_FMT_LIMIT} B one-Read limit; "
                         f"the middle would be silently dropped at call start. Shorten it and rebuild.")
        else:
            r.warn("R1", f"{p.name} renders to {size} B, over the {READ_FMT_LIMIT} B one-Read limit; "
                         f"read it in pages ({pages}), not in one Read.")


def check_digest(args, r, now):
    p = Path(args.digest)
    if not p.exists():
        r.fail("D1", f"DIGEST MISSING at {p}. Rebuild on the box: python3 /workspace/iris/ai-memory/build_digest.py, "
                     f"then rerun.", 2)
        return
    data = read_bytes(p)
    text = data.decode("utf-8", "replace")
    b, c = BUILT_RE.search(text), CALL_RE.search(text)
    r.info(f"digest: {p} {len(data)} B sha256 {sha256(data)}")
    if not (b and c):
        r.fail("D2", f"DIGEST MALFORMED {p} ({len(data)} B): no '# Built:' and/or '# Current call log:' header.", 2)
        return
    built, named = parse_local(b.group(1)), c.group(1)
    r.info(f"digest header: built {fmt(built)}; names {named}")
    if built is None:
        r.fail("D2", f"DIGEST MALFORMED {p}: Built time '{b.group(1)}' is unreadable.", 2)
        return
    if not DIGEST_MIN <= len(data) <= DIGEST_MAX:
        r.fail("D3", f"digest is {len(data)} B, outside {DIGEST_MIN}-{DIGEST_MAX} B; the build likely failed or overran.")

    rows = load_manifest(args.manifest)
    calls = [x for x in rows if x.get("kind") in ("final", "variant", "partial") and CALL_NAME_RE.match(x.get("name", ""))]
    newest_log = max((x["name"] for x in calls), key=call_key, default=None)
    summaries = load_summaries(args.summaries)
    newest_sum = max(summaries, key=call_key, default=None)
    r.info(f"newest secured call log (MANIFEST): {newest_log or 'none'}; newest SUMMARIES entry: {newest_sum or 'none'}")
    if not calls:
        r.warn("D4", f"no call logs found in MANIFEST {args.manifest}; cannot compare.")
    relay_ends = load_relay_ends(args.summaries)
    log_end = lambda n: max([e for e in (parse_local(x.get("call_end")) for x in calls
                                         if x["name"] == n and x.get("kind") in ("final", "variant")) if e], default=None)
    is_relay = named.startswith("relay-")
    if is_relay:
        named_end = relay_ends.get(named)
        if named_end is None:
            r.warn("D4", f"no SUMMARIES.md relay block for {named}; relay end time taken from last_call_closed.json if it names it.")
        else:
            later = [(n, e) for n, e in ((newest_log, log_end(newest_log) if newest_log else None),
                                         (newest_sum, summaries.get(newest_sum) if newest_sum else None)) if n and e and e > named_end]
            for n, e in later:
                r.fail("D4", f"digest is STALE: it names {named} (ended {fmt(named_end)}), but {n} ended later ({fmt(e)}).")
    else:
        if newest_log and call_key(named) < call_key(newest_log):
            r.fail("D4", f"digest is STALE: it names {named}, but {newest_log} is a newer secured call log. "
                         f"The next call would start from an older conversation.")
        if newest_sum and call_key(named) < call_key(newest_sum):
            r.fail("D4", f"digest is STALE: it names {named}, but SUMMARIES.md already has {newest_sum}.")
        named_end = log_end(named) or summaries.get(named)
        newer_relays = [(n, e) for n, e in relay_ends.items() if named_end and e > named_end
                        and not (newest_log and log_end(newest_log) and e <= log_end(newest_log))]
        if newer_relays:
            n, e = max(newer_relays, key=lambda t: t[1])
            r.warn("D4", f"{n} (relay-only close-out) ended {fmt(e)}, after {named}; if it has no PC log, rebuild so the digest names it.")

    ends = [("SUMMARIES relay block end", relay_ends[named])] if is_relay and named in relay_ends else []
    for x in calls:
        if x["name"] == named and x.get("kind") in ("final", "variant"):
            e = parse_local(x.get("call_end"))
            if e:
                ends.append(("MANIFEST call_end", e))
    if named in summaries:
        ends.append(("SUMMARIES header end", summaries[named]))
    lc = None
    if args.last_closed and Path(args.last_closed).exists():
        try:
            lc = json.loads(read_bytes(args.last_closed).decode("utf-8", "replace"))
        except json.JSONDecodeError:
            r.warn("D6", f"{args.last_closed} is not valid JSON; close flag not compared.")
    if lc:
        if lc.get("log") == named and parse_local(lc.get("ended_at")):
            ends.append(("last_call_closed ended_at", parse_local(lc.get("ended_at"))))
        lc_end = parse_local(lc.get("ended_at"))
        if lc.get("log") and lc.get("log") != named and (str(lc["log"]).startswith("relay-") or is_relay):
            ref = named_end
            if lc_end and ref and lc_end > ref:
                r.fail("D6", f"digest is STALE: last_call_closed.json says call {lc.get('call_id', '?')} "
                             f"({lc['log']}) closed at {fmt(lc_end)}, after the digest's {named}.")
            elif lc_end and ref:
                r.warn("D6", f"last_call_closed.json names {lc['log']}, older than the digest's {named}.")
        elif lc.get("log") and lc.get("log") != named:
            if call_key(lc["log"]) > call_key(named):
                r.fail("D6", f"digest is STALE: last_call_closed.json says call {lc.get('call_id', '?')} "
                             f"({lc['log']}) closed, but the digest names {named}.")
            else:
                r.warn("D6", f"last_call_closed.json names {lc['log']}, older than the digest's {named}.")
    if ends:
        src, latest_end = max(ends, key=lambda t: t[1])
        if built < latest_end:
            r.fail("D5", f"digest was BUILT BEFORE THE CALL ENDED: built {fmt(built)}, but {named} ended "
                         f"{fmt(latest_end)} ({src}). Its last turns are missing.")
    elif newest_log == named:
        r.warn("D5", f"no end time recorded for {named} (partial only?); build-after-end not verified.")
    if built > now + timedelta(minutes=5):
        r.fail("T1", f"digest Built time {fmt(built)} is in the future (now {fmt(now)}); clock or header is wrong.")

    if args.pc_copy:
        q = Path(args.pc_copy)
        if not q.exists():
            r.fail("X1", f"PC copy for comparison not found at {q}.", 2)
        else:
            other = read_bytes(q)
            if other != data:
                r.fail("X1", f"box copy and PC copy DIFFER: box {len(data)} B sha256 {sha256(data)[:16]}..., "
                             f"PC {len(other)} B sha256 {sha256(other)[:16]}.... The box holds a different build.")
    if args.expect_sha:
        if sha256(data).lower() != args.expect_sha.strip().lower():
            r.fail("X1", f"box copy sha256 {sha256(data)} does not match the PC-reported sha256 "
                         f"{args.expect_sha.strip().lower()}.")
    if args.expect_size is not None and args.expect_size != len(data):
        r.fail("X1", f"box copy is {len(data)} B but the PC reported {args.expect_size} B.")
    # X1 is optional since 2026-11-18: the box copy is canonical, so there is no PC copy to compare by default.


def run(argv=None, now=None, out=sys.stdout, err=sys.stderr):
    ap = argparse.ArgumentParser(description="Read-only freshness gate for the call-start memory.")
    for k, v in DEFAULTS.items():
        ap.add_argument("--" + k.replace("_", "-"), default=str(v))
    ap.add_argument("--pc-copy", help="a second copy of the digest (e.g. the PC file) to compare byte for byte")
    ap.add_argument("--expect-sha", help="sha256 the PC printed for its digest (PowerShell Get-FileHash, any case)")
    ap.add_argument("--expect-size", type=int, help="byte size the PC printed for its digest")
    ap.add_argument("--call-start-files", default="",
                    help="comma-separated extra call-start files for R1 (default: core files + profile/facts + MEMORY_BOOTSTRAP; 'none' = off)")
    ap.add_argument("--dry-run", action="store_true", help="print the report but always exit 0")
    args = ap.parse_args(argv)
    now = now or datetime.now()
    r = Report()
    check_digest(args, r, now)
    check_hot_start(args.hot_start, r)
    check_read_limit(args, r)
    status = {0: "OK", 1: "STALE", 2: "MISSING"}[r.code]
    print(f"freshness-gate {'(DRY RUN) ' if args.dry_run else ''}at {fmt(now)}", file=out)
    for m in r.infos:
        print("  " + m, file=out)
    for m in r.warns:
        print("  WARN " + m, file=out)
    for m in r.fails:
        print("  FAIL " + m, file=out)
    if r.code:
        banner = (f"FRESHNESS GATE: {status} ({len(r.fails)} problem{'s' if len(r.fails) != 1 else ''}). "
                  f"Close-out is NOT finished. Fix the items marked FAIL, then rerun.")
        print(banner, file=out)
        if err is not out:
            print(banner, file=err)
    else:
        print(f"FRESHNESS GATE: OK ({len(r.warns)} warning{'s' if len(r.warns) != 1 else ''})", file=out)
    if args.dry_run:
        print(f"(dry run: would exit {r.code})", file=out)
        return 0
    return r.code


if __name__ == "__main__":
    sys.exit(run())
