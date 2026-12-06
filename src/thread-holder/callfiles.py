"""Call-files supersede (Dec 5, 2026 ~6:40 PM MST; Drayden's go on call 88d947f4, ~6:28 PM MST, as relayed).

When a call's official record is readable (the app's voice service writes voice-calls/call-<uuid>.json at hang-up;
Iris may also copy an official-format record into callfiles-inbox/ herself), the demon:
  1. lands every turn verbatim as its own row: key callfile:<callId>:<turnId>, kind "turn", fidelity "literal",
     role drayden (speaker user) or iris (speaker assistant, the words the voice actually spoke, variant "spoken");
     weighted at landing like any line (Drayden turns scored with a call-local history so capture-row scoring is
     unchanged); time = the turn's atMs. Rows land through the WAL ('callfile_intake'), append-only, tagged late.
  2. supersedes the call agent's paraphrase rows: each 'to-main' nudge in the record is the exact text of one relay
     row (verified 55/55 on call 8fa7c205); the Drayden turns since the previous nudge are the words it paraphrased.
     Turns after the last nudge go to the call's wrap-up row ("What the user said on the call: ...") if one landed.
     Recorded as alias records (warm/aliases.json: literal key -> relay key) plus warm/supersedes.json (relay key ->
     literal keys). The relay rows themselves are never rewritten or deleted.
  3. map bumps stay idempotent: weighted_bridge treats a relay row and its literal turns as ONE group per entry;
     first counted wins, so a moment is never bumped twice.
No end row is ever landed from a call file (the capture's end notice already counts the call once).
Timing: processed on the first scan after the file is readable and SETTLE_S past endedAtMs; a call is re-scanned
(idempotent) until every to-main nudge found its relay row or RETRY_S has passed, so a relay row that lands late is
still superseded. Calls that ended before SUPERSEDE_FROM are not backfilled (older days need Drayden's word).
Read-only on voice-calls/ and callfiles-inbox/. Never writes the chain, packet, epicenter or chat archive.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import common as C
import warm_thread as WT
import intake as IN

MST = timezone(timedelta(hours=-7))
SCAN_EVERY_S = 5.0
SETTLE_S = 10.0           # after endedAtMs, so the call's last relay / wrap-up / end rows have landed (capture ~3 s + 1.5 s)
RETRY_S = 1800.0          # keep re-matching unmatched nudges for 30 min after the call ended
MATCH_PAD_S = 120.0       # relay rows may land up to 2 min after the nudge time (capture lag, holdback, slow index)
SUPERSEDE_FROM = os.environ.get("TH_SUPERSEDE_FROM") or "2026-12-05T00:00:00-07:00"   # backfill floor: today only
_LAST = {"scan": 0.0, "waiting": False}


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", t or "").strip()


def _iso(ms) -> str:
    return datetime.fromtimestamp(ms / 1000, MST).isoformat(timespec="milliseconds")


def _ep(iso: str) -> float:
    try:
        return datetime.fromisoformat(iso).timestamp()
    except Exception:
        return 0.0


def _sources() -> list[tuple[Path, str]]:
    out = []
    for d, origin in ((C.VOICE_CALLS, "voice-calls (official, written by the app at hang-up)"),
                      (C.CALLFILE_INBOX, "callfiles-inbox (official-format record copied in by Iris)")):
        try:
            for p in sorted(d.glob("call-*.json")):
                out.append((p, origin))
        except OSError:
            continue
    return out


def load_record(p: Path) -> tuple[dict | None, str | None, str]:
    """Parse + validate an official record. Returns (record, error, file_sha16)."""
    try:
        raw = p.read_bytes()
    except OSError as e:
        return None, f"unreadable: {e!r}"[:200], ""
    sha = hashlib.sha256(raw).hexdigest()[:16]
    try:
        d = json.loads(raw)
    except Exception:
        return None, "bad json (still being written?)", sha
    for k in ("callId", "startedAtMs", "endedAtMs", "turns"):
        if k not in d:
            return None, f"missing {k}", sha
    if not isinstance(d["turns"], list) or not all(isinstance(t, dict) and {"id", "speaker", "text", "atMs"} <= set(t)
                                                   for t in d["turns"]):
        return None, "turns not in the official shape", sha
    return d, None, sha


def _calls_state() -> dict:
    s = C.read_json(C.CALLFILES_STATE, {}) or {}
    s.setdefault("calls", {})
    return s


def _supersedes() -> dict:
    s = C.read_json(C.SUPERSEDES, {}) or {}
    s.setdefault("supersedes", {})
    return s


def literal_rows(rec: dict, path: Path, origin: str, fsha: str) -> list[dict]:
    """Every turn -> a scored, literal row (both sides). Drayden turns are scored with a call-local history."""
    cid = rec["callId"]
    hist: list[str] = []
    out = []
    for t in sorted(rec["turns"], key=lambda t: (t.get("atMs") or 0)):
        text = t.get("text") or ""
        if not _norm(text):
            continue
        sp = t.get("speaker")
        role = "drayden" if sp == "user" else "iris" if sp == "assistant" else None
        if role is None:
            continue
        s = WT.IMP.score(text, "Drayden" if role == "drayden" else "Iris", hist[-WT.HISTORY:])
        if role == "drayden":
            hist.append(text)
        r = {"key": f"callfile:{cid}:{t['id']}", "time": _iso(t["atMs"]), "time_src": t["atMs"], "surface": "call",
             "role": role, "speaker_raw": f"official call record turn ({sp})", "kind": "turn", "text": text,
             "source": {"file": str(path), "origin": origin, "call_id": cid, "turn_id": t["id"], "at_ms": t["atMs"],
                        "record_sha": fsha, "entry_id": None, "seq": None},
             "weight": {"level": s["level"], "kinds": s["kinds"], "weight": s["weight"], "label": s["label"],
                        "rules": "core/importance.py score() at landing (call-local history)"},
             "text_sha": WT.text_sha(text), "fidelity": "literal",
             "landing_ext": IN.landing_ext(text, role, "literal"),
             "landed": "live", "late": True, "call_id": cid}
        if role == "iris":
            r["variant"] = "spoken"
        out.append(r)
    return out


def supersede_plan(rec: dict, lit: list[dict], live: list[dict]) -> tuple[dict, list[dict]]:
    """relay key -> {literal keys, nudge id}. Returns (plan, unmatched_nudges)."""
    s, e = rec["startedAtMs"] / 1000, rec["endedAtMs"] / 1000
    relays = [r for r in live if r.get("surface") == "call" and r.get("kind") in ("relay", "wrapup")
              and s - 5 <= _ep(r.get("time")) <= e + MATCH_PAD_S]
    by_text: dict[str, list[dict]] = {}
    for r in relays:
        if r["kind"] == "relay":
            by_text.setdefault(_norm(r["text"]), []).append(r)
    nudges = sorted([n for n in rec.get("nudges") or [] if n.get("direction", "to-main") == "to-main"
                     and _norm(n.get("request"))], key=lambda n: n.get("atMs") or 0)
    dray = [r for r in lit if r["role"] == "drayden"]
    plan, unmatched, used, prev_ms = {}, [], set(), -1
    for n in nudges:
        ms = n.get("atMs") or 0
        group = [r["key"] for r in dray if prev_ms < r["time_src"] <= ms]
        prev_ms = ms
        cands = [r for r in by_text.get(_norm(n["request"]), []) if r["key"] not in used
                 and _ep(r["time"]) >= ms / 1000 - 5]
        if not cands:
            unmatched.append({"nudge_id": n.get("id"), "at_ms": ms, "request": n["request"][:200],
                              "literal_keys": group})
            continue
        rel = min(cands, key=lambda r: abs(_ep(r["time"]) - ms / 1000))
        used.add(rel["key"])
        if not group:                    # a second nudge with no new words from him: the relay stays as is
            continue
        plan[rel["key"]] = {"literal_keys": group, "nudge_id": n.get("id"), "relay_kind": "relay",
                            "relay_time": rel["time"], "nudge_at_ms": ms}
    tail = [r["key"] for r in dray if r["time_src"] > prev_ms]
    wraps = [r for r in relays if r["kind"] == "wrapup" and _ep(r["time"]) >= e - 30 and r["key"] not in used]
    if tail and wraps:
        w = min(wraps, key=lambda r: abs(_ep(r["time"]) - e))
        plan[w["key"]] = {"literal_keys": tail, "nudge_id": None, "relay_kind": "wrapup", "relay_time": w["time"],
                          "nudge_at_ms": None}
    return plan, unmatched


def process_call(intake, path: Path, origin: str, rec: dict, fsha: str, cs: dict) -> dict:
    cid = rec["callId"]
    lit = literal_rows(rec, path, origin, fsha)
    new = []
    for r in lit:
        if r["key"] in intake.keys:
            continue
        why = IN.validate(r)
        if why:
            intake._quarantine(json.dumps(r, ensure_ascii=False)[:4000], why, "callfile", [cid, r["key"]])
            intake.keys.add(r["key"])        # quarantined once, not again every scan
            continue
        new.append(r)
    landed = intake.append_rows(new, "callfile_intake", {"call_id": cid, "record_sha": fsha, "origin": origin}) \
        if new else []
    live = WT.read_live()
    sup = _supersedes()
    already = {k for k, v in sup["supersedes"].items()}
    plan, unmatched = supersede_plan(rec, lit, live)
    fresh = {k: v for k, v in plan.items() if k not in already}
    if fresh:
        C.wal_append("supersede", {"call_id": cid, "relay_keys": list(fresh)[:200], "count": len(fresh)})
        for rk, v in fresh.items():
            sup["supersedes"][rk] = {**v, "call_id": cid, "record_sha": fsha, "superseded_at": C.now_s(),
                                     "fidelity_from": "relay", "fidelity_to": "literal"}
        sup.update(note="relay/wrap-up key -> the literal call-file turns that supersede it. Append-only record: the "
                        "relay rows stay in the warm thread unchanged; readers prefer the literal rows. Map bumps count "
                        "a relay row and its literal turns once (first counted wins).", updated_at=C.now_s())
        C.write_json(C.SUPERSEDES, sup)
        intake.register_aliases({lk: rk for rk, v in fresh.items() for lk in v["literal_keys"]},
                                f"literal call-file turn supersedes relay row (call {cid})")
    ended = rec["endedAtMs"] / 1000
    prev = cs["calls"].get(cid) or {}
    complete = not unmatched or time.time() - ended > RETRY_S
    entry = {"file": str(path), "origin": origin, "record_sha": fsha,
             "first_seen": prev.get("first_seen") or C.now_s(), "last_run": C.now_s(),
             "ended_at": _iso(rec["endedAtMs"]), "turns": len(rec["turns"]),
             "literal_rows": len(lit), "landed_total": int(prev.get("landed_total") or 0) + len(landed),
             "drayden_rows": sum(1 for r in lit if r["role"] == "drayden"),
             "iris_rows": sum(1 for r in lit if r["role"] == "iris"),
             "superseded_relays": sum(1 for v in sup["supersedes"].values() if v.get("call_id") == cid),
             "unmatched_nudges": unmatched[:20], "unmatched_count": len(unmatched),
             "status": "complete" if complete else "waiting for late relay rows"}
    if prev.get("record_sha") and prev["record_sha"] != fsha:
        entry["flag"] = f"record changed since first run ({prev['record_sha']} -> {fsha}); keys deduped, nothing rewritten"
    cs["calls"][cid] = entry
    return {"call_id": cid, "landed": landed, "superseded_new": len(fresh), "unmatched": len(unmatched),
            "status": entry["status"]}


def tick(intake, force: bool = False) -> dict | None:
    """One scan (every SCAN_EVERY_S). Returns a summary only when something landed or was superseded."""
    if not IN.SUPERSEDE_ENABLED:
        return None
    now = time.time()
    if not force and now - _LAST["scan"] < SCAN_EVERY_S:
        return None                          # (the demon forces a scan when rows landed while a call waits: see due())
    _LAST["scan"] = now
    floor = _ep(SUPERSEDE_FROM)
    cs = _calls_state()
    results, skipped = [], []
    for path, origin in _sources():
        cid = path.stem
        try:
            mt = path.stat().st_mtime
        except OSError:
            continue
        if mt < floor:                       # written before the backfill floor: an older call, not read at all
            continue
        prev = cs["calls"].get(cid)
        if prev and prev.get("status") == "complete" and prev.get("mtime") == mt:
            continue                         # done, and the file has not changed since
        rec, err, fsha = load_record(path)
        if err:
            skipped.append({"file": str(path), "why": err})
            continue
        if rec["endedAtMs"] / 1000 < floor:
            cs["calls"][cid] = {"status": "complete", "mtime": mt, "below_floor": True, "ended_at": _iso(rec["endedAtMs"])}
            results.append({"call_id": cid, "landed": [], "superseded_new": 0, "unmatched": 0, "status": "below floor"})
            continue
        if now < rec["endedAtMs"] / 1000 + SETTLE_S:
            continue
        results.append(process_call(intake, path, origin, rec, fsha, cs))
        cs["calls"][rec["callId"]]["mtime"] = mt
    _LAST["waiting"] = any(v.get("status", "").startswith("waiting") for v in cs["calls"].values())
    changed = [r for r in results if r["landed"] or r["superseded_new"]]
    if results or skipped:
        cs.update(updated_at=C.now_s(), floor=SUPERSEDE_FROM, sources=[str(C.VOICE_CALLS), str(C.CALLFILE_INBOX)],
                  skipped_last=skipped[:10])
        C.write_json(C.CALLFILES_STATE, cs)
    if changed:
        C.log("callfiles_landed", calls=[{"call_id": r["call_id"], "landed": len(r["landed"]),
                                          "superseded_new": r["superseded_new"], "unmatched": r["unmatched"],
                                          "status": r["status"]} for r in changed])
        return {"landed": [x for r in changed for x in r["landed"]], "calls": changed}
    return None


def due(landed_now: bool) -> bool:
    """Force a scan in the same tick when new rows just landed while a call still waits for a late relay row, so the
    supersede is registered BEFORE the map pass sees that relay row (no double count)."""
    return bool(landed_now and _LAST["waiting"])


def status() -> dict:
    cs = _calls_state()
    sup = _supersedes()
    return {"enabled": IN.SUPERSEDE_ENABLED, "floor": SUPERSEDE_FROM, "sources": [str(C.VOICE_CALLS), str(C.CALLFILE_INBOX)],
            "calls": {k: {x: v.get(x) for x in ("status", "literal_rows", "drayden_rows", "iris_rows",
                                                 "superseded_relays", "unmatched_count", "ended_at", "origin")}
                      for k, v in cs["calls"].items()},
            "superseded_total": len(sup["supersedes"])}


if __name__ == "__main__":
    print(json.dumps(status(), indent=1))
