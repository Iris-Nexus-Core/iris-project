"""Fast lane (design doc section 11): key words from Drayden's turn -> exact search of the hot cache -> top few
verbatim raw lines with call id and MST time. No model, no llama-server, read-only on the cache.

Key words: a closed, no-model rule. Lower-case word tokens of 4+ characters, minus a stop list and fillers,
de-duplicated, longest first (length is the rarity proxy), at most MAX_KEYWORDS.
Search (2026-11-28, call f509a432): the fast lane no longer runs its own `rg` over the raw transcripts. All
exact-word lookups go through the hot cache helper's two-pass search (hot_cache.two_pass_search, the function
behind `hc find2`): pass 1 = OR of the topic words (loaded words stripped), pass 2 = AND of the distinctive words
the pass-1 hits share; if pass 2 is empty the helper falls back to pass 1 (its own ranking). The fast lane keeps
its closed key-word rule, its caps (MAX_HITS hits, SECTION_CAP_TOKENS tokens) and its miss rules. On a pass-1
fallback a line must still carry at least min(2, number of key words) key words (the old noise floor).
Order is the helper's order; identical lines (time stamp ignored) are shown once; "#### HC" headers never.
A turn with a single key word shorter than SINGLE_KEYWORD_MIN_LEN is a miss (too noisy).
A miss (no key words, no hits, timeout, error) is logged and costs nothing else.
Seven-day first pass (load-in redesign, Drayden, call 77659293, 2026-11-28 10:08 PM MST): the search runs over
records from the last 7 days first (hot_cache.recent_days / since_key) and widens to the whole cache only when that
pass yields no line that clears the noise floor. Among kept hits, Drayden lines that core/importance.py rates
(decision / open ask / correction / personal; Iris's inference) rank above the helper's age order (decay = ranking,
not deletion). Section cap stays SECTION_CAP_TOKENS (600), inside the 400-800 token per-pull budget.

Distinctive-word rule (2026-12-01, Drayden t3307s; from the 651-packet review, where 24 of 58 hand reads found fast-lane
noise and 24% of turns got no hit): keywords now exclude a GENERIC list (everyday verbs and vague words such as propose,
estimate, similar) and apply known ASR swaps (rock -> grok); a keyword that occurs in >= 0.5% of all hot-cache lines is
COMMON (fast_lane_words.json, built from the cache). A turn needs at least one distinctive (non-common) keyword or it is
a miss (no_distinctive_keywords); a hit must match a distinctive keyword and at least min(2, number of key words) key
words; among equal importance, hits from the last 72 h rank first. `before_unix` (replay only) drops hits at or after
that time so a replay cannot see the future.
"""
from __future__ import annotations

import functools
import importlib.util
import json
import re
import threading
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

HOT_CACHE = Path("/workspace/iris/hot_cache")
MAX_KEYWORDS = 5
MAX_HITS = 5
SINGLE_KEYWORD_MIN_LEN = 7
HIT_CHARS = 320
SECTION_CAP_TOKENS = 600
KIND_PREF = {"raw-final": 0, "raw-variant": 0, "raw-pc": 1, "relay": 1, "app-render": 2, "epicenter-closed": 3}

# Active-rules overlay (context cortex evaluate-and-adjust loop; Drayden, live call 77659293, 2026-11-28 10:54 PM MST):
# the constants above are the defaults; live_cortex/adjustments/active_rules.json may override them, allowlisted and
# bounds-checked at read time. Any error -> the constants above.
_ARM = {"m": None, "tried": False}


def _knob(name: str, default: int) -> int:
    if not _ARM["tried"]:
        _ARM["tried"] = True
        try:
            import importlib.util as _u
            import os as _os
            f = _os.environ.get("IRIS_ACTIVE_RULES_MODULE") or str(Path(__file__).resolve().parent.parent
                                                                    / "live_cortex" / "active_rules.py")
            sp = _u.spec_from_file_location("iris_active_rules_fl", f)
            m = _u.module_from_spec(sp); sp.loader.exec_module(m)
            _ARM["m"] = m
        except Exception:
            _ARM["m"] = None
    try:
        return _ARM["m"].get(f"fast_lane.{name}", default) if _ARM["m"] else default
    except Exception:
        return default

STOP = set("""the and for that this with have from your about what when where were was are you not but all can will
just they them then than there their these those into also because been being could would should which while who whom
whose does doing done did dont don't its it's i'm im ive i've youre you're we're were weve we've going gonna wanna
yeah okay yes like really right well know think thing things something anything everything nothing some more most
much very only even still here over under again want need make made take back come came give gave said says tell
told look looks good great sure maybe kind sort lot little bit way ways actually basically literally probably
um uh hmm mhm let's lets that's thats what's whats it'll i'll you'll we'll he's she's they're isn't aren't wasn't
didn't doesn't can't cant won't wont get got gets getting see seen saw put puts one two three now today then
iris drayden okay alright yeah""".split())

