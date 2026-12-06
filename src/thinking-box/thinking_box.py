#!/usr/bin/env python3
"""Thinking box (awareness bubble) v1: plumbing only.

Directed by Drayden on voice call 8d6121ae, 2026-11-24 about 10:15 PM MST. Built on Iris's
computer (this box). Shipped OFF (config/thinking_box.json). Not wired into live calls,
HOT_START, close-out or the voice loop.

What it is
  * A separate process with its own clock-driven heartbeat, set in beats per minute
    (default 66 BPM, about 0.909 s per beat; clamped to 1..3600 BPM). The loop rereads the
    config every beat, so a change applies without a restart. Knob: tbox.py bpm 66|+10|-10.
  * Each beat reads, from files only, whatever is new since the last beat:
      - live turns from the voice monitor's capture (/workspace/voice-monitor/live-capture/
        day-YYYY-MM-DD.jsonl: relayed requests from the call and Iris's replies),
      - finished call files (agent voice-calls/call-*.json: the full spoken turns, both sides),
      - new raw transcript pointers (ai-memory/transcripts/MANIFEST.jsonl),
      - the existing summary files (SUMMARIES.md, hot/HOT_START.txt, memory_focus.md, ...).
    Byte offsets and seen-sets are kept so nothing is counted twice or dropped.
  * A bounded perception window (newest first) of recent turns plus summary context.
  * A handoff point: handoff/perception_snapshot.json plus read_snapshot(), which a turn loop
    COULD read later. Nothing reads it today.
  * Preemption: a watcher thread polls every 0.25 s. Only Drayden's own turns trigger it
    (Drayden, 10:34 PM MST): user-role relay/wrap-up lines in live-capture, user-role rows in the
    search index (voice relays and his owner-chat messages), or a ping on run/TURN. Iris's replies
    and system messages (call-ended notices, routine/background/tool text) are shed, never triggers.
    In turn_mode "freeze", or while the manual sentinel run/FREEZE exists, the loop stops at once. A beat in progress checks the freeze
    between every line and chunk, aborts, and commits nothing. The loop resumes only after a
    quiet period (default 2 s; was 20 s, shortened by Drayden 2026-11-24 10:29 PM MST) with no activity, and never while run/FREEZE exists.
  * Turn mode (Drayden, 10:30 PM MST): by default a turn no longer stops the box. It QUIETS DOWN:
    turn activity puts it in a "quiet" state where it keeps a faint pulse at quiet_beats_per_minute
    (default 6) and does light work only (advance the live-capture cursor and append new turn text
    to the window, inside a small time budget, in memory, at low CPU priority). No summary rereads,
    no call files, no disk writes. Two seconds after the last activity it returns to the full beat.
    turn_mode "freeze" restores the old full stop on a turn. run/FREEZE is always a hard stop.
  * Idle beats write nothing and print nothing. No model calls, no network, standard library only.
  * Post-call contemplation through the beat loop (Drayden, call cab8967e, 2026-11-25 about 1:22 AM MST;
    toggle contemplation_via_beat_loop): the close-out driver hands the JOURNAL text it is about to append to
    handoff/contemplation/; on full beats the box walks it one unit (sentence or line) per beat at
    contemplation_beats_per_minute (3600 = 60 Hz), with a perception brief beside each unit, writes the per-beat
    trace to ai-memory/contemplation/beats/, and hands the identical text back. The driver then appends it to the
    journal as before. The box never writes the journal. See contemplation_walk.py. At start the box writes
    run/capabilities.json so the driver knows the running process has this code.
"""
import copy
import hashlib
import json
import logging
import logging.handlers
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import budget as budget_mod  # noqa: E402  thinking budget: ready but unused (10:51 PM MST)
import triage as triage_mod  # noqa: E402  relevance triage (10:49 PM MST)
import model_client  # noqa: E402  THOUGHT calls (10:58 PM MST); fires only when model_enabled
import contemplation_walk as cwalk  # noqa: E402  post-call contemplation through the beat loop (2026-11-25 1:22 AM MST)
import awareness_loop as aw  # noqa: E402  live awareness loop: anchor, one-hop drift, depth dives, decaying threads (2026-11-25 9:20 AM MST)
import solo_window as solo  # noqa: E402  solo contemplation window, model-free (Drayden, call f73d47a4, 2026-11-25 ~11:07 PM MST)
import queue  # noqa: E402


