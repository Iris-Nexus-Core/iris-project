#!/usr/bin/env python3
"""Iris hot memory cache: append-only store of FULL call transcripts and key context, outside the turn window.

Built 2026-11-28 (Drayden, call ed23df2e, approved 2:24 PM MST) after a search of summaries + day log missed a quote that
lived only in the full call transcript. Idea: raw text goes into segment files verbatim; one append-only pointer line
says where. No parsing, no index, no rebuild on write. Search = ripgrep over segments/.

Layout (primary: /workspace/iris/hot_cache/, mirrored to OneDrive GrokBot_Backup/iris-project/01-main-consciousness-ethics/hot_cache/):
  segments/seg-NNNN.log   raw text; each record = one header line + the raw bytes + newline. Never rewritten. Segment rolls at
                          ~900 KB (so each file fits the 1 MB OneDrive upload limit); a closed segment is chmod 0444.
  pointers.jsonl          one JSON line per record, written AFTER its bytes are on disk (the pointer is the commit):
                          {"v":1,"id","kind","start","end","seg","off","len","sha256","src","appended":"..."}
                          off/len address the raw bytes (header excluded). start/end are MST strings.
  RECALL_FIRST.md         the short how-to for Iris.

Commands (use the wrapper:  /workspace/iris/hot_cache/hc <command>):
  find WORD [WORD...] [-n 20] [-C 0] [-F] [--call ID] [--kind K]   exact search, all words must be on the line (case-insensitive)
  recall WORD...  [-n 8]     ranked natural-language search: lines matching the most distinct words, newest first on ties
  show ID [-g REGEX] [-C 2] [--kind K]   read one record straight from its pointer (whole record, or grep inside it)
  ensure --call ID8 [--log call-YYYY-MM-DD-NN.txt]   append this call's transcript if missing; print its pointer (idempotent)
  sync [--all] [--quiet]     append anything not yet cached: relay dumps, raw PC logs (final/variant), ended app-call records
                             with no relay dump, epicenter closed copies. Idempotent by sha256. Quiet period 15 min unless --all.
  append --id ID --kind K --file F [--start S --end E]   add any key-context file
  status | verify | mirror-plan
Env: HOT_CACHE_DISABLE=1 turns every write into a no-op (used by tests/shadow runs).
"""
from __future__ import annotations

import argparse
import bisect
import fcntl
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(os.environ.get("HOT_CACHE_ROOT") or Path(__file__).resolve().parent)
IRIS = Path(os.environ.get("HOT_CACHE_IRIS") or Path(__file__).resolve().parent.parent)
SEGDIR = ROOT / "segments"
PTR = ROOT / "pointers.jsonl"
LOCK = ROOT / ".lock"
SEG_MAX = 900_000
QUIET_S = 15 * 60
TZ = ZoneInfo("America/Phoenix")
TR = IRIS / "ai-memory" / "transcripts"
VOICE_CALLS = Path(os.environ.get("HOT_CACHE_VOICE_CALLS",
                   "/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls"))
STAMP_RE = re.compile(r"(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M MST)")
STOP = set("the and for that this with have from your about what when where were was are you not but all can will just they them then than "
           "there their said say like get got out into over how why who its our did does had has him her his she one two want need "
           "talked talk talking discussion morning today yesterday iris drayden call".split())


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def stamp_ms(ms) -> str:
    return datetime.fromtimestamp(float(ms) / 1000, TZ).strftime("%Y-%m-%d %-I:%M:%S %p MST")


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def disabled() -> bool:
    return os.environ.get("HOT_CACHE_DISABLE") == "1"


# ---------------------------------------------------------------- pointers
def load_ptrs() -> list[dict]:
    if not PTR.is_file():
        return []
    out = []
    for line in PTR.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # a torn last line never counts: no pointer, no record
    return out


def active_segment(need: int) -> Path:
    SEGDIR.mkdir(parents=True, exist_ok=True)
    segs = sorted(SEGDIR.glob("seg-*.log"))
    if segs:
        cur = segs[-1]
        if cur.stat().st_size == 0 or cur.stat().st_size + need <= SEG_MAX:
            return cur
        os.chmod(cur, 0o444)  # closed: read-only from here on
        n = int(cur.stem.split("-")[1]) + 1
    else:
        n = 1
    return SEGDIR / f"seg-{n:04d}.log"


_KNOWN: dict | None = None  # (sha, id, kind) -> pointer; filled once per process by sync() to skip the lock for known records


