#!/usr/bin/env python3
"""Context cortex BETWEEN-CALL ROLE: evaluate-and-adjust (Drayden, live call 77659293, request 2026-11-28 10:54 PM MST).

The loop:
  1. During a call the live assembler (shadow packager + fast lane + levers + importance tags + hot cache) builds a
     context package per voice turn (logs/shadow_pipeline/shadow_turns.jsonl + packets/). Nothing here touches it.
  2. After the call closes, the Qwen close-out waiter (context_cortex/qwen_closeout_shadow.py, role
     "evaluate_adjust") calls process_call(): code gathers the JUST-FINISHED call's packets, Drayden's turns
     (raw ASR from the hot path + relayed asks) and the assembler's actual rule values, and Qwen (local
     Qwen3-4B-Instruct, off the shelf) evaluates whether the packages served what Drayden asked and PROPOSES rule
     adjustments. Not line-picking. No verification scoring against labels.
  3. Gate (code, mechanical only): a proposal is auto-applied ONLY if JSON valid, the key is in
     active_rules.ALLOWLIST (not review-only), the value is inside declared bounds and within a 50% step of the
     current value, evidence cites real turns, no call is live and audio is not RED, the candidate rules file parses
     and reads back, the packet still builds under the 8,000 cap with guardrails intact, and the assembler unit
     suites still pass with the candidate in place. Backup first (adjustments/active_rules.json.backup-
     YYYYMMDD-HHMM-pre-qwen-adj-<id>), new version written to adjustments/versions/, recorded in applied.jsonl.
     Anything else -> needs_review.jsonl, NOT applied. At most MAX_APPLY_PER_CALL per close-out.
     Flag: cortex_config.json "evaladj_auto_apply" (true = gate applies; false = everything goes to review).
  4. The next call reads active_rules.json at open (readers: levers.active_levers, fast_lane, hot_cache budget,
     core/importance.py). Loop repeats at every close-out.

Logs (append-only): adjustments/proposals.jsonl, applied.jsonl, needs_review.jsonl, runs.jsonl.
CLI:
  evaladj.py rules                       print the rule text Qwen sees
  evaladj.py prompt CALL                 print the exact prompt for a closed call (no model)
  evaladj.py dry-run CALL [--mock] [--out DIR]   full pipeline into a temp dir (real model only if safe)
  evaladj.py rollback [--force]          restore the previous active-rules version (refused during a live call)
  evaladj.py status
"""
from __future__ import annotations

import argparse
import datetime as _dt
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
VO = HERE.parent
IRIS = Path("/workspace/iris")
sys.path.insert(0, str(VO))
sys.path.insert(0, str(HERE))
import active_rules as AR  # noqa: E402

SHADOW = VO / "logs" / "shadow_pipeline"
SHADOW_TURNS = SHADOW / "shadow_turns.jsonl"
TURNS_DIR = IRIS / "jobs" / "rolling-follower" / "state"
SUMMARIES = IRIS / "ai-memory" / "transcripts" / "summaries" / "SUMMARIES.md"
STATUS = IRIS / "alerts" / "status.json"
CORTEX_CFG = VO / "context_cortex" / "cortex_config.json"
HEADING_RE = re.compile(r"^## relay-([0-9a-f]{8})\s*\|\s*(.+?)\s+to\s+(.+?)\s*$", re.I)
MAX_TURNS = 12
MAX_ASKS = 10
MAX_PROPOSALS = 4
MAX_APPLY_PER_CALL = 3
MIN_CONFIDENCE = 0.5
TEXT_CHARS = 200

SUITES = [  # (cwd, module) assembler unit suites rerun with the candidate rules in place
    (VO, "tests.test_levers"), (VO, "tests.test_shadow_pipeline"), (VO, "tests.test_voice_ownership"),
    (VO, "tests.test_guardrails_loadtime"), (IRIS, "tests.test_hot_cache"), (IRIS, "tests.test_epicenter"),
]

SYSTEM = (
    "You are the learning half of Iris's context cortex. You review ONE call that has just finished. During that "
    "call, fast code with no model (the live assembler) built a context package for every turn Drayden spoke. "
    "Your job: judge whether those packages carried what Drayden actually asked about, and propose adjustments to "
    "the assembler's RULES so the next call's packages are more useful. You do not pick lines and you do not "
    "answer Drayden. Use only the rule keys listed in RULES. Each proposal names one rule_key and one "
    "proposed_value: an integer for int rules (inside its bounds, at most a 50% change from current), or ONE short "
    "lowercase phrase Drayden really says for phrase_add rules. Cite evidence by turn IDs (T#) or ask IDs (A#) "
    "shown below. Propose nothing if the packages already served the asks; zero proposals is a valid answer. Rules "
    "marked review-only may be proposed but a person decides them. Return JSON only: 'assessment' is two or three "
    "plain sentences on how useful the packages were for what Drayden asked; 'proposals' holds at most 4 items, "
    "each {rule_key, proposed_value, reason, evidence, expected_effect, confidence 0-1}.")


