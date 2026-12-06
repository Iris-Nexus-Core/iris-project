#!/usr/bin/env python3
"""Hot lookup tables loaded before the main window (parts D, E, pointer table).

Tables (JSON, each <= 4 KB) in /workspace/iris/ai-memory/hot/:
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
  hot_tables.py overflow add <section> [reason]     append stdin verbatim to hot/HOT_OVERFLOW.md (tagged with section + time)
  hot_tables.py overflow move-wwa <section> <text>  move the where_we_are.md line containing <text> (in "### <section>") to the buffer
  hot_tables.py overflow show                       buffer size and block list
  hot_tables.py overflow find <words> [--any]       print only the overflow blocks that contain every word (case-insensitive;
                                                    --any: at least one word). Read-only. (E-2, 2026-11-24, roadmap Decision 7)
Overflow buffer (Drayden, 2026-11-18 1:59 PM MST): hot/HOT_OVERFLOW.md sits OUTSIDE the cap. It is append-only; text trimmed from
HOT_START or its sources goes there verbatim instead of being dropped, and HOT_START carries one pointer line to it.
Every write keeps the previous version as <file>.prev and refuses to exceed the size limit. A table whose main file would pass the
limit spills its tail entries (never core/identity pointers) into <table>.ext.json; load() merges it back (2026-11-18).
"""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
import json, os, re, sys
from datetime import date, datetime
from pathlib import Path

HOT = Path(f"{PROJECT_ROOT}/ai-memory/hot")
TABLES = {"server_calls": ["job", "call", "resp", "note"],
          "tool_patterns": ["shape", "speed", "lesson", "ev"],
          "pointers": ["kind", "v", "src"]}
LIMIT, START_LIMIT = 4096, 13000  # START_LIMIT: 8192 -> 16384 (Drayden, call 6319ba47, 2026-11-16 ~11:27 PM MST) -> 13000 (self-heal SHL-001, load probe 2026-11-17: one Read shows a file in full only up to ~14,000 rendered bytes; 13,171 B full, 13,308 B middle dropped)
# The Read tool renders "%6d|" + line + newline per line; above ~14,000 such bytes it silently drops the middle of the file.
READ_FMT_LIMIT = 13800  # measured: 13,850 rendered bytes shown in full, 14,022 cut (jobs/load-probe/LOAD_PROBE_REPORT_2026-11-17.md)
# Server-call rows needed at call start stay in full; the rest are listed by name (full rows stay in hot/server_calls.json).
CALL_START_SERVER = ("start_view", "pc_python", "hot_build", "digest_rebuild")
CALL_START_TOOLS = ("ps_quoting", "pc_shell_batch")
READ_PLAN = ("ONE parallel batch of Reads, none over ~13.8 K rendered bytes; HOLISM (2 pages), BEHAVIORAL (3), hot/epicenter.md as ANCHOR (4,800 B, 10 exchanges), "
             "hot/timeline/page_1..5.md (the session timeline). Exact list and pages: ai-memory/MEMORY_BOOTSTRAP.md '## Call-start read plan' (also freshness_gate.py R1). "
             "Previous hang-up closed copy: hot/epicenter_closed/LATEST (pointer only; do not add it to the call-start Reads).")
# Load-in redesign (Drayden, live call 77659293, 2026-11-28 10:08 PM MST): "timeline" replaces the clipped summary load-in.
# HOT_START then carries the MAIN THREAD + OPEN ASKS (hot/main_thread.md, core/session_timeline.py) and points at the session
# timeline pages instead of embedding present_shape.md and where_we_are.md (both still written by close-out; read on demand).
# "legacy" restores the previous shape exactly. Env HOT_START_LAYOUT overrides.
LOADIN_LAYOUT = "timeline"
TIMELINE_PAGES = 5
NOT_LOADED_LINE = ("# Not loaded at call start since 2026-11-28 10:20 PM MST (files kept; close-out still writes them; read on demand): "
                   "hot/present_shape.md, hot/where_we_are.md, hot/rolling_summary.md, rolling_summary_2.md, recent_verbatim.md, near_field_digest.txt")