def append_record(rid: str, kind: str, data: bytes, src: str = "", start: str = "", end: str = "") -> tuple[dict, bool]:
    """Append raw bytes + one pointer line. Returns (pointer, newly_written)."""
    if disabled():
        return {}, False
    if not data.endswith(b"\n"):
        data += b"\n"
    h = sha(data)
    if _KNOWN is not None and (h, rid, kind) in _KNOWN:
        return _KNOWN[(h, rid, kind)], False
    ROOT.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        for p in load_ptrs():
            if p.get("sha256") == h and p.get("id") == rid and p.get("kind") == kind:
                return p, False
        header = f"\n#### HC id={rid} kind={kind} start={start} end={end} src={src} sha={h[:12]} ####\n".encode()
        seg = active_segment(len(header) + len(data))
        with open(seg, "ab") as f:
            f.seek(0, os.SEEK_END)
            off = f.tell() + len(header)
            f.write(header + data)
            f.flush()
            os.fsync(f.fileno())
        ptr = {"v": 1, "id": rid, "kind": kind, "start": start, "end": end, "seg": seg.name, "off": off,
               "len": len(data), "sha256": h, "src": src, "appended": now_iso()}
        with open(PTR, "ab") as f:
            f.write((json.dumps(ptr, ensure_ascii=False) + "\n").encode())
            f.flush()
            os.fsync(f.fileno())
        if _KNOWN is not None:
            _KNOWN[(h, rid, kind)] = ptr
        return ptr, True


def read_record(p: dict) -> bytes:
    with open(SEGDIR / p["seg"], "rb") as f:
        f.seek(p["off"])
        return f.read(p["len"])


# ---------------------------------------------------------------- sources
def span_from_text(t: str) -> tuple[str, str]:
    s = re.search(r"^# Started (.+)$", t, re.M)
    e = re.search(r"^# Ended (.+)$", t, re.M)
    if s and e:
        return s.group(1).strip(), e.group(1).strip()
    st = STAMP_RE.findall(t)
    return (st[0], st[-1]) if st else ("", "")


def render_app(rec: dict, id8: str) -> bytes:
    s = rec["startedAtMs"]
    e = rec.get("endedAtMs") or (s + (rec.get("durationMs") or 0))
    lines = [f"# App voice-call record rendered by hot_cache (no relay dump exists), call {id8}",
             f"# Started {stamp_ms(s)}", f"# Ended {stamp_ms(e)}",
             f"# Duration {round((rec.get('durationMs') or 0) / 60000, 1)} min; ending {rec.get('ending')}", ""]
    ev = [(t["atMs"], "Drayden" if t.get("speaker") == "user" else "Iris", t.get("text") or "") for t in rec.get("turns", [])]
    ev += [(c["atMs"], "tool", f"[{c.get('name')}]") for c in rec.get("toolCalls", []) if c.get("atMs")]
    for ms, who, txt in sorted(ev, key=lambda x: x[0]):
        lines.append(f"{stamp_ms(ms)}  {who}: {txt}")
    return ("\n".join(lines) + "\n").encode()


def add_file(rid, kind, path: Path):
    data = path.read_bytes()
    s, e = span_from_text(data.decode("utf-8", "replace"))
    return append_record(rid, kind, data, src=str(path.relative_to(IRIS)) if IRIS in path.parents else str(path), start=s, end=e)


def add_relay(id8):
    p = TR / "relay" / f"{id8}.relay.txt"
    return add_file(id8, "relay", p) if p.is_file() else None


def add_app(id8, bypass_quiet=False):
    hits = sorted(VOICE_CALLS.glob(f"call-{id8}*.json")) or sorted((TR / "raw/legacy/app-voice-calls").glob(f"call-{id8}*.json"))
    if not hits:
        return None
    rec = json.loads(hits[0].read_bytes())
    if not rec.get("turns") or "startedAtMs" not in rec:
        return None
    end_ms = rec.get("endedAtMs") or 0
    if not bypass_quiet and (not end_ms or time.time() - end_ms / 1000 < QUIET_S):
        return None
    return append_record(id8, "app-render", render_app(rec, id8), src=f"voice-calls/{hits[0].name}",
                         start=stamp_ms(rec["startedAtMs"]), end=stamp_ms(end_ms or rec["startedAtMs"]))


_MAN: dict | None = None


def manifest_rows() -> dict:
    global _MAN
    if _MAN is not None:
        return _MAN
    out = _MAN = {}
    mf = TR / "MANIFEST.jsonl"
    if mf.is_file():
        for line in mf.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                out[r["filename"]] = r
            except Exception:
                pass
    return out