# ---------------------------------------------------------------------------- small IO
def now_mst() -> str:
    return time.strftime("%Y-%m-%d %I:%M:%S %p MST").replace(" 0", " ", 1)


def stamp() -> str:
    return time.strftime("%Y%m%d-%H%M")


def adj_dir() -> Path:
    d = Path(os.environ.get("EVALADJ_DIR") or (HERE / "adjustments"))
    (d / "versions").mkdir(parents=True, exist_ok=True)
    return d


def append(name: str, rec: dict) -> None:
    with (adj_dir() / name).open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json_atomic(p: Path, obj) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(p)


def cfg() -> dict:
    return read_json(CORTEX_CFG, {})


def auto_apply_on() -> bool:
    return bool(cfg().get("evaladj_auto_apply", False))


def unsafe_reason() -> str | None:
    try:
        s = json.loads(STATUS.read_text(encoding="utf-8"))
        if time.time() - float(s.get("updated_unix") or 0) > 180:
            return "stale status"
        if s.get("call_live"):
            return f"call_live {s.get('call_evidence')}"
        if s.get("active_red") or s.get("supervisor_red"):
            return "audio_red"
        return None
    except Exception as e:
        return f"status unreadable {e}"


def _load(name: str, path: Path):
    sp = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(sp)
    sys.modules[name] = m   # dataclasses need the module registered
    sp.loader.exec_module(m)
    return m


# ---------------------------------------------------------------------------- rule text (actual code values)
def _const(path: Path, name: str):
    m = re.search(rf"^{name}\s*=\s*([0-9_]+)", path.read_text(encoding="utf-8"), re.M)
    return int(m.group(1).replace("_", "")) if m else None


def current_values() -> dict:
    """Effective value of every ALLOWLIST key right now (code default with the active overlay applied)."""
    out: dict = {}
    from context_packager import levers as LV
    lev = LV.active_levers()
    fl = _load("evaladj_fl", VO / "shadow_pipeline" / "fast_lane.py")
    imp = _load("evaladj_imp", IRIS / "core" / "importance.py")
    hc_path = IRIS / "hot_cache" / "hot_cache.py"
    w = imp.weights()
    for key, spec in AR.ALLOWLIST.items():
        try:
            if key.startswith("levers_v2.") and key != "levers_v2.section_order":
                d = lev
                for k in key[len("levers_v2."):].split("."):
                    d = d[k]
                out[key] = d
            elif key.startswith("fast_lane."):
                n = key.split(".", 1)[1]
                out[key] = fl._knob(n, getattr(fl, n))
            elif key == "hot_cache.RETURN_BUDGET_BYTES":
                out[key] = AR.get(key, _const(hc_path, "RETURN_BUDGET_BYTES"))
            elif key == "hot_cache.RECENT_DAYS":
                tp = read_json(IRIS / "hot_cache" / "two_pass.json", {})
                out[key] = int(tp.get("recent_days", _const(hc_path, "RECENT_DAYS_DEFAULT") or 7))
            elif key.startswith("importance.WEIGHT."):
                out[key] = w[key.rsplit(".", 1)[1]]
            elif key.startswith("importance.extra_phrases."):
                out[key] = list(AR.get(key, []) or [])
            elif key == "session_timeline.TOTAL_BYTES":
                out[key] = _const(IRIS / "core" / "session_timeline.py", "TOTAL_BYTES")
            elif key == "epicenter.MAX_ENTRIES":
                out[key] = _const(IRIS / "core" / "epicenter.py", "MAX_ENTRIES")
            elif key == "levers_v2.section_order":
                out[key] = list(getattr(LV, "PER_TURN_V2", []))
        except Exception as e:
            out[key] = f"unreadable: {type(e).__name__}"
    return out


