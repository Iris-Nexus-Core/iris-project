"""Writes the scored report as JSON (complete, with traces) and as readable Markdown."""
import json
from pathlib import Path


def write_json(report: dict, path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return p


def _fmt(v, unit=" s"):
    return "n/a" if v is None else f"{v:g}{unit}"


def to_markdown(r: dict) -> str:
    m = r["metrics"]
    L = [f"# Turn-Taking Conduct Evaluation report ({r['protocol']})", "",
         f"Agent: {r['agent']}"]
    for k, v in (r.get("meta") or {}).items():
        L.append(f"{k.replace('_', ' ').capitalize()}: {v}")
    L += ["", f"**Overall score: {r['overall_score']:g} / 100. Verdict: {r['verdict']}** "
              f"(pass rule: {r['pass_rule']}).", ""]
    if r["critical_failures"]:
        L.append("Critical failures: " + "; ".join(r["critical_failures"]) + ".")
    else:
        L.append("No critical check failed.")
    L += ["", "## Scores by behavior", "", "| Behavior | Score | Weight | Cases passed |", "|---|---|---|---|"]
    for b in r["behaviors"].values():
        L.append(f"| {b['name']} | {_fmt(b['score'], '')} | {b['weight']:g} | {b['cases_passed']} of {b['cases']} |")
    rc = m["replay_correctness"]
    L += ["", "## Key measures", "",
          f"- Interruptions (agent speech into an unfinished user turn, not counting scripted stimulus): "
          f"{m['interruption_count']}" + ("" if not m["interruptions"] else " (" + "; ".join(
              f"{i['case']} at {i['t']:g} s" for i in m["interruptions"]) + ")") + ".",
          f"- Replay correctness: {rc['passed']} of {rc['total']} replay checks passed.",
          f"- Cases passed: {m['cases_passed']} of {m['cases']}.", "",
          "## Held-result delivery timing", "",
          "| Case | Priority | Landed | Landed mid-turn | Delivered | As | Pause at delivery | After turn end |",
          "|---|---|---|---|---|---|---|---|"]
    for t in m["held_result_timing"]:
        L.append(f"| {t['case']} | {t['priority']} | {_fmt(t['landed_s'])} | {'yes' if t['landed_mid_turn'] else 'no'} | "
                 f"{_fmt(t['delivered_s'])} | {t['delivered_as'] or 'not delivered'} | {_fmt(t['pause_at_delivery_s'])} | "
                 f"{_fmt(t['after_turn_end_s'])} |")
    L += ["", "## Test cases", ""]
    for c in r["cases"]:
        L.append(f"### {c['id']} {c['title']}: {'PASS' if c['passed'] else 'FAIL'}")
        L.append(f"Rule traced: {c['rule']}. Severity: {c['severity']}.")
        L.append("")
        for ch in c["checks"]:
            L.append(f"- {'PASS' if ch['passed'] else 'FAIL'} ({ch['severity']}) {ch['check']}: {ch['detail']}.")
        L.append("")
    return "\n".join(L)


def write_markdown(report: dict, path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(to_markdown(report) + "\n", encoding="utf-8")
    return p
