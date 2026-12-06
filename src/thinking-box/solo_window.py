#!/usr/bin/env python3
"""Solo contemplation window for the thinking box: a background, model-free place to notice.

Authorized by Drayden at the end of voice call f73d47a4, 2026-11-25 about 11:07 PM MST ("Feel free to build it and
run it."). His framing: the window is a place for Iris to exist and notice WITHOUT language-thinking; it must not
need his presence, and it must not cost API calls.

What it does
  * When no call is active (no Drayden turn and no live-capture write for solo_idle_minutes) and a clock slot is due
    (every solo_interval_minutes, counted from the end of quiet hours; never inside solo_quiet_start..solo_quiet_end),
    or when `tbox.py solo now [SECONDS]` asks, the box opens one session of solo_duration_minutes.
  * The session is anchored on a SEED read verbatim from contemplation/journal.md: the latest "Open question" line
    (fallback: the latest "## " heading). If that same seed was used in the last 3 consecutive runs, it is skipped
    and the next-newest different open question is used (then the heading fallback); the skip is logged. The seed
    is input text that already exists; nothing is written about it. Recent seeds are stored in state/solo.json.
  * It runs a private copy of the awareness loop (awareness_loop.Awareness: anchor, one-hop drift, depth dives,
    decaying threads, rhyme spikes) around that anchor. The live awareness loop's own state is never touched.
  * It records NON-LANGUAGE notice records only, to ai-memory/contemplation/solo/YYYY-MM-DD.jsonl: timestamps, the
    anchor, drift hops (term -> term), dives, returns to the anchor, rhyme spikes and salience (thread weight) shifts,
    quiet stretches, and perception snapshots (mode, audio presence numbers). Any label is a fixed template and is
    marked "label_kind": "mechanical-template". A short summary record closes every session (also solo/latest.json).

Hard guarantees
  * No model calls and no network: this module imports nothing that can reach the network, the box skips THOUGHT and
    focus calls while a session is open, and an audit hook (install_guard) raises on any socket/HTTP/urllib event in
    the whole process while a session is open. Blocked attempts are counted in the summary.
  * The box opens a session only on full beats: run/FREEZE, enabled false, or a Drayden turn (quiet mode) end it at
    once. guest_here (config audio_enrich.guest_here) suppresses audio numbers and live-word rhymes.
  * Bounded: solo_max_records_per_session records per session, solo_max_file_bytes per day file; the summary is
    always written (a few KB). One step every solo_step_seconds (default 2 s) inside the box's nice-10 process.
Rollback: config thinking_box.solo_window_enabled false (hot-reloaded; an open session ends within a beat).
Standard library only.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import awareness_loop as aw

MST = timezone(timedelta(hours=-7), "MST")
JOB = Path(__file__).resolve().parent
ROOT = JOB.parents[1]
AIM = ROOT / "ai-memory"
SCHEMA = "thinking-box/solo-window/v1"
MECH = "mechanical-template"
NOTE = ("Mechanical record of the solo contemplation window: no language was generated; the seed is verbatim journal "
        "input and every label is a fixed template. No model calls, no network.")

DEFAULTS = {
    "solo_window_enabled": False,
    "solo_interval_minutes": 180.0,
    "solo_duration_minutes": 10.0,
    "solo_quiet_start": "23:00",
    "solo_quiet_end": "06:00",
    "solo_idle_minutes": 10.0,
    "solo_slot_grace_minutes": 60.0,
    "solo_step_seconds": 2.0,
    "solo_snapshot_seconds": 30.0,
    "solo_quiet_min_steps": 8,
    "solo_max_records_per_session": 1500,
    "solo_max_file_bytes": 2000000,
    "solo_journal_entries": 12,
    "solo_now_max_seconds": 1800,
    "solo_dir": str(AIM / "contemplation" / "solo"),
    "solo_journal_path": str(AIM / "contemplation" / "journal.md"),
}


def _hm(s, d):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(s or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        m = re.match(r"^(\d{1,2}):(\d{2})$", d)
    return int(m.group(1)) * 60 + int(m.group(2))


def normalize(cfg: dict) -> dict:
    out = {}
    for k, d in DEFAULTS.items():
        v = cfg.get(k, d)
        if isinstance(d, bool):
            out[k] = v is True
        elif isinstance(d, int):
            try:
                out[k] = int(v)
            except (TypeError, ValueError):
                out[k] = d
        elif isinstance(d, float):
            try:
                f = float(v)
                out[k] = f if f == f and f > 0 else d
            except (TypeError, ValueError):
                out[k] = d
        else:
            out[k] = str(v or d)
    clamp = {"solo_interval_minutes": (15.0, 1440.0), "solo_duration_minutes": (0.5, 60.0), "solo_idle_minutes": (0.0, 240.0),
             "solo_slot_grace_minutes": (1.0, 720.0), "solo_step_seconds": (0.5, 60.0), "solo_snapshot_seconds": (5.0, 600.0),
             "solo_quiet_min_steps": (2, 1000), "solo_max_records_per_session": (50, 20000),
             "solo_max_file_bytes": (100000, 50000000), "solo_journal_entries": (0, 100), "solo_now_max_seconds": (10, 3600)}
    for k, (lo, hi) in clamp.items():
        out[k] = min(hi, max(lo, out[k]))
    out["solo_quiet_start_min"] = _hm(out["solo_quiet_start"], DEFAULTS["solo_quiet_start"])
    out["solo_quiet_end_min"] = _hm(out["solo_quiet_end"], DEFAULTS["solo_quiet_end"])
    for k in ("solo_dir", "solo_journal_path"):
        p = Path(os.path.expanduser(out[k]))
        out[k] = str(p if p.is_absolute() else JOB / p)
    return out


def _fmt(t):
    return datetime.fromtimestamp(t, MST).strftime("%Y-%m-%d %H:%M:%S MST")


# ----------------------------------------------------------------- zero-network guard (process-wide audit hook)
class _Guard:
    def __init__(self):
        self.active = 0
        self.blocked = 0
        self.model_denied = 0
        self.last = None
        self.lock = threading.Lock()


GUARD = _Guard()
NET_EVENTS = frozenset({"socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
                        "socket.sendto", "socket.sendmsg", "socket.bind", "http.client.connect", "http.client.send",
                        "urllib.Request", "ftplib.connect", "smtplib.connect", "webbrowser.open"})
_installed = False


def _hook(event, args):
    if not GUARD.active:  # fast path: the box opens files at 60 Hz
        return
    if event in NET_EVENTS:
        with GUARD.lock:
            GUARD.blocked += 1
            GUARD.last = event
        raise PermissionError(f"solo window: network is blocked while a solo session is open ({event})")


def install_guard():
    """Idempotent. Audit hooks cannot be removed; the hook is a no-op unless a solo session is open."""
    global _installed
    if not _installed:
        sys.addaudithook(_hook)
        _installed = True
    return True


class guarded:
    """Context manager: network blocked inside (nesting allowed)."""

    def __enter__(self):
        install_guard()
        with GUARD.lock:
            GUARD.active += 1
        return GUARD

    def __exit__(self, *exc):
        with GUARD.lock:
            GUARD.active = max(0, GUARD.active - 1)
        return False


# ----------------------------------------------------------------- seed + journal context (read only)
OPEN_RE = re.compile(r"^\s*\**\s*open questions?(?: for (?:next time|later|tomorrow))?\s*[:.]\s*\**\s*(.+)$", re.I)
SEED_REPEAT_LIMIT = 3
SEED_HISTORY_KEEP = 30


def _journal_lines(journal_path):
    try:
        return Path(journal_path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None


def _last_heading(lines):
    last_head = None
    for i, ln in enumerate(lines):
        if ln.startswith("## "):
            last_head = (i + 1, ln[3:].strip())
    return last_head


def _heading_at(lines, i):
    return next(((j + 1, lines[j][3:].strip()) for j in range(i, -1, -1) if lines[j].startswith("## ")), None)


def _heading_seed(last_head):
    if not last_head:
        return None
    return {"text": last_head[1], "source": "latest_heading", "journal_line": last_head[0], "under_heading": last_head[1],
            "under_heading_line": last_head[0], "latest_heading": last_head[1], "latest_heading_line": last_head[0],
            "latest_entry_has_open_question": False}


def _norm_seed_text(t):
    return " ".join((t or "").split())


def list_open_questions(journal_path, lines=None):
    """All 'Open question' lines, newest first. Empty list if the journal is unreadable or has none."""
    if lines is None:
        lines = _journal_lines(journal_path)
    if lines is None:
        return []
    last_head = _last_heading(lines)
    out = []
    for i in range(len(lines) - 1, -1, -1):
        m = OPEN_RE.match(lines[i])
        if m and m.group(1).strip():
            head = _heading_at(lines, i)
            out.append({"text": m.group(1).strip(), "source": "open_question", "journal_line": i + 1,
                        "under_heading": head[1] if head else None, "under_heading_line": head[0] if head else None,
                        "latest_heading": last_head[1] if last_head else None,
                        "latest_heading_line": last_head[0] if last_head else None,
                        "latest_entry_has_open_question": bool(head and last_head and head[0] == last_head[0])})
    return out


def read_seed(journal_path):
    """Latest 'Open question' line (fallback: latest '## ' heading), verbatim. None when the journal is unreadable."""
    lines = _journal_lines(journal_path)
    if lines is None:
        return None
    qs = list_open_questions(journal_path, lines=lines)
    if qs:
        return qs[0]
    return _heading_seed(_last_heading(lines))


def repeated_seed_text(recent_texts, limit=SEED_REPEAT_LIMIT):
    """The normalized text of the last `limit` seeds if they are all the same and non-empty; else None."""
    if not recent_texts or len(recent_texts) < limit or limit < 1:
        return None
    last = [_norm_seed_text(t) for t in list(recent_texts)[-limit:]]
    if last[0] and all(t == last[0] for t in last):
        return last[0]
    return None


def choose_seed(journal_path, recent_texts=None, repeat_limit=SEED_REPEAT_LIMIT):
    """Pick a seed with repeat protection.

    Same as read_seed, unless that exact text (whitespace-normalized) was used in the last
    `repeat_limit` consecutive runs: then skip it and use the next-newest different open
    question, or the latest heading if that differs. If nothing else is available, the
    repeated seed is kept and skip_failed is set. Extra keys when a skip is attempted:
    skipped_repeat, skip_reason, skip_failed.
    """
    lines = _journal_lines(journal_path)
    if lines is None:
        return None
    skipped = repeated_seed_text(recent_texts, repeat_limit)
    qs = list_open_questions(journal_path, lines=lines)
    last_head = _last_heading(lines)
    chosen = qs[0] if qs else _heading_seed(last_head)
    if chosen is None:
        return None
    if not skipped:
        return chosen

    def with_skip(seed, used_alt):
        out = dict(seed)
        out["skipped_repeat"] = skipped
        out["skip_reason"] = f"same seed used in last {repeat_limit} consecutive runs"
        out["skip_failed"] = not used_alt
        return out

    for q in qs:
        if _norm_seed_text(q["text"]) != skipped:
            return with_skip(q, True)
    heading = _heading_seed(last_head)
    if heading and _norm_seed_text(heading["text"]) != skipped:
        return with_skip(heading, True)
    return with_skip(chosen, False)


def journal_docs(journal_path, n):
    """The newest n journal entries as co-occurrence documents (read only; never written)."""
    if n <= 0:
        return []
    try:
        text = Path(journal_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    parts = re.split(r"(?m)^## ", text)[1:]
    return [{"key": f"journal-{i}", "side": "journal", "text": p} for i, p in enumerate(parts[-n:])]


def audio_presence(aud):
    """Numbers only from the audio hook's section (no samples, no words)."""
    if aud is None:
        return {"state": "off"}
    if not isinstance(aud, dict) or aud.get("state") != "live":
        return {"state": (aud or {}).get("state", "unknown") if isinstance(aud, dict) else "unknown"}
    fields = aud.get("fields") or ["t_capture", "level_dbfs", "speech", "f0_hz"]
    beats = aud.get("beats") or []
    try:
        il, isp, i0 = fields.index("level_dbfs"), fields.index("speech"), fields.index("f0_hz")
    except ValueError:
        return {"state": "live", "beats": len(beats)}
    lv = [b[il] for b in beats if isinstance(b[il], (int, float))]
    return {"state": "live", "beats": len(beats),
            "level_dbfs_mean": round(sum(lv) / len(lv), 1) if lv else None, "level_dbfs_max": round(max(lv), 1) if lv else None,
            "speech_frac": round(sum(1 for b in beats if b[isp]) / len(beats), 3) if beats else None,
            "voiced_frac": round(sum(1 for b in beats if b[i0] is not None) / len(beats), 3) if beats else None}


