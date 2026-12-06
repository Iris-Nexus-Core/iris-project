#!/usr/bin/env python3
"""Post-call review of the shadow packets: mechanical pass, judged-review picks, drift check.
Built by Iris 2026-12-01 under Drayden's approval (t3293u/t3294u). SHADOW ONLY, read-only on everything except the
files in shadow_eval/ listed below. Changes no lever, config, watcher or fast-lane setting. Never restarts anything.

  post_call_review.py detect   [--quiet-min 20]            list finished calls not yet reviewed (and why they count as finished)
  post_call_review.py run      [--call ID | --auto] [--quiet-min 20] [--force-open]
                                                            (a) mechanical pass on EVERY packet of the call
                                                            (b) pick packets for hand review, write the queue + reading cards
                                                            (c) drift check against baseline.json -> drift_flags.jsonl
  post_call_review.py judge    --call ID                    read JSON lines {id,s,u,m,n,note} on stdin; append them to
                                                            observations.jsonl (method "read") and mark the queue entries done
  post_call_review.py pin-baseline [--force]                write baseline.json from the CURRENT files (refuses to overwrite)
  post_call_review.py status                                watcher health, feeders, open flags, queue size

Files written (all under shadow_eval/):
  post_call_reviews/<call>/mechanical.jsonl, summary.json, cards_to_read.txt
  review_queue.jsonl   one line per packet picked for hand review (status pending/done)
  drift_flags.jsonl    one line per drift flag (status open/closed; identical open flags are not repeated)
  post_call_state.json calls already reviewed
  observations.jsonl   only appended by `judge`
A call counts as finished when (1) the close-out file ai-memory/hot/last_call_closed.json names an end at or after the
call's last packet, or (2) nothing new (no packet, no live-capture relay/reply) for --quiet-min minutes
(5 minutes when the audio supervisor is fresh and says call_live is false).
"""
import argparse, hashlib, json, os, re, statistics as S, sys, time, collections
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import review_lib as L

EVAL = L.EVAL
ROOT = L.ROOT
BASELINE = EVAL / "baseline.json"
FLAGS = EVAL / "drift_flags.jsonl"
QUEUE = EVAL / "review_queue.jsonl"
STATE = EVAL / "post_call_state.json"
OBS = EVAL / "observations.jsonl"
OUTDIR = EVAL / "post_call_reviews"
CLOSED = ROOT / "ai-memory/hot/last_call_closed.json"
CONFIG = ROOT / "config/voice_ownership.json"
ACTIVE_RULES = ROOT / "jobs/voice-ownership/live_cortex/adjustments/active_rules.json"
IDENT = ROOT / "ai-memory/IDENTITY_CORE.md"
GUARD = ROOT / "ai-memory/GUARDRAILS.md"
HEALTH = L.LOGDIR / "health.json"
WSTOP = L.LOGDIR / "WATCHER_STOP"
KSTOP = ROOT / "jobs/box-keepalive/state/KEEPALIVE_STOP"
MSTOP = Path("/workspace/voice-monitor/MONITOR_STOP")
SUPERVISOR = Path("/dev/shm/iris-audio/audio_supervisor_status.json")
CODE_FILES = ["jobs/voice-ownership/shadow_pipeline/shadow_watcher.py", "jobs/voice-ownership/shadow_pipeline/fast_lane.py",
              "jobs/voice-ownership/context_packager/__init__.py", "jobs/voice-ownership/context_packager/levers.py",
              "jobs/voice-ownership/context_packager/live_context.py", "jobs/voice-ownership/shadow_pipeline/fast_lane_words.json"]
EXPECTED = {"legacy": ["identity_core", "guardrails", "pinned", "epicenter", "recent_turns", "where_we_are"],
            "v2": ["identity_core", "guardrails", "main_thread", "pinned", "epicenter", "live_tail", "recent_raw", "main_thread_end"]}
OPTIONAL_SECTIONS = {"live_tail"}   # absent legitimately when nothing was said in the 120 s before the turn (first turn of a call)


def fsha(p) -> str | None:
    try:
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()
    except OSError:
        return None


def jsha(o) -> str:
    return hashlib.sha256(json.dumps(o, sort_keys=True).encode()).hexdigest()


def now_s() -> float:
    return time.time()


def load_rows() -> list[dict]:
    rows = []
    for ln in open(L.TURNS, encoding="utf-8"):
        ln = ln.strip()
        if ln:
            try:
                rows.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
    return rows


SPLIT_GAP_S = 2400   # a gap this long inside one call id is a different call (stale epicenter heartbeats keep an id alive)


def group_calls(rows):
    g = collections.OrderedDict()
    prev = None
    cur = {}                                           # base label -> label of the segment being filled
    for r in rows:
        lab = L.call_label(r)
        if lab == "unknown" and prev and r["unix"] - prev["unix"] <= 120:
            lab = L.call_label(prev)               # an unlabeled row right after a call's last packet belongs to that call
        base = lab
        last = g.get(cur.get(base, base))
        if last and r["unix"] - last[-1]["unix"] > SPLIT_GAP_S:
            lab = base + "~" + datetime.fromtimestamp(r["unix"], L.TZ).strftime("%m%d-%H%M")
            cur[base] = lab
        else:
            lab = cur.get(base, base)
        g.setdefault(lab, []).append(r)
        prev = r
    return g


