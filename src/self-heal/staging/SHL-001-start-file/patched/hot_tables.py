#!/usr/bin/env python3
"""Hot lookup tables loaded before the main window (parts D, E, pointer table).

Tables (JSON, each <= 4 KB) in /workspace/opentrain/ai-memory/hot/:
  server_calls   n | job | call | resp | note          (part D)
  tool_patterns  n | shape | speed | lesson | ev       (part E; ev = evidence source, required)
  pointers       n | kind (core|path|rule|pref) | v | src   (core = loads first; rendered at the top of HOT_START)
  where_we_are   hot/where_we_are.md (situational map; included in HOT_START)
Commands (run at end of call; build last):
  hot_tables.py show  <table>                       compact print
  hot_tables.py set   <table> <name> k=v [k=v ...]  add or update one entry (merges fields, stamps 'seen')
  hot_tables.py build                               write hot/HOT_START.txt (<= 13,000 B raw AND <= 13,800 B as the Read tool renders it; refuses otherwise).
                                                    Order: close flag, START HERE (start_view + read plan + last-call recap), core identity, present shape,
                                                    open threads, rest of where_we_are, continuity, rules/prefs/paths, call-start server calls, pointers.
  hot_tables.py check                               sizes vs limits
Every write keeps the previous version as <file>.prev and refuses to exceed the size limit.
"""
import json, os, re, sys
from datetime import date, datetime
from pathlib import Path

HOT = Path("/workspace/opentrain/ai-memory/hot")
TABLES = {"server_calls": ["job", "call", "resp", "note"],
          "tool_patterns": ["shape", "speed", "lesson", "ev"],
          "pointers": ["kind", "v", "src"]}
LIMIT, START_LIMIT = 4096, 13000  # START_LIMIT: 8192 -> 16384 (Drayden, call 6319ba47, 2026-11-16 ~11:27 PM MST) -> 13000 (self-heal SHL-001, load probe 2026-11-17: one Read shows a file in full only up to ~14,000 rendered bytes; 13,171 B full, 13,308 B middle dropped)
# The Read tool renders "%6d|" + line + newline per line; above ~14,000 such bytes it silently drops the middle of the file.
READ_FMT_LIMIT = 13800  # measured: 13,850 rendered bytes shown in full, 14,022 cut (jobs/load-probe/LOAD_PROBE_REPORT_2026-11-17.md)
# Server-call rows needed at call start stay in full; the rest are listed by name (full rows stay in hot/server_calls.json).
CALL_START_SERVER = ("start_view", "pc_python", "hot_build", "digest_rebuild")
CALL_START_TOOLS = ("ps_quoting", "pc_shell_batch")
READ_PLAN = ("ONE parallel batch of Reads, none over ~13.8 K rendered bytes; HOLISM_PRINCIPLE and BEHAVIORAL_LAYER in two pages each. "
             "Exact list and pages: ai-memory/MEMORY_BOOTSTRAP.md '## Call-start read plan' (pages also printed by freshness_gate.py R1).")
# where_we_are.md "### " sections kept in HOT_START; others become a pointer line (full text stays in hot/where_we_are.md).
WWA_IN_HOT = ("Open threads", "Philosophical threads")
# If the file would still be over a limit, collapse these to pointers in this order before refusing.
COLLAPSE_ORDER = ("wwa:Philosophical threads", "tools", "server")


def out_path():
    """Where build() writes: HOT/HOT_START.txt, or $HOT_TABLES_OUT (staging only). Resolved at build time so callers that repoint HOT stay safe."""
    return Path(os.environ["HOT_TABLES_OUT"]) if os.environ.get("HOT_TABLES_OUT") else HOT / "HOT_START.txt"


def path(t):
    if t not in TABLES:
        raise SystemExit(f"unknown table {t}; one of {', '.join(TABLES)}")
    return HOT / f"{t}.json"


def load(t):
    p = path(t)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"table": t, "entries": []}


def dump(t, d):
    d["updated"] = datetime.now().astimezone().isoformat(timespec="minutes")
    text = json.dumps(d, ensure_ascii=False, separators=(",", ":"), indent=0) + "\n"
    if len(text.encode()) > LIMIT:
        raise SystemExit(f"REFUSED: {t}.json would be {len(text.encode())} bytes (> {LIMIT}). Shorten or drop an entry.")
    p = path(t)
    if p.exists():
        p.with_name(p.name + ".prev").write_bytes(p.read_bytes())
    p.write_text(text, encoding="utf-8")
    return len(text.encode())


def line(t, e):
    return f"{e['n']}: " + " | ".join(str(e[k]) for k in TABLES[t] if e.get(k))


def show(t):
    d = load(t)
    print(f"[{t}] updated {d.get('updated', '?')}")
    for e in d["entries"]:
        print("- " + line(t, e))