RULE_NOTES = (
    "How the assembler works (fast code, no model):\n"
    "- Packet per turn = locked identity + guardrails (never adjustable, not shown) + fast_lane + main_thread + "
    "pinned + epicenter + recent_raw + main_thread_end, total held to 8,000 tokens; when over, recent_raw is "
    "trimmed first, then pinned.\n"
    "- fast_lane: key words from Drayden's turn (4+ letters, stop words removed, longest first, at most "
    "MAX_KEYWORDS); a single key word shorter than SINGLE_KEYWORD_MIN_LEN is a miss; exact search of the hot "
    "cache, last 7 days first then everything; at most MAX_HITS lines of HIT_CHARS characters inside "
    "SECTION_CAP_TOKENS.\n"
    "- importance tags (fixed word rules on Drayden's lines): decision, correction, personal, open_ask, repeat; "
    "level high if weight >= 3, medium if 2. Tagged lines rank above age in the fast lane and hot cache. "
    "phrase_add rules add one literal phrase to a kind's word list.\n"
    "- hot cache per-pull budget RETURN_BUDGET_BYTES (about 4 bytes per token).\n")


def rule_text(cur: dict | None = None) -> str:
    cur = cur if cur is not None else current_values()
    lines = ["== RULES (rule_key | kind | current | bounds | home) =="]
    for key, spec in AR.ALLOWLIST.items():
        if spec["kind"] == "int":
            b = f"{spec['min']}..{spec['max']}"
        elif spec["kind"] == "phrase_add":
            b = f"add 1 phrase, max {spec['max_items']}"
        else:
            b = f"review-only ({spec.get('why', '')})"
        lines.append(f"{key} | {spec['kind']} | {json.dumps(cur.get(key))} | {b} | {spec['file']}:{spec['location']}")
    return RULE_NOTES + "\n" + "\n".join(lines)


# ---------------------------------------------------------------------------- the just-finished call
def _mst_to_unix(s: str) -> float | None:
    s = (s or "").replace(" MST", "").strip()
    for fmt in ("%Y-%m-%d %I:%M:%S %p", "%Y-%m-%d %H:%M:%S"):
        try:
            return _dt.datetime.strptime(s, fmt).timestamp()
        except ValueError:
            continue
    return None


def call_window(call_id: str) -> tuple[float, float, str] | None:
    try:
        for line in SUMMARIES.read_text(encoding="utf-8", errors="replace").splitlines():
            m = HEADING_RE.match(line.strip())
            if m and m.group(1).lower() == call_id:
                a, b = _mst_to_unix(m.group(2)), _mst_to_unix(m.group(3))
                if a and b:
                    return a - 60, b + 60, "summaries"
    except OSError:
        pass
    tp = TURNS_DIR / f"{call_id}.turns.jsonl"
    if tp.exists():
        rows = [json.loads(l) for l in tp.read_text(encoding="utf-8").splitlines() if l.strip()]
        day = time.strftime("%Y-%m-%d", time.localtime(tp.stat().st_mtime))
        ts = [_mst_to_unix(f"{day} {r.get('stamp', '')}") for r in rows]
        ts = [t for t in ts if t]
        if ts:
            return min(ts) - 120, max(ts) + 120, "turns_file"
    return None


def _clip(s: str, n: int = TEXT_CHARS) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 3] + "..."


def _per_turn_text(packet_file: str) -> str:
    try:
        t = Path(packet_file).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    i = t.find("=== PER-TURN ===")
    return t[i:] if i >= 0 else ""


