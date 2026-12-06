#!/usr/bin/env python3
"""Pinned interruption layer (box side).

Build item 3 of the agreed sequence: "Next structure improvement run:
layered context for interruption recovery" (Drayden, 2026-11-16 ~4:23 PM
MST). Approved to build together with item 4 on the voice call at 10:15 PM
MST, call 902b72aa.

What it does: keeps the five turns before an interruption point and the
five turns after it at the front of Iris's awareness as a small pinned
layer, with the open thread and a return cue, so that coming back after a
long side discussion is fast. No new infrastructure: it reads the existing
turn-by-turn logs (*.turns.jsonl), and, read-only, the interruption_pass
ledger and the optional silence-gate holds.jsonl events.

Fit with the interruption trait (package doc 6.1.9): the layer is context,
not an update. It is never pushed unprompted. The return cue is offered
when Drayden asks ("where were we") or at a natural seam once the side
discussion has ended. Only an active fault may come up unprompted.

Perceptive window: the layer ADDS to the context; it never replaces or
summarizes the agent's own replies in the perceptive window. Turn text in
the layer may be trimmed to fit the size cap, and each trimmed turn carries
a pointer (sidecar path + index) to its full text.

Subcommands:
  candidates  list interruption-point signals in a holds.jsonl (read-only)
  pin         build the layer from a turns sidecar and an interruption point
  show        print the current layer (markdown)
  status      one-line state of the layer
  clear       clear the layer once the thread is restored (archived, not deleted)

Cross-session carry-over is NOT built: it belongs with wish list item 1.

Paths can be overridden for tests:
  PINNED_LAYER_JSON, PINNED_LAYER_MD, PINNED_LAYER_ARCHIVE,
  PINNED_LAYER_LEDGER, PINNED_LAYER_MAX_BYTES (default 6144).
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import argparse
import hashlib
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
SCHEMA = "pinned_interruption_layer/1"
MEMORY = Path(f"{PROJECT_ROOT}/ai-memory")
JSON_DEFAULT = MEMORY / "hot" / "pinned_interruption_layer.json"
MD_DEFAULT = MEMORY / "hot" / "pinned_interruption_layer.md"
ARCHIVE_DEFAULT = MEMORY / "pinned_interruption_archive.jsonl"
LEDGER_DEFAULT = MEMORY / "interruption_pass_ledger.jsonl"
DEFAULT_MAX_BYTES = 6144
DEFAULT_SIDE = 5
TURN_CHAR_STEPS = (600, 400, 280, 200, 140, 100)
HOLD_SIGNALS = ("mutual_silence_start", "hold_start")


def paths() -> dict[str, Path]:
    return {
        "json": Path(os.environ.get("PINNED_LAYER_JSON", JSON_DEFAULT)),
        "md": Path(os.environ.get("PINNED_LAYER_MD", MD_DEFAULT)),
        "archive": Path(os.environ.get("PINNED_LAYER_ARCHIVE", ARCHIVE_DEFAULT)),
        "ledger": Path(os.environ.get("PINNED_LAYER_LEDGER", LEDGER_DEFAULT)),
    }


def max_bytes(override: int | None = None) -> int:
    if override:
        return int(override)
    return int(os.environ.get("PINNED_LAYER_MAX_BYTES", DEFAULT_MAX_BYTES))


def now_label() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d %-I:%M:%S %p MST")


def parse_time(value: Any) -> datetime | None:
    """ISO 8601 (with offset) or 'YYYY-MM-DD h:mm:ss AM/PM MST' (Phoenix)."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=TZ)
    except ValueError:
        pass
    for suffix in (" MST", " America/Phoenix"):
        if s.endswith(suffix):
            s = s[: -len(suffix)]
    for fmt in ("%Y-%m-%d %I:%M:%S %p", "%Y-%m-%d %I:%M %p", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=TZ)
        except ValueError:
            continue
    return None


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def load_turns(sidecar: Path) -> list[dict[str, Any]]:
    turns = [t for t in load_jsonl(sidecar) if "index" in t]
    turns.sort(key=lambda t: t["index"])  # log order, not start time
    return turns


def point_by_index(turns: list[dict[str, Any]], index: int) -> int:
    for pos, t in enumerate(turns):
        if t["index"] == index:
            return pos
    raise SystemExit(f"ERROR: turn index {index} is not in the sidecar")


def point_by_time(turns: list[dict[str, Any]], when: datetime) -> int:
    """Position of the highest-index turn that started at or before `when`."""
    best = None
    for pos, t in enumerate(turns):
        st = parse_time(t.get("start")) or parse_time(t.get("start_log"))
        if st and st <= when:
            best = pos
    if best is None:
        raise SystemExit(f"ERROR: no turn starts at or before {when.isoformat()}")
    return best