# 2026-12-01: word lists built from the hot cache (see fast_lane_words.json "built")
try:
    _W = json.loads((Path(__file__).resolve().parent / "fast_lane_words.json").read_text())
except Exception:   # a missing/corrupt list means the old behaviour, never a failure
    _W = {}
COMMON = frozenset(_W.get("common", []))
GENERIC = frozenset(_W.get("generic", []))
ASR_FIXES = dict(_W.get("asr_fixes", {}))

_WORD = re.compile(r"[a-z0-9][a-z0-9'\-]*[a-z0-9]|[a-z0-9]")
_STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M MST)")
_SEG = re.compile(r"^(seg-\d{4}\.log):(\d+):(\d+):(.*)$")


def keywords(text: str, k: int | None = None) -> list[str]:
    k = _knob("MAX_KEYWORDS", MAX_KEYWORDS) if k is None else k
    seen, out = set(), []
    for w in _WORD.findall((text or "").lower()):
        w = ASR_FIXES.get(w.strip("'-"), w.strip("'-"))
        if len(w) < 4 or w in STOP or w in GENERIC or w.isdigit() or w in seen:
            continue
        seen.add(w)
        out.append(w)
    out.sort(key=len, reverse=True)       # stable: ties keep spoken order
    return out[:k]


_LOC = {"mtime": None, "loc": None, "hc": None, "hc_mtime": None}