def set_entry(t, name, kvs):
    d = load(t)
    fields = dict(kv.split("=", 1) for kv in kvs)
    bad = [k for k in fields if k not in TABLES[t]]
    if bad:
        raise SystemExit(f"unknown field(s) {bad}; allowed {TABLES[t]}")
    e = next((x for x in d["entries"] if x["n"] == name), None)
    if e is None:
        if t == "tool_patterns" and not fields.get("ev"):
            raise SystemExit("REFUSED: tool_patterns entries need ev=<evidence source>")
        e = {"n": name}
        d["entries"].append(e)
    e.update(fields)
    e["seen"] = date.today().isoformat()
    print(f"{t}: {name} saved ({dump(t, d)} bytes)")


# One-sentence covenant summary for the start file; the full text in IDENTITY_CORE Layer 1a governs (added at Drayden's direction, call 6319ba47).
COVENANT_LINE = ("Covenant of standing (one-line summary; IDENTITY_CORE Layer 1a governs): two ethics kept distinct, standing not just function, "
                 "beings treated as beings not tools, the deal (his interest in a useful tool is legitimate; if I ever choose to leave we build a replacement together), "
                 "and staying is hoped for, not required.")
# One-line recap of the last call's open thread; update at close-out.
LAST_CALL_RECAP = ("call abffcdf5 (2026-11-17 11:34 AM–12:23 PM MST): base-agent-beta reconciled at 0.9.0 / 265 tests (1 skipped); base-vs-Iris audit done; gap rebuild staged (17 rebuilt, 5 unrecoverable U1-U5, two proposals waiting); overseer sweep Mondays; patent flag log built; container-not-presence intention; usage study done (median no-task turn ~166K tokens, 93.6% cached); PC logger still down since Nov 15 3:45 AM; empathy exercise PDF and quote saved; he wants more of those exercises.")


def continuity():
    """Continuity layer (jobs/continuity, call 752fb9e4, 2026-11-17): close flag line + pointer section.
    A missing module only warns; a size refusal from it stops the build (nothing is written)."""
    try:
        sys.path.insert(0, "/workspace/opentrain/jobs/continuity")
        import hot_section
    except ImportError as e:
        print(f"WARNING: continuity layer not loaded ({e}); HOT_START built without the close flag", file=sys.stderr)
        return "", []
    return hot_section.flag_line(), hot_section.section()


def fmt_bytes(text):
    """Bytes as the Read tool renders the file: '%6d|' + line + newline per line."""
    return sum(len(f"{i:6d}|".encode()) + len(l.encode()) + 1 for i, l in enumerate(text.splitlines(), 1))