def collect(call_id: str, shadow_turns: Path = SHADOW_TURNS) -> dict:
    """Code-only gathering + mechanical signals for one closed call. Never sends identity/guardrail text anywhere:
    packet bodies are only searched for the turn's own key words; only counts leave this function."""
    win = call_window(call_id)
    out = {"call": call_id, "window": None, "turns": [], "asks": [], "agg": {}}
    if not win:
        return out
    a, b, wsrc = win
    out["window"] = {"from": time.strftime("%Y-%m-%d %I:%M:%S %p MST", time.localtime(a)),
                     "to": time.strftime("%Y-%m-%d %I:%M:%S %p MST", time.localtime(b)), "src": wsrc}
    recs = []
    if shadow_turns.exists():
        off = 0
        with shadow_turns.open("rb") as f:
            for raw in f:
                ln = len(raw)
                try:
                    r = json.loads(raw)
                    if a <= float(r.get("unix") or 0) <= b:
                        r["_off"], r["_len"] = off, ln
                        recs.append(r)
                except Exception:
                    pass
                off += ln
    # agg over all turns of the call
    n = len(recs)
    miss = {}
    trimmed = {}
    for r in recs:
        fl = r.get("fast_lane") or {}
        mr = fl.get("miss_reason")
        if mr:
            miss[mr] = miss.get(mr, 0) + 1
        for t in ((r.get("monitor") or {}).get("cap_report") or {}).get("trimmed_to_fit") or []:
            trimmed[t.get("name")] = trimmed.get(t.get("name"), 0) + 1
    out["agg"] = {
        "n_packets": n,
        "mean_packet_tokens": round(sum(r.get("packet_tokens") or 0 for r in recs) / n) if n else None,
        "fast_lane_miss": miss,
        "sections_trimmed_turns": trimmed,
        "profiles_seen": sorted({"v2" if "main_thread" in (r.get("sections") or {}) else "legacy" for r in recs}),
    }
    # sample turns: Drayden turns with >= 5 words, evenly spread
    cand = [r for r in recs if int(r.get("n_words") or 0) >= 5] or recs
    if len(cand) > MAX_TURNS:
        idx = sorted({round(k * (len(cand) - 1) / (MAX_TURNS - 1)) for k in range(MAX_TURNS)})
        cand = [cand[i] for i in idx]
    for k, r in enumerate(cand, 1):
        fl = r.get("fast_lane") or {}
        kws = list(fl.get("keywords") or [])
        body = _per_turn_text(r.get("packet_file") or "").lower()
        # strip the turn's own message so a key word does not count itself
        mi = body.find("--- message ---")
        body = body[:mi] if mi >= 0 else body
        # and drop the fast_lane section (its hits contain the key words by construction)
        body = re.sub(r"--- fast_lane ---.*?(?=\n--- |\Z)", "", body, flags=re.S)
        found = [w for w in kws if w in body]
        cr = (r.get("monitor") or {}).get("cap_report") or {}
        out["turns"].append({
            "id": f"T{k}", "time_mst": r.get("time_mst"), "drayden": _clip(r.get("turn_text")),
            "packet_tokens": r.get("packet_tokens"), "headroom": r.get("headroom_tokens"),
            "trimmed": [f"{t.get('name')} {t.get('tokens_before')}->{t.get('tokens_after')}"
                        for t in cr.get("trimmed_to_fit") or []],
            "fast_lane": {"keywords": kws, "hits": len(fl.get("hits") or []), "miss": fl.get("miss_reason"),
                          "tokens": fl.get("section_tokens")},
            "keywords_in_other_sections": f"{len(found)}/{len(kws)}",
            "_evidence": {"call": call_id, "time_mst": r.get("time_mst"), "src": str(shadow_turns),
                          "off": r["_off"], "len": r["_len"], "packet": r.get("packet_file"),
                          "turn_id": r.get("turn_id")},
        })
    # relayed asks (what Drayden asked, as relayed) from the rolling follower's turns file
    tp = TURNS_DIR / f"{call_id}.turns.jsonl"
    if tp.exists():
        rows, off = [], 0
        with tp.open("rb") as f:
            for raw in f:
                try:
                    x = json.loads(raw)
                    if x.get("speaker") == "Drayden" and str(x.get("text") or "").strip():
                        rows.append((x, off, len(raw)))
                except Exception:
                    pass
                off += len(raw)
        if len(rows) > MAX_ASKS:
            idx = sorted({round(k * (len(rows) - 1) / (MAX_ASKS - 1)) for k in range(MAX_ASKS)})
            rows = [rows[i] for i in idx]
        for k, (x, o, ln) in enumerate(rows, 1):
            out["asks"].append({"id": f"A{k}", "stamp": x.get("stamp"), "text": _clip(x.get("text"), 240),
                                "_evidence": {"call": call_id, "time_mst": x.get("stamp"), "src": str(tp),
                                              "off": o, "len": ln}})
    return out


def render_prompt(data: dict, cur: dict | None = None) -> str:
    parts = [rule_text(cur), "", f"== CALL {data['call']} (window {json.dumps(data.get('window'))}) ==",
             f"Totals: {json.dumps(data.get('agg'))}", "", "== WHAT DRAYDEN ASKED (relayed asks) =="]
    parts += [f"[{x['id']}] {x['stamp']} {x['text']}" for x in data["asks"]] or ["(none on disk)"]
    parts += ["", "== PACKAGES BUILT DURING THE CALL (sampled turns; Drayden's raw words, then what the "
              "package held) =="]
    for t in data["turns"]:
        parts.append(f"[{t['id']}] {t['time_mst']} Drayden: \"{t['drayden']}\" | packet {t['packet_tokens']} tok, "
                     f"headroom {t['headroom']} | trimmed {t['trimmed'] or 'none'} | fast_lane kw "
                     f"{t['fast_lane']['keywords']} hits {t['fast_lane']['hits']} miss {t['fast_lane']['miss']} | "
                     f"turn key words found outside the fast lane {t['keywords_in_other_sections']}")
    if not data["turns"]:
        parts.append("(no packages logged for this call)")
    parts += ["", "Evaluate, then return the JSON now."]
    return "\n".join(parts)


