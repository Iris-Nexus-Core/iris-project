#!/usr/bin/env python3
"""Interruption-trait pass condition (box side).

Build item 2 of the agreed sequence (Drayden, 2026-11-16 ~6:17 PM MST,
call c8c677d9; approved to build 9:54 PM MST, call 5cad5762).

The four hardening requirements, from jobs/base-agent/BUILD_NOTES.md:

1. An interruption is a mute, a side topic, or a result coming in from
   Iris's side. Long mutes are a separate category.
2. The five passing interruptions must be in a row; any miss resets
   that streak to 0.
3. "Restored the thread" is judged by the log plus Drayden's yes, not
   by Iris's own report. Iris's self-report alone stays pending, never
   a pass.
4. Long mutes have their own streak and do not count toward the main
   streak. A miss on one streak does not reset the other. Most recovery
   misses so far clustered on long mutes; mixing them in would keep
   wiping (or inflating) the main count.

Subcommands:
  record   log an interruption attempt (status stays pending)
  confirm  record Drayden's verbatim yes; becomes a pass only if log
           evidence is also complete
  miss     record or mark a miss (resets the matching streak)
  status   print both streaks, pending items, and original conditions
  seed     write the documented 6:13 PM MST reset miss (refuses if the
           ledger already has attempts, unless --force)

Paths can be overridden for tests:
  INTERRUPTION_PASS_LEDGER, INTERRUPTION_PASS_STATUS,
  INTERRUPTION_PASS_LONG_MUTE_S (default 60),
  INTERRUPTION_PASS_TARGET (default 5).
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

# Anti-interruption scaffold master switch (anti_interruption_scaffold.enabled).
try:
    import scaffold_toggle  # noqa: E402
except ImportError:  # run from another folder
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import scaffold_toggle  # noqa: E402

TZ = ZoneInfo("America/Phoenix")
SCHEMA = "interruption_pass/1"
TYPES = ("mute", "side_topic", "iris_result", "long_mute")
MAIN_TYPES = ("mute", "side_topic", "iris_result")
STATUSES = ("pending", "pass", "miss")
DEFAULT_LONG_MUTE_S = 60.0
DEFAULT_TARGET = 5

MEMORY = Path(f"{PROJECT_ROOT}/ai-memory")
LEDGER_DEFAULT = MEMORY / "interruption_pass_ledger.jsonl"
STATUS_MD_DEFAULT = MEMORY / "interruption_pass_status.md"

# Documented seed: the miss that reset the count. Fields are taken from
# the Wins and Misses log, where_we_are.md, and the call-06 turns sidecar.
# Earlier "clean recoveries" are not seeded as passes: they were Iris's
# own report (6:16:03 PM) and, under requirement 3, that is never a pass.
SEED_MISS = {
    "schema": SCHEMA,
    "id": "IP-20261116-001",
    "kind": "attempt",
    "status": "miss",
    "type": "iris_result",
    "call_id": "c8c677d9",
    "start_time": "2026-11-16 6:13:13 PM MST",
    "end_time": "2026-11-16 6:13:51 PM MST",
    "start_turn": 219,
    "return_turn": 227,
    "thought_in_flight": None,
    "seed": True,
    "reason": (
        "Unprompted finished result (portable copy) raised in the middle "
        "of open question six, item five; the return restored the list "
        "position (item six, boundary one) instead of the open point "
        "(item five, the stall rule)."
    ),
    "notes": (
        "Seeded as the current-state reset. where_we_are.md: "
        "'Interruption count starts over: miss 6:13 (unprompted update, "
        "wrong return).' Wins and Misses log, 6:13:13–6:13:51 PM MST, "
        "call c8c677d9. Turn indices 219 (Bot: 'while we were on that') "
        "and 227 (Bot: 'Back to six. Number six is boundary one...') are "
        "from ai-memory/transcripts/incoming/sidecars/"
        "call-2026-11-16-06.turns.jsonl. Historical pre-reset attempts, "
        "including the 'two clean recoveries' Iris summarized at "
        "6:16:03 PM, are not imported: the count was reset, and those "
        "recoveries have no recorded Drayden yes under the hardened rule."
    ),
    "log_sources": [
        "research/wins-misses/Wins_and_Misses_Log.md "
        "(2026-11-16, 6:13:13–6:13:51 PM MST, voice call c8c677d9)",
        "ai-memory/hot/where_we_are.md "
        "(Interruption count starts over: miss 6:13)",
        "deliverables/Iris_Self_Improvement_Framework_FINAL_DRAFT_2026-11-16.md "
        "(Where the count stands)",
        "ai-memory/transcripts/incoming/sidecars/call-2026-11-16-06.turns.jsonl "
        "(indices 219 and 227)",
    ],
}


def paths() -> dict[str, Path]:
    return {
        "ledger": Path(os.environ.get("INTERRUPTION_PASS_LEDGER", str(LEDGER_DEFAULT))),
        "status_md": Path(os.environ.get("INTERRUPTION_PASS_STATUS", str(STATUS_MD_DEFAULT))),
    }


def long_mute_threshold(override: float | None = None) -> float:
    if override is not None:
        return float(override)
    raw = os.environ.get("INTERRUPTION_PASS_LONG_MUTE_S")
    if raw:
        return float(raw)
    return DEFAULT_LONG_MUTE_S


def target_n() -> int:
    raw = os.environ.get("INTERRUPTION_PASS_TARGET")
    if raw:
        return int(raw)
    return DEFAULT_TARGET


def now_label() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d %-I:%M:%S %p MST")


def now_stamp() -> str:
    return datetime.now(TZ).strftime("%Y%m%d")


def load_entries(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        rec = json.loads(line)
        if rec.get("kind") == "attempt" or rec.get("status") in STATUSES:
            rows.append(rec)
    return rows


def save_entries(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    path.write_text(text, encoding="utf-8")


def get_entry(rows: list[dict[str, Any]], eid: str) -> dict[str, Any] | None:
    for row in rows:
        if row.get("id") == eid:
            return row
    return None


def next_id(rows: list[dict[str, Any]]) -> str:
    n = 1
    prefix = f"IP-{now_stamp()}-"
    for row in rows:
        rid = str(row.get("id") or "")
        if rid.startswith(prefix):
            try:
                n = max(n, int(rid[len(prefix):]) + 1)
            except ValueError:
                pass
    return f"{prefix}{n:03d}"


def present(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    return True


def log_evidence_complete(row: dict[str, Any]) -> bool:
    return all(
        present(row.get(k))
        for k in ("call_id", "start_time", "end_time", "start_turn", "return_turn")
    )


def has_drayden_yes(row: dict[str, Any]) -> bool:
    yes = row.get("drayden_yes") or {}
    return bool(str(yes.get("quote") or "").strip()) and present(yes.get("time"))


def is_main(row: dict[str, Any]) -> bool:
    return row.get("type") in MAIN_TYPES


def is_long(row: dict[str, Any]) -> bool:
    return row.get("type") == "long_mute"


def compute_streaks(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Derive both streaks from the ledger. Passes add one; a miss
    resets only the streak that miss belongs to."""
    main = 0
    longm = 0
    main_passes: list[dict[str, Any]] = []
    long_passes: list[dict[str, Any]] = []
    pending = []
    for row in rows:
        status = row.get("status")
        if status == "pending":
            pending.append(row)
            continue
        if status == "pass":
            if is_long(row):
                longm += 1
                long_passes.append(row)
            elif is_main(row):
                main += 1
                main_passes.append(row)
            continue
        if status == "miss":
            if is_long(row):
                longm = 0
                long_passes = []
            elif is_main(row):
                main = 0
                main_passes = []
    target = target_n()
    main_calls = []
    for row in main_passes:
        cid = row.get("call_id")
        if cid and cid not in main_calls:
            main_calls.append(cid)
    long_calls = []
    for row in long_passes:
        cid = row.get("call_id")
        if cid and cid not in long_calls:
            long_calls.append(cid)
    main_thought = any(row.get("thought_in_flight") is True for row in main_passes)
    long_thought = any(row.get("thought_in_flight") is True for row in long_passes)
    hardening_main = main >= target
    hardening_long = longm >= target
    # Original framework pass condition, reported but not required to
    # start the streak: five cases, two separate calls, at least one
    # while a thought was in flight. A pass still also needs the log
    # plus Drayden's yes (already true of every pass event).
    original_main = hardening_main and len(main_calls) >= 2 and main_thought
    original_long = hardening_long and len(long_calls) >= 2 and long_thought
    return {
        "main_streak": main,
        "long_mute_streak": longm,
        "target": target,
        "main_target_met": hardening_main,
        "long_mute_target_met": hardening_long,
        "main_pass_ids": [r["id"] for r in main_passes],
        "long_mute_pass_ids": [r["id"] for r in long_passes],
        "main_calls": main_calls,
        "long_mute_calls": long_calls,
        "main_two_calls": len(main_calls) >= 2,
        "long_mute_two_calls": len(long_calls) >= 2,
        "main_thought_in_flight": main_thought,
        "long_mute_thought_in_flight": long_thought,
        "original_pass_condition_met": original_main,
        "original_long_mute_condition_met": original_long,
        "pending": [r["id"] for r in pending],
        "pending_count": len(pending),
        "attempts": len(rows),
    }