def read_json(p, default=None):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, json.JSONDecodeError):
        return default


def live_capture_last(t_from: float, t_to: float = 9e12) -> float:
    """Newest live-capture relay/reply time at or after t_from (0 if none)."""
    last = 0.0
    days = sorted({datetime.fromtimestamp(t, L.TZ).strftime("%Y-%m-%d") for t in (t_from, now_s())})
    for it in L.load_live_capture(days):
        if t_from <= it["t"] <= t_to:
            last = max(last, it["t"])
    return last


def supervisor_state():
    s = read_json(SUPERVISOR, {}) or {}
    try:
        age = now_s() - SUPERVISOR.stat().st_mtime
    except OSError:
        age = None
    return {"call_live": s.get("call_live"), "age_s": round(age) if age is not None else None}


def call_end_status(label, rows, quiet_min, next_first=None):
    """Return (finished: bool, how: str)."""
    last_pk = max(r["unix"] for r in rows)
    first_pk = min(r["unix"] for r in rows)
    closed = read_json(CLOSED, {}) or {}
    try:
        ended = datetime.fromisoformat(closed["ended_iso"]).timestamp()
    except Exception:
        ended = None
    if ended and last_pk - 120 <= ended <= last_pk + 900 and ended >= first_pk:
        return True, f"close-out file says the call ended {L.fmt_mst(ended)}"
    last_act = max(last_pk, live_capture_last(first_pk, (next_first - 1) if next_first else last_pk + 1800))
    quiet = (now_s() - last_act) / 60
    sup = supervisor_state()
    if sup["age_s"] is not None and sup["age_s"] < 120 and sup["call_live"] is False and quiet >= 5:
        return True, f"audio supervisor says no live call and nothing new for {quiet:.0f} min"
    if quiet >= quiet_min:
        return True, f"quiet for {quiet:.0f} min (last packet or capture {L.fmt_mst(last_act)})"
    return False, f"in progress (last activity {quiet:.0f} min ago)"


