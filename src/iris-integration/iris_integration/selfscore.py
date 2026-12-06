"""F45 conduct scoring of Iris's own calls, with F30 reply length and F31 conduct chain, Iris side.

One read-only scorer for a recorded call: the TTCE-1 recorded-log subset (conduct_eval.recorded,
imported unchanged), the Iris hold gate (hold.score_holds), the replay guards
(replay.audit_recorded), thread return (threads.audit_recorded) and the voice reply-length
default (base_agent_beta.conduct.reply_length, imported unchanged; misses are logged, never cut).
Each finding becomes one record in a hash-chained conduct log (F31), and the call's counts are
appended to a trend file, both under the staging folder given by `out_dir`.

No 0-100 number is invented here: the recorded-log subset cannot measure everything the scripted
suite measures, so the output is counts per behavior.
"""
import json
from pathlib import Path

from ._base import ChainLog, Clock, UserStore, HERE, base_conduct, ce_recorded
from . import hold, replay, threads


def length_misses(turns: list[dict]) -> list[dict]:
    cfg = base_conduct._merge(base_conduct.DEFAULTS, {})
    out, last_user = [], ""
    for t in sorted(turns, key=lambda x: x["start"]):
        if t["speaker"] == "user":
            last_user = t["text"]
            continue
        r = base_conduct.reply_length(t["text"], last_user, cfg, "voice")
        if r["miss"]:
            out.append({"clock": t.get("clock"), "sentences": r["sentences"], "limit": r["limit"]})
    return out


def score_call(turns: list[dict], call_id: str, out_dir: Path | str | None = None, clock: Clock | None = None,
               write: bool = True) -> dict:
    base = ce_recorded.score_recorded_log(turns)
    h = hold.score_holds(turns)
    rp = replay.audit_recorded(turns)
    th = threads.audit_recorded(turns)
    ln = length_misses(turns)
    summary = {
        "call": call_id, "agent_turns": base["agent_turns"], "user_turns": base["user_turns"],
        "b1_spoke_inside_user_turn": base["interruption_count"],
        "b2_unrequested_updates": base["unrequested_updates"],
        "b2_updates_before_seam": len(base["updates_before_seam"]),
        "b2_iris_gate_would_hold": h["would_hold"],
        "b3_replay_requests": rp["requests"], "b3_replay_wrong_turn": rp["wrong_turn"],
        "b3_replay_correct": rp["correct"],
        "b3_thread_returns": th["requests"], "b3_thread_resumed": th["resumed"],
        "b3_thread_partial": th["partial"], "b3_thread_missed": th["missed"],
        "voice_length_misses": len(ln),
        "not_measured": base["not_measured"] + ["cuts the bot track lost entirely"],
    }
    result = {"summary": summary, "ttce1_recorded": base, "hold": h, "replay": rp, "threads": th,
              "length_misses": ln}
    if write:
        out = Path(out_dir or HERE / "reports" / "selfscore")
        store = UserStore(out, "iris")
        chain = ChainLog(store, f"conduct_{call_id}.jsonl", clock)
        if chain.records():
            result["chain"] = "already scored; chain left as is (append-only, not rewritten)"
        else:
            for r in base["interruptions"]:
                chain.append("spoke_inside_user_turn", "B1 miss from timing", t=r["t"], overlap_s=r["overlap_s"])
            for r in h["rows"]:
                chain.append("hold_gate", "; ".join(r["reasons"]), clock=r["clock"], decision=r["iris_gate"])
            for r in rp["rows"]:
                chain.append("replay_check", r.get("note") or r["verdict"], clock=r["request_clock"],
                             verdict=r["verdict"])
            for r in th["rows"]:
                chain.append("thread_return", r["reason"], clock=r["request_clock"], verdict=r["verdict"])
            for r in ln:
                chain.append("reply_length_miss", "logged, not truncated", **r)
            ok, problems = chain.verify()
            result["chain"] = {"records": len(chain.records()), "verify_ok": ok, "problems": problems}
        trend = out / "users" / "iris" / "trend.jsonl"
        rows = [json.loads(l) for l in trend.read_text().splitlines()] if trend.exists() else []
        if not any(r.get("call") == call_id for r in rows):
            store.append_line("trend.jsonl", json.dumps({"at": (clock or Clock()).iso(), **summary}, sort_keys=True))
    return result