def _load_audio_hook():
    """Audio enrichment hook (jobs/audio-enrich/tb_hook.py), added 2026-11-24 about 11:35 PM MST. Loaded by file path
    (no sys.path change). Missing or broken -> None and the box runs exactly as before. The hook itself is a no-op
    unless config 'audio_enrich.audio_enrich_enabled' is true (ships false)."""
    try:
        import importlib.util
        p = Path(__file__).resolve().parent.parent / "audio-enrich" / "tb_hook.py"
        spec = importlib.util.spec_from_file_location("iris_audio_tb_hook", p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


_audio_hook = _load_audio_hook()

JOB = Path(__file__).resolve().parent
ROOT = JOB.parents[1]
DEFAULT_CONFIG = ROOT / "config" / "thinking_box.json"
MST = timezone(timedelta(hours=-7), "MST")
AGENT_DIR = Path("/home/box/agent-data")
VOICE_CALLS = AGENT_DIR / "agents" / "4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82" / "voice-calls"
AIM = ROOT / "ai-memory"

DEFAULTS = {
    "enabled": False,
    "beats_per_minute": 66.0,
    "quiet_seconds_after_turn": 2.0,
    "turn_mode": "quiet",
    "quiet_beats_per_minute": 6.0,
    "quiet_beat_budget_ms": 20.0,
    "nice": 10,
    "freeze_poll_seconds": 0.25,
    "window_max_turns": 200,
    "window_max_chars_per_turn": 20000,
    "window_max_total_chars": 400000,
    "summary_excerpt_chars": 4000,
    "backfill_hours_on_first_run": 24.0,
    "debug_log_idle_beats": False,
    # relevance triage (Drayden, 10:49 PM MST)
    "triage_enabled": True,
    "triage_top_n": 10,
    "triage_budget_ms": 15.0,
    "triage_focus_turns": 6,
    "triage_thread_terms": 12,
    # age weighting (stale-summary fix, 2026-11-24 11:06 PM MST): summaries fade faster than turns
    "triage_turn_half_life_hours": 6.0,
    "triage_turn_age_floor": 0.35,
    "triage_summary_half_life_hours": 2.0,
    "triage_summary_age_floor": 0.10,
    "triage_supersede_min_terms": 2,
    "triage_supersede_factor": 0.5,
    # thinking budget for future model access (Drayden, 10:51 PM MST); nothing uses it yet
    "model_calls_per_minute": 2,
    "tokens_per_hour": 10000,
    "breaker_reset_minutes": 10.0,
    "dollars_per_day": 1.0,
    # model hookup for THOUGHT entries (Drayden, 10:58 PM MST; test override of the subscription-only rule)
    "model_enabled": False,
    "model_name": "grok-4.3",
    "model_max_tokens": 150,
    "model_timeout_seconds": 20.0,
    "model_items_max": 5,
    "price_in_per_million": 1.25,
    "price_out_per_million": 2.5,
    # post-call contemplation through the beat loop (Drayden, call cab8967e, 2026-11-25 about 1:22 AM MST):
    # the close-out hands the JOURNAL text to the box, which walks it one unit per beat at
    # contemplation_beats_per_minute (3600 = 60 Hz) and hands the identical text back. Off = old direct write.
    "contemplation_via_beat_loop": False,
    "contemplation_beats_per_minute": 3600.0,
    "contemplation_beats_per_unit": 1,
    "contemplation_trace_dir": str(AIM / "contemplation" / "beats"),
    # live awareness loop (Drayden, call 9634dedb, 2026-11-25 9:18-9:20 AM MST); see awareness_loop.py. Off = unchanged box.
    **aw.DEFAULTS,
    # solo contemplation window (Drayden, call f73d47a4, 2026-11-25 ~11:07 PM MST); see solo_window.py. Off = unchanged box.
    **solo.DEFAULTS,
}
BPM_MIN, BPM_MAX = 1.0, 36000.0  # raised from 3600 by Drayden 2026-11-25 1:12 AM MST (600 Hz test); was 600 before 2026-11-24 10:44 PM
DEFAULT_BPM = 66.0
TURN_MODES = ("quiet", "freeze")
FULL, QUIET, FROZEN = "full", "quiet", "frozen"
SEEN_IDS_CAP = 5000
RAW_POINTERS_CAP = 20
FULL_SUMMARY_BYTES = 20000
SCHEMA = "thinking-box/perception-snapshot/v1"


def default_paths():
    return {
        "state_dir": str(JOB / "state"),
        "run_dir": str(JOB / "run"),
        "log_dir": str(JOB / "logs"),
        "handoff_dir": str(JOB / "handoff"),
        "live_capture_dir": "/workspace/voice-monitor/live-capture",
        "voice_calls_dir": str(VOICE_CALLS),
        "manifest": str(AIM / "transcripts" / "MANIFEST.jsonl"),
        "summary_files": [
            str(AIM / "transcripts" / "summaries" / "SUMMARIES.md"),
            str(AIM / "transcripts" / "CLOSEOUT_NOTES.md"),
            str(AIM / "hot" / "HOT_START.txt"),
            str(AIM / "hot" / "memory_focus.md"),
            str(AIM / "hot" / "where_we_are.md"),
            str(AIM / "hot" / "present_shape.md"),
            str(AIM / "hot" / "near_field_digest.txt"),
            str(AIM / "hot" / "epicenter.md"),
            str(AIM / "hot" / "standing_goals.md"),
        ],
        # Turn-activity signals for preemption. mode: file | dir | newest (newest match of glob in a dir)
        "activity": [
            # Drayden-only triggers (Drayden, 10:34 PM MST). System messages are shed, not triggers.
            {"name": "live-capture", "mode": "user_lines", "path": "/workspace/voice-monitor/live-capture", "glob": "day-*.jsonl"},
            {"name": "search-index", "mode": "user_index", "path": str(AGENT_DIR / "search-index.db"),
             "agent_id": "4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82"},
            # explicit ping a future turn loop would send ONLY when Drayden starts a turn
            {"name": "turn-ping", "mode": "file", "path": str(JOB / "run" / "TURN")},
        ],
    }


# ----------------------------------------------------------------- config / toggle
def config_path():
    p = os.environ.get("THINKING_BOX_CONFIG", "").strip()
    return Path(p) if p else DEFAULT_CONFIG


def _resolve(p):
    p = Path(os.path.expanduser(str(p)))
    return p if p.is_absolute() else (JOB / p)


def _num(v):
    try:
        f = float(v)
        return f if f == f and f not in (float("inf"), float("-inf")) else None
    except (TypeError, ValueError):
        return None


def clamp_bpm(v):
    return round(min(BPM_MAX, max(BPM_MIN, float(v))), 3)


def load_config(path=None):
    """Return the merged config dict. Missing or unreadable config means enabled False (fail closed)."""
    path = Path(path) if path else config_path()
    block = {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        b = raw.get("thinking_box", {})
        block = b if isinstance(b, dict) else {}
    except (OSError, ValueError):
        block = {}
    cfg = dict(DEFAULTS)
    for k in DEFAULTS:
        if k in block:
            cfg[k] = block[k]
    cfg["enabled"] = block.get("enabled") is True
    env = os.environ.get("THINKING_BOX_ENABLED", "").strip()
    if env in ("0", "1"):
        cfg["enabled"] = env == "1"
    # Heartbeat: beats_per_minute is the control (Drayden, 10:21 PM MST). A legacy heartbeat_seconds
    # is honoured only when beats_per_minute is absent. Bad values fall back to 66 BPM.
    bpm = None
    if "beats_per_minute" in block:
        bpm = _num(block["beats_per_minute"])
    elif "heartbeat_seconds" in block:
        hs = _num(block["heartbeat_seconds"])
        bpm = 60.0 / hs if hs and hs > 0 else None
    cfg["beats_per_minute"] = clamp_bpm(bpm if bpm is not None else DEFAULT_BPM)
    cfg["heartbeat_seconds"] = 60.0 / cfg["beats_per_minute"]
    cfg["turn_mode"] = cfg["turn_mode"] if cfg["turn_mode"] in TURN_MODES else "quiet"
    cfg["triage_enabled"] = cfg["triage_enabled"] is not False
    for k, lo, hi in (("triage_top_n", 1, 100), ("triage_focus_turns", 1, 50), ("triage_thread_terms", 1, 50)):
        try:
            cfg[k] = min(hi, max(lo, int(cfg[k])))
        except (TypeError, ValueError):
            cfg[k] = DEFAULTS[k]
    for k, lo, hi in (("triage_turn_half_life_hours", 0.05, 720.0), ("triage_summary_half_life_hours", 0.05, 720.0),
                      ("triage_turn_age_floor", 0.0, 1.0), ("triage_summary_age_floor", 0.0, 1.0),
                      ("triage_supersede_factor", 0.0, 1.0)):
        v = _num(cfg[k])
        cfg[k] = min(hi, max(lo, v if v is not None else DEFAULTS[k]))
    try:
        cfg["triage_supersede_min_terms"] = min(12, max(0, int(cfg["triage_supersede_min_terms"])))
    except (TypeError, ValueError):
        cfg["triage_supersede_min_terms"] = DEFAULTS["triage_supersede_min_terms"]
    tb_ms = _num(cfg["triage_budget_ms"])
    cfg["triage_budget_ms"] = min(500.0, max(1.0, tb_ms if tb_ms is not None else DEFAULTS["triage_budget_ms"]))
    cfg.update(budget_mod.limits_from(cfg))
    cfg["model_enabled"] = cfg["model_enabled"] is True
    cfg["model_name"] = str(cfg["model_name"] or DEFAULTS["model_name"])
    for k, lo, hi in (("model_max_tokens", 16, 1000), ("model_items_max", 1, 10)):
        try:
            cfg[k] = min(hi, max(lo, int(cfg[k])))
        except (TypeError, ValueError):
            cfg[k] = DEFAULTS[k]
    for k, lo, hi in (("model_timeout_seconds", 2.0, 120.0), ("price_in_per_million", 0.0, 1000.0), ("price_out_per_million", 0.0, 1000.0)):
        v = _num(cfg[k])
        cfg[k] = min(hi, max(lo, v if v is not None else DEFAULTS[k]))
    qb = _num(cfg["quiet_beats_per_minute"])
    cfg["quiet_beats_per_minute"] = clamp_bpm(qb if qb is not None else DEFAULTS["quiet_beats_per_minute"])
    cfg["quiet_heartbeat_seconds"] = 60.0 / cfg["quiet_beats_per_minute"]
    cfg["contemplation_via_beat_loop"] = cfg["contemplation_via_beat_loop"] is True
    cb = _num(cfg["contemplation_beats_per_minute"])
    cfg["contemplation_beats_per_minute"] = clamp_bpm(cb if cb is not None else DEFAULTS["contemplation_beats_per_minute"])
    cfg["contemplation_heartbeat_seconds"] = 60.0 / cfg["contemplation_beats_per_minute"]
    try:
        cfg["contemplation_beats_per_unit"] = min(600, max(1, int(cfg["contemplation_beats_per_unit"])))
    except (TypeError, ValueError):
        cfg["contemplation_beats_per_unit"] = DEFAULTS["contemplation_beats_per_unit"]
    cfg.update(aw.normalize(cfg))
    cfg.update(solo.normalize(cfg))
    cfg["contemplation_trace_dir"] = str(_resolve(str(cfg["contemplation_trace_dir"] or DEFAULTS["contemplation_trace_dir"])))
    qms = _num(cfg["quiet_beat_budget_ms"])
    cfg["quiet_beat_budget_ms"] = min(1000.0, max(1.0, qms if qms is not None else DEFAULTS["quiet_beat_budget_ms"]))
    try:
        cfg["nice"] = min(19, max(0, int(cfg["nice"])))
    except (TypeError, ValueError):
        cfg["nice"] = DEFAULTS["nice"]
    for k in ("quiet_seconds_after_turn", "freeze_poll_seconds", "backfill_hours_on_first_run"):
        try:
            cfg[k] = max(0.0, float(cfg[k]))
        except (TypeError, ValueError):
            cfg[k] = DEFAULTS[k]
    cfg["freeze_poll_seconds"] = min(max(cfg["freeze_poll_seconds"], 0.05), 5.0)
    for k in ("window_max_turns", "window_max_chars_per_turn", "window_max_total_chars", "summary_excerpt_chars"):
        try:
            cfg[k] = max(1, int(cfg[k]))
        except (TypeError, ValueError):
            cfg[k] = DEFAULTS[k]
    paths = default_paths()
    over = block.get("paths", {})
    if isinstance(over, dict):
        paths.update(over)
    for k in ("state_dir", "run_dir", "log_dir", "handoff_dir", "live_capture_dir", "voice_calls_dir", "manifest"):
        paths[k] = _resolve(paths[k])
    paths["summary_files"] = [_resolve(p) for p in paths["summary_files"]]
    acts = []
    for a in paths["activity"]:
        a = dict(a)
        a["path"] = _resolve(a["path"])
        acts.append(a)
    paths["activity"] = acts
    cfg["paths"] = paths
    cfg["_config_file"] = str(path)
    return cfg


# ----------------------------------------------------------------- crash-safe files
def atomic_write_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    dfd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def atomic_write_json(path, obj):
    atomic_write_bytes(path, (json.dumps(obj, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))


def fresh_state():
    return {"version": 1, "beats_committed": 0, "first_run_done": False, "committed_at": None,
            "live": {"offsets": {}, "seen_ids": [], "call_ids": {}},
            "calls": {"dir_mtime_ns": None, "seen": {}},
            "manifest": {"offset": 0},
            "summaries": {},
            "window": {"turns": [], "raw_transcripts": [], "thoughts": []}, "thought_refs": []}


def load_state(state_dir):
    """Newest valid of state.json, then state.prev.json; otherwise a fresh state."""
    for name in ("state.json", "state.prev.json"):
        p = Path(state_dir) / name
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict) and d.get("version") == 1:
                return d, name
        except (OSError, ValueError):
            continue
    return fresh_state(), None


def save_state(state_dir, state):
    state_dir = Path(state_dir)
    cur = state_dir / "state.json"
    if cur.exists():
        try:
            old = cur.read_bytes()
            json.loads(old)
            atomic_write_bytes(state_dir / "state.prev.json", old)
        except (OSError, ValueError):
            pass
    atomic_write_json(cur, state)


# ----------------------------------------------------------------- preemption
class Preempted(Exception):
    """Raised inside a beat when the conversation needs the floor. The beat commits nothing."""


# ----------------------------------------------------------------- who is speaking
# A user-role message is Drayden's own voice (a relay of what he said on the call, or his last
# words at wrap-up) or his typed owner-chat message, UNLESS its text carries a system marker:
# then it is noise that the box sheds. Assistant rows are Iris. Anything that cannot be
# attributed is treated as "unknown": never a trigger.
SYSTEM_PREFIXES = ("The call ended.", "[", "<", "background task", "routine ", "routine:", "subagent",
                   "system:", "task completed", "task finished", "search results")
SYSTEM_SUBSTRINGS = ("GROK_BOT_HIDDEN_PROMPT", "GROK_BOT_OWNER_VOICE_PROMPT", "<system", "[inbound]")
WRAPUP_MARKER = "What the user said on the call:"


def classify_text(role, text, kind=None):
    """Return "drayden", "iris", "system" or "unknown"."""
    t = (text or "").lstrip()
    if role == "assistant":
        return "iris"
    if role != "user":
        return "unknown"
    low = t.lower()
    if kind == "end" or any(low.startswith(p.lower()) for p in SYSTEM_PREFIXES) or any(x in t for x in SYSTEM_SUBSTRINGS):
        if WRAPUP_MARKER in t and not t.startswith("The call ended."):
            return "drayden"  # the caller's own last words, relayed at wrap-up
        return "system"
    if not t:
        return "unknown"
    return "drayden"


def classify_live(rec):
    kind = rec.get("kind")
    if kind == "end":
        return "system"
    return classify_text(rec.get("role"), rec.get("text"), kind)


class UserTail:
    """Trigger detector for the live-capture files: reads only the new complete lines of the newest
    day file (its own cursor, separate from ingestion) and reports Drayden-originated ones."""

    def __init__(self, spec):
        self.spec = spec
        self.name = None
        self.off = None
        self.shed = 0

    def _newest(self):
        p = self.spec["path"]
        try:
            names = sorted(e.name for e in os.scandir(p) if e.is_file() and Path(e.name).match(self.spec.get("glob", "*")))
        except OSError:
            return None, None
        if not names:
            return None, None
        try:
            return names[-1], os.stat(Path(p) / names[-1]).st_size
        except OSError:
            return None, None

    def baseline(self):
        self.name, self.off = self._newest()

    def poll(self):
        name, size = self._newest()
        if name is None:
            return []
        if name != self.name:
            self.name, self.off = name, 0
        if size < (self.off or 0):
            self.off = 0
        if size == self.off:
            return []
        hits = []
        with open(Path(self.spec["path"]) / name, "rb") as f:
            f.seek(self.off)
            data = f.read(min(size - self.off, 1 << 20))
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        self.off += cut + 1
        for line in data[: cut + 1].splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("type") != "item":
                continue
            who = classify_live(rec)
            if who == "drayden":
                hits.append(rec.get("entry_id") or "?")
            elif who == "system":
                self.shed += 1
        return hits


class UserIndex:
    """Trigger detector for the search index: when the db or its WAL changes (a stat), it reads the
    recent user-role rows (last recent_ms, default 2 min), read-only, and reports Drayden-originated
    entry ids it has not seen before. Row ids are NOT used: the index rebuilds itself and re-inserts
    rows with new ids. Iris's replies (assistant rows) and system-marked rows never trigger."""

    def __init__(self, spec):
        self.spec = spec
        self.seen = set()
        self.sig = None
        self.shed = 0
        self.errors = 0
        self.ready = False

    def _sig(self):
        out = []
        for suffix in ("", "-wal"):
            try:
                st = os.stat(str(self.spec["path"]) + suffix)
                out.append((st.st_mtime_ns, st.st_size))
            except OSError:
                out.append(None)
        return tuple(out)

    def _rows(self):
        import sqlite3  # local file only; read-only URI
        con = sqlite3.connect(f"file:{self.spec['path']}?mode=ro", uri=True, timeout=1)
        try:
            q = "SELECT entry_id, role, body FROM messages WHERE role = 'user' AND timestamp_ms >= ?"
            args = [int(time.time() * 1000) - int(self.spec.get("recent_ms", 120000))]
            if self.spec.get("agent_id"):
                q += " AND agent_id = ?"
                args.append(self.spec["agent_id"])
            return con.execute(q, args).fetchall()
        finally:
            con.close()

    def baseline(self):
        self.sig = self._sig()
        try:
            self.seen = {r[0] for r in self._rows()}  # already there at start: not a new turn
            self.ready = True
        except Exception:
            self.ready = False
            self.errors += 1

    def poll(self):
        sig = self._sig()
        if sig == self.sig:
            return []
        self.sig = sig
        if not self.ready:
            self.baseline()
            return []
        try:
            rows = self._rows()
        except Exception:
            self.errors += 1
            return []
        hits = []
        for eid, role, body in rows:
            if eid in self.seen:
                continue
            self.seen.add(eid)
            who = classify_text(role, body)
            if who == "drayden":
                hits.append(eid)
            elif who == "system":
                self.shed += 1
        if len(self.seen) > 5000:
            self.seen = {r[0] for r in rows}
        return hits


def _sig(spec):
    p = spec["path"]
    try:
        mode = spec.get("mode", "file")
        if mode == "dir":
            st = os.stat(p)
            return (st.st_mtime_ns,)
        if mode == "newest":
            names = sorted(e.name for e in os.scandir(p) if e.is_file() and Path(e.name).match(spec.get("glob", "*")))
            if not names:
                return ("empty",)
            st = os.stat(Path(p) / names[-1])
            return (names[-1], st.st_mtime_ns, st.st_size)
        st = os.stat(p)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


class Preemption:
    """Freeze detector. poll() is cheap (a handful of stat calls). check() raises Preempted."""

    def __init__(self, cfg_getter, log=None, clock=time.monotonic):
        self._cfg = cfg_getter
        self._clock = clock
        self._log = log or logging.getLogger("thinking_box.null")
        self._last = None
        self.last_activity = None
        self.last_reason = None
        self._frozen = threading.Event()
        self._full = threading.Event()
        self._full.set()
        self.mode = FULL
        self._lock = threading.Lock()
        self.freezes = 0
        self.quiets = 0
        self._detectors = {}
        self._hit_ids = set()

    @property
    def sentinel(self):
        return Path(self._cfg()["paths"]["run_dir"]) / "FREEZE"

    def poll(self):
        """Return the mode: "full" (no recent turn), "quiet" (turn activity, turn_mode quiet),
        or "frozen" (run/FREEZE exists, or turn activity with turn_mode freeze)."""
        cfg = self._cfg()
        now = self._clock()
        with self._lock:
            first = self._last is None
            sigs, changed = {}, []
            for a in cfg["paths"]["activity"]:
                mode = a.get("mode", "file")
                if mode in ("user_lines", "user_index"):
                    key = (a["name"], mode, str(a["path"]))
                    det = self._detectors.get(key)
                    if det is None:
                        det = self._detectors[key] = (UserTail(a) if mode == "user_lines" else UserIndex(a))
                        det.baseline()  # starting up (or a new detector) is not a turn
                    else:
                        # the same relay shows up in the index first and in live-capture ~10 s later:
                        # an entry id counts as a trigger once
                        new = [h for h in det.poll() if h not in self._hit_ids]
                        if new:
                            self._hit_ids.update(new)
                            if len(self._hit_ids) > 2000:
                                self._hit_ids = set(list(self._hit_ids)[-1000:])
                            changed.append(a["name"])
                    continue
                sigs[a["name"]] = _sig(a)
            if not first:
                changed += [k for k, v in sigs.items() if self._last.get(k, v) != v]
            self._last = sigs
            if changed:
                self.last_activity = now
                self.last_reason = "activity:" + ",".join(changed)
            hold = self.sentinel.exists()
            recent = self.last_activity is not None and (now - self.last_activity) < cfg["quiet_seconds_after_turn"]
            if hold:
                mode = FROZEN
            elif recent:
                mode = QUIET if cfg["turn_mode"] == "quiet" else FROZEN
            else:
                mode = FULL
            prev = self.mode
            if mode != prev:
                self.mode = mode
                quiet_for = (now - self.last_activity) if self.last_activity else -1
                if mode == FROZEN:
                    self.freezes += 1
                    self._log.info("FREEZE reason=%s", "sentinel:FREEZE (hard stop)" if hold else self.last_reason)
                elif mode == QUIET:
                    self.quiets += 1
                    if prev == FROZEN:
                        self._log.info("RESUME into QUIET (hard stop released) reason=%s", self.last_reason)
                    else:
                        self._log.info("QUIET reason=%s", self.last_reason)
                elif prev == FROZEN:
                    self._log.info("RESUME quiet_for=%.1fs", quiet_for)
                else:
                    self._log.info("FULL quiet_for=%.1fs", quiet_for)
                self._full.set() if mode == FULL else self._full.clear()
                self._frozen.set() if mode == FROZEN else self._frozen.clear()
            return mode

    def shed_count(self):
        return sum(getattr(d, "shed", 0) for d in self._detectors.values())

    def is_frozen(self):
        return self._frozen.is_set()

    def check(self):
        """Guard for a FULL beat: yields to any turn (quiet or frozen)."""
        if not self._full.is_set():
            raise Preempted(self.last_reason or self.mode)

    @property
    def hard(self):
        """Guard for a light (quiet) beat: yields only to the hard stop."""
        return _HardGuard(self)


class _HardGuard:
    def __init__(self, pre):
        self._pre = pre

    def check(self):
        if self._pre.is_frozen():
            raise Preempted("hard stop")

    def is_frozen(self):
        return self._pre.is_frozen()


class NeverFrozen:
    def check(self):
        pass

    def is_frozen(self):
        return False


# ----------------------------------------------------------------- sources
def _mst_epoch(s):
    try:
        return datetime.strptime(s.replace(" MST", ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=MST).timestamp()
    except (AttributeError, ValueError):
        return None


def _fmt(t):
    return datetime.fromtimestamp(t, MST).strftime("%Y-%m-%d %H:%M:%S MST") if t else None


def _clip(text, cap):
    text = text if isinstance(text, str) else ("" if text is None else str(text))
    return (text[:cap], True) if len(text) > cap else (text, False)


def _count(work, who):
    c = work.setdefault("ingested", {"drayden": 0, "iris": 0, "system_shed": 0, "unknown_shed": 0})
    k = who if who in ("drayden", "iris") else ("system_shed" if who == "system" else "unknown_shed")
    c[k] = c.get(k, 0) + 1


def _live_files(d):
    try:
        return sorted(e.name for e in os.scandir(d) if e.is_file() and e.name.startswith("day-") and e.name.endswith(".jsonl"))
    except OSError:
        return []


def ingest_live(work, cfg, pre, now, first_run, deadline=None):
    """deadline (time.monotonic value) bounds a light beat: it stops at a line boundary and keeps
    the offset of the last line it took, so the rest is read on a later beat, exactly once."""
    d = cfg["paths"]["live_capture_dir"]
    live = work["live"]
    seen = set(live["seen_ids"])
    new_turns, cap = [], cfg["window_max_chars_per_turn"]
    cutoff = now - cfg["backfill_hours_on_first_run"] * 3600
    taken = 0
    for name in _live_files(d):
        p = Path(d) / name
        try:
            st = p.stat()
        except OSError:
            continue
        off = live["offsets"].get(name)
        if off is None:
            off = st.st_size if (first_run and st.st_mtime < cutoff) else 0
        if st.st_size < off:  # truncated or replaced: re-read, entry ids stop duplicates
            off = 0
        if st.st_size == off:
            live["offsets"][name] = off
            continue
        out_of_time = False
        with open(p, "rb") as f:
            f.seek(off)
            while True:
                pre.check()
                if deadline is not None and taken and time.monotonic() > deadline:
                    out_of_time = True  # at least one line per light beat, so it always makes progress
                    break
                line = f.readline()
                if not line or not line.endswith(b"\n"):
                    break  # partial last line stays unread until it is complete
                off += len(line)
                taken += 1
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("type") == "reconciled":
                    for eid in rec.get("entry_ids") or []:
                        live["call_ids"][eid] = rec.get("call_id")
                    continue
                if rec.get("type") != "item":
                    continue
                eid = rec.get("entry_id") or f"{name}:{off}"
                if eid in seen:
                    continue
                seen.add(eid)
                live["seen_ids"].append(eid)
                kind = rec.get("kind")
                who = classify_live(rec)
                _count(work, who)
                if who not in ("drayden", "iris"):
                    continue  # system notices and unattributable lines are shed, not kept as turns
                side = "iris" if who == "iris" else ("drayden (relayed by the call agent)" if kind == "relay" else "drayden (last words at wrap-up)")
                text, trunc = _clip(rec.get("text"), cap)
                t = _mst_epoch(rec.get("time")) or now
                new_turns.append({"key": "live:" + eid, "source": "live-capture", "file": name, "call_id": rec.get("call_id"),
                                  "t": t, "time": _fmt(t), "side": side, "kind": kind, "text": text, "truncated": trunc})
        live["offsets"][name] = off
        if out_of_time:
            break
    if len(live["seen_ids"]) > SEEN_IDS_CAP:
        live["seen_ids"] = live["seen_ids"][-SEEN_IDS_CAP:]
    if len(live["call_ids"]) > SEEN_IDS_CAP:
        live["call_ids"] = dict(list(live["call_ids"].items())[-SEEN_IDS_CAP:])
    return new_turns


def ingest_calls(work, cfg, pre, now, first_run):
    d = cfg["paths"]["voice_calls_dir"]
    calls = work["calls"]
    try:
        dm = os.stat(d).st_mtime_ns
    except OSError:
        return []
    out, cap = [], cfg["window_max_chars_per_turn"]
    cutoff = now - cfg["backfill_hours_on_first_run"] * 3600
    try:
        names = sorted(e.name for e in os.scandir(d) if e.is_file() and e.name.startswith("call-") and e.name.endswith(".json"))
    except OSError:
        return []
    complete = True
    for name in names:
        pre.check()
        p = Path(d) / name
        try:
            st = p.stat()
        except OSError:
            continue
        sig = [st.st_mtime_ns, st.st_size]
        if calls["seen"].get(name) == sig:
            continue
        if first_run and st.st_mtime < cutoff:
            calls["seen"][name] = sig
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            complete = False  # being written; retry next beat
            continue
        cid = data.get("callId") or name[:-5]
        for turn in data.get("turns") or []:
            pre.check()
            t = (turn.get("atMs") or data.get("startedAtMs") or now * 1000) / 1000.0
            spk = turn.get("speaker")
            who = "drayden" if spk == "user" else ("iris" if spk == "assistant" else "system")
            _count(work, who)
            if who == "system":
                continue
            text, trunc = _clip(turn.get("text"), cap)
            out.append({"key": f"call:{cid}:{turn.get('id')}", "source": "voice-call-file", "file": name, "call_id": cid,
                        "t": t, "time": _fmt(t), "side": who,
                        "kind": "spoken", "text": text, "truncated": trunc})
        calls["seen"][name] = sig
    if complete:
        calls["dir_mtime_ns"] = dm
    return out


def ingest_manifest(work, cfg, pre, first_run):
    p = cfg["paths"]["manifest"]
    m = work["manifest"]
    try:
        size = os.stat(p).st_size
    except OSError:
        return []
    if first_run and not m.get("offset"):
        m["offset"] = size
        return []
    off = m.get("offset", 0)
    if size < off:
        off = 0
    out = []
    with open(p, "rb") as f:
        f.seek(off)
        while True:
            pre.check()
            line = f.readline()
            if not line or not line.endswith(b"\n"):
                break
            off += len(line)
            try:
                r = json.loads(line)
            except ValueError:
                continue
            out.append({k: r.get(k) for k in ("filename", "name", "kind", "bytes", "call_start", "sha256")})
    m["offset"] = off
    return out


def ingest_summaries(work, cfg, pre):
    """Re-read a summary file only when its size or mtime changed. Returns names that changed."""
    changed, n = [], cfg["summary_excerpt_chars"]
    for p in cfg["paths"]["summary_files"]:
        pre.check()
        key = str(p)
        try:
            st = os.stat(p)
        except OSError:
            if key in work["summaries"]:
                work["summaries"][key]["missing"] = True
            continue
        old = work["summaries"].get(key)
        if old and old.get("mtime_ns") == st.st_mtime_ns and old.get("size") == st.st_size:
            continue
        h = hashlib.sha256()
        with open(p, "rb") as f:
            while True:
                pre.check()
                b = f.read(65536)
                if not b:
                    break
                h.update(b)
            if st.st_size <= FULL_SUMMARY_BYTES:
                f.seek(0)
                body, part = f.read().decode("utf-8", "replace"), "full"
            elif p.name == "SUMMARIES.md":  # append-only: the newest block is at the end
                f.seek(max(0, st.st_size - n * 2))
                body = f.read().decode("utf-8", "replace")
                i = body.rfind("\n## ", 0, max(0, len(body) - 1))
                body = body[i + 1:] if i >= 0 and len(body) - i <= n * 2 else body[-n:]
                part = "tail"
            else:
                f.seek(0)
                body, part = f.read(n * 2).decode("utf-8", "replace")[:n], "head"
        work["summaries"][key] = {"path": key, "name": p.name, "mtime_ns": st.st_mtime_ns, "size": st.st_size,
                                  "modified": _fmt(st.st_mtime), "sha256": h.hexdigest(), "excerpt_part": part,
                                  "excerpt": body, "missing": False}
        changed.append(p.name)
    return changed


def merge_window(window, new_turns, cfg):
    by_key = {t["key"]: t for t in window["turns"]}
    for t in new_turns:
        by_key.setdefault(t["key"], t)
    turns = sorted(by_key.values(), key=lambda t: (t["t"], t["key"]), reverse=True)[: cfg["window_max_turns"]]
    total, kept = 0, []
    for t in turns:
        total += len(t["text"])
        if kept and total > cfg["window_max_total_chars"]:
            break
        kept.append(t)
    window["turns"] = kept


def nothing_new(state, cfg):
    """Cheap stat-only check; True means an idle beat (no reads, no writes)."""
    if not state.get("first_run_done"):
        return False
    P = cfg["paths"]
    offs = state["live"]["offsets"]
    for name in _live_files(P["live_capture_dir"]):
        try:
            if os.stat(Path(P["live_capture_dir"]) / name).st_size != offs.get(name):
                return False
        except OSError:
            continue
    try:
        if os.stat(P["voice_calls_dir"]).st_mtime_ns != state["calls"]["dir_mtime_ns"]:
            return False
    except OSError:
        pass
    try:
        if os.stat(P["manifest"]).st_size != state["manifest"]["offset"]:
            return False
    except OSError:
        pass
    for p in P["summary_files"]:
        old = state["summaries"].get(str(p))
        try:
            st = os.stat(p)
        except OSError:
            if old and not old.get("missing"):
                return False
            continue
        if not old or old.get("mtime_ns") != st.st_mtime_ns or old.get("size") != st.st_size:
            return False
    return True


def beat(state, cfg, pre=None, now=None):
    """One heartbeat. Returns (new_state or None if idle, stats). Raises Preempted (nothing committed)."""
    pre = pre or NeverFrozen()
    now = time.time() if now is None else now
    pre.check()
    if nothing_new(state, cfg):
        return None, {"idle": True}
    work = copy.deepcopy(state)
    first = not work.get("first_run_done")
    live = ingest_live(work, cfg, pre, now, first)
    calls = ingest_calls(work, cfg, pre, now, first)
    raw = ingest_manifest(work, cfg, pre, first)
    summ = ingest_summaries(work, cfg, pre)
    for t in live:
        if not t.get("call_id"):
            t["call_id"] = work["live"]["call_ids"].get(t["key"][5:])
    merge_window(work["window"], live + calls, cfg)
    if raw:
        work["window"]["raw_transcripts"] = (list(reversed(raw)) + work["window"]["raw_transcripts"])[:RAW_POINTERS_CAP]
    pre.check()  # last chance: the conversation still wins before anything is committed
    if work == state:  # e.g. only a partial line arrived: nothing to commit, stay idle
        return None, {"idle": True}
    work["first_run_done"] = True
    work["beats_committed"] = work.get("beats_committed", 0) + 1
    work["committed_at"] = _fmt(now)
    return work, {"idle": False, "live_turns": len(live), "call_turns": len(calls), "raw_pointers": len(raw),
                  "summaries_changed": summ, "window_turns": len(work["window"]["turns"])}


def live_unchanged(state, cfg):
    offs = state["live"]["offsets"]
    d = cfg["paths"]["live_capture_dir"]
    for name in _live_files(d):
        try:
            if os.stat(Path(d) / name).st_size != offs.get(name):
                return False
        except OSError:
            continue
    return True


def light_beat(state, cfg, guard=None, now=None):
    """Quiet-state beat: the faint pulse during a turn. Only the live-capture cursor advances and new
    turn text is appended to the window, inside quiet_beat_budget_ms. No summary rereads, no call
    files, no MANIFEST, no disk writes (the caller keeps the result in memory; the next full beat
    persists it). guard.check() aborts on the hard stop only. Returns (new_state or None, stats)."""
    guard = guard or NeverFrozen()
    now = time.time() if now is None else now
    guard.check()
    if not state.get("first_run_done") or live_unchanged(state, cfg):
        return None, {"light": True, "idle": True}
    work = dict(state)
    work["live"] = copy.deepcopy(state["live"])
    work["window"] = dict(state["window"])
    work["ingested"] = dict(state.get("ingested", {}))
    deadline = time.monotonic() + cfg["quiet_beat_budget_ms"] / 1000.0
    live = ingest_live(work, cfg, guard, now, False, deadline=deadline)
    for t in live:
        if not t.get("call_id"):
            t["call_id"] = work["live"]["call_ids"].get(t["key"][5:])
    if live:
        merge_window(work["window"], live, cfg)
    guard.check()
    if work["live"] == state["live"]:
        return None, {"light": True, "idle": True}
    return work, {"light": True, "idle": False, "live_turns": len(live), "budget_hit": not live_unchanged(work, cfg)}


# ----------------------------------------------------------------- handoff point
def build_snapshot(state, cfg, triage=None, budget=None):
    w = state["window"]
    return {"schema": SCHEMA, "triage": triage, "budget": budget, "generated_at": state.get("committed_at"), "beat": state.get("beats_committed"),
            "not_wired": True,
            "note": "Read-only perception window from the thinking box (v1 plumbing). Nothing reads this yet.",
            "window_order": "newest first",
            "ingested_totals": state.get("ingested", {}),
            "counts": {"turns": len(w["turns"]), "summary_files": len(state["summaries"]), "raw_transcripts": len(w["raw_transcripts"])},
            "turns": [{k: t[k] for k in ("time", "side", "kind", "source", "call_id", "text", "truncated")} for t in w["turns"]],
            "summary_context": [{k: s.get(k) for k in ("name", "path", "modified", "size", "sha256", "excerpt_part", "excerpt", "missing")}
                                for s in sorted(state["summaries"].values(), key=lambda s: s.get("mtime_ns") or 0, reverse=True)],
            "raw_transcripts": w["raw_transcripts"],
            "thoughts": w.get("thoughts", [])}


def snapshot_path(cfg=None):
    cfg = cfg or load_config()
    return Path(cfg["paths"]["handoff_dir"]) / "perception_snapshot.json"


def read_snapshot(path=None, max_age_seconds=None):
    """Handoff point for a future turn loop. Returns the snapshot dict, or None if absent/unreadable/stale.
    Read-only: never blocks, never writes, never starts anything."""
    p = Path(path) if path else snapshot_path()
    try:
        st = p.stat()
        if max_age_seconds is not None and time.time() - st.st_mtime > max_age_seconds:
            return None
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if d.get("schema") == SCHEMA else None
    except (OSError, ValueError, AttributeError):
        return None


def ping_turn(cfg=None):
    """What a turn loop COULD call when a turn starts: touches run/TURN, which freezes the box at once."""
    cfg = cfg or load_config()
    p = Path(cfg["paths"]["run_dir"]) / "TURN"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a"):
        os.utime(p, None)


# ----------------------------------------------------------------- daemon
def _logger(cfg):
    log = logging.getLogger("thinking_box")
    log.setLevel(logging.DEBUG)
    log.propagate = False
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()
    d = Path(cfg["paths"]["log_dir"])
    d.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(d / "thinking_box.log", maxBytes=262144, backupCount=2, encoding="utf-8")
    fmt = logging.Formatter("%(asctime)s MST | %(levelname)s | %(message)s", "%Y-%m-%d %H:%M:%S")
    fmt.converter = lambda *a: datetime.now(MST).timetuple()
    h.setFormatter(fmt)
    log.addHandler(h)
    return log


def focus_path(cfg):
    return Path(cfg["paths"]["run_dir"]) / "FOCUS.json"


def focus_item(f):
    return {"ref": "focus:pinned", "kind": "focus", "label": "contemplation focus (pinned)", "score": 999.0,
            "why": f"pinned by focus knob until {f.get('until_human')}", "text": f.get("question", "")}


def cmd_focus(args, cfg=None):
    """focus "<question>" [--minutes M] [--every S] [--max N] | focus clear | focus (show)."""
    cfg = cfg or load_config()
    p = focus_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    cur = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    if not args:
        print(json.dumps(cur, indent=1, ensure_ascii=False) if cur else "no contemplation focus")
        return 0
    if args[0] == "clear":
        if cur and cur.get("status") == "active":
            cur.update(status="done", ended=_fmt(time.time()), end_reason="cleared by knob")
            atomic_write_json(p, cur)
        print("contemplation focus cleared")
        return 0
    q, minutes, every, mx = args[0], 6.0, 60.0, 6
    rest = args[1:]
    try:
        while rest:
            k, v, rest = rest[0], rest[1], rest[2:]
            if k == "--minutes":
                minutes = max(0.5, min(60.0, float(v)))
            elif k == "--every":
                every = max(30.0, min(600.0, float(v)))  # 2 calls/min budget: never faster than 30 s
            elif k == "--max":
                mx = max(1, min(20, int(v)))
            else:
                raise ValueError(k)
    except (ValueError, IndexError):
        print('usage: focus "<question>" [--minutes M] [--every S] [--max N] | focus clear | focus', file=sys.stderr)
        return 2
    now = time.time()
    f = {"question": q, "status": "active", "set_at": _fmt(now), "until": now + minutes * 60,
         "until_human": _fmt(now + minutes * 60), "every_seconds": every, "max_thoughts": mx, "max_tokens": 220,
         "thoughts": [], "note": "contemplation THOUGHTs: never a reply, never spoken"}
    atomic_write_json(p, f)
    print(f"contemplation focus set until {f['until_human']} (every {every:.0f} s, at most {mx} thoughts)")
    return 0



def _box_keepalive_tick():
    """Start missing Iris daemons; respects stop files. Never raises into the beat loop."""
    try:
        path = Path("/workspace/iris/jobs/box-keepalive/ensure_daemons.py")
        if not path.is_file():
            return
        env = dict(os.environ)
        env["BOX_KEEPALIVE_SOURCE"] = "thinking-box"
        subprocess.Popen([sys.executable, "-B", str(path), "once"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True, env=env)
    except Exception:
        pass


class Box:
    def __init__(self, cfg_path=None):
        self.cfg_path = Path(cfg_path) if cfg_path else config_path()
        self.cfg = load_config(self.cfg_path)
        self._cfg_mtime = self._mtime()
        self.log = _logger(self.cfg)
        self.stop = threading.Event()
        self.pre = Preemption(lambda: self.cfg, self.log)
        self.triage = triage_mod.Triage()
        self.triage_dirty = True
        self._triage_next = 0.0
        self._triage_overruns = 0
        self.budget = budget_mod.Budget(Path(self.cfg["paths"]["state_dir"]) / "budget.json",
                                        lambda: budget_mod.limits_from(self.cfg))
        self._model_thread = None
        self._model_q = queue.Queue()
        self._think_now_mtime = self._think_now_sig()
        self.focus, self._focus_sig, self._focus_next, self._focus_check = None, None, 0.0, 0.0
        self.walker = cwalk.Walker(self.cfg["paths"]["handoff_dir"], self.cfg["contemplation_trace_dir"], self.log)
        self._walk_tr, self._walk_tr_t = None, None
        self.aware = aw.Awareness(triage_mod.tokens, Path(self.cfg["paths"]["state_dir"]) / "awareness.json", self.log)
        self.aware.load()
        solo.install_guard()  # process-wide no-network guard; a no-op unless a solo session is open
        self.solo = solo.SoloWindow(triage_mod.tokens, Path(self.cfg["paths"]["state_dir"]) / "solo.json", self.log)
        self._solo_next_check = 0.0
        self._solo_p, self._solo_p_t = None, 0.0
        self.state, src = load_state(self.cfg["paths"]["state_dir"])
        self.log.info("state loaded from %s (beats_committed=%s)", src or "fresh", self.state.get("beats_committed"))

    def _mtime(self):
        try:
            return os.stat(self.cfg_path).st_mtime_ns
        except OSError:
            return None

    def reload(self):
        m = self._mtime()
        if m != self._cfg_mtime:
            self._cfg_mtime = m
            old = self.cfg
            self.cfg = load_config(self.cfg_path)
            if any(old.get(k) != self.cfg.get(k) for k in ("triage_enabled", "triage_top_n", "triage_focus_turns", "triage_thread_terms",
                                                         "triage_turn_half_life_hours", "triage_summary_half_life_hours",
                                                         "triage_turn_age_floor", "triage_summary_age_floor",
                                                         "triage_supersede_min_terms", "triage_supersede_factor")):
                self.triage.sig = None
                self.triage_dirty = True
                self.log.info("triage settings changed: enabled=%s top_n=%s budget=%sms", self.cfg["triage_enabled"],
                              self.cfg["triage_top_n"], self.cfg["triage_budget_ms"])
            if any(old.get(k) != self.cfg.get(k) for k in budget_mod.DEFAULTS):
                self.log.info("budget limits changed: %s", json.dumps(budget_mod.limits_from(self.cfg)))
            if old["beats_per_minute"] != self.cfg["beats_per_minute"]:
                self.log.info("BPM changed %s -> %s (heartbeat %.3fs)", old["beats_per_minute"],
                              self.cfg["beats_per_minute"], self.cfg["heartbeat_seconds"])
            if old["turn_mode"] != self.cfg["turn_mode"] or old["quiet_beats_per_minute"] != self.cfg["quiet_beats_per_minute"]:
                self.log.info("turn behaviour changed: turn_mode %s -> %s, quiet_bpm %s -> %s", old["turn_mode"],
                              self.cfg["turn_mode"], old["quiet_beats_per_minute"], self.cfg["quiet_beats_per_minute"])
            self.log.info("config reloaded: bpm=%s heartbeat=%.3fs quiet_after=%ss poll=%ss enabled=%s",
                          self.cfg["beats_per_minute"], self.cfg["heartbeat_seconds"], self.cfg["quiet_seconds_after_turn"],
                          self.cfg["freeze_poll_seconds"], self.cfg["enabled"])
            return old
        return None

    def _watch(self):
        while not self.stop.is_set():
            try:
                self.pre.poll()
            except Exception as e:  # never let the watcher die silently
                self.log.error("watcher error: %r", e)
            self.stop.wait(self.cfg["freeze_poll_seconds"])

    def commit(self, new_state):
        save_state(self.cfg["paths"]["state_dir"], new_state)
        self.state = new_state
        self.triage_dirty = True
        self.write_snapshot()

    def write_snapshot(self):
        try:
            bs = self.budget.status()
        except Exception as e:
            bs = {"error": repr(e)}
        atomic_write_json(snapshot_path(self.cfg), build_snapshot(self.state, self.cfg, self._perception_tr(), bs))

    def _perception_tr(self):
        """Triage result plus focus and ambient/audio items: what the snapshot calls 'triage'."""
        tr = self.triage.result if self.cfg["triage_enabled"] else None
        if self.focus and self.focus.get("status") == "active":
            tr = dict(tr or {"thread_terms": []})
            tr["relevant"] = [focus_item(self.focus)] + list((tr.get("relevant") or []))
            tr["contemplation_focus"] = {k: self.focus.get(k) for k in ("question", "set_at", "until_human", "status")}
            tr["contemplation_focus"]["thoughts"] = len(self.focus.get("thoughts", []))
        if _audio_hook is not None:  # ambient items (audio-enrich); returns tr untouched unless audio_enrich_enabled
            tr = _audio_hook.merge(tr, self.cfg_path, self.cfg["triage_top_n"])
        return tr

    # ------------------------------------------------------------- contemplation through the beat loop
    def _hb(self):
        """Seconds per full beat: contemplation_beats_per_minute while a contemplation walk is active."""
        if self.walker.active:
            return self.cfg["contemplation_heartbeat_seconds"]
        return self.cfg["heartbeat_seconds"]

    def write_capabilities(self):
        try:
            atomic_write_json(Path(self.cfg["paths"]["run_dir"]) / "capabilities.json",
                              {"pid": os.getpid(), "features": [cwalk.CAPABILITY, "awareness_loop", "solo_window"], "started": _fmt(time.time()),
                               "note": "written at box start; the close-out driver hands the post-call contemplation to the "
                                       "beat loop only when this pid matches run/thinking_box.pid"})
        except Exception as e:
            self.log.error("capabilities write failed: %r", e)

    def contemplation_beat(self):
        """Full beats only. Picks up a close-out request when the toggle is on, then walks one unit per beat."""
        w = self.walker
        if not w.active:
            if not self.cfg["contemplation_via_beat_loop"] or not w.poll():
                return False
            self._walk_tr_t = None
        now = time.monotonic()
        if self._walk_tr_t is None or now - self._walk_tr_t >= 1.0:  # perception refreshed about once a second
            self._walk_tr, self._walk_tr_t = self._perception_tr(), now
        brief = cwalk.perception_brief(self._walk_tr, self.pre.mode, self.cfg["contemplation_beats_per_minute"],
                                       self.state.get("beats_committed"), now - self._walk_tr_t)
        return w.step(brief, self.cfg["contemplation_beats_per_unit"])

    # ------------------------------------------------------------- THOUGHT calls
    def _think_now_sig(self):
        try:
            return os.stat(Path(self.cfg["paths"]["run_dir"]) / "THINK_NOW").st_mtime_ns
        except OSError:
            return None

    def maybe_think(self, force=False):
        """Start one THOUGHT call in a background thread when triage marked NEW items (or when forced by
        run/THINK_NOW on the current marked items). Never blocks the heartbeat; one call in flight."""
        if self.solo.active:  # solo window: zero model calls while a session is open
            if self.cfg["model_enabled"]:
                solo.GUARD.model_denied += 1
            return False
        if not self.cfg["model_enabled"] or (self._model_thread and self._model_thread.is_alive()):
            return False
        if self.focus and self.focus.get("status") == "active":
            return False  # the contemplation window owns the model budget
        r = self.triage.result
        if not r or not r.get("relevant"):
            return False
        seen = set(self.state.get("thought_refs", []))
        marked = r["relevant"] if force else [x for x in r["relevant"] if x["ref"] not in seen]
        if not marked:
            return False
        items = [dict(x, text=self.triage.texts.get(x["ref"], "")) for x in marked[: self.cfg["model_items_max"]]]
        refs = self.state.setdefault("thought_refs", [])
        refs.extend(x["ref"] for x in marked if x["ref"] not in seen)  # in memory; saved with the next commit
        del refs[:-500]
        cfg, terms = dict(self.cfg), list(r["thread_terms"])
        sp = Path(self.cfg["paths"]["state_dir"]) / "model_client.json"

        def work():
            try:
                out = model_client.think(items, terms, cfg, self.budget, state_path=sp)
            except Exception as e:  # belt and braces: the heartbeat must never die
                try:
                    self.budget.trip(f"model error: {type(e).__name__}")
                except Exception:
                    pass
                out = {"ok": False, "error": f"{type(e).__name__}", "stage": "wrapper"}
            out["forced"] = force
            self._model_q.put(out)
        self._model_thread = threading.Thread(target=work, name="thought-call", daemon=True)
        self._model_thread.start()
        self.log.info("THOUGHT call started (%s): %d item(s) %s", "forced" if force else "new marked items",
                      len(items), ",".join(x["ref"] for x in items)[:300])
        return True

    def drain_thoughts(self):
        while True:
            try:
                out = self._model_q.get_nowait()
            except queue.Empty:
                return
            if out.get("ok"):
                now = time.time()
                th = {"role": "thought", "source": "model", "model": out.get("model"), "t": now, "time": _fmt(now),
                      "text": out["text"], "tokens_in": out["tokens_in"], "tokens_out": out["tokens_out"],
                      "cost_usd": out["cost_usd"], "latency_s": out["latency_s"], "http_status": out["status"],
                      "items": out.get("items"), "forced": out.get("forced"),
                      "note": "internal thought: never a reply, never spoken, not wired into the voice loop"}
                if out.get("contemplation"):
                    th.update({"kind": "contemplation", "focus": out.get("question"), "items": ["focus:pinned"]})
                    self._focus_record(th)
                new = dict(self.state)
                new["window"] = dict(self.state["window"])
                new["window"]["thoughts"] = ([th] + list(self.state["window"].get("thoughts", [])))[:50]
                self.commit(new)
                self.log.info("THOUGHT ok: HTTP %s, %.2fs, in=%s out=%s, $%.6f, %s | %s", out["status"], out["latency_s"],
                              out["tokens_in"], out["tokens_out"], out["cost_usd"], out.get("reasoning"), out["text"][:160])
            else:
                self.log.warning("THOUGHT not made (%s): %s", out.get("stage"), out.get("error"))
                if out.get("contemplation") and self.focus:
                    self.focus.setdefault("misses", []).append({"time": _fmt(time.time()), "stage": out.get("stage"),
                                                                "error": str(out.get("error"))[:200]})
                    self._focus_save()

    # ------------------------------------------------------------- contemplation focus
    def _focus_save(self):
        p = focus_path(self.cfg)
        atomic_write_json(p, self.focus)
        try:
            self._focus_sig = os.stat(p).st_mtime_ns
        except OSError:
            pass

    def _focus_record(self, th):
        if not self.focus:
            return
        self.focus.setdefault("thoughts", []).append({k: th[k] for k in ("time", "text", "tokens_in", "tokens_out",
                                                                          "cost_usd", "latency_s")})
        if len(self.focus["thoughts"]) >= int(self.focus.get("max_thoughts", 6)):
            self._focus_end("max thoughts reached")
        else:
            self._focus_save()

    def _focus_end(self, why):
        self.focus.update(status="done", ended=_fmt(time.time()), end_reason=why)
        self._focus_save()
        self.log.info("contemplation focus cleared (%s): %d thought(s)", why, len(self.focus.get("thoughts", [])))
        self.write_snapshot()

    def maybe_contemplate(self):
        """Idle full beats only: reload run/FOCUS.json when it changes, then make one contemplation THOUGHT
        call per interval through the same budget and breaker. Clears itself at the end time or max thoughts."""
        if self.solo.active:
            return False  # solo window: no contemplation THOUGHT calls while a session is open
        now = time.monotonic()
        if now >= self._focus_check:
            self._focus_check = now + 0.5
            p = focus_path(self.cfg)
            try:
                sig = os.stat(p).st_mtime_ns
            except OSError:
                sig = None
            if sig != self._focus_sig:
                self._focus_sig = sig
                try:
                    self.focus = json.loads(p.read_text(encoding="utf-8")) if sig else None
                except Exception as e:
                    self.log.warning("FOCUS.json unreadable: %r", e)
                    self.focus = None
                self._focus_next = 0.0
                self.log.info("contemplation focus %s", (self.focus or {}).get("status", "none"))
                self.write_snapshot()
        f = self.focus
        if not f or f.get("status") != "active":
            return False
        if time.time() >= float(f.get("until", 0)):
            if not (self._model_thread and self._model_thread.is_alive()):
                self._focus_end("window ended")
            return False
        if now < self._focus_next or not self.cfg["model_enabled"] or (self._model_thread and self._model_thread.is_alive()):
            return False
        self._focus_next = now + float(f.get("every_seconds", 60))
        question, prev = f["question"], list(f.get("thoughts", []))
        ctx = (f"right now the box beats at {self.cfg['beats_per_minute']} BPM; Drayden is sitting silently "
               f"for a few minutes and asked this; thought {len(prev) + 1} of at most {f.get('max_thoughts', 6)}")
        msgs = model_client.build_contemplation_messages(question, prev, ctx)
        cfg = dict(self.cfg)
        sp = Path(self.cfg["paths"]["state_dir"]) / "model_client.json"
        mt = int(f.get("max_tokens", 220))

        def work():
            try:
                out = model_client.think([{"ref": "focus:pinned"}], [], cfg, self.budget, state_path=sp,
                                         messages=msgs, max_tokens=mt)
            except Exception as e:
                try:
                    self.budget.trip(f"model error: {type(e).__name__}")
                except Exception:
                    pass
                out = {"ok": False, "error": f"{type(e).__name__}", "stage": "wrapper"}
            out.update(contemplation=True, question=question)
            self._model_q.put(out)
        self._model_thread = threading.Thread(target=work, name="contemplation-call", daemon=True)
        self._model_thread.start()
        self.log.info("contemplation call started (thought %d)", len(prev) + 1)
        return True

    def maybe_triage(self):
        """Full state only, and only when the window or summaries changed (dirty flag). Each try has
        triage_budget_ms and aborts on a Drayden trigger; a try that runs out of budget keeps its token
        cache and backs off 1 s, and after 3 such tries the budget doubles for the next try (max 8x)."""
        if not (self.cfg["triage_enabled"] and self.triage_dirty) or time.monotonic() < self._triage_next:
            return
        if not self.triage.dirty(self.state):
            self.triage_dirty = False
            return
        cfg = dict(self.cfg, triage_budget_ms=self.cfg["triage_budget_ms"] * min(8, 2 ** max(0, self._triage_overruns - 2)))
        try:
            r = self.triage.run(self.state, cfg, self.pre)
        except triage_mod.Aborted as e:
            self.triage.aborts += 1
            if "budget" in str(e):
                self._triage_overruns += 1
                self._triage_next = time.monotonic() + 1.0
            self.log.debug("triage aborted (%s)", e)
            return
        self._triage_overruns = 0
        self.triage_dirty = False
        self.write_snapshot()
        self.maybe_think()
        top = r["relevant"][0] if r["relevant"] else None
        self.log.info("triage %s: %.2f ms, %s items, %s matched, top=%s (%s), terms=%s", self.triage.runs, r["ms"],
                      r["items_scored"], r["items_matched"], top["ref"] if top else None,
                      top["score"] if top else None, ",".join(r["thread_terms"][:6]))

    # ------------------------------------------------------------- solo contemplation window (model-free)
    def _solo_perceive(self):
        """Mode + audio presence numbers (no samples, no words) + guest_here. Cached about once a second."""
        now = time.monotonic()
        if self._solo_p is not None and now - self._solo_p_t < 1.0:
            return dict(self._solo_p, mode=self.pre.mode)
        out = {"mode": self.pre.mode, "guest_here": False, "audio": {"state": "no hook"}}
        if _audio_hook is not None:
            try:
                blk = _audio_hook._cfg(self.cfg_path) or {}
                out["guest_here"] = blk.get("guest_here") is True
                aud = _audio_hook.audio_section(blk, time.time()) if blk.get("audio_enrich_enabled") is True else None
                out["audio"] = solo.audio_presence(aud)
            except Exception as e:
                out["audio"] = {"state": f"error {type(e).__name__}"}
        self._solo_p, self._solo_p_t = out, now
        return out

    def _solo_idle_seconds(self):
        """Seconds since the last call/turn activity: Drayden triggers and any live-capture write (both sides)."""
        idle = []
        if self.pre.last_activity is not None:
            idle.append(time.monotonic() - self.pre.last_activity)
        try:
            files = _live_files(self.cfg["paths"]["live_capture_dir"])
            if files:
                idle.append(time.time() - os.stat(files[-1]).st_mtime)
        except Exception:
            pass
        return min(idle) if idle else 10 ** 9

    def solo_beat(self):
        """Full beats only. Opens a scheduled or requested session, or advances the open one."""
        c = self.cfg
        self.solo.arm(c)
        if not c["solo_window_enabled"]:
            if self.solo.active:
                self.solo.end("solo_window_enabled false")
            return
        if self.solo.active:
            self.solo.tick(self._solo_perceive)
            return
        now = time.monotonic()
        if now < self._solo_next_check:
            return
        self._solo_next_check = now + 1.0
        aw_p = {k: c[k] for k in aw.DEFAULTS}
        secs = solo.SoloWindow.take_now_request(c["paths"]["run_dir"], c)
        if secs is not None:
            self.solo.start(c, aw_p, self.state["window"]["turns"], self.aware.threads, "now (tbox.py solo now)", secs,
                            self._solo_perceive)
            return
        slot, why = self.solo.due(c, time.time(), self._solo_idle_seconds())
        if slot is not None:
            self.solo.start(c, aw_p, self.state["window"]["turns"], self.aware.threads, "schedule",
                            c["solo_duration_minutes"] * 60, self._solo_perceive, slot=slot)
        elif why and why != getattr(self, "_solo_wait_logged", None):
            self._solo_wait_logged = why
            self.log.info("SOLO slot waiting: %s", why)

    def run(self):
        self.pre.poll()  # baseline signatures: starting up is not a turn
        t = threading.Thread(target=self._watch, name="freeze-watcher", daemon=True)
        t.start()
        c = self.cfg
        self.log.info("START pid=%s bpm=%s heartbeat=%.3fs turn_mode=%s quiet_bpm=%s quiet_after=%ss poll=%ss nice=%s",
                      os.getpid(), c["beats_per_minute"], c["heartbeat_seconds"], c["turn_mode"],
                      c["quiet_beats_per_minute"], c["quiet_seconds_after_turn"], c["freeze_poll_seconds"], c["nice"])
        self.write_capabilities()
        last_full = time.monotonic() - c["heartbeat_seconds"]  # first beat right away
        last_light = 0.0
        dirty = False  # light-beat progress held in memory, persisted by the next full beat
        deferred = False
        while not self.stop.is_set():
            _box_keepalive_tick()
            self.reload()
            if not self.cfg["enabled"]:
                self.log.info("toggle is OFF: exiting")
                break
            mode = self.pre.mode
            now = time.monotonic()
            if mode != FULL and self.solo.active:  # a Drayden turn or run/FREEZE ends a solo session at once
                try:
                    self.solo.end("hard stop (run/FREEZE)" if self.pre.sentinel.exists() else "turn activity (Drayden)")
                except Exception as e:
                    self.log.exception("solo end error: %r", e)
            if mode == FROZEN:
                if not deferred and now >= last_full + self.cfg["heartbeat_seconds"]:
                    self.log.debug("beat deferred: hard stop" if self.pre.sentinel.exists() else "beat deferred: frozen")
                    deferred = True
                due = now + self.cfg["freeze_poll_seconds"]
            elif mode == QUIET:
                deferred = False
                due = last_light + self.cfg["quiet_heartbeat_seconds"]
                if now >= due:
                    try:
                        new, stats = light_beat(self.state, self.cfg, self.pre.hard)
                        if new is not None:
                            self.state, dirty = new, True
                            self.log.debug("light beat: %s", json.dumps(stats))
                    except Preempted as e:
                        self.log.info("PREEMPTED light beat aborted, nothing kept (%s)", e)
                    except Exception as e:
                        self.log.exception("light beat error: %r", e)
                    last_light = time.monotonic()
                    due = last_light + self.cfg["quiet_heartbeat_seconds"]
            else:
                deferred = False
                due = last_full + self._hb()
                if now >= due and self._hb() < self.cfg["freeze_poll_seconds"]:
                    # at fast rates a beat could read a Drayden turn before the 0.25 s watcher sees it:
                    # check the triggers first (stats; the index is only queried when it changed)
                    if self.pre.poll() != FULL:
                        continue
                if now >= due:
                    try:
                        new, stats = beat(self.state, self.cfg, self.pre)
                        self._rate_n = getattr(self, "_rate_n", 0) + 1
                        _t = time.monotonic()
                        if _t - getattr(self, "_rate_t0", 0) >= 5.0:
                            if getattr(self, "_rate_t0", 0):
                                self.log.info("RATE full beats/s %.1f over %.1fs", self._rate_n / (_t - self._rate_t0), _t - self._rate_t0)
                            self._rate_t0, self._rate_n = _t, 0
                        if new is not None:
                            self.commit(new)
                            dirty = False
                            self.log.info("beat %s: %s", new["beats_committed"], json.dumps(stats))
                        elif dirty:
                            self.commit(self.state)
                            dirty = False
                            self.log.info("beat: persisted quiet-state progress")
                        elif self.cfg["debug_log_idle_beats"]:
                            self.log.debug("idle beat")
                        last_full = time.monotonic()
                    except Preempted as e:
                        self.log.info("PREEMPTED full beat aborted, nothing committed (%s)", e)
                    except Exception as e:
                        self.log.exception("beat error: %r", e)
                        last_full = time.monotonic()
                    if self.pre.mode == FULL:  # contemplation walk: one unit on this beat (paused while quiet)
                        try:
                            self.contemplation_beat()
                        except Exception as e:
                            self.log.exception("contemplation walk error: %r", e)
                        if self.cfg["awareness_loop_enabled"]:  # live awareness loop: cheap unless a step is due
                            try:
                                self.aware.tick(self.state["window"]["turns"], {k: self.cfg[k] for k in aw.DEFAULTS})
                            except Exception as e:
                                self.log.exception("awareness loop error: %r", e)
                                self.cfg["awareness_loop_enabled"] = False  # off until the next config reload
                        if self.cfg["solo_window_enabled"] or self.solo.active:  # solo window: cheap unless due
                            try:
                                self.solo_beat()
                            except Exception as e:
                                self.log.exception("solo window error: %r", e)
                                try:
                                    if self.solo.active:
                                        self.solo.end(f"error {type(e).__name__}")
                                except Exception:
                                    pass
                                self._solo_next_check = time.monotonic() + 60.0
                    due = last_full + self._hb()
                # triage: full state only, after the file check, only when dirty (none while quiet)
                if self.pre.mode == FULL:
                    try:
                        self.drain_thoughts()
                        tn = self._think_now_sig()
                        if tn != self._think_now_mtime:
                            self._think_now_mtime = tn
                            if tn is not None and not self.maybe_think(force=True):
                                self.log.info("THINK_NOW ignored (model off, a call in flight, or nothing marked)")
                        self.maybe_contemplate()
                        self.maybe_triage()
                    except Exception as e:
                        self.log.exception("triage error: %r", e)
                        self._triage_next = time.monotonic() + 5.0
            # floor 5 ms (was 50 ms, which silently capped the loop at 20 beats/s; 1800 BPM needs 33 ms)
            self.stop.wait(max(0.0005, min(1.0, due - time.monotonic(), self.cfg["freeze_poll_seconds"] * 2)))  # floor 5 ms -> 0.5 ms, 600 Hz test 2026-11-25 1:12 AM MST
        self.stop.set()
        t.join(timeout=5)
        try:
            if self.solo.active:
                self.solo.end("box stopping")
        except Exception as e:
            self.log.error("solo end at stop failed: %r", e)
        if dirty:
            try:
                self.commit(self.state)
                self.log.info("quiet-state progress persisted at stop")
            except Exception as e:
                self.log.error("persist at stop failed: %r", e)
        try:
            if self.cfg.get("awareness_loop_enabled"):
                self.aware.write(force=True)
        except Exception as e:
            self.log.error("awareness write at stop failed: %r", e)
        self.log.info("STOP pid=%s", os.getpid())


def _pidfile(cfg):
    return Path(cfg["paths"]["run_dir"]) / "thinking_box.pid"


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def _read_pid(cfg):
    try:
        return int(_pidfile(cfg).read_text().strip())
    except (OSError, ValueError):
        return None


def cmd_run():
    import fcntl
    cfg = load_config()
    if not cfg["enabled"]:
        print("thinking box is OFF (config/thinking_box.json enabled=false); not running", file=sys.stderr)
        return 3
    rd = Path(cfg["paths"]["run_dir"])
    rd.mkdir(parents=True, exist_ok=True)
    lockf = open(rd / "thinking_box.lock", "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another thinking box is already running", file=sys.stderr)
        return 4
    try:
        os.nice(cfg["nice"])  # low CPU priority: the turn always gets the processor first
    except OSError:
        pass
    box = Box()
    atomic_write_bytes(_pidfile(cfg), f"{os.getpid()}\n".encode())
    signal.signal(signal.SIGTERM, lambda *a: box.stop.set())
    signal.signal(signal.SIGINT, lambda *a: box.stop.set())
    try:
        box.run()
    finally:
        if _read_pid(cfg) == os.getpid():
            _pidfile(cfg).unlink(missing_ok=True)
    return 0


def cmd_start():
    cfg = load_config()
    if not cfg["enabled"]:
        print("thinking box is OFF (config/thinking_box.json enabled=false). Not started.")
        return 3
    pid = _read_pid(cfg)
    if pid and _alive(pid):
        print(f"already running, pid {pid}")
        return 0
    ld = Path(cfg["paths"]["log_dir"])
    ld.mkdir(parents=True, exist_ok=True)
    err = open(ld / "daemon.err", "ab")
    p = subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "run"], stdin=subprocess.DEVNULL,
                         stdout=err, stderr=err, start_new_session=True, env=os.environ.copy())
    for _ in range(50):
        time.sleep(0.1)
        if _read_pid(cfg) == p.pid:
            print(f"started, pid {p.pid}")
            return 0
        if p.poll() is not None:
            print(f"failed to start (exit {p.returncode}); see {ld / 'daemon.err'}")
            return 1
    print(f"started, pid {p.pid} (pid file not yet written)")
    return 0


def cmd_stop():
    cfg = load_config()
    pid = _read_pid(cfg)
    if not pid or not _alive(pid):
        _pidfile(cfg).unlink(missing_ok=True)
        print("not running")
        return 0
    os.kill(pid, signal.SIGTERM)
    for _ in range(100):
        if not _alive(pid):
            print(f"stopped pid {pid}")
            return 0
        time.sleep(0.1)
    print(f"pid {pid} did not stop within 10 s")
    return 1


def cmd_status():
    cfg = load_config()
    pid = _read_pid(cfg)
    st, src = load_state(cfg["paths"]["state_dir"])
    print(json.dumps({"enabled": cfg["enabled"], "config": cfg["_config_file"], "running": bool(pid and _alive(pid)),
                      "pid": pid if pid and _alive(pid) else None, "beats_per_minute": cfg["beats_per_minute"],
                      "heartbeat_seconds": round(cfg["heartbeat_seconds"], 3), "quiet_seconds_after_turn": cfg["quiet_seconds_after_turn"],
                      "turn_mode": cfg["turn_mode"], "quiet_beats_per_minute": cfg["quiet_beats_per_minute"],
                      "freeze_sentinel": (Path(cfg["paths"]["run_dir"]) / "FREEZE").exists(),
                      "state_file": src, "beats_committed": st.get("beats_committed"), "committed_at": st.get("committed_at"),
                      "window_turns": len(st["window"]["turns"]), "snapshot": str(snapshot_path(cfg)),
                      "triage": _triage_summary(cfg), "budget": _budget(cfg).status(),
                      "model": {"enabled": cfg["model_enabled"], "name": cfg["model_name"], "max_tokens": cfg["model_max_tokens"],
                                "key_in_this_shell": bool(os.environ.get("XAI_API_KEY")),
                                "last_thought": _last_thought(cfg)}}, indent=1))
    return 0


def _last_thought(cfg):
    snap = read_snapshot(snapshot_path(cfg)) or {}
    th = (snap.get("thoughts") or [None])[0]
    return {k: th.get(k) for k in ("time", "model", "tokens_in", "tokens_out", "cost_usd", "text")} if th else None


def _budget(cfg):
    return budget_mod.Budget(Path(cfg["paths"]["state_dir"]) / "budget.json", lambda: budget_mod.limits_from(load_config()))


def _triage_summary(cfg):
    snap = read_snapshot(snapshot_path(cfg))
    tr = (snap or {}).get("triage")
    if not cfg["triage_enabled"]:
        return {"enabled": False}
    if not tr:
        return {"enabled": True, "last": None}
    return {"enabled": True, "scored_at": tr.get("scored_at"), "ms": tr.get("ms"), "thread_terms": tr.get("thread_terms"),
            "top": [(r["ref"], r["score"]) for r in tr.get("relevant", [])[:5]]}


def cmd_budget(args, path=None):
    """tbox.py budget | budget calls N | budget tokens N | budget breaker N | budget breaker reset.
    Writes only the named key in the config, atomically; a running box applies it at once (hot reload)."""
    path = Path(path) if path else config_path()
    cfg = load_config(path)
    b = budget_mod.Budget(Path(cfg["paths"]["state_dir"]) / "budget.json", lambda: budget_mod.limits_from(load_config(path)))
    if not args:
        print(json.dumps(b.status(), indent=1))
        return 0
    keys = {"calls": "model_calls_per_minute", "tokens": "tokens_per_hour", "breaker": "breaker_reset_minutes",
            "dollars": "dollars_per_day"}
    if args[0] == "breaker" and len(args) > 1 and args[1] == "reset":
        b.reset_breaker()
        print("breaker reset: CLOSED")
        return 0
    if args[0] not in keys or len(args) < 2 or _num(args[1]) is None:
        print("usage: budget [calls N | tokens N | dollars N | breaker MINUTES | breaker reset]", file=sys.stderr)
        return 2
    key = keys[args[0]]
    cur = cfg[key]
    new = budget_mod.clamp(key, _num(args[1]))
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"cannot read {path}; not changed", file=sys.stderr)
        return 1
    raw.setdefault("thinking_box", {})[key] = new
    atomic_write_json(path, raw)
    log = _logger(load_config(path))
    log.info("budget set by knob: %s %s -> %s", key, cur, new)
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()
    lo, hi = budget_mod.LIMITS[key]
    print(f"{key}: {cur:g} -> {new:g}" + (f" (clamped to {lo:g}..{hi:g})" if float(new) != float(_num(args[1])) else ""))
    return 0


def cmd_bpm(arg=None, path=None):
    """Show or set the heartbeat in beats per minute: bpm | bpm 66 | bpm +10 | bpm -10.
    Writes only thinking_box.beats_per_minute in the config, atomically; a running box applies it
    on its next beat without a restart. Clamped to 1..3600."""
    path = Path(path) if path else config_path()
    cur = load_config(path)["beats_per_minute"]
    if arg is None:
        print(f"{cur:g} BPM ({60.0 / cur:.3f} s per beat)")
        return 0
    a = str(arg).strip()
    try:
        val = cur + float(a) if a[:1] in "+-" else float(a)
    except ValueError:
        print("usage: bpm [N | +N | -N]", file=sys.stderr)
        return 2
    if _num(val) is None:
        print("usage: bpm [N | +N | -N]", file=sys.stderr)
        return 2
    new = clamp_bpm(val)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"cannot read {path}; not changed", file=sys.stderr)
        return 1
    blk = raw.setdefault("thinking_box", {})
    blk["beats_per_minute"] = new
    blk.pop("heartbeat_seconds", None)
    atomic_write_json(path, raw)
    cfg = load_config(path)
    log = _logger(cfg)
    log.info("BPM set by knob: %s -> %s%s", cur, new, " (clamped)" if new != round(val, 3) else "")
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()
    print(f"{cur:g} -> {new:g} BPM ({60.0 / new:.3f} s per beat)" + (" (clamped to 1..3600)" if new != round(val, 3) else ""))
    return 0


