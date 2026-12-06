#!/usr/bin/env python3
"""Relay-only close-out: close a call from its relay text when the PC log is not on the box yet.

Built 2026-11-18 at Drayden's request (chat, 9:51 AM MST). Append-only, like archive_call.py summary.
The block is marked "relay-only, PC log pending" until it is topped up from the secured PC log.

  python3 relay_closeout.py dump <id8>                      # relay text from the app call record
  python3 relay_closeout.py dump <id8> --from-file f.txt    # or from text pulled with the transcript tools
        -> ai-memory/transcripts/relay/<id8>.relay.txt (hashed, read-only, never overwritten)
  python3 relay_closeout.py summary <id8> summary.txt|-     # appends '## relay-<id8> | start to end'
        (same fields as archive_call.py template, including Feel of the call and Side conversations; sets the close flag from the relay end time)
  python3 relay_closeout.py topup <id8> <pc-log> [note.txt|-]
        # after archive_call.py sync secured the PC log: appends '## <pc-log> | ...' with
        # '- Top-up of relay-<id8>: ...' and the PC log's sha256; resolves the pending mark.
  python3 relay_closeout.py pending                         # relay-only blocks still waiting for their PC log
Then run unclosed_calls.py; it treats the relay block as a close-out and lists it as PENDING until topped up.
Immediately before the last step after summary or topup (since 2026-11-19, call 299d0f81): python3 /workspace/iris/core/epicenter.py close --call <id8>. LAST step (since 2026-11-18): ai-memory/build_digest.py on the box, then archive_call.py digest-check.
Nothing here edits a raw transcript or rewrites SUMMARIES.md.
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
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(PROJECT_ROOT)); sys.path.insert(0, str(PROJECT_ROOT / "core"))  # Stage 7: trunk scripts live in core/
import archive_call as ac  # noqa: E402  (REQUIRED, SUMMARIES, secured_entry, now, close_flag_cmd)

MST = timezone(timedelta(hours=-7))
RELAY_DIR = Path(os.environ.get("RELAY_CLOSEOUT_RELAY_DIR",
                                "/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls"))
OUT_DIR = Path(os.environ.get("RELAY_CLOSEOUT_OUT_DIR", str(ac.ROOT / "relay")))
PENDING_TAG = "relay-only, PC log pending"
ID_RE = re.compile(r"^[0-9a-f]{8}$")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def stamp(ms):
    return datetime.fromtimestamp(ms / 1000, MST).strftime("%Y-%m-%d %-I:%M:%S %p MST")


def need_id(i):
    if not ID_RE.match(i or ""):
        raise SystemExit(f"REFUSED: call id must be the 8-hex short id, got {i!r}")
    return i


def relay_json(id8):
    hits = sorted(RELAY_DIR.glob(f"call-{id8}*.json"))
    if len(hits) != 1:
        raise SystemExit(f"REFUSED: expected one relay record call-{id8}*.json in {RELAY_DIR}, found {len(hits)}")
    return hits[0]


def dump_path(id8):
    return OUT_DIR / f"{id8}.relay.txt"


def render_relay(id8, src):
    raw = src.read_bytes()
    d = json.loads(raw)
    s = d["startedAtMs"]
    e = d.get("endedAtMs") or (s + (d.get("durationMs") or 0))
    lines = [f"# Relay text, call {id8} (app voice-call record; not the PC capture log)",
             f"# Started {stamp(s)}", f"# Ended {stamp(e)}",
             f"# Duration {round((d.get('durationMs') or 0) / 60000, 1)} min; ending {d.get('ending')}",
             f"# Source {src.name} sha256 {sha(raw)}", ""]
    ev = [(t["atMs"], "Drayden" if t.get("speaker") == "user" else "Iris", t.get("text") or "") for t in d.get("turns", [])]
    ev += [(c["atMs"], "tool", f"[{c.get('name')}]") for c in d.get("toolCalls", []) if c.get("atMs")]
    for ms, who, txt in sorted(ev, key=lambda x: x[0]):
        lines.append(f"{stamp(ms)}  {who}: {txt}")
    return "\n".join(lines) + "\n", stamp(s), stamp(e)


def write_once(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() == data:
            return "unchanged"
        raise SystemExit(f"REFUSED: {path} exists with different bytes; relay dumps are never overwritten.")
    path.write_bytes(data)
    os.chmod(path, 0o444)
    return "written"


def cmd_dump(id8, from_file=None):
    id8 = need_id(id8)
    if from_file:
        body = Path(from_file).read_bytes()
        m_s = re.search(rb"(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M MST)", body)
        hdr = (f"# Relay text, call {id8} (from transcript-tool text; not the PC capture log)\n"
               f"# Source {Path(from_file).name} sha256 {sha(body)}\n\n").encode()
        data = hdr + body
    else:
        text, _, _ = render_relay(id8, relay_json(id8))
        data = text.encode("utf-8")
    p = dump_path(id8)
    st = write_once(p, data)
    print(f"RELAY DUMP {st}: {p} ({len(data)} B, sha256 {sha(data)})")
    return 0


def span(id8):
    t = dump_path(id8).read_text(encoding="utf-8")
    s = re.search(r"^# Started (.+)$", t, re.M)
    e = re.search(r"^# Ended (.+)$", t, re.M)
    if not (s and e):
        stamps = re.findall(r"^(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M MST)", t, re.M)
        if not stamps:
            raise SystemExit("REFUSED: relay dump has no start/end header and no timestamps; cannot date the block.")
        return stamps[0], stamps[-1]
    return s.group(1).strip(), e.group(1).strip()


def summaries_text():
    return ac.SUMMARIES.read_text(encoding="utf-8") if ac.SUMMARIES.exists() else ""


def append(block):
    """Append one block; the NEW block gets a write stamp under its '## ' header (older blocks are never touched)."""
    ws = ac._write_stamp()
    lines = block.split("\n")
    k = next((i for i, l in enumerate(lines) if l.startswith("## ")), None)
    if k is not None:
        lines.insert(k + 1, ws.block_stamp("jobs/freshness-gate/relay_closeout.py", prefix="- "))
        block = "\n".join(lines)
    ac.SUMMARIES.parent.mkdir(parents=True, exist_ok=True)
    with open(ac.SUMMARIES, "a", encoding="utf-8") as f:
        f.write(block)


def read_src(src):
    return (Path(src).read_text(encoding="utf-8") if src and src != "-" else sys.stdin.read()).strip()


def cmd_summary(id8, src):
    id8 = need_id(id8)
    p = dump_path(id8)
    if not p.exists():
        raise SystemExit(f"REFUSED: no relay dump for {id8}. Run: relay_closeout.py dump {id8} first.")
    if f"## relay-{id8} |" in summaries_text():
        raise SystemExit(f"REFUSED: SUMMARIES.md already has a relay-{id8} block (append-only; use topup).")
    text = read_src(src)
    missing = [k for k in ac.REQUIRED if k.lower() not in text.lower()]
    if missing:
        raise SystemExit(f"REFUSED: summary missing fields: {', '.join(missing)} (see: archive_call.py template)")
    data = p.read_bytes()
    s, e = span(id8)
    append(f"\n## relay-{id8} | {s} to {e}\n"
           f"- Source: transcripts/relay/{p.name} | sha256 {sha(data)} | {len(data)} bytes | {PENDING_TAG}\n"
           f"{ac.hot_cache_line(id8)}"
           f"- Summary appended: {ac.now()}\n\n{text}\n\n---\n")
    print(f"APPENDED relay-only summary for call {id8} ({PENDING_TAG})")
    if os.environ.get("RELAY_CLOSEOUT_NO_FLAG") != "1":
        ac.close_flag_cmd(f"relay-{id8}", id8, e)
    print("Before the last close-out step: python3 /workspace/iris/core/epicenter.py close --call " + id8)
    print("LAST close-out step (box, 2026-11-18; source preference 2026-11-23): python3 /workspace/iris/ai-memory/build_digest.py "
          "(names relay-<id8> when a relay dump exists, even if a PC log is also secured), then python3 /workspace/iris/core/archive_call.py digest-check")
    return 0


def cmd_topup(id8, log, src=None):
    id8 = need_id(id8)
    text = summaries_text()
    if f"## relay-{id8} |" not in text:
        raise SystemExit(f"REFUSED: no relay-{id8} block to top up.")
    if re.search(rf"^- Top-up of relay-{id8}:", text, re.M):
        raise SystemExit(f"REFUSED: relay-{id8} was already topped up.")
    if f"## {log} |" in text:
        raise SystemExit(f"REFUSED: SUMMARIES.md already has a block for {log}.")
    r = ac.secured_entry(log)
    if not r:
        raise SystemExit(f"REFUSED: {log} is not secured in the archive yet. Run archive_call.py sync first.")
    note = read_src(src) if src else ""
    append(f"\n## {log} | {r['call_start']} to {r['call_end']}\n"
           f"- Source: transcripts/{r['filename']} | sha256 {r['sha256']} | {r['bytes']} bytes | {r['kind']}\n"
           f"{ac.hot_cache_line(id8, r['filename'])}"
           f"- Top-up of relay-{id8}: PC log secured; the relay-only block for call {id8} is resolved "
           f"(Intent, Decisions, Open threads, Personal/contentious as in that block unless noted below).\n"
           f"- Summary appended: {ac.now()}\n" + (f"\n{note}\n" if note else "") + "\n---\n")
    print(f"TOPPED UP relay-{id8} with {log} ({r['kind']}, sha256 {r['sha256'][:12]}...)")
    if r["kind"] == "partial":
        print("NOTE: topped up from a partial snapshot; the final log still needs securing.")
    print("Then: python3 /workspace/iris/core/epicenter.py close --call " + id8)
    print("Then rebuild the digest from the PC log (box): python3 /workspace/iris/ai-memory/build_digest.py && "
          "python3 /workspace/iris/core/archive_call.py digest-check")
    return 0


def cmd_pending():
    text = summaries_text()
    topped = set(re.findall(r"^- Top-up of relay-([0-9a-f]{8}):", text, re.M))
    pend = [i for i in re.findall(r"^## relay-([0-9a-f]{8}) \|", text, re.M) if i not in topped]
    print("relay-only blocks pending a PC log: " + (", ".join(pend) or "none"))
    return 1 if pend else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Relay-only close-out (append-only).")
    sp = ap.add_subparsers(dest="cmd", required=True)
    d = sp.add_parser("dump"); d.add_argument("id8"); d.add_argument("--from-file")
    s = sp.add_parser("summary"); s.add_argument("id8"); s.add_argument("src", nargs="?", default="-")
    t = sp.add_parser("topup"); t.add_argument("id8"); t.add_argument("log"); t.add_argument("src", nargs="?")
    sp.add_parser("pending")
    a = ap.parse_args(argv)
    if a.cmd == "dump":
        return cmd_dump(a.id8, a.from_file)
    if a.cmd == "summary":
        return cmd_summary(a.id8, a.src)
    if a.cmd == "topup":
        return cmd_topup(a.id8, a.log, a.src)
    return cmd_pending()


if __name__ == "__main__":
    sys.exit(main())