# where_we_are.md "### " sections kept in HOT_START; others become a pointer line (full text stays in hot/where_we_are.md).
WWA_IN_HOT = ("Open threads", "Philosophical threads")
# If the file would still be over a limit, collapse these to pointers in this order before refusing.
# Collapsed rows are also copied verbatim to the overflow buffer (deduped), so nothing leaves the start view unrecorded.
# Philosophical threads are never collapsed (Drayden, 2026-11-18 1:59 PM MST): move older items to the buffer verbatim instead.
COLLAPSE_ORDER = ("tools", "server")
NEVER_COLLAPSE = ("Philosophical threads",)
OVERFLOW_NAME = "HOT_OVERFLOW.md"
OVERFLOW_HEADER = ("# HOT_OVERFLOW - side-loaded buffer for HOT_START (outside the 13,000 B cap; not loaded at call start)\n"
                   "# Created 2026-11-18 at Drayden's direction (1:59 PM MST). APPEND-ONLY: never edit, reorder or delete a block.\n"
                   "# Each block is text moved out of HOT_START or its sources (where_we_are.md, present_shape.md, pointers.json,\n"
                   "# server_calls.json, hot_tables.py constants), copied VERBATIM inside a ```text fence, tagged with the\n"
                   "# section it came from and when it moved.\n"
                   "# Read it when a topic needs more depth than HOT_START carries, and at close-out before trimming again.\n"
                   "# Writer: python3 /workspace/iris/core/hot_tables.py overflow add|move-wwa|show\n")


def out_path():
    """Where build() writes: HOT/HOT_START.txt, or $HOT_TABLES_OUT (staging only). Resolved at build time so callers that repoint HOT stay safe."""
    return Path(os.environ["HOT_TABLES_OUT"]) if os.environ.get("HOT_TABLES_OUT") else HOT / "HOT_START.txt"


def _write_stamp():
    """core/write_stamp.py, found next to this script's tree (stamps: real MST time at write, never backdated)."""
    import importlib.util as _u
    for _d in Path(__file__).resolve().parents:
        _f = _d / "core" / "write_stamp.py"
        if _f.is_file():
            _s = _u.spec_from_file_location("iris_write_stamp", _f); _m = _u.module_from_spec(_s); _s.loader.exec_module(_m)
            return _m
    raise ImportError("core/write_stamp.py not found")


def overflow_path():
    return HOT / OVERFLOW_NAME


def _sha12(text):
    import hashlib
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def overflow_append(section, text, reason="", by="hot_tables.py"):
    """Append text verbatim as one dated, tagged block. Returns False (writes nothing) if the same body is already there."""
    body = text.strip("\n")
    if not body.strip():
        return False
    p = overflow_path()
    old = p.read_text(encoding="utf-8") if p.exists() else ""
    h = _sha12(body)
    if f"| sha {h}" in old:
        return False
    now = datetime.now().astimezone()
    stamp = now.strftime("%Y-%m-%d %-I:%M %p ") + ("MST" if now.utcoffset().total_seconds() == -25200 else now.strftime("%z"))
    block = (f"\n## {stamp} | from: {section} | sha {h}\n"
             f"# moved {now.isoformat(timespec='seconds')} by {by}" + (f"; reason: {reason}" if reason else "") + "\n"
             f"```text\n{body}\n```\n")  # fenced so a moved heading line is never read as a block header
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:  # append-only
        if not old:
            f.write(OVERFLOW_HEADER)
        f.write(block)
    return True


def overflow_stats():
    p = overflow_path()
    if not p.exists():
        return 0, 0
    t = p.read_text(encoding="utf-8")
    return len(t.encode()), len(re.findall(r"(?m)^## .*\| sha [0-9a-f]{12}$", t))


HOT_CACHE_LINE = ("- hot_cache: FULL call transcripts, verbatim, append-only. Search it FIRST for what was said: "
                  "/workspace/iris/hot_cache/hc recall <words> (exact: hc find <words>; how: hot_cache/RECALL_FIRST.md).")


def overflow_line():
    n, k = overflow_stats()
    if not n:
        return None
    return (f"- overflow: AM:hot/{OVERFLOW_NAME} ({n:,} B, {k} blocks; outside the cap, append-only): verbatim trims from this file, "
            "tagged by section and date. Read it when a topic needs more depth, and at close-out.")


