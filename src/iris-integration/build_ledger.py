#!/usr/bin/env python3
"""Writes GAP_LEDGER.json and GAP_LEDGER.md from one data table. logged_at is the true time this
script runs (America/Phoenix); nothing is backdated. Re-running keeps earlier logged_at values."""
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
MST = timezone(timedelta(hours=-7))
NOW = datetime.now(MST).isoformat(timespec="seconds")
BASELINE = "audit baseline: research/Base_vs_Iris_Audit_2026-11-17.md, requested ~11:36 AM MST, written ~11:45 AM MST, 2026-11-17"
DECISION = ("Drayden asked for unrecoverable entries to be dated before the audit baseline; Iris declined that part "
            "because a backdated entry would falsify the record, so every entry carries the true time it was logged "
            "and a separate gap_origin field says, from the record, when the gap began.")

S, B, C, U, DEF = "S", "B", "C", "U", "deferred"
FEATURES = [
    # id, title, audit class, new class, files, tests, note
    ("F25", "Hold until seam (BH-19/BH-20)", "B", S, ["iris_integration/hold.py"], "TestHold (10)",
     "Base Conduct imported; Iris rules I1 setup-not-seam, I2 repair lock, I3 on-request release phrases. Call 06: all 5 unrequested updates would have been held; the 2 answers after 'status report' (11:14:19) delivered."),
    ("F28", "Replay guards (frozen sequence numbers)", "C", S, ["iris_integration/replay.py"], "TestReplay (7)",
     "Base guards 1-3 imported; Iris retrieval phrasing; replay text check. Call 06: flags 11:18:53 as wrong turn (frozen 11:18:42, replayed 11:17:26/28 text), confirms 11:12:28 correct."),
    ("F27", "Replay only the cut-off turn", "B", S, ["iris_integration/replay.py"], "TestReplay", "Same module as F28."),
    ("F29", "Go back one turn after interrupting", "B", S, ["iris_integration/replay.py"], "test_go_back_one_turn_after_interrupting", "Base go_back mode."),
    ("F9", "Verified-claim gate before 'done'", "B", S, ["iris_integration/claims.py"], "TestClaims (6)",
     "Real run: '3 quotes saved' contradicted (2 found), 'eight of nine phases' contradicted against the 11:17 AM backup (BUILD_PHASE 7), 'nine phases built' and '265 tests' verified now, 'skeleton running' unverified."),
    ("F45", "Conduct scoring of Iris's own calls", "B", S, ["iris_integration/selfscore.py"], "TestSelfScoreAndRealData (5)",
     "Call 06 scored into a staging chain (35 records, verify OK) and trend file. Counts, not a 0-100 number."),
    ("F30", "Voice reply length default", "B", S, ["iris_integration/selfscore.py"], "via selfscore", "Base reply_length; call 06: 10 length misses logged, nothing cut."),
    ("F31", "Conduct chain with reasons", "B", S, ["iris_integration/selfscore.py"], "via selfscore", "One chained record per finding."),
    ("F2", "Hash-chained record", "C", S, ["iris_integration/actions.py"], "TestActions (4)", "Base ChainLog/UserStore; edit and truncation detected in tests."),
    ("F6", "Action trace with reasons", "C", S, ["iris_integration/actions.py"], "TestActions",
     "Real run: this build's 14 file writes recorded (28 records), verify OK; 'ok' needs a verify, secrets refused."),
    ("F26", "Stall rule text + arrival window", "B", S, ["iris_integration/stall.py"], "TestStall (5)",
     "Base StallRule; arrival window only with an estimate and basis, one per state. PC runner deployment and rule text are proposals."),
    ("F24", "Context discipline BH-21 (mechanism)", "C", S, ["iris_integration/discipline.py"], "test_discipline_wrapper_names_every_topic, test_survey_counts_only",
     "Base module wrapped; rule text stays in the existing BH-21 proposal (not duplicated). Call 06 survey: 9 of 78 merged turns are multi-topic."),
    ("F32", "Thread return ('where we left off')", "B", S, ["iris_integration/threads.py"], "TestThreads (4)",
     "Call 06: 11:22:06 'that's the whole of it' missed, 11:22:25 partial, 11:22:51 resumed (the praised recovery)."),
    ("F34", "Never guess a thread", "C", S, ["iris_integration/threads.py"], "test_never_guess_a_thread", "None refused, several asked."),
    ("F14", "Automatic candidate memories", "B", S, ["iris_integration/reach.py"], "test_candidates_and_topic_hits_with_fake_finder",
     "Call 06: 118 candidates at importance 0.2 in a staging file only."),
    ("F22", "Topic hits per turn", "B", S, ["iris_integration/reach.py"], "same",
     "Call 06: 54 user turns with hits; keyword matching, precision is low and unreviewed."),
    ("F18", "Lost-call detection and rebuild draft", "C", S, ["iris_integration/lost_calls.py"], "test_lost_calls",
     "Real run: three Nov 11 logs have no summary (they predate the first SUMMARIES block) and are rebuildable from their logs; the three 8:49-8:58 AM calls are U1."),
    ("F17", "Between-calls writer", "B", B, [], "existing continuity suite (10)", "Already built; no rebuild needed. Scheduling or close-out wiring is a deployment step."),
    ("F33", "Return pin (pinned_layer)", "B", B, [], "existing base-agent tests", "Already built; manual. Wiring is a deployment step."),
    ("F46", "Freshness gate in close-out", "B", B, [], "existing freshness-gate suite (24)", "Already built; wiring is proposals/Freshness_Gate_Closeout_Wiring_PROPOSAL_2026-11-17.md (referenced, not duplicated)."),
    ("F4", "Per-action coherence check", "B", B, [], "-", "Deferred, not worth recovering now: Iris has no loop of her own; host approval cards and the values text cover it (audit rank 14)."),
    ("F8", "Tool registry, deny by default", "B", B, [], "-", "Deferred: the host decides which tools exist (audit rank 14)."),
    ("F37", "Key handling", "B", B, [], "-", "Deferred: Iris makes no direct model calls; nothing to mechanize. The action record refuses key-like values."),
    ("F35", "Thread tag on every record", "C", C, [], "-", "Deferred: needs a per-record turn loop Iris does not run; low value until she has one."),
]
UNRECOVERABLE = [
    {"id": "U1", "feature": "F18", "gap": "Calls d5ba7416, ccb578aa, baffb8ee left no PC log and no record.",
     "why_unrecoverable": "No PC log exists (CLOSEOUT_NOTES.md, call 592b9474 close-out). There is no data to rebuild from.",
     "gap_origin": "Predates audit baseline 2026-11-17 ~11:37 AM MST; the calls occurred about 8:49-8:58 AM MST on 2026-11-17."},
    {"id": "U2", "feature": "F6/F20", "gap": "Which start file was actually loaded on each call during the stale-pointer period.",
     "why_unrecoverable": "Nothing recorded the loaded file per call (Stale_Memory_Case_Study_2026-11-17.md, marked uncertain).",
     "gap_origin": "Predates audit baseline; pointer fault from 2026-11-14 ~8:32 PM MST, caught 2026-11-17 ~2:23 AM MST."},
    {"id": "U3", "feature": "F6", "gap": "Reasons for Iris's past actions (tool calls, file writes, jobs started).",
     "why_unrecoverable": "File times exist, but the reasons were never written; adding them now would be invented. Only observable_log has entries (2026-11-15).",
     "gap_origin": "Predates audit baseline; every action before the staging action record began on 2026-11-17 ~12:01 PM MST."},
    {"id": "U4", "feature": "F31", "gap": "Why each past result was spoken or held (conduct reasons) on earlier calls.",
     "why_unrecoverable": "Reasons were not logged. Timing can still be scored where a recorded log with end times exists (call 06 only); reasons cannot.",
     "gap_origin": "Predates audit baseline; all calls before 2026-11-17 11:03 AM MST, and call 06 itself for reasons."},
    {"id": "U5", "feature": "F28", "gap": "The unheard tails of cut-off turns (e.g. 11:18:42 'because it ...', the bot-track cut near 11:21:50).",
     "why_unrecoverable": "Only heard audio is transcribed; the rest of the reply was never captured. The guard can freeze the number, not restore unspoken words.",
     "gap_origin": "Predates audit baseline; call 592b9474, 11:18:42 and ~11:21:50 AM MST on 2026-11-17."},
]


