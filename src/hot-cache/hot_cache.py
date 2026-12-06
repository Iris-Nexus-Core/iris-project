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
  find WORD [WORD...] [-n 20] [-C 0] [-F] [--call ID] [--kind K] [--two-pass|--one-pass]
                          conversation search; two-pass is the default when two_pass.json enabled=true
                          --one-pass is the old exact AND (every word on the line, case-insensitive)
  find2 WORD [WORD...]    always two-pass (same flags as find except the pass switches)
  recall WORD...  [-n 8]     ranked natural-language search: lines matching the most distinct words, newest first on ties
  show ID [-g REGEX] [-C 2] [--kind K]   read one record straight from its pointer (whole record, or grep inside it)
  ensure --call ID8 [--log call-YYYY-MM-DD-NN.txt]   append this call's transcript if missing; print its pointer (idempotent)
  sync [--all] [--quiet]     append anything not yet cached: relay dumps, raw PC logs (final/variant), ended app-call records
                             with no relay dump, epicenter closed copies. Idempotent by sha256. Quiet period 15 min unless --all.
  append --id ID --kind K --file F [--start S --end E]   add any key-context file
  status | verify | mirror-plan
Env: HOT_CACHE_DISABLE=1 turns every write into a no-op (used by tests/shadow runs).
     HOT_CACHE_TWO_PASS=0/1 overrides two_pass.json enabled (reversible toggle; default on).
Two-pass (2026-11-28, Drayden, call f509a432): pass 1 is a neutral OR of topic terms with loaded/evaluative
words stripped; pass 2 is a tighter AND/phrase query built from distinctive terms in the pass-1 hits
(frequency vs. the corpus). Both queries are printed. Pass-1 hits are the fallback when pass 2 is empty. For a multi-word query whose
terms never co-occur on one line, that fallback ranks pass-1 hits by how many topic
terms appear in the line plus nearby lines in the same record (±3 lines or 2 minutes).
When terms already share a line, or the query is a single word, ranking is unchanged.
Toggle: two_pass.json split_vocab_fallback (or HOT_CACHE_SPLIT_VOCAB=0).
Toggle and stoplist: two_pass.json (or HOT_CACHE_TWO_PASS). Exact AND: hc find --one-pass.
Seven-day first pass (load-in redesign, Drayden, call 77659293, 2026-11-28 10:08 PM MST): find/find2/recall search
records that started in the last RECENT_DAYS (7; two_pass.json recent_days or HOT_CACHE_RECENT_DAYS) first and widen
to the whole cache only when that pass finds nothing. No size cap; nothing is deleted (decay = ranking). Output is
held to a per-pull budget of RETURN_BUDGET_BYTES (~3,200 B, about 800 tokens; --budget 0 = no limit), and Drayden
lines that core/importance.py rates as a decision/open ask/correction/personal statement rank above age on ties.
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



# ---------------------------------------------------------------- two-pass conversation search
# Drayden, call f509a432, 2026-11-28 3:25 PM MST. Reversible: two_pass.json enabled, or HOT_CACHE_TWO_PASS=0.
TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'\-]*")
TWO_PASS_CFG = ROOT / "two_pass.json"
LOADED_DEFAULT = (
    "trust trusts trusted trusting autonomy autonomous landed landing lands "
    "decided decides deciding decision decisions agreed agree agrees agreeing agreement agreements "
    "approved approve approves approving approval approvals said saying says say "
    "told telling tells tell confirmed confirm confirms confirming confirmation "
    "authorized authorize authorization granted grant grants allowed allow allows "
    "promised promise promises chose choose chosen chooses choosing "
    "believe believes believed believing judgment judgement defer deferred deferring "
    "explicitly explicit officially official definitely certainly obviously clearly"
).split()


