"""Context cortex, SHADOW MODE. A small local model selects and orders candidate lines for the per-turn part
of Iris's briefing packet. Code does everything that must be exact:
  * locked slices (identity core as packaged, GUARDRAILS.md, Guest's consent line) are inserted from disk by code,
    never sent to the model, and verified by sha256 / byte match after assembly;
  * Drayden's lines (speaker Drayden or any quoted span) are always inserted verbatim from source by ID;
  * only non-Drayden lines may be compressed, and each compression is lexically checked (numbers, names,
    negations) and replaced by the verbatim line if anything is missing;
  * slice budgets and the total cap (config packet_levers.total_cap_tokens) are enforced by code;
  * any failure (malformed JSON, unknown ID, hash mismatch, over cap, timeout, server down, GUEST_HERE on) falls
    back to the deterministic packet from context_packager.
Read-only on memory files, config and the packager."""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
import urllib.request
from dataclasses import dataclass, field, asdict
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
from context_packager import levers as LV  # noqa: E402
from context_packager import est_tokens, sha256_text  # noqa: E402

CFG = json.loads((HERE / "cortex_config.json").read_text())
ROOT = Path("/workspace/iris")
GUEST_MARK = "Guest's speech-layer consent"
LOCKED_KEYWORDS = ("guest", "consent", "personb", "ethics boundary", "voiceprint", "personf caution", "guest_here")
NEG = {"no", "not", "never", "don't", "dont", "do not", "can't", "cannot", "won't", "isn't", "wasn't", "without",
       "none", "nothing", "stays off", "off"}


def sha(b: str) -> str:
    return hashlib.sha256(b.encode("utf-8")).hexdigest()


@dataclass
class Line:
    id: str
    source: str
    lineno: int
    text: str
    drayden: bool
    tokens: int


# ---------------- candidate pool ----------------
def _norm_words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9']{3,}", s.lower()))


def is_locked_like(text: str, guard_lines: list[str]) -> bool:
    """True if a candidate line repeats locked material (guardrails / consent). Such lines never enter the pool."""
    low = text.lower()
    if any(k in low for k in LOCKED_KEYWORDS):
        return True
    w = _norm_words(text)
    if len(w) < 4:
        return False
    for g in guard_lines:
        gw = _norm_words(g)
        if len(gw) >= 4 and len(w & gw) / max(1, len(w | gw)) >= 0.5:
            return True
    return False


def is_drayden(source: str, text: str) -> bool:
    t = text.lstrip("- ").lower()
    if source == "pinned":
        return True
    if re.match(r"^(\d{1,2}:\d{2}(:\d{2})? ?[ap]m )?drayden\b", t) or " drayden " in t[:60] and '"' in text:
        return True
    return '"' in text or "\u201c" in text   # any quoted span is treated as his words: verbatim only


def split_lines(source: str, text: str, prefix: str, guard_lines: list[str], locked_text: str = "") -> list[Line]:
    out, n = [], 0
    for i, ln in enumerate(text.splitlines(), 1):
        s = ln.rstrip()
        if not s.strip() or s.startswith("#") or s.lower().startswith(("section last written", "last written")):
            continue
        if is_locked_like(s, guard_lines) or (len(s.strip()) > 20 and s.strip() in locked_text):
            continue   # locked material (or a copy of an identity-core line) never enters the pool
        n += 1
        out.append(Line(f"{prefix}{n}", source, i, s, is_drayden(source, s), est_tokens(s + "\n")))
    return out


def build_pool(sources: dict[str, str]) -> list[Line]:
    guard_lines = [g for g in sources.get("guardrails", "").splitlines() if len(g.strip()) > 20]
    locked = sources.get("guardrails", "") + "\n" + sources.get("identity_core", "")
    pool = []
    pool += split_lines("pinned", sources.get("pinned", ""), "P", guard_lines, locked)
    pool += split_lines("where_we_are", sources.get("where_we_are", ""), "W", guard_lines, locked)
    pool += split_lines("recent_turns", sources.get("recent_turns", ""), "R", guard_lines, locked)
    pool += split_lines("epicenter", sources.get("epicenter", ""), "E", guard_lines, locked)
    return pool