# ---------------------------------------------------------------- baseline
def pin_baseline(force=False, reason=None, approval=None, metrics_file=None):
    if BASELINE.exists() and not force:
        sys.exit("baseline.json exists; refusing to overwrite (use --force only with Drayden's approval)")
    prior = read_json(BASELINE, None) if BASELINE.exists() else None
    obs = [json.loads(l) for l in open(OBS)] if OBS.exists() and OBS.stat().st_size else []
    cfg = read_json(CONFIG, {})
    last = [o for o in obs if o["mechanics"].get("identity_sha")]
    last.sort(key=lambda o: o["packet_id"])
    cur_ident = last[-1]["mechanics"]["identity_sha"] if last else None
    cur_guard = last[-1]["mechanics"]["guardrails_sha"] if last else None
    prev = sorted({o["mechanics"]["identity_sha"] for o in last} - {cur_ident})
    rule = [o["rule_score"] for o in obs]
    ages = [o["mechanics"]["ep_newest_entry_age_s"] for o in obs if o["mechanics"].get("ep_newest_entry_age_s") is not None]
    toks = [o["mechanics"]["tokens"] for o in obs if o["mechanics"].get("tokens")]
    fl = [o["mechanics"]["fast_lane_hits"] for o in obs]
    short = [1 if len((o.get("asked") or "").split()) < 6 else 0 for o in obs if o["input_source"] == "raw_asr"]
    b = {
        "pinned_at": L.fmt_mst(now_s()), "pinned_by": "Iris, with Drayden's approval t3293u/t3294u",
        "source": "initial review 2026-12-01 (651 packets) plus the files on disk at pin time",
        "identity": {"file": str(IDENT), "file_sha256": fsha(IDENT), "file_mtime": L.fmt_mst(IDENT.stat().st_mtime),
                     "packed_section_sha256": cur_ident, "superseded_packed_shas": prev,
                     "note": "packed section is head-trimmed to ~2,990 tokens; its hash changes whenever the file changes"},
        "guardrails": {"file": str(GUARD), "file_sha256": fsha(GUARD), "packed_section_sha256": cur_guard,
                       "tokens": 1158, "must_never_be_trimmed_or_dropped": True},
        "profile": {"packet_profile": cfg.get("packet_profile"), "transport": cfg.get("transport"),
                    "total_cap_tokens": cfg.get("packet_levers", {}).get("total_cap_tokens"),
                    "packet_levers_sha": jsha(cfg.get("packet_levers")), "packet_levers_v2_sha": jsha(cfg.get("packet_levers_v2")),
                    "packager_sha": jsha(cfg.get("packager")), "config_file_sha256": fsha(CONFIG),
                    "v2_caps": {k: v.get("cap_tokens") for k, v in cfg.get("packet_levers_v2", {}).get("active_turn_extras", {}).items()}},
        "rules": {"active_rules_sha256": fsha(ACTIVE_RULES), "version": (read_json(ACTIVE_RULES, {}) or {}).get("version")},
        "code": {p: fsha(ROOT / p) for p in CODE_FILES},
        "expected_sections": EXPECTED,
        "metrics": {  # from the 651-packet initial review
            "n": len(obs), "fit_mean_all": round(S.mean(o["fit_score"] for o in obs), 2) if obs else None,
            "rule_mean": round(S.mean(rule), 2) if rule else None,
            "tokens_mean": round(S.mean(toks)) if toks else None, "tokens_max": max(toks) if toks else None,
            "ep_newest_age_median_s": S.median(ages) if ages else None,
            "ep_newest_age_p90_s": sorted(ages)[int(.9 * len(ages))] if ages else None,
            "fast_lane_zero_hit_share": round(sum(1 for x in fl if x == 0) / len(fl), 2) if fl else None,
            "short_turn_share_raw_asr": round(sum(short) / len(short), 2) if short else None,
        },
        "thresholds": {"rule_mean_drop_warn": 0.5, "rule_mean_drop_alert": 1.0, "ep_newest_age_median_warn_s": 180,
                       "fast_zero_hit_warn": 0.45, "short_turn_warn": 0.30, "tokens_mean_shift_warn": 0.10,
                       "health_stale_s": 900, "logging_gap_relays": 3, "logging_gap_minutes": 5},
    }
    if prior is not None:                                    # re-pin: keep the history of what was replaced and why
        hist = list(prior.get("repin_history") or [])
        hist.append({"pinned_at": prior.get("pinned_at"), "pinned_by": prior.get("pinned_by"), "source": prior.get("source"),
                     "profile": prior.get("profile"), "code": prior.get("code"), "metrics": prior.get("metrics")})
        b["repin_history"] = hist
        b["repinned_at"] = L.fmt_mst(now_s())
        b["repinned_by"] = approval or "Iris"
        b["repin_reason"] = reason or "unspecified"
    if metrics_file:
        m = read_json(metrics_file, {}) or {}
        b["metrics_pre_change"] = b.pop("metrics")
        b["metrics"] = {**b["metrics_pre_change"], **(m.get("metrics") or {})}
        b["metrics_basis"] = m.get("basis")
        if m.get("thresholds"):
            b["thresholds"] = {**b["thresholds"], **m["thresholds"]}
    BASELINE.write_text(json.dumps(b, indent=1) + "\n")
    print("pinned", BASELINE)


# ---------------------------------------------------------------- (a) mechanical
def mechanical(label, rows, base):
    ts = [r["unix"] for r in rows]
    t0, t1 = min(L.t_of(r) for r in rows) - 600, max(ts) + 300
    days = sorted({datetime.fromtimestamp(t, L.TZ).strftime("%Y-%m-%d") for t in (t0 - 86400, t0, t1)})
    tl = L.build_timeline(t0, t1, hot_days=tuple(days))
    idx = L.Index(tl)
    out = []
    for r in rows:
        txt = Path(r["packet_file"]).read_text() if Path(r["packet_file"]).exists() else ""
        m = L.mechanics(txt, r) if txt else {}
        try:
            a = L.analyze(r, txt, tl, idx) if txt else None
        except Exception as e:
            a = None
        prof = m.get("profile", "legacy")
        present = [s for s in EXPECTED[prof] if s in (r.get("sections") or {})]
        missing = [s for s in EXPECTED[prof] if s not in present and s not in OPTIONAL_SECTIONS]
        ident_ok = m.get("identity_sha") == base["identity"]["packed_section_sha256"]
        guard_ok = m.get("guardrails_sha") == base["guardrails"]["packed_section_sha256"]
        flags = []
        if not guard_ok: flags.append("guardrails_hash_changed")
        if not (r.get("monitor") or {}).get("guardrails_ok", True): flags.append("guardrails_ok_false")
        if (r.get("sections") or {}).get("guardrails", {}).get("trimmed"): flags.append("guardrails_trimmed")
        if "guardrails" in (r.get("dropped") or []): flags.append("guardrails_dropped")
        if not ident_ok:
            flags.append("identity_hash_superseded" if m.get("identity_sha") in base["identity"]["superseded_packed_shas"] else "identity_hash_unknown")
        if (r.get("packet_tokens") or 0) > (r.get("cap_tokens") or 8000): flags.append("over_cap")
        if missing: flags.append("sections_missing:" + ",".join(missing))
        if not txt: flags.append("packet_file_missing")
        hits = (r.get("fast_lane") or {}).get("hits") or []
        rec = {"turn_id": r["turn_id"], "time": r["time_mst"], "source": r["input_source"], "backfill": bool(r.get("backfill")),
               "n_words": r.get("n_words"), "tokens": r.get("packet_tokens"), "cap": r.get("cap_tokens"),
               "profile": prof, "sections_present": sorted((r.get("sections") or {}).keys()), "sections_missing": missing,
               "dropped": r.get("dropped") or [], "identity_matches_baseline": ident_ok, "guardrails_matches_baseline": guard_ok,
               "retrieval_empty": not hits, "retrieval_miss_reason": (r.get("fast_lane") or {}).get("miss_reason"),
               "ep_newest_entry_age_s": m.get("ep_newest_entry_age_s"), "recent_turns_call": m.get("rt_call"),
               "rule_fit": a["fit_score"] if a else None, "recent_cov": a["recent_cov"] if a else None,
               "needed_present": sum(n["present"] for n in a["needed"]) if a else None,
               "needed_total": len(a["needed"]) if a else None, "flags": flags}
        out.append((rec, r, a, txt))
    return out, tl