def add_raw(name):
    p = TR / "raw" / name
    if not p.is_file():
        return None
    row = manifest_rows().get(f"raw/{name}", {})
    data = p.read_bytes()
    s, e = row.get("call_start") or "", row.get("call_end") or ""
    if not s:
        s, e = span_from_text(data.decode("utf-8", "replace"))
    stem = re.sub(r"\.variant-.*", "", p.stem)
    return append_record(stem, "raw-" + (row.get("kind") or "pc"), data, src=f"ai-memory/transcripts/raw/{name}", start=s, end=e)


def sync(all_=False) -> dict:
    global _KNOWN
    _KNOWN = {(p["sha256"], p["id"], p["kind"]): p for p in load_ptrs()}
    n = {"new": 0, "have": 0}
    def tally(r):
        if r:
            n["new" if r[1] else "have"] += 1
    relay_ids = set()
    for p in sorted((TR / "relay").glob("*.relay.txt")):
        relay_ids.add(p.name.split(".")[0])
        tally(add_relay(p.name.split(".")[0]))
    for p in sorted((TR / "raw").glob("call-*.txt")):
        tally(add_raw(p.name))
    ids = {m.group(1) for d in (VOICE_CALLS, TR / "raw/legacy/app-voice-calls") if d.is_dir()
           for f in d.glob("call-*.json") if (m := re.match(r"call-([0-9a-f]{8})", f.name))}
    for i in sorted(ids - relay_ids):
        tally(add_app(i, bypass_quiet=all_))
    ec = IRIS / "ai-memory/hot/epicenter_closed"
    for p in sorted(ec.glob("*_20*.md")) if ec.is_dir() else []:
        tally(add_file(p.name.split("_")[0], "epicenter-closed", p))
    return n


def ensure(call8, log=None):
    r = add_relay(call8) or add_app(call8, bypass_quiet=True)
    if log:
        r2 = add_raw(log)
        r = r or r2
    return r


def pointer_text(p: dict, new=None) -> str:
    return (f"hot_cache {p['seg']}@{p['off']}+{p['len']} id={p['id']} kind={p['kind']} sha256={p['sha256'][:12]} "
            f"(hot_cache/pointers.jsonl; read: hot_cache/hc show {p['id']})")


def cache_line(call8=None, log=None) -> str:
    """One '- Cache: ...' line for a SUMMARIES block; empty string when the cache is off or has nothing."""
    try:
        r = ensure(call8, log) if call8 else (add_raw(log) if log else None)
        return f"- Cache: {pointer_text(r[0])}\n" if r and r[0] else ""
    except Exception:
        return ""


# ---------------------------------------------------------------- search
SEG_RE = re.compile(r"^(seg-\d{4}\.log)([:-])(\d+)\2(\d+)\2(.*)$")


def rg(pats: list[str], fixed=False, ctx=0) -> list[tuple]:
    if not any(SEGDIR.glob("seg-*.log")):
        return []
    cmd = ["rg", "-n", "-b", "--no-heading", "-i", "--no-messages", "-g", "seg-*.log"]
    if fixed:
        cmd.append("-F")
    if ctx:
        cmd += ["-C", str(ctx)]
    for p in pats:
        cmd += ["-e", p]
    out = subprocess.run(cmd, cwd=SEGDIR, capture_output=True, text=True, errors="replace").stdout
    rows = []
    for line in out.splitlines():
        m = SEG_RE.match(line)
        if m:
            rows.append((m.group(1), int(m.group(3)), int(m.group(4)), m.group(5), m.group(2) == ":"))
    return rows


def tkey(p) -> str:
    """Sortable start time (ISO-ish) of a record; '' when unknown."""
    try:
        return datetime.strptime(p["start"].replace(" MST", ""), "%Y-%m-%d %I:%M:%S %p").strftime("%Y%m%d%H%M%S")
    except Exception:
        return ""


class Locator:
    def __init__(self, ptrs):
        self.by = {}
        for i, p in enumerate(ptrs):
            self.by.setdefault(p["seg"], []).append((p["off"], p, i))
        for v in self.by.values():
            v.sort(key=lambda x: x[0])
        self.offs = {k: [x[0] for x in v] for k, v in self.by.items()}

    def find(self, seg, b):
        offs = self.offs.get(seg, [])
        i = bisect.bisect_right(offs, b) - 1
        if i >= 0:
            p = self.by[seg][i][1]
            if b <= p["off"] + p["len"]:
                return p, self.by[seg][i][2]
        if i + 1 < len(offs):
            return self.by[seg][i + 1][1], self.by[seg][i + 1][2]
        return None, -1