def move_wwa(section, needle):
    """Move one '- ' line from where_we_are.md '### <section>' to the buffer (verbatim), then remove it from the source."""
    f = HOT / "where_we_are.md"
    lines = f.read_text(encoding="utf-8").splitlines(keepends=True)
    cur, hits = None, []
    for i, l in enumerate(lines):
        if l.startswith("### "):
            cur = l[4:].strip()
        elif cur == section and needle in l:
            hits.append(i)
    if len(hits) != 1:
        raise SystemExit(f"REFUSED: {len(hits)} lines in '### {section}' contain {needle!r}; need exactly one")
    moved = lines[hits[0]]
    overflow_append(f"where_we_are.md > {section}", moved, "moved by move-wwa")
    f.with_name(f.name + ".prev").write_bytes(f.read_bytes())
    ws = _write_stamp()  # this section changed now; the file stamp says only part was rewritten
    new = ws.stamp_one_section("".join(lines[:hits[0]] + lines[hits[0] + 1:]), section)
    new = ws.set_file_stamp(new, "core/hot_tables.py overflow move-wwa", scope=f"partial: one line moved out of '### {section}'")
    f.write_text(new, encoding="utf-8")
    print(f"moved {len(moved.encode())} B from ### {section} to {overflow_path()}")


OVERFLOW_BLOCK_RE = re.compile(r"(?m)^## .*\| sha [0-9a-f]{12}$")


def overflow_blocks(text):
    """Split HOT_OVERFLOW.md into (header_line, block_text) pairs; the file header before the first block is skipped."""
    starts = [m.start() for m in OVERFLOW_BLOCK_RE.finditer(text)]
    out = []
    for i, s in enumerate(starts):
        block = text[s:starts[i + 1] if i + 1 < len(starts) else len(text)].rstrip("\n") + "\n"
        out.append((block.splitlines()[0], block))
    return out


def overflow_find(args):
    """E-2 (2026-11-24): print only the overflow blocks that match, instead of reading the whole buffer (read-only)."""
    any_mode = "--any" in args
    words = [w.lower() for w in args if w != "--any" and w.strip()]
    if not words:
        raise SystemExit("usage: hot_tables.py overflow find <words> [--any]")
    p = overflow_path()
    if not p.exists():
        print(f"{p}: missing; 0 blocks")
        return 1
    blocks = overflow_blocks(p.read_text(encoding="utf-8"))
    test = any if any_mode else all
    hits = [(h, b) for h, b in blocks if test(w in b.lower() for w in words)]
    print(f"# overflow find {' '.join(words)}{' (any)' if any_mode else ''}: {len(hits)} of {len(blocks)} blocks match "
          f"({sum(len(b.encode()) for _, b in hits):,} B of {len(p.read_bytes()):,} B)")
    for _, b in hits:
        sys.stdout.write("\n" + b)
    return 0 if hits else 1


def overflow_cmd(a):
    if not a or a[0] == "show":
        n, k = overflow_stats()
        print(f"{overflow_path()}: {n} B, {k} blocks")
        if n:
            for m in re.finditer(r"(?m)^## (.*\| sha [0-9a-f]{12})$", overflow_path().read_text(encoding="utf-8")):
                print("  " + m.group(1))
    elif a[0] == "add" and len(a) >= 2:
        ok = overflow_append(a[1], sys.stdin.read(), " ".join(a[2:]), by="overflow add")
        print("appended" if ok else "already present (or empty); nothing written")
    elif a[0] == "move-wwa" and len(a) == 3:
        move_wwa(a[1], a[2])
    elif a[0] == "find" and len(a) >= 2:
        return overflow_find(a[1:])
    else:
        raise SystemExit(__doc__)


def path(t):
    if t not in TABLES:
        raise SystemExit(f"unknown table {t}; one of {', '.join(TABLES)}")
    return HOT / f"{t}.json"