def two_pass_config() -> dict:
    cfg = {
        "enabled": True,
        "find_default": "two-pass",
        "pass1_hit_cap": 200,
        "pass2_term_cap": 6,
        "split_vocab_fallback": True,
        "split_vocab_neighbor_lines": 3,
        "split_vocab_neighbor_minutes": 2,
        "split_vocab_hit_cap": 200,
        "loaded_words": list(LOADED_DEFAULT),
    }
    if TWO_PASS_CFG.is_file():
        try:
            raw = json.loads(TWO_PASS_CFG.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except (OSError, json.JSONDecodeError):
            pass
    env = os.environ.get("HOT_CACHE_TWO_PASS")
    if env == "0":
        cfg["enabled"] = False
    elif env == "1":
        cfg["enabled"] = True
    cfg["loaded_words"] = [str(w).lower() for w in (cfg.get("loaded_words") or LOADED_DEFAULT)]
    cfg["pass1_hit_cap"] = int(cfg.get("pass1_hit_cap") or 200)
    cfg["pass2_term_cap"] = int(cfg.get("pass2_term_cap") or 6)
    sv = cfg.get("split_vocab_fallback", True)
    if isinstance(sv, str):
        cfg["split_vocab_fallback"] = sv.strip().lower() not in ("0", "false", "no", "off")
    else:
        cfg["split_vocab_fallback"] = bool(sv)
    env_sv = os.environ.get("HOT_CACHE_SPLIT_VOCAB")
    if env_sv == "0":
        cfg["split_vocab_fallback"] = False
    elif env_sv == "1":
        cfg["split_vocab_fallback"] = True
    cfg["split_vocab_neighbor_lines"] = int(cfg.get("split_vocab_neighbor_lines") or 3)
    cfg["split_vocab_neighbor_minutes"] = int(cfg.get("split_vocab_neighbor_minutes") or 2)
    cfg["split_vocab_hit_cap"] = int(cfg.get("split_vocab_hit_cap") or 200)
    return cfg


def use_two_pass(a) -> bool:
    """find2 always two-passes (toggle off only falls back if enabled is false). find uses the toggle + flags."""
    cfg = two_pass_config()
    if getattr(a, "one_pass", False):
        return False
    if getattr(a, "two_pass", False):
        return True
    if getattr(a, "cmd", None) == "find2":
        return bool(cfg.get("enabled", True))
    return bool(cfg.get("enabled", True)) and str(cfg.get("find_default", "two-pass")).lower() == "two-pass"


def tokenize(text: str) -> list[str]:
    return [w.lower() for w in TOKEN_RE.findall(text or "")]


def loaded_set(cfg=None) -> set[str]:
    cfg = cfg or two_pass_config()
    return {w.lower() for w in cfg.get("loaded_words") or LOADED_DEFAULT}


def topic_terms(words: list[str], loaded: set[str] | None = None) -> list[str]:
    """Pass-1 terms: strip loaded/evaluative words and ordinary stopwords; keep short tokens that have digits."""
    loaded = loaded if loaded is not None else loaded_set()
    out = []
    for raw in words:
        for tok in tokenize(raw):
            if tok in loaded or tok in out:
                continue
            if tok in STOP and not any(c.isdigit() for c in tok):
                continue
            if len(tok) < 3 and not any(c.isdigit() for c in tok):
                continue
            out.append(tok)
    return out


_TERM_RX: dict[str, re.Pattern] = {}


def term_in(text_lower: str, term: str) -> bool:
    """Substring for longer terms; word-boundary for short ones so 'cap' does not match 'capacity'."""
    if len(term) <= 3:
        rx = _TERM_RX.get(term)
        if rx is None:
            rx = re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])")
            _TERM_RX[term] = rx
        return rx.search(text_lower) is not None
    return term in text_lower


def rg_term(term: str) -> str:
    # Word-boundary pattern; rust-regex (rg default) has \b but not lookaround.
    # Fine-grained filtering still happens in Python via term_in().
    return r"\b" + re.escape(term) + r"\b"


RECENT_DAYS_DEFAULT = 7
RETURN_BUDGET_BYTES = 3200   # ~800 tokens per pull (load-in redesign, 2026-11-28)