def fmt(p, seg, ln, text, dup=0):
    ts = p["start"][:10] if p else "?"
    d = f"  (+{dup} identical elsewhere)" if dup else ""
    return f"{p['id'] if p else '?':<19} {p['kind'] if p else '?':<15} {ts} {seg}:{ln} | {text.strip()[:600]}{d}"


def cmd_find(a):
    words = [w for w in a.words if w]
    key = max(words, key=len)
    rows = rg([re.escape(key)] if a.F else [key], fixed=bool(a.F), ctx=a.C)
    low = [w.lower() for w in words]
    loc = Locator(load_ptrs())
    keep = []
    for seg, ln, b, text, is_match in rows:
        if is_match and not all(w in text.lower() for w in low):
            continue
        p, idx = loc.find(seg, b)
        if a.call and (not p or not p["id"].startswith(a.call)):
            continue
        if a.kind and (not p or p["kind"] != a.kind):
            continue
        keep.append((tkey(p) if p else "", seg, ln, text.strip(), is_match, p))
    keep.sort(key=lambda x: x[2])
    keep.sort(key=lambda x: x[0], reverse=True)  # newest record first (stable: line order kept inside a record)
    dups = {}
    for k in keep:
        if k[4]:
            dups[k[3]] = dups.get(k[3], 0) + 1
    seen, shown = set(), 0
    for idx, seg, ln, t, is_match, p in keep:
        if is_match:
            if t in seen:
                continue
            if shown >= a.n:
                continue
            seen.add(t)
            shown += 1
            print(fmt(p, seg, ln, t, dups[t] - 1))
        elif a.C and shown <= a.n:
            print("      " + t[:600])
    print(f"-- {len(dups)} distinct matching line(s) in {len({k[1] for k in keep})} segment(s); showing {shown}. "
          f"Read context: hot_cache/hc show <id> -g '<regex>' -C 3", file=sys.stderr)


def cmd_recall(a):
    words = []
    for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]+", " ".join(a.words)):
        wl = w.lower()
        if wl not in STOP and (len(wl) >= 4 or any(c.isdigit() for c in wl)) and wl not in words:
            words.append(wl)
    if not words:
        print("-- no usable words", file=sys.stderr)
        return
    rows = rg([re.escape(w) for w in words])
    loc = Locator(load_ptrs())
    uniq, seen = [], set()
    for seg, ln, b, text, _ in rows:
        t = text.strip()
        if t not in seen:
            seen.add(t)
            uniq.append((seg, ln, b, t))
    N = max(len(uniq), 2)
    df = {w: sum(1 for u in uniq if w in u[3].lower()) or 1 for w in words}
    wt = {w: math.log(N / df[w]) + 0.1 for w in words}  # rarer words count more (idf), so a line with the one rare word still surfaces
    scored = []
    for seg, ln, b, t in uniq:
        tl = t.lower()
        hit = [w for w in words if w in tl]
        p, idx = loc.find(seg, b)
        scored.append((sum(wt[w] for w in hit), tkey(p) if p else "", seg, ln, t, p, len(hit)))
    scored.sort(key=lambda x: x[3])
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    for sc, idx, seg, ln, t, p, k in scored[:a.n]:
        print(f"[{k}/{len(words)}] " + fmt(p, seg, ln, t))
    print(f"-- words: {' '.join(words)}; {len(scored)} distinct line(s) matched; showing {min(len(scored), a.n)}. "
          f"Exact AND search: hot_cache/hc find <words>", file=sys.stderr)


def cmd_show(a):
    ptrs = [p for p in load_ptrs() if p["id"].startswith(a.id) and (not a.kind or p["kind"] == a.kind)]
    if not ptrs:
        print(f"no record for id {a.id}", file=sys.stderr)
        return 1
    for p in ptrs:
        text = read_record(p).decode("utf-8", "replace")
        print(f"#### {pointer_text(p)}  [{p['start']} -> {p['end']}]")
        if a.g:
            lines = text.splitlines()
            rx = re.compile(a.g, re.I)
            hit = [i for i, l in enumerate(lines) if rx.search(l)]
            shown = set()
            for i in hit:
                for j in range(max(0, i - a.C), min(len(lines), i + a.C + 1)):
                    if j not in shown:
                        if shown and j - 1 not in shown:
                            print("--")
                        shown.add(j)
                        print(("> " if j == i else "  ") + lines[j])
            print(f"-- {len(hit)} hit(s)", file=sys.stderr)
        else:
            print(text)
    return 0