def schema(data: dict) -> dict:
    ev = [t["id"] for t in data["turns"]] + [x["id"] for x in data["asks"]] or ["NONE"]
    return {"type": "object", "properties": {
        "assessment": {"type": "string", "maxLength": 600},
        "proposals": {"type": "array", "maxItems": MAX_PROPOSALS, "items": {"type": "object", "properties": {
            "rule_key": {"type": "string", "enum": list(AR.ALLOWLIST)},
            "proposed_value": {"type": "string", "maxLength": 60},
            "reason": {"type": "string", "maxLength": 300},
            "evidence": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string", "enum": ev}},
            "expected_effect": {"type": "string", "maxLength": 200},
            "confidence": {"type": "number"}},
            "required": ["rule_key", "proposed_value", "reason", "evidence", "expected_effect", "confidence"]}}},
        "required": ["assessment", "proposals"]}


# ---------------------------------------------------------------------------- model
def call_model(prompt: str, sch: dict, timeout: float = 900) -> tuple[dict | None, dict]:
    c = cfg()
    body = {"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
            "temperature": 0, "max_tokens": int(c.get("evaladj_max_output_tokens", 900)), "cache_prompt": False,
            "response_format": {"type": "json_schema", "json_schema": {"name": "evaladj", "schema": sch}}}
    req = urllib.request.Request(c.get("server", "http://127.0.0.1:18931") + "/v1/chat/completions",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    t0 = time.time()
    info: dict = {"ok": False}
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
        txt = d["choices"][0]["message"]["content"]
        info.update(latency_s=round(time.time() - t0, 1), usage=d.get("usage"), raw=txt)
        out = json.loads(txt)
        info["ok"] = True
        return out, info
    except Exception as e:
        info.update(latency_s=round(time.time() - t0, 1), error=f"{type(e).__name__}: {e}"[:300])
        return None, info


def mock_model(prompt: str, sch: dict, timeout: float = 0) -> tuple[dict | None, dict]:
    """Deterministic stand-in for tests and --mock dry runs. No llama, no network."""
    ev = sch["properties"]["proposals"]["items"]["properties"]["evidence"]["items"]["enum"]
    out = {"assessment": "mock: no model run",
           "proposals": [
               {"rule_key": "fast_lane.MAX_HITS", "proposed_value": "6", "reason": "mock", "evidence": ev[:1],
                "expected_effect": "one more fast-lane line", "confidence": 0.7},
               {"rule_key": "importance.extra_phrases.open_ask", "proposed_value": "walk me through",
                "reason": "mock", "evidence": ev[:1], "expected_effect": "tag walk-through asks",
                "confidence": 0.6},
               {"rule_key": "levers_v2.total_cap_tokens", "proposed_value": "9000", "reason": "mock",
                "evidence": ev[:1], "expected_effect": "review-only path", "confidence": 0.9},
               {"rule_key": "fast_lane.MAX_KEYWORDS", "proposed_value": "50", "reason": "mock",
                "evidence": ev[:1], "expected_effect": "out of bounds path", "confidence": 0.9}]}
    return out, {"ok": True, "latency_s": 0.0, "raw": json.dumps(out), "mock": True}


# ---------------------------------------------------------------------------- gate
def static_check(p: dict, cur: dict, ev_ids: set) -> tuple[str, list[str], object]:
    """-> (route 'apply'|'review', reasons, parsed_value). Pure; no file writes."""
    why: list[str] = []
    key = p.get("rule_key")
    spec = AR.ALLOWLIST.get(key)
    if not spec:
        return "review", ["rule_key not in allowlist"], None
    if spec["kind"] == "review":
        return "review", [f"review-only knob ({spec.get('why', '')})"], p.get("proposed_value")
    ev = [e for e in (p.get("evidence") or []) if e in ev_ids]
    if not ev:
        why.append("no valid evidence ids")
    try:
        conf = float(p.get("confidence"))
    except (TypeError, ValueError):
        conf = 0.0
    if conf < MIN_CONFIDENCE:
        why.append(f"confidence {conf} < {MIN_CONFIDENCE}")
    raw = str(p.get("proposed_value") or "").strip()
    c = cur.get(key)
    if spec["kind"] == "int":
        m = re.fullmatch(r"-?\d+", raw.replace(",", ""))
        if not m:
            return "review", why + [f"not an integer: {raw!r}"], raw
        v = int(m.group(0))
        if not (spec["min"] <= v <= spec["max"]):
            why.append(f"out of bounds {spec['min']}..{spec['max']}")
        if isinstance(c, int):
            if v == c:
                why.append("same as current")
            elif abs(v - c) > max(1, int(round(abs(c) * AR.MAX_REL_STEP))):
                why.append(f"step larger than {int(AR.MAX_REL_STEP * 100)}% of current {c}")
        return ("review" if why else "apply"), why, v
    if spec["kind"] == "phrase_add":
        ph = raw.lower().strip()
        if not AR.phrase_ok(ph):
            why.append("phrase not plain lowercase words (3-40 chars) or touches a locked word")
        cl = list(c or [])
        if ph in cl:
            why.append("phrase already present")
        if len(cl) + 1 > spec["max_items"]:
            why.append("phrase list full")
        return ("review" if why else "apply"), why, cl + [ph]
    return "review", ["unknown kind"], raw


def _check_env(cand: Path) -> dict:
    env = os.environ.copy()
    env["ACTIVE_RULES_PATH"] = str(cand)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


SMOKE = r'''
import json, sys, os
sys.path.insert(0, %(vo)r); sys.path.insert(0, %(lc)r)
import active_rules as AR
key, val = %(key)r, json.loads(%(val)r)
assert AR.get(key, None) == val, ("readback", AR.get(key, None), val)
from context_packager import levers as LV
lev = LV.active_levers(); LV.validate(lev)
pkt = LV.build_packet("mechanical check: what did we decide about the cortex loop?", levers=lev, monitor=False)
cap = lev.get("total_cap_tokens") or 8000
assert pkt.est_tokens <= cap, ("over cap", pkt.est_tokens, cap)
assert "guardrails" in [p.name for p in pkt.pieces], "guardrails missing"
import importlib.util as u
s = u.spec_from_file_location("i", %(imp)r); m = u.module_from_spec(s); s.loader.exec_module(m)
for t in ("go ahead and build it", "no, that's wrong", "can you walk me through it?", "I feel good", "ok"):
    r = m.score(t); assert r["level"] in (None, "medium", "high"), r
from shadow_pipeline import fast_lane as f
kw = f.keywords("please check the context cortex evaluate adjust loop tonight")
res = f.FastLaneResult(keywords=kw); res.hits = [{"call": "x", "kind": "relay", "time_mst": "t", "text": "a" * 900}]
assert len(f.render(res)) > 0
print(json.dumps({"ok": True, "packet_tokens": pkt.est_tokens, "cap": cap}))
'''


def mechanical_checks(cand: Path, key: str, val, run_suites: bool = True) -> tuple[bool, list[str]]:
    notes = []
    try:
        json.loads(cand.read_text(encoding="utf-8"))
    except Exception as e:
        return False, [f"candidate does not parse: {e}"]
    code = SMOKE % {"vo": str(VO), "lc": str(HERE), "key": key, "val": json.dumps(val),
                    "imp": str(IRIS / "core" / "importance.py")}
    r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=120,
                       cwd=str(VO), env=_check_env(cand))
    if r.returncode != 0:
        return False, [f"smoke failed: {(r.stderr or r.stdout)[-400:]}"]
    notes.append("smoke " + r.stdout.strip()[-120:])
    if run_suites:
        for cwd, mod in SUITES:
            r = subprocess.run([sys.executable, "-B", "-m", "unittest", mod], capture_output=True, text=True,
                               timeout=600, cwd=str(cwd), env=_check_env(cand))
            tail = [l for l in (r.stderr or "").splitlines() if l.startswith(("Ran", "OK", "FAILED"))]
            notes.append(f"{mod} rc={r.returncode} {' '.join(tail)}")
            if r.returncode != 0:
                return False, notes
    return True, notes