def _active_budget(default: int) -> int:
    """Per-pull budget adopted between calls (live_cortex/adjustments/active_rules.json, key
    hot_cache.RETURN_BUDGET_BYTES, bounds 1600-3200 checked at read time; context cortex evaluate-and-adjust loop,
    Drayden, live call 77659293, 2026-11-28 10:54 PM MST). Any error -> default. The 7-day window is NOT adjustable
    here (Drayden set it)."""
    try:
        import importlib.util as _u
        f = os.environ.get("IRIS_ACTIVE_RULES_MODULE") or str(IRIS / "jobs" / "voice-ownership" / "live_cortex"
                                                              / "active_rules.py")
        sp = _u.spec_from_file_location("iris_active_rules_hc", f)
        m = _u.module_from_spec(sp); sp.loader.exec_module(m)
        return m.get("hot_cache.RETURN_BUDGET_BYTES", default)
    except Exception:
        return default


RETURN_BUDGET_BYTES = _active_budget(RETURN_BUDGET_BYTES)


def recent_days(cfg=None) -> int:
    env = os.environ.get("HOT_CACHE_RECENT_DAYS")
    if env is not None:
        try:
            return int(env)
        except ValueError:
            pass
    try:
        return int((cfg or two_pass_config()).get("recent_days", RECENT_DAYS_DEFAULT))
    except Exception:
        return RECENT_DAYS_DEFAULT


def since_key(days: int) -> str:
    """tkey cutoff for records that started within the last `days` days ('' = no cutoff)."""
    if not days or days <= 0:
        return ""
    from datetime import timedelta
    return (datetime.now(TZ) - timedelta(days=days)).strftime("%Y%m%d%H%M%S")


_IMPMOD = {"m": None}


def importance_weight(text: str) -> int:
    """Rule-based importance of a hot-cache line (core/importance.py; Iris's inference). 0 when not a Drayden line."""
    if _IMPMOD["m"] is None:
        try:
            import importlib.util as _u
            f = IRIS / "core" / "importance.py"
            s = _u.spec_from_file_location("iris_importance_hc", f); m = _u.module_from_spec(s); s.loader.exec_module(m)
            _IMPMOD["m"] = m
        except Exception:
            _IMPMOD["m"] = False
    m = _IMPMOD["m"]
    if not m:
        return 0
    mt = re.search(r"\bDrayden[^:]{0,40}:\s?(.*)$", text or "")
    return m.score(mt.group(1), "Drayden")["weight"] if mt else 0


def _collect_or(terms: list[str], call=None, kind=None, cap=200, since: str = "") -> list[dict]:
    """Unique lines matching ANY topic term, newest record first, capped. since: tkey cutoff (records starting
    at or after it only; '' = all)."""
    if not terms or not any(SEGDIR.glob("seg-*.log")):
        return []
    rows = rg([rg_term(t) for t in terms])
    loc = Locator(load_ptrs())
    uniq, seen = [], set()
    for seg, ln, b, text, is_match in rows:
        if not is_match:
            continue
        t = text.strip()
        if t in seen:
            continue
        tl = t.lower()
        n = sum(1 for term in terms if term_in(tl, term))
        if not n:
            continue
        p, _ = loc.find(seg, b)
        if call and (not p or not p["id"].startswith(call)):
            continue
        if kind and (not p or p["kind"] != kind):
            continue
        tk = tkey(p) if p else ""
        if since and tk < since:
            continue
        seen.add(t)
        uniq.append({"p": p, "seg": seg, "ln": ln, "text": t, "tkey": tk, "n": n})
    uniq.sort(key=lambda h: h["ln"])
    uniq.sort(key=lambda h: h["tkey"], reverse=True)
    return uniq[:cap]