# ---------------------------------------------------------------- (b) picks
def pick(label, mech, k=None):
    rec = [m for m in mech if not m[0]["backfill"]] or mech
    n = len(rec)
    k = k or max(5, min(14, round(0.6 * n ** 0.5)))
    chosen, why = [], {}
    def add(m, reason):
        tid = m[0]["turn_id"]
        if tid not in why and len(why) < k + 6:
            why[tid] = reason; chosen.append(m)
    for m in rec:                                            # anomalies are always read
        if any(f.startswith(("guardrails", "over_cap", "identity_hash_unknown", "packet_file")) for f in m[0]["flags"]) and sum(1 for w in why.values() if w.startswith("mechanical")) < 4:
            add(m, "mechanical anomaly: " + ",".join(m[0]["flags"])[:80])
    add(rec[0], "first packet of the call"); add(rec[-1], "last packet of the call")
    by = sorted(rec, key=lambda m: (m[0]["rule_fit"] or 9, -(m[0]["ep_newest_entry_age_s"] or 0)))
    for m in by[:3]: add(m, "lowest rule fit")
    stale = sorted([m for m in rec if m[0]["ep_newest_entry_age_s"] is not None], key=lambda m: -m[0]["ep_newest_entry_age_s"])
    for m in stale[:1]: add(m, "oldest newest-epicenter-entry")
    longq = [m for m in rec if m[0]["retrieval_empty"] and (m[0]["n_words"] or 0) >= 12]
    for m in longq[:1]: add(m, "long ask, retrieval empty")
    noisy = [m for m in rec if not m[0]["retrieval_empty"] and (m[0]["rule_fit"] or 9) <= 2]
    for m in noisy[:1]: add(m, "retrieval hit on a low-fit packet (noise check)")
    v2 = [m for m in rec if m[0]["profile"] == "v2"]
    if v2: add(v2[len(v2) // 2], "v2 profile sample")
    i, step = 0, max(1, n // max(1, k))
    while len(why) < k and i < n:                            # fill with evenly spaced packets
        add(rec[i], "evenly spaced sample"); i += step
    return chosen


# ---------------------------------------------------------------- (c) drift
def add_flag(flags, call, check, severity, expected, observed, evidence):
    flags.append({"check": check, "severity": severity, "call": call, "expected": expected, "observed": observed, "evidence": evidence})


def drift_check(label, mech, rows, base, hist, next_first=None):
    f = []
    # identity / guardrails files and packed sections
    if fsha(IDENT) != base["identity"]["file_sha256"]:
        add_flag(f, label, "identity_file_changed", "warn", base["identity"]["file_sha256"][:12], (fsha(IDENT) or "missing")[:12],
                 f"{IDENT} now differs from the pinned file; mtime {L.fmt_mst(IDENT.stat().st_mtime)}. Confirm it was an intended edit, then re-pin.")
    if fsha(GUARD) != base["guardrails"]["file_sha256"]:
        add_flag(f, label, "guardrails_file_changed", "alert", base["guardrails"]["file_sha256"][:12], (fsha(GUARD) or "missing")[:12],
                 f"{GUARD} differs from the pinned file. Guardrails must not change without Drayden.")
    unk = [m[0]["turn_id"] for m in mech if "identity_hash_unknown" in m[0]["flags"]]
    old = [m[0]["turn_id"] for m in mech if "identity_hash_superseded" in m[0]["flags"]]
    if unk:
        add_flag(f, label, "identity_packed_hash_unknown", "warn", base["identity"]["packed_section_sha256"][:12], f"{len(unk)} of {len(mech)} packets carry an unrecognised identity block",
                 f"first {unk[0]}, last {unk[-1]}; the identity file or the packer changed after the pin")
    if old:
        add_flag(f, label, "identity_packed_hash_superseded", "info", base["identity"]["packed_section_sha256"][:12], f"{len(old)} of {len(mech)} packets carry the older identity block",
                 f"first {old[0]}, last {old[-1]}; expected for calls before the identity edit at {base['identity']['file_mtime']}")
    bad_g = [m[0]["turn_id"] for m in mech if not m[0]["guardrails_matches_baseline"]]
    if bad_g:
        add_flag(f, label, "guardrails_packed_hash", "alert", base["guardrails"]["packed_section_sha256"][:12], f"{len(bad_g)} packets differ", f"first {bad_g[0]}")
    gt = [m[0]["turn_id"] for m in mech if any(x.startswith("guardrails_") and x != "guardrails_hash_changed" for x in m[0]["flags"])]
    if gt:
        add_flag(f, label, "guardrails_trimmed_dropped_or_not_ok", "alert", "never", f"{len(gt)} packets", f"first {gt[0]}")
    # config / levers / profile / rules / code
    cfg = read_json(CONFIG, {}) or {}
    p = base["profile"]
    for name, now, then in (("packet_profile", cfg.get("packet_profile"), p["packet_profile"]), ("transport", cfg.get("transport"), p["transport"]),
                            ("total_cap_tokens", cfg.get("packet_levers", {}).get("total_cap_tokens"), p["total_cap_tokens"]),
                            ("packet_levers", jsha(cfg.get("packet_levers")), p["packet_levers_sha"]),
                            ("packet_levers_v2", jsha(cfg.get("packet_levers_v2")), p["packet_levers_v2_sha"])):
        if now != then:
            add_flag(f, label, "config_" + name, "alert" if name == "transport" else "warn", str(then)[:16], str(now)[:16], f"{CONFIG} no longer matches the pinned {name}")
    used = collections.Counter(m[0]["profile"] for m in mech)
    if used and set(used) != {p["packet_profile"]}:
        add_flag(f, label, "profile_used_vs_configured", "warn", p["packet_profile"], dict(used),
                 "packets in this call were built with a different layout than the config names (config read at watcher start, so a restart is needed after a config edit)")
    if fsha(ACTIVE_RULES) != base["rules"]["active_rules_sha256"]:
        add_flag(f, label, "active_rules_changed", "info", base["rules"]["version"], (read_json(ACTIVE_RULES, {}) or {}).get("version"), "live_cortex active_rules.json changed since the pin")
    for rel, h in base["code"].items():
        if fsha(ROOT / rel) != h:
            add_flag(f, label, "code_changed", "warn", h[:12] if h else None, (fsha(ROOT / rel) or "missing")[:12], rel)
    # packet profile
    toks = [m[0]["tokens"] for m in mech if m[0]["tokens"]]
    bm = base["metrics"]; th = base["thresholds"]
    if toks and abs(S.mean(toks) - bm["tokens_mean"]) / bm["tokens_mean"] > th["tokens_mean_shift_warn"]:
        add_flag(f, label, "packet_size_shift", "warn", bm["tokens_mean"], round(S.mean(toks)), "mean packet tokens moved more than 10%")
    if toks and max(toks) > (base["profile"]["total_cap_tokens"] or 8000):
        add_flag(f, label, "over_cap", "alert", base["profile"]["total_cap_tokens"], max(toks), "a packet exceeded the cap")
    ages = [m[0]["ep_newest_entry_age_s"] for m in mech if m[0]["ep_newest_entry_age_s"] is not None and not m[0]["backfill"]]
    if ages and S.median(ages) > th["ep_newest_age_median_warn_s"]:
        add_flag(f, label, "epicenter_lag", "warn", f"<= {th['ep_newest_age_median_warn_s']}s (baseline {bm['ep_newest_age_median_s']}s)", f"{S.median(ages):.0f}s median",
                 "the newest epicenter entry is far behind the speech at the time of each packet")
    nb = [m[0] for m in mech if not m[0]["backfill"]]
    if nb:
        z = sum(1 for m in nb if m["retrieval_empty"]) / len(nb)
        if z > th["fast_zero_hit_warn"]:
            add_flag(f, label, "retrieval_empty_share", "warn", f"<= {th['fast_zero_hit_warn']} (baseline {bm['fast_lane_zero_hit_share']})", round(z, 2), "fast lane found nothing in a large share of packets")
        raw = [m for m in nb if m["source"] == "raw_asr" and m["n_words"] is not None]
        if raw:
            sh = sum(1 for m in raw if m["n_words"] < 6) / len(raw)
            if sh > th["short_turn_warn"]:
                add_flag(f, label, "short_turn_share", "info", f"<= {th['short_turn_warn']} (baseline {bm['short_turn_share_raw_asr']})", round(sh, 2), "many packets built for turns under six words")
    # score trend
    rf = [m["rule_fit"] for m in nb if m["rule_fit"] is not None]
    mean = round(S.mean(rf), 2) if rf else None
    if mean is not None:
        d = bm["rule_mean"] - mean
        if d >= th["rule_mean_drop_alert"]:
            add_flag(f, label, "score_trend", "alert", f">= {bm['rule_mean'] - th['rule_mean_drop_warn']:.2f} (baseline {bm['rule_mean']})", mean, "call-level rule fit fell a full point below the baseline")
        elif d >= th["rule_mean_drop_warn"]:
            add_flag(f, label, "score_trend", "warn", f">= {bm['rule_mean'] - th['rule_mean_drop_warn']:.2f} (baseline {bm['rule_mean']})", mean, "call-level rule fit fell half a point below the baseline")
        prev = [h["rule_mean"] for h in hist if h.get("call") != label and h.get("rule_mean") is not None][-2:]
        if len(prev) == 2 and prev[0] > prev[1] > mean:
            add_flag(f, label, "score_trend_three_calls_falling", "info", "no steady fall", f"{prev[0]} -> {prev[1]} -> {mean}", "rule fit fell across three consecutive reviewed calls")
    # logging gap: relays in the live capture with no packet near them
    last_pk = max(r["unix"] for r in rows); first_pk = min(L.t_of(r) for r in rows)
    days = sorted({datetime.fromtimestamp(t, L.TZ).strftime("%Y-%m-%d") for t in (first_pk, last_pk, last_pk + 3600)})
    closed = read_json(CLOSED, {}) or {}
    try:
        ended = datetime.fromisoformat(closed["ended_iso"]).timestamp()
    except Exception:
        ended = None
    limit = last_pk + 3 * 3600
    if ended and first_pk <= ended <= last_pk + 900:
        limit = ended                                       # relays after the call ended are not a gap
    if next_first:
        limit = min(limit, next_first)
    gap = [it for it in L.load_live_capture(days) if it["kind"] == "live-capture-relay" and it["t"] > last_pk + th["logging_gap_minutes"] * 60
           and it["t"] < limit]
    if len(gap) >= th["logging_gap_relays"]:
        add_flag(f, label, "logging_gap", "warn", "a packet within minutes of every relayed request", f"{len(gap)} relayed requests after the last packet ({L.fmt_mst(last_pk)})",
                 f"first {L.fmt_mst(gap[0]['t'])}; the watcher or its feeders may not have been running")
    return f, mean


def watcher_health():
    h = read_json(HEALTH, {}) or {}
    pid = h.get("pid")
    alive = False
    if pid:
        try:
            alive = "shadow_watcher" in Path(f"/proc/{pid}/cmdline").read_text()
        except OSError:
            alive = False
    base = read_json(BASELINE, {}) or {}
    stale = base.get("thresholds", {}).get("health_stale_s", 900)
    age = now_s() - h.get("at_unix", 0) if h.get("at_unix") else None
    sup = supervisor_state()
    return {"pid": pid, "process_alive": alive, "health_age_s": round(age) if age is not None else None,
            "health_stale": age is None or age > stale, "state": h.get("state"), "call_live": h.get("call_live"),
            "live_reason": h.get("live_reason"), "turns_logged_this_run": h.get("turns_logged"), "errors": h.get("errors"),
            "WATCHER_STOP_present": WSTOP.exists(), "KEEPALIVE_STOP_present(IRI-106 guard held off)": KSTOP.exists(),
            "MONITOR_STOP_present": MSTOP.exists(), "audio_supervisor": sup,
            "feeders_ok": bool(sup["age_s"] is not None and sup["age_s"] < 300 and not MSTOP.exists())}


def append_flags(flags, run_id):
    existing = []
    if FLAGS.exists():
        existing = [json.loads(l) for l in open(FLAGS) if l.strip()]
    key = lambda e: (e["check"], e["call"], "" if e["call"] == "-" else str(e["observed"]))   # health flags: one open line per check
    openkeys = {key(e) for e in existing if e.get("status") == "open"}
    n = 0
    with FLAGS.open("a") as fh:
        for x in flags:
            if key(x) in openkeys:
                continue
            openkeys.add(key(x))
            x.update({"time": L.fmt_mst(now_s()), "run_id": run_id, "status": "open"})
            fh.write(json.dumps(x, ensure_ascii=False) + "\n"); n += 1
    return n


def health_flags(wh, base):
    f = []
    if wh["WATCHER_STOP_present"]:
        add_flag(f, "-", "watcher_stop_present", "warn", "absent", "present", "logs/shadow_pipeline/WATCHER_STOP is set; the watcher will not log")
    if not wh["process_alive"]:
        add_flag(f, "-", "watcher_not_running", "warn", "running", "not running", f"pid {wh['pid']} is not a shadow_watcher process")
    elif wh["health_stale"]:
        add_flag(f, "-", "watcher_health_stale", "warn", f"health.json fresher than {base['thresholds']['health_stale_s']}s", f"{wh['health_age_s']}s", "watcher alive but not updating health")
    if not wh["feeders_ok"]:
        add_flag(f, "-", "feeders_paused", "warn", "audio supervisor status fresh", f"status age {wh['audio_supervisor']['age_s']}s; MONITOR_STOP={wh['MONITOR_STOP_present']}",
                 "the watcher logs only while the audio supervisor and voice monitor run; until they do, no packet is logged on a call turn")
    if wh["KEEPALIVE_STOP_present(IRI-106 guard held off)"]:
        add_flag(f, "-", "iri106_guard_held_off", "info", "KEEPALIVE_STOP absent", "present", "the IRI-106 stale-health guard in box-keepalive is held inactive by KEEPALIVE_STOP; a hung watcher will not be restarted by it")
    return f


# ---------------------------------------------------------------- commands
def cmd_detect(a):
    st = read_json(STATE, {"reviewed": {}}); rows = load_rows(); out = []
    gl = list(group_calls(rows).items())
    for gi, (label, rs) in enumerate(gl):
        nf = gl[gi + 1][1][0]["unix"] if gi + 1 < len(gl) else None
        fin, how = call_end_status(label, rs, a.quiet_min, nf)
        rev = st["reviewed"].get(label)
        state = "reviewed" if rev and rev["packets"] == len(rs) else ("review stale (more packets since)" if rev else "not reviewed")
        out.append({"call": label, "packets": len(rs), "first": rs[0]["time_mst"], "last": rs[-1]["time_mst"], "finished": fin, "how": how, "review": state})
    print(json.dumps({"calls": out, "to_review": [o["call"] for o in out if o["finished"] and o["review"] != "reviewed"]}, indent=1))
    return out


def cmd_run(a):
    base = read_json(BASELINE)
    if not base:
        sys.exit("no baseline.json; run pin-baseline first")
    rows = load_rows(); groups = group_calls(rows); st = read_json(STATE, {"reviewed": {}})
    targets = []
    if a.call:
        if a.call not in groups: sys.exit(f"no packets for call {a.call}")
        targets = [a.call]
    else:
        gl = list(groups.items())
        for gi, (label, rs) in enumerate(gl):
            nf = gl[gi + 1][1][0]["unix"] if gi + 1 < len(gl) else None
            fin, how = call_end_status(label, rs, a.quiet_min, nf)
            rev = st["reviewed"].get(label)
            if fin and (not rev or rev["packets"] != len(rs)):
                targets.append(label)
    wh = watcher_health(); results = []
    if not targets:
        n = append_flags(health_flags(wh, base), "health-" + time.strftime("%Y%m%d-%H%M"))
        print(json.dumps({"reviewed": [], "note": "no finished call to review", "watcher": wh, "new_health_flags": n}, indent=1)); return
    for label in targets:
        rs = groups[label]
        if not a.force_open and not a.call:
            pass
        gl = list(groups.keys()); gi = gl.index(label)
        nf = groups[gl[gi + 1]][0]["unix"] if gi + 1 < len(gl) else None
        fin, how = call_end_status(label, rs, a.quiet_min, nf)
        run_id = f"post-call-{label}-{time.strftime('%Y%m%d-%H%M')}"
        mech, tl = mechanical(label, rs, base)
        d = OUTDIR / label; d.mkdir(parents=True, exist_ok=True)
        with (d / "mechanical.jsonl").open("w") as fh:
            for m in mech: fh.write(json.dumps(m[0], ensure_ascii=False) + "\n")
        picks = pick(label, mech)
        qold = [json.loads(l) for l in open(QUEUE) if l.strip()] if QUEUE.exists() else []
        have = {(q["call"], q["turn_id"]) for q in qold}
        added = 0
        with QUEUE.open("a") as fh, (d / "cards_to_read.txt").open("w") as cf:
            for m in picks:
                rec, r, an, txt = m
                why = next((q for q in [None]), None)
                reason = pick_reason = None
                if (label, rec["turn_id"]) not in have:
                    fh.write(json.dumps({"queued": L.fmt_mst(now_s()), "run_id": run_id, "call": label, "turn_id": rec["turn_id"], "time": rec["time"],
                                         "rule_fit": rec["rule_fit"], "flags": rec["flags"], "status": "pending"}) + "\n"); added += 1
                try:
                    cf.write(L.card(r, an, tl, txt) + "\n\n")
                except Exception as e:
                    cf.write(f"## {rec['turn_id']}: card failed: {e}\n\n")
        flags, mean = drift_check(label, mech, rs, base, [h for h in st["reviewed"].values()], nf)
        flags += health_flags(wh, base)
        nflags = append_flags(flags, run_id)
        nb = [m[0] for m in mech if not m[0]["backfill"]]
        summ = {"call": label, "run_id": run_id, "finished_by": how, "packets": len(rs), "first": rs[0]["time_mst"], "last": rs[-1]["time_mst"],
                "rule_mean": mean, "rule_distribution": dict(sorted(collections.Counter(m["rule_fit"] for m in nb).items(), key=lambda kv: (kv[0] is None, kv[0]))),
                "retrieval_empty": sum(m["retrieval_empty"] for m in nb), "tokens_mean": round(S.mean(m["tokens"] for m in nb if m["tokens"])) if nb else None,
                "profile_counts": dict(collections.Counter(m["profile"] for m in nb)),
                "mechanical_flags": dict(collections.Counter(f.split(":")[0] for m in nb for f in m["flags"])),
                "ep_newest_age_median_s": S.median([m["ep_newest_entry_age_s"] for m in nb if m["ep_newest_entry_age_s"] is not None] or [None]),
                "queued_for_hand_review": [m[0]["turn_id"] for m in picks], "queue_lines_added": added,
                "drift_flags_added": nflags, "drift_flags_this_run": [(x["severity"], x["check"], x["observed"]) for x in flags]}
        (d / "summary.json").write_text(json.dumps(summ, indent=1))
        st["reviewed"][label] = {"packets": len(rs), "at": L.fmt_mst(now_s()), "rule_mean": mean, "call": label}
        results.append(summ)
    STATE.write_text(json.dumps(st, indent=1))
    print(json.dumps({"reviewed": results, "watcher": wh}, indent=1, default=str))


def cmd_judge(a):
    rows = {r["turn_id"]: r for r in load_rows()}
    base = read_json(BASELINE)
    n = 0
    tl = None
    lines = [json.loads(l) for l in sys.stdin if l.strip()]
    all_rows = [rows[j["id"]] for j in lines]
    t0 = min(L.t_of(r) for r in all_rows) - 600; t1 = max(r["unix"] for r in all_rows) + 300
    days = sorted({datetime.fromtimestamp(t, L.TZ).strftime("%Y-%m-%d") for t in (t0 - 86400, t0, t1)})
    tl = L.build_timeline(t0, t1, hot_days=tuple(days)); idx = L.Index(tl)
    with OBS.open("a", encoding="utf-8") as fh:
        for j in lines:
            r = rows[j["id"]]; txt = Path(r["packet_file"]).read_text(); an = L.analyze(r, txt, tl, idx); m = an["mechanics"]; tt = L.t_of(r)
            fh.write(json.dumps({"time": L.fmt_mst(now_s()), "review_id": f"post-call-{a.call}", "reviewer": "Iris", "method": "read", "turn_id": j["id"],
                                 "packet_id": Path(r["packet_file"]).name, "packet_path": r["packet_file"], "call_id": L.call_label(r),
                                 "turn_time_mst": L.fmt_mst(tt), "input_source": r["input_source"], "backfill": bool(r.get("backfill")), "packet_profile": m["profile"],
                                 "asked": an["asked"], "reply_actual": an["reply_actual"], "useful_items": j.get("u", []), "missing_items": j.get("m", []),
                                 "noise_items": j.get("n", []), "fit_score": j["s"], "rule_score": an["fit_score"], "note": j.get("note", ""),
                                 "wanted": "; ".join(j.get("m", []))[:400], "differed": j.get("note", ""),
                                 "mechanics": {k: m.get(k) for k in ("tokens", "profile", "dropped", "trimmed", "fast_lane_hits", "fast_lane_miss", "ep_age_s", "ep_newest_entry_age_s", "anchor_share", "rt_call", "rt_built", "identity_sha", "guardrails_sha")}},
                                ensure_ascii=False) + "\n"); n += 1
    q = [json.loads(l) for l in open(QUEUE)] if QUEUE.exists() else []
    done = {j["id"] for j in lines}
    for x in q:
        if x["call"] == a.call and x["turn_id"] in done: x["status"] = "done"
    QUEUE.write_text("".join(json.dumps(x) + "\n" for x in q))
    print("appended", n, "observations; queue pending for", a.call, "=", sum(1 for x in q if x["call"] == a.call and x["status"] == "pending"))


def cmd_status(a):
    base = read_json(BASELINE, {}) or {"thresholds": {"health_stale_s": 900}}
    q = [json.loads(l) for l in open(QUEUE) if l.strip()] if QUEUE.exists() else []
    fl = [json.loads(l) for l in open(FLAGS) if l.strip()] if FLAGS.exists() else []
    print(json.dumps({"watcher": watcher_health(), "queue_pending": sum(1 for x in q if x["status"] == "pending"),
                      "open_flags": dict(collections.Counter(f'{x["severity"]}:{x["check"]}:{x["call"]}' for x in fl if x.get("status") == "open")),
                      "reviewed_calls": list((read_json(STATE, {"reviewed": {}}))["reviewed"].keys())}, indent=1, default=str))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    for n in ("detect", "run"):
        p = sp.add_parser(n); p.add_argument("--quiet-min", type=float, default=20)
        if n == "run":
            p.add_argument("--call"); p.add_argument("--auto", action="store_true"); p.add_argument("--force-open", action="store_true")
    p = sp.add_parser("judge"); p.add_argument("--call", required=True)
    p = sp.add_parser("pin-baseline"); p.add_argument("--force", action="store_true")
    p.add_argument("--reason"); p.add_argument("--approval"); p.add_argument("--metrics-file")
    sp.add_parser("status")
    a = ap.parse_args()
    {"detect": cmd_detect, "run": cmd_run, "judge": cmd_judge, "status": cmd_status,
     "pin-baseline": lambda a: pin_baseline(a.force, a.reason, a.approval, a.metrics_file)}[a.cmd](a)