def active_doc() -> dict:
    d = read_json(AR.path(), None)
    if not isinstance(d, dict) or not isinstance(d.get("rules"), dict):
        d = {"v": 1, "version": 0, "updated": None, "applied_ids": [], "rules": {}}
    return d


def commit(doc: dict, pid: str, note: str) -> tuple[int, str | None]:
    """Backup current active file, write new version + active file atomically. Returns (version, backup)."""
    ap = AR.path()
    ap.parent.mkdir(parents=True, exist_ok=True)
    (ap.parent / "versions").mkdir(exist_ok=True)
    bak = None
    if ap.exists():
        bak = ap.parent / f"{ap.name}.backup-{stamp()}-pre-qwen-adj-{pid}"
        shutil.copy2(ap, bak)
    doc = dict(doc)
    doc["version"] = int(doc.get("version") or 0) + 1
    doc["updated"] = now_mst()
    doc["note"] = note
    write_json_atomic(ap.parent / "versions" / f"active_rules.v{doc['version']:04d}.json", doc)
    write_json_atomic(ap, doc)
    return doc["version"], str(bak) if bak else None


def ensure_active_file() -> None:
    if not AR.path().exists():
        commit({"v": 1, "version": -1, "applied_ids": [], "rules": {}}, "init", "initial empty rule set (code defaults)")