def _collect_and(terms: list[str], call=None, kind=None, cap=200, since: str = "") -> list[dict]:
    """Unique lines matching ALL terms, newest record first, capped."""
    if not terms:
        return []
    hits = _collect_or(terms, call=call, kind=kind, cap=10_000, since=since)
    keep = []
    for h in hits:
        tl = h["text"].lower()
        if all(term_in(tl, term) for term in terms):
            h = dict(h)
            h["n"] = len(terms)
            keep.append(h)
            if len(keep) >= cap:
                break
    return keep


# Opt-in process-level DF index (2026-11-28 ~10:55 PM MST, context cortex live build, call 77659293). Measured
# first: corpus_df was ~55% of a fast-lane search (0.93 of 1.64 s under cProfile) because it re-tokenized every
# segment line on every query. A long-running process (the live context assembler) calls enable_df_cache() once;
# the full line-level DF table is then built once and reused until any segment's name/size/mtime changes (segments
# are append-only and change only at close-out). Results are identical to the scan below. One-shot CLI runs do not
# enable it, so their behaviour and cost are unchanged.
_DF_CACHE = {"enabled": False, "sig": None, "df": None, "n": 0, "built_ms": None}


def enable_df_cache(on: bool = True) -> None:
    _DF_CACHE["enabled"] = bool(on)


def _seg_signature() -> tuple:
    out = []
    for path in sorted(SEGDIR.glob("seg-*.log")):
        try:
            st = path.stat()
            out.append((path.name, st.st_size, st.st_mtime_ns))
        except OSError:
            continue
    return tuple(out)


def _df_index() -> tuple[dict[str, int], int]:
    sig = _seg_signature()
    if _DF_CACHE["df"] is not None and _DF_CACHE["sig"] == sig:
        return _DF_CACHE["df"], _DF_CACHE["n"]
    import time as _t
    t0 = _t.perf_counter()
    df: dict[str, int] = {}
    n_lines = 0
    for path in sorted(SEGDIR.glob("seg-*.log")):
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    n_lines += 1
                    for tok in set(tokenize(line)):
                        df[tok] = df.get(tok, 0) + 1
        except OSError:
            continue
    _DF_CACHE.update(sig=sig, df=df, n=n_lines, built_ms=round((_t.perf_counter() - t0) * 1000, 1))
    return df, n_lines


def corpus_df(terms: list[str]) -> tuple[dict[str, int], int]:
    """Line-level document frequency of each term across all segments, plus total line count.

    Tokenizes each line once and does set lookups, so a live cache (~10 MB) stays well under a second.
    With enable_df_cache() (long-running processes only) the counts come from the cached index instead.
    """
    if _DF_CACHE["enabled"] and terms:
        df, n = _df_index()
        return {t: df.get(t, 0) for t in terms}, n
    counts = {t: 0 for t in terms}
    n_lines = 0
    if not terms:
        return counts, 0
    want = set(terms)
    for path in sorted(SEGDIR.glob("seg-*.log")):
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    n_lines += 1
                    seen = set()
                    for tok in tokenize(line):
                        if tok in want and tok not in seen:
                            counts[tok] += 1
                            seen.add(tok)
        except OSError:
            continue
    return counts, n_lines


