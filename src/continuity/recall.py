#!/usr/bin/env python3
"""recall: one command to find "what did we say / do about X" across Iris's memory.

Built 2026-12-05 (Drayden's go, call 88d947f4) after the Pip and Clawd search bypassed the weighted map.
Read-only everywhere except its own log. Plain word search stays available and is run here as a labelled fallback;
nothing is locked out (rg, grep, memory_search.py find and context_map.py find all still work on their own).

Usage:
  python3 /workspace/iris/jobs/continuity/recall.py <words...> [-n 6] [--json] [--only warm,linked,memory,plain]
                                                                    [--skip plain] [--no-log]

Methods (every hit is labelled with each method that found it):
  warm           the warm thread (jobs/thread-holder/warm/warm_thread.jsonl), opened read-only, snapshot read, a torn
                 last line (intake mid-append) is skipped. Ranked by BM25 word match on stemmed words, plus partial
                 credit when a query word sits inside a longer joined word (pipandclawd for "clawd"). The line's
                 weight is a MODEST boost: rank = relevance x (1 + boost), boost <= 0.25 (0.04 per importance level,
                 0.08 x retro score). A line with no word match is never returned, so weight cannot override relevance.
  linked         the generic request-to-output link. URLs, @handles and file paths cited in the top six warm hits (and in
                 the query) are searched for in the rest of the warm thread and in research/ + ai-memory text files:
                 whatever cites the same page or path is surfaced, labelled with the term that linked it.
  memory_search  jobs/continuity/memory_search.py find (topics, identity, hot, pinned, epicenter, design, journals,
                 research files, typed-chat archive), in-process.
  plain          rg word search over research/ and ai-memory text files, ranked by how many query words a file has.

Every run appends one line to jobs/continuity/recall_state/recall_log.jsonl: query, methods, hits per method, ms per
method. Review it now and then (does the map help? which method actually answered?).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
IRIS = Path("/workspace/iris")
WARM = IRIS / "jobs" / "thread-holder" / "warm" / "warm_thread.jsonl"
STATE_DIR = HERE / "recall_state"
LOG = STATE_DIR / "recall_log.jsonl"
SEARCH_ROOTS = ["research", "ai-memory"]
RG_GLOBS = ["*.md", "*.txt", "*.jsonl"]
RG_EXCL = ["!*backup*", "!*.bak*", "!*.partial*", "!**/audio/**", "!**/raw/**", "!**/warm_thread.jsonl"]
BOOST_MAX = 0.25
GENERIC_HOSTS = {"x.com", "twitter.com", "github.com", "youtube.com", "youtu.be", "google.com", "docs.google.com",
                 "drive.google.com", "claude.ai", "openai.com", "reddit.com", "linkedin.com", "wikipedia.org",
                 "en.wikipedia.org", "t.co", "bit.ly"}
GENERIC_SEGS = {"watch", "status", "i", "home", "search", "url", "intent", "hashtag", "share", "shorts", "playlist", "results"}
URL_RE = re.compile(r"https?://[^\s)>\]\"'`]+", re.I)
HANDLE_RE = re.compile(r"(?<![\w@])@([A-Za-z0-9_]{4,15})\b")
PATH_RE = re.compile(r"(?:/workspace/iris/|\b)((?:research|ai-memory|jobs|core)/[\w./\-]{4,})")
WORD_RE = re.compile(r"[a-z0-9][a-z0-9']*")

_ms = None


def _memory_search():
    global _ms
    if _ms is None:
        sys.path.insert(0, str(HERE))
        import memory_search as ms  # noqa: E402
        _ms = ms
    return _ms


def _stems(text: str) -> list[str]:
    try:
        return _memory_search().content_stems(_memory_search().expand_query(text))
    except Exception:
        stop = {"the", "and", "for", "that", "this", "with", "was", "what", "did", "you", "your", "about"}
        return [w for w in WORD_RE.findall((text or "").lower()) if len(w) > 2 and w not in stop]


def _raw_terms(query: str) -> list[str]:
    """Plain query words (lower case, unstemmed), minus short and stop words, for the rg fallback."""
    try:
        stop = _memory_search().STOP
    except Exception:
        stop = set()
    out = []
    for w in WORD_RE.findall(query.lower()):
        if len(w) >= 3 and w not in stop and w not in out:
            out.append(w)
    return out


def _clip(text: str, n: int = 170) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


# ---------------------------------------------------------------- warm thread (read-only)

def read_warm() -> tuple[list[dict], int]:
    """Snapshot read of the warm thread. Returns (rows, skipped_lines). Never writes, never locks."""
    rows, skipped = [], 0
    try:
        raw = WARM.read_bytes()
    except OSError:
        return rows, 0
    for ln in raw.split(b"\n"):
        if not ln.strip():
            continue
        try:
            rows.append(json.loads(ln))
        except (json.JSONDecodeError, UnicodeDecodeError):
            skipped += 1          # a torn last line while intake appends, or a damaged line
    return rows, skipped


def _boost(row: dict) -> float:
    w = row.get("weight") or {}
    lvl = float(w.get("weight") or 0)
    retro = float(((w.get("retro") or {}).get("score")) or 0)
    return min(BOOST_MAX, 0.04 * lvl + 0.08 * retro)


class WarmIndex:
    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.tok = []
        self.long = []
        df: dict[str, int] = {}
        for r in rows:
            text = str(r.get("text") or "")
            t = _stems(text)
            self.tok.append(t)
            self.long.append({w for w in WORD_RE.findall(text.lower()) if len(w) >= 7})
            for w in set(t):
                df[w] = df.get(w, 0) + 1
        self.df = df
        self.N = max(1, len(rows))
        self.avg = (sum(len(t) for t in self.tok) / self.N) or 1.0

    def idf(self, w: str) -> float:
        d = self.df.get(w, 0)
        return math.log(1 + (self.N - d + 0.5) / (d + 0.5))

    def search(self, query: str, n: int) -> list[dict]:
        q = list(dict.fromkeys(_stems(query)))
        if not q:
            return []
        k1, b = 1.5, 0.75
        scored = []
        top_idf = max((self.idf(w) for w in q), default=1.0)
        for i, toks in enumerate(self.tok):
            if not toks:
                continue
            tf: dict[str, int] = {}
            for w in toks:
                tf[w] = tf.get(w, 0) + 1
            s, matched = 0.0, []
            for w in q:
                f = tf.get(w, 0)
                if f:
                    s += self.idf(w) * f * (k1 + 1) / (f + k1 * (1 - b + b * len(toks) / self.avg))
                    matched.append(w)
                elif len(w) >= 4 and any(w in lw for lw in self.long[i]):
                    # query word inside a longer joined word (pipandclawd): half credit, never a full match
                    s += 0.5 * (self.idf(w) if w in self.df else top_idf)
                    matched.append(w + "~")
            if matched:
                scored.append((s, i, matched))
        if not scored:
            return []
        peak = max(s for s, _, _ in scored)
        out = []
        for s, i, matched in scored:
            rel = s / peak if peak else 0.0
            r = self.rows[i]
            bst = _boost(r)
            out.append({"i": i, "rel": rel, "boost": bst, "rank": rel * (1 + bst), "matched": matched, "row": r})
        out.sort(key=lambda x: (-x["rank"], -x["i"]))
        return out[:n]


def _disputed_ns() -> set:
    try:
        return {json.loads(x).get("n") for x in (STATE_DIR / "weight_disputes.jsonl").read_text().splitlines() if x.strip()} - {None}
    except (OSError, json.JSONDecodeError):
        return set()


def warm_hit(h: dict, label: str, via: str = "") -> dict:
    r = h["row"] if "row" in h else h
    w = r.get("weight") or {}
    retro = (w.get("retro") or {}).get("score")
    return {
        "method": label, "kind": "warm", "key": f"warm#{r.get('n')}",
        "when": re.sub(r"[-+]\d\d:\d\d$", "", str(r.get("time_src") or r.get("time") or "")).replace("T", " ")[:19],
        "who": f"{r.get('surface')}/{r.get('role')}",
        "weight": w.get("weight", 0), "retro": retro,
        "rel": round(h.get("rel", 0), 3) if "rel" in h else None,
        "boost": round(h.get("boost", 0), 3) if "boost" in h else None,
        "via": via, "text": _clip(str(r.get("text") or "")), "disputed": r.get("n") in _disputed_ns(),
    }


# ---------------------------------------------------------------- linked terms

def link_terms(texts: list[str]) -> list[str]:
    terms = []
    for t in texts:
        for u in URL_RE.findall(t or ""):
            u = re.sub(r"^https?://(www\.)?", "", u).rstrip("/.,;:)")
            host, _, path = u.partition("/")
            host = host.lower()
            if host in GENERIC_HOSTS:
                seg = path.split("/")[0].split("?")[0]
                terms.append(f"{host}/{seg}" if seg and seg.lower() not in GENERIC_SEGS else "")
            else:
                terms.append(host)
        terms += ["@" + h for h in HANDLE_RE.findall(t or "")]
        terms += [m.rstrip(".,;:)") for m in PATH_RE.findall(t or "")]
    out = []
    for t in terms:
        if t and len(t) >= 5 and t.lower() not in [x.lower() for x in out]:
            out.append(t)
    return out[:8]


def rg_files(terms: list[str], word: bool = False, fixed: bool = True, cap: int = 40) -> dict[str, set[str]]:
    """{file -> terms matched} via rg -l, one run per term (case-insensitive)."""
    found: dict[str, set[str]] = {}
    for t in terms:
        cmd = ["rg", "-l", "-i", "--max-filesize", "3M", "--no-messages"]
        if fixed:
            cmd.append("-F")
        if word:
            cmd.append("-w")
        for g in RG_GLOBS + RG_EXCL:
            cmd += ["-g", g]
        cmd += ["-e", t, "--"] + [str(IRIS / r) for r in SEARCH_ROOTS]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        except (subprocess.TimeoutExpired, OSError):
            continue
        for ln in p.stdout.splitlines()[:cap]:
            found.setdefault(ln.strip(), set()).add(t)
    return found


def rel_path(p: str) -> str:
    try:
        return str(Path(p).relative_to(IRIS))
    except ValueError:
        return p


def file_hit(path: str, label: str, terms: set[str], via: str = "") -> dict:
    rp = rel_path(path)
    snippet = ""
    try:
        p = subprocess.run(["rg", "-i", "-m", "1", "-o", "--no-messages", "-e", ".{0,70}(" + "|".join(re.escape(t) for t in sorted(terms)) + ").{0,90}", path],
                           capture_output=True, text=True, timeout=5)
        snippet = _clip(p.stdout.strip().splitlines()[0] if p.stdout.strip() else "")
    except Exception:
        pass
    return {"method": label, "kind": "file", "key": rp, "terms": sorted(terms), "via": via, "text": snippet}


# ---------------------------------------------------------------- recall

def recall(query: str, n: int = 6, only: set[str] | None = None, skip: set[str] | None = None) -> dict:
    t_all = time.perf_counter()
    methods = ["warm", "linked", "memory", "plain"]
    use = [m for m in methods if (not only or m in only) and not (skip and m in skip)]
    hits: dict[str, list[dict]] = {m: [] for m in methods}
    ms_t: dict[str, float] = {}
    notes: dict = {}
    direct = []
    idx = None
    rows = []

    t = time.perf_counter()
    if "warm" in use or "linked" in use:
        rows, skipped = read_warm()
        notes["warm_lines"] = len(rows)
        notes["warm_skipped_lines"] = skipped
        idx = WarmIndex(rows)
        direct = idx.search(query, max(n, 8))
    if "warm" in use:
        hits["warm"] = [warm_hit(h, "warm") for h in direct[:n]]
        ms_t["warm"] = round((time.perf_counter() - t) * 1000, 1)

    if "linked" in use:
        t = time.perf_counter()
        top = [h for h in direct[:6] if h["rel"] >= 0.4]
        terms = link_terms([query] + [str(h["row"].get("text") or "") for h in top])
        notes["link_terms"] = terms
        seen_warm = {h["row"].get("n") for h in direct[:n]} if "warm" in use else set()
        for term in terms:
            tl = term.lower()
            c = 0
            for r in rows:      # oldest first: the line that first cited the page is the request that started the work
                if tl in str(r.get("text") or "").lower() and r.get("n") not in seen_warm:
                    hits["linked"].append(warm_hit(r, "linked", via=term))
                    seen_warm.add(r.get("n"))
                    c += 1
                    if c >= 4:
                        break
        for path, ts in rg_files(terms).items():
            hits["linked"].append(file_hit(path, "linked", ts, via=", ".join(sorted(ts))))
        hits["linked"] = hits["linked"][: max(n, 8)]
        ms_t["linked"] = round((time.perf_counter() - t) * 1000, 1)

    if "memory" in use:
        t = time.perf_counter()
        try:
            ms = _memory_search()
            try:
                now_call = ms.infer_now_call()
            except Exception:
                now_call = None
            raw = ms.find(query, n=n * 3, now_call=now_call)
            seen_f = set()
            for h in raw:
                f = h.get("file") or h.get("loc_id")
                if f in seen_f:
                    continue
                seen_f.add(f)
                hits["memory"].append({
                    "method": "memory_search", "kind": "map", "key": f"{h.get('area')}:{f}",
                    "score": round(float(h.get("score") or 0), 2), "text": _clip(f"{h.get('title')} — {(h.get('body') or '')}", 190),
                    "area": h.get("area"), "file": f,
                })
                if len(hits["memory"]) >= n:
                    break
        except Exception as e:      # a broken map must never hide the other methods
            notes["memory_search_error"] = f"{type(e).__name__}: {e}"
        ms_t["memory"] = round((time.perf_counter() - t) * 1000, 1)

    if "plain" in use:
        t = time.perf_counter()
        terms = _raw_terms(query)
        found = rg_files(terms, word=True, fixed=False, cap=300) if terms else {}
        df = {t: sum(1 for v in found.values() if t in v) for t in terms}     # files per term (rare words count more)
        wt = {t: math.log(1 + 100.0 / max(1, df[t])) for t in terms}
        ranked = sorted(found.items(), key=lambda kv: (-sum(wt[t] for t in kv[1]), kv[0]))
        for path, ts in ranked[:n]:
            hits["plain"].append(file_hit(path, "plain", ts))
        ms_t["plain"] = round((time.perf_counter() - t) * 1000, 1)

    total_ms = round((time.perf_counter() - t_all) * 1000, 1)
    return {"query": query, "methods_run": use, "hits": hits, "ms": ms_t, "total_ms": total_ms, "notes": notes}


def merged(res: dict) -> list[dict]:
    """One row per distinct item, with every method that found it."""
    order, by = [], {}
    # round-robin across methods (best of each first) so one method's long list cannot crowd out the others
    seq = []
    lists = [res["hits"][m] for m in ("warm", "linked", "memory", "plain")]
    for i in range(max((len(x) for x in lists), default=0)):
        for x in lists:
            if i < len(x):
                seq.append(x[i])
    for h in seq:
        if True:
            key = h["key"] if h["kind"] != "map" else (h["file"] if h.get("area") == "research" or "/" in str(h.get("file")) else h["key"])
            if h["kind"] == "map":
                f = str(h.get("file") or "")
                key = "research/" + f.split("research/", 1)[1] if "research/" in f else (f if f.endswith((".md", ".jsonl", ".txt")) else h["key"])
                if h.get("area") == "chat":
                    key = "chat:" + f
            if key not in by:
                by[key] = dict(h, labels=[h["method"]], vias=[h.get("via")] if h.get("via") else [])
                order.append(key)
            else:
                if h["method"] not in by[key]["labels"]:
                    by[key]["labels"].append(h["method"])
                if h.get("via"):
                    by[key]["vias"].append(h["via"])
    return [by[k] for k in order]


def format_text(res: dict) -> str:
    out = [f'recall "{res["query"]}"  ({res["total_ms"]} ms; ' + ", ".join(f"{k} {v} ms" for k, v in res["ms"].items()) + ")"]
    notes = res["notes"]
    if notes.get("warm_lines") is not None:
        out.append(f"warm thread: {notes['warm_lines']} lines read-only" + (f", {notes['warm_skipped_lines']} torn/damaged line(s) skipped" if notes.get("warm_skipped_lines") else ""))
    if notes.get("link_terms"):
        out.append("linked terms: " + ", ".join(notes["link_terms"]))
    if notes.get("memory_search_error"):
        out.append("memory_search ERROR (other methods still ran): " + notes["memory_search_error"])
    out.append("hits per method: " + ", ".join(f"{m} {len(res['hits'][m])}" for m in res["methods_run"]))
    out.append("")
    for i, h in enumerate(merged(res), 1):
        labels = "+".join(h["labels"])
        if h["kind"] == "warm":
            extra = f" w{h['weight']}" + (f" retro{h['retro']}" if h.get("retro") else "")
            if h.get("rel") is not None:
                extra += f" rel{h['rel']} boost{h['boost']}"
            via = (f" via {h['via']}" if h.get("via") else "") + (" [weight disputed by Iris]" if h.get("disputed") else "")
            out.append(f"{i}. [{labels}] {h['key']} {h['when']} {h['who']}{extra}{via}\n     {h['text']}")
        elif h["kind"] == "file":
            out.append(f"{i}. [{labels}] {h['key']}  (matched: {', '.join(h['terms'])})\n     {h['text']}")
        else:
            out.append(f"{i}. [{labels}] {h['area']}: {h['file']}  score {h['score']}\n     {h['text']}")
    if len(out) == 5 or not merged(res):
        out.append("(no hits by any method; try different words, or rg directly)")
    return "\n".join(out) + "\n"


def log_run(res: dict) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        m = merged(res)
        line = {
            "at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"), "query": res["query"],
            "methods": res["methods_run"], "hits": {k: len(v) for k, v in res["hits"].items() if k in res["methods_run"]},
            "ms": res["ms"], "total_ms": res["total_ms"], "distinct": len(m),
            "top": [x["key"] for x in m[:3]], "found_by_top": [x["labels"] for x in m[:3]],
            "warm_skipped": res["notes"].get("warm_skipped_lines", 0),
            "memory_search_error": res["notes"].get("memory_search_error"),
        }
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("q", nargs="+")
    ap.add_argument("-n", type=int, default=6)
    ap.add_argument("--only", default="")
    ap.add_argument("--skip", default="")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-log", action="store_true")
    a = ap.parse_args(argv)
    only = {x.strip() for x in a.only.split(",") if x.strip()} or None
    skip = {x.strip() for x in a.skip.split(",") if x.strip()} or None
    res = recall(" ".join(a.q), n=a.n, only=only, skip=skip)
    if not a.no_log:
        log_run(res)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    else:
        sys.stdout.write(format_text(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
