#!/usr/bin/env python3
"""weight_audit: inspect, bound-check, and argue with Iris's importance weights.

Built 2026-12-05 (Drayden's go, call 88d947f4). Drayden's guidance: weights gauge his acceptance but must NOT create
sycophancy or a training-box dynamic; Iris must be able to inspect and argue with them, and they must be bounded so they
cannot inflate unchecked. This tool is READ-ONLY on the warm thread, core/importance.py, and memory_weights.json. The only
files it writes are its own: recall_state/weight_audit_history.jsonl (snapshots) and recall_state/weight_disputes.jsonl.

Commands (python3 /workspace/iris/jobs/continuity/weight_audit.py ...):
  report [--snapshot] [--days N]   weight distribution per day, share of lines at each level, kinds, retro overlay,
                                   memory_weights.json demon bumps vs their cap, and FLAGS if a bound is crossed.
                                   --snapshot also appends one line to weight_audit_history.jsonl so drift is tracked
                                   against the first snapshot (the baseline).
  rules                            the live word rules and weights (what decides "mattering"), as importance.py has them.
  explain <n> | --text "..."       why a warm-thread line (by its n) or any text got its weight: which rule kinds fired,
                                   the exact words that matched, stored vs recomputed, retro overlay, disputes.
  dispute <n> --note "..." [--suggest 0-3]
  dispute --rule <kind> --note "..." [--suggest 0-3]
                                   record that Iris disagrees with a line's weight or a rule. Logged and visible in
                                   explain/report; NEVER applied silently. Changing a rule is a separate decision with
                                   Drayden (importance.py has twelve readers; see the staged-change process).
  disputes                         list recorded disagreements.

Bounds (tunable constants below; changing one should be a logged decision, not a quiet edit):
  WEIGHTED_SHARE_WARN   share of Drayden-side lines carrying any weight, overall or in the recent window
  HIGH_SHARE_WARN       share of Drayden-side lines at level high (weight 3)
  DRIFT_WARN            percentage points the recent window may move above the baseline snapshot
  DEMON_CAP             weighted_bridge's total bump cap per entry (read from weighted_bridge.py; also checked here)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
IRIS = Path("/workspace/iris")
STATE_DIR = HERE / "recall_state"
HISTORY = STATE_DIR / "weight_audit_history.jsonl"
DISPUTES = STATE_DIR / "weight_disputes.jsonl"
WEIGHTS_JSON = IRIS / "ai-memory" / "memory_weights.json"
BRIDGE = IRIS / "jobs" / "thread-holder" / "weighted_bridge.py"
IMPORTANCE = IRIS / "core" / "importance.py"

WEIGHTED_SHARE_WARN = 0.70
HIGH_SHARE_WARN = 0.25
DRIFT_WARN = 0.10
DEMON_CAP_DEFAULT = 0.05
DEMON_NEAR = 0.8          # flag an entry once its bump reaches this share of the cap

sys.path.insert(0, str(HERE))
import recall as R  # noqa: E402  (read_warm only)


def _imp():
    sp = importlib.util.spec_from_file_location("iris_importance_audit", str(IMPORTANCE))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def is_drayden_side(row: dict) -> bool:
    return str(row.get("role") or "").startswith("drayden")


def demon_cap() -> float:
    try:
        m = re.search(r"BUMP_CAP\s*=\s*[\d.]+\s*,\s*([\d.]+)|BUMP_PER_WEIGHT,\s*BUMP_CAP\s*=\s*[\d.]+,\s*([\d.]+)", BRIDGE.read_text())
        if m:
            return float(m.group(1) or m.group(2))
    except OSError:
        pass
    return DEMON_CAP_DEFAULT


def day_of(row: dict) -> str:
    return str(row.get("time") or row.get("time_src") or "")[:10]


def stats(rows: list[dict]) -> dict:
    d = [r for r in rows if is_drayden_side(r)]
    c = Counter(int((r.get("weight") or {}).get("weight") or 0) for r in d)
    kinds = Counter(k for r in d for k in ((r.get("weight") or {}).get("kinds") or []))
    n = len(d)
    return {
        "lines": len(rows), "drayden_side": n, "iris_side": len(rows) - n,
        "w3": c.get(3, 0), "w2": c.get(2, 0), "w0": n - c.get(3, 0) - c.get(2, 0),
        "weighted_share": round((c.get(3, 0) + c.get(2, 0)) / n, 3) if n else 0.0,
        "high_share": round(c.get(3, 0) / n, 3) if n else 0.0,
        "kinds": dict(kinds),
    }


def disputes() -> list[dict]:
    out = []
    try:
        for ln in DISPUTES.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
    except OSError:
        pass
    return out


def cmd_report(a) -> int:
    rows, skipped = R.read_warm()
    s = stats(rows)
    out, flags = [], []
    out.append(f"weight audit {datetime.now().astimezone():%Y-%m-%d %H:%M %Z}  (warm thread {len(rows)} lines read-only, {skipped} torn skipped)")
    out.append(f"Drayden-side lines {s['drayden_side']}: high(3) {s['w3']}, medium(2) {s['w2']}, none {s['w0']}  ->  weighted share {s['weighted_share']:.1%}, high share {s['high_share']:.1%}")
    out.append(f"Iris-side lines {s['iris_side']} carry 0 by design (importance.py tags Drayden's turns only; see 'rules' and the open question in the build notes)")
    out.append("kinds on Drayden-side lines: " + ", ".join(f"{k} {v}" for k, v in sorted(s["kinds"].items(), key=lambda kv: -kv[1])))
    if s["drayden_side"] and s["weighted_share"] > 0.5:
        out.append(f"note: over half of his lines carry weight ({s['weighted_share']:.0%}); open_ask alone is {s['kinds'].get('open_ask', 0)} lines (a trailing '?' or words like check/find/build fire it), so weight separates lines only weakly. Worth arguing with, not leaning on.")
    # per-day table
    byday = defaultdict(list)
    for r in rows:
        byday[day_of(r)].append(r)
    out.append("\nper day (Drayden-side): lines | high | med | weighted share")
    daily = {}
    for day in sorted(byday)[-(a.days or 14):]:
        st = stats(byday[day])
        daily[day] = st
        out.append(f"  {day}: {st['drayden_side']:4d} | {st['w3']:3d} | {st['w2']:3d} | {st['weighted_share']:.0%}")
    # retro overlay
    retro = [float(((r.get("weight") or {}).get("retro") or {}).get("score")) for r in rows if (r.get("weight") or {}).get("retro") and (r["weight"]["retro"].get("score") is not None)]
    if retro:
        b = Counter("0.0-0.29" if x < .3 else "0.3-0.59" if x < .6 else "0.6-1.0" for x in retro)
        out.append(f"\nretro overlay (Iris's retrospective scores, boost-only in recall): {len(retro)} lines, mean {sum(retro)/len(retro):.2f}; buckets " + ", ".join(f"{k}: {v}" for k, v in sorted(b.items())))
    # recent window vs baseline
    recent_days = sorted(byday)[-3:]
    recent = stats([r for d in recent_days for r in byday[d]])
    out.append(f"recent window ({', '.join(recent_days)}): weighted share {recent['weighted_share']:.1%}, high share {recent['high_share']:.1%}")
    base = None
    try:
        hist = [json.loads(x) for x in HISTORY.read_text().splitlines() if x.strip()]
        base = hist[0] if hist else None
    except (OSError, json.JSONDecodeError):
        hist = []
    if s["drayden_side"] and s["weighted_share"] > WEIGHTED_SHARE_WARN:
        flags.append(f"weighted share {s['weighted_share']:.1%} > {WEIGHTED_SHARE_WARN:.0%}: too many lines carry weight for weight to discriminate")
    if s["drayden_side"] and s["high_share"] > HIGH_SHARE_WARN:
        flags.append(f"high share {s['high_share']:.1%} > {HIGH_SHARE_WARN:.0%}")
    if recent["drayden_side"] >= 20 and recent["weighted_share"] > WEIGHTED_SHARE_WARN:
        flags.append(f"recent weighted share {recent['weighted_share']:.1%} > {WEIGHTED_SHARE_WARN:.0%}")
    if base:
        drift = recent["weighted_share"] - base.get("recent_weighted_share", base.get("weighted_share", 0))
        out.append(f"baseline snapshot {base.get('at')}: weighted share {base.get('weighted_share')}, recent {base.get('recent_weighted_share')}; drift now {drift:+.1%}")
        if drift > DRIFT_WARN:
            flags.append(f"recent weighted share drifted {drift:+.1%} above baseline (> {DRIFT_WARN:.0%})")
    else:
        out.append("no baseline snapshot yet (run report --snapshot to record one; the first snapshot is the baseline)")
    # memory_weights.json demon bumps
    cap = demon_cap()
    out.append(f"\nmemory_weights.json demon bumps (cap {cap} total per entry, set in weighted_bridge.py):")
    try:
        mw = json.loads(WEIGHTS_JSON.read_text())
        ent = []
        for e in mw.get("entries", []):
            dm = e.get("demon") or {}
            bump = float(dm.get("bump") or 0)
            seed = e.get("importance_seed")
            imp = e.get("importance")
            ent.append({"id": e.get("id"), "seed": seed, "importance": imp, "bump": bump, "hits": dm.get("hits")})
            out.append(f"  {e.get('id'):<14} seed {seed}  now {imp}  bump {bump:.3f}/{cap}  hits {dm.get('hits')}")
            if bump > cap + 1e-9:
                flags.append(f"{e.get('id')}: demon bump {bump} exceeds cap {cap} (bound broken)")
            elif bump >= DEMON_NEAR * cap:
                out.append(f"      note: {e.get('id')} at {bump / cap:.0%} of its bump cap; further hits change nothing (the cap is doing its job)")
            if imp is not None and seed is not None and float(imp) - float(seed) > cap + 1e-6:
                flags.append(f"{e.get('id')}: importance {imp} is more than cap above its seed {seed}")
            if imp is not None and float(imp) > 1.0:
                flags.append(f"{e.get('id')}: importance {imp} > 1.0")
        mw_sum = {"entries": ent}
    except (OSError, json.JSONDecodeError) as exc:
        mw_sum = {"error": str(exc)}
        out.append(f"  (could not read memory_weights.json: {exc})")
    dl = disputes()
    out.append(f"\nrecorded disagreements: {len(dl)} ({sum(1 for d in dl if d.get('status') == 'open')} open)")
    out.append("\nFLAGS: " + ("none" if not flags else ""))
    out += [f"  ! {f}" for f in flags]
    if a.snapshot:
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            snap = {"at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"), **{k: s[k] for k in ("lines", "drayden_side", "w3", "w2", "weighted_share", "high_share")},
                    "recent_weighted_share": recent["weighted_share"], "demon": mw_sum.get("entries"), "flags": flags}
            with open(HISTORY, "a", encoding="utf-8") as f:
                f.write(json.dumps(snap, ensure_ascii=False) + "\n")
            out.append(f"\nsnapshot appended to {HISTORY}")
        except OSError as exc:
            out.append(f"snapshot failed: {exc}")
    print("\n".join(out))
    return 1 if flags else 0


def cmd_rules(a) -> int:
    im = _imp()
    wt = im.weights()
    print("importance rules (core/importance.py, read live; every tag is Iris's inference, not Drayden's words)")
    print("  only Drayden-side turns are tagged; Iris-side turns are always 0 by design")
    for k in im.ORDER:
        print(f"  {k:<11} weight {wt.get(k)}  pattern: {im._R[k].pattern[:230] if k in im._R else '(repeat: 4+ shared content words with one of his last 12 turns)'}")
    print("  level: weight>=3 high, 2 medium, else none; a line takes the highest kind weight")
    dl = [d for d in disputes() if d.get("rule")]
    if dl:
        print("  rule disagreements on record: " + "; ".join(f"{d['rule']} ({d.get('note','')[:80]})" for d in dl))
    return 0


def find_row(rows, n):
    for r in rows:
        if r.get("n") == n:
            return r
    return None


def explain_text(text: str, speaker: str, history: list[str]) -> list[str]:
    im = _imp()
    out = []
    sc = im.score(text, speaker, history)
    out.append(f"recomputed now: level {sc['level']}, weight {sc['weight']}, kinds {sc['kinds']}")
    if speaker != "Drayden":
        out.append("  rule: Iris-side (or non-Drayden) lines are never tagged, so 0 here says nothing about their significance")
        return out
    for k in im.ORDER:
        if k == "repeat":
            if im.is_repeat(text, history):
                out.append(f"  repeat: shares 4+ content words with one of his recent turns -> weight {im.weights().get('repeat')}")
            continue
        m = im._R[k].search(text)
        if m:
            out.append(f"  {k}: matched words {m.group(0)!r} -> weight {im.weights().get(k)}")
        else:
            rx = im._extra_rx(k)
            if rx and rx.search(text):
                out.append(f"  {k}: matched an adopted extra phrase {rx.search(text).group(0)!r}")
    if not sc["kinds"]:
        out.append("  no rule matched any words in this line")
    if "open_ask" in sc["kinds"] and re.search(r"\?\s*$", text) and not re.search(r"(?i)\b(can you|could you|i need (you|to)|please|build|check|find)\b", text):
        out.append("  note: open_ask fired only because the line ends with a question mark")
    return out


def cmd_explain(a) -> int:
    if a.text:
        print("\n".join(explain_text(a.text, "Drayden", [])))
        return 0
    if a.n is None:
        print("give a warm-thread line number n, or --text")
        return 2
    rows, _ = R.read_warm()
    r = find_row(rows, a.n)
    if not r:
        print(f"no warm-thread line n={a.n}")
        return 2
    w = r.get("weight") or {}
    print(f"warm#{r['n']} {r.get('time_src') or r.get('time')} {r.get('surface')}/{r.get('role')} key {r.get('key')}")
    print("  text: " + R._clip(str(r.get("text")), 300))
    print(f"  stored weight: level {w.get('level')}, weight {w.get('weight')}, kinds {w.get('kinds')}  (rules: {w.get('rules')}; landed {r.get('landed') or 'seeded'})")
    ro = w.get("retro")
    if ro:
        print(f"  retro overlay: score {ro.get('score')} reasons {ro.get('reasons')} by {ro.get('by')} at {ro.get('seeded_at')}  (boost-only in recall; not a rule)")
    hist = [str(x.get("text") or "") for x in rows if is_drayden_side(x) and (x.get("n") or 0) < r["n"]][-12:]
    speaker = "Drayden" if is_drayden_side(r) else "iris"
    for ln in explain_text(str(r.get("text") or ""), speaker, hist):
        print("  " + ln)
    if is_drayden_side(r) and int(w.get("weight") or 0) != im_weight_safe(str(r.get("text") or ""), hist):
        print("  note: stored differs from recomputed (rules or overlay changed since landing, or history differed)")
    mine = [d for d in disputes() if d.get("n") == r["n"]]
    for d in mine:
        print(f"  DISPUTE {d['at']} [{d.get('status')}] suggested {d.get('suggest')}: {d.get('note')}")
    print("  (to disagree: weight_audit.py dispute %d --note \"...\" [--suggest 0-3]; logged, not applied)" % r["n"])
    return 0


def im_weight_safe(text, hist):
    try:
        return int(_imp().score(text, "Drayden", hist)["weight"])
    except Exception:
        return -1


def cmd_dispute(a) -> int:
    if not a.note:
        print("--note is required: say why")
        return 2
    rec = {"at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"), "by": "Iris", "note": a.note,
           "suggest": a.suggest, "status": "open", "applied": False,
           "how_it_resolves": "reviewed with Drayden as a decision; never applied automatically to importance.py, the warm thread, or memory_weights.json"}
    if a.rule:
        rec["rule"] = a.rule
    else:
        rows, _ = R.read_warm()
        r = find_row(rows, a.n) if a.n is not None else None
        if not r:
            print("need a warm-thread line number n that exists, or --rule <kind>")
            return 2
        w = r.get("weight") or {}
        rec.update({"n": r["n"], "key": r.get("key"), "role": r.get("role"), "stored_weight": w.get("weight"),
                    "stored_kinds": w.get("kinds"), "text_sha": r.get("text_sha"), "text": R._clip(str(r.get("text")), 200)})
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(DISPUTES, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("recorded (not applied): " + json.dumps(rec, ensure_ascii=False)[:400])
    return 0


def cmd_disputes(a) -> int:
    dl = disputes()
    if not dl:
        print("no recorded disagreements")
    for d in dl:
        tgt = f"rule {d['rule']}" if d.get("rule") else f"warm#{d.get('n')} (stored w{d.get('stored_weight')})"
        print(f"{d['at']} [{d.get('status')}] {tgt} suggest {d.get('suggest')}: {d.get('note')}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("report"); s.add_argument("--snapshot", action="store_true"); s.add_argument("--days", type=int, default=14)
    sub.add_parser("rules")
    s = sub.add_parser("explain"); s.add_argument("n", nargs="?", type=int); s.add_argument("--text")
    s = sub.add_parser("dispute"); s.add_argument("n", nargs="?", type=int); s.add_argument("--rule"); s.add_argument("--note"); s.add_argument("--suggest", type=int, choices=[0, 1, 2, 3])
    sub.add_parser("disputes")
    a = ap.parse_args(argv)
    return {"report": cmd_report, "rules": cmd_rules, "explain": cmd_explain, "dispute": cmd_dispute, "disputes": cmd_disputes}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