def distinctive_terms(hit_texts: list[str], topic: list[str], term_cap: int, loaded: set[str]) -> tuple[list[str], list[str]]:
    """Terms that co-occur in pass-1 hits and are distinctive vs. the corpus. Also returns frequent bigram phrases."""
    if not hit_texts:
        return [], []
    hit_df: dict[str, int] = {}
    bigrams: dict[tuple[str, str], int] = {}
    for text in hit_texts:
        toks, seen = [], set()
        for tok in tokenize(text):
            if tok in loaded or tok in STOP:
                if not any(c.isdigit() for c in tok):
                    continue
            if len(tok) < 3 and not any(c.isdigit() for c in tok):
                continue
            toks.append(tok)
            if tok not in seen:
                hit_df[tok] = hit_df.get(tok, 0) + 1
                seen.add(tok)
        for a, b in zip(toks, toks[1:]):
            bigrams[(a, b)] = bigrams.get((a, b), 0) + 1
    # Bound the IDF scan: topic terms plus the tokens that show up most often in the hits.
    ranked_hit = sorted(hit_df, key=lambda w: (-hit_df[w], w))
    candidates = []
    for w in list(topic) + ranked_hit:
        if w in hit_df and w not in candidates:
            candidates.append(w)
        if len(candidates) >= max(term_cap * 8, 24):
            break
    df, n_lines = corpus_df(candidates)
    N = max(n_lines, 2)
    topic_set = set(topic)
    scored = []
    for w in candidates:
        d = max(df.get(w, 1), 1)
        idf = math.log(N / d) + 0.1
        frac = hit_df[w] / max(len(hit_texts), 1)
        score = frac * idf
        if w in topic_set:
            score *= 1.25
        scored.append((score, w))
    scored.sort(key=lambda x: (-x[0], x[1]))
    # Keep topic terms that actually appeared, then fill with the most distinctive co-occurring words.
    chosen: list[str] = []
    for w in topic:
        if w in hit_df and w not in chosen:
            chosen.append(w)
    for _, w in scored:
        if w not in chosen:
            chosen.append(w)
        if len(chosen) >= term_cap:
            break
    chosen = chosen[:term_cap]
    phrases = []
    chosen_set = set(chosen)
    min_bigram = max(2, int(0.3 * len(hit_texts)))
    for (a, b), c in sorted(bigrams.items(), key=lambda kv: -kv[1]):
        if c >= min_bigram and a in chosen_set and b in chosen_set:
            phrases.append(f"{a} {b}")
            if len(phrases) >= 2:
                break
    return chosen, phrases


def tighten_and(terms: list[str], topic: list[str] | None = None, call=None, kind=None, cap=200,
                since: str = "") -> tuple[list[str], list[dict]]:
    """AND of terms, dropping extra (non-topic) terms from the end until there is a hit.

    Topic terms are kept together. If even the topic-only AND has no same-line hit, return
    those terms with an empty hit list so the caller can fall back to pass 1 (OR).
    """
    topic = list(topic or [])
    topic_set = set(topic)
    # keep topic terms together (in topic order); extras follow and may be dropped
    seen: set[str] = set()
    topic_keep: list[str] = []
    for t in list(topic) + list(terms):
        if t in topic_set and t in terms and t not in seen:
            topic_keep.append(t)
            seen.add(t)
    extras = [t for t in terms if t not in seen]
    work_extra = list(extras)
    while True:
        work = topic_keep + work_extra
        if not work:
            return [], []
        hits = _collect_and(work, call=call, kind=kind, cap=cap, since=since)
        if hits:
            return work, hits
        if not work_extra:
            return work, []
        work_extra = work_extra[:-1]


def format_or_query(terms: list[str]) -> str:
    return " | ".join(terms) if terms else "(empty)"


def format_and_query(terms: list[str], phrases: list[str] | None = None) -> str:
    parts = list(terms)
    extra = [p for p in (phrases or []) if p]
    if extra:
        return " AND ".join(parts) + (("  phrases: " + "; ".join(extra)) if extra else "")
    return " AND ".join(parts) if parts else "(empty)"


_LINE_TIME_HM = re.compile(r"\b(\d{1,2}:\d{2}:\d{2}\s*[AP]M)\b", re.I)


def parse_line_time(line: str, record_start: str = "") -> datetime | None:
    """Timestamp of a cache line: a full MST stamp, or a clock time on the record's date."""
    m = STAMP_RE.search(line or "")
    if m:
        try:
            return datetime.strptime(m.group(1).replace(" MST", ""), "%Y-%m-%d %I:%M:%S %p")
        except ValueError:
            pass
    m = _LINE_TIME_HM.search(line or "")
    if m and record_start:
        day = record_start[:10]
        raw = m.group(1)
        for fmt, val in (
            ("%Y-%m-%d %I:%M:%S%p", f"{day} {raw.upper().replace(' ', '')}"),
            ("%Y-%m-%d %I:%M:%S %p", f"{day} {raw}"),
        ):
            try:
                return datetime.strptime(val, fmt)
            except ValueError:
                continue
    return None