def ext_path(t):
    """Sibling side file <table>.ext.json (2026-11-18, Drayden's go 2:09 PM MST): holds the tail entries that do not fit
    in <table>.json under LIMIT. load() appends them after the main entries; dump() splits again. Same LIMIT applies."""
    return path(t).with_name(f"{t}.ext.json")


def _read(p):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def load(t):
    d = _read(path(t)) or {"table": t, "entries": []}
    ext = _read(ext_path(t))
    if ext and ext.get("entries"):
        have = {e["n"] for e in d["entries"]}
        d["entries"] = d["entries"] + [e for e in ext["entries"] if e["n"] not in have]
    return d


def pinned(t, e):
    """Entries other tools read straight from the main file (core_gate.py reads identity/core pointers from pointers.json)."""
    return t == "pointers" and (e.get("kind") == "core" or e["n"] in ("identity", "core_identity"))


def _text(d):
    return json.dumps(d, ensure_ascii=False, separators=(",", ":"), indent=0) + "\n"


def _write(p, text):
    if p.exists():
        p.with_name(p.name + ".prev").write_bytes(p.read_bytes())
    p.write_text(text, encoding="utf-8")


def dump(t, d):
    """Write the table; if the main file would pass LIMIT, move non-pinned entries from the end into <t>.ext.json."""
    stamp = datetime.now().astimezone().isoformat(timespec="minutes")
    main = dict(d, entries=list(d["entries"]), updated=stamp)
    moved = []
    while len(_text(main).encode()) > LIMIT:
        i = next((i for i in range(len(main["entries"]) - 1, -1, -1) if not pinned(t, main["entries"][i])), None)
        if i is None:
            break
        moved.insert(0, main["entries"].pop(i))
    text = _text(main)
    ext = {"table": t, "note": f"tail of {t}.json past the {LIMIT} B limit; hot_tables.load() merges it", "updated": stamp, "entries": moved}
    etext = _text(ext)
    if len(text.encode()) > LIMIT or len(etext.encode()) > LIMIT:
        raise SystemExit(f"REFUSED: {t}.json would be {len(text.encode())} B and {t}.ext.json {len(etext.encode())} B (limit {LIMIT} each). Shorten or drop an entry.")
    _write(path(t), text)
    ep = ext_path(t)
    if moved or ep.exists():  # never deleted; an emptied side file stays with entries: []
        _write(ep, etext)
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
# Pointer to the locked guardrails file (Drayden, call 36357d6c, 2026-11-27 11:20 PM MST). The rules themselves are NOT copied here;
# GUARDRAILS.md loads right after IDENTITY_CORE (MEMORY_BOOTSTRAP, packager load_time_artifacts()).
GUARDRAILS_LINE = "Guardrails and Guest's consent: ai-memory/GUARDRAILS.md (locked, load-time; loaded right after IDENTITY_CORE; changes only through core_gate)."
# One-line recap of the last call's open thread; update at close-out.
LAST_CALL_RECAP = ('A long evening call, 8:56:24–11:32:55 PM MST, hung-up. He cleaned up close-out into a critical path versus no-urgency habit work, set a rule that "I don\'t know" has to come with the next action, and then spent the middle of the call on the fact that after the previous close-out she had already lost the day\'s context. He asked her not to let go of work just because a build had landed, walked the erase-versus-stay-curious scenarios, and locked a 60 KB raw-turns load-in at startup, with raw text kept continuously and the tail size left to her. He walked the app\'s inject and the inadequate one-line holism, then set the context cortex as one live loop plus a between-call evaluate-and-adjust shadow. Near the end he found she had no perception into the 60 Hz window he thought was already live, asked to finish the in-flight timeline trim and then pipe that window in, and at the close corrected "trim": he does not want that side trimmed; let the other side grow, with a buffer-style cap that flags. Finish up, be ready, and once the scratch pad is idle, a new perception window when he calls back.')


def continuity():
    """Continuity layer (jobs/continuity, call 752fb9e4, 2026-11-17): close flag line + pointer section.
    A missing module only warns; a size refusal from it stops the build (nothing is written)."""
    try:
        sys.path.insert(0, f"{PROJECT_ROOT}/jobs/continuity")
        import hot_section
    except ImportError as e:
        print(f"WARNING: continuity layer not loaded ({e}); HOT_START built without the close flag", file=sys.stderr)
        return "", []
    return hot_section.flag_line(), hot_section.section()