# ---------------------------------------------------------------------------- one close-out
def process_call(call_id: str, model=None, *, run_suites: bool = True, log=print) -> dict:
    """Evaluate one closed call and run the gate. Returns a run record (also appended to runs.jsonl).
    {'interrupted': True} if it became unsafe before the model call (call stays queued)."""
    model = model or call_model
    if model is not call_model and (AR.path().resolve() == AR.DEFAULT_PATH.resolve()
                                    or adj_dir().resolve() == (HERE / "adjustments").resolve()):
        raise RuntimeError("a mock/test model may not write the live adjustments dir or active-rules file; "
                           "set EVALADJ_DIR and ACTIVE_RULES_PATH to a temp location")
    t0 = time.time()
    ensure_active_file()
    data = collect(call_id)
    run = {"call": call_id, "at": now_mst(), "role": "evaluate_adjust", "auto_apply": auto_apply_on(),
           "n_turns": len(data["turns"]), "n_asks": len(data["asks"]), "window": data.get("window"),
           "agg": data.get("agg")}
    if not data["turns"] and not data["asks"]:
        run.update(status="no_data")
        append("runs.jsonl", run)
        log(f"evaladj {call_id}: no packets or asks on disk; nothing to evaluate")
        return run
    cur = current_values()
    prompt = render_prompt(data, cur)
    sch = schema(data)
    if model is call_model:
        why = unsafe_reason()
        if why:
            return {"interrupted": True, "reason": why, "call": call_id}
    out, info = model(prompt, sch)
    run.update(model={k: v for k, v in info.items() if k != "raw"}, prompt_chars=len(prompt))
    if out is None:
        run.update(status="model_error")
        append("runs.jsonl", run)
        log(f"evaladj {call_id}: model error {info.get('error')}")
        return run
    run["assessment"] = str(out.get("assessment") or "")[:600]
    ev_map = {t["id"]: t["_evidence"] for t in data["turns"]}
    ev_map.update({x["id"]: x["_evidence"] for x in data["asks"]})
    applied, review = 0, 0
    props = list(out.get("proposals") or [])[:MAX_PROPOSALS]
    for n, p in enumerate(props, 1):
        pid = f"qa-{call_id}-{stamp()}-{n}"
        key = p.get("rule_key")
        spec = AR.ALLOWLIST.get(key, {})
        rec = {"id": pid, "call": call_id, "time_mst": now_mst(), "rule_file": spec.get("file"),
               "rule_key": key, "location": spec.get("location"), "current_value": cur.get(key),
               "proposed_value": p.get("proposed_value"), "reason": p.get("reason"),
               "evidence": [ev_map[e] for e in (p.get("evidence") or []) if e in ev_map],
               "evidence_ids": p.get("evidence"), "expected_effect": p.get("expected_effect"),
               "confidence": p.get("confidence"), "assessment": run["assessment"]}
        append("proposals.jsonl", rec)
        route, why, val = static_check(p, cur, set(ev_map))
        if route == "apply" and not auto_apply_on():
            route, why = "review", ["auto-apply flag is off"]
        if route == "apply" and applied >= MAX_APPLY_PER_CALL:
            route, why = "review", [f"per-close-out cap {MAX_APPLY_PER_CALL} reached"]
        if route == "apply" and model is call_model and unsafe_reason():
            route, why = "review", [f"became unsafe: {unsafe_reason()}"]
        notes: list[str] = []
        if route == "apply":
            doc = active_doc()
            cand_doc = json.loads(json.dumps(doc))
            cand_doc["rules"][key] = val
            cand_doc.setdefault("applied_ids", []).append(pid)
            cand = adj_dir() / f".candidate-{pid}.json"
            write_json_atomic(cand, cand_doc)
            ok, notes = mechanical_checks(cand, key, val, run_suites=run_suites)
            try:
                cand.unlink()
            except OSError:
                pass
            if ok:
                ver, bak = commit(cand_doc, pid, f"applied {pid}: {key} {cur.get(key)!r} -> {val!r}")
                append("applied.jsonl", {"id": pid, "call": call_id, "time_mst": now_mst(), "rule_key": key,
                                         "from": cur.get(key), "to": val, "version": ver, "backup": bak,
                                         "active_rules": str(AR.path()), "checks": notes})
                cur[key] = val
                applied += 1
                log(f"evaladj {pid}: APPLIED {key} {rec['current_value']!r} -> {val!r} (v{ver})")
                continue
            route, why = "review", ["mechanical checks failed"]
        append("needs_review.jsonl", {**rec, "parsed_value": val, "why": why, "checks": notes})
        review += 1
        log(f"evaladj {pid}: needs_review {key} -> {p.get('proposed_value')!r}: {why}")
    run.update(status="done", n_proposals=len(props), n_applied=applied, n_review=review,
               active_version=active_doc().get("version"), elapsed_s=round(time.time() - t0, 1))
    append("runs.jsonl", run)
    return run


