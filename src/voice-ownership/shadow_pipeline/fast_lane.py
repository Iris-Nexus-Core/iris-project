"""Fast lane (design doc section 11): key words from Drayden's turn -> exact search of the hot cache -> top few
verbatim raw lines with call id and MST time. No model, no llama-server, read-only on the cache.

Key words: a closed, no-model rule. Lower-case word tokens of 4+ characters, minus a stop list and fillers,
de-duplicated, longest first (length is the rarity proxy), at most MAX_KEYWORDS.
Search: one `rg -F -i` over hot_cache/segments with every key word as a pattern (OR), capped per file.
Rank: number of distinct key words on the line (exactness), then newest record, then kind preference
(raw-final / raw-variant ahead of relay ahead of app-render). A line must carry at least
min(2, number of key words) key words. Identical lines are shown once. At most MAX_HITS hits.
A turn with a single key word shorter than SINGLE_KEYWORD_MIN_LEN is a miss (too noisy).
A miss (no key words, no hits, timeout, error) is logged and costs nothing else.
"""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

HOT_CACHE = Path("/workspace/iris/hot_cache")
MAX_KEYWORDS = 5
MAX_HITS = 5
SINGLE_KEYWORD_MIN_LEN = 7
HIT_CHARS = 320
SECTION_CAP_TOKENS = 600
RG_TIMEOUT_S = 1.5
RG_MAX_PER_FILE = 400
KIND_PREF = {"raw-final": 0, "raw-variant": 0, "raw-pc": 1, "relay": 1, "app-render": 2, "epicenter-closed": 3}

STOP = set("""the and for that this with have from your about what when where were was are you not but all can will
just they them then than there their these those into also because been being could would should which while who whom
whose does doing done did dont don't its it's i'm im ive i've youre you're we're were weve we've going gonna wanna
yeah okay yes like really right well know think thing things something anything everything nothing some more most
much very only even still here over under again want need make made take back come came give gave said says tell
told look looks good great sure maybe kind sort lot little bit way ways actually basically literally probably
um uh hmm mhm let's lets that's thats what's whats it'll i'll you'll we'll he's she's they're isn't aren't wasn't
didn't doesn't can't cant won't wont get got gets getting see seen saw put puts one two three now today then
iris drayden okay alright yeah""".split())

_WORD = re.compile(r"[a-z0-9][a-z0-9'\-]*[a-z0-9]|[a-z0-9]")
_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M MST)")
_SEG = re.compile(r"^(seg-\d{4}\.log):(\d+):(\d+):(.*)$")


def keywords(text: str, k: int = MAX_KEYWORDS) -> list[str]:
    seen, out = set(), []
    for w in _WORD.findall((text or "").lower()):
        w = w.strip("'-")
        if len(w) < 4 or w in STOP or w.isdigit() or w in seen:
            continue
        seen.add(w)
        out.append(w)
    out.sort(key=len, reverse=True)       # stable: ties keep spoken order
    return out[:k]