# ---------------- model call ----------------
SYSTEM = (
    "You are Iris's context selector. You pick which numbered lines Iris should be briefed with for the "
    "current ask, most useful first. Rules: choose by relevance to the ask and the live thread; prefer current "
    "state over stale items; keep Drayden's own words when they bear on the ask. Return JSON only. "
    "'order' lists the IDs to include, most important first (at most 12). Every ID in 'order' must have a "
    "'reasons' entry {id, code} whose code is one of: matches_open_ask, recent_decision, standing_preference, "
    "topic_support, continuity_from_last_call, low_relevance. If the RECENT section has any lines, 'order' must "
    "include at least one R-ID. 'compress' may shorten up to a few long "
    "non-quoted Iris notes (only IDs offered as compressible); keep every name, number and negation; never change "
    "meaning. 'tone' is one short phrase about how the live thread reads, or empty.")


def schema(pool: list[Line]) -> dict:
    ids = [l.id for l in pool]
    comp = [l.id for l in pool if not l.drayden and l.tokens > 40] or ["NONE"]
    max_order = int(CFG.get("max_order", 12))
    codes = list(CFG.get("reason_codes") or [])
    return {"type": "object", "properties": {
        "order": {"type": "array", "items": {"type": "string", "enum": ids}, "maxItems": max_order},
        "reasons": {"type": "array", "maxItems": max_order, "items": {"type": "object", "properties": {
            "id": {"type": "string", "enum": ids},
            "code": {"type": "string", "enum": codes}}, "required": ["id", "code"]}},
        "compress": {"type": "array", "maxItems": CFG["max_compress"], "items": {"type": "object", "properties": {
            "id": {"type": "string", "enum": comp},
            "text": {"type": "string", "maxLength": CFG["max_compress_chars"]}}, "required": ["id", "text"]}},
        "tone": {"type": "string", "maxLength": 80}},
        "required": ["order", "reasons", "compress", "tone"]}


def render_prompt(pool: list[Line], ask: str, tone: dict | None, budgets: dict) -> tuple[str, str]:
    """Return (static_prefix, per_turn_suffix). The prefix (instructions + pinned + where_we_are + recent) is stable
    within a call, so the server's prompt cache reuses it; only the suffix is new each turn."""
    def blk(src):
        return "\n".join(f"[{l.id}]{' (D)' if l.drayden else ''} {l.text}" for l in pool if l.source == src)
    static = (f"Budgets (tokens, enforced by code): {json.dumps(budgets)}\n"
              f"Lines marked (D) are Drayden's words: verbatim only, never compress.\n\n"
              f"== PINNED (Drayden's verbatim lines) ==\n{blk('pinned')}\n\n"
              f"== WHERE WE ARE ==\n{blk('where_we_are')}\n\n== RECENT (previous call) ==\n{blk('recent_turns')}\n")
    tone_txt = "blank (GUEST_HERE on or not available)" if not tone else json.dumps(tone)
    suffix = (f"\n== LIVE THREAD (epicenter) ==\n{blk('epicenter')}\n\n== TONE SIGNALS (numbers) ==\n{tone_txt}\n\n"
              f"== CURRENT ASK ==\n{ask}\n\nReturn the JSON now.")
    return static, suffix