def hold_candidates(holds_path: Path) -> list[dict[str, Any]]:
    """Interruption-point signals from silence-gate events (read-only).

    mutual_silence_start (both sides quiet) and caller-side hold_start
    (awaiting the caller, i.e. a mute or the caller stepping away).
    Remote-only holds awaiting the bot are not interruption points: they are
    a possible stall on Iris's side, which belongs to the stall rule (item 1).
    """
    out = []
    for ev in load_jsonl(holds_path):
        if ev.get("awaiting") == "bot":
            continue  # silence while waiting on Iris: stall-rule territory, not an interruption
        name = ev.get("event")
        if name == "mutual_silence_start":
            out.append(ev)
        elif name == "hold_start" and ev.get("kind") == "caller_silence":
            out.append(ev)
    return out


def ledger_entry(eid: str) -> dict[str, Any]:
    for row in load_jsonl(paths()["ledger"]):
        if row.get("id") == eid:
            return row
    raise SystemExit(f"ERROR: no interruption_pass ledger entry {eid}")


def speaker_label(spk: str) -> str:
    return {"You": "Drayden", "Bot": "Iris"}.get(spk, spk)


def compact_turn(t: dict[str, Any], cap: int, sidecar: Path) -> dict[str, Any]:
    text = t.get("text") or ""
    out = {
        "index": t["index"],
        "speaker": speaker_label(t.get("speaker", "?")),
        "time": t.get("start_log") or t.get("start"),
        "text": text if len(text) <= cap else text[: cap - 1].rstrip() + "…",
        "trimmed": len(text) > cap,
    }
    if out["trimmed"]:
        out["full_text_at"] = f"{sidecar}#index={t['index']}"
        out["full_chars"] = len(text)
    return out


def derive_open_thread(before: list[dict[str, Any]]) -> str:
    for t in reversed(before):
        if t.get("speaker") in ("You", "Drayden") and (t.get("text") or "").strip():
            return (t["text"].strip())[:240]
    return (before[-1].get("text") or "").strip()[:240] if before else ""


def render_md(layer: dict[str, Any]) -> str:
    if layer.get("status") != "active":
        return (
            "# Pinned interruption layer\n\n"
            f"No active pinned layer (status: {layer.get('status')}, at {layer.get('cleared_at') or layer.get('updated_at')}).\n"
        )
    L = [
        "# Pinned interruption layer (load at the front of context)",
        "",
        f"Pinned {layer['pinned_at']} · call {layer.get('call_id') or 'unknown'} · source: {layer['source']['kind']}",
        f"Interruption point: turn {layer['point']['index']} ({layer['point'].get('time')}); "
        f"interruption type: {layer.get('interruption_type') or 'unspecified'}",
        "",
        f"**Open thread:** {layer['open_thread']}" + (" (derived from the last caller turn; not confirmed)" if layer.get("open_thread_derived") else ""),
        f"**Return cue:** {layer['return_cue']}" + (" (derived; not confirmed)" if layer.get("return_cue_derived") else ""),
        "",
        "Delivery (trait 6.1.9): offer the return cue when Drayden asks, or at a natural seam once the side",
        "discussion ends. Never push it mid-sentence. Only an active fault comes up unprompted.",
        "",
        f"## {len(layer['before'])} turns before the interruption point",
    ]
    for t in layer["before"]:
        L.append(f"- [{t['index']}] {t['speaker']}: {t['text']}" + (" [trimmed]" if t["trimmed"] else ""))
    L.append("")
    L.append(f"## {len(layer['after'])} turns after the interruption point")
    for t in layer["after"]:
        L.append(f"- [{t['index']}] {t['speaker']}: {t['text']}" + (" [trimmed]" if t["trimmed"] else ""))
    L += [
        "",
        f"Full turns: {layer['source']['turns']}. This layer adds to the perceptive window; it never replaces Iris's own replies.",
        "Clear it once the thread is restored: python3 /workspace/iris/jobs/base-agent/pinned_layer.py clear --reason \"...\"",
        "",
    ]
    return "\n".join(L)


