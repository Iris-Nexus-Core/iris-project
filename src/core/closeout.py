#!/usr/bin/env python3
"""Close-out driver (code review E-1; roadmap Decision 7 / Phase 3). Approved by Drayden 2026-11-24 5:05 PM MST (t2623u).
Two-stage close-out: Drayden, live call 77659293, 2026-11-28 9:11 PM MST (t3153u).

One notes file, written by Iris in one step, plus one command, replaces the ~80 model steps of a manual close-out.
Stage 1 (`run`) is the CRITICAL PATH at hang-up: only the steps the next call depends on, model-free, about half a
second, run first so calls can be as close together as possible. It takes the backups, runs those steps in the
required order through the existing commands, puts the habit-only logging steps on an on-disk queue, verifies, and
prints a short status. Stage 2 (`drain`) applies the queued logging steps later, oldest first, with no urgency: a
detached drain starts right after every successful stage 1, and any later close-out or `closeout.py drain` picks up
whatever is still pending. A queued item that fails stays queued and is logged; it never fails a call's close-out.
Nothing ever edits a raw transcript; SUMMARIES.md, Wins, the journal, observations and HOT_OVERFLOW.md are only
appended to (prefix hash checked after every write).

  closeout.py run <call8> --notes notes.md                 LIVE close-out (needs config/closeout_driver.json enabled=true)
  closeout.py run <call8> --notes notes.md --scratch       SHADOW: fresh scratch copy of the tree, run there (any toggle)
  closeout.py run <call8> --notes notes.md --root DIR --shadow   SHADOW in an existing copy (never the live root)
  closeout.py run ... --resume                             continue the newest failed run of that call from its failed step
  closeout.py run ... --drain detached|inline|off          stage 2 after a successful stage 1 (default detached;
                                                           env CLOSEOUT_DRAIN overrides the default). inline = drain in
                                                           this process after the critical path is timed and verified
  closeout.py drain [--root DIR] [--max 8]                 stage 2: apply up to N pending queued steps, oldest first
                                                           (one drain at a time; live root needs the toggle ON)
  closeout.py queue [--root DIR]                           queue status (read-only)
  closeout.py compare --driver <run-dir> --manual <reviews/closeout-<call8>-<date>> [--manual-root DIR]
                                                           side-by-side diff of driver outputs vs a manual close-out
  closeout.py deps [--root DIR]                            dependency check (scripts, subcommands, markers); read-only
  closeout.py template <call8>                             print a notes skeleton (stdout); the latest solo-window
                                                           notices go to stderr so the skeleton itself is unchanged
  closeout.py solo-notices [--n 3] [--json]                latest solo contemplation window summaries (read-only;
                                                           mechanical records from jobs/thinking-box/solo_window.py)

STAGE 1, critical path (in this order; the 11 real-dependency steps, plus overflow, defer and verify):
  00 preflight   toggle/mode, deps, live-call guard (refuses for real if the close-out buffer watcher or an app
                 call record shows a live call for a different call), notes (ALL sections validated here, including
                 WINS and the JOURNAL open question, so a deferred item never fails on bad notes), official log
                 secured, not closed yet. Takes the queue write lock for the whole stage (a drain never interleaves).
  01 backups     every file the run may touch -> <run>/pre-edit-copies/ (+ sha256 list); per-step copies later
  02 relay dump  relay_closeout.py dump <call8>        (app call record -> transcripts/relay/<call8>.relay.txt)
  03 summary     archive_call.py summary <log> | relay_closeout.py summary <call8> (relay-only)
  04 pointer     '## relay-<call8> | ...' pointer block when an official log and a relay dump both exist
  05 close-flag  archive_call.py close-flag <log> --call-id <call8> --ended <relay end>
  06 overflow    hot_tables.py overflow add <section> (OVERFLOW sections and text the where_we_are scrub removed).
                 Kept on the critical path on purpose: step 07 rewrites where_we_are.md and drops that text from the
                 live file, so it is saved verbatim to HOT_OVERFLOW.md BEFORE the trim, and HOT_START (step 10) reports
                 the overflow size and block count. Usually 0-2 small appends.
  07 where_we_are  the whole file is rewritten from the notes (live items only; no Design decisions / Philosophical
                 tail; scrub_wwa_head enforces Drayden's 2026-11-27 11:22 PM MST rule, call 36357d6c, that those live
                 in IDENTITY_CORE Layer 2 / Layer 3)
  08 present_shape (<= 2,048 B)
  09 recap       LAST_CALL_RECAP in core/hot_tables.py (syntax and value verified)
  10 hot_start   hot_tables.py build (<= 13,000 B raw / 13,800 rendered; the script refuses otherwise)
  11 digest      ai-memory/build_digest.py  (LAST memory write)
  12 defer       enqueue the habit-only steps for this call in jobs/closeout-driver/queue/deferred.jsonl
                 (core/closeout_queue.py; idempotent, one item per call and step; writes only the queue)
  13 verify      archive_call.py digest-check, core_gate.py check, unclosed_calls.py, hot_tables.py check,
                 context_map.py verify, self_heal_log.py check (run in parallel; all read-only), and the driver's own
                 invariants, including "every deferred item of this call is on the queue". Verify never requires
                 a deferred step's output.

STAGE 2, deferred queue (habit-only data-gathering instruments, not cleanup; drained oldest first, no urgency):
  addenda        SUMMARIES_ADDENDA section, appended later as its own dated block ('## addendum-<call8> | <time>'
                 then '### Addendum ...'), after whatever is last in SUMMARIES.md; existing text is never rewritten
  wins           Wins_and_Misses_Log.md append
  journal        contemplation/journal.md append. With config/thinking_box.json contemplation_via_beat_loop true and a
                 running box that has the code (run/capabilities.json), the filled JOURNAL text is first walked through
                 the thinking box's beat loop, one sentence/line per beat at 60 Hz (jobs/thinking-box/contemplation_walk.py,
                 Drayden, call cab8967e, 2026-11-25 1:22 AM MST); the walked text must come back byte-identical and is
                 then appended exactly as before. Otherwise (toggle off, box down or old code, shadow run, timeout)
                 the same text is appended directly and a warning says why. Content is identical either way.
                 Before writing the JOURNAL section, read `closeout.py solo-notices` (also printed to stderr by
                 `template`): what the model-free solo window noticed since the last contemplation, so the
                 language comes after the noticing (Drayden, call f73d47a4, 2026-11-25 ~11:07 PM MST). Read-only.
                 Every JOURNAL entry must end with its own open question that arose from that call, not a repeat
                 (Drayden, 2026-11-28, t3005u). The last real line must be 'Open question: ...' or
                 '**Open question for next time.** ...'; preflight refuses otherwise, so the solo window has a
                 fresh seed (it gets it when the drain writes the entry, normally seconds after stage 1).
  observations   experiments/epicenter-snapshot-injection/observations.md append (optional)
  epicenter      CHECK ONLY. The epicenter daemon already closes the buffer at hang-up. If the live buffer holds
                 this call and is already closed, nothing is run; if it holds this call and is NOT closed, it is
                 closed (epicenter.py close); if it holds another call, or only a dated closed copy exists, nothing
                 is run and the finding is recorded.
Retired: the WARM step (2026-11-28, call 5221603d). A leftover === WARM === block in an old notes file is tolerated:
ignored with a logged warning, never run (RETIRED_SECTIONS).
A pre-two-stage FAILED run resumed with this code: any of its deferred steps already done is not queued again.
Nothing is sent, nothing is wired into the live voice loop, and the manual close-out is unchanged and always available.
"""
from __future__ import annotations

import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (Stage 2/7 convention)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)

import argparse
import ast
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

LIVE_ROOT: Path = Path(_PM.PROJECT_ROOT).resolve()
# Deferred queue (two-stage close-out, 2026-11-28): the module next to this file, so a shadow run uses the same code.
_QS = _ilu.spec_from_file_location("iris_closeout_queue", Path(__file__).resolve().parent / "closeout_queue.py")
cq = _ilu.module_from_spec(_QS); _QS.loader.exec_module(cq)


def _rel(p) -> Path:
    return Path(p).resolve().relative_to(Path(_PM.PROJECT_ROOT).resolve())