def cmd_halflife(args, path=None):
    """halflife | halflife summary H | halflife turn H : triage age half-lives in hours (hot-applied)."""
    path = Path(path) if path else config_path()
    cfg = load_config(path)
    keys = {"summary": "triage_summary_half_life_hours", "turn": "triage_turn_half_life_hours"}
    if not args:
        print(json.dumps({k: cfg[k] for k in ("triage_summary_half_life_hours", "triage_summary_age_floor",
                                               "triage_turn_half_life_hours", "triage_turn_age_floor",
                                               "triage_supersede_min_terms", "triage_supersede_factor")}, indent=1))
        return 0
    v = _num(args[1]) if len(args) == 2 else None
    if args[0] not in keys or v is None:
        print("usage: halflife [summary H | turn H]", file=sys.stderr)
        return 2
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.setdefault("thinking_box", {})[keys[args[0]]] = v
    atomic_write_json(path, raw)
    new = load_config(path)[keys[args[0]]]
    print(f"{keys[args[0]]}: {cfg[keys[args[0]]]} -> {new}")
    return 0


def cmd_model(arg=None, path=None):
    """tbox.py model | model on | model off: shows or sets model_enabled (atomic config write)."""
    path = Path(path) if path else config_path()
    cfg = load_config(path)
    if arg is None:
        print(json.dumps({"model_enabled": cfg["model_enabled"], "model_name": cfg["model_name"],
                          "max_tokens": cfg["model_max_tokens"]}, indent=1))
        return 0
    if arg not in ("on", "off"):
        print("usage: model [on | off]", file=sys.stderr)
        return 2
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.setdefault("thinking_box", {})["model_enabled"] = arg == "on"
    atomic_write_json(path, raw)
    log = _logger(load_config(path))
    log.info("model_enabled set by knob: %s -> %s", cfg["model_enabled"], arg == "on")
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()
    print(f"model_enabled: {cfg['model_enabled']} -> {arg == 'on'}")
    return 0