def build_layer(turns, pos, sidecar, *, n_before, n_after, open_thread, return_cue,
                call_id, source, interruption_type, cap_bytes, extra=None) -> dict[str, Any]:
    raw_before = turns[max(0, pos - n_before + 1): pos + 1]
    raw_after = turns[pos + 1: pos + 1 + n_after]
    ot_derived = not (open_thread or "").strip()
    rc_derived = not (return_cue or "").strip()
    ot = open_thread.strip() if not ot_derived else derive_open_thread(raw_before)
    rc = return_cue.strip() if not rc_derived else f"Back to where we were before turn {turns[pos]['index'] + 1}: {ot[:160]}"
    for cap in TURN_CHAR_STEPS:
        layer = {
            "schema": SCHEMA,
            "status": "active",
            "pinned_at": now_label(),
            "updated_at": now_label(),
            "call_id": call_id,
            "interruption_type": interruption_type,
            "source": dict(source, turns=str(sidecar)),
            "point": {"index": turns[pos]["index"], "time": turns[pos].get("start_log") or turns[pos].get("start")},
            "open_thread": ot,
            "open_thread_derived": ot_derived,
            "return_cue": rc,
            "return_cue_derived": rc_derived,
            "before": [compact_turn(t, cap, sidecar) for t in raw_before],
            "after": [compact_turn(t, cap, sidecar) for t in raw_after],
            "turn_char_cap": cap,
            "max_bytes": cap_bytes,
            "cross_session": "not built; belongs with wish list item 1",
        }
        if extra:
            layer.update(extra)
        md = render_md(layer)
        size = max(len(md.encode("utf-8")), len(json.dumps(layer, ensure_ascii=False).encode("utf-8")))
        if size <= cap_bytes:
            layer["bytes"] = size
            return layer
    raise SystemExit(f"ERROR: layer does not fit the {cap_bytes}-byte cap even at {TURN_CHAR_STEPS[-1]} chars per turn")