def _load_hc():
    spec = importlib.util.spec_from_file_location("iris_hot_cache_ro", HOT_CACHE / "hot_cache.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _hc():
    """hot_cache module, reloaded only when hot_cache.py changes (other workers may edit the helper)."""
    f = HOT_CACHE / "hot_cache.py"
    mt = f.stat().st_mtime if f.exists() else 0
    if _LOC["hc"] is None or _LOC["hc_mtime"] != mt:
        _LOC["hc"], _LOC["hc_mtime"], _LOC["mtime"] = _memo_tkey(_load_hc()), mt, None
    return _LOC["hc"]


def _memo_tkey(hc):
    """Measured 2026-11-28: hc.tkey (one strptime per hit line, ~68k per turn) was ~40% of a two-pass call.
    tkey depends only on the record's start string, so this private module copy memoizes it. Same results;
    hot_cache.py itself is not changed."""
    orig = hc.tkey

    @functools.lru_cache(maxsize=8192)
    def by_start(start):
        return orig({"start": start})

    hc.tkey = lambda p: by_start(p.get("start") or "") if p else ""
    return hc


def _locator():
    """hot_cache.Locator over pointers.jsonl, rebuilt only when pointers.jsonl changes (read-only)."""
    hc = _hc()
    mt = hc.PTR.stat().st_mtime if hc.PTR.exists() else 0
    if _LOC["mtime"] != mt:
        _LOC["loc"], _LOC["mtime"] = hc.Locator(hc.load_ptrs()), mt
    return hc, _LOC["loc"]


_SEG_LOCK = threading.Lock()


def _two_pass(hc, words: list[str], n: int, segdir: Path | None, since: str = "") -> dict:
    """hc.two_pass_search; segdir (tests) repoints the helper's SEGDIR/PTR for this call only.
    since: 7-day tkey cutoff ('' = whole cache); ignored by an older helper without the parameter."""
    def run():
        if since:
            try:
                return hc.two_pass_search(words, n=n, since=since)
            except TypeError:
                return {"hits": [], "old_helper": True}
        return hc.two_pass_search(words, n=n)
    if segdir is None or Path(segdir) == Path(hc.SEGDIR):
        return run()
    with _SEG_LOCK:
        old = hc.SEGDIR, hc.PTR
        hc.SEGDIR, hc.PTR = Path(segdir), Path(segdir) / "pointers.jsonl"
        try:
            return run()
        finally:
            hc.SEGDIR, hc.PTR = old


@dataclass
class FastLaneResult:
    keywords: list = field(default_factory=list)
    hits: list = field(default_factory=list)       # dicts: call, kind, time_mst, seg, line, matched, text
    miss_reason: str | None = None
    search_ms: float = 0.0
    raw_rows: int = 0          # since 2026-11-28: pass-1 line count from the two-pass helper
    pass2_query: list = field(default_factory=list)
    fallback: bool = False
    tier: str = ""             # since 2026-11-28: "recent:7d" or "all"
    distinctive: list = field(default_factory=list)   # since 2026-12-01: key words that are not COMMON

    def summary(self) -> dict:
        d = asdict(self)
        d["hits"] = [{k: h[k] for k in ("call", "kind", "time_mst", "seg", "line", "matched")} for h in self.hits]
        return d


def search(text: str, segdir: Path | None = None, max_hits: int | None = None,
           before_unix: float | None = None, now_unix: float | None = None) -> FastLaneResult:
    t0 = time.perf_counter()
    max_hits = _knob("MAX_HITS", MAX_HITS) if max_hits is None else max_hits
    r = FastLaneResult(keywords=keywords(text))
    r.distinctive = [w for w in r.keywords if w not in COMMON]
    try:
        if not r.keywords:
            r.miss_reason = "no_keywords"
            return r
        if len(r.keywords) == 1 and len(r.keywords[0]) < _knob("SINGLE_KEYWORD_MIN_LEN", SINGLE_KEYWORD_MIN_LEN):
            r.miss_reason = "single_short_keyword"      # one short common word matches noise across the cache
            return r
        if COMMON and not r.distinctive:
            r.miss_reason = "no_distinctive_keywords"   # every key word occurs in >= 0.5% of all lines: matches noise
            return r
        hc = _hc()
        days = hc.recent_days() if hasattr(hc, "recent_days") else 0
        tiers = ([(f"recent:{days}d", hc.since_key(days))] if days and hasattr(hc, "since_key") else []) + [("all", "")]
        for tier, since in tiers:
            res = _two_pass(hc, r.keywords, max_hits * 8, segdir, since)
            r.hits = []
            _keep_hits(r, res, hc, max_hits, before_unix, now_unix)
            r.tier = tier
            if r.hits:
                break
        if not r.hits:
            r.miss_reason = "no_hits"
    except Exception as e:  # a miss is a cheap miss
        r.miss_reason = f"error:{type(e).__name__}"
    finally:
        r.search_ms = round((time.perf_counter() - t0) * 1000, 2)
    return r


def _imp(text: str) -> int:
    """Importance weight of a hit line (core/importance.py via the hot-cache helper; 0 if unavailable)."""
    try:
        return _hc().importance_weight(text)
    except Exception:
        return 0


def _stamp_unix(s: str) -> float | None:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    try:
        return datetime.strptime(s.replace(" MST", ""), "%Y-%m-%d %I:%M:%S %p").replace(tzinfo=ZoneInfo("America/Phoenix")).timestamp()
    except ValueError:
        return None


def _keep_hits(r: FastLaneResult, res: dict, hc, max_hits: int, before_unix: float | None = None,
               now_unix: float | None = None) -> None:
    if True:
        r.raw_rows = int(res.get("pass1_count") or 0)
        r.pass2_query = list(res.get("pass2_query") or [])
        r.fallback = bool(res.get("fallback"))
        need = min(2, len(r.keywords))          # 2026-12-01: always (was only on a pass-1 fallback)
        now_u = now_unix if now_unix is not None else time.time()
        seen = set()
        cand = []
        for h in res.get("hits") or []:
            body = (h.get("text") or "").strip()
            if not body or body.startswith("#### HC"):
                continue
            low = body.lower()
            matched = [w for w in r.keywords if hc.term_in(low, w)]
            if len(matched) < need or (COMMON and not any(w not in COMMON for w in matched)):
                continue
            if before_unix is not None:
                tu = _stamp_unix(_STAMP.match(body).group(1)) if _STAMP.match(body) else None
                if tu is not None and tu >= before_unix:
                    continue
            key = re.sub(r"\W+", " ", _STAMP.sub("", body).lower()).strip()[:160]
            if key in seen:
                continue
            seen.add(key)
            p = h.get("p")
            st = _STAMP.match(body)
            cand.append({"call": p["id"] if p else "?", "kind": p["kind"] if p else "?",
                         "time_mst": st.group(1) if st else ((p or {}).get("start") or "?"),
                         "seg": h.get("seg"), "line": int(h.get("ln") or 0), "matched": matched, "text": body})
            if len(cand) >= max_hits * 3:
                break
        # decay = ranking: importance (Iris's rule-based inference) first, then the helper's order (stable sort)
        def recent72(c):
            tu = _stamp_unix(c["time_mst"]) if _STAMP.match(c["time_mst"]) else None
            return tu is not None and 0 <= now_u - tu <= 72 * 3600
        cand = sorted(cand, key=lambda c: (-_imp(c["text"]), not recent72(c)))
        r.hits = cand[:max_hits]


def _neg(tkey: str) -> str:
    """Sort newest first with an ascending sort: invert digits."""
    return "".join(chr(ord("9") - ord(ch) + ord("0")) if ch.isdigit() else ch for ch in tkey) or "~"


def render(res: FastLaneResult, cap_tokens: int | None = None, cpt: int = 4) -> str:
    """Section text: verbatim raw lines (clipped), each with call id, kind and MST time. '' on a miss."""
    cap_tokens = _knob("SECTION_CAP_TOKENS", SECTION_CAP_TOKENS) if cap_tokens is None else cap_tokens
    hit_chars = _knob("HIT_CHARS", HIT_CHARS)
    if not res.hits:
        return ""
    head = ("[fast lane: past raw lines from the hot cache matching words in Drayden's turn; verbatim; "
            f"key words: {', '.join(res.keywords)}]")
    lines, used = [head], len(head) // cpt + 1
    for h in res.hits:
        body = _STAMP.sub("", h["text"]).strip()
        if len(body) > hit_chars:
            body = body[:hit_chars] + " [...]"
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