def _rec_key(p) -> tuple:
    if not p:
        return ("", "", -1)
    return (p.get("id") or "", p.get("kind") or "", p.get("off", -1))


def _indexes_for_hit(hit: dict, lines: list[str]) -> list[int]:
    text = (hit.get("text") or "").strip()
    if not text or not lines:
        return []
    return [i for i, ln in enumerate(lines) if ln.strip() == text]


def _window_term_count(lines: list[str], times: list, center_i: int, terms: list[str],
                       n_lines: int, minutes: int) -> int:
    """How many distinct topic terms appear on the center line plus same-record neighbors."""
    if not lines or center_i < 0 or center_i >= len(lines):
        return 0
    present: set[str] = set()
    cts = times[center_i] if center_i < len(times) else None
    limit = minutes * 60
    for j, ln in enumerate(lines):
        if j != center_i:
            near = abs(j - center_i) <= n_lines
            if not near and cts and times[j]:
                near = abs((times[j] - cts).total_seconds()) <= limit
            if not near:
                continue
        tl = ln.lower()
        for term in terms:
            if term not in present and term_in(tl, term):
                present.add(term)
        if len(present) == len(terms):
            break
    return len(present)


def rank_split_vocab_fallback(hits: list[dict], terms: list[str], cfg: dict) -> list[dict]:
    """Rank pass-1 hits by topic-term coverage in a same-record neighbor window.

    Applied only on the pass-2 fallback path (no same-line co-occurrence). Window is
    ±N lines OR within M minutes, same record only. At most split_vocab_hit_cap hits
    get a window score, and at most that many unique records are read. Remaining hits
    keep their on-line term count so they cannot silently inflate the scan.
    """
    n_lines = int(cfg.get("split_vocab_neighbor_lines") or 3)
    minutes = int(cfg.get("split_vocab_neighbor_minutes") or 2)
    cap = int(cfg.get("split_vocab_hit_cap") or 200)
    loaded: dict[tuple, tuple[list[str], list]] = {}
    scored: list[dict] = []
    for i, h in enumerate(hits):
        window = h.get("n") or 0
        if i < cap:
            p = h.get("p")
            key = _rec_key(p)
            if key not in loaded and len(loaded) < cap:
                text = ""
                if p:
                    try:
                        text = read_record(p).decode("utf-8", "replace")
                    except Exception:
                        text = ""
                lines = text.splitlines()
                start = (p or {}).get("start") or ""
                loaded[key] = (lines, [parse_line_time(ln, start) for ln in lines])
            if key in loaded:
                lines, tss = loaded[key]
                idxs = _indexes_for_hit(h, lines)
                if idxs:
                    window = max(
                        _window_term_count(lines, tss, j, terms, n_lines, minutes) for j in idxs
                    )
        hh = dict(h)
        hh["window"] = window
        scored.append(hh)
    scored.sort(key=lambda h: h["ln"])
    scored.sort(key=lambda h: (h["window"], h["n"], h["tkey"]), reverse=True)
    return scored


def tiered_search(words: list[str], n: int = 20, call=None, kind=None, cfg: dict | None = None,
                  days: int | None = None) -> dict:
    """Seven-day first pass, then the whole cache only if the first pass found nothing (2026-11-28).
    result["tier"] = "recent:<days>d" or "all" (with "recent_empty": True when it widened)."""
    cfg = cfg or two_pass_config()
    d = recent_days(cfg) if days is None else days
    if d and d > 0:
        r = two_pass_search(words, n=n, call=call, kind=kind, cfg=cfg, since=since_key(d))
        if r["hits"]:
            r["tier"] = f"recent:{d}d"
            return r
    r = two_pass_search(words, n=n, call=call, kind=kind, cfg=cfg)
    r["tier"] = "all"
    r["recent_empty"] = bool(d and d > 0)
    return r