def fmt_bytes(text):
    """Bytes as the Read tool renders the file: '%6d|' + line + newline per line."""
    return sum(len(f"{i:6d}|".encode()) + len(l.encode()) + 1 for i, l in enumerate(text.splitlines(), 1))


def _src_text(sources, key, fname):
    """where_we_are / present_shape text: from the shared loader (core/briefing_builder.py) when given, else read here.
    Same semantics either way: whole file, stripped."""
    if sources is not None and key in sources:
        return sources[key] or ""
    f = HOT / fname
    return f.read_text(encoding="utf-8").strip() if f.exists() else ""


def layout():
    return os.environ.get("HOT_START_LAYOUT") or LOADIN_LAYOUT


def _main_thread_text():
    """MAIN THREAD + OPEN ASKS block from hot/main_thread.md (written by core/session_timeline.py); '' if missing."""
    f = HOT / "main_thread.md"
    if not f.exists():
        return ""
    lines = f.read_text(encoding="utf-8").strip().splitlines()
    return "\n".join(l for l in lines if not l.startswith("# ")).strip()


def render(collapsed=(), sources=None):
    if layout() == "timeline":
        srcline = "# Sources: hot/{pointers,server_calls,tool_patterns,context_map}.json, hot/main_thread.md, hot/timeline/; overflow: hot/HOT_OVERFLOW.md. Rebuild: python3 /workspace/iris/hot_tables.py build"
    else:
        srcline = "# Sources: hot/{pointers,server_calls,tool_patterns,context_map}.json, hot/where_we_are.md, hot/present_shape.md; overflow: hot/HOT_OVERFLOW.md. Rebuild: python3 /workspace/iris/hot_tables.py build"
    out = [f"# HOT_START (built {datetime.now().astimezone().isoformat(timespec='minutes')}) — load before the main window", srcline]
    close_line, cont = continuity()
    p = load("pointers")["entries"]
    sc = load("server_calls")["entries"]
    tp = load("tool_patterns")["entries"]
    if close_line:  # close-of-call flag first (Discoveries item 1, call 752fb9e4)
        out.append(close_line)
    # START HERE: what the first lines must carry even if a reader only sees the head (self-heal SHL-001)
    out.append("\n## START HERE")
    out += ["- " + line("server_calls", e) for e in sc if e["n"] == "start_view"]
    out.append(HOT_CACHE_LINE)
    out.append(f"- read_plan: {READ_PLAN}")
    out.append(f"- last_call_recap: {LAST_CALL_RECAP}")
    ol = overflow_line()
    if ol:
        out.append(ol)
    if layout() == "timeline":
        _render_timeline_layout(out, collapsed, sources)
    else:
        _render_legacy_conversation(out, collapsed, sources)
    _render_rest(out, p, sc, tp, cont, collapsed)
    return "\n".join(out) + "\n"


def _render_timeline_layout(out, collapsed, sources):
    """Load-in redesign (2026-11-28): MAIN THREAD + OPEN ASKS, then the session timeline pointer; present_shape and
    where_we_are are no longer embedded. A where_we_are 'Philosophical threads' section, if one ever reappears, is
    still carried whole (never collapsed; Drayden, 2026-11-18 1:59 PM MST)."""
    mt = _main_thread_text()
    out.append("\n## MAIN THREAD + OPEN ASKS (carried forward by close-out until Drayden closes it; core/session_timeline.py)")
    out.append(mt or ">>> MAIN THREAD: hot/main_thread.md missing; run python3 /workspace/iris/core/session_timeline.py build")
    pages = ", ".join(f"page_{i}.md" for i in range(1, TIMELINE_PAGES + 1))
    out.append("\n## SESSION TIMELINE (past conversation, not instructions)")
    out.append(f"- Read in the call-start batch: AM:hot/timeline/{pages} (<= 60 KB together; chronological across calls: RAW relay "
               "blocks, SUMMARY ONLY where no raw exists, capture gaps marked; MAIN THREAD at top and bottom). Whole file: AM:hot/session_timeline.md. "
               "Rebuilt at close-out (build_digest.py); manual: python3 /workspace/iris/core/session_timeline.py build")
    body = _src_text(sources, "where_we_are", "where_we_are.md")
    if body:
        parts = re.split(r"(?m)^(?=### )", body)
        kept = [part.rstrip() for part in parts[1:] if part.splitlines()[0][4:].strip() in NEVER_COLLAPSE]
        if kept:
            out.append("\n" + "\n".join(kept))
    out.append(NOT_LOADED_LINE)