# ---------------------------------------------------------------------------- rollback / status
def rollback(force: bool = False) -> dict:
    if not force and unsafe_reason():
        return {"ok": False, "reason": f"refused: {unsafe_reason()} (use --force only between calls)"}
    doc = active_doc()
    v = int(doc.get("version") or 0)
    prev = adj_dir() / "versions" / f"active_rules.v{v - 1:04d}.json"
    src = AR.path().parent / "versions" / f"active_rules.v{v - 1:04d}.json"
    prev = src if src.exists() else prev
    if v <= 0 or not prev.exists():
        return {"ok": False, "reason": f"no previous version before v{v}"}
    old = read_json(prev, None)
    if not isinstance(old, dict):
        return {"ok": False, "reason": "previous version unreadable"}
    ver, bak = commit({**old, "version": v}, f"rollback-v{v}", f"rollback: restored rules of v{v - 1}")
    rec = {"action": "rollback", "time_mst": now_mst(), "from_version": v, "restored": v - 1,
           "new_version": ver, "backup": bak}
    append("applied.jsonl", rec)
    return {"ok": True, **rec}


def status() -> dict:
    d = adj_dir()
    def count(n):
        p = d / n
        return sum(1 for l in p.read_text().splitlines() if l.strip()) if p.exists() else 0
    return {"active_rules": str(AR.path()), "version": active_doc().get("version"),
            "rules": active_doc().get("rules"), "auto_apply": auto_apply_on(),
            "role": cfg().get("between_call_role"), "proposals": count("proposals.jsonl"),
            "applied": count("applied.jsonl"), "needs_review": count("needs_review.jsonl"),
            "runs": count("runs.jsonl"), "unsafe_now": unsafe_reason()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["rules", "prompt", "dry-run", "rollback", "status"])
    ap.add_argument("call", nargs="?")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-suites", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "rules":
        print(rule_text())
        return 0
    if a.cmd == "status":
        print(json.dumps(status(), indent=2))
        return 0
    if a.cmd == "rollback":
        r = rollback(a.force)
        print(json.dumps(r, indent=2))
        return 0 if r.get("ok") else 1
    if not a.call:
        print("CALL required")
        return 2
    if a.cmd == "prompt":
        data = collect(a.call)
        print("SYSTEM:\n" + SYSTEM + "\n\nUSER:\n" + render_prompt(data))
        return 0
    # dry-run: everything into a temp dir with a COPY of the active rules (live file untouched)
    out = Path(a.out or f"/tmp/evaladj-dry-{time.strftime('%Y%m%d-%H%M%S')}")
    out.mkdir(parents=True, exist_ok=True)
    os.environ["EVALADJ_DIR"] = str(out)
    cand_active = out / "active_rules.json"
    if AR.path().exists() and not cand_active.exists():
        shutil.copy2(AR.path(), cand_active)
    os.environ["ACTIVE_RULES_PATH"] = str(cand_active)
    if not a.mock and unsafe_reason():
        print(f"refusing real model dry-run: {unsafe_reason()}; use --mock")
        return 1
    r = process_call(a.call, mock_model if a.mock else call_model, run_suites=not a.no_suites)
    print(json.dumps(r, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