# Folder names come from paths.py, so a later move is a one-line change there.
R_CORE, R_JOBS, R_MEM = _rel(_PM.CORE), _rel(_PM.JOBS), _rel(_PM.AI_MEMORY)
R_TR, R_HOT = _rel(_PM.TRANSCRIPTS), _rel(_PM.HOT)
REL = {
    "summaries": R_TR / "summaries" / "SUMMARIES.md",
    "manifest": R_TR / "MANIFEST.jsonl",
    "raw": R_TR / "raw",
    "relay": R_TR / "relay",
    "wins": Path("research") / "wins-misses" / "Wins_and_Misses_Log.md",
    "journal": R_MEM / "contemplation" / "journal.md",
    "observations": Path("experiments") / "epicenter-snapshot-injection" / "observations.md",
    "where_we_are": R_HOT / "where_we_are.md",
    "present_shape": R_HOT / "present_shape.md",
    "hot_start": R_HOT / "HOT_START.txt",
    "overflow": R_HOT / "HOT_OVERFLOW.md",
    "close_flag": R_HOT / "last_call_closed.json",
    "digest": R_HOT / "near_field_digest.txt",
    "epicenter": R_HOT / "epicenter.md",
    "epicenter_closed": R_HOT / "epicenter_closed",
    "hot_tables": R_CORE / "hot_tables.py",
}
SCRIPTS = {
    "archive_call": R_CORE / "archive_call.py",
    "hot_tables": R_CORE / "hot_tables.py",
    "epicenter": R_CORE / "epicenter.py",
    "core_gate": R_CORE / "core_gate.py",
    "context_map": R_CORE / "context_map.py",
    "build_digest": R_MEM / "build_digest.py",
    "relay_closeout": R_JOBS / "freshness-gate" / "relay_closeout.py",
    "unclosed_calls": R_JOBS / "freshness-gate" / "unclosed_calls.py",
    "close_flag": R_JOBS / "continuity" / "close_flag.py",
    "self_heal": R_JOBS / "base-agent" / "self_heal_log.py",
}
OPTIONAL_SCRIPTS = ("self_heal", "context_map")
# Subcommands each script must offer (checked by `deps`, read from the script text, nothing is run).
SUBCOMMANDS = {
    "archive_call": ("summary", "close-flag", "digest-check", "core-check"),
    "relay_closeout": ("dump", "summary"),
    "hot_tables": ("build", "check", "overflow"),
    "epicenter": ("close",),
    "core_gate": ("check",),
}
APPEND_ONLY = ("summaries", "wins", "journal", "observations", "overflow", "manifest")
WWA_MARKER = "### Design decisions"
# Guardrails and Guest's consent live only in ai-memory/GUARDRAILS.md (locked, load-time; Drayden, call 36357d6c, 2026-11-27
# 11:20 PM MST). where_we_are.md carries one pointer line instead; the close-out driver adds it and moves any guardrail
# sentence a head accidentally restates to HOT_OVERFLOW.md (verbatim, with a warning) so it is never silently re-inserted.
GUARD_POINTER = "Guardrails and Guest's consent: ai-memory/GUARDRAILS.md (locked, load-time)."
LAYER_POINTER = "Standing talk preferences and philosophical threads: IDENTITY_CORE.md Layer 2 / Layer 3 (load-time)."
# Legacy tail headings. They no longer belong in where_we_are.md (Drayden, call 36357d6c, 11:22 PM MST,
# 2026-11-27): preferences live in IDENTITY_CORE Layer 2, philosophical threads in Layer 3. The driver
# rewrites the whole file and moves any leftover section to HOT_OVERFLOW.md. The marker is optional;
# its absence is not an error.
WWA_LEGACY_SECTIONS = ("### Design decisions", "### Philosophical threads")
GUARD_PATTERNS = [re.compile(x, re.I) for x in (
    r"guest'?s? (speech[- ]layer )?consent", r"\bguest_here\b", r"\bethics boundary\b", r"\bpersonb guard\b",
    r"\bdo not contact (personb|persond|persone)\b", r"\bcontact no one\b", r"\bdo not contact anyone\b", r"changes on the pc (still )?need", r"\bsend nothing\b", r"\bdo not delete (the )?iriscall\b",
    r"\b(model|capture-fix|cognitive-arch)\b[^.]{0,40}\boff\b", r"\bcloning personf\b|\bclone personf\b|assume xai terms",
    r"\bvia core_gate only\b|\bcore_gate only\b", r"\bBH-20\b", r"never interrupt drayden mid-utterance",
    r"audio (may leave|leaving) the pc", r"\bvoiceprint", r"power of attorney", r"\bpatent intention\b",
    r"subscription-only", r"never names a speaker",
)]
RECAP_START, RECAP_END = "LAST_CALL_RECAP = ", "\n\n\ndef continuity()"
PRESENT_SHAPE_CAP, START_LIMIT = 2048, 13000
REQUIRED_SECTIONS = ("SUMMARY", "WINS", "WHERE_WE_ARE", "PRESENT_SHAPE", "LAST_CALL_RECAP", "JOURNAL")
OPTIONAL_SECTIONS = ("SUMMARIES_ADDENDA", "OBSERVATIONS")
# Retired 2026-11-28 (call 5221603d): a leftover === WARM === block is ignored, not refused, and never run.
RETIRED_SECTIONS = ("WARM",)
REQUIRED_FIELDS = ["Intent", "Decisions", "Open threads", "Feel of the call", "Side conversations", "Personal/contentious"]
ID_RE = re.compile(r"^[0-9a-f]{8}$")
EPI_RE = re.compile(r"^# EPICENTER \(call (\S+) \|.*?\| state (\w+)", re.M)
VOICE_CALLS_DEFAULT = Path("/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls")
SCRATCH_PARENT = Path(os.environ.get("CLOSEOUT_SCRATCH_PARENT", "/workspace/closeout-scratch"))
# What a scratch copy needs: the scripts the driver calls and the data they read or write.
SCRATCH_ENTRIES = ("paths.py", "config", str(R_CORE), str(R_MEM), "perception",
                   str(R_JOBS / "freshness-gate"), str(R_JOBS / "continuity"), str(R_JOBS / "base-agent"),
                   str(R_JOBS / "closeout-buffer"), str(R_JOBS / "closeout-driver"),
                   "experiments/epicenter-snapshot-injection", "research/wins-misses")
# Stage 1, the critical path (two-stage close-out, Drayden, call 77659293, 2026-11-28 9:11 PM MST, t3153u).
STEPS = ["preflight", "backups", "relay_dump", "summary", "pointer", "close_flag", "overflow",
         "where_we_are", "present_shape", "recap", "hot_start", "digest", "defer", "verify"]
# Stage 2: habit-only logging steps, queued by `defer` and applied later by `drain` (oldest first, no urgency).
DEFERRED_STEPS = cq.DEFERRED_STEPS  # ("addenda", "wins", "journal", "observations", "epicenter")
DEFERRED_SECTION = {"addenda": "SUMMARIES_ADDENDA", "wins": "WINS", "journal": "JOURNAL", "observations": "OBSERVATIONS"}
DEFERRED_TARGET = {"addenda": "summaries", "wins": "wins", "journal": "journal", "observations": "observations"}
DRAIN_MAX_DEFAULT = 8  # a little more than one call's worth (at most 5 items per call), so a backlog shrinks
WRITE_LOCK_WAIT_S = 10.0  # stage 1 waits at most this long for a drain's single append to finish


class Refused(SystemExit):
    pass


# ---------------------------------------------------------------- small helpers
def _write_stamp():
    """core/write_stamp.py, found next to this script's tree (stamps: real MST time at write, never backdated)."""
    import importlib.util as _u
    for _d in Path(__file__).resolve().parents:
        _f = _d / "core" / "write_stamp.py"
        if _f.is_file():
            _s = _u.spec_from_file_location("iris_write_stamp", _f); _m = _u.module_from_spec(_s); _s.loader.exec_module(_m)
            return _m
    raise ImportError("core/write_stamp.py not found")


def now():
    return datetime.now().astimezone()


def stamp_human(t):
    tz = "MST" if t.utcoffset().total_seconds() == -25200 else t.strftime("%z")
    return t.strftime("%Y-%m-%d %-I:%M %p ") + tz


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def fsha(p: Path):
    return sha(p.read_bytes()) if p.is_file() else None


def toggle_config_path():
    return Path(os.environ.get("CLOSEOUT_DRIVER_CONFIG", LIVE_ROOT / "config" / "closeout_driver.json"))


def driver_enabled() -> bool:
    env = os.environ.get("CLOSEOUT_DRIVER_ENABLED", "").strip()
    if env in ("0", "1"):
        return env == "1"
    try:
        return bool(json.loads(toggle_config_path().read_text(encoding="utf-8"))["closeout_driver"]["enabled"])
    except (OSError, ValueError, KeyError, TypeError):
        return False  # missing or unreadable config = OFF (safe default)


def events_path(root: Path) -> Path:
    return Path(os.environ.get("CLOSEOUT_DRIVER_EVENTS", root / R_JOBS / "closeout-driver" / "logs" / "events.jsonl"))


def voice_calls_dir() -> Path:
    return Path(os.environ.get("CLOSEOUT_VOICE_CALLS", os.environ.get("RELAY_CLOSEOUT_RELAY_DIR", VOICE_CALLS_DEFAULT)))


def watcher_run_dir() -> Path:
    return Path(os.environ.get("CLOSEOUT_WATCH_RUN_DIR", LIVE_ROOT / R_JOBS / "closeout-buffer" / "run"))


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# ---------------------------------------------------------------- guardrail scrub
def _strip_legacy_wwa_sections(text: str):
    """Cut '### Design decisions' and '### Philosophical threads' sections (to the next ### or end).
    Returns (clean, removed_blocks)."""
    removed = []
    lines = text.split("\n")
    out, skip, buf, title = [], False, [], None
    for line in lines:
        if line.startswith("### ") and line.strip() in WWA_LEGACY_SECTIONS:
            if skip and buf:
                removed.append((title, "\n".join(buf).rstrip()))
            skip, buf, title = True, [line], line.strip()
            continue
        if skip and line.startswith("### "):
            removed.append((title, "\n".join(buf).rstrip()))
            skip, buf, title = False, [], None
        if skip:
            buf.append(line)
        else:
            out.append(line)
    if skip and buf:
        removed.append((title, "\n".join(buf).rstrip()))
    return "\n".join(out), removed


def _ensure_pointer(lines: list[str], pointer: str, after: str | None = None) -> list[str]:
    """Leave a pointer where it is if it already appears once; otherwise place it under the title,
    or immediately after the 'after' pointer line when that is present."""
    if sum(1 for l in lines if l.strip() == pointer) == 1:
        return lines
    lines = [l for l in lines if l.strip() != pointer]
    if after:
        for i, l in enumerate(lines):
            if l.strip() == after:
                lines.insert(i + 1, pointer)
                return lines
    for i, l in enumerate(lines):
        if l.startswith("## "):
            lines.insert(i + 1, pointer)
            return lines
    lines.insert(0, pointer)
    return lines


def scrub_wwa_head(head: str):
    """Return (clean_head, removed). Pure. Strips sentences that restate GUARDRAILS.md content,
    strips leftover Design decisions / Philosophical threads sections, and makes sure the
    GUARDRAILS and IDENTITY_CORE Layer 2/3 pointer lines are present once.
    'removed' lists verbatim sentences or whole sections taken out (the caller moves them to HOT_OVERFLOW.md)."""
    head, legacy = _strip_legacy_wwa_sections(head)
    removed = []
    for title, body in legacy:
        removed.append(body)
    out = []
    for line in head.split("\n"):
        s = line.strip()
        if s in (GUARD_POINTER, LAYER_POINTER) or s.startswith("### ") or not s:
            out.append(line)
            continue
        m = re.match(r"^(\s*(?:[-*]\s+|#\s+)?)(.*)$", line)
        prefix, body = m.group(1), m.group(2)
        sents = re.split(r"(?<=[.!?])\s+", body)
        keep = [x for x in sents if not any(rx.search(x) for rx in GUARD_PATTERNS)]
        gone = [x for x in sents if x not in keep]
        if not gone:
            out.append(line)
            continue
        removed.append(line if not keep else " ".join(gone))
        if keep and len(" ".join(keep)) > 3:
            out.append(prefix + " ".join(keep))
    out = _ensure_pointer(out, GUARD_POINTER)
    out = _ensure_pointer(out, LAYER_POINTER, after=GUARD_POINTER)
    return "\n".join(out), removed



# ---------------------------------------------------------------- notes
def parse_notes(text: str):
    """Header 'key: value' lines, then '=== NAME ===' sections. 'OVERFLOW: <section> | <reason>' may repeat."""
    head, sections, overflow = {}, {}, []
    cur, buf = None, []

    def flush():
        if cur is None:
            return
        body = "\n".join(buf).strip("\n")
        if cur.startswith("OVERFLOW:"):
            label, _, reason = cur[len("OVERFLOW:"):].partition("|")
            overflow.append({"section": label.strip(), "reason": reason.strip(), "text": body})
        else:
            if cur in sections:
                raise Refused(f"REFUSED: notes section {cur} appears twice")
            sections[cur] = body
    for line in text.splitlines():
        m = re.match(r"^=== (.+?) ===\s*$", line)
        if m:
            flush()
            cur, buf = m.group(1).strip(), []
            continue
        if cur is None:
            if line.strip() and not line.lstrip().startswith("#"):
                k, _, v = line.partition(":")
                head[k.strip().lower()] = v.strip()
        else:
            buf.append(line)
    flush()
    ignored = []
    for name in RETIRED_SECTIONS:
        if name in sections:
            ignored.append(name)
            sections.pop(name)
    unknown = [s for s in sections if s not in REQUIRED_SECTIONS + OPTIONAL_SECTIONS]
    if unknown:
        raise Refused(f"REFUSED: unknown notes sections: {', '.join(unknown)}")
    return head, sections, overflow, ignored