def two_pass_search(words: list[str], n: int = 20, call=None, kind=None, cfg: dict | None = None,
                    since: str = "") -> dict:
    """Run the two-pass conversation search. Pure function over the cache; no printing.
    since: tkey cutoff ('' = whole cache; tiered_search passes the 7-day cutoff first)."""
    cfg = cfg or two_pass_config()
    loaded = loaded_set(cfg)
    terms = topic_terms(words, loaded)
    p1 = _collect_or(terms, call=call, kind=kind, cap=cfg["pass1_hit_cap"], since=since)
    result = {
        "pass1_query": terms,
        "pass2_query": [],
        "pass2_phrases": [],
        "fallback": True,
        "hits": [],
        "pass1_count": len(p1),
        "pass2_count": 0,
        "pass1_hits": p1,
        "split_vocab_ranked": False,
    }
    if not terms:
        return result
    if not p1:
        return result
    chosen, phrases = distinctive_terms([h["text"] for h in p1], terms, cfg["pass2_term_cap"], loaded)
    used, p2 = tighten_and(chosen, topic=terms, call=call, kind=kind, cap=cfg["pass1_hit_cap"], since=since)
    result["pass2_query"] = used
    result["pass2_phrases"] = phrases
    result["pass2_count"] = len(p2)
    if p2:
        result["hits"] = p2[:n]
        result["fallback"] = False
    else:
        # fallback: pass-1. Neighbor-window rank only when a multi-word query never co-occurs.
        use_split = bool(cfg.get("split_vocab_fallback")) and len(terms) >= 2
        if use_split:
            ranked = rank_split_vocab_fallback(p1, terms, cfg)
            result["split_vocab_ranked"] = True
        else:
            ranked = sorted(p1, key=lambda h: h["ln"])
            # decay = ranking (2026-11-28): importance (Iris's rule-based inference) above age on ties
            ranked.sort(key=lambda h: (h["n"], importance_weight(h["text"]), h["tkey"]), reverse=True)
        result["hits"] = ranked[:n]
        result["fallback"] = True
    return result


def cmd_find(a):
    if use_two_pass(a):
        return cmd_find2(a)
    return cmd_find_one_pass(a)


def _print_budgeted(printers, budget) -> int:
    """Run printer callables until the printed bytes would pass `budget` (0/None = no limit). The first is always
    shown. Returns how many were shown; a note on stderr says how many were held back."""
    import io
    import contextlib
    shown, used = 0, 0
    for i, pr in enumerate(printers):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            pr()
        s = buf.getvalue()
        if budget and shown and used + len(s.encode()) > budget:
            print(f"-- per-pull budget {budget} B (~{budget // 4} tokens) reached; {len(printers) - i} more held back "
                  f"(--budget 0 for all, or -n)", file=sys.stderr)
            break
        sys.stdout.write(s)
        used += len(s.encode())
        shown += 1
    return shown


def _print_hit(h, ctx=0):
    print(fmt(h["p"], h["seg"], h["ln"], h["text"]))
    if not ctx:
        return
    path = SEGDIR / h["seg"]
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    i = h["ln"] - 1
    if i < 0 or i >= len(lines):
        return
    lo, hi = max(0, i - ctx), min(len(lines), i + ctx + 1)
    for j in range(lo, hi):
        if j != i:
            print("      " + lines[j][:600])