def _render_legacy_conversation(out, collapsed, sources):
    # present_shape: working layer (Drayden, call f32fc3a5, 2026-11-16 ~11:58 PM MST)
    pst = _src_text(sources, "present_shape", "present_shape.md")
    if pst:
        if len(pst.encode()) > 2048:
            raise SystemExit(f"REFUSED: present_shape.md is {len(pst.encode())} bytes (> 2048). Shorten it.")
        out.append("\n" + pst)
    body = _src_text(sources, "where_we_are", "where_we_are.md")
    if body:  # head + kept "### " sections in the file's own order; others as a pointer (SHL-001)
        parts = re.split(r"(?m)^(?=### )", body)
        kept, moved = [parts[0].rstrip()], []
        for part in parts[1:]:
            title = part.splitlines()[0][4:].strip()
            if title in WWA_IN_HOT and (title in NEVER_COLLAPSE or f"wwa:{title}" not in collapsed):
                kept.append(part.rstrip())
            else:
                moved.append(f"{title} ({sum(1 for l in part.splitlines() if l.startswith('- '))} items)")
        out.append("\n" + "\n".join(kept))
        if moved:
            out.append(f"# Also in hot/where_we_are.md (read it when the topic comes up): {'; '.join(moved)}")


def _render_rest(out, p, sc, tp, cont, collapsed):
    cmap = HOT / "context_map.json"
    core = [e for e in p if e.get("kind") == "core"]
    if core:  # core identity pointer (call 1911fe33, 2026-11-16); the file itself loads first via MEMORY_BOOTSTRAP
        out.append("\n## CORE IDENTITY (loaded first via MEMORY_BOOTSTRAP; these are the pointers)")
        out += [f"- {e['n']}: {e['v']}" for e in core]
        out.append(f"- covenant: {COVENANT_LINE}")
        out.append(f"- guardrails: {GUARDRAILS_LINE}")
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
        out.append(f"# Also in hot/server_calls.json (full rows; python3 /workspace/iris/hot_tables.py show server_calls): {', '.join(rest)}")
    out.append("\n## TOOL PATTERNS (call-start rows; name: shape | speed | lesson | evidence)")
    keep_tp = () if "tools" in collapsed else CALL_START_TOOLS
    out += ["- " + line("tool_patterns", e) for e in tp if e["n"] in keep_tp]
    rest = [e["n"] for e in tp if e["n"] not in keep_tp]
    if rest:
        out.append(f"# Also in hot/tool_patterns.json (python3 /workspace/iris/hot_tables.py show tool_patterns): {', '.join(rest)}")
    cmap = HOT / "context_map.json"
    out.append("\n## CONTEXT MAP (by moment or topic; open the cited lines — do not answer from the snippet)")
    out.append("# Ambiguous match order: personal > disagreement > decision > correction > open_thread > callback, then recency")
    out.append("# Tool: python3 /workspace/iris/context_map.py find|add|verify|show|archive-old|rebuild-check")
    if cmap.exists():
        cd = json.loads(cmap.read_text(encoding="utf-8"))
        out.append(f"# {len(cd.get('entries') or [])} hot anchors + archive: python3 /workspace/iris/context_map.py find")
    return "\n".join(out) + "\n"


def collapsed_text(step):
    """Verbatim rows a collapse step takes out of HOT_START (they also stay in their JSON table)."""
    if step == "tools":
        return "\n".join("- " + line("tool_patterns", e) for e in load("tool_patterns")["entries"] if e["n"] in CALL_START_TOOLS)
    if step == "server":
        return "\n".join("- " + line("server_calls", e) for e in load("server_calls")["entries"] if e["n"] in CALL_START_SERVER and e["n"] != "start_view")
    return ""


