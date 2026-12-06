#!/usr/bin/env python3
"""Read-only adapter runs of the staging modules against real Iris files.

Reads: research/turn-taking-live/call-2026-11-17-06.recorded.jsonl, consciousness/ (quote PDFs),
branches/base-agent-beta/base_agent_beta/__init__.py and its 11:17 AM backup, ai-memory/transcripts
(raw/, SUMMARIES.md, CLOSEOUT_NOTES.md), ai-memory/topics_index.json, and the saved test outputs in
reports/test_outputs/. Writes only under jobs/iris-integration/reports/.
Run: python3 -B adapters/run_real.py
"""
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from iris_integration import actions, claims, discipline, lost_calls, reach, selfscore  # noqa: E402
from iris_integration._base import OPENTRAIN, ce_recorded  # noqa: E402

MST = timezone(timedelta(hours=-7))
REP = HERE / "reports"
CALL06 = OPENTRAIN / "research" / "turn-taking-live" / "call-2026-11-17-06.recorded.jsonl"
QUOTES = OPENTRAIN / "consciousness"
BETA = OPENTRAIN / "branches" / "base-agent-beta"
TR = OPENTRAIN / "ai-memory" / "transcripts"


def main():
    now = datetime.now(MST)
    turns = ce_recorded.load_recorded_log(CALL06)
    out = {"run_at": now.isoformat(timespec="seconds"), "read_only_sources": True}

    # F45 / F25 / F28 / F32 / F30 / F31: self-score call 592b9474 (staging chain + trend)
    s = selfscore.score_call(turns, "call-2026-11-17-06")
    (REP / "selfscore_call-2026-11-17-06.json").write_text(json.dumps(s, indent=1, ensure_ascii=False))
    out["selfscore"] = {"summary": s["summary"], "chain": s["chain"]}

    # F9: today's false claims through the gate, against the real folders
    call_start = datetime(2026, 11, 17, 11, 3, 31, tzinfo=MST)
    g = [
        claims.gate("The three quotes in the discoveries entry are all saved now (11:22:39, call 592b9474)",
                    [(claims.check_files, {"folder": QUOTES, "pattern": "2026-11-17 voice call - *.pdf",
                                           "count": 3, "since": call_start})]),
        claims.gate("All three quotes Drayden asked for on call 592b9474 are saved",
                    [(claims.check_files, {"folder": QUOTES, "names": ["On noticing", "Caught it myself",
                                                                       "open loop"]})]),
        claims.gate("Eight of nine phases behind us (11:08:53; checked against the 11:17 AM backup of __init__.py, "
                    "the state before phase 8 was written)",
                    [(claims.check_build_phase, {"init_file": BETA / "backups" / "base_agent_beta__init__.py.bak-2026-11-17-1117",
                                                 "claimed_phase": 8})]),
        claims.gate("All nine phases are built (now)",
                    [(claims.check_build_phase, {"init_file": BETA / "base_agent_beta" / "__init__.py",
                                                 "claimed_phase": 9})]),
        claims.gate("base-agent-beta: 265 tests ran and passed with one skip (now)",
                    [(claims.check_test_output, {"path": REP / "test_outputs" / "base-agent-beta.txt",
                                                 "expect_tests": 265})]),
        claims.gate("The base agent skeleton is built and running (2026-11-16 ~11:22, no evidence named)"),
    ]
    out["claim_gate"] = [{k: v for k, v in x.items() if k in ("sentence", "verdict", "may_say", "details")} for x in g]

    # F18: lost calls
    out["lost_calls"] = {
        "summary_status": lost_calls.summary_status(TR / "raw", TR / "summaries" / "SUMMARIES.md"),
        "unsummarized_secured_logs": lost_calls.find_unsummarized(TR / "raw", TR / "summaries" / "SUMMARIES.md"),
        "no_log_calls": lost_calls.find_no_log_calls(TR / "CLOSEOUT_NOTES.md"),
    }
    out["lost_calls"]["drafts"] = [lost_calls.draft_from_log(TR / "raw" / n)
                                   for n in out["lost_calls"]["unsummarized_secured_logs"]]

    # F24: context-discipline survey (counts only)
    out["context_discipline_survey"] = discipline.survey_recorded(turns)

    # F14 / F22: candidates and topic hits (staging files only)
    cands = reach.candidates(turns, "call-2026-11-17-06")
    hits = reach.topic_hits(turns)
    (REP / "reach_call-2026-11-17-06.json").write_text(json.dumps({"candidates": cands, "topic_hits": hits},
                                                                   indent=1, ensure_ascii=False))
    out["reach"] = {"candidates": len(cands), "user_turns_with_topic_hits": len(hits)}

    # F2 / F6: record this integration build's own file actions in the staging chain
    ar = actions.ActionRecord(REP / "action_record")
    if not ar.chain.records():
        for p in sorted((HERE / "iris_integration").glob("*.py")) + sorted((HERE / "tests").glob("*.py")):
            a = ar.act("file_write", str(p.relative_to(OPENTRAIN)), "iris-integration staging build, call abffcdf5",
                       performed_at=datetime.fromtimestamp(p.stat().st_mtime, MST).isoformat(timespec="seconds"))
            fact = ar.file_fact(p)
            ar.outcome(a, "ok", "file exists and was hashed", verified=fact["exists"], bytes=fact["bytes"],
                       sha256=fact["sha256"])
    ok, problems = ar.verify()
    out["action_record"] = {"records": len(ar.chain.records()), "open_actions": len(ar.open_actions()),
                            "verify_ok": ok, "problems": problems,
                            "note": "record time is when it was logged; performed_at is the file's mtime"}

    p = REP / f"real_adapter_run_{now:%Y-%m-%d_%H%M}.json"
    p.write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(json.dumps(out, indent=1, ensure_ascii=False))
    print("written:", p)


if __name__ == "__main__":
    main()