def cmd_solo(args, path=None):
    """tbox.py solo | solo status | solo on | solo off | solo now [SECONDS]."""
    path = Path(path) if path else config_path()
    cfg = load_config(path)
    sub = args[0] if args else "status"
    if sub in ("on", "off"):
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw.setdefault("thinking_box", {})["solo_window_enabled"] = sub == "on"
        atomic_write_json(path, raw)
        print(f"solo_window_enabled: {cfg['solo_window_enabled']} -> {sub == 'on'} (hot-reloaded by the running box)")
        return 0
    if sub == "now":
        if not cfg["solo_window_enabled"]:
            print("solo window is OFF (solo_window_enabled false); run 'tbox.py solo on' first", file=sys.stderr)
            return 3
        secs = _num(args[1]) if len(args) > 1 else None
        secs = secs if secs is not None else cfg["solo_duration_minutes"] * 60
        p = Path(cfg["paths"]["run_dir"]) / "SOLO_NOW"
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(p, {"seconds": secs, "requested": _fmt(time.time())})
        pid = _read_pid(cfg)
        print(f"solo session requested for {min(cfg['solo_now_max_seconds'], max(10, secs)):.0f} s; the running box opens it on "
              f"its next full beat (box running: {bool(pid and _alive(pid))}; ignores the schedule and quiet hours, still ends on a turn)")
        return 0
    if sub != "status":
        print("usage: solo [status | on | off | now [SECONDS]]", file=sys.stderr)
        return 2
    try:
        st = json.loads((Path(cfg["paths"]["state_dir"]) / "solo.json").read_text())
    except (OSError, ValueError):
        st = {}
    now = time.time()
    ns = solo.next_slot(cfg, now)
    last = (solo.latest_summaries(cfg["solo_dir"], 1) or [None])[0]
    print(json.dumps({"solo_window_enabled": cfg["solo_window_enabled"],
                      "schedule": {"interval_minutes": cfg["solo_interval_minutes"], "duration_minutes": cfg["solo_duration_minutes"],
                                   "quiet_hours": f"{cfg['solo_quiet_start']}-{cfg['solo_quiet_end']} MST",
                                   "idle_minutes_required": cfg["solo_idle_minutes"],
                                   "next_slot": _fmt(ns) if ns and cfg["solo_window_enabled"] else None},
                      "active": st.get("active"), "armed": st.get("armed"), "output_dir": cfg["solo_dir"],
                      "last_session": {k: last.get(k) for k in ("session", "start", "end", "ended_reason", "hops", "dives",
                                                                "returns_to_anchor", "quiet_stretches", "model_calls",
                                                                "network_attempts_blocked")} if last else None,
                      "model_enabled": cfg["model_enabled"]}, indent=1))
    return 0


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "status"
    cfg = None
    if cmd == "run":
        return cmd_run()
    if cmd == "start":
        return cmd_start()
    if cmd == "stop":
        return cmd_stop()
    if cmd == "status":
        return cmd_status()
    if cmd == "bpm":
        return cmd_bpm(argv[2] if len(argv) > 2 else None)
    if cmd == "budget":
        return cmd_budget(argv[2:])
    if cmd == "model":
        return cmd_model(argv[2] if len(argv) > 2 else None)
    if cmd == "halflife":
        return cmd_halflife(argv[2:])
    if cmd == "focus":
        return cmd_focus(argv[2:])
    if cmd == "solo":
        return cmd_solo(argv[2:])
    if cmd == "think-now":
        cfg = load_config()
        p = Path(cfg["paths"]["run_dir"]) / "THINK_NOW"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"requested {_fmt(time.time())}\n")
        print("think-now requested: the running box makes one THOUGHT call on the current marked items (through the budget)")
        return 0
    if cmd in ("freeze", "thaw", "ping"):
        cfg = load_config()
        s = Path(cfg["paths"]["run_dir"]) / "FREEZE"
        s.parent.mkdir(parents=True, exist_ok=True)
        if cmd == "freeze":
            s.write_text(f"held {_fmt(time.time())}\n")
        elif cmd == "thaw":
            s.unlink(missing_ok=True)
        else:
            ping_turn(cfg)
        print(cmd, "ok")
        return 0
    print("usage: thinking_box.py start|stop|status|run|bpm [N|+N|-N]|budget [calls N|tokens N|dollars N|breaker MIN|breaker reset]|model [on|off]|halflife [summary H|turn H]|focus "<q>" [--minutes M]|focus clear|solo [status|on|off|now [S]]|think-now|freeze|thaw|ping", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
