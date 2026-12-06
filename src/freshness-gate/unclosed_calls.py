#!/usr/bin/env python3
"""Unclosed-calls check: every call seen in an app relay or a PC log must have a SUMMARIES.md close-out.

Built 2026-11-18 at Drayden's request (chat, 9:51 AM MST) after four calls (4dc4af9c, f1bb41f1,
b9504860, 2de6b802) went unclosed overnight. Read-only: it never writes anything.

Run it at the start of any call or build:
    python3 /workspace/iris/jobs/freshness-gate/unclosed_calls.py            # exit 1 if anything is unclosed
    python3 /workspace/iris/jobs/freshness-gate/unclosed_calls.py --strict   # also fail on relay-only
                                                                                  # blocks still waiting for
                                                                                  # their PC log, and fragments
    ... --pc-list names.txt   # optional: PC log names (one per line, e.g. `Get-ChildItem logs -Name`);
                              # any name not yet secured on the box is reported as NOT SECURED (fails)
    ... --json                # machine-readable result

What counts as closed:
  app relay call (voice-calls/call-<uuid>.json, started on/after `since`): its 8-hex id appears in SUMMARIES.md
      (a PC-log block that names "call <id>", or a relay-only block "## relay-<id> |"), or it is in relay_waivers.
  PC final log (MANIFEST kind final/variant, started on/after `since`): a "## <log> |" block exists, or it is waived.
What is listed but does not fail (unless --strict):
  LIVE        a log secured only as a partial snapshot (capture still running at the time of sync)
  FRAGMENT    a final log with no Bot/agent line and no app relay call overlapping it (a mic-only capture
              fragment, e.g. Drayden talking while not on a voice call). Not a call; no close-out needed.
  PENDING     a relay-only close-out block ("relay-only, PC log pending") with no top-up yet.
Exit: 0 all closed; 1 something unclosed (or, with --strict, pending/fragment); 2 input/config error.
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
MST = timezone(timedelta(hours=-7))
DEFAULTS = {
    "config": HERE / "unclosed_calls.json",
    "relay_dir": Path("/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls"),
    "transcripts": Path(f"{PROJECT_ROOT}/ai-memory/transcripts"),
}
CALL_LOG_RE = re.compile(r"^call-\d{4}-\d{2}-\d{2}-\d+\.txt$")
BOT_LINE_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} (?:AM|PM) MST\s+Bot:", re.M)
HEADER_RE = re.compile(r"^## (\S+) \|", re.M)
PENDING_TAG = "relay-only, PC log pending"
TOPUP_RE = re.compile(r"^- Top-up of relay-([0-9a-f]{8}):", re.M)
ID8_RE = re.compile(r"^[0-9a-f]{8}$")
ID8_TOKEN_RE = re.compile(r"\b[0-9a-f]{8}\b")  # an 8-hex token standing alone as a word (\b on both sides)


def parse_stamp(s):
    """'2026-11-18 9:23:39 AM MST' -> aware datetime (MST)."""
    if not s:
        return None
    try:
        return datetime.strptime(s.replace(" MST", "").strip(), "%Y-%m-%d %I:%M:%S %p").replace(tzinfo=MST)
    except ValueError:
        return None


def fmt(dt):
    return dt.astimezone(MST).strftime("%Y-%m-%d %-I:%M:%S %p MST") if dt else "?"


def load_relays(relay_dir):
    out = []
    for f in sorted(Path(relay_dir).glob("call-*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            out.append({"id8": f.stem[5:13], "file": str(f), "error": str(e)})
            continue
        s, e = d.get("startedAtMs"), d.get("endedAtMs")
        if e is None and s is not None and d.get("durationMs") is not None:
            e = s + d["durationMs"]
        out.append({"id8": f.stem[5:13], "file": str(f),
                    "start": datetime.fromtimestamp(s / 1000, MST) if s else None,
                    "end": datetime.fromtimestamp(e / 1000, MST) if e else None,
                    "ending": d.get("ending"), "turns": len(d.get("turns") or [])})
    return out


def load_manifest(transcripts):
    rows = []
    p = Path(transcripts) / "MANIFEST.jsonl"
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                rows.append(json.loads(ln))
    return rows


def has_bot_line(transcripts, filename):
    f = Path(transcripts) / filename
    try:
        return bool(BOT_LINE_RE.search(f.read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return None  # unknown: treated as a real call (fails safe)


def check(config, relay_dir, transcripts, pc_list=None):
    cfg = json.loads(Path(config).read_text(encoding="utf-8"))
    since = datetime.fromisoformat(cfg["since"])
    waivers, relay_waivers = cfg.get("waivers", {}), cfg.get("relay_waivers", {})
    overlap = timedelta(seconds=cfg.get("fragment_overlap_s", 60))
    summaries_path = Path(transcripts) / "summaries" / "SUMMARIES.md"
    text = summaries_path.read_text(encoding="utf-8") if summaries_path.exists() else ""
    headers = set(HEADER_RE.findall(text))
    # One pass over SUMMARIES.md for every 8-hex token (two-stage close-out, 2026-11-28, call 77659293): same matches as the
    # old per-call re.search(rf"\b{id8}\b", text), which ran ~140 times over the 1.1 MB file (~0.8 s of the 1.0 s check).
    named_ids = set(ID8_TOKEN_RE.findall(text))
    relays = load_relays(relay_dir)
    rows = load_manifest(transcripts)
    res = {"since": cfg["since"], "unclosed_relay": [], "unclosed_log": [], "not_secured": [], "live": [],
           "fragment": [], "pending_relay_only": [], "waived": [], "errors": []}

    for r in relays:
        if "error" in r:
            res["errors"].append(f"unreadable relay {r['file']}: {r['error']}")
            continue
        if not r["start"] or r["start"] < since:
            continue
        if r["id8"] in relay_waivers:
            res["waived"].append(f"relay {r['id8']}: {relay_waivers[r['id8']]}")
        elif not (r["id8"] in named_ids if ID8_RE.match(r["id8"]) else re.search(rf"\b{re.escape(r['id8'])}\b", text)):
            res["unclosed_relay"].append({"id8": r["id8"], "start": fmt(r["start"]), "end": fmt(r["end"]),
                                          "turns": r["turns"], "ending": r["ending"]})

    finals = {}
    partial_only = {}
    for row in rows:
        name = row.get("name", "")
        if not CALL_LOG_RE.match(name):
            continue
        if row.get("kind") in ("final", "variant"):
            finals[name] = row
        elif row.get("kind") == "partial":
            partial_only[name] = row
    for name, row in sorted(partial_only.items()):
        if name not in finals and name not in headers:
            st = parse_stamp(row.get("call_start"))
            if st is None or st >= since:
                res["live"].append({"log": name, "start": row.get("call_start") or "?", "snapshot": row.get("filename")})
    for name, row in sorted(finals.items()):
        if name in headers:
            continue
        if name in waivers:
            res["waived"].append(f"{name}: {waivers[name]}")
            continue
        st, en = parse_stamp(row.get("call_start")), parse_stamp(row.get("call_end"))
        if st is not None and st < since:
            continue
        bot = has_bot_line(transcripts, row.get("filename", ""))
        lo, hi = (st or since) - overlap, (en or st or since) + overlap
        hit = [r["id8"] for r in relays if "error" not in r and r["start"] and r["end"]
               and r["start"] <= hi and r["end"] >= lo]
        entry = {"log": name, "start": row.get("call_start"), "end": row.get("call_end"),
                 "bot_lines": bot, "relay_overlap": hit}
        (res["fragment"] if bot is False and not hit else res["unclosed_log"]).append(entry)

    if pc_list:
        secured = set(finals) | set(partial_only)
        for ln in Path(pc_list).read_text(encoding="utf-8-sig").splitlines():
            n = ln.strip().split()[0] if ln.strip() else ""
            n = Path(n.replace("\\", "/")).name
            if CALL_LOG_RE.match(n) and n not in secured:
                d = datetime.strptime(n[5:15], "%Y-%m-%d").replace(tzinfo=MST)
                if d >= since.replace(hour=0, minute=0, second=0):
                    res["not_secured"].append(n)

    topped = set(TOPUP_RE.findall(text))
    for m in re.finditer(r"^## relay-([0-9a-f]{8}) \|[^\n]*\n(?:(?!^## ).*\n?)*", text, re.M):
        if PENDING_TAG in m.group(0) and m.group(1) not in topped:
            res["pending_relay_only"].append(m.group(1))
    return res


def report(res, strict, out=None):
    out = out or sys.stdout
    p = lambda s="": print(s, file=out)
    bad = res["unclosed_relay"] or res["unclosed_log"] or res["not_secured"] or res["errors"]
    soft = res["pending_relay_only"] or res["fragment"]
    fail = bool(bad or (strict and soft))
    p(f"UNCLOSED-CALLS: {'FAIL' if fail else 'OK'} (since {res['since']}; checked {fmt(datetime.now(MST))})")
    for r in res["unclosed_relay"]:
        p(f"  UNCLOSED relay call {r['id8']}  {r['start']} to {r['end']}  ({r['turns']} turns, {r['ending']}): "
          f"no SUMMARIES block names it. Close it from the PC log (archive_call.py summary) or, if the PC log "
          f"is not here yet, from the relay (relay_closeout.py dump {r['id8']} && relay_closeout.py summary {r['id8']} -).")
    for r in res["unclosed_log"]:
        p(f"  UNCLOSED PC log {r['log']}  {r['start']} to {r['end']}  (bot lines: {r['bot_lines']}; "
          f"relay overlap: {', '.join(r['relay_overlap']) or 'none'}): no '## {r['log']} |' block "
          f"(archive_call.py summary, or relay_closeout.py topup <id> {r['log']} if a relay block exists).")
    for n in res["not_secured"]:
        p(f"  NOT SECURED {n}: on the PC list but not in the box archive; run archive_stage.py + sync first.")
    for e in res["errors"]:
        p(f"  ERROR {e}")
    for i in res["pending_relay_only"]:
        p(f"  {'FAIL' if strict else 'note'} PENDING relay-{i}: relay-only close-out, PC log pending "
          f"(top up with relay_closeout.py topup {i} <pc-log> when it is secured).")
    for r in res["live"]:
        p(f"  note LIVE {r["log"]} (started {r["start"]}; snapshot {r["snapshot"]}): partial snapshot only; capture was running at sync.")
    for r in res["fragment"]:
        p(f"  {'FAIL' if strict else 'note'} FRAGMENT {r['log']} ({r['start']} to {r['end']}): no agent line, "
          f"no app call overlapping; mic-only capture, not a call.")
    for w in res["waived"]:
        p(f"  WAIVED {w}  (waiver in unclosed_calls.json; Drayden to keep or remove)")
    if not fail:
        p("  every call since the boundary has a close-out block.")
    return 1 if fail else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", default=os.environ.get("UNCLOSED_CALLS_CONFIG", DEFAULTS["config"]))
    ap.add_argument("--relay-dir", default=os.environ.get("UNCLOSED_CALLS_RELAY_DIR", DEFAULTS["relay_dir"]))
    ap.add_argument("--transcripts", default=os.environ.get("UNCLOSED_CALLS_TRANSCRIPTS", DEFAULTS["transcripts"]))
    ap.add_argument("--pc-list")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        res = check(a.config, a.relay_dir, a.transcripts, a.pc_list)
    except (OSError, ValueError, KeyError) as e:
        print(f"UNCLOSED-CALLS: ERROR {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(res, indent=1, default=str))
        bad = res["unclosed_relay"] or res["unclosed_log"] or res["not_secured"] or res["errors"]
        return 1 if bad or (a.strict and (res["pending_relay_only"] or res["fragment"])) else 0
    return report(res, a.strict)


if __name__ == "__main__":
    sys.exit(main())
