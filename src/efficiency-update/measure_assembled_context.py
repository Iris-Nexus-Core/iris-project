#!/usr/bin/env python3
"""Offline assembled-context baseline for the 17 November 2026 efficiency-update job.

Purpose: count the characters (and a local token estimate) of every prompt that
ModelBrain.build_messages (and the Iris configuration's IrisBrain, which prepends
the call-start bundle) would send during the scripted ten-turn gate, without
making any network or paid model call.

This script lives only in jobs/efficiency-update/. It imports base-agent-beta and
iris-integration read-only, writes only under this job folder, and does not
edit production files, ai-memory, the PC, or OneDrive.

Token estimate: ceil(character_count / 4). This is not a vendor tokenizer and
is not a billing number. The 1:18 PM MST paid Iris ten-turn gate
(reviews/ten_turn_iris_live_2026-11-17-1318.txt) and the 1:13 PM MST paid base
gate (reviews/ten_turn_live_2026-11-17-1313.txt) remain the paid calibration
points; their prompt-token totals can be compared with this estimate only
approximately, because the live Iris sources (especially HOT_START and the last
two SUMMARIES sections) can change after those runs.

Usage (from anywhere):
  python3 -B /workspace/iris/jobs/efficiency-update/measure_assembled_context.py
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
JOBS = HERE.parent
BASE_PKG = JOBS.parent / "branches" / "base-agent-beta"
IRIS_PKG = JOBS / "iris-integration"
STAMP = datetime.now().strftime("%Y-%m-%d-%H%M")
OUT_DIR = HERE / "baselines"

sys.path.insert(0, str(BASE_PKG))
from base_agent_beta.loop import Agent, Turn  # noqa: E402
from base_agent_beta.model import FaultInjector, ModelBrain  # noqa: E402
from base_agent_beta.tools import MEMORY_TOOLS  # noqa: E402

_spec = importlib.util.spec_from_file_location("base_ten_turn", BASE_PKG / "scripts" / "ten_turn_session.py")
base_tt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base_tt)

_ispec = importlib.util.spec_from_file_location("iris_ten_turn", IRIS_PKG / "scripts" / "ten_turn_iris.py")
iris_tt = importlib.util.module_from_spec(_ispec)
_ispec.loader.exec_module(iris_tt)


def est_tokens(n_chars: int) -> int:
    """Local estimate only: ceil(chars / 4). Not a tokenizer and not a bill."""
    return 0 if n_chars <= 0 else (n_chars + 3) // 4


def sha256_file(p: Path) -> str | None:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def message_record(messages: list[dict]) -> dict:
    roles = []
    total = 0
    for i, m in enumerate(messages):
        content = m.get("content") or ""
        n = len(content)
        total += n
        rec = {"index": i, "role": m.get("role"), "chars": n, "est_tokens_chars_over_4": est_tokens(n),
               "sha256": hashlib.sha256(content.encode()).hexdigest()}
        # Classify well-known prefixes without storing the prompt body.
        if content.startswith("IRIS SESSION-START CONTEXT"):
            rec["kind"] = "iris_stable_pack"
        elif content.startswith("IRIS ROTATING CONTEXT"):
            rec["kind"] = "iris_rotating_pack"
        elif content.startswith("JOB BRIEF:"):
            rec["kind"] = "iris_job_brief"
        elif (m.get("role") == "system") and content.startswith("You are the brain of a general conversational agent"):
            rec["kind"] = "base_system"
        elif m.get("role") == "user":
            rec["kind"] = "base_user_context_and_tail"
            rec["has_session_start_notes"] = "Session-start notes:" in content
            rec["has_earlier_sessions"] = "Earlier sessions:" in content
            rec["has_topic_hits"] = "Topics from earlier sessions that match this turn:" in content
            rec["has_recent_conversation"] = "Recent conversation:" in content
            rec["has_tool_results"] = "Tool results this turn:" in content
            rec["has_current_thread"] = "Current thread:" in content
        else:
            rec["kind"] = "other"
        roles.append(rec)
    return {
        "n_messages": len(messages),
        "assembled_chars": total,
        "est_tokens_chars_over_4": est_tokens(total),
        "messages": roles,
    }


class MeasuringBrain(ModelBrain):
    """ModelBrain that records build_messages sizes and never stores prompt text."""

    def __init__(self, *a, records: list | None = None, **kw):
        super().__init__(*a, **kw)
        self.probe_records = records if records is not None else []
        self._turn_no = 0
        self._decide_in_turn = 0

    def build_messages(self, turn, ctx):
        msgs = super().build_messages(turn, ctx)
        rec = message_record(msgs)
        rec.update({
            "turn_no": self._turn_no,
            "decide_in_turn": self._decide_in_turn,
            "user_text": turn.text,
            "n_tool_results": len(ctx.get("tool_results") or []),
            "session_context_chars": len(str(ctx.get("memory") or "")),
            "prior_recap_lines": len(ctx.get("prior_recap") or []),
            "n_recent_records": len(ctx.get("recent") or []),
            "n_topic_hits": len(ctx.get("topic_hits") or []),
            "thread_present": bool(ctx.get("thread")),
        })
        self.probe_records.append(rec)
        return msgs


class MeasuringIrisBrain(iris_tt.IrisBrain):
    """IrisBrain that records build_messages sizes. It does not inherit MeasuringBrain,
    because IrisBrain.build_messages calls super().build_messages, and that super would
    otherwise hit MeasuringBrain.build_messages and record the base messages a second
    time without the Iris bundle."""

    def __init__(self, *a, records: list | None = None, **kw):
        super().__init__(*a, **kw)
        self.probe_records = records if records is not None else []
        self._turn_no = 0
        self._decide_in_turn = 0

    def build_messages(self, turn, ctx):
        msgs = super().build_messages(turn, ctx)
        rec = message_record(msgs)
        rec.update({
            "turn_no": self._turn_no,
            "decide_in_turn": self._decide_in_turn,
            "user_text": turn.text,
            "n_tool_results": len(ctx.get("tool_results") or []),
            "session_context_chars": len(str(ctx.get("memory") or "")),
            "prior_recap_lines": len(ctx.get("prior_recap") or []),
            "n_recent_records": len(ctx.get("recent") or []),
            "n_topic_hits": len(ctx.get("topic_hits") or []),
            "thread_present": bool(ctx.get("thread")),
            "iris_bundle_chars": len(self.iris_text or ""),
        })
        self.probe_records.append(rec)
        return msgs


def run_base(records: list) -> dict:
    cfg = {"enabled": True, "name": "fake-scripted-model"}
    state = {"turn": 0}
    inner = base_tt.fake_transport(state)
    injector = FaultInjector(inner)
    brain = MeasuringBrain(cfg, transport=injector, env={"XAI_API_KEY": "fake-key-for-the-script"}, records=records)
    summary = {}
    with tempfile.TemporaryDirectory(prefix="efficiency-base-probe-") as base:
        agent = Agent(base, "review", cfg={"model": cfg, "tools": base_tt.TOOLS}, brain=brain)
        seed_id = base_tt.seed(agent)
        outcomes = []
        orig_decide = agent.decide

        def counted_decide(turn, tool_results, _orig=orig_decide, _brain=brain):
            _brain._decide_in_turn += 1
            return _orig(turn, tool_results)

        agent.decide = counted_decide
        for i, text in enumerate(base_tt.TURNS, 1):
            state["turn"] = i
            injector.turn = i
            brain._turn_no = i
            brain._decide_in_turn = 0
            o = agent.handle(Turn(text))
            outcomes.append({"turn": i, "status": o.status, "verified": o.verified, "tool_calls": o.tool_calls})
        calls = [r for r in agent.events.records() if r["action"] == "model_call"]
        startup = agent.store.read_text("memory/session_start.md") or ""
        summary = {
            "seed_id": seed_id,
            "seed_in_startup": base_tt.SEED_NOTE in startup,
            "startup_chars": len(startup),
            "outcomes": outcomes,
            "paid_equivalent_ok_calls": sum(1 for c in calls if not c.get("injected") and c.get("ok")),
            "injected": [c["outcome"] for c in calls if c.get("injected")],
            "claim_miss": sum(1 for r in agent.conduct.log.records() if r["action"] == "claim_miss"),
            "claim_backed": sum(1 for r in agent.conduct.log.records() if r["action"] == "claim_backed"),
            "memory_tools": [(r["tool"], r["status"]) for r in agent.turns.records()
                             if r["action"] == "tool_result" and r.get("tool") in MEMORY_TOOLS],
            "chains": {n: log.verify()[0] for n, log in (("turns", agent.turns), ("events", agent.events),
                                                         ("conduct", agent.conduct.log),
                                                         ("memory", agent.memory.log))},
            "closed": agent.session is None,
            "prompt_cap_chars": int(brain.cfg["prompt_cap"]),
            "recent_lines": int(brain.cfg["recent_lines"]),
        }
    return summary


def run_iris(records: list, pack="conversation", full_pack_only_on_first_decide=False,
             omit_identity_on_work=False, task_brief=None) -> dict:
    cfg = {"enabled": True, "name": "fake-scripted-model"}
    state = {"turn": 0}
    inner = base_tt.fake_transport(state)
    injector = FaultInjector(inner)
    sources = iris_tt.SOURCES
    watch = iris_tt.WATCH_ONLY
    live_paths = [p for _, p in sources] + list(watch)
    sha_before = {str(p): sha256_file(p) for p in live_paths}
    source_sizes = {label: (str(p), p.stat().st_size if p.exists() else None, sha256_file(p))
                    for label, p in sources}
    summary = {"source_sizes_at_run": {k: {"path": v[0], "bytes": v[1], "sha256": v[2]} for k, v in source_sizes.items()}}
    with tempfile.TemporaryDirectory(prefix="efficiency-iris-probe-") as tmp:
        sandbox = Path(tmp) / "iris-readonly-copies"
        manifest = iris_tt.snapshot(sources, sandbox)
        bundle = iris_tt.build_bundle(manifest, iris_tt.DEFAULT_IRIS_CAP)
        brain = MeasuringIrisBrain(bundle.get("text") or "", cfg, transport=injector,
                                   env={"XAI_API_KEY": "fake-key-for-the-script"}, records=records,
                                   stable_text=bundle.get("stable_text") or "",
                                   rotating_text=bundle.get("rotating_text") or "",
                                   pack=pack, full_pack_only_on_first_decide=full_pack_only_on_first_decide,
                                   omit_identity_on_work=omit_identity_on_work, task_brief=task_brief)
        agent = Agent(str(Path(tmp) / "agent"), "review", cfg={"model": cfg, "tools": base_tt.TOOLS}, brain=brain)
        seed_id = base_tt.seed(agent)
        outcomes = []
        orig_decide = agent.decide

        def counted_decide(turn, tool_results, _orig=orig_decide, _brain=brain):
            _brain._decide_in_turn += 1
            return _orig(turn, tool_results)

        agent.decide = counted_decide
        for i, text in enumerate(base_tt.TURNS, 1):
            state["turn"] = i
            injector.turn = i
            brain._turn_no = i
            brain._decide_in_turn = 0
            o = agent.handle(Turn(text))
            outcomes.append({"turn": i, "status": o.status, "verified": o.verified, "tool_calls": o.tool_calls})
        calls = [r for r in agent.events.records() if r["action"] == "model_call"]
        startup = agent.store.read_text("memory/session_start.md") or ""
        sha_after = {str(p): sha256_file(p) for p in live_paths}
        changed = [p for p in live_paths if sha_before[str(p)] != sha_after[str(p)]]
        summary.update({
            "seed_id": seed_id,
            "seed_in_startup": base_tt.SEED_NOTE in startup,
            "startup_chars": len(startup),
            "outcomes": outcomes,
            "paid_equivalent_ok_calls": sum(1 for c in calls if not c.get("injected") and c.get("ok")),
            "injected": [c["outcome"] for c in calls if c.get("injected")],
            "claim_miss": sum(1 for r in agent.conduct.log.records() if r["action"] == "claim_miss"),
            "claim_backed": sum(1 for r in agent.conduct.log.records() if r["action"] == "claim_backed"),
            "memory_tools": [(r["tool"], r["status"]) for r in agent.turns.records()
                             if r["action"] == "tool_result" and r.get("tool") in MEMORY_TOOLS],
            "chains": {n: log.verify()[0] for n, log in (("turns", agent.turns), ("events", agent.events),
                                                         ("conduct", agent.conduct.log),
                                                         ("memory", agent.memory.log))},
            "closed": agent.session is None,
            "prompt_cap_chars": int(brain.cfg["prompt_cap"]),
            "recent_lines": int(brain.cfg["recent_lines"]),
            "bundle": {k: v for k, v in bundle.items() if k not in ("text", "stable_text", "rotating_text")},
            "bundle_sha256": hashlib.sha256(bundle["text"].encode()).hexdigest(),
            "live_sources_unchanged": not changed,
            "live_sources_changed": [str(p) for p in changed],
            "flags": {"pack": pack, "full_pack_only_on_first_decide": bool(full_pack_only_on_first_decide),
                      "omit_identity_on_work": bool(omit_identity_on_work), "task_brief": bool(task_brief)},
            "stable_sha256": hashlib.sha256((bundle.get("stable_text") or "").encode()).hexdigest(),
            "rotating_sha256": hashlib.sha256((bundle.get("rotating_text") or "").encode()).hexdigest(),
        })
    return summary


def _prefix_stability(records: list) -> dict:
    """Whether the first iris_stable_pack (or first system message) is byte-identical
    across decides that included it. Hashes only; no prompt body is stored."""
    shas, sizes = [], []
    for r in records:
        for m in r.get("messages") or []:
            if m.get("kind") == "iris_stable_pack":
                shas.append(m.get("sha256"))
                sizes.append(m.get("chars"))
                break
    present = len(shas)
    unique = sorted(set(shas))
    return {
        "decides_with_stable_pack": present,
        "decides_total": len(records),
        "stable_pack_chars": sizes,
        "stable_prefix_sha256_unique": unique,
        "stable_prefix_byte_identical": present > 0 and len(unique) == 1,
    }


def stats(records: list) -> dict:
    if not records:
        return {}
    chars = [r["assembled_chars"] for r in records]
    # Injected fault turns never reach build_messages for a failed first decide
    # if the fault is raised in complete() after build_messages. Check: FaultInjector
    # wraps transport, so build_messages still runs, then complete raises. Those
    # assembled prompts are real (they would have been sent) except the injector
    # prevents the HTTP call. We report both "all decide steps that built a
    # prompt" and "prompts that would have been paid" (not injected).
    return {
        "n_built_prompts": len(records),
        "min_chars": min(chars),
        "median_chars": sorted(chars)[len(chars) // 2],
        "mean_chars": int(round(sum(chars) / len(chars))),
        "max_chars": max(chars),
        "sum_chars": sum(chars),
        "min_est_tokens": est_tokens(min(chars)),
        "median_est_tokens": est_tokens(sorted(chars)[len(chars) // 2]),
        "mean_est_tokens": est_tokens(int(round(sum(chars) / len(chars)))),
        "max_est_tokens": est_tokens(max(chars)),
        "sum_est_tokens": est_tokens(sum(chars)),
        "first_turn_chars": next((r["assembled_chars"] for r in records if r["turn_no"] == 1), None),
        "last_built_chars": records[-1]["assembled_chars"],
        "prefix_stability": _prefix_stability(records),
        "by_turn": [
            {
                "turn_no": r["turn_no"],
                "decide_in_turn": r["decide_in_turn"],
                "user_text": r["user_text"],
                "n_tool_results": r["n_tool_results"],
                "assembled_chars": r["assembled_chars"],
                "est_tokens_chars_over_4": r["est_tokens_chars_over_4"],
                "session_context_chars": r["session_context_chars"],
                "iris_bundle_chars": r.get("iris_bundle_chars"),
                "messages": [{"kind": m["kind"], "role": m["role"], "chars": m["chars"],
                              "est_tokens_chars_over_4": m["est_tokens_chars_over_4"],
                              "sha256": m.get("sha256")}
                             for m in r["messages"]],
            }
            for r in records
        ],
    }


def _size_lines(label, st, run=None):
    ps = st.get("prefix_stability") or {}
    lines = [
        f"- Built prompts: {st['n_built_prompts']}.",
        f"- Assembled characters per prompt: min {st['min_chars']:,}, median {st['median_chars']:,}, "
        f"mean {st['mean_chars']:,}, max {st['max_chars']:,}, sum {st['sum_chars']:,}.",
        f"- Estimated tokens (chars/4) per prompt: min {st['min_est_tokens']:,}, median {st['median_est_tokens']:,}, "
        f"mean {st['mean_est_tokens']:,}, max {st['max_est_tokens']:,}, sum {st['sum_est_tokens']:,}.",
        f"- First-turn assembled characters: {st['first_turn_chars']:,}. Last built prompt: {st['last_built_chars']:,}.",
        f"- Prefix stability (stable pack sha256 identical when present): "
        f"{ps.get('stable_prefix_byte_identical')}; "
        f"present on {ps.get('decides_with_stable_pack')} of {ps.get('decides_total')} decides.",
    ]
    if run:
        lines.append(
            f"- Gate checks: seed in startup {run['seed_in_startup']}; claim_miss {run['claim_miss']}; "
            f"claim_backed {run['claim_backed']}; session closed {run['closed']}; "
            f"chains {run['chains']}; injected faults {run['injected']}; "
            f"live sources unchanged {run.get('live_sources_unchanged')}."
        )
        if run.get("bundle"):
            b = run["bundle"]
            lines.append(
                f"- Bundle characters: {b.get('chars', 0):,} "
                f"(stable {b.get('stable_chars', 0):,}, rotating {b.get('rotating_chars', 0):,})."
            )
        if run.get("flags"):
            lines.append(f"- Flags: {run['flags']}.")
    return lines


def to_markdown(payload: dict) -> str:
    b = payload["base"]["stats"]
    lines = [
        f"# Assembled-context {'after-implementation probe' if payload.get('kind') == 'after' else 'baseline'} "
        f"— {payload['started_mst']} MST",
        "",
        "Purpose: record how large a prompt the ten-turn script assembles, offline, with the "
        "fake scripted model. No paid call was made. Token estimate: `ceil(characters / 4)`, "
        "not a vendor tokenizer and not a billing figure.",
        "",
        f"Script: `{payload['script']}`.",
        f"base-agent-beta version recorded in the package: `{payload['base_version']}`.",
        f"Kind: {payload.get('kind') or 'baseline'}.",
        "",
        "## Base agent (no Iris packs; job budget off, default)",
        "",
    ]
    lines += _size_lines("base", b, payload["base"]["run"])
    lines += [
        "",
        "Paid calibration (not re-run here): `reviews/ten_turn_live_2026-11-17-1313.txt` reported "
        "10 paid calls, 10,118 prompt tokens, 618 completion tokens, 13,733 total tokens.",
        "",
    ]
    # Prefer the multi-run map; fall back to a single iris key.
    iris_runs = payload.get("iris_runs") or {"iris": payload["iris"]}
    before = payload.get("compared_to_1345")
    if before:
        lines += ["## Comparison with the 1:45 PM MST pre-change baseline", "",
                  "The 1:45 PM probe used a single combined Iris system message. This after-run "
                  "splits that context into a stable pack and a rotating pack, so a small increase "
                  "from extra headers is expected when flags are off. Source files (HOT_START, "
                  "SUMMARIES) may also have changed since 1:45 PM; bundle hashes are recorded.",
                  ""]
        off = iris_runs.get("flags_off") or {}
        st = (off.get("stats") or {})
        lines.append(
            f"- Flags off, after median assembled chars: {st.get('median_chars')}; "
            f"1:45 PM median: {before.get('iris_median_chars')} "
            f"(delta {st.get('median_chars', 0) - before.get('iris_median_chars', 0):+,})."
        )
        lines.append(
            f"- Flags off, after sum of 12 built prompts: {st.get('sum_chars')}; "
            f"1:45 PM sum: {before.get('iris_sum_chars')} "
            f"(delta {st.get('sum_chars', 0) - before.get('iris_sum_chars', 0):+,})."
        )
        lines.append(
            f"- Base median after: {b.get('median_chars')}; 1:45 PM base median: "
            f"{before.get('base_median_chars')} "
            f"(delta {b.get('median_chars', 0) - before.get('base_median_chars', 0):+,})."
        )
        lines.append("")
    for key, block in iris_runs.items():
        st, run = block["stats"], block["run"]
        title = {
            "flags_off": "Iris configuration, flags off (default; full pack every decide step)",
            "full_pack_only_on_first_decide": "Iris configuration, full_pack_only_on_first_decide ON",
            "work_pack_identity_kept": "Iris configuration, pack=work, omit_identity_on_work OFF",
            "work_pack_omit_identity": "Iris configuration, pack=work, omit_identity_on_work ON",
        }.get(key, f"Iris configuration ({key})")
        lines += [f"## {title}", ""] + _size_lines(key, st, run) + [""]
        lines += [f"### Per-decide-step sizes ({key})", "",
                  "| Turn | Decide | User | Tool results | Assembled chars | Est. tokens (chars/4) | Messages |",
                  "|---:|---:|---|---:|---:|---:|---|"]
        for r in st["by_turn"]:
            kinds = ", ".join(f"{m['kind']}:{m['chars']}" for m in r["messages"])
            lines.append(
                f"| {r['turn_no']} | {r['decide_in_turn']} | {r['user_text']} | {r['n_tool_results']} | "
                f"{r['assembled_chars']:,} | {r['est_tokens_chars_over_4']:,} | {kinds} |"
            )
        lines.append("")
    lines += [
        "## Base per-decide-step sizes",
        "",
        "| Turn | Decide | User | Tool results in context | Assembled chars | Est. tokens (chars/4) |",
        "|---:|---:|---|---:|---:|---:|",
    ]
    for r in b["by_turn"]:
        lines.append(f"| {r['turn_no']} | {r['decide_in_turn']} | {r['user_text']} | {r['n_tool_results']} | "
                     f"{r['assembled_chars']:,} | {r['est_tokens_chars_over_4']:,} |")
    lines += ["", "No prompt body is stored in this report or in the companion JSON."]
    return "\n".join(lines) + "\n"


def main() -> None:
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    from base_agent_beta import __version__
    base_records: list = []
    base_run = run_base(base_records)
    iris_specs = [
        ("flags_off", dict(pack="conversation", full_pack_only_on_first_decide=False,
                           omit_identity_on_work=False)),
        ("full_pack_only_on_first_decide", dict(pack="conversation",
                                                full_pack_only_on_first_decide=True,
                                                omit_identity_on_work=False)),
        ("work_pack_identity_kept", dict(pack="work", full_pack_only_on_first_decide=False,
                                         omit_identity_on_work=False,
                                         task_brief="finish the kitchen invoice check")),
        ("work_pack_omit_identity", dict(pack="work", full_pack_only_on_first_decide=False,
                                         omit_identity_on_work=True,
                                         task_brief="finish the kitchen invoice check")),
    ]
    iris_runs = {}
    for key, kw in iris_specs:
        recs = []
        run = run_iris(recs, **kw)
        iris_runs[key] = {"run": run, "stats": stats(recs)}
    before_path = OUT_DIR / "assembled_context_baseline_2026-11-17-1345.json"
    compared = None
    if before_path.exists():
        prev = json.loads(before_path.read_text(encoding="utf-8"))
        compared = {
            "path": str(before_path),
            "started_mst": prev.get("started_mst"),
            "base_median_chars": prev["base"]["stats"]["median_chars"],
            "base_sum_chars": prev["base"]["stats"]["sum_chars"],
            "iris_median_chars": prev["iris"]["stats"]["median_chars"],
            "iris_sum_chars": prev["iris"]["stats"]["sum_chars"],
            "iris_first_turn_chars": prev["iris"]["stats"]["first_turn_chars"],
        }
    payload = {
        "started_mst": started,
        "kind": "after",
        "script": str(Path(__file__).resolve()),
        "base_version": __version__,
        "token_estimate": "ceil(characters / 4); not a vendor tokenizer; not a bill",
        "paid_calls_made": 0,
        "compared_to_1345": compared,
        "base": {"run": base_run, "stats": stats(base_records)},
        "iris_runs": iris_runs,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = OUT_DIR / f"assembled_context_after_{STAMP}.json"
    md_path = OUT_DIR / f"assembled_context_after_{STAMP}.md"
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    md_path.write_text(to_markdown(payload), encoding="utf-8")
    print(f"wrote {json_path}")
    print(f"wrote {md_path}")
    print(to_markdown(payload))


if __name__ == "__main__":
    main()