def fill(text: str, ctx: dict) -> str:
    for k, v in ctx.items():
        text = text.replace("{" + k + "}", v)
    return text


# Keep in sync with jobs/thinking-box/solo_window.py OPEN_RE
OPEN_QUESTION_RE = re.compile(r"^\s*\**\s*open questions?(?: for (?:next time|later|tomorrow))?\s*[:.]\s*\**\s*(.+)$", re.I)


def journal_closing_question(text):
    """The question text if the last real journal line is a non-empty Open question; else None.

    Blank lines and '# ' comments are ignored; '## ' headings count as real lines and are not questions.
    """
    for ln in reversed((text or "").splitlines()):
        s = ln.strip()
        if not s:
            continue
        if s.startswith("#") and not s.startswith("##"):
            continue
        m = OPEN_QUESTION_RE.match(s)
        if m and m.group(1).strip():
            return m.group(1).strip()
        return None
    return None


def journal_ends_with_open_question(text):
    return bool(journal_closing_question(text))


def template(call8):
    return f"""call: {call8}
log: auto
# log: call-YYYY-MM-DD-NN.txt (official log secured by archive_call.py sync), 'none' for a relay-only close-out, or 'auto'
ended: auto
# ended: the app hang-up time from the relay dump (default), or e.g. 2026-11-24 4:38:32 PM MST
# Placeholders filled at write time (never backdated): {{STAMP}} {{ISO}} {{CALL8}} {{LOG}}
=== SUMMARY ===
# This block is call {{CALL8}}. ...
### Intent
### Decisions
### Open threads
### Feel of the call
### Side conversations
### Personal/contentious
### Record
=== SUMMARIES_ADDENDA ===
(optional; deferred: appended later, verbatim, as its own dated '## addendum-<call8>' block, e.g. a NOTE ending with ---)
=== WINS ===
## {{STAMP}} — Close-out, call {{CALL8}} / official {{LOG}} ...
=== WHERE_WE_ARE ===
## WHERE WE ARE (date, close-out of {{CALL8}}; live items only)
# The driver rewrites the WHOLE file from this block. Do not include ### Design decisions or ### Philosophical threads
# (those live in IDENTITY_CORE.md Layer 2 / Layer 3). If they appear here, the driver moves them to HOT_OVERFLOW.md.
# Do NOT restate guardrails or Guest's consent here: they live in ai-memory/GUARDRAILS.md (locked, load-time). The driver adds
# the GUARDRAILS and Layer 2/3 pointer lines itself and moves any guardrail sentence it finds here to HOT_OVERFLOW.md with a warning.
# Enriched style is accepted: free text; '- ' bullets under ### Next call / ### Open threads, each one fact plus an optional
# 'Why:' or 'Context:' sentence; mark expiries as '[until ...]'. Target about 800-1,200 tokens, and stay at or under about 1,500 (4 chars/token).
# Do not repeat current-call turns or status (hot/epicenter.md carries those). Put 'Waiting on Drayden:' and 'Goal:' bullets
# inside ### Open threads (only Open threads reach HOT_START).
=== PRESENT_SHAPE ===
# Present shape (close-out of {{CALL8}}, {{STAMP}})
=== LAST_CALL_RECAP ===
call {{CALL8}} / official {{LOG}} ... (one paragraph)
=== JOURNAL ===
## date, about time (after call {{CALL8}})
# Required: end this entry with its own open question that arose from this call, not a repeat of an earlier one.
# The last line must be a genuine question, in one of these forms so the solo window can pick it as a seed:
#   Open question: ...
#   **Open question for next time.** ...
Open question:
=== OBSERVATIONS ===
(optional) ## {{STAMP}} — ... for call {{CALL8}}
=== OVERFLOW: where_we_are.md > Open threads | replaced at close-out of {{CALL8}} ===
(optional, repeatable: text moved verbatim to HOT_OVERFLOW.md before the trim)
"""


def solo_notices(n=3, as_json=False, solo_dir=None):
    """Latest solo-window summaries as text (or JSON). Read-only; never raises (returns a one-line note instead)."""
    try:
        mod_file = LIVE_ROOT / "jobs" / "thinking-box" / "solo_window.py"
        job = str(mod_file.parent)
        added = job not in sys.path
        if added:
            sys.path.insert(0, job)  # solo_window imports awareness_loop from its own folder
        try:
            spec = _ilu.spec_from_file_location("iris_solo_window", mod_file)
            mod = _ilu.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            if added:
                sys.path.remove(job)
        rows = mod.latest_summaries(solo_dir, n)
        return json.dumps(rows, ensure_ascii=False, indent=1) if as_json else mod.brief(rows)
    except Exception as e:
        return f"(solo-window notices unavailable: {type(e).__name__})"


# ---------------------------------------------------------------- dependency check
def deps(root: Path):
    problems, notes = [], []
    for k, rel in SCRIPTS.items():
        p = root / rel
        if not p.is_file():
            (notes if k in OPTIONAL_SCRIPTS else problems).append(f"missing script {rel}")
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        for sub in SUBCOMMANDS.get(k, ()):
            if f'"{sub}"' not in txt:
                problems.append(f"{rel} has no '{sub}' subcommand")
    ht = root / REL["hot_tables"]
    if ht.is_file():
        t = ht.read_text(encoding="utf-8")
        if t.count(RECAP_START) != 1 or RECAP_END not in t:
            problems.append("core/hot_tables.py LAST_CALL_RECAP markers not found exactly once")
    wwa = root / REL["where_we_are"]
    if not wwa.is_file():
        problems.append(f"missing {REL['where_we_are']}")
    for k in ("summaries", "manifest", "wins", "journal", "present_shape", "hot_start"):
        if not (root / REL[k]).is_file():
            problems.append(f"missing {REL[k]}")
    if not (root / "paths.py").is_file():
        problems.append("missing paths.py")
    return problems, notes


# ---------------------------------------------------------------- live-call guard
def live_calls():
    """{call8: reason} for calls that look live right now (close-out buffer watcher pid alive, or an app record with no end)."""
    out = {}
    rd = watcher_run_dir()
    if rd.is_dir():
        for pf in rd.glob("*.pid"):
            try:
                pid = int(pf.read_text().strip())
            except (OSError, ValueError):
                continue
            if pid_alive(pid):
                out[pf.stem[:8]] = f"close-out buffer watcher pid {pid} alive ({pf})"
        cur = rd / "current_call"
        if cur.is_file():
            c = cur.read_text().strip()[:8]
            if c and (rd / f"{c}.pid").is_file() and c not in out:
                try:
                    if pid_alive(int((rd / f"{c}.pid").read_text().strip())):
                        out[c] = f"run/current_call names {c}"
                except (OSError, ValueError):
                    pass
    vc = voice_calls_dir()
    if vc.is_dir():
        cutoff = datetime.now().timestamp() - 3 * 3600
        for f in vc.glob("call-*.json"):
            try:
                if f.stat().st_mtime < cutoff:
                    continue
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if d.get("startedAtMs") and not d.get("endedAtMs"):
                out.setdefault(f.name[5:13], f"app call record {f.name} has no end yet")
    return out


# ---------------------------------------------------------------- runner
_LOG_LOCK = threading.Lock()  # verify runs its read-only checks in threads; one commands.log writer at a time