def _load_hc():
    spec = importlib.util.spec_from_file_location("iris_hot_cache_ro", HOT_CACHE / "hot_cache.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


_LOC = {"mtime": None, "loc": None, "hc": None}


def _locator():
    """hot_cache.Locator over pointers.jsonl, rebuilt only when pointers.jsonl changes (read-only)."""
    if _LOC["hc"] is None:
        _LOC["hc"] = _load_hc()
    hc = _LOC["hc"]
    mt = hc.PTR.stat().st_mtime if hc.PTR.exists() else 0
    if _LOC["mtime"] != mt:
        _LOC["loc"], _LOC["mtime"] = hc.Locator(hc.load_ptrs()), mt
    return hc, _LOC["loc"]


@dataclass
class FastLaneResult:
    keywords: list = field(default_factory=list)
    hits: list = field(default_factory=list)       # dicts: call, kind, time_mst, seg, line, matched, text
    miss_reason: str | None = None
    search_ms: float = 0.0
    raw_rows: int = 0

    def summary(self) -> dict:
        d = asdict(self)
        d["hits"] = [{k: h[k] for k in ("call", "kind", "time_mst", "seg", "line", "matched")} for h in self.hits]
        return d


def search(text: str, segdir: Path | None = None, max_hits: int = MAX_HITS) -> FastLaneResult:
    t0 = time.perf_counter()
    r = FastLaneResult(keywords=keywords(text))
    try:
        if not r.keywords:
            r.miss_reason = "no_keywords"
            return r
        if len(r.keywords) == 1 and len(r.keywords[0]) < SINGLE_KEYWORD_MIN_LEN:
            r.miss_reason = "single_short_keyword"      # one short common word matches noise across the cache
            return r
        hc, loc = _locator()
        seg = Path(segdir or hc.SEGDIR)
        cmd = ["rg", "-n", "-b", "--no-heading", "-i", "-F", "--no-messages", "-m", str(RG_MAX_PER_FILE),
               "-g", "seg-*.log"]
        for w in r.keywords:
            cmd += ["-e", w]
        out = subprocess.run(cmd, cwd=seg, capture_output=True, text=True, errors="replace",
                             timeout=RG_TIMEOUT_S).stdout
        need = min(2, len(r.keywords))
        cands = []
        for ln in out.splitlines():
            m = _SEG.match(ln)
            if not m:
                continue
            r.raw_rows += 1
            body = m.group(4).strip()
            low = body.lower()
            matched = [w for w in r.keywords if w in low]
            if len(matched) < need or body.startswith("#### HC"):
                continue
            p, _ = loc.find(m.group(1), int(m.group(3)))
            st = _STAMP.match(body)
            cands.append({"call": p["id"] if p else "?", "kind": p["kind"] if p else "?",
                          "time_mst": st.group(1) if st else ((p or {}).get("start") or "?"),
                          "seg": m.group(1), "line": int(m.group(2)), "matched": matched,
                          "_tkey": hc.tkey(p) if p else "", "text": body})
        cands.sort(key=lambda c: (-len(c["matched"]), _neg(c["_tkey"]), KIND_PREF.get(c["kind"], 4)))
        seen = set()
        for c in cands:
            key = re.sub(r"\W+", " ", _STAMP.sub("", c["text"]).lower()).strip()[:160]
            if key in seen:
                continue
            seen.add(key)
            c.pop("_tkey", None)
            r.hits.append(c)
            if len(r.hits) >= max_hits:
                break
        if not r.hits:
            r.miss_reason = "no_hits"
    except subprocess.TimeoutExpired:
        r.miss_reason = "timeout"
    except Exception as e:  # a miss is a cheap miss
        r.miss_reason = f"error:{type(e).__name__}"
    finally:
        r.search_ms = round((time.perf_counter() - t0) * 1000, 2)
    return r


def _neg(tkey: str) -> str:
    """Sort newest first with an ascending sort: invert digits."""
    return "".join(chr(ord("9") - ord(ch) + ord("0")) if ch.isdigit() else ch for ch in tkey) or "~"


def render(res: FastLaneResult, cap_tokens: int = SECTION_CAP_TOKENS, cpt: int = 4) -> str:
    """Section text: verbatim raw lines (clipped), each with call id, kind and MST time. '' on a miss."""
    if not res.hits:
        return ""
    head = ("[fast lane: past raw lines from the hot cache matching words in Drayden's turn; verbatim; "
            f"key words: {', '.join(res.keywords)}]")
    lines, used = [head], len(head) // cpt + 1
    for h in res.hits:
        body = _STAMP.sub("", h["text"]).strip()
        if len(body) > HIT_CHARS:
            body = body[:HIT_CHARS] + " [...]"
        ln = f"- {h['call']} {h['kind']} {h['time_mst']} | {body}"
        t = len(ln) // cpt + 1
        if used + t > cap_tokens:
            break
        lines.append(ln)
        used += t
    return "\n".join(lines) if len(lines) > 1 else ""


if __name__ == "__main__":
    import sys
    res = search(" ".join(sys.argv[1:]))
    print(json.dumps(res.summary(), indent=1))
    print(render(res))