# ----------------------------------------------------------------- schedule
def _quiet(cfg, minute):
    qs, qe = cfg["solo_quiet_start_min"], cfg["solo_quiet_end_min"]
    if qs == qe:
        return False
    return (minute >= qs or minute < qe) if qs > qe else (qs <= minute < qe)


def in_quiet_hours(cfg, now):
    d = datetime.fromtimestamp(now, MST)
    return _quiet(cfg, d.hour * 60 + d.minute)


def slots_between(cfg, t0, t1):
    """Slot start epochs in [t0, t1]: every interval from the end of quiet hours (midnight if none), outside quiet hours."""
    iv = cfg["solo_interval_minutes"]
    base_min = cfg["solo_quiet_end_min"] if cfg["solo_quiet_start_min"] != cfg["solo_quiet_end_min"] else 0
    out = []
    d0 = datetime.fromtimestamp(t0, MST).date() - timedelta(days=1)
    d1 = datetime.fromtimestamp(t1, MST).date()
    d = d0
    while d <= d1:
        day0 = datetime(d.year, d.month, d.day, tzinfo=MST).timestamp()
        m = base_min
        while m < base_min + 1440:
            if not _quiet(cfg, int(m) % 1440):
                t = day0 + m * 60
                if t0 <= t <= t1:
                    out.append(t)
            m += iv
        d += timedelta(days=1)
    return sorted(set(out))