def archive_append(row: dict[str, Any]) -> None:
    p = paths()["archive"]
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:  # append-only
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_layer(layer: dict[str, Any]) -> None:
    p = paths()
    p["json"].parent.mkdir(parents=True, exist_ok=True)
    p["json"].write_text(json.dumps(layer, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    p["md"].write_text(render_md(layer), encoding="utf-8")


def current_layer() -> dict[str, Any] | None:
    p = paths()["json"]
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def cmd_candidates(args) -> int:
    cands = hold_candidates(Path(args.holds))
    turns = load_turns(Path(args.turns)) if args.turns else None
    if not cands:
        print("no interruption-point signals (mutual_silence_start / caller hold_start)")
        return 0
    for ev in cands:
        line = f"seq {ev.get('seq')}  {ev.get('event')}  {ev.get('t')}  kind={ev.get('kind', '-')}  awaiting={ev.get('awaiting', '-')}"
        if turns:
            try:
                pos = point_by_time(turns, parse_time(ev.get("t")))
                line += f"  -> turn {turns[pos]['index']}"
            except SystemExit:
                line += "  -> (no turn before)"
        print(line)
    return 0


def cmd_pin(args) -> int:
    sidecar = Path(args.turns).resolve()
    if not sidecar.exists():
        print(f"ERROR: turns sidecar not found: {sidecar}", file=sys.stderr)
        return 2
    turns = load_turns(sidecar)
    if not turns:
        print("ERROR: no turns in sidecar", file=sys.stderr)
        return 2
    chosen = [x is not None for x in (args.at_index, args.at_time, args.from_ledger, args.from_holds)]
    if sum(chosen) != 1:
        print("ERROR: give exactly one of --at-index, --at-time, --from-ledger, --from-holds", file=sys.stderr)
        return 2
    extra: dict[str, Any] = {}
    call_id = args.call_id
    itype = args.type
    if args.at_index is not None:
        pos = point_by_index(turns, args.at_index)
        source = {"kind": "turn_index", "value": args.at_index}
    elif args.at_time is not None:
        when = parse_time(args.at_time)
        if not when:
            print(f"ERROR: cannot parse time {args.at_time!r}", file=sys.stderr)
            return 2
        pos = point_by_time(turns, when)
        source = {"kind": "time", "value": args.at_time}
    elif args.from_ledger is not None:
        row = ledger_entry(args.from_ledger)
        if row.get("start_turn") is None:
            print(f"ERROR: ledger entry {args.from_ledger} has no start_turn", file=sys.stderr)
            return 2
        pos = point_by_index(turns, int(row["start_turn"]))
        source = {"kind": "interruption_pass_ledger", "value": args.from_ledger}
        call_id = call_id or row.get("call_id")
        itype = itype or row.get("type")
        extra["ledger_return_turn"] = row.get("return_turn")
    else:
        cands = hold_candidates(Path(args.from_holds))
        if args.hold_seq is not None:
            cands = [c for c in cands if c.get("seq") == args.hold_seq]
        if not cands:
            print("ERROR: no matching interruption-point signal in the holds file", file=sys.stderr)
            return 2
        ev = cands[-1]
        pos = point_by_time(turns, parse_time(ev.get("t")))
        source = {"kind": "holds", "value": f"{args.from_holds}#seq={ev.get('seq')}", "event": ev.get("event"), "t": ev.get("t")}
        itype = itype or ("long_mute_or_hold" if ev.get("event") == "hold_start" else "mutual_silence")
    layer = build_layer(
        turns, pos, sidecar, n_before=args.before, n_after=args.after,
        open_thread=args.open_thread or "", return_cue=args.return_cue or "",
        call_id=call_id, source=source, interruption_type=itype,
        cap_bytes=max_bytes(args.max_bytes), extra=extra,
    )
    prev = current_layer()
    if prev and prev.get("status") == "active":
        archive_append({"archived_at": now_label(), "status": "superseded", "layer": prev})
    write_layer(layer)
    archive_append({"archived_at": now_label(), "status": "pinned", "layer": layer})
    print(f"PINNED turn {layer['point']['index']} ({len(layer['before'])} before, {len(layer['after'])} after), "
          f"{layer['bytes']} bytes of {layer['max_bytes']}, turn cap {layer['turn_char_cap']} chars")
    print(f"open thread: {layer['open_thread']}")
    print(f"return cue: {layer['return_cue']}")
    return 0


def cmd_show(_args) -> int:
    p = paths()["md"]
    if not p.exists():
        print("no pinned layer file")
        return 0
    sys.stdout.write(p.read_text(encoding="utf-8"))
    return 0


def cmd_status(_args) -> int:
    layer = current_layer()
    if not layer:
        print("pinned layer: none")
    elif layer.get("status") == "active":
        print(f"pinned layer: ACTIVE, turn {layer['point']['index']}, call {layer.get('call_id')}, "
              f"pinned {layer['pinned_at']}, {layer.get('bytes')} bytes")
    else:
        print(f"pinned layer: {layer.get('status')} ({layer.get('cleared_at') or layer.get('updated_at')})")
    return 0


def cmd_clear(args) -> int:
    layer = current_layer()
    if not layer or layer.get("status") != "active":
        print("nothing to clear: no active pinned layer")
        return 0
    if not (args.reason or "").strip():
        print("ERROR: --reason is required (how the thread was restored)", file=sys.stderr)
        return 2
    archive_append({
        "archived_at": now_label(), "status": "cleared", "reason": args.reason,
        "drayden_yes": args.drayden_yes, "ledger_id": args.ledger_id, "layer": layer,
    })
    cleared = {
        "schema": SCHEMA, "status": "cleared", "cleared_at": now_label(),
        "reason": args.reason, "drayden_yes": args.drayden_yes, "ledger_id": args.ledger_id,
        "was": {"point": layer.get("point"), "call_id": layer.get("call_id"), "pinned_at": layer.get("pinned_at"),
                "sha256": hashlib.sha256(json.dumps(layer, sort_keys=True).encode()).hexdigest()},
    }
    write_layer(cleared)
    print(f"CLEARED pinned layer (turn {layer['point']['index']}); archived to {paths()['archive']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("candidates", help="list interruption-point signals in a holds.jsonl")
    s.add_argument("--holds", required=True)
    s.add_argument("--turns")
    s = sub.add_parser("pin", help="build the pinned layer")
    s.add_argument("--turns", required=True, help="path to a *.turns.jsonl sidecar")
    s.add_argument("--at-index", type=int)
    s.add_argument("--at-time")
    s.add_argument("--from-ledger", help="interruption_pass ledger id (uses its start_turn)")
    s.add_argument("--from-holds", help="holds.jsonl; uses the latest caller hold / mutual silence")
    s.add_argument("--hold-seq", type=int)
    s.add_argument("--open-thread")
    s.add_argument("--return-cue")
    s.add_argument("--call-id")
    s.add_argument("--type", help="interruption type (mute, side_topic, iris_result, long_mute)")
    s.add_argument("--before", type=int, default=DEFAULT_SIDE)
    s.add_argument("--after", type=int, default=DEFAULT_SIDE)
    s.add_argument("--max-bytes", type=int)
    sub.add_parser("show", help="print the layer")
    sub.add_parser("status", help="one-line state")
    s = sub.add_parser("clear", help="clear once the thread is restored")
    s.add_argument("--reason", required=True)
    s.add_argument("--drayden-yes", help="verbatim yes, if he gave one")
    s.add_argument("--ledger-id", help="related interruption_pass id (read-only link)")
    return ap


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    if a.cmd in ("candidates", "pin") and not scaffold_toggle.enabled():
        print(f"{scaffold_toggle.DISABLED_MESSAGE}; '{a.cmd}' skipped (show, status and clear still work)")
        return 0
    return {"candidates": cmd_candidates, "pin": cmd_pin, "show": cmd_show,
            "status": cmd_status, "clear": cmd_clear}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
