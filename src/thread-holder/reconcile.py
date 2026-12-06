"""Post-commit reconciler (Dec 5, 2026). The old full rebuild, kept ONLY as a check on the live intake.
On each chain cycle: rebuild from the sources into warm/reconcile/ (never over the live file), diff by key against the
live thread, repair rebuild-only rows by append (chat rows arrive this way by design: the tap is call-only), report
field diffs. Never rewrites or removes a landed line."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import common as C
import warm_thread as WT

REBUILD = "rebuild-latest.jsonl"     # one rolling copy, replaced each cycle (nothing is deleted); reports are kept


def run(intake, packet: dict) -> dict:
    tag = f"c{packet.get('cycle')}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    lines, nrows = WT.rebuild_lines()
    C.atomic_write(C.RECONCILE / REBUILD,
                   "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in lines).encode("utf-8"))
    live = WT.read_live()
    lk = {r["key"]: r for r in live}
    aliases = intake.aliases if intake else (C.read_json(C.ALIASES, {}) or {}).get("aliases", {})
    rk = {r["key"]: r for r in lines}
    rebuild_only = [r for r in lines if r["key"] not in lk and r["key"] not in aliases]
    cut = datetime.now() - timedelta(days=WT.CAPTURE_DAYS)
    alias_targets = set(aliases.values())
    live_only = {"tap": 0, "callfile": 0, "aged_out": 0, "alias_target": 0, "other": []}
    for k, r in lk.items():
        if k in rk:
            continue
        if k.startswith("tap:"):
            live_only["tap"] += 1
        elif k.startswith("callfile:"):         # literal call-file turns: their own layer, not in the capture rebuild
            live_only["callfile"] += 1
        elif k in alias_targets:
            live_only["alias_target"] += 1
        elif r.get("surface") == "call" and (WT._epoch_safe(r.get("time")) < cut.timestamp()):
            live_only["aged_out"] += 1
        else:
            live_only["other"].append(k)
    diffs, retro_changed = [], 0
    for k, a in rk.items():
        b = lk.get(k)
        if not b:
            continue
        fa = (a["text_sha"], a["weight"]["level"], a["weight"]["weight"], tuple(a["weight"]["kinds"]))
        fb = (b.get("text_sha"), b["weight"].get("level"), b["weight"].get("weight"), tuple(b["weight"].get("kinds") or []))
        if fa != fb:
            diffs.append({"key": k, "rebuild": list(fa), "live": list(fb)})
        if (a["weight"].get("retro") or {}).get("score") != (b["weight"].get("retro") or {}).get("score"):
            retro_changed += 1
    repaired = []
    if rebuild_only:
        for r in rebuild_only:
            r.pop("n", None)
            r["landed"] = "reconcile"
            r["landed_at"] = C.now_s()
            if r["surface"] == "call":
                r["repaired"] = True       # a call row the live intake missed: flagged
        repaired = (intake.append_rows(rebuild_only, "reconcile_append", {"cycle": packet.get("cycle")})
                    if intake else [])
    rep = {"at": C.now_s(), "cycle": packet.get("cycle"), "sha": packet.get("sha"), "rebuild_lines": len(lines),
           "source_rows": nrows, "live_lines_before": len(live),
           "appended": {"chat": sum(1 for r in repaired if r["surface"] == "chat"),
                        "call_repaired": sum(1 for r in repaired if r["surface"] == "call"),
                        "call_repaired_keys": [r["key"] for r in repaired if r["surface"] == "call"][:50]},
           "live_only": {**live_only, "other_count": len(live_only["other"]), "other": live_only["other"][:50]},
           "field_diffs": len(diffs), "field_diff_samples": diffs[:10],
           "retro_differs_from_landed": retro_changed,
           "note": "retro differences are expected (the overlay is merged at read time; landed lines are append-only)",
           "rebuild_file": str(C.RECONCILE / REBUILD)}
    C.write_json(C.RECONCILE / f"report-{tag}.json", rep)
    C.write_json(C.RECONCILE / "last_report.json", rep)
    return {k: rep[k] for k in ("appended", "field_diffs", "retro_differs_from_landed")} | \
           {"live_only_other": rep["live_only"]["other_count"], "report": f"report-{tag}.json", "source_rows": nrows}