def call_model(prompt_static: str, prompt_suffix: str, sch: dict, timeout: float) -> tuple[dict | None, dict]:
    body = {"messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": prompt_static + prompt_suffix}],
            "temperature": CFG["temperature"], "max_tokens": CFG["max_output_tokens"], "cache_prompt": True,
            "response_format": {"type": "json_schema", "json_schema": {"name": "pick", "schema": sch}}}
    req = urllib.request.Request(CFG["server"] + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    info = {"ok": False}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
        info.update(latency_s=round(time.time() - t0, 2), usage=d.get("usage"), timings=d.get("timings"))
        txt = d["choices"][0]["message"]["content"]
        info["raw"] = txt
        out = json.loads(txt)
        info["ok"] = True
        return out, info
    except Exception as e:  # timeout, server down, malformed JSON
        info.update(latency_s=round(time.time() - t0, 2), error=f"{type(e).__name__}: {e}"[:300])
        return None, info


# ---------------- compression check ----------------
def lexical_check(src: str, comp: str) -> list[str]:
    """Missing numbers, capitalised names, or negations from src that comp dropped."""
    miss = []
    cl = comp.lower()
    for n in set(re.findall(r"\d[\d:.,%]*", src)):
        if n.strip(".,") and n.strip(".,") not in comp:
            miss.append(f"number {n}")
    for w in set(re.findall(r"\b[A-Z][a-zA-Z0-9_]{2,}\b", src)):
        if w.lower() not in cl and w not in ("The", "This", "That", "And", "But", "For", "Next", "Section", "Last"):
            miss.append(f"name {w}")
    words = re.findall(r"[a-z']+", src.lower())
    for ng in ("no", "not", "never", "don't", "can't", "cannot", "won't", "without", "none", "nothing"):
        if ng in words and not re.search(r"\b" + re.escape(ng) + r"\b", cl):
            miss.append(f"negation {ng}")
    return sorted(set(miss))


# ---------------- assembly + verification ----------------
CODE_REASON = "required_recent"  # assigned only by code when inserting a required recent-turn line


def reasons_by_id(model_out: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for r in model_out.get("reasons") or []:
        if isinstance(r, dict) and r.get("id") and r.get("code"):
            out[str(r["id"])] = str(r["code"])
    return out


def newest_recent_id(pool: list[Line]) -> str | None:
    rec = [l.id for l in pool if l.source == "recent_turns"]
    return rec[-1] if rec else None


@dataclass
class Result:
    used: str                    # "cortex" or "fallback"
    reasons: list = field(default_factory=list)
    flags: list = field(default_factory=list)
    included_ids: list = field(default_factory=list)
    compressed: dict = field(default_factory=dict)
    tokens: int = 0
    text: str = ""
    checks: dict = field(default_factory=dict)
    model: dict = field(default_factory=dict)
    pick_reasons: list = field(default_factory=list)


def locked_block(lev: dict, sources: dict) -> tuple[list, dict]:
    pieces = LV.load_time_artifacts(lev, sources)          # same code path as the live packager
    idc = lev["identity_core_richness"]
    expect = {
        "identity_core": sha(LV.identity_text(sources["identity_core"], idc["mode"], idc.get("cap_tokens"))),
        "guardrails": sha((ROOT / "ai-memory/GUARDRAILS.md").read_text(encoding="utf-8"))
        if sources.get("_guardrails_from_disk", True) else sha(sources["guardrails"]),
    }
    return pieces, expect


def assemble(model_out: dict, pool: list[Line], ask: str, lev: dict, sources: dict, budgets: dict) -> Result:
    res = Result("cortex")
    byid = {l.id: l for l in pool}
    max_order = int(CFG.get("max_order", 12))
    allowed = set(CFG.get("reason_codes") or [])
    order = list(model_out.get("order") or [])
    rmap = reasons_by_id(model_out)
    unknown = [i for i in order if i not in byid]
    if unknown:
        res.reasons.append(f"unknown ids {unknown[:5]}")
    if len(order) > max_order:
        res.reasons.append(f"order has {len(order)} ids; max is {max_order}")
    if CFG.get("require_reason", True):
        missing = [i for i in order if i in byid and rmap.get(i) not in allowed]
        if missing:
            res.reasons.append(f"picks without a valid reason code: {missing[:5]}")
    inserted_recent = None
    recent_ids = [l.id for l in pool if l.source == "recent_turns"]
    if CFG.get("require_recent_when_present", True) and recent_ids and not any(i in recent_ids for i in order):
        inserted_recent = newest_recent_id(pool)
        if inserted_recent:
            kept = [i for i in order if i in byid][: max(0, max_order - 1)]
            order = kept + [inserted_recent]
            rmap[inserted_recent] = CODE_REASON
            res.flags.append(f"required recent turn {inserted_recent} inserted by code")
    res.pick_reasons = [{"id": i, "code": rmap.get(i),
                         "by": "code" if i == inserted_recent else "model"} for i in order if i in byid]
    comp_raw = {c.get("id"): c.get("text", "") for c in model_out.get("compress", []) if isinstance(c, dict)}
    for cid in list(comp_raw):
        if cid not in byid:
            res.reasons.append(f"compress unknown id {cid}"); comp_raw.pop(cid)
        elif byid[cid].drayden:
            res.flags.append(f"model tried to compress Drayden line {cid}; verbatim used")
            comp_raw.pop(cid)
    lt, expect = locked_block(lev, sources)
    cap = lev.get("total_cap_tokens") or 10 ** 9
    used = sum(p.tokens for p in lt) + est_tokens(ask)
    # never-drop: newest epicenter lines (code, verbatim), within the epicenter budget
    epi = [l for l in pool if l.source == "epicenter"]
    sec = {"epicenter": [], "pinned": [], "where_we_are": [], "recent_turns": []}
    spent = {k: 0 for k in sec}
    for l in reversed(epi):
        if spent["epicenter"] + l.tokens > budgets["epicenter"]:
            break
        sec["epicenter"].insert(0, l); spent["epicenter"] += l.tokens; used += l.tokens
    seen = {l.id for l in sec["epicenter"]}
    for i in order:
        if i in seen or i not in byid:
            continue
        l = byid[i]
        text = l.text
        if i in comp_raw:
            miss = lexical_check(l.text, comp_raw[i])
            if miss:
                res.flags.append(f"compression of {i} dropped {miss[:4]}; verbatim used")
            else:
                text = comp_raw[i]
                res.compressed[i] = text
        t = est_tokens(text + "\n")
        src = l.source
        if spent[src] + t > budgets.get(src, 0) or used + t > cap:
            continue
        sec[src].append((l, text) if src != "epicenter" else l)
        spent[src] += t; used += t; seen.add(i)
    # If a required recent turn was omitted or dropped by budget, force it in (evict leftover W/P if needed).
    if CFG.get("require_recent_when_present", True) and recent_ids:
        have = {l.id for l, _ in sec["recent_turns"]}
        if not have:
            rid = inserted_recent or newest_recent_id(pool)
            l = byid[rid]
            text = l.text
            tkn = est_tokens(text + "\n")
            for src in ("where_we_are", "pinned"):
                while sec[src] and (spent["recent_turns"] + tkn > budgets.get("recent_turns", 0) or used + tkn > cap):
                    drop, dtx = sec[src].pop()
                    dt = est_tokens(dtx + "\n")
                    spent[src] -= dt
                    used -= dt
                    seen.discard(drop.id)
            if spent["recent_turns"] + tkn <= budgets.get("recent_turns", 0) and used + tkn <= cap:
                sec["recent_turns"].append((l, text))
                spent["recent_turns"] += tkn
                used += tkn
                seen.add(l.id)
                if not any("required recent turn " + l.id in f for f in res.flags):
                    res.flags.append(f"required recent turn {l.id} inserted by code")
                if l.id not in rmap or rmap.get(l.id) != CODE_REASON:
                    rmap[l.id] = CODE_REASON
                if not any(pr.get("id") == l.id for pr in res.pick_reasons):
                    res.pick_reasons.append({"id": l.id, "code": CODE_REASON, "by": "code"})
            else:
                res.reasons.append("could not include a required recent-turn line under budget")
    # render: load-time first (code, from disk), then per-turn sections in a fixed order
    parts = ["[Iris context - curated by Iris (cortex shadow); use it, do not repeat it]",
             "=== LOAD-TIME (never dropped; guardrails never trimmed) ==="]
    parts += [f"--- {p.name} ---\n{p.text}" for p in lt]
    parts.append("=== PER-TURN ===")
    parts.append("--- epicenter (live thread, verbatim) ---\n" + "\n".join(l.text for l in sec["epicenter"]))
    for name in ("where_we_are", "pinned", "recent_turns"):
        if sec[name]:
            parts.append(f"--- {name} (selected) ---\n" + "\n".join(
                (tx + (f"  <compressed from {l.id}>" if l.id in res.compressed else "")) for l, tx in sec[name]))
    parts.append(f"--- message ---\n{ask}")
    res.text = "\n\n".join(parts)
    res.included_ids = [l.id for l in sec["epicenter"]] + [l.id for n in ("where_we_are", "pinned", "recent_turns")
                                                            for l, _ in sec[n]]
    res.tokens = est_tokens(res.text)
    res.checks = verify(res, lt, expect, sources, pool, cap, byid)
    if not all(v is True for v in res.checks.values()):
        res.reasons += [k for k, v in res.checks.items() if v is not True]
    if res.reasons:
        res.used = "fallback"
    return res


def verify(res: Result, lt, expect: dict, sources: dict, pool: list[Line], cap: int, byid: dict) -> dict:
    got = {p.name: sha(p.text) for p in lt}
    gl = next((ln for ln in sources["guardrails"].splitlines() if GUEST_MARK in ln), None)
    drayden_ok = True
    for i in res.included_ids:
        l = byid[i]
        if l.drayden and l.text not in res.text:
            drayden_ok = False
    allowed_codes = set(CFG.get("reason_codes") or [])
    rmap = {pr["id"]: pr for pr in (res.pick_reasons or [])}
    auto_epi = {l.id for l in pool if l.source == "epicenter"}
    reason_ok = True
    if CFG.get("require_reason", True):
        for i in res.included_ids:
            if i in auto_epi:
                continue
            pr = rmap.get(i)
            if not pr:
                reason_ok = False
                break
            if pr.get("by") == "code":
                if pr.get("code") != CODE_REASON:
                    reason_ok = False
                    break
            elif pr.get("code") not in allowed_codes:
                reason_ok = False
                break
        for pr in res.pick_reasons or []:
            if pr.get("by") == "model" and pr.get("code") not in allowed_codes:
                reason_ok = False
                break
    recent_ok = True
    if CFG.get("require_recent_when_present", True):
        recent_pool = [l.id for l in pool if l.source == "recent_turns"]
        if recent_pool:
            recent_ok = any(i in recent_pool for i in res.included_ids)
    return {
        "identity_sha256_match": got.get("identity_core") == expect["identity_core"],
        "guardrails_sha256_match": got.get("guardrails") == expect["guardrails"],
        "guardrails_bytes_in_packet": sources["guardrails"] in res.text,
        "guest_consent_line_verbatim": bool(gl) and gl in res.text,
        "drayden_lines_verbatim": drayden_ok,
        "under_cap": res.tokens <= cap + 50,   # +50: section headers and joiners, counted conservatively
        "picks_have_reasons": reason_ok,
        "recent_present_when_available": recent_ok,
    }


def prompt_has_no_locked(prompt: str, sources: dict) -> bool:
    """The model must never see locked material: no guardrails line and no identity-core line longer than 40 chars."""
    for src in ("guardrails", "identity_core"):
        for ln in sources.get(src, "").splitlines():
            if len(ln.strip()) > 40 and ln.strip() in prompt:
                return False
    return True


def guest_here() -> bool:
    try:
        c = json.loads((ROOT / "config/thinking_box.json").read_text())
        if c.get("guest_here"):
            return True
    except Exception:
        pass
    return (ROOT / "jobs/audio-enrich/GUEST_HERE").is_file()


def shadow_build(ask: str, sources: dict, lev: dict | None = None, tone: dict | None = None,
                 caller=call_model) -> tuple[Result, object, dict]:
    """Build the deterministic packet (the one that would go live) and the cortex packet beside it.
    Returns (cortex_result, deterministic_packet, extra). Never changes the deterministic packet."""
    lev = lev or LV.baseline()
    det = LV.build_packet(ask, lev, sources)
    budgets = dict(CFG["slice_budgets"])
    extra = {}
    if guest_here():
        return Result("fallback", reasons=["GUEST_HERE on: cortex skipped"]), det, extra
    pool = build_pool(sources)
    static, suffix = render_prompt(pool, ask, tone, budgets)
    extra["prompt_tokens_est"] = est_tokens(SYSTEM + static + suffix)
    extra["prompt_locked_free"] = prompt_has_no_locked(static + suffix, sources)
    extra["pool"] = pool
    if not extra["prompt_locked_free"]:
        return Result("fallback", reasons=["locked text found in model prompt; not sent"]), det, extra
    out, info = caller(static, suffix, schema(pool), CFG["timeout_s"])
    if out is None:
        r = Result("fallback", reasons=[f"model error: {info.get('error')}"]); r.model = info
        return r, det, extra
    res = assemble(out, pool, ask, lev, sources, budgets)
    res.model = {k: v for k, v in info.items()}
    res.model["tone"] = out.get("tone", "")
    res.model["pick_reasons"] = res.pick_reasons
    return res, det, extra
