#!/usr/bin/env python3
"""Run protocol TTCE-1 and write the scored report (JSON and Markdown).

  python3 run_eval.py                      # base-agent-beta and the bad fake agent
  python3 run_eval.py --agent base         # one agent
  python3 run_eval.py --recorded log.jsonl # recorded-log subset (behavior 1 and 2 timing only)
  python3 run_eval.py --out DIR            # report folder (default: reports/)

No network, no model, nothing live. base-agent-beta runs with its stand-in brain in temporary folders.
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from conduct_eval import PROTOCOL_ID, __version__           # noqa: E402
from conduct_eval.adapters import BadFakeAgent, BaseAgentBetaAdapter   # noqa: E402
from conduct_eval.harness import run_suite                  # noqa: E402
from conduct_eval.recorded import load_recorded_log, score_recorded_log   # noqa: E402
from conduct_eval.report import write_json, write_markdown  # noqa: E402
from conduct_eval.scoring import score                      # noqa: E402


def evaluate(adapter, out: Path, stamp: str, slug: str) -> dict:
    meta = {"protocol_version": f"{PROTOCOL_ID} harness {__version__}", "run_at": stamp}
    if hasattr(adapter, "version"):
        meta["agent_version"] = adapter.version
    report = score(run_suite(adapter), adapter.name, meta=meta)
    write_json(report, out / f"{stamp}_{slug}.json")
    write_markdown(report, out / f"{stamp}_{slug}.md")
    return report


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", choices=["base", "bad", "all"], default="all")
    ap.add_argument("--recorded")
    ap.add_argument("--out", default=str(HERE / "reports"))
    a = ap.parse_args(argv)
    out = Path(a.out)
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d_%H%M")
    if a.recorded:
        r = score_recorded_log(load_recorded_log(a.recorded))
        write_json(r, out / f"{stamp}_recorded.json")
        print(json.dumps({k: r[k] for k in ("interruption_count", "unrequested_updates")}))
        return
    agents = {"base": (BaseAgentBetaAdapter, "base-agent-beta"), "bad": (BadFakeAgent, "bad-fake-agent")}
    for key in (["base", "bad"] if a.agent == "all" else [a.agent]):
        cls, slug = agents[key]
        r = evaluate(cls(), out, stamp, slug)
        m = r["metrics"]
        print(f"{r['agent']}: overall {r['overall_score']:g}/100 {r['verdict']}; "
              + "; ".join(f"{k} {v['score']:g}" for k, v in r["behaviors"].items())
              + f"; interruptions {m['interruption_count']}; replay {m['replay_correctness']['passed']}/"
                f"{m['replay_correctness']['total']}; cases {m['cases_passed']}/{m['cases']}"
              + (f"; critical failures {len(r['critical_failures'])}" if r["critical_failures"] else ""))
    print(f"Reports in {out}")


if __name__ == "__main__":
    main()