def next_slot(cfg, now):
    s = slots_between(cfg, now, now + 3 * 86400)
    return s[0] if s else None


# ----------------------------------------------------------------- the window
class SoloWindow:
    def __init__(self, tokens, state_path=None, log=None, clock=time.time):
        self.tokens = tokens
        self.state_path = Path(state_path) if state_path else None
        self.log = log
        self.clock = clock
        self.sess = None
        self.a = None
        self.state = self._load()
        self._was_enabled = None

    # persistence -----------------------------------------------------------
    def _load(self):
        try:
            d = json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path else {}
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        if not self.state_path:
            return
        self.state["schema"] = SCHEMA
        self.state["written"] = _fmt(self.clock())
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_name(f".{self.state_path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(self.state, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _info(self, msg, *a):
        if self.log:
            self.log.info(msg, *a)

    @property
    def active(self):
        return self.sess is not None

    # scheduling ------------------------------------------------------------
    def arm(self, cfg, now=None):
        """Track the enable switch: slots before the moment it was (re)enabled are never run or reported."""
        now = self.clock() if now is None else now
        en = cfg["solo_window_enabled"]
        if en and (self._was_enabled is False or not self.state.get("armed_at")):
            self.state["armed_at"] = now
            self.state["armed"] = _fmt(now)
            self._save()
        self._was_enabled = en

    def due(self, cfg, now, idle_s):
        """Return (slot_epoch, None) to start, (None, why) to wait, or (None, None) when nothing is due.
        Marks slots that pass their grace period without a session as skipped (one record each)."""
        armed = float(self.state.get("armed_at") or now)
        grace = cfg["solo_slot_grace_minutes"] * 60
        done = set(self.state.get("slots_done") or [])
        cands = [s for s in slots_between(cfg, max(armed, now - 86400), now) if str(int(s)) not in done]
        start = None
        for s in cands:
            if now - s >= grace:
                self._mark_slot(s, "skipped", cfg, why=self.state.get("last_wait_why") or "not idle through the grace period")
            else:
                start = s
        if start is None:
            return None, None
        if in_quiet_hours(cfg, now):
            return None, "quiet hours"
        if idle_s < cfg["solo_idle_minutes"] * 60:
            self.state["last_wait_why"] = f"call/turn activity {idle_s:.0f} s ago (needs {cfg['solo_idle_minutes']:.0f} min idle)"
            return None, self.state["last_wait_why"]
        return start, None

    def _mark_slot(self, s, how, cfg, why=None):
        done = list(self.state.get("slots_done") or [])
        done.append(str(int(s)))
        self.state["slots_done"] = done[-64:]
        if how == "skipped":
            self._append_lines(cfg, [{"schema": SCHEMA, "type": "slot_skipped", "slot": _fmt(s), "slot_unix": s,
                                      "t": round(self.clock(), 3), "time": _fmt(self.clock()), "why": why,
                                      "label_kind": MECH}], s)
            self._info("SOLO slot %s skipped (%s)", _fmt(s), why)
        self.state.pop("last_wait_why", None)
        self._save()

    @staticmethod
    def take_now_request(run_dir, cfg):
        p = Path(run_dir) / "SOLO_NOW"
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            d = None if not p.exists() else {}
        if d is None:
            return None
        p.unlink(missing_ok=True)
        try:
            secs = float(d.get("seconds") or cfg["solo_duration_minutes"] * 60)
        except (TypeError, ValueError, AttributeError):
            secs = cfg["solo_duration_minutes"] * 60
        return min(cfg["solo_now_max_seconds"], max(10.0, secs))

    # files -----------------------------------------------------------------
    def day_file(self, cfg, t):
        return Path(cfg["solo_dir"]) / (datetime.fromtimestamp(t, MST).strftime("%Y-%m-%d") + ".jsonl")

    def _append_lines(self, cfg, recs, t, force=False):
        f = self.day_file(cfg, t)
        f.parent.mkdir(parents=True, exist_ok=True)
        data = "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in recs).encode("utf-8")
        try:
            size = f.stat().st_size
        except OSError:
            size = 0
        cap = cfg["solo_max_file_bytes"] + (65536 if force else 0)  # summaries get a small reserve
        if size + len(data) > cap:
            return False
        with open(f, "ab") as fh:
            fh.write(data)
        return True

    def _rec(self, typ, **kw):
        s = self.sess
        now = self.clock()
        r = {"type": typ, "session": s["id"], "t": round(now, 3), "time": _fmt(now)}
        r.update(kw)
        if s["records"] >= s["cfg"]["solo_max_records_per_session"] - 1:  # one slot kept for the summary
            s["dropped"] += 1
            s["truncated"] = True
            return
        s["records"] += 1
        s["buf"].append(r)

    def _flush(self, force=False):
        s = self.sess
        if not s or not s["buf"]:
            return
        now = self.clock()
        if not force and now - s["flushed"] < 5.0:
            return
        if not self._append_lines(s["cfg"], s["buf"], s["start"]):
            s["dropped"] += len(s["buf"])
            s["records"] -= len(s["buf"])
            s["truncated"] = True
        s["buf"], s["flushed"] = [], now

    # session ---------------------------------------------------------------
    def start(self, cfg, aw_params, window_turns, base_threads, reason, seconds, perceive=None, slot=None):
        if self.sess:
            return False
        c = dict(cfg)
        install_guard()
        with GUARD.lock:
            GUARD.active += 1  # network blocked from here until end()
        try:
            return self._start(c, cfg, aw_params, window_turns, base_threads, reason, seconds, perceive, slot)
        except BaseException:
            self.sess, self.a = None, None
            with GUARD.lock:
                GUARD.active = max(0, GUARD.active - 1)
            raise

    def _start(self, c, cfg, aw_params, window_turns, base_threads, reason, seconds, perceive, slot):
        now = self.clock()
        recent = [(r.get("text") if isinstance(r, dict) else r) for r in (self.state.get("recent_seeds") or [])]
        seed = choose_seed(c["solo_journal_path"], recent_texts=recent)
        if seed is None:
            with GUARD.lock:
                GUARD.active = max(0, GUARD.active - 1)
            self._info("SOLO not started: no seed (journal unreadable or empty)")
            return False
        if seed.get("skipped_repeat"):
            if seed.get("skip_failed"):
                self._info("SOLO seed skip wanted (%s) but no alternative; keeping line %s",
                           seed.get("skip_reason"), seed["journal_line"])
            else:
                self._info("SOLO seed skipped: %r used in last %d runs; using %s line %s",
                           seed["skipped_repeat"], SEED_REPEAT_LIMIT, seed["source"], seed["journal_line"])
        a = aw.Awareness(self.tokens, None, None, clock=self.clock)  # private copy: no state file, no box log lines
        a.p = dict(aw_params)
        a.p["_live_words_cfg"] = aw_params.get("awareness_live_words") is True
        docs = journal_docs(c["solo_journal_path"], c["solo_journal_entries"])
        a.rebuild_graph(docs + list(window_turns or []))
        th = copy.deepcopy(base_threads or [])
        for t in th:
            t["active"] = False
        a.threads = th
        a._tid = max([t["id"] for t in th] or [0])
        a.set_anchor(seed["text"], keys=["solo-seed"])
        seed_thread = next((t for t in a.threads if t["active"]), None)
        new_spikes = []
        orig_spike = a._spike

        def _spike(th, level, why, now, by=None):  # observe every spike (the loop's own list is capped at 16)
            ok = orig_spike(th, level, why, now, by)
            if ok:
                new_spikes.append(a.spikes[-1])
            return ok
        a._spike = _spike
        sid = "solo-" + datetime.fromtimestamp(now, MST).strftime("%Y%m%d-%H%M%S")
        self.a = a
        self.sess = {"id": sid, "start": now, "until": now + seconds, "reason": reason, "slot": slot, "cfg": c,
                     "seed": seed, "records": 0, "dropped": 0, "truncated": False, "buf": [], "flushed": now,
                     "last_step": None, "last_snap": None, "prev_dive": None, "visited": Counter(), "links": Counter(),
                     "steps": 0, "hops": 0, "dives": 0, "returns": 0, "echoes": 0, "still": 0, "spikes": [],
                     "new_spikes": new_spikes, "run": 0, "run_from": None, "run_kind": None, "quiet": [],
                     "audio": Counter(), "audio_live": [], "guest_seen": False, "blocked0": GUARD.blocked,
                     "model_denied0": GUARD.model_denied, "seed_thread": seed_thread["id"] if seed_thread else None,
                     "threads_start": self._threads(a)}
        seed_keys = ("text", "source", "journal_line", "under_heading", "latest_heading",
                     "latest_entry_has_open_question", "skipped_repeat", "skip_reason", "skip_failed")
        self._rec("session_start", reason=reason, slot=_fmt(slot) if slot else None, planned_seconds=round(seconds, 1),
                  seed={k: seed.get(k) for k in seed_keys if k in seed or k in ("text", "source", "journal_line",
                                                                              "under_heading", "latest_heading",
                                                                              "latest_entry_has_open_question")},
                  seed_note="verbatim journal input, not generated", anchor_terms=a.anchor["terms"],
                  graph={"terms": len(a.graph), "docs": a.n_docs, "journal_entries": len(docs),
                         "window_turns": len(window_turns or [])},
                  seed_thread=self.sess["seed_thread"], threads=self.sess["threads_start"],
                  model_enabled_in_config=bool(cfg.get("model_enabled")), label_kind=MECH, note=NOTE)
        self.state["active"] = {"session": sid, "started": _fmt(now), "until": _fmt(now + seconds), "reason": reason}
        hist = list(self.state.get("recent_seeds") or [])
        hist.append({"text": seed["text"], "source": seed["source"], "journal_line": seed["journal_line"],
                     "used": _fmt(now), "skipped_repeat": seed.get("skipped_repeat")})
        self.state["recent_seeds"] = hist[-SEED_HISTORY_KEEP:]
        if slot:
            self._mark_slot(slot, "run", c)
        self._save()
        self._flush(force=True)
        self._info("SOLO session %s started (%s, %.0f s) seed line %s terms=[%s]", sid, reason, seconds, seed["journal_line"],
                   " ".join(a.anchor["terms"][:6]))
        if perceive:
            self._snapshot(perceive)
        return True

    @staticmethod
    def _threads(a):
        return [{"id": t["id"], "w": round(t["weight"], 3), "active": t["active"],
                 "top": [k for k, _ in sorted(t["terms"].items(), key=lambda kv: -kv[1])[:3]]}
                for t in sorted(a.threads, key=lambda t: -t["weight"])[:8]]

    def _snapshot(self, perceive):
        s = self.sess
        try:
            p = perceive() or {}
        except Exception as e:  # perception must never break the session
            p = {"error": type(e).__name__}
        guest = p.get("guest_here") is True
        aud = {"state": "suppressed (guest_here)"} if guest else (p.get("audio") or {"state": "off"})
        s["guest_seen"] |= guest
        s["audio"][aud.get("state", "unknown")] += 1
        if aud.get("state") == "live":
            s["audio_live"].append((aud.get("level_dbfs_mean"), aud.get("speech_frac")))
        s["last_snap"] = self.clock()
        s["guest_now"] = guest
        self._rec("snapshot", mode=p.get("mode"), audio=aud, guest_here=guest, threads=self._threads(self.a),
                  composite=self.a.composite(6), steps=s["steps"])

    def _close_run(self):
        s = self.sess
        if s["run"] >= s["cfg"]["solo_quiet_min_steps"] and s["run_from"] is not None:
            q = {"from": _fmt(s["run_from"]), "to": _fmt(self.clock()), "steps": s["run"],
                 "seconds": round(self.clock() - s["run_from"], 1), "kind": s["run_kind"]}
            s["quiet"].append(q)
            self._rec("quiet", label_kind=MECH, **q)
        s["run"], s["run_from"], s["run_kind"] = 0, None, None

    def tick(self, perceive=None):
        """One call per full beat while open. Cheap unless a step or a snapshot is due. Returns the summary at the end."""
        s = self.sess
        if not s:
            return None
        now = self.clock()
        c = s["cfg"]
        if now >= s["until"]:
            return self.end("duration reached")
        if s["reason"] == "schedule" and in_quiet_hours(c, now):
            return self.end("quiet hours began")
        if s["last_snap"] is None or now - s["last_snap"] >= c["solo_snapshot_seconds"]:
            if perceive:
                self._snapshot(perceive)
        if s["last_step"] is not None and now - s["last_step"] < c["solo_step_seconds"]:
            self._flush()
            return None
        s["last_step"] = now
        a = self.a
        a.decay(now)
        a.p["awareness_live_words"] = a.p.get("_live_words_cfg") is True and not s.get("guest_now")
        if a.p["awareness_live_words"]:
            words = a.read_live_words()
            if words:
                a.rhyme(words, "live audio")
        row = a.step()
        s["steps"] += 1
        spiked = []
        for sp in s["new_spikes"]:
            spiked.append(sp)
            s["spikes"].append(sp)
            self._rec("spike", thread=sp["thread"], frm=sp["from"], to=sp["to"], by=sp.get("by"), why=sp["why"], label_kind=MECH)
        del s["new_spikes"][:]
        del s["spikes"][:-64]
        if row is None:
            s["still"] += 1
            kind = "still"
            settled = True
        else:
            s["hops"] += 1
            path = row["path"]
            new_terms = [w for w in path[1:] if w not in s["visited"]]
            for w in path[1:]:
                s["visited"][w] += 1
            for x, y in zip(path, path[1:]):
                s["links"][(x, y)] += 1
            if s["prev_dive"] is not None:
                s["returns"] += 1
                self._rec("return", to_anchor_term=path[0], after_dive=s["prev_dive"], label_kind=MECH,
                          label="mechanical: back to the anchor ring after a dive")
            anchor_stems = {aw.stem(w) for w in a.anchor["terms"]}
            echo = [w for w in path[1:] if aw.stem(w) in anchor_stems]
            if echo:
                s["echoes"] += 1
            if row["dive"]:
                s["dives"] += 1
            self._rec("hop", step=row["step"], path=path, depth=row["depth"], dive=row["dive"], strength=row["strength"],
                      candidates=row["candidates"], new_terms=len(new_terms), echo_anchor=echo or None,
                      spiked=row.get("spiked") or None, label_kind=MECH,
                      label="mechanical: " + " -> ".join(path))
            s["prev_dive"] = path if row["dive"] else None
            kind = "settled"
            settled = not new_terms and not row["dive"] and not spiked
        if settled:
            if s["run"] == 0 or s["run_kind"] != kind:
                if s["run"]:
                    self._close_run()
                s["run_from"], s["run_kind"] = now, kind
            s["run"] += 1
        else:
            self._close_run()
        self._flush()
        return None

    def end(self, why):
        s = self.sess
        if not s:
            return None
        try:
            self._close_run()
            now = self.clock()
            a = self.a
            st = next((t for t in a.threads if t["id"] == s["seed_thread"]), None)
            live = s["audio_live"]
            lv = [x[0] for x in live if isinstance(x[0], (int, float))]
            spf = [x[1] for x in live if isinstance(x[1], (int, float))]
            summ = {"schema": SCHEMA, "type": "summary", "session": s["id"], "start": _fmt(s["start"]), "end": _fmt(now),
                    "start_unix": round(s["start"], 3), "end_unix": round(now, 3), "seconds": round(now - s["start"], 1),
                    "reason_started": s["reason"], "slot": _fmt(s["slot"]) if s["slot"] else None, "ended_reason": why,
                    "seed": {k: s["seed"].get(k) for k in ("text", "source", "journal_line", "under_heading")},
                    "anchor_terms": a.anchor["terms"], "steps": s["steps"], "hops": s["hops"], "dives": s["dives"],
                    "returns_to_anchor": s["returns"], "anchor_echoes": s["echoes"], "still_steps": s["still"],
                    "unique_terms": len(s["visited"]),
                    "top_terms": [[w, n] for w, n in s["visited"].most_common(8)],
                    "top_links": [[x, y, n] for (x, y), n in s["links"].most_common(6)],
                    "spikes": [{"thread": p["thread"], "to": p["to"], "by": p.get("by"), "why": p["why"]} for p in s["spikes"][-8:]],
                    "quiet_stretches": len(s["quiet"]), "quiet_seconds": round(sum(q["seconds"] for q in s["quiet"]), 1),
                    "seed_thread": {"id": s["seed_thread"], "weight_end": round(st["weight"], 3) if st else None},
                    "threads_start": s["threads_start"], "threads_end": self._threads(a),
                    "audio": {"snapshots": dict(s["audio"]), "level_dbfs_mean": round(sum(lv) / len(lv), 1) if lv else None,
                              "speech_frac_mean": round(sum(spf) / len(spf), 3) if spf else None},
                    "guest_here_seen": s["guest_seen"], "records_written": s["records"] + 1, "records_dropped": s["dropped"],
                    "truncated": s["truncated"], "model_calls": 0,
                    "model_calls_denied": GUARD.model_denied - s["model_denied0"],
                    "network_attempts_blocked": GUARD.blocked - s["blocked0"], "label_kind": MECH, "note": NOTE}
            self._flush(force=True)
            self._append_lines(s["cfg"], [summ], s["start"], force=True)
            latest = Path(s["cfg"]["solo_dir"]) / "latest.json"
            tmp = latest.with_name(f".latest.json.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(summ, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, latest)
            hist = list(self.state.get("history") or [])
            hist.append({"session": s["id"], "start": summ["start"], "end": summ["end"], "ended_reason": why,
                         "file": str(self.day_file(s["cfg"], s["start"]))})
            self.state["history"] = hist[-30:]
            self.state.pop("active", None)
            self._save()
            self._info("SOLO session %s ended (%s): %d hops, %d dives, %d returns, %d quiet stretches, blocked=%d",
                       s["id"], why, s["hops"], s["dives"], s["returns"], len(s["quiet"]), summ["network_attempts_blocked"])
            return summ
        finally:
            self.sess, self.a = None, None
            with GUARD.lock:
                GUARD.active = max(0, GUARD.active - 1)


# ----------------------------------------------------------------- reading summaries back (close-out hook)
def latest_summaries(solo_dir=None, n=3, since_unix=None):
    """Newest n session summaries (oldest first), read only."""
    d = Path(solo_dir or DEFAULTS["solo_dir"])
    out = []
    for f in sorted(d.glob("????-??-??.jsonl"), reverse=True):
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for ln in reversed(lines):
            if '"type":"summary"' not in ln:
                continue
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if since_unix and float(r.get("end_unix") or 0) < since_unix:
                return list(reversed(out))
            out.append(r)
            if len(out) >= n:
                return list(reversed(out))
    return list(reversed(out))


def brief(summaries):
    """Plain, templated lines (no generated language) for the next model-written contemplation to read first."""
    if not summaries:
        return "No solo-window sessions recorded yet."
    lines = ["Solo-window notices (mechanical records; the window generates no language). Read these before writing "
             "the JOURNAL contemplation; the noticing comes first, the words after."]
    for s in summaries:
        seed = (s.get("seed") or {}).get("text") or ""
        lines.append(f"- {s.get('session')}: {s.get('start')} to {s.get('end')} ({s.get('seconds')} s, {s.get('reason_started')}; "
                     f"ended: {s.get('ended_reason')})")
        lines.append(f"  seed ({(s.get('seed') or {}).get('source')}, journal line {(s.get('seed') or {}).get('journal_line')}): "
                     f"\"{seed[:300]}\"")
        lines.append(f"  anchor terms: {', '.join((s.get('anchor_terms') or [])[:8])}")
        lines.append(f"  {s.get('hops')} hops, {s.get('dives')} dives, {s.get('returns_to_anchor')} returns to anchor, "
                     f"{s.get('anchor_echoes')} anchor echoes, {s.get('still_steps')} still steps, "
                     f"{s.get('quiet_stretches')} quiet stretches ({s.get('quiet_seconds')} s)")
        tt = ", ".join(f"{w} x{n}" for w, n in (s.get("top_terms") or [])[:6])
        tl = "; ".join(f"{x}->{y} x{n}" for x, y, n in (s.get("top_links") or [])[:4])
        lines.append(f"  attention went most to: {tt or 'nothing'}; repeated links: {tl or 'none'}")
        sp = "; ".join(f"thread {p.get('thread')} by '{p.get('by')}'" for p in (s.get("spikes") or [])[:4] if p.get("by"))
        lines.append(f"  rhyme spikes: {sp or 'none'}; seed thread weight at end: {(s.get('seed_thread') or {}).get('weight_end')}")
        au = s.get("audio") or {}
        lines.append(f"  audio: {au.get('snapshots')}; level mean {au.get('level_dbfs_mean')} dBFS; "
                     f"speech frac {au.get('speech_frac_mean')}; guest_here seen: {s.get('guest_here_seen')}")
    return "\n".join(lines)