def cmd_status(a):
    ptrs = load_ptrs()
    segs = sorted(SEGDIR.glob("seg-*.log"))
    by = {}
    for p in ptrs:
        by[p["kind"]] = by.get(p["kind"], 0) + 1
    print(f"root {ROOT}\nrecords {len(ptrs)}  ids {len({p['id'] for p in ptrs})}  kinds {by}")
    print(f"segments {len(segs)}  bytes {sum(s.stat().st_size for s in segs):,}  pointers.jsonl {PTR.stat().st_size if PTR.exists() else 0:,} B")
    if ptrs:
        print(f"last pointer: {pointer_text(ptrs[-1])} appended {ptrs[-1]['appended']}")
    return 0


def cmd_verify(a):
    bad = 0
    for p in load_ptrs():
        try:
            ok = sha(read_record(p)) == p["sha256"]
        except Exception:
            ok = False
        if not ok:
            bad += 1
            print("BAD", p["id"], p["kind"], p["seg"], p["off"])
    print(f"verify: {'OK' if not bad else 'FAILED'} ({len(load_ptrs())} records, {bad} bad)")
    return 1 if bad else 0


def cmd_mirror_plan(a):
    """Files that need uploading to OneDrive: closed segments once; active segment + pointers + docs when changed."""
    led_p = ROOT / "onedrive_ledger.json"
    led = json.loads(led_p.read_text()) if led_p.exists() else {}
    todo = []
    for f in sorted(ROOT.glob("segments/seg-*.log")) + [PTR, ROOT / "RECALL_FIRST.md", ROOT / "hot_cache.py", ROOT / "hc"]:
        if f.is_file():
            h = sha(f.read_bytes())
            rel = str(f.relative_to(ROOT))
            if led.get(rel) != h:
                todo.append({"path": rel, "bytes": f.stat().st_size, "sha256": h})
    print(json.dumps({"upload": todo, "ledger": str(led_p), "dest": "GrokBot_Backup/iris-project/01-main-consciousness-ethics/hot_cache/",
                      "note": "after upload: hc mirror-record <rel>..."}, indent=1))


def cmd_mirror_record(a):
    led_p = ROOT / "onedrive_ledger.json"
    led = json.loads(led_p.read_text()) if led_p.exists() else {}
    for rel in a.paths:
        led[rel] = sha((ROOT / rel).read_bytes())
    led_p.write_text(json.dumps(led, indent=1, sort_keys=True))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("find"); s.add_argument("words", nargs="+"); s.add_argument("-n", type=int, default=20); s.add_argument("-C", type=int, default=0)
    s.add_argument("-F", action="store_true"); s.add_argument("--call"); s.add_argument("--kind"); s.set_defaults(f=cmd_find)
    s = sub.add_parser("recall"); s.add_argument("words", nargs="+"); s.add_argument("-n", type=int, default=8); s.set_defaults(f=cmd_recall)
    s = sub.add_parser("show"); s.add_argument("id"); s.add_argument("-g"); s.add_argument("-C", type=int, default=2); s.add_argument("--kind"); s.set_defaults(f=cmd_show)
    s = sub.add_parser("ensure"); s.add_argument("--call", required=True); s.add_argument("--log")
    s.set_defaults(f=lambda a: (lambda r: (print(pointer_text(r[0]) + ("  [new]" if r[1] else "  [already cached]")) or 0) if r and r[0] else
                                (print("hot_cache: nothing to cache for " + a.call + (" (disabled)" if disabled() else "")) or 1))(ensure(a.call, a.log)))
    s = sub.add_parser("sync"); s.add_argument("--all", action="store_true"); s.add_argument("--quiet", action="store_true")
    s.set_defaults(f=lambda a: (lambda n: (None if a.quiet else print(f"hot_cache sync: {n['new']} new, {n['have']} already cached")) or 0)(sync(a.all)))
    s = sub.add_parser("append"); s.add_argument("--id", required=True); s.add_argument("--kind", required=True); s.add_argument("--file", required=True)
    s.add_argument("--start", default=""); s.add_argument("--end", default="")
    s.set_defaults(f=lambda a: (lambda r: print(pointer_text(r[0]) + ("  [new]" if r[1] else "  [already cached]")) or 0)(
        append_record(a.id, a.kind, Path(a.file).read_bytes(), src=a.file, start=a.start, end=a.end)))
    sub.add_parser("status").set_defaults(f=cmd_status)
    sub.add_parser("verify").set_defaults(f=cmd_verify)
    sub.add_parser("mirror-plan").set_defaults(f=cmd_mirror_plan)
    s = sub.add_parser("mirror-record"); s.add_argument("paths", nargs="+"); s.set_defaults(f=cmd_mirror_record)
    a = ap.parse_args(argv)
    return a.f(a) or 0


if __name__ == "__main__":
    sys.exit(main())