def parse_time(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=TZ)
        return value
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("Z", "+00:00")
    # ISO first, with or without microseconds, with or without a space.
    iso = text
    if iso.endswith(" MST") and "T" not in iso:
        iso = None  # fall through to the labeled form
    else:
        if iso.endswith(" MST"):
            iso = iso[: -len(" MST")].strip()
        try:
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=TZ)
            return dt
        except ValueError:
            pass
    raw = text
    if raw.endswith(" MST"):
        raw = raw[: -len(" MST")].strip()
    for fmt in (
        "%Y-%m-%d %I:%M:%S %p",
        "%Y-%m-%d %I:%M %p",
        "%m/%d/%Y %I:%M:%S %p",
    ):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=TZ)
        except ValueError:
            continue
    return None


def duration_s(start: Any, end: Any) -> float | None:
    a, b = parse_time(start), parse_time(end)
    if not a or not b:
        return None
    return (b - a).total_seconds()


def read_holds(path: Path) -> list[dict[str, Any]]:
    """Read a capture holds.jsonl without importing silence-threshold code."""
    if not path.exists():
        raise FileNotFoundError(str(path))
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        rec = json.loads(line)
        if isinstance(rec, dict) and rec.get("event"):
            events.append(rec)
    return events


def caller_hold_intervals(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Caller-side holds from hold_start/hold_end (track You) and
    mutual_silence_start/end with awaiting == caller."""
    out: list[dict[str, Any]] = []
    open_track: dict[str, dict[str, Any]] = {}
    open_mutual: dict[str, Any] | None = None
    for ev in events:
        name = ev.get("event")
        if name == "hold_start" and ev.get("track") in ("You", "caller"):
            open_track[str(ev.get("track"))] = ev
        elif name == "hold_end" and ev.get("track") in ("You", "caller"):
            start_ev = open_track.pop(str(ev.get("track")), None)
            start = ev.get("hold_start") or (start_ev or {}).get("t")
            end = ev.get("t")
            held = ev.get("held_s")
            if held is None:
                held = duration_s(start, end)
            out.append({
                "kind": "caller_hold",
                "start": start,
                "end": end,
                "held_s": held,
                "source_event": name,
            })
        elif name == "mutual_silence_start" and ev.get("awaiting") == "caller":
            open_mutual = ev
        elif name == "mutual_silence_end" and (ev.get("awaiting") == "caller" or open_mutual):
            if ev.get("awaiting") not in (None, "caller") and not open_mutual:
                continue
            start = ev.get("start") or ev.get("hold_start") or (open_mutual or {}).get("t")
            end = ev.get("t")
            held = ev.get("held_s")
            if held is None:
                held = duration_s(start, end)
            awaiting = ev.get("awaiting") or (open_mutual or {}).get("awaiting")
            if awaiting == "caller":
                out.append({
                    "kind": "mutual_caller_hold",
                    "start": start,
                    "end": end,
                    "held_s": held,
                    "source_event": name,
                })
            open_mutual = None
    # Open holds still in progress.
    for ev in open_track.values():
        out.append({
            "kind": "caller_hold_open",
            "start": ev.get("t"),
            "end": None,
            "held_s": ev.get("flagged_after_s"),
            "source_event": ev.get("event"),
        })
    if open_mutual is not None:
        out.append({
            "kind": "mutual_caller_hold_open",
            "start": open_mutual.get("t"),
            "end": None,
            "held_s": open_mutual.get("flagged_after_s"),
            "source_event": open_mutual.get("event"),
        })
    return out


def intervals_overlapping(
    intervals: list[dict[str, Any]], start: Any, end: Any
) -> list[dict[str, Any]]:
    a, b = parse_time(start), parse_time(end)
    if not a and not b:
        return list(intervals)
    matched = []
    for iv in intervals:
        s, e = parse_time(iv.get("start")), parse_time(iv.get("end"))
        if a and e and e < a:
            continue
        if b and s and s > b:
            continue
        matched.append(iv)
    return matched


def maybe_reclassify(
    typ: str,
    start_time: Any,
    end_time: Any,
    holds_summary: list[dict[str, Any]],
    threshold: float,
) -> tuple[str, str | None]:
    """Upgrade mute -> long_mute when duration or a caller hold meets the cap."""
    if typ != "mute":
        return typ, None
    held_values = [iv["held_s"] for iv in holds_summary if iv.get("held_s") is not None]
    window = duration_s(start_time, end_time)
    longest = max(held_values) if held_values else None
    candidate = longest if longest is not None else window
    if candidate is not None and candidate >= threshold:
        source = "holds.jsonl" if longest is not None and longest >= threshold else "start/end times"
        return "long_mute", (
            f"reclassified mute -> long_mute: {candidate:.1f}s "
            f">= {threshold:.1f}s threshold ({source})"
        )
    return typ, None


def attach_holds(row: dict[str, Any], holds_file: str | None, threshold: float) -> None:
    if not holds_file:
        return
    path = Path(holds_file)
    events = read_holds(path)
    intervals = caller_hold_intervals(events)
    matched = intervals_overlapping(intervals, row.get("start_time"), row.get("end_time"))
    row["holds_file"] = str(path)
    row["holds"] = matched
    typ, why = maybe_reclassify(
        row["type"], row.get("start_time"), row.get("end_time"), matched, threshold
    )
    if typ != row["type"]:
        row["type_original"] = row["type"]
        row["type"] = typ
        row["type_reason"] = why


def apply_time_reclassify(row: dict[str, Any], threshold: float) -> None:
    if row.get("holds"):
        return  # already considered
    typ, why = maybe_reclassify(
        row["type"], row.get("start_time"), row.get("end_time"), [], threshold
    )
    if typ != row["type"]:
        row["type_original"] = row["type"]
        row["type"] = typ
        row["type_reason"] = why


def finalize_evidence(row: dict[str, Any]) -> None:
    row["log_evidence_complete"] = log_evidence_complete(row)


def maybe_promote(row: dict[str, Any]) -> bool:
    """Promote pending -> pass only when log evidence and Drayden's yes are both present."""
    if row.get("status") != "pending":
        return False
    if log_evidence_complete(row) and has_drayden_yes(row):
        row["status"] = "pass"
        return True
    return False


def render_status_md(path: Path, rows: list[dict[str, Any]], summary: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Interruption-trait pass condition",
        "",
        f"Updated: {now_label()}",
        f"Ledger: `{paths()['ledger']}`",
        "",
        f"- Main streak (mute, side topic, iris result): "
        f"{summary['main_streak']} / {summary['target']}"
        + ("  — target met" if summary["main_target_met"] else ""),
        f"- Long-mute streak (separate case): "
        f"{summary['long_mute_streak']} / {summary['target']}"
        + ("  — target met" if summary["long_mute_target_met"] else ""),
        f"- Main streak call ids: {', '.join(summary['main_calls']) or '(none)'}",
        f"- Long-mute streak call ids: {', '.join(summary['long_mute_calls']) or '(none)'}",
        f"- Main streak spans two or more calls: {str(summary['main_two_calls']).lower()}",
        f"- Main streak includes a thought-in-flight case: "
        f"{str(summary['main_thought_in_flight']).lower()}",
        f"- Original framework pass condition (five in a row, two calls, "
        f"thought in flight): {str(summary['original_pass_condition_met']).lower()}",
        f"- Pending attempts (not passes): {summary['pending_count']}",
        "",
        "A pass requires log evidence (call id, start and end times, start "
        "and return turn ids) plus Drayden's verbatim yes and its timestamp. "
        "Iris's self-report alone stays pending.",
        "",
        "## Attempts",
        "",
    ]
    if not rows:
        lines.append("(none)")
    for row in rows:
        yes = row.get("drayden_yes") or {}
        yes_bit = (
            f"yes at {yes.get('time')}: {yes.get('quote')}"
            if has_drayden_yes(row)
            else "no Drayden yes"
        )
        ev = "log evidence complete" if row.get("log_evidence_complete") else "log evidence incomplete"
        lines.append(
            f"- `{row.get('id')}`  {row.get('status')}  {row.get('type')}  "
            f"call {row.get('call_id') or '?'}  "
            f"{row.get('start_time') or '?'}–{row.get('end_time') or '?'}  "
            f"turns {row.get('start_turn')}→{row.get('return_turn')}  "
            f"({ev}; {yes_bit})"
        )
        if row.get("reason"):
            lines.append(f"  - {row['reason']}")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def print_status(summary: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    print(f"interruption_pass status  ({now_label()})")
    print(f"ledger: {paths()['ledger']}")
    print(
        f"main streak:      {summary['main_streak']} / {summary['target']}"
        + ("  TARGET MET" if summary["main_target_met"] else "")
    )
    print(
        f"long-mute streak: {summary['long_mute_streak']} / {summary['target']}"
        + ("  TARGET MET" if summary["long_mute_target_met"] else "")
    )
    print(f"main calls:       {', '.join(summary['main_calls']) or '(none)'}")
    print(f"long-mute calls:  {', '.join(summary['long_mute_calls']) or '(none)'}")
    print(f"main two-or-more calls: {str(summary['main_two_calls']).lower()}")
    print(f"main thought-in-flight: {str(summary['main_thought_in_flight']).lower()}")
    print(
        "original pass condition (5 in a row, 2 calls, thought in flight): "
        f"{str(summary['original_pass_condition_met']).lower()}"
    )
    print(f"pending: {summary['pending_count']}"
          + (f" ({', '.join(summary['pending'])})" if summary["pending"] else ""))
    print(f"attempts recorded: {summary['attempts']}")
    if rows:
        print("events:")
        for row in rows:
            ev = "evidence=yes" if row.get("log_evidence_complete") else "evidence=no"
            yes = "yes=yes" if has_drayden_yes(row) else "yes=no"
            print(
                f"  {row.get('id')}  {row.get('status'):7}  {row.get('type')}  "
                f"call {row.get('call_id') or '?'}  {ev}  {yes}"
            )


def persist(rows: list[dict[str, Any]]) -> dict[str, Any]:
    p = paths()
    save_entries(p["ledger"], rows)
    summary = compute_streaks(rows)
    render_status_md(p["status_md"], rows, summary)
    return summary


def parse_bool(value: str | None) -> bool | None:
    if value is None:
        return None
    v = value.strip().lower()
    if v in ("1", "true", "yes", "y"):
        return True
    if v in ("0", "false", "no", "n"):
        return False
    raise ValueError(f"not a boolean: {value}")


def parse_turn(value: Any) -> Any:
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    return text


def cmd_record(args) -> int:
    typ = args.type
    if typ not in TYPES:
        print(f"ERROR: --type must be one of {', '.join(TYPES)}", file=sys.stderr)
        return 2
    p = paths()
    rows = load_entries(p["ledger"])
    eid = args.id or next_id(rows)
    if get_entry(rows, eid):
        print(f"ERROR: id {eid} already exists", file=sys.stderr)
        return 2
    threshold = long_mute_threshold(args.long_mute_s)
    row: dict[str, Any] = {
        "schema": SCHEMA,
        "id": eid,
        "kind": "attempt",
        "status": "pending",
        "type": typ,
        "call_id": args.call_id,
        "start_time": args.start_time,
        "end_time": args.end_time,
        "start_turn": parse_turn(args.start_turn),
        "return_turn": parse_turn(args.return_turn),
        "thought_in_flight": parse_bool(args.thought_in_flight) if args.thought_in_flight is not None else (
            True if args.thought_in_flight_flag else None
        ),
        "source": args.source or "iris",
        "reason": args.reason,
        "notes": args.notes,
        "log_sources": list(args.log_source or []),
        "recorded_at": now_label(),
        "long_mute_threshold_s": threshold,
        "drayden_yes": None,
        "history": [{"status": "pending", "at": now_label(), "via": "record"}],
    }
    try:
        attach_holds(row, args.holds_file, threshold)
    except FileNotFoundError as e:
        print(f"ERROR: holds file not found: {e}", file=sys.stderr)
        return 2
    apply_time_reclassify(row, threshold)
    finalize_evidence(row)
    # A self-report, even one that claims a pass, stays pending.
    maybe_promote(row)  # will not promote: no Drayden yes yet
    if row["status"] == "pass":
        # Defensive: record must never write a pass by itself.
        row["status"] = "pending"
        row["notes"] = (row.get("notes") or "") + " [blocked an attempted self-pass]"
    rows.append(row)
    summary = persist(rows)
    print(f"RECORDED {row['id']} as {row['status']} ({row['type']})")
    if row.get("type_reason"):
        print(row["type_reason"])
    if not row["log_evidence_complete"]:
        missing = [
            k for k in ("call_id", "start_time", "end_time", "start_turn", "return_turn")
            if not present(row.get(k))
        ]
        print(f"log evidence incomplete; missing: {', '.join(missing)}")
    print(f"main streak: {summary['main_streak']} / {summary['target']}")
    print(f"long-mute streak: {summary['long_mute_streak']} / {summary['target']}")
    return 0


def cmd_confirm(args) -> int:
    p = paths()
    rows = load_entries(p["ledger"])
    row = get_entry(rows, args.id)
    if not row:
        print(f"ERROR: no attempt {args.id}", file=sys.stderr)
        return 2
    if row.get("status") == "miss":
        print(f"REFUSED: {args.id} is already a miss and cannot become a pass.", file=sys.stderr)
        return 2
    if not (args.yes_quote or "").strip():
        print("ERROR: --yes-quote must be Drayden's verbatim yes", file=sys.stderr)
        return 2
    if not present(args.yes_time):
        print("ERROR: --yes-time is required", file=sys.stderr)
        return 2
    row["drayden_yes"] = {
        "quote": args.yes_quote.strip(),
        "time": args.yes_time,
        "call_id": args.call_id or row.get("call_id"),
        "recorded_at": now_label(),
    }
    # Optional evidence fill-in at confirm time, still from the log, not from Iris's report.
    if args.start_turn and not present(row.get("start_turn")):
        row["start_turn"] = parse_turn(args.start_turn)
    if args.return_turn and not present(row.get("return_turn")):
        row["return_turn"] = parse_turn(args.return_turn)
    if args.end_time and not present(row.get("end_time")):
        row["end_time"] = args.end_time
    if args.start_time and not present(row.get("start_time")):
        row["start_time"] = args.start_time
    finalize_evidence(row)
    promoted = maybe_promote(row)
    if row["status"] == "pass":
        via = "confirm (log evidence + Drayden yes)"
    else:
        via = "confirm (yes recorded; still pending, log evidence incomplete)"
    history = list(row.get("history") or [])
    history.append({"status": row["status"], "at": now_label(), "via": via})
    row["history"] = history
    summary = persist(rows)
    if promoted or row["status"] == "pass":
        print(f"CONFIRMED {row['id']} as pass ({row['type']})")
    else:
        missing = [
            k for k in ("call_id", "start_time", "end_time", "start_turn", "return_turn")
            if not present(row.get(k))
        ]
        print(
            f"YES RECORDED {row['id']} still pending; "
            f"log evidence incomplete (missing: {', '.join(missing) or 'unknown'}). "
            "This is not a pass."
        )
    print(f"main streak: {summary['main_streak']} / {summary['target']}"
          + ("  TARGET MET" if summary["main_target_met"] else ""))
    print(f"long-mute streak: {summary['long_mute_streak']} / {summary['target']}"
          + ("  TARGET MET" if summary["long_mute_target_met"] else ""))
    return 0


def cmd_miss(args) -> int:
    p = paths()
    rows = load_entries(p["ledger"])
    threshold = long_mute_threshold(args.long_mute_s)
    if args.id:
        row = get_entry(rows, args.id)
        if not row:
            print(f"ERROR: no attempt {args.id}", file=sys.stderr)
            return 2
        if row.get("status") == "miss":
            print(f"ALREADY a miss: {args.id}")
            return 0
        previous = row.get("status")
        row["status"] = "miss"
        if args.reason:
            row["reason"] = args.reason
        if args.type:
            if args.type not in TYPES:
                print(f"ERROR: --type must be one of {', '.join(TYPES)}", file=sys.stderr)
                return 2
            row["type"] = args.type
        history = list(row.get("history") or [])
        history.append({
            "status": "miss",
            "at": now_label(),
            "via": "miss",
            "previous": previous,
        })
        row["history"] = history
        finalize_evidence(row)
        summary = persist(rows)
        which = "long-mute" if is_long(row) else "main"
        print(f"MISS {row['id']} ({row['type']}); {which} streak reset to 0")
        print(f"main streak: {summary['main_streak']} / {summary['target']}")
        print(f"long-mute streak: {summary['long_mute_streak']} / {summary['target']}")
        return 0

    # Create a new miss event (used for a known failure, including the seed).
    typ = args.type
    if typ not in TYPES:
        print("ERROR: --type is required when creating a new miss "
              f"and must be one of {', '.join(TYPES)}", file=sys.stderr)
        return 2
    if not args.call_id or not args.start_time:
        print("ERROR: a new miss needs --call-id and --start-time", file=sys.stderr)
        return 2
    eid = args.new_id or next_id(rows)
    if get_entry(rows, eid):
        print(f"ERROR: id {eid} already exists", file=sys.stderr)
        return 2
    row = {
        "schema": SCHEMA,
        "id": eid,
        "kind": "attempt",
        "status": "miss",
        "type": typ,
        "call_id": args.call_id,
        "start_time": args.start_time,
        "end_time": args.end_time,
        "start_turn": parse_turn(args.start_turn),
        "return_turn": parse_turn(args.return_turn),
        "thought_in_flight": True if args.thought_in_flight_flag else None,
        "source": args.source or "log",
        "reason": args.reason,
        "notes": args.notes,
        "log_sources": list(args.log_source or []),
        "recorded_at": now_label(),
        "long_mute_threshold_s": threshold,
        "drayden_yes": None,
        "history": [{"status": "miss", "at": now_label(), "via": "miss"}],
    }
    try:
        attach_holds(row, args.holds_file, threshold)
    except FileNotFoundError as e:
        print(f"ERROR: holds file not found: {e}", file=sys.stderr)
        return 2
    apply_time_reclassify(row, threshold)
    finalize_evidence(row)
    rows.append(row)
    summary = persist(rows)
    which = "long-mute" if is_long(row) else "main"
    print(f"MISS {row['id']} ({row['type']}); {which} streak reset to 0")
    if row.get("type_reason"):
        print(row["type_reason"])
    print(f"main streak: {summary['main_streak']} / {summary['target']}")
    print(f"long-mute streak: {summary['long_mute_streak']} / {summary['target']}")
    return 0


def cmd_status(_args=None) -> int:
    p = paths()
    rows = load_entries(p["ledger"])
    summary = compute_streaks(rows)
    render_status_md(p["status_md"], rows, summary)
    print_status(summary, rows)
    return 0


def cmd_seed(args) -> int:
    p = paths()
    rows = load_entries(p["ledger"])
    existing = [r for r in rows if r.get("kind") == "attempt" or r.get("status") in STATUSES]
    if existing and not args.force:
        print(
            f"REFUSED: ledger already has {len(existing)} attempt(s). "
            "Re-run with --force to replace the seed (tests only).",
            file=sys.stderr,
        )
        return 2
    if args.force:
        rows = [r for r in rows if r.get("id") != SEED_MISS["id"] and not r.get("seed")]
        # --force with a test ledger starts clean.
        if os.environ.get("INTERRUPTION_PASS_LEDGER"):
            rows = []
    row = dict(SEED_MISS)
    row["recorded_at"] = now_label()
    row["long_mute_threshold_s"] = long_mute_threshold()
    row["drayden_yes"] = None
    row["history"] = [{"status": "miss", "at": now_label(), "via": "seed"}]
    finalize_evidence(row)
    if not get_entry(rows, row["id"]):
        rows.append(row)
    else:
        # replace the seed row
        rows = [row if r.get("id") == row["id"] else r for r in rows]
    summary = persist(rows)
    print(f"SEEDED {row['id']} as miss ({row['type']}), call {row['call_id']}")
    print(f"{row['start_time']}–{row['end_time']}; turns {row['start_turn']}→{row['return_turn']}")
    print("main streak reset to 0 by this miss; long-mute streak is also 0 (no long-mute events).")
    print(f"main streak: {summary['main_streak']} / {summary['target']}")
    print(f"long-mute streak: {summary['long_mute_streak']} / {summary['target']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("record", help="log an interruption attempt (stays pending)")
    s.add_argument("--type", required=True, choices=TYPES)
    s.add_argument("--call-id", required=True)
    s.add_argument("--start-time", required=True)
    s.add_argument("--end-time")
    s.add_argument("--start-turn")
    s.add_argument("--return-turn")
    s.add_argument("--reason")
    s.add_argument("--notes")
    s.add_argument("--source", help="who is recording (default: iris). Never makes a pass by itself.")
    s.add_argument("--log-source", action="append", help="path or citation for log evidence (repeatable)")
    s.add_argument("--holds-file", help="optional logs/<stem>.holds.jsonl (read-only)")
    s.add_argument("--thought-in-flight", dest="thought_in_flight",
                   help="true/false; whether Drayden had a thought in flight")
    s.add_argument("--thought-in-flight-flag", action="store_true",
                   dest="thought_in_flight_flag", help=argparse.SUPPRESS)
    s.add_argument("--id", help="optional explicit id")
    s.add_argument("--long-mute-s", type=float, default=None)

    s = sub.add_parser("confirm", help="record Drayden's verbatim yes")
    s.add_argument("id")
    s.add_argument("--yes-quote", required=True, help="verbatim quote of Drayden's yes")
    s.add_argument("--yes-time", required=True)
    s.add_argument("--call-id")
    s.add_argument("--start-time")
    s.add_argument("--end-time")
    s.add_argument("--start-turn")
    s.add_argument("--return-turn")

    s = sub.add_parser("miss", help="record or mark a miss; resets the matching streak")
    s.add_argument("--id", help="existing attempt to mark as a miss")
    s.add_argument("--new-id", help="id to use when creating a new miss")
    s.add_argument("--type", choices=TYPES)
    s.add_argument("--call-id")
    s.add_argument("--start-time")
    s.add_argument("--end-time")
    s.add_argument("--start-turn")
    s.add_argument("--return-turn")
    s.add_argument("--reason")
    s.add_argument("--notes")
    s.add_argument("--source")
    s.add_argument("--log-source", action="append")
    s.add_argument("--holds-file")
    s.add_argument("--thought-in-flight-flag", action="store_true",
                   dest="thought_in_flight_flag", help=argparse.SUPPRESS)
    s.add_argument("--long-mute-s", type=float, default=None)

    sub.add_parser("status", help="print both streaks and pending attempts")

    s = sub.add_parser("seed", help="write the documented 6:13 PM reset miss")
    s.add_argument("--force", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.cmd in ("record", "confirm", "miss", "seed") and not scaffold_toggle.enabled():
        print(f"{scaffold_toggle.DISABLED_MESSAGE}; '{args.cmd}' skipped (status still works)")
        return 0
    if args.cmd == "record":
        return cmd_record(args)
    if args.cmd == "confirm":
        return cmd_confirm(args)
    if args.cmd == "miss":
        return cmd_miss(args)
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "seed":
        return cmd_seed(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