class Run:
    def __init__(self, call8, notes_path, root: Path, shadow: bool, run_dir: Path, args):
        self.call8, self.root, self.shadow, self.run_dir, self.args = call8, root, shadow, run_dir, args
        self.notes_path = Path(notes_path) if notes_path else None
        self.t0 = now()
        self.ctx = {}
        self.gaps, self.warnings, self.results = [], [], {}
        self.state_file = run_dir / "state.json"
        self.state = {"call8": call8, "root": str(root), "shadow": shadow, "done": [], "status": "running",
                      "started": self.t0.isoformat(timespec="seconds")}
        self.log_live = (not shadow) and driver_enabled()
        self.args_resume = bool(getattr(args, "resume", False))

    # -- logging
    def event(self, kind, **kw):
        row = {"at": now().isoformat(timespec="seconds"), "call8": self.call8, "event": kind, **kw}
        self.run_dir.mkdir(parents=True, exist_ok=True)
        with open(self.run_dir / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        if self.log_live:  # live event log only while the toggle is ON
            p = events_path(self.root)
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def save_state(self):
        self.state["gaps"], self.state["warnings"], self.state["results"] = self.gaps, self.warnings, self.results
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(self.state, indent=1, ensure_ascii=False), encoding="utf-8")

    def p(self, key) -> Path:
        return self.root / REL[key]

    def script(self, key) -> Path:
        return self.root / SCRIPTS[key]

    def env_root(self) -> str:
        """Root string handed to the scripts. A shadow root gets a symlink alias as long as the live root path, because
        HOT_START renders project paths and its 13,000 B cap must see the same sizes as a live build (2026-11-24 dry run)."""
        if not self.shadow or len(str(self.root)) == len(str(LIVE_ROOT)):
            return str(self.root)
        n = len(str(LIVE_ROOT)) - len("/tmp/co")
        if n < 6:
            return str(self.root)
        alias = Path("/tmp") / ("co" + sha(str(self.root).encode())[:n])
        if not (alias.is_symlink() and os.readlink(alias) == str(self.root)):
            if alias.is_symlink():
                alias.unlink()
            os.symlink(str(self.root), alias)
        self.state["root_alias"] = str(alias)
        return str(alias)

    def sh(self, key, *argv, stdin=None, ok=(0,)):
        env = dict(os.environ, IRIS_PROJECT_ROOT=self.env_root(), PYTHONDONTWRITEBYTECODE="1")
        env.pop("XAI_API_KEY", None)
        if self.shadow:
            env["HOT_CACHE_DISABLE"] = "1"  # shadow/test runs never write the live hot cache (2026-11-28)
        cmd = [sys.executable, str(Path(env["IRIS_PROJECT_ROOT"]) / SCRIPTS[key]), *argv]
        cp = subprocess.run(cmd, cwd=str(self.root), env=env, input=stdin, capture_output=True, text=True, timeout=600)
        out = (cp.stdout + ("\n" + cp.stderr if cp.stderr.strip() else "")).strip()
        with _LOG_LOCK, open(self.run_dir / "commands.log", "a", encoding="utf-8") as f:
            f.write(f"\n$ {' '.join(str(c) for c in cmd[1:])}\n# rc={cp.returncode} at {now().isoformat(timespec='seconds')}\n{out}\n")
        if ok is not None and cp.returncode not in ok:
            raise Refused(f"step command failed (rc {cp.returncode}): {SCRIPTS[key]} {' '.join(argv)}\n{out[-1500:]}")
        return cp.returncode, out

    # -- backups and append-only guard
    def touch_set(self):
        keys = ["summaries", "manifest", "wins", "journal", "observations", "where_we_are", "present_shape", "hot_start",
                "overflow", "close_flag", "digest", "epicenter", "hot_tables"]
        return [k for k in keys if self.p(k).exists()]

    def backup(self, folder: Path, keys):
        rows = {}
        folder.mkdir(parents=True, exist_ok=True)
        for k in keys:
            src = self.p(k)
            if not src.is_file():
                continue
            dst = folder / REL[k]
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            rows[str(REL[k])] = fsha(dst)
            if rows[str(REL[k])] != fsha(src):
                raise Refused(f"backup verify failed for {src}")
        (folder / "SHA256SUMS.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
        return rows

    def step_backup(self, name, keys):
        return self.backup(self.run_dir / "step-backups" / f"{STEPS.index(name):02d}-{name}", keys)

    def append_guard(self, key):
        p = self.p(key)
        return (p.stat().st_size, fsha(p)) if p.is_file() else (0, None)

    def check_append(self, key, before):
        n, h = before
        p = self.p(key)
        if h is None:
            return
        data = p.read_bytes()
        if len(data) < n or sha(data[:n]) != h:
            raise Refused(f"APPEND-ONLY VIOLATION: {REL[key]} no longer starts with its pre-step bytes")

    def block_for(self, key, text):
        """The exact block append_block() will write (SUMMARIES blocks get a write stamp under their first line)."""
        if key == "summaries":  # stamp the NEW block only (append-only; older blocks are never touched)
            t = text.strip("\n").split("\n")
            text = "\n".join(t[:1] + [_write_stamp().block_stamp("core/closeout.py", prefix="# ")] + t[1:])
        return text.strip("\n")

    def append_block(self, key, block):
        """Append-only write of an exact block: prefix verified after the write."""
        before = self.append_guard(key)
        p = self.p(key)
        old_tail = p.read_bytes()[-1:] if p.is_file() else b"\n"
        with open(p, "a", encoding="utf-8") as f:
            f.write(("" if old_tail == b"\n" else "\n") + "\n" + block + "\n")
        self.check_append(key, before)

    def append_text(self, key, text):
        """Append-only write (for blocks no existing command writes): prefix verified after the write."""
        self.append_block(key, self.block_for(key, text))

    def raw_hashes(self):
        raw = self.p("raw")
        return {str(f.relative_to(raw)): fsha(f) for f in sorted(raw.rglob("*")) if f.is_file()} if raw.is_dir() else {}

    # -- discovery
    def manifest_rows(self):
        rows = []
        for line in self.p("manifest").read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def relay_json(self):
        vc = voice_calls_dir()
        hits = sorted(vc.glob(f"call-{self.call8}*.json")) if vc.is_dir() else []
        return hits[0] if len(hits) == 1 else None

    def relay_span(self):
        d = self.p("relay") / f"{self.call8}.relay.txt"
        if not d.is_file():
            return None, None
        t = d.read_text(encoding="utf-8", errors="replace")
        s = re.search(r"^# Started (.+)$", t, re.M)
        e = re.search(r"^# Ended (.+)$", t, re.M)
        return (s.group(1).strip() if s else None), (e.group(1).strip() if e else None)

    def find_log(self, head):
        want = (head.get("log") or "auto").strip()
        rows = [r for r in self.manifest_rows() if r.get("kind") in ("final", "variant", "partial")]
        if want.lower() == "none":
            return None, None
        if want.lower() != "auto":
            hit = [r for r in rows if r.get("name") == want]
            if not hit:
                raise Refused(f"REFUSED: {want} is not secured in MANIFEST.jsonl yet (run the hangup sync first, or use log: none)")
            finals = [r for r in hit if r["kind"] in ("final", "variant")]
            return want, (finals or hit)[-1]["kind"]
        # auto: the official log whose start is within 3 minutes of the relay start
        s, _ = self.relay_span()
        if not s:
            raise Refused("REFUSED: log: auto needs the relay dump to date the call; name the log or use log: none")
        rs = _dt(s)
        best = None
        for r in rows:
            cs = _dt(r.get("call_start"))
            if rs and cs and abs((cs - rs).total_seconds()) <= 180 and re.match(r"^call-\d{4}-\d{2}-\d{2}-\d+\.txt$", r["name"]):
                best = r
        if not best:
            return None, None
        finals = [r for r in rows if r["name"] == best["name"] and r["kind"] in ("final", "variant")]
        return best["name"], (finals or [best])[-1]["kind"]

    # ------------------------------------------------------------ steps
    def do_preflight(self):
        if not ID_RE.match(self.call8):
            raise Refused(f"REFUSED: call id must be the 8-hex short id, got {self.call8!r}")
        if not self.shadow and not driver_enabled():
            raise Refused("REFUSED: the close-out driver is OFF (config/closeout_driver.json enabled=false). "
                          "Use the manual close-out, or run a shadow: closeout.py run <call8> --notes N --scratch")
        if self.shadow and self.root.resolve() == LIVE_ROOT:
            raise Refused("REFUSED: --shadow may not point at the live project root")
        problems, dnotes = deps(self.root)
        if problems:
            raise Refused("REFUSED: dependency check failed: " + "; ".join(problems))
        self.warnings += dnotes
        live = live_calls()
        other = {c: why for c, why in live.items() if c != self.call8}
        if other:
            msg = "live call for a different call: " + "; ".join(f"{c} ({w})" for c, w in other.items())
            if not self.shadow:
                raise Refused("REFUSED: " + msg + ". Close-outs run between calls only.")
            self.warnings.append("shadow run during " + msg)
        if self.call8 in live:
            self.gaps.append(f"watcher or app record for {self.call8} still looks live ({live[self.call8]}); buffer may be unsealed")
        sealed = self.root / R_MEM / "closeout-buffer" / "sealed" / self.call8 / "head.json"
        if not sealed.is_file():
            self.gaps.append(f"no sealed close-out buffer for {self.call8} (ai-memory/closeout-buffer/sealed/{self.call8})")
        if not self.notes_path or not self.notes_path.is_file():
            raise Refused("REFUSED: --notes file missing")
        head, secs, overflow, ignored = parse_notes(self.notes_path.read_text(encoding="utf-8"))
        if ignored:
            note = ("retired notes section(s) " + ", ".join(ignored)
                    + " ignored (retired 2026-11-28, call 5221603d); nothing is run for it")
            self.warnings.append(note)
            print("NOTE: " + note)
        if head.get("call") and head["call"][:8] != self.call8:
            raise Refused(f"REFUSED: notes are for call {head['call']}, not {self.call8}")
        missing = [s for s in REQUIRED_SECTIONS if not secs.get(s, "").strip()]
        if missing:
            raise Refused("REFUSED: notes missing sections: " + ", ".join(missing))
        if not journal_ends_with_open_question(secs.get("JOURNAL", "")):
            raise Refused("REFUSED: notes section JOURNAL must end with its own open question "
                          "(a genuine question that arose from this call, not a repeat). "
                          "Use a last line like 'Open question: ...' or '**Open question for next time.** ...'")
        lacking = [k for k in REQUIRED_FIELDS if k.lower() not in secs["SUMMARY"].lower()]
        if lacking:
            raise Refused("REFUSED: SUMMARY lacks fields: " + ", ".join(lacking))
        n = len((secs["PRESENT_SHAPE"].strip("\n") + "\n").encode()) + 40  # + room for a filled {STAMP}
        if n > PRESENT_SHAPE_CAP:
            raise Refused(f"REFUSED: PRESENT_SHAPE is about {n} B (> {PRESENT_SHAPE_CAP}); shorten it")
        # Design decisions / Philosophical threads no longer belong here; scrub_wwa_head moves them to overflow.
        clean, gone = scrub_wwa_head(secs["WHERE_WE_ARE"])
        secs["WHERE_WE_ARE"] = clean
        if gone:
            overflow.append({"section": "where_we_are.md | text removed from the live file at close-out of {CALL8}",
                             "reason": "restated GUARDRAILS.md content, or a leftover Design decisions / Philosophical threads section (those live in IDENTITY_CORE Layer 2 / Layer 3)",
                             "text": "\n".join(gone)})
            self.warnings.append(f"WHERE_WE_ARE contained {len(gone)} item(s) that belong in GUARDRAILS.md or IDENTITY_CORE Layer 2/3; "
                                 f"moved verbatim to HOT_OVERFLOW.md. Pointer lines kept instead.")
        log = (head.get("log") or "auto").strip()
        if log.lower() not in ("auto", "none") and not self.args_resume:
            stext = self.p("summaries").read_text(encoding="utf-8", errors="replace")
            if re.search(rf"^## {re.escape(log)} \|", stext, re.M):
                raise Refused(f"REFUSED: SUMMARIES.md already has a ## {log} block (close-out already done)")
        self.head, self.secs, self.overflow = head, secs, overflow
        self.state["notes_sha256"] = fsha(self.notes_path)
        shutil.copy2(self.notes_path, self.run_dir / "notes.md")

    def finish_preflight(self):
        """Parts that need the relay dump (log: auto, ended: auto) run after step 02."""
        log, kind = self.find_log(self.head)
        self.log, self.log_kind = log, kind
        s, e = self.relay_span()
        self.relay_start, self.relay_end = s, e
        ended = (self.head.get("ended") or "auto").strip()
        self.ended = e if ended.lower() == "auto" else ended
        if log is None:
            self.gaps.append("no official PC log secured for this call; relay-only close-out (PENDING until topped up)")
        elif kind == "partial":
            self.gaps.append(f"official {log} is secured only as a PARTIAL snapshot")
        stext = self.p("summaries").read_text(encoding="utf-8", errors="replace")
        if log and re.search(rf"^## {re.escape(log)} \|", stext, re.M) and "summary" not in self.state["done"]:
            raise Refused(f"REFUSED: SUMMARIES.md already has a ## {log} block (close-out already done? use --resume for a failed run)")
        if not log and re.search(rf"^## relay-{self.call8} \|", stext, re.M) and "summary" not in self.state["done"]:
            raise Refused(f"REFUSED: SUMMARIES.md already has a ## relay-{self.call8} block")
        t = self.t0
        self.ctx = {"STAMP": stamp_human(t), "ISO": t.isoformat(timespec="seconds"), "CALL8": self.call8, "LOG": log or f"relay-{self.call8}"}
        self.state.update(log=log, log_kind=kind, relay_start=s, relay_end=e, ended=self.ended)

    def do_backups(self):
        rows = self.backup(self.run_dir / "pre-edit-copies", self.touch_set())
        self.state["raw_before"] = self.raw_hashes()
        self.results["backups"] = f"{len(rows)} files -> {self.run_dir / 'pre-edit-copies'}"

    def do_relay_dump(self):
        d = self.p("relay") / f"{self.call8}.relay.txt"
        src = self.relay_json()
        if src is None:
            if d.is_file():
                self.results["relay_dump"] = "existing dump kept (no app call record found)"
            else:
                self.gaps.append(f"no app call record call-{self.call8}*.json in {voice_calls_dir()}; no relay dump")
                self.results["relay_dump"] = "GAP"
            return
        env_dir = str(src.parent)
        os.environ["RELAY_CLOSEOUT_RELAY_DIR"] = env_dir
        os.environ.setdefault("BUILD_DIGEST_VOICE_CALLS", env_dir)
        rc, out = self.sh("relay_closeout", "dump", self.call8)
        self.results["relay_dump"] = out.splitlines()[-1] if out else "ok"

    def do_summary(self):
        self.step_backup("summary", ["summaries", "close_flag"])
        before = self.append_guard("summaries")
        f = self.run_dir / "summary.txt"
        f.write_text(fill(self.secs["SUMMARY"], self.ctx).strip() + "\n", encoding="utf-8")
        if self.log:
            rc, out = self.sh("archive_call", "summary", self.log, str(f))
        else:
            if not (self.p("relay") / f"{self.call8}.relay.txt").is_file():
                raise Refused("REFUSED: no official log and no relay dump; nothing to close from")
            rc, out = self.sh("relay_closeout", "summary", self.call8, str(f))
        self.check_append("summaries", before)
        self.results["summary"] = out.splitlines()[0] if out else "ok"
        self.hot_cache_step()

    def hot_cache_step(self):
        """Hot memory cache (2026-11-28): the summary builders already appended the full transcript and wrote a '- Cache:' pointer
        line; this records the pointer in the run results and warns (never fails the close-out) when no pointer exists."""
        f = self.root / "hot_cache" / "hot_cache.py"
        if self.shadow or not f.is_file():
            self.results["hot_cache"] = "skipped (shadow run or no hot_cache in this tree)"
            return
        try:
            cp = subprocess.run([sys.executable, str(f), "ensure", "--call", self.call8] + (["--log", Path(self.log).name] if self.log else []),
                                capture_output=True, text=True, timeout=120)
            out = (cp.stdout or cp.stderr).strip()
            self.results["hot_cache"] = out.splitlines()[0] if out else "no output"
            if cp.returncode != 0:
                self.warnings.append(f"hot cache: no full-transcript pointer for {self.call8}: {out[:200]}")
        except Exception as e:  # noqa: BLE001
            self.warnings.append(f"hot cache step skipped: {type(e).__name__}: {e}")

    def do_pointer(self):
        if not (self.log and self.relay_start and self.relay_end):
            self.results["pointer"] = "not needed"
            return
        self.step_backup("pointer", ["summaries"])
        kind = "FINAL" if self.log_kind in ("final", "variant") else "PARTIAL"
        block = (f"## relay-{self.call8} | {self.relay_start} to {self.relay_end}\n"
                 f"# Pointer written {self.ctx['STAMP']} ({self.ctx['ISO']}). Never backdated.\n"
                 f"Pointer only (not relay-only; official {kind} already synced as {self.log}). Full Intent/Decisions/Open threads/"
                 f"Feel of the call/Side conversations/Personal/contentious/Record: the {self.call8} block immediately above. "
                 f"Relay file: transcripts/relay/{self.call8}.relay.txt. Ending is from this relay.\n\n---")
        self.append_text("summaries", block)
        self.results["pointer"] = "appended"

    def do_close_flag(self):
        if not self.log:
            self.results["close_flag"] = "set by relay_closeout summary (relay end)"
            return
        self.step_backup("close_flag", ["close_flag"])
        argv = ["close-flag", self.log, "--call-id", self.call8] + (["--ended", self.ended] if self.ended else [])
        rc, out = self.sh("archive_call", *argv)
        if "CLOSE FLAG SET" not in out:
            raise Refused("close flag not set: " + out[-500:])
        self.results["close_flag"] = out.splitlines()[-1]

    # ------------------------------------------------------------ stage 2 (deferred) steps
    def deferred_text(self, item):
        """Apply one queued text step (addenda, wins, journal, observations). Same text as the notes section, filled at
        the time of THIS write (never backdated), same append-only write as before the split. Idempotent: if an earlier
        attempt's exact block is already in the target file (a drain died between write and 'done'), nothing is
        written again. Returns the result line."""
        step = item["step"]
        key = DEFERRED_TARGET[step]
        txt = (item.get("section_text") or "").strip()
        if not txt:
            return "none"
        p = self.p(key)
        if not p.is_file():
            raise Refused(f"missing {REL[key]}")
        have = p.read_text(encoding="utf-8", errors="replace")
        for a in item.get("attempts") or []:
            if a.get("block") and a["block"] in have:
                return f"already applied by an earlier attempt at {a.get('at')} (not written again)"
        body = fill(txt, self.ctx)
        note = ""
        if step == "journal":
            if not journal_ends_with_open_question(body):
                raise Refused("notes section JOURNAL must end with its own open question "
                              "(a genuine question that arose from this call, not a repeat)")
            out, note = self.contemplation_walk(body)  # outside the write lock: the walk can take seconds
            if out != body:  # belt and braces: never append anything but the notes' own text
                self.warnings.append("beat-loop text differed from the notes; appended the notes text directly")
                out, note = body, "beat loop: result differed, written directly"
            body = out
        elif step == "addenda":
            # Deferred: no longer lands just before the summary block, so it is its own dated block and never sits
            # inside whichever call's block happens to be last.
            body = (f"## addendum-{self.call8} | {self.ctx['STAMP']}\n"
                    f"### Addendum (call {self.call8}; written {self.ctx['STAMP']} from its close-out notes by the deferred "
                    f"queue; append-only, nothing above is edited)\n" + body)
        block = self.block_for(key, body)
        with cq.lock(self.root, "write"):  # short: one append; a stage-1 close-out holds this for its whole run
            cq.mark(self.root, item["id"], "attempt", target=str(REL[key]), block=block,
                    block_sha256=sha(block.encode()))
            self.backup(self.run_dir / "step-backups" / f"deferred-{step}", [key])
            self.append_block(key, block)
        return f"appended ({len(txt.encode())} B)" + (f"; {note}" if note else "")

    def contemplation_walk(self, body):
        """(text, note). Hands the journal text to the live thinking box when allowed; any problem -> the same text."""
        if self.shadow:  # a shadow copy may carry the live box's pid file; nobody watches its handoff folder
            return body, "beat loop: not used (shadow run)"
        job = self.root / R_JOBS / "thinking-box"
        mod_file = job / "contemplation_walk.py"
        try:
            spec = _ilu.spec_from_file_location("iris_contemplation_walk", mod_file)
            cw = _ilu.module_from_spec(spec)
            spec.loader.exec_module(cw)
        except Exception as e:  # noqa: BLE001
            return body, f"beat loop: not used (module unavailable: {type(e).__name__})"
        cfg_file = Path(os.environ.get("THINKING_BOX_CONFIG") or (self.root / "config" / "thinking_box.json"))
        ok, why = cw.box_ready(job, cfg_file)
        if not ok:
            if "toggle" not in why:
                self.warnings.append(f"contemplation beat loop not used: {why}; journal written directly (same text)")
            return body, f"beat loop: not used ({why})"
        try:
            blk = json.loads(cfg_file.read_text(encoding="utf-8")).get("thinking_box", {})
            handoff = Path((blk.get("paths") or {}).get("handoff_dir") or (job / "handoff"))
            if not handoff.is_absolute():
                handoff = job / handoff
            bpm = float(blk.get("contemplation_beats_per_minute") or 3600)
            bpu = max(1, int(blk.get("contemplation_beats_per_unit") or 1))
            req = cw.request(handoff, self.call8, body)
            expected = len(req["units"]) * bpu * 60.0 / max(1.0, bpm)
            timeout = float(blk.get("contemplation_walk_timeout_seconds") or 30) + 3 * expected
            self.event("contemplation_walk", id=req["id"], units=len(req["units"]), timeout_s=round(timeout, 1))
            res = cw.wait_result(handoff, req["id"], timeout)
        except Exception as e:  # noqa: BLE001
            self.warnings.append(f"contemplation beat loop error ({type(e).__name__}: {e}); journal written directly (same text)")
            return body, "beat loop: error, written directly"
        if res is None:
            self.warnings.append(f"contemplation beat loop timed out after {timeout:.0f} s (request {req['id']}; Drayden "
                                 "may have been talking, which quiets the box); journal written directly (same text)")
            return body, "beat loop: timed out, written directly"
        self.state["contemplation_walk"] = {k: v for k, v in res.items() if k != "text"}
        if not res.get("ok") or res.get("text") != body or res.get("text_sha256") != cw.sha(body):
            self.warnings.append(f"contemplation beat loop result not identical (request {req['id']}); journal written directly")
            return body, "beat loop: result not identical, written directly"
        return res["text"], (f"through the beat loop: {res.get('units')} unit(s) over {res.get('beats')} beat(s) in "
                             f"{res.get('seconds')} s (~{res.get('achieved_hz')} Hz), trace {res.get('trace')}")

    def do_overflow(self):
        if not self.overflow:
            self.results["overflow"] = "none"
            return
        self.step_backup("overflow", ["overflow"])
        before = self.append_guard("overflow")
        n = 0
        for o in self.overflow:
            argv = ["overflow", "add", fill(o["section"], self.ctx)] + ([fill(o["reason"], self.ctx)] if o["reason"] else [])
            self.sh("hot_tables", *argv, stdin=fill(o["text"], self.ctx) + "\n")
            n += 1
        self.check_append("overflow", before)
        self.results["overflow"] = f"{n} block(s) offered (deduped by hot_tables.py)"

    def do_where_we_are(self):
        self.step_backup("where_we_are", ["where_we_are"])
        p = self.p("where_we_are")
        # Whole-file rewrite (Drayden, call 36357d6c, 11:22 PM MST, 2026-11-27): no Design decisions /
        # Philosophical tail is kept. The notes were already scrubbed in do_notes (pointers added,
        # guardrail sentences and leftover legacy sections moved to overflow).
        body = fill(self.secs["WHERE_WE_ARE"], self.ctx).rstrip("\n") + "\n"
        ws = _write_stamp()
        body = ws.set_file_stamp(ws.stamp_sections(body), "core/closeout.py step 09",
                                 scope="whole file")
        p.write_text(body, encoding="utf-8")
        written = p.read_text(encoding="utf-8")
        if any(s in written for s in WWA_LEGACY_SECTIONS):
            raise Refused("where_we_are.md still contains a Design decisions or Philosophical threads section after the rewrite")
        if written.count(GUARD_POINTER) != 1 or written.count(LAYER_POINTER) != 1:
            raise Refused("where_we_are.md is missing its GUARDRAILS or IDENTITY_CORE Layer 2/3 pointer line")
        self.results["where_we_are"] = f"{p.stat().st_size} B (whole file rewritten; live items only)"

    def do_present_shape(self):
        txt = fill(self.secs["PRESENT_SHAPE"], self.ctx).strip("\n") + "\n"
        txt = _write_stamp().set_file_stamp(txt, "closeout.py")  # counted in the 2,048 B cap (HOT_START reads it whole)
        n = len(txt.encode())
        if n > PRESENT_SHAPE_CAP:
            raise Refused(f"present_shape is {n} B (> {PRESENT_SHAPE_CAP}); shorten it in the notes")
        self.step_backup("present_shape", ["present_shape"])
        self.p("present_shape").write_text(txt, encoding="utf-8")
        self.results["present_shape"] = f"{n} B"

    def do_recap(self):
        value = " ".join(fill(self.secs["LAST_CALL_RECAP"], self.ctx).split())
        self.step_backup("recap", ["hot_tables"])
        p = self.p("hot_tables")
        t = p.read_text(encoding="utf-8")
        i, j = t.find(RECAP_START), t.find(RECAP_END)
        if i < 0 or j < 0 or j < i:
            raise Refused("LAST_CALL_RECAP markers not found in core/hot_tables.py")
        new = t[:i] + RECAP_START + "(" + repr(value) + ")" + t[j:]
        tree = ast.parse(new)  # refuse to write a file that does not parse
        got = [ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
               and any(isinstance(x, ast.Name) and x.id == "LAST_CALL_RECAP" for x in n.targets)]
        if got != [value]:
            raise Refused("LAST_CALL_RECAP value check failed")
        p.write_text(new, encoding="utf-8")
        self.results["recap"] = f"{len(value.encode())} B"

    def do_hot_start(self):
        self.step_backup("hot_start", ["hot_start", "overflow"])
        before = self.append_guard("overflow")
        rc, out = self.sh("hot_tables", "build")
        self.check_append("overflow", before)
        n = self.p("hot_start").stat().st_size
        if n > START_LIMIT:
            raise Refused(f"HOT_START is {n} B (> {START_LIMIT})")
        self.results["hot_start"] = out.splitlines()[-1] if out else f"{n} B"

    def _epicenter_closed_copy(self, call8):
        """Dated closed copy written at hang-up, if present. Never reads or writes the live buffer."""
        d = self.root / REL["epicenter_closed"] if "epicenter_closed" in REL else self.p("epicenter").parent / "epicenter_closed"
        # REL paths are relative to the tree root; self.p uses them. Prefer that.
        try:
            d = self.p("epicenter_closed")
        except Exception:
            d = self.p("epicenter").parent / "epicenter_closed"
        if not d.is_dir():
            return None
        hits = sorted(d.glob(f"{call8}_*.md"))
        if hits:
            return hits[-1]
        latest = d / "LATEST"
        if latest.is_file():
            text = latest.read_text(encoding="utf-8", errors="replace")
            if f"call: {call8}" in text:
                for line in text.splitlines():
                    if line.startswith("path: "):
                        q = Path(line.split(":", 1)[1].strip())
                        if q.is_file():
                            return q
                q = d / "latest.md"
                if q.is_file():
                    return q
        return None

    def deferred_epicenter(self, item):
        """CHECK ONLY (the epicenter daemon closes the buffer at hang-up). Runs epicenter.py close only when the live
        buffer still holds this call and is not closed. Never reads or writes another call's buffer."""
        p = self.p("epicenter")
        if not p.is_file():
            copy = self._epicenter_closed_copy(self.call8)
            return f"closed copy {copy.name} (live file missing)" if copy else "no hot/epicenter.md; nothing to check"
        m = EPI_RE.search(p.read_text(encoding="utf-8", errors="replace"))
        held, st = (m.group(1)[:8], m.group(2)) if m else (None, None)
        if held == self.call8 and st == "closed":
            return "already closed (daemon at hang-up); nothing run"
        if held != self.call8:
            copy = self._epicenter_closed_copy(self.call8)
            if copy:
                return f"closed copy {copy.name} (live holds {held}, state {st}); nothing run"
            return (f"live epicenter holds call {held or '?'} (state {st or '?'}), not {self.call8}; nothing run "
                    "(close would refuse a mismatch); no turns invented")
        with cq.lock(self.root, "write"):
            self.backup(self.run_dir / "step-backups" / "deferred-epicenter", ["epicenter"])
            self.sh("epicenter", "close", "--call", self.call8, "--quiet")
        return f"closed by the deferred check (was {st})"

    def do_digest(self):
        self.step_backup("digest", ["digest"])
        rc, out = self.sh("build_digest")
        self.results["digest"] = out.splitlines()[0] if out else "ok"

    def do_defer(self):
        """Step 12. Queue this call's habit-only steps (one item per call and step; idempotent; writes only the queue)."""
        nsha = (self.state.get("notes_sha256") or fsha(self.notes_path) or "nosha")[:12]
        ids, new, skipped = [], [], []
        for step in DEFERRED_STEPS:
            if step in self.state["done"]:  # a pre-two-stage FAILED run being resumed already did this step
                skipped.append(step)
                continue
            section = DEFERRED_SECTION.get(step)
            text = self.secs.get(section, "").strip() if section else ""
            if section and not text:
                continue  # optional section left empty (addenda, observations): nothing to queue
            item = {"id": f"{self.call8}:{step}:{nsha}", "call8": self.call8, "step": step, "section": section,
                    "section_text": text, "log": self.log, "shadow": self.shadow, "root": str(self.root),
                    "run_dir": str(self.run_dir), "notes_sha256": self.state.get("notes_sha256")}
            if cq.enqueue(self.root, item):
                new.append(step)
            ids.append(item["id"])
        self.state["deferred_ids"] = ids
        s = cq.summary(self.root)
        self.results["defer"] = (f"{len(new)} queued ({', '.join(new) or 'none'}); {len(ids) - len(new)} already queued"
                                 + (f"; {', '.join(skipped)} already done by the resumed run" if skipped else "")
                                 + f"; queue pending {s['pending']} ({s['failing']} failing)")

    def do_verify(self):
        checks = {}
        plan = [("digest_check", "archive_call", ("digest-check",), True), ("core_gate", "core_gate", ("check",), True),
                ("unclosed_calls", "unclosed_calls", (), True), ("hot_tables_check", "hot_tables", ("check",), False),
                ("context_map_verify", "context_map", ("verify",), False), ("self_heal_check", "self_heal", ("check",), False)]

        def chk(name, key, argv, required):
            if not self.script(key).is_file():
                checks[name] = {"rc": None, "ok": not required, "line": "script missing"}
                return
            try:
                rc, out = self.sh(key, *argv, ok=None)
            except Exception as e:  # noqa: BLE001  (timeout, OS error): a failed check, never a hang
                checks[name] = {"rc": None, "ok": not required, "line": f"{type(e).__name__}: {e}"[:300], "required": required}
                return
            lines = [l for l in out.splitlines() if l.strip()]
            pick = next((l for l in reversed(lines) if re.search(r"OK|PASS|FAIL|STALE|UNCLOSED|ERROR|all entries", l)), lines[-1] if lines else "")
            checks[name] = {"rc": rc, "ok": rc == 0 or not required, "line": pick[:300], "required": required}
        # The six checks are read-only and independent: run them side by side (two-stage close-out, 2026-11-28).
        threads = [threading.Thread(target=chk, args=x, daemon=True) for x in plan]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        checks = {name: checks[name] for name, *_ in plan}  # stable order in the status
        inv = []
        flag = json.loads(self.p("close_flag").read_text(encoding="utf-8"))
        if flag.get("call_id") != self.call8:
            inv.append(f"close flag names {flag.get('call_id')}, not {self.call8}")
        dg = self.p("digest").read_text(encoding="utf-8", errors="replace")
        named = re.search(r"^# Current call log: (\S+?),?\s", dg, re.M)
        named = named.group(1).rstrip(",") if named else None
        if named not in (f"relay-{self.call8}", self.log):
            inv.append(f"digest names {named}, not relay-{self.call8} or {self.log}")
        st = self.p("summaries").read_text(encoding="utf-8", errors="replace")
        if self.call8 not in st[-200000:]:
            inv.append("SUMMARIES tail does not name the call")
        hs = self.p("hot_start").read_bytes()
        if len(hs) > START_LIMIT:
            inv.append(f"HOT_START {len(hs)} B > {START_LIMIT}")
        if self.call8.encode() not in hs:
            inv.append("HOT_START does not name the call")
        _w = self.p("where_we_are").read_text(encoding="utf-8")
        if any(s in _w for s in WWA_LEGACY_SECTIONS):
            inv.append("where_we_are still contains a Design decisions or Philosophical threads section")
        if _w.count(GUARD_POINTER) != 1:
            inv.append("where_we_are does not carry exactly one GUARDRAILS pointer line")
        if _w.count(LAYER_POINTER) != 1:
            inv.append("where_we_are does not carry exactly one IDENTITY_CORE Layer 2/3 pointer line")
        pre = self.run_dir / "pre-edit-copies"
        for k in APPEND_ONLY:
            b = pre / REL[k]
            if b.is_file() and self.p(k).is_file():
                n = b.stat().st_size
                if sha(self.p(k).read_bytes()[:n]) != fsha(b):
                    inv.append(f"APPEND-ONLY broken: {REL[k]}")
        rb, ra = self.state.get("raw_before", {}), self.raw_hashes()
        changed = [n for n, h in rb.items() if ra.get(n) != h]
        if changed:
            inv.append("raw transcripts changed: " + ", ".join(changed[:5]))
        # Deferred items only have to be safely ON the queue; whether they have been applied yet is not checked.
        queued = cq.state(self.root)
        lost = [i for i in self.state.get("deferred_ids", []) if i not in queued]
        if lost:
            inv.append("deferred items missing from the queue: " + ", ".join(lost))
        checks["invariants"] = {"ok": not inv, "line": "; ".join(inv) or "close flag, digest, SUMMARIES, HOT_START, where_we_are, append-only, raw transcripts, deferred items queued: OK"}
        self.results["verify"] = checks
        bad = [k for k, v in checks.items() if not v["ok"]]
        if bad:
            raise Refused("VERIFY FAILED: " + "; ".join(f"{k}: {checks[k]['line']}" for k in bad))

    # ------------------------------------------------------------ driver
    def go(self):
        order = [("preflight", self.do_preflight), ("backups", self.do_backups), ("relay_dump", self.do_relay_dump),
                 ("summary", self.do_summary), ("pointer", self.do_pointer), ("close_flag", self.do_close_flag),
                 ("overflow", self.do_overflow), ("where_we_are", self.do_where_we_are),
                 ("present_shape", self.do_present_shape), ("recap", self.do_recap),
                 ("hot_start", self.do_hot_start), ("digest", self.do_digest),
                 ("defer", self.do_defer), ("verify", self.do_verify)]
        assert [n for n, _ in order] == STEPS
        self.event("start", mode="shadow" if self.shadow else "live", root=str(self.root), run_dir=str(self.run_dir))
        t_start = time.perf_counter()
        timings = self.state.setdefault("step_ms", {})
        try:
            # Stage 1 holds the queue write lock for its whole run, so a drain never writes in the middle of it. A drain
            # holds that lock only around one append, so the wait here is at most milliseconds (bounded anyway).
            with cq.lock(self.root, "write", timeout=WRITE_LOCK_WAIT_S) as got:
                if not got:
                    self.warnings.append(f"queue write lock not free after {WRITE_LOCK_WAIT_S:.0f} s; ran without it "
                                         "(append-only checks still apply)")
                for name, fn in order:
                    if name in self.state["done"] and name not in ("preflight", "verify"):
                        continue
                    if self.ctx:  # {STAMP}/{ISO} are the time of each write, never earlier (no backdating)
                        t = now()
                        self.ctx.update(STAMP=stamp_human(t), ISO=t.isoformat(timespec="seconds"))
                    t1 = time.perf_counter()
                    fn()
                    if name == "relay_dump":
                        self.finish_preflight()
                    timings[name] = round((time.perf_counter() - t1) * 1000, 1)
                    if name not in self.state["done"]:
                        self.state["done"].append(name)
                    self.event("step", step=name, result=str(self.results.get(name, "ok"))[:300])
                    self.save_state()
            self.state["status"] = "OK-WITH-GAPS" if self.gaps else "OK"
        except (SystemExit, Exception) as e:  # noqa: BLE001  any failure stops the run with backups kept
            self.state["status"] = "FAILED"
            self.state["failed_step"] = next((n for n in STEPS if n not in self.state["done"]), None)
            self.state["error"] = str(e.code) if isinstance(e, SystemExit) else f"{type(e).__name__}: {e}"
            self.event("failed", step=self.state["failed_step"], error=self.state["error"][:500])
        self.state["critical_path_s"] = round(time.perf_counter() - t_start, 3)
        self.state["finished"] = now().isoformat(timespec="seconds")
        alias = self.state.get("root_alias")
        if alias and Path(alias).is_symlink() and os.readlink(alias) == str(self.root):
            Path(alias).unlink()  # the alias was only for this run's subprocesses
        # Stage 2 starts only after a successful stage 1; it can never change this run's status or exit code.
        deferred = {"queued": self.state.get("deferred_ids", []), "drain": "not started (stage 1 did not finish)"}
        if self.state["status"].startswith("OK"):
            deferred["drain"] = self.start_drain()
        try:
            deferred["queue"] = {k: v for k, v in cq.summary(self.root).items() if k != "pending_ids"}
        except Exception as e:  # noqa: BLE001
            deferred["queue"] = f"unreadable: {type(e).__name__}"
        self.state["deferred"] = deferred
        self.save_state()
        self.event("end", status=self.state["status"])
        status = {"call8": self.call8, "status": self.state["status"], "mode": "shadow" if self.shadow else "live",
                  "root": str(self.root), "run_dir": str(self.run_dir), "log": self.state.get("log"),
                  "steps_done": len(self.state["done"]), "critical_path_s": self.state["critical_path_s"],
                  "gaps": self.gaps, "warnings": self.warnings,
                  "failed_step": self.state.get("failed_step"), "error": self.state.get("error"),
                  "verify": {k: v.get("ok") for k, v in (self.results.get("verify") or {}).items()},
                  "deferred": deferred}
        (self.run_dir / "status.json").write_text(json.dumps(status, indent=1, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(status, ensure_ascii=False))
        return 0 if self.state["status"].startswith("OK") else 1

    def start_drain(self):
        """detached (default): a separate process drains a few items and exits; this run does not wait for it.
        inline: drain here, after the critical path was timed and verified (tests, manual use). off: leave it queued."""
        mode = drain_mode(getattr(self.args, "drain", None))
        if mode == "off":
            return "off (items stay queued for a later close-out or `closeout.py drain`)"
        if mode == "inline":
            rep = drain(self.root, shadow=self.shadow)
            return {"mode": "inline", **rep}
        try:
            logd = cq.qdir(self.root) / "drain-logs"
            logd.mkdir(parents=True, exist_ok=True)
            log = logd / f"drain-{now().strftime('%Y%m%d-%H%M%S')}-{self.call8}.log"
            argv = [sys.executable, str(Path(__file__).resolve()), "drain", "--root", str(self.root)]
            if self.shadow:
                argv.append("--shadow")
            with open(log, "ab") as f:
                pr = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                                      start_new_session=True, close_fds=True, cwd=str(self.root),
                                      env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
            return {"mode": "detached", "pid": pr.pid, "log": str(log)}
        except Exception as e:  # noqa: BLE001  never fails the close; items stay queued
            self.warnings.append(f"deferred drain not started ({type(e).__name__}: {e}); items stay queued")
            return f"not started ({type(e).__name__})"


def drain_mode(arg=None):
    m = (arg or os.environ.get("CLOSEOUT_DRAIN") or "detached").strip().lower()
    return m if m in ("detached", "inline", "off") else "detached"


def _drain_run_dir(root: Path, item):
    rd = Path(item.get("run_dir") or "")
    if item.get("run_dir") and rd.is_dir():
        return rd / "deferred"
    return cq.qdir(root) / "drain-logs" / item.get("call8", "unknown")


def drain_item(root: Path, item, shadow: bool):
    """Apply one queued item. Returns a report dict; marks done or fail on the queue. Never raises."""
    call8, step = item["call8"], item["step"]
    run = Run(call8, None, root, shadow, _drain_run_dir(root, item), argparse.Namespace(resume=False))
    t = now()
    run.log = item.get("log")
    run.ctx = {"STAMP": stamp_human(t), "ISO": t.isoformat(timespec="seconds"), "CALL8": call8,
               "LOG": item.get("log") or f"relay-{call8}"}
    rep = {"id": item["id"], "call8": call8, "step": step}
    t0 = time.perf_counter()
    try:
        if step == "epicenter":
            result = run.deferred_epicenter(item)
        elif step in DEFERRED_TARGET:
            result = run.deferred_text(item)
        else:
            raise Refused(f"unknown deferred step {step!r}")
        cq.mark(root, item["id"], "done", result=str(result)[:500], warnings=run.warnings[:5])
        rep.update(ok=True, result=result)
        run.event("deferred_done", step=step, id=item["id"], result=str(result)[:300])
    except (SystemExit, Exception) as e:  # noqa: BLE001  a failed item stays queued; the call's close is unaffected
        err = str(e.code) if isinstance(e, SystemExit) else f"{type(e).__name__}: {e}"
        try:
            cq.mark(root, item["id"], "fail", error=err[:1000])
        except Exception:  # noqa: BLE001
            pass
        rep.update(ok=False, error=err[:500])
        try:
            run.event("deferred_failed", step=step, id=item["id"], error=err[:300])
        except Exception:  # noqa: BLE001
            pass
    rep["ms"] = round((time.perf_counter() - t0) * 1000, 1)
    rep["warnings"] = run.warnings
    alias = run.state.get("root_alias")
    if alias and Path(alias).is_symlink() and os.readlink(alias) == str(run.root):
        Path(alias).unlink()
    if "contemplation_walk" in run.state:
        rep["contemplation_walk"] = run.state["contemplation_walk"]
    try:
        rd = run.run_dir
        rd.mkdir(parents=True, exist_ok=True)
        with open(rd / "deferred.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(rep, at=now().isoformat(timespec="seconds")), ensure_ascii=False) + "\n")
    except OSError:
        pass
    return rep


def drain(root: Path, max_items: int = DRAIN_MAX_DEFAULT, shadow: bool | None = None):
    """Stage 2: apply up to max_items pending items, oldest first. One drain at a time per tree."""
    root = Path(root).resolve()
    shadow = (root != LIVE_ROOT) if shadow is None else shadow
    if not shadow and not driver_enabled():
        return {"drained": 0, "note": "close-out driver is OFF; live queue left as it is"}
    with cq.lock(root, "drain", blocking=False) as got:
        if not got:
            return {"drained": 0, "note": "another drain is running"}
        items = cq.pending(root)[:max(0, int(max_items))]
        reps = [drain_item(root, it, shadow) for it in items]
    return {"drained": sum(1 for r in reps if r.get("ok")), "failed": sum(1 for r in reps if not r.get("ok")),
            "items": reps, "pending_after": cq.summary(root)["pending"]}


def _dt(s):
    if not s:
        return None
    try:
        return datetime.strptime(" ".join(str(s).replace(" MST", "").split()[:3]), "%Y-%m-%d %I:%M:%S %p")
    except ValueError:
        return None


def make_scratch(src: Path, dest: Path):
    """Copy what the close-out touches into dest (symlinks kept as links); the live tree is only read."""
    dest.mkdir(parents=True, exist_ok=False)
    for e in SCRATCH_ENTRIES:
        s = src / e
        if not s.exists():
            continue
        d = dest / e
        d.parent.mkdir(parents=True, exist_ok=True)
        if s.is_dir():
            shutil.copytree(s, d, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            shutil.copy2(s, d)
    for link in src.iterdir():  # root compatibility links (relative ones only)
        if link.is_symlink() and not os.path.isabs(os.readlink(link)):
            os.symlink(os.readlink(link), dest / link.name)
    return dest


def cmd_run(a):
    call8 = a.call8[:8]
    root = Path(a.root).resolve() if a.root else LIVE_ROOT
    shadow = bool(a.shadow or a.scratch)
    if not ID_RE.match(call8):
        raise Refused(f"REFUSED: call id must be the 8-hex short id, got {a.call8!r}")
    if not shadow and not driver_enabled():  # toggle OFF: refuse before anything (no run folder, no event) is written
        raise Refused("REFUSED: the close-out driver is OFF (config/closeout_driver.json enabled=false). "
                      "Use the manual close-out, or run a shadow: closeout.py run <call8> --notes N --scratch")
    if shadow and root == LIVE_ROOT and not a.scratch:
        raise Refused("REFUSED: --shadow may not point at the live project root (use --scratch for a fresh copy)")
    t = now()
    if a.scratch:
        base = SCRATCH_PARENT / f"{call8}-{t.strftime('%Y%m%d-%H%M%S')}"
        root = make_scratch(root, base / "tree")
        run_dir = base / "run"
    elif a.resume:
        runs = sorted((root / "reviews").glob(f"closeout-{call8}-*/driver-*/state.json")) if not shadow else \
            sorted(root.parent.glob(f"*/run/state.json")) + sorted((root / "reviews").glob(f"closeout-{call8}-*/driver-*/state.json"))
        runs = [r for r in runs if json.loads(r.read_text()).get("status") == "FAILED" and json.loads(r.read_text()).get("call8") == call8]
        if not runs:
            raise Refused(f"REFUSED: no failed run of {call8} to resume")
        run_dir = runs[-1].parent
    else:
        run_dir = root / "reviews" / f"closeout-{call8}-{t.strftime('%Y-%m-%d')}" / f"driver-{t.strftime('%H%M%S')}"
        if shadow:
            run_dir = Path(a.run_dir) if a.run_dir else root.parent / f"run-{t.strftime('%H%M%S')}"
    run_dir.mkdir(parents=True, exist_ok=True)
    r = Run(call8, a.notes, root, shadow, run_dir, a)
    if a.resume:
        old = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
        r.state.update({k: old[k] for k in ("done", "raw_before", "log", "log_kind", "relay_start", "relay_end", "ended",
                                            "deferred_ids") if k in old})
        r.state["resumed_from"] = old.get("failed_step")
        r.state["done"] = [d for d in r.state["done"] if d != "preflight"]
        # finish_preflight() only runs after relay_dump; on resume that step is skipped, so copy
        # the already-resolved fields onto the Run (2026-11-25: resume of cab8967e hit AttributeError on self.log).
        r.log = old.get("log")
        r.log_kind = old.get("log_kind")
        r.relay_start = old.get("relay_start")
        r.relay_end = old.get("relay_end")
        r.ended = old.get("ended")
        r.gaps = list(old.get("gaps") or [])
        r.warnings = list(old.get("warnings") or [])
        r.results = dict(old.get("results") or {})
        if r.log_kind == "partial":
            g = f"official {r.log} is secured only as a PARTIAL snapshot"
            if r.log and g not in r.gaps:
                r.gaps.append(g)
        r.ctx = {"CALL8": call8, "LOG": r.log or f"relay-{call8}"}
    return r.go()


# ---------------------------------------------------------------- compare
STAMP_PATTERNS = [
    (re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?[-+]\d{2}:\d{2}"), "<ISO>"),
    (re.compile(r"\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}(:\d{2})? ?[AP]M( MST)?"), "<STAMP>"),
]
HEADER_ONLY = re.compile(r"^(- Source: transcripts/|- Summary appended: |# Close-out written |# Pointer written |# Built: |"
                         r"[#\- ]*Last written: |[#\- ]*Section last written: )")


ROOT_ALIASES: list = []  # (root string -> live root string) replacements set by cmd_compare


def norm(text: str, drop_headers=True):
    out = []
    for a, b in ROOT_ALIASES:
        text = text.replace(a, b)
    for line in text.splitlines():
        if drop_headers and HEADER_ONLY.match(line):
            continue
        for rx, rep in STAMP_PATTERNS:
            line = rx.sub(rep, line)
        line = line.rstrip()
        if line:
            out.append(line)
    return out


def _added(pre: Path, post: Path):
    if not post.is_file():
        return None, "missing after"
    a = post.read_bytes()
    if not pre.is_file():
        return a.decode("utf-8", "replace"), "no pre copy"
    b = pre.read_bytes()
    if not a.startswith(b):
        return None, "post does not start with pre (not append-only, or edited later)"
    return a[len(b):].decode("utf-8", "replace"), "ok"


def _recap(path: Path):
    if not path.is_file():
        return None
    for n in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(n, ast.Assign) and any(isinstance(x, ast.Name) and x.id == "LAST_CALL_RECAP" for x in n.targets):
            return ast.literal_eval(n.value)
    return None


def _pre(folder: Path, rel: Path):
    p = folder / "pre-edit-copies" / rel
    if not p.exists() and rel.parts[0] == str(R_CORE):  # manual folders from before Stage 7 kept hot_tables.py at the root
        p = folder / "pre-edit-copies" / Path(*rel.parts[1:])
    return p


def cmd_compare(a):
    drun = Path(a.driver).resolve()
    st = json.loads((drun / "state.json").read_text(encoding="utf-8"))
    droot = Path(st["root"])
    call8 = st["call8"]
    mfold = Path(a.manual).resolve()
    mroot = Path(a.manual_root).resolve() if a.manual_root else LIVE_ROOT
    ROOT_ALIASES[:] = [(s, str(mroot)) for s in (st.get("root_alias"), str(droot)) if s]
    out_dir = Path(a.out) if a.out else drun / "compare"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []

    def record(name, verdict, detail, d_text=None, m_text=None, expected=None):
        rows.append({"artifact": name, "verdict": verdict, "detail": detail, **({"expected_differences": expected} if expected else {})})
        if d_text is not None and m_text is not None and d_text != m_text:
            diff = difflib.unified_diff(m_text, d_text, "manual", "driver", lineterm="", n=1)
            (out_dir / f"{name}.diff").write_text("\n".join(diff) + "\n", encoding="utf-8")

    def verdict(dl, ml):
        if dl == ml:
            return "MATCH", 1.0
        r = difflib.SequenceMatcher(None, "\n".join(ml), "\n".join(dl), autojunk=False).ratio()
        return ("CLOSE" if r >= 0.95 else "DIFFER"), round(r, 4)

    for key in ("summaries", "wins", "journal", "observations", "overflow"):
        rel = REL[key]
        dtext, dwhy = _added(drun / "pre-edit-copies" / rel, droot / rel)
        mpre = _pre(mfold, rel)
        if not mpre.is_file():  # the manual close-out did not back it up (did not plan to touch it): same pre-state as the driver's
            mpre = drun / "pre-edit-copies" / rel
        mtext, mwhy = _added(mpre, mroot / rel)
        if dtext is None or mtext is None:
            record(key, "UNCOMPARABLE", f"driver: {dwhy}; manual: {mwhy}")
            continue
        dl, ml = norm(dtext), norm(mtext)
        v, r = verdict(dl, ml)
        hd = [l for l in dtext.splitlines() if HEADER_ONLY.match(l)]
        hm = [l for l in mtext.splitlines() if HEADER_ONLY.match(l)]
        record(key, v, f"added: driver {len(dtext.encode())} B, manual {len(mtext.encode())} B; similarity {r}; "
               f"block headers driver {[l for l in dtext.splitlines() if l.startswith('## ')]} manual {[l for l in mtext.splitlines() if l.startswith('## ')]}",
               dl, ml, expected=({"driver_header_lines": hd, "manual_header_lines": hm} if hd != hm else None))
    for key in ("where_we_are", "present_shape", "hot_start", "digest", "epicenter"):
        rel = REL[key]
        dp, mp = droot / rel, mroot / rel
        if not dp.is_file() and not mp.is_file():
            record(key, "MATCH", "absent on both sides")
            continue
        if not (dp.is_file() and mp.is_file()):
            record(key, "UNCOMPARABLE", "file missing on one side")
            continue
        dl, ml = norm(dp.read_text(encoding="utf-8", errors="replace")), norm(mp.read_text(encoding="utf-8", errors="replace"))
        v, r = verdict(dl, ml)
        record(key, v, f"driver {dp.stat().st_size} B, manual {mp.stat().st_size} B; similarity {r}", dl, ml)
    dr, mr = _recap(droot / REL["hot_tables"]), _recap(mroot / REL["hot_tables"])
    v, r = verdict(norm(dr or ""), norm(mr or ""))
    record("last_call_recap", v, f"driver {len((dr or '').encode())} B, manual {len((mr or '').encode())} B; similarity {r}", norm(dr or ""), norm(mr or ""))
    try:
        df, mf = (json.loads((x / REL["close_flag"]).read_text(encoding="utf-8")) for x in (droot, mroot))
        keys = ("call_id", "log", "ended_at", "note")
        diffs = {k: (df.get(k), mf.get(k)) for k in keys if df.get(k) != mf.get(k)}
        record("close_flag", "MATCH" if not diffs else "DIFFER", "call_id/log/ended_at/note equal (set_at ignored)" if not diffs else f"differs: {diffs}")
    except (OSError, ValueError) as e:
        record("close_flag", "UNCOMPARABLE", str(e))
    rel = REL["relay"] / f"{call8}.relay.txt"
    hd, hm = fsha(droot / rel), fsha(mroot / rel)
    record("relay_dump", "MATCH" if hd and hd == hm else "DIFFER", f"sha256 driver {hd} manual {hm}")
    order = {"MATCH": 0, "CLOSE": 1, "UNCOMPARABLE": 2, "DIFFER": 3}
    worst = max((r["verdict"] for r in rows), key=lambda v: order[v])
    rep = {"call8": call8, "driver_run": str(drun), "driver_root": str(droot), "manual_folder": str(mfold),
           "manual_root": str(mroot), "compared_at": now().isoformat(timespec="seconds"), "overall": worst,
           "driver_status": st.get("status"), "driver_gaps": st.get("gaps"), "artifacts": rows}
    (out_dir / "compare.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    md = [f"# Close-out side-by-side: call {call8}", "", f"Overall: **{worst}** (driver status {st.get('status')}). Stamps and per-block "
          "header lines (Source/Summary appended/Close-out written/Pointer written/Built) are normalized out; diffs are in this folder.", "",
          "| Artifact | Verdict | Detail |", "|---|---|---|"]
    md += [f"| {r['artifact']} | {r['verdict']} | {r['detail'].replace('|', '/')} |" for r in rows]
    (out_dir / "COMPARE.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps({"overall": worst, "artifacts": {r["artifact"]: r["verdict"] for r in rows}, "report": str(out_dir / "COMPARE.md")}))
    return 0 if worst in ("MATCH", "CLOSE") else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("run")
    r.add_argument("call8"); r.add_argument("--notes", required=True)
    r.add_argument("--root"); r.add_argument("--shadow", action="store_true"); r.add_argument("--scratch", action="store_true")
    r.add_argument("--run-dir"); r.add_argument("--resume", action="store_true")
    r.add_argument("--drain", choices=("detached", "inline", "off"),
                   help="stage 2 after a successful stage 1 (default: $CLOSEOUT_DRAIN or detached)")
    dr = sp.add_parser("drain"); dr.add_argument("--root"); dr.add_argument("--max", type=int, default=DRAIN_MAX_DEFAULT)
    dr.add_argument("--shadow", action="store_true")
    qu = sp.add_parser("queue"); qu.add_argument("--root")
    c = sp.add_parser("compare")
    c.add_argument("--driver", required=True); c.add_argument("--manual", required=True)
    c.add_argument("--manual-root"); c.add_argument("--out")
    d = sp.add_parser("deps"); d.add_argument("--root")
    t = sp.add_parser("template"); t.add_argument("call8")
    so = sp.add_parser("solo-notices"); so.add_argument("--n", type=int, default=3); so.add_argument("--json", action="store_true")
    so.add_argument("--dir")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "run":
            return cmd_run(a)
        if a.cmd == "compare":
            return cmd_compare(a)
        if a.cmd == "drain":
            root = Path(a.root).resolve() if a.root else LIVE_ROOT
            out = drain(root, a.max, shadow=True if a.shadow else None)
            out["at"] = now().isoformat(timespec="seconds")
            print(json.dumps(out, ensure_ascii=False, default=str))
            return 0
        if a.cmd == "queue":
            print(json.dumps(cq.summary(Path(a.root).resolve() if a.root else LIVE_ROOT), ensure_ascii=False))
            return 0
        if a.cmd == "deps":
            problems, notes = deps(Path(a.root).resolve() if a.root else LIVE_ROOT)
            print(json.dumps({"ok": not problems, "problems": problems, "notes": notes, "toggle_enabled": driver_enabled(),
                              "toggle_file": str(toggle_config_path())}))
            return 0 if not problems else 1
        if a.cmd == "solo-notices":
            print(solo_notices(max(1, a.n), a.json, a.dir))
            return 0
        print(template(a.call8[:8]))
        print("# " + solo_notices(3).replace("\n", "\n# "), file=sys.stderr)  # read before writing JOURNAL; stdout unchanged
        return 0
    except Refused as e:
        print(str(e.code), file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