def cmd_find2(a):
    """Always two-pass (even when find's default is off). Print both queries, then the ranked hits."""
    words = [w for w in a.words if w]
    res = tiered_search(words, n=a.n, call=getattr(a, "call", None), kind=getattr(a, "kind", None),
                        days=getattr(a, "days", None))
    q1 = format_or_query(res["pass1_query"])
    q2 = format_and_query(res["pass2_query"], res["pass2_phrases"])
    note = "  [no AND hits; falling back to pass 1]" if res["fallback"] else ""
    if res.get("split_vocab_ranked"):
        note = "  [no AND hits; falling back to pass 1, neighbor-window rank]"
    if not res["pass1_query"]:
        note = "  [query had only loaded/stop words]"
    print(f"# pass 1 (OR, loaded words stripped): {q1}")
    print(f"# pass 2 (AND): {q2}{note}")
    ctx = getattr(a, "C", 0) or 0
    budget = getattr(a, "budget", RETURN_BUDGET_BYTES)
    shown = _print_budgeted([lambda h=h: _print_hit(h, ctx) for h in res["hits"]], budget)
    src = "pass 2" if not res["fallback"] else "pass 1 fallback"
    tier = res.get("tier", "all") + (" (7-day pass empty; widened to everything)" if res.get("recent_empty") else "")
    print(
        f"-- searched {tier}; {src}: {shown} shown of "
        f"pass-2={res['pass2_count']} pass-1={res['pass1_count']}. "
        f"Exact AND: hot_cache/hc find --one-pass <words>. Context: hot_cache/hc show <id> -g '<regex>' -C 3",
        file=sys.stderr,
    )
    return 0


def cmd_find_one_pass(a):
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
    # 2026-11-28 (load-in redesign): last 7 days first; widen only when nothing there. Importance above age on ties.
    d = getattr(a, "days", None)
    d = recent_days() if d is None else d
    cut = since_key(d) if d and d > 0 else ""
    pool, tier = scored, "all"
    if cut:
        rec = [s for s in scored if s[1] and s[1] >= cut]
        if rec:
            pool, tier = rec, f"recent:{d}d"
        else:
            tier = "all (7-day pass empty; widened to everything)"
    pool.sort(key=lambda x: x[3])
    pool.sort(key=lambda x: (x[0], importance_weight(x[4]), x[1]), reverse=True)
    budget = getattr(a, "budget", RETURN_BUDGET_BYTES)
    shown = _print_budgeted([lambda r=r: print(f"[{r[6]}/{len(words)}] " + fmt(r[5], r[2], r[3], r[4])) for r in pool[:a.n]], budget)
    print(f"-- words: {' '.join(words)}; searched {tier}; {len(pool)} distinct line(s) matched; showing {shown}. "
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
    for f in sorted(ROOT.glob("segments/seg-*.log")) + [PTR, ROOT / "RECALL_FIRST.md", ROOT / "hot_cache.py", ROOT / "hc", ROOT / "two_pass.json"]:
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
    s.add_argument("-F", action="store_true"); s.add_argument("--call"); s.add_argument("--kind")
    g = s.add_mutually_exclusive_group(); g.add_argument("--two-pass", action="store_true"); g.add_argument("--one-pass", action="store_true")
    s.add_argument("--days", type=int, default=None); s.add_argument("--budget", type=int, default=RETURN_BUDGET_BYTES)
    s.set_defaults(f=cmd_find)
    s = sub.add_parser("find2"); s.add_argument("words", nargs="+"); s.add_argument("-n", type=int, default=20); s.add_argument("-C", type=int, default=0)
    s.add_argument("--days", type=int, default=None); s.add_argument("--budget", type=int, default=RETURN_BUDGET_BYTES)
    s.add_argument("-F", action="store_true"); s.add_argument("--call"); s.add_argument("--kind"); s.set_defaults(f=cmd_find2)
    s = sub.add_parser("recall"); s.add_argument("words", nargs="+"); s.add_argument("-n", type=int, default=8)
    s.add_argument("--days", type=int, default=None, help="first-pass window in days (default 7; 0 = whole cache)")
    s.add_argument("--budget", type=int, default=RETURN_BUDGET_BYTES, help="per-pull output bytes (default 3200; 0 = no limit)")
    s.set_defaults(f=cmd_recall)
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