def main():
    jp = HERE / "GAP_LEDGER.json"
    old = json.loads(jp.read_text()) if jp.exists() else {}
    prev = {e["id"]: e.get("logged_at") for e in old.get("features", []) + old.get("unrecoverable", [])}
    feats = [{"id": f, "title": t, "audit_class": a, "class_now": n, "files": fl, "tests": te, "note": no,
              "logged_at": prev.get(f) or NOW} for f, t, a, n, fl, te, no in FEATURES]
    unrec = [{**u, "logged_at": prev.get(u["id"]) or NOW} for u in UNRECOVERABLE]
    audit = {"A": 12, "B": 17, "C": 7, "D": 10}
    now_counts = {"A": 12, "B": sum(f["class_now"] == B for f in feats), "C": sum(f["class_now"] == C for f in feats),
                  "D": 10, "S": sum(f["class_now"] == S for f in feats)}
    now_counts["total"] = sum(now_counts.values())
    doc = {"ledger": "Iris integration gap ledger", "baseline": BASELINE, "decision": DECISION,
           "first_logged": old.get("first_logged") or NOW, "last_written": NOW,
           "counts_at_audit": audit, "counts_now": now_counts, "unrecoverable_count": len(unrec),
           "features": feats, "unrecoverable": unrec}
    jp.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    L = ["# Iris integration gap ledger", "",
         f"{DECISION}", "",
         f"{BASELINE[0].upper() + BASELINE[1:]}. First logged: {doc['first_logged']} (America/Phoenix). Last written: {NOW}.",
         "Twin: GAP_LEDGER.json (same data). Staging only; nothing here is wired.", "",
         "## Counts", "",
         "| Class | At audit | Now |", "|---|---|---|",
         f"| A integrated | 12 | {now_counts['A']} |",
         f"| B rule/text only, or built but not wired | 17 | {now_counts['B']} |",
         f"| C absent | 7 | {now_counts['C']} |",
         f"| D not applicable by design | 10 | {now_counts['D']} |",
         f"| S rebuilt in staging, tested, awaiting wiring | 0 | {now_counts['S']} |",
         f"| **Total features** | **46** | **{now_counts['total']}** |",
         f"| U unrecoverable data gaps (not features; counted separately) | - | {len(unrec)} |", "",
         "S means built and tested in jobs/iris-integration only. None of it runs on a call until Drayden approves the "
         "wiring in proposals/Iris_Integration_Deployment_PROPOSAL_2026-11-17.md.", "",
         "## Features worked", "", "| ID | Feature | Audit | Now | Files | Tests | Note | Logged at |", "|---|---|---|---|---|---|---|---|"]
    for f in feats:
        L.append(f"| {f['id']} | {f['title']} | {f['audit_class']} | {f['class_now']} | {', '.join(f['files']) or '-'} | "
                 f"{f['tests']} | {f['note']} | {f['logged_at']} |")
    L += ["", "## Unrecoverable (U)", "", "| ID | Feature | Gap | Why | gap_origin | Logged at |", "|---|---|---|---|---|---|"]
    for u in unrec:
        L.append(f"| {u['id']} | {u['feature']} | {u['gap']} | {u['why_unrecoverable']} | {u['gap_origin']} | {u['logged_at']} |")
    (HERE / "GAP_LEDGER.md").write_text("\n".join(L) + "\n")
    print(json.dumps(now_counts), len(unrec))


if __name__ == "__main__":
    main()