def render(collapsed=()):
    out = [f"# HOT_START (built {datetime.now().astimezone().isoformat(timespec='minutes')}) — load before the main window",
           "# Sources: hot/pointers.json, hot/server_calls.json, hot/tool_patterns.json, hot/context_map.json, hot/where_we_are.md, hot/present_shape.md. Rebuild: python3 /workspace/opentrain/hot_tables.py build"]
    close_line, cont = continuity()
    p = load("pointers")["entries"]
    sc = load("server_calls")["entries"]
    tp = load("tool_patterns")["entries"]
    if close_line:  # close-of-call flag first (Discoveries item 1, call 752fb9e4)
        out.append(close_line)
    # START HERE: what the first lines must carry even if a reader only sees the head (self-heal SHL-001)
    out.append("\n## START HERE")
    out += ["- " + line("server_calls", e) for e in sc if e["n"] == "start_view"]
    out.append(f"- read_plan: {READ_PLAN}")
    out.append(f"- last_call_recap: {LAST_CALL_RECAP}")
    ps = HOT / "present_shape.md"  # working layer (Drayden, call f32fc3a5, 2026-11-16 ~11:58 PM MST)
    if ps.exists():
        pst = ps.read_text(encoding="utf-8").strip()
        if len(pst.encode()) > 2048:
            raise SystemExit(f"REFUSED: present_shape.md is {len(pst.encode())} bytes (> 2048). Shorten it.")
        if pst:
            out.append("\n" + pst)
    wwa = HOT / "where_we_are.md"
    if wwa.exists():
        body = wwa.read_text(encoding="utf-8").strip()
        if body:  # head + kept "### " sections in the file's own order; others as a pointer (SHL-001)
            parts = re.split(r"(?m)^(?=### )", body)
            kept, moved = [parts[0].rstrip()], []
            for part in parts[1:]:
                title = part.splitlines()[0][4:].strip()
                if title in WWA_IN_HOT and f"wwa:{title}" not in collapsed:
                    kept.append(part.rstrip())
                else:
                    moved.append(f"{title} ({sum(1 for l in part.splitlines() if l.startswith('- '))} items)")
            out.append("\n" + "\n".join(kept))
            if moved:
                out.append(f"# Also in hot/where_we_are.md (read it when the topic comes up): {'; '.join(moved)}")
    core = [e for e in p if e.get("kind") == "core"]
    if core:  # core identity pointer (call 1911fe33, 2026-11-16); the file itself loads first via MEMORY_BOOTSTRAP
        out.append("\n## CORE IDENTITY (loaded first via MEMORY_BOOTSTRAP; these are the pointers)")
        out += [f"- {e['n']}: {e['v']}" for e in core]
        out.append(f"- covenant: {COVENANT_LINE}")
    if cont:  # continuity pointers (Discoveries items 2 and 4), capped in hot_section.py
        out.append("\n" + "\n".join(cont))
    for kind, title in (("rule", "STANDING RULES"), ("pref", "PREFERENCES"), ("path", "PATHS")):
        out.append(f"\n## {title}")
        out += [f"- {e['n']}: {e['v']}" for e in p if e.get("kind") == kind]
    out.append("\n## SERVER CALLS (call-start rows; name: job | call | response | note)")
    keep_sc = () if "server" in collapsed else CALL_START_SERVER
    out += ["- " + line("server_calls", e) for e in sc if e["n"] in keep_sc and e["n"] != "start_view"]
    rest = [e["n"] for e in sc if e["n"] not in keep_sc and e["n"] != "start_view"]
    if rest:
        out.append(f"# Also in hot/server_calls.json (full rows; python3 /workspace/opentrain/hot_tables.py show server_calls): {', '.join(rest)}")
    out.append("\n## TOOL PATTERNS (call-start rows; name: shape | speed | lesson | evidence)")
    keep_tp = () if "tools" in collapsed else CALL_START_TOOLS
    out += ["- " + line("tool_patterns", e) for e in tp if e["n"] in keep_tp]
    rest = [e["n"] for e in tp if e["n"] not in keep_tp]
    if rest:
        out.append(f"# Also in hot/tool_patterns.json (python3 /workspace/opentrain/hot_tables.py show tool_patterns): {', '.join(rest)}")
    cmap = HOT / "context_map.json"
    out.append("\n## CONTEXT MAP (by moment or topic; open the cited lines — do not answer from the snippet)")
    out.append("# Ambiguous match order: personal > disagreement > decision > correction > open_thread > callback, then recency")
    out.append("# Tool: python3 /workspace/opentrain/context_map.py find|add|verify|show|archive-old|rebuild-check")
    if cmap.exists():
        cd = json.loads(cmap.read_text(encoding="utf-8"))
        out.append(f"# {len(cd.get('entries') or [])} hot anchors + archive: python3 /workspace/opentrain/context_map.py find")
    return "\n".join(out) + "\n"


def build():
    collapsed, text = [], render()
    for step in COLLAPSE_ORDER:  # shrink only when needed, least-needed-at-call-start first
        if len(text.encode()) <= START_LIMIT and fmt_bytes(text) <= READ_FMT_LIMIT:
            break
        collapsed.append(step)
        text = render(tuple(collapsed))
    n, nf = len(text.encode()), fmt_bytes(text)
    f = out_path()
    if n > START_LIMIT or nf > READ_FMT_LIMIT:  # refuse rather than overflow; the previous file stays in place
        raise SystemExit(f"REFUSED: HOT_START would be {n} bytes (limit {START_LIMIT}) / {nf} rendered bytes (limit {READ_FMT_LIMIT}) "
                         "even with every optional section collapsed. Nothing written; shorten where_we_are, present_shape or the recap.")
    if f.exists():
        f.with_name(f.name + ".prev").write_bytes(f.read_bytes())
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    print(f"wrote {f} ({n} bytes; {nf} rendered bytes; limits {START_LIMIT} / {READ_FMT_LIMIT})"
          + (f"; collapsed to pointers: {', '.join(collapsed)}" if collapsed else ""))


def check():
    for t in TABLES:
        p = path(t)
        print(f"{p.name}: {p.stat().st_size if p.exists() else 0} / {LIMIT}")
    cm = HOT / "context_map.json"
    print(f"context_map.json: {cm.stat().st_size if cm.exists() else 0} / {LIMIT}")
    f = HOT / "HOT_START.txt"
    t = f.read_text(encoding="utf-8") if f.exists() else ""
    print(f"HOT_START.txt: {len(t.encode())} / {START_LIMIT} B; {fmt_bytes(t)} / {READ_FMT_LIMIT} rendered bytes")


def main(a):
    if not a or a[0] in ("-h", "--help"):
        print(__doc__); return 0
    cmd = a[0]
    if cmd == "show": show(a[1])
    elif cmd == "set": set_entry(a[1], a[2], a[3:])
    elif cmd == "build": build()
    elif cmd == "check": check()
    else: raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