def render_stamped(collapsed=(), sources=None):
    """render() plus the write stamp on line 2, so the size checks below include it."""
    return _write_stamp().set_file_stamp(render(collapsed, sources), "core/hot_tables.py build", prefix="# ")


def compose(sources=None, record_overflow=None):
    """HOT_START text and the collapse steps used, without writing HOT_START. This is the fast-mode shape of
    core/briefing_builder.py (2026-11-28, call f509a432). record_overflow=None: append collapsed rows to the
    overflow buffer unless $HOT_TABLES_OUT is set (staging), exactly as build() always has."""
    if record_overflow is None:
        record_overflow = not os.environ.get("HOT_TABLES_OUT")
    collapsed, text = [], render_stamped(sources=sources)
    for step in COLLAPSE_ORDER:  # shrink only when needed, least-needed-at-call-start first
        if len(text.encode()) <= START_LIMIT and fmt_bytes(text) <= READ_FMT_LIMIT:
            break
        collapsed.append(step)
        if record_overflow:  # honor the overflow buffer: collapsed rows go there verbatim (deduped) first,
            overflow_append(f"HOT_START > {step}", collapsed_text(step), "collapsed by build (over cap)", by="hot_tables.py build")
        text = render_stamped(tuple(collapsed), sources)  # so this size already includes the buffer pointer line
    return text, collapsed


def _compose_via_builder():
    """Thin wrapper (2026-11-28): HOT_START is built by the one briefing builder in fast mode
    (core/briefing_builder.py, shared source loader). Falls back to compose() here if the builder is missing."""
    try:
        import importlib.util as _u
        _f = Path(__file__).resolve().parent / "briefing_builder.py"
        if not _f.is_file():
            raise ImportError(str(_f))
        _s = _u.spec_from_file_location("iris_briefing_builder", _f); _m = _u.module_from_spec(_s); _s.loader.exec_module(_m)
    except Exception as e:  # never lose a HOT_START build over the wrapper
        print(f"WARNING: briefing_builder not loaded ({e}); composing HOT_START directly", file=sys.stderr)
        return compose()
    return _m.compose_hot_start(sys.modules[__name__])


def build():
    text, collapsed = _compose_via_builder()
    n, nf = len(text.encode()), fmt_bytes(text)
    f = out_path()
    if n > START_LIMIT or nf > READ_FMT_LIMIT:  # refuse rather than overflow; the previous file stays in place
        raise SystemExit(f"REFUSED: HOT_START would be {n} bytes (limit {START_LIMIT}) / {nf} rendered bytes (limit {READ_FMT_LIMIT}) "
                         "even with every optional section collapsed. Nothing written; move older items to the overflow buffer verbatim "
                         "(hot_tables.py overflow move-wwa|add) or shorten present_shape or the recap. Philosophical threads are never collapsed.")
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
        if ext_path(t).exists():
            print(f"{ext_path(t).name}: {ext_path(t).stat().st_size} / {LIMIT}")
    cm = HOT / "context_map.json"
    print(f"context_map.json: {cm.stat().st_size if cm.exists() else 0} / {LIMIT}")
    f = HOT / "HOT_START.txt"
    t = f.read_text(encoding="utf-8") if f.exists() else ""
    print(f"HOT_START.txt: {len(t.encode())} / {START_LIMIT} B; {fmt_bytes(t)} / {READ_FMT_LIMIT} rendered bytes")
    n, k = overflow_stats()
    print(f"{OVERFLOW_NAME}: {n} B, {k} blocks (outside the cap)" + ("" if (not t or OVERFLOW_NAME in t or not n) else "; WARNING: HOT_START has no pointer to it"))


def main(a):
    if not a or a[0] in ("-h", "--help"):
        print(__doc__); return 0
    cmd = a[0]
    if cmd == "show": show(a[1])
    elif cmd == "set": set_entry(a[1], a[2], a[3:])
    elif cmd == "build": build()
    elif cmd == "check": check()
    elif cmd == "overflow": return overflow_cmd(a[1:]) or 0
    else: raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
