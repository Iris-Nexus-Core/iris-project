#!/usr/bin/env python3
"""Box-side call-start watcher.

Detects a new voice call from signals that are visible on this box
without the parent being woken, then starts the close-out buffer once
the 8-hex call id is known. Writes an end marker when the call appears
to have ended. Does not seal, does not close out, and does not stop
the close-out buffer — those stay the parent's job.

Does not touch HOT_START, the system prompt, the live voice loop,
IrisCall, capture, the PC, or epicenter internals. Stdlib only.

Detection (investigated 2026-11-19 against today's calls):

  audio-pipe (earliest). A new /workspace/audio-pipe/out/pc-YYYYMMDD-HHMMSS
  directory, or a "start <sid>" line in the audio-pipe box_watcher.log,
  appears mid-call. Tonight (c79a4e76) the PC started the pipe 7 seconds
  after call start; the box saw it 90 seconds after call start because
  a 90-second ntfy long-poll timed out first. Across today's matched
  calls the box-visible delay was 14–23 seconds when the long-poll was
  healthy, and 53–91 seconds when a timeout was in progress. The pipe
  session id is not the 8-hex call id. 2 of 12 calls today had no pipe
  session at all.

  app voice-call JSON. Written under agent-data/sand-data voice-calls/
  only when the call ends (birth ≈ endedAtMs). This is where the 8-hex
  id first appears on disk. Too late to start a mid-call buffer.

  transcripts/relay/<id>.relay.txt. Written at close-out by
  relay_closeout.py from that JSON. Also too late, and not mid-call.

  search-index.db live relays. Appear within seconds of a request that
  wakes the parent, and do not carry a call id.

So this watcher starts a pending record at the audio-pipe signal, and
only runs start_buffer.sh <call8> once the id is known: a notify/drop
from the parent (typically at first wake) or, if we somehow see the
id while the pipe session is still live. A hangup JSON is used to
bind the id and write the end marker; it does not start the buffer,
because starting a watcher at hangup would race the close-out.

Usage:
  python3 call_start_watcher.py start     # detached (prefer start.sh)
  python3 call_start_watcher.py run       # foreground
  python3 call_start_watcher.py stop
  python3 call_start_watcher.py status
  python3 call_start_watcher.py notify <call8>
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Phoenix")
JOB = Path(f"{PROJECT_ROOT}/jobs/call-start-watcher")
DEFAULT_CONFIG = JOB / "config.json"
PID_FILE = JOB / "run" / "watcher.pid"
STOP_FILE = JOB / "STOP"
LOCK_FILE = JOB / "run" / "watcher.lock"
LOG_FILE = JOB / "logs" / "watcher.log"
START_BUFFER_SH = Path(f"{PROJECT_ROOT}/jobs/closeout-buffer/start_buffer.sh")
EPICENTER_PY = Path(f"{PROJECT_ROOT}/core/epicenter.py")

SESSION_RE = re.compile(r"^pc-(\d{8})-(\d{6})$")
START_LINE_RE = re.compile(r"start\s+(pc-\d{8}-\d{6})\b")
STOP_LINE_RE = re.compile(r"stop\s+(pc-\d{8}-\d{6})\b")
CALL8_RE = re.compile(r"^[0-9a-f]{8}$")
UUID_NAME_RE = re.compile(r"^call-([0-9a-f]{8})-[0-9a-f-]{27}\.json$", re.I)


def now_dt() -> datetime:
    return datetime.now(TZ)


def now_iso() -> str:
    return now_dt().isoformat(timespec="seconds")


def log(msg: str, log_path: Path | None = None) -> None:
    line = f"{now_iso()}  {msg}"
    path = log_path or LOG_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
        fh.flush()
    print(line, flush=True)


def load_config(path: Path | None = None) -> dict:
    cfg = {
        "poll_seconds": 2,
        "lookback_seconds": 180,
        "session_name_prefix": "pc-",
        "audio_pipe_out": "/workspace/audio-pipe/out",
        "box_watcher_log": "/workspace/audio-pipe/receiver/box_watcher.log",
        "voice_calls_dirs": [
            "/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls",
            "/home/box/sand-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls",
        ],
        "drop_dir": str(JOB / "drop"),
        "auto_root": f"{PROJECT_ROOT}/ai-memory/closeout-buffer/_auto",
        "buffer_root": f"{PROJECT_ROOT}/ai-memory/closeout-buffer",
        "snapshot_dir": f"{PROJECT_ROOT}/experiments/epicenter-snapshot-injection",
        "start_buffer_cmd": [str(START_BUFFER_SH)],
        "typical_pipe_lag_seconds": 7,
        "match_window_before_seconds": 5,
        "match_window_after_seconds": 180,
        "log_path": str(LOG_FILE),
        "epicenter_open_at_notify": False,
        "epicenter_open_cmd": [sys.executable, str(EPICENTER_PY), "open"],
    }
    p = Path(path) if path else DEFAULT_CONFIG
    if p.is_file():
        data = json.loads(p.read_text(encoding="utf-8"))
        cfg.update(data)
    return cfg


def normalize_call8(raw: str) -> str:
    s = (raw or "").strip().lower()
    if s.startswith("call-"):
        s = s[5:]
    head = s.split("-", 1)[0]
    if not CALL8_RE.match(head):
        raise ValueError(f"call id must be 8 hex characters (got {raw!r})")
    return head


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    payload = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, path)


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def session_clock(name: str) -> datetime | None:
    m = SESSION_RE.match(name)
    if not m:
        return None
    return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=TZ)


def latest_snapshot(snapshot_dir: Path, except_call: str | None = None) -> Path | None:
    if not snapshot_dir.is_dir():
        return None
    files = []
    for p in snapshot_dir.glob("snapshot_*.txt"):
        cid = p.stem[len("snapshot_"):]
        if except_call and cid == except_call:
            continue
        try:
            files.append((p.stat().st_mtime, p))
        except OSError:
            continue
    if not files:
        return None
    files.sort(key=lambda x: x[0], reverse=True)
    return files[0][1]


def parse_voice_call(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    m = UUID_NAME_RE.match(path.name)
    call8 = (m.group(1).lower() if m else None) or None
    started = data.get("startedAtMs")
    ended = data.get("endedAtMs")
    return {
        "path": str(path),
        "name": path.name,
        "call8": call8,
        "started_at_ms": started,
        "ended_at_ms": ended,
        "ending": data.get("ending"),
        "started_iso": datetime.fromtimestamp(started / 1000, TZ).isoformat(timespec="seconds") if started else None,
        "ended_iso": datetime.fromtimestamp(ended / 1000, TZ).isoformat(timespec="seconds") if ended else None,
    }


class Watcher:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.auto = Path(cfg["auto_root"])
        self.buffer_root = Path(cfg["buffer_root"])
        self.drop_dir = Path(cfg["drop_dir"])
        self.out_dir = Path(cfg["audio_pipe_out"])
        self.box_log = Path(cfg["box_watcher_log"]) if cfg.get("box_watcher_log") else None
        self.voice_dirs = [Path(p) for p in cfg.get("voice_calls_dirs") or []]
        self.snapshot_dir = Path(cfg["snapshot_dir"])
        self.log_path = Path(cfg.get("log_path") or LOG_FILE)
        self.state_path = self.auto / "watcher_state.json"
        self.current_path = self.auto / "current.json"
        self.pending_path = self.auto / "pending_start_steps.txt"
        self.lock_path = Path(cfg.get("lock_path") or str(LOCK_FILE))
        self.state: dict = {}

    def _lg(self, msg: str) -> None:
        log(msg, self.log_path)

    def load_state(self) -> dict:
        if self.state_path.is_file():
            try:
                self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self.state = {}
        else:
            self.state = {}
        self.state.setdefault("seen_sessions", {})
        self.state.setdefault("seen_voice_json", {})
        self.state.setdefault("seen_drops", {})
        self.state.setdefault("log_offset", 0)
        self.state.setdefault("started_buffers", {})
        self.state.setdefault("bound", {})  # session -> call8
        return self.state

    def save_state(self) -> None:
        atomic_write_json(self.state_path, self.state)

    def lock(self):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = self.lock_path.open("a+")
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        return fh

    def bootstrap_seen(self) -> None:
        """On first start, record existing sessions and call files so history
        is not replayed. Sessions updated within lookback_seconds with no
        matching ended call are treated as possibly still live."""
        now = time.time()
        lookback = float(self.cfg.get("lookback_seconds") or 180)
        existing_calls = list(self._iter_voice_calls())
        for rec in existing_calls:
            self.state["seen_voice_json"][rec["name"]] = {
                "call8": rec.get("call8"),
                "seen_at": now_iso(),
                "bootstrap": True,
            }
        if self.out_dir.is_dir():
            for p in self.out_dir.iterdir():
                if not p.is_dir() or not SESSION_RE.match(p.name):
                    continue
                try:
                    mtime = p.stat().st_mtime
                except OSError:
                    continue
                recent = (now - mtime) <= lookback
                matched = self._match_call_for_session(p.name, existing_calls)
                already_ended = bool(matched and matched.get("ended_at_ms"))
                if recent and not already_ended:
                    # possibly live; let the first tick process it
                    continue
                self.state["seen_sessions"][p.name] = {
                    "seen_at": now_iso(),
                    "bootstrap": True,
                    "matched_call8": (matched or {}).get("call8"),
                    "status": "historical",
                }
        if self.box_log and self.box_log.is_file():
            self.state["log_offset"] = self.box_log.stat().st_size
        self.save_state()
        self._lg(
            f"bootstrap: {len(self.state['seen_sessions'])} historical pipe sessions, "
            f"{len(self.state['seen_voice_json'])} call files indexed"
        )

    def _iter_voice_calls(self) -> list[dict]:
        seen_ino: set[int] = set()
        out: list[dict] = []
        for d in self.voice_dirs:
            if not d.is_dir():
                continue
            for p in d.glob("call-*.json"):
                try:
                    ino = p.stat().st_ino
                except OSError:
                    continue
                if ino in seen_ino:
                    continue
                seen_ino.add(ino)
                rec = parse_voice_call(p)
                if rec:
                    out.append(rec)
        return out

    def _match_call_for_session(self, sid: str, calls: list[dict] | None = None) -> dict | None:
        clock = session_clock(sid)
        if clock is None:
            return None
        before = float(self.cfg.get("match_window_before_seconds") or 5)
        after = float(self.cfg.get("match_window_after_seconds") or 180)
        clock_s = clock.timestamp()
        best = None
        best_gap = None
        for rec in (calls if calls is not None else self._iter_voice_calls()):
            started = rec.get("started_at_ms")
            if not started:
                continue
            gap = clock_s - (started / 1000)
            if -before <= gap <= after:
                if best is None or abs(gap) < abs(best_gap):
                    best, best_gap = rec, gap
        return best

    def tick(self) -> None:
        self.drop_dir.mkdir(parents=True, exist_ok=True)
        self.auto.mkdir(parents=True, exist_ok=True)
        self._scan_box_log()
        self._scan_pipe_out()
        self._scan_live_status()
        self._scan_drops()
        self._scan_voice_json()
        self._refresh_current()
        self.save_state()

    def _scan_box_log(self) -> None:
        if not self.box_log or not self.box_log.is_file():
            return
        try:
            size = self.box_log.stat().st_size
        except OSError:
            return
        offset = int(self.state.get("log_offset") or 0)
        if size < offset:
            offset = 0
        try:
            with self.box_log.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(offset)
                chunk = fh.read()
                new_offset = fh.tell()
        except OSError:
            return
        self.state["log_offset"] = new_offset
        for line in chunk.splitlines():
            m = START_LINE_RE.search(line)
            if m:
                self._on_session_start(m.group(1), source="audio-pipe-log", detail=line.strip())
            m = STOP_LINE_RE.search(line)
            if m:
                self._on_session_end(m.group(1), source="audio-pipe-log", detail=line.strip())

    def _scan_pipe_out(self) -> None:
        if not self.out_dir.is_dir():
            return
        present = set()
        for p in self.out_dir.iterdir():
            if not p.is_dir() or not SESSION_RE.match(p.name):
                continue
            present.add(p.name)
            rec = self.state["seen_sessions"].get(p.name)
            if rec is None:
                self._on_session_start(p.name, source="audio-pipe-out", detail=str(p))
            elif rec.get("status") not in ("ended", "historical") and self._session_looks_ended(p.name, p):
                self._on_session_end(p.name, source="audio-pipe-out-idle-end", detail=str(p))
        # a session dir that vanished after a stop announcement is already ended

    def _session_looks_ended(self, sid: str, path: Path) -> bool:
        # Prefer explicit stop lines. As a backup, a receiver log "exiting"
        # or "sender said bye" for this sid.
        recv_log = Path("/workspace/audio-pipe/receiver") / f"receiver-{sid}.log"
        # only if our config points at the real out dir; tests may not have it
        alt = path.parent.parent / "receiver" / f"receiver-{sid}.log"
        for cand in (recv_log, alt):
            if not cand.is_file():
                continue
            try:
                tail = cand.read_text(encoding="utf-8", errors="replace")[-4000:]
            except OSError:
                continue
            if "sender said bye" in tail or "exiting (watcher mode)" in tail:
                return True
        return False

    def _scan_live_status(self) -> None:
        """Added 2026-11-27 (call e478032b, Drayden's cleanup request). The old audio-pipe session dir and
        box_watcher.log signals no longer exist (old pipe retired 2026-11-27 ~7:05 PM MST). The pipe watchdog
        now publishes call_live in alerts/status.json (voice-monitor turns plus the live link). A false->true
        flip records a pending session exactly like the old pipe signal did; a long quiet spell ends it.
        The buffer still starts only once the call id is known (notify <call8> or a drop file)."""
        path = self.cfg.get("live_status_path")
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        live = bool(data.get("call_live"))
        ls = self.state.setdefault("live_status", {})
        now = time.time()
        sid = ls.get("sid")
        if live:
            ls["last_live"] = now
            if not sid:
                sid = now_dt().strftime("pc-%Y%m%d-%H%M%S")
                ls["sid"] = sid
                self._on_session_start(sid, source="alerts-status", detail=str(data.get("call_evidence") or ""))
        elif sid and now - float(ls.get("last_live") or now) > float(self.cfg.get("live_status_grace_seconds") or 300):
            self._on_session_end(sid, source="alerts-status-quiet-end", detail="call_live false for grace period")
            ls["sid"] = None

    def _scan_drops(self) -> None:
        if not self.drop_dir.is_dir():
            return
        for p in sorted(self.drop_dir.iterdir()):
            if not p.is_file() or p.name.endswith(".tmp") or p.name.startswith("."):
                continue
            key = p.name
            if key in self.state["seen_drops"] and self.state["seen_drops"][key].get("processed"):
                continue
            try:
                call8 = self._read_drop(p)
            except ValueError as e:
                self.state["seen_drops"][key] = {"processed": False, "error": str(e), "seen_at": now_iso()}
                self._lg(f"drop {p.name} ignored: {e}")
                continue
            self._on_call8(call8, source="notify-drop", detail=str(p))
            self.state["seen_drops"][key] = {"processed": True, "call8": call8, "seen_at": now_iso()}

    def _read_drop(self, path: Path) -> str:
        # filename may be the call8, or a json/text body may contain it
        stem = path.stem.lower()
        if CALL8_RE.match(stem):
            return stem
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError as e:
            raise ValueError(f"unreadable: {e}") from e
        if not text:
            raise ValueError("empty drop file and name is not a call id")
        if text.startswith("{"):
            try:
                data = json.loads(text)
            except json.JSONDecodeError as e:
                raise ValueError(f"bad json: {e}") from e
            raw = data.get("call8") or data.get("call_id") or data.get("id") or ""
            return normalize_call8(str(raw))
        return normalize_call8(text.split()[0])

    def _scan_voice_json(self) -> None:
        for rec in self._iter_voice_calls():
            name = rec["name"]
            prev = self.state["seen_voice_json"].get(name)
            if prev and prev.get("bootstrap") and rec.get("ended_at_ms"):
                # already known ended file
                continue
            if prev and prev.get("ended") and prev.get("call8") == rec.get("call8"):
                continue
            if prev is None:
                self.state["seen_voice_json"][name] = {
                    "call8": rec.get("call8"),
                    "seen_at": now_iso(),
                    "ended": bool(rec.get("ended_at_ms")),
                }
                self._on_voice_json(rec, new_file=True)
            elif rec.get("ended_at_ms") and not prev.get("ended"):
                prev["ended"] = True
                self._on_voice_json(rec, new_file=False)
            else:
                # mid-call update (not observed in production, but handle it)
                if rec.get("call8"):
                    self._on_call8(
                        rec["call8"],
                        source="voice-call-json-update",
                        detail=rec["path"],
                        started_iso=rec.get("started_iso"),
                    )

    def _on_session_start(self, sid: str, *, source: str, detail: str = "") -> None:
        rec = self.state["seen_sessions"].get(sid)
        if rec and rec.get("status") in ("live", "ended", "historical"):
            if rec.get("status") == "historical":
                return
            # live or ended: start already recorded
            if rec.get("status") == "live" and rec.get("pending_written"):
                return
            if rec.get("status") == "ended":
                return
        clock = session_clock(sid)
        lag = float(self.cfg.get("typical_pipe_lag_seconds") or 7)
        est_start = None
        if clock is not None:
            est_start = datetime.fromtimestamp(clock.timestamp() - lag, TZ).isoformat(timespec="seconds")
        detected = now_iso()
        latency = None
        if clock is not None:
            # latency from estimated real call start to now
            latency = round(now_dt().timestamp() - (clock.timestamp() - lag), 1)
        info = {
            "session": sid,
            "status": "live",
            "source": source,
            "detail": detail,
            "detected_at": detected,
            "session_clock": clock.isoformat(timespec="seconds") if clock else None,
            "estimated_call_start": est_start,
            "latency_seconds_from_estimated_start": latency,
            "typical_pipe_lag_seconds": lag,
            "call8": (rec or {}).get("call8"),
            "pending_written": True,
            "buffer_started": bool((rec or {}).get("buffer_started")),
        }
        # merge
        if rec:
            rec.update({k: v for k, v in info.items() if v is not None or k not in rec})
            rec["status"] = rec.get("status") if rec.get("status") == "ended" else "live"
        else:
            self.state["seen_sessions"][sid] = info
        self._lg(
            f"CALL START signal session={sid} source={source} "
            f"est_start={est_start} latency_s={latency} call8={info.get('call8') or 'unknown'}"
        )
        self._write_pending()
        # if a prior notify already gave us a call8, bind and start
        if not info.get("call8"):
            pending_id = self.state.get("unbound_call8")
            if pending_id:
                self._on_call8(pending_id, source="pending-notify", detail=f"bound to {sid}")
        self.save_state()

    def _on_session_end(self, sid: str, *, source: str, detail: str = "") -> None:
        rec = self.state["seen_sessions"].setdefault(sid, {"session": sid})
        if rec.get("status") == "ended" and rec.get("end_written"):
            return
        rec["status"] = "ended"
        rec["ended_at"] = rec.get("ended_at") or now_iso()
        rec["end_source"] = source
        rec["end_detail"] = detail
        call8 = rec.get("call8") or self.state.get("bound", {}).get(sid)
        rec["call8"] = call8
        rec["end_written"] = True
        self._lg(f"CALL END signal session={sid} source={source} call8={call8 or 'unknown'}")
        self._write_end_marker(sid, rec)
        self._write_pending()
        self.save_state()

    def _on_voice_json(self, rec: dict, *, new_file: bool) -> None:
        call8 = rec.get("call8")
        if not call8:
            return
        # bind to a live or recent session by start time
        sid = self._bind_session_for_call(call8, rec.get("started_iso"), rec.get("started_at_ms"))
        if sid:
            srec = self.state["seen_sessions"].setdefault(sid, {"session": sid})
            srec["call8"] = call8
            self.state.setdefault("bound", {})[sid] = call8
        live = bool(sid and self.state["seen_sessions"].get(sid, {}).get("status") == "live" and not rec.get("ended_at_ms"))
        if live:
            # unexpected mid-call JSON with the id — start the buffer
            self._on_call8(call8, source="voice-call-json-live", detail=rec["path"], started_iso=rec.get("started_iso"))
        elif rec.get("ended_at_ms"):
            # hangup file: do not start the buffer
            if sid:
                self._on_session_end(sid, source="voice-call-json", detail=rec["path"])
            else:
                self._write_end_marker_for_call(call8, rec)
            self._lg(
                f"hangup JSON for {call8} (ended {rec.get('ended_iso')}); "
                "end marker written; buffer not started (would race close-out)"
            )
        self._write_pending()

    def _bind_session_for_call(self, call8: str, started_iso: str | None, started_ms: int | None) -> str | None:
        # already bound?
        for sid, cid in (self.state.get("bound") or {}).items():
            if cid == call8:
                return sid
        if started_ms:
            # search sessions by clock window
            dummy = [{"call8": call8, "started_at_ms": started_ms}]
            for sid, rec in self.state["seen_sessions"].items():
                if rec.get("call8") == call8:
                    return sid
                if self._match_call_for_session(sid, dummy):
                    rec["call8"] = call8
                    self.state.setdefault("bound", {})[sid] = call8
                    return sid
        # most recent live session with no call8
        live = [
            (rec.get("detected_at") or "", sid)
            for sid, rec in self.state["seen_sessions"].items()
            if rec.get("status") == "live" and not rec.get("call8")
        ]
        if len(live) == 1:
            sid = live[0][1]
            self.state["seen_sessions"][sid]["call8"] = call8
            self.state.setdefault("bound", {})[sid] = call8
            return sid
        if live:
            live.sort(reverse=True)
            sid = live[0][1]
            self.state["seen_sessions"][sid]["call8"] = call8
            self.state.setdefault("bound", {})[sid] = call8
            return sid
        return None


    def _maybe_open_epicenter(self, call8: str) -> dict:
        """Open the epicenter buffer for this call after a successful buffer start.

        Behind epicenter_open_at_notify (shipped OFF). Never runs when the
        toggle is off. Does not add a turn. Does not touch the PC or IrisCall.
        Failures are recorded and do not raise into the watcher loop.
        """
        if not self.cfg.get("epicenter_open_at_notify"):
            return {"ok": False, "skipped": True, "reason": "epicenter_open_at_notify is off"}
        rec = (self.state.get("started_buffers") or {}).get(call8) or {}
        prior = rec.get("epicenter_open") or {}
        if prior.get("ok"):
            return prior
        cmd = list(self.cfg.get("epicenter_open_cmd") or [sys.executable, str(EPICENTER_PY), "open"])
        cmd = [str(c) for c in cmd] + ["--call", call8]
        self._lg(f"opening epicenter: {' '.join(cmd)}")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as e:
            self._lg(f"epicenter open failed: {e}")
            return {"ok": False, "error": str(e), "cmd": cmd}
        out = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode == 0:
            self._lg(f"epicenter open ok for {call8}")
            return {"ok": True, "returncode": 0, "output": out[-2000:], "cmd": cmd}
        self._lg(f"epicenter open rc={proc.returncode} for {call8}: {out[-800:]}")
        return {"ok": False, "returncode": proc.returncode, "output": out[-2000:], "cmd": cmd}

    def _on_call8(self, call8: str, *, source: str, detail: str = "", started_iso: str | None = None) -> None:

        call8 = normalize_call8(call8)
        sid = self._bind_session_for_call(call8, started_iso, None)
        if sid is None:
            # no live session yet — remember for a later pipe start, and
            # still start the buffer (parent notify mid-call, pipe maybe down)
            self.state["unbound_call8"] = call8
            self.state["unbound_call8_at"] = now_iso()
            self.state["unbound_call8_source"] = source
        else:
            if self.state.get("unbound_call8") == call8:
                self.state.pop("unbound_call8", None)
        already = self.state.get("started_buffers", {}).get(call8)
        if already and already.get("ok"):
            self._lg(f"call8 {call8} already has a started buffer; ignore source={source}")
            opened = self._maybe_open_epicenter(call8)
            if not opened.get("skipped"):
                already["epicenter_open"] = opened
                self.state.setdefault("started_buffers", {})[call8] = already
                self.save_state()
            self._write_pending()
            return
        # only start if the call looks live: live session, or notify with no
        # ended hangup JSON already on disk for this id
        if self._call_already_ended(call8):
            self._lg(f"call8 {call8} already has an ended JSON; not starting buffer")
            self._write_pending()
            return
        result = self._start_buffer(call8)
        rec = {
            "call8": call8,
            "started_at": now_iso(),
            "source": source,
            "detail": detail,
            "session": sid,
            **result,
        }
        self.state.setdefault("started_buffers", {})[call8] = rec
        if sid:
            self.state["seen_sessions"][sid]["call8"] = call8
            self.state["seen_sessions"][sid]["buffer_started"] = bool(result.get("ok"))
            self.state["seen_sessions"][sid]["buffer_result"] = result
        if result.get("ok"):
            self._write_call_start_auto(call8, source=source, session=sid, started_iso=started_iso, result=result)
            opened = self._maybe_open_epicenter(call8)
            if not opened.get("skipped"):
                rec["epicenter_open"] = opened
                self.state.setdefault("started_buffers", {})[call8] = rec
        self._write_pending()
        self.save_state()

    def _call_already_ended(self, call8: str) -> bool:
        for rec in self._iter_voice_calls():
            if rec.get("call8") == call8 and rec.get("ended_at_ms"):
                return True
        return False

    def _start_buffer(self, call8: str) -> dict:
        cmd = list(self.cfg.get("start_buffer_cmd") or [str(START_BUFFER_SH)])
        cmd = [str(c) for c in cmd] + [call8]
        self._lg(f"starting buffer: {' '.join(cmd)}")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as e:
            self._lg(f"start_buffer failed: {e}")
            return {"ok": False, "error": str(e), "cmd": cmd}
        out = (proc.stdout or "") + (proc.stderr or "")
        # already running for this call is success (idempotent)
        if proc.returncode == 0 or (proc.returncode == 3 and "already running" in out.lower()):
            pid = None
            m = re.search(r"pid:\s+(\d+)", out, re.I)
            if not m:
                m = re.search(r"already running: call \S+ pid (\d+)", out, re.I)
            if m:
                pid = int(m.group(1))
            self._lg(f"start_buffer ok for {call8} rc={proc.returncode} pid={pid}")
            return {"ok": True, "returncode": proc.returncode, "pid": pid, "output": out[-2000:]}
        self._lg(f"start_buffer rc={proc.returncode} for {call8}: {out[-800:]}")
        return {"ok": False, "returncode": proc.returncode, "output": out[-2000:], "cmd": cmd}

    def _write_call_start_auto(self, call8: str, *, source: str, session: str | None, started_iso: str | None, result: dict) -> None:
        buf = self.buffer_root / call8
        buf.mkdir(parents=True, exist_ok=True)
        sess = self.state["seen_sessions"].get(session or "", {})
        detected_at = sess.get("detected_at") or now_iso()
        latency = sess.get("latency_seconds_from_estimated_start")
        # if we later know the real start, recompute
        if started_iso:
            try:
                real = datetime.fromisoformat(started_iso)
                latency = round(datetime.fromisoformat(detected_at).timestamp() - real.timestamp(), 1)
            except (TypeError, ValueError):
                pass
        snap = latest_snapshot(self.snapshot_dir, except_call=call8)
        doc = {
            "call_id": call8,
            "detected_at": detected_at,
            "source": sess.get("source") or source,
            "call8_source": source,
            "call8_known_at": now_iso(),
            "latency_seconds": latency,
            "session": session,
            "session_clock": sess.get("session_clock"),
            "estimated_call_start": sess.get("estimated_call_start"),
            "real_call_start": started_iso,
            "buffer_started": True,
            "buffer_pid": result.get("pid"),
            "snapshot_to_read": str(snap) if snap else None,
            "notes": (
                "Buffer was started by the box-side call-start watcher. "
                "The parent should not run start_buffer.sh again for this call. "
                "Close-out and seal stay the parent's job. "
                "The 8-hex id is not visible on the box until a notify/drop or the hangup JSON."
            ),
        }
        atomic_write_json(buf / "call_start_auto.json", doc)
        self._lg(f"wrote {buf / 'call_start_auto.json'}")

    def _write_end_marker(self, sid: str, rec: dict) -> None:
        call8 = rec.get("call8")
        marker = {
            "session": sid,
            "call_id": call8,
            "ended_at": rec.get("ended_at") or now_iso(),
            "end_source": rec.get("end_source"),
            "notes": "End marker only. The watcher did not seal or close out.",
        }
        session_path = self.auto / "sessions" / f"{sid}.json"
        existing = {}
        if session_path.is_file():
            try:
                existing = json.loads(session_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                existing = {}
        existing.update(rec)
        existing["end_marker"] = marker
        atomic_write_json(session_path, existing)
        if call8:
            buf = self.buffer_root / call8
            if buf.is_dir() or rec.get("buffer_started"):
                buf.mkdir(parents=True, exist_ok=True)
                atomic_write_json(buf / "call_end_auto.json", marker)
                self._lg(f"wrote {buf / 'call_end_auto.json'}")
            else:
                atomic_write_json(self.auto / "sessions" / f"{sid}.end.json", marker)
        else:
            atomic_write_json(self.auto / "sessions" / f"{sid}.end.json", marker)
        rec["end_written"] = True

    def _write_end_marker_for_call(self, call8: str, rec: dict) -> None:
        marker = {
            "session": None,
            "call_id": call8,
            "ended_at": rec.get("ended_iso") or now_iso(),
            "end_source": "voice-call-json",
            "voice_json": rec.get("path"),
            "notes": "End marker only. The watcher did not seal or close out. No audio-pipe session was bound.",
        }
        dest_dir = self.buffer_root / call8
        if dest_dir.is_dir():
            atomic_write_json(dest_dir / "call_end_auto.json", marker)
        else:
            atomic_write_json(self.auto / "sessions" / f"call-{call8}.end.json", marker)

    def _write_pending(self) -> None:
        # also persist per-session records
        live = []
        for sid, rec in self.state["seen_sessions"].items():
            if rec.get("bootstrap") and rec.get("status") == "historical":
                continue
            session_path = self.auto / "sessions" / f"{sid}.json"
            atomic_write_json(session_path, rec)
            if rec.get("status") == "live":
                live.append((sid, rec))
        unbound = self.state.get("unbound_call8")
        current = {
            "updated_at": now_iso(),
            "live_sessions": [
                {
                    "session": sid,
                    "call8": rec.get("call8"),
                    "detected_at": rec.get("detected_at"),
                    "source": rec.get("source"),
                    "latency_seconds": rec.get("latency_seconds_from_estimated_start"),
                    "buffer_started": rec.get("buffer_started"),
                }
                for sid, rec in live
            ],
            "unbound_call8": unbound,
        }
        atomic_write_json(self.current_path, current)

        # pick the most relevant live or most recent session for the note
        focus = None
        if live:
            live.sort(key=lambda x: x[1].get("detected_at") or "", reverse=True)
            focus = live[0][1]
        else:
            # most recent non-historical
            cands = [
                rec for rec in self.state["seen_sessions"].values()
                if not rec.get("bootstrap") or rec.get("status") != "historical"
            ]
            cands.sort(key=lambda r: r.get("detected_at") or r.get("ended_at") or "", reverse=True)
            focus = cands[0] if cands else None

        call8 = (focus or {}).get("call8") or unbound
        snap = latest_snapshot(self.snapshot_dir, except_call=call8)
        snap_s = str(snap) if snap else "(no snapshot file found)"
        buf_ok = bool(call8 and self.state.get("started_buffers", {}).get(call8, {}).get("ok"))
        pid = (self.state.get("started_buffers", {}).get(call8 or "", {}) or {}).get("pid")

        lines = [
            "PENDING CALL-START STEPS",
            f"Updated: {now_iso()} (America/Phoenix)",
            "",
        ]
        if focus and focus.get("status") == "live":
            lines += [
                f"A call appears to be live.",
                f"  Detection source: {focus.get('source')}",
                f"  Audio-pipe session: {focus.get('session')}",
                f"  Detected at: {focus.get('detected_at')}",
                f"  Estimated call start: {focus.get('estimated_call_start')} "
                f"(session clock minus {focus.get('typical_pipe_lag_seconds')}s typical lag)",
                f"  Latency from estimated start: {focus.get('latency_seconds_from_estimated_start')}s",
                f"  Call id (8-hex): {call8 or 'NOT YET KNOWN ON THE BOX'}",
                "",
            ]
        elif focus:
            lines += [
                f"Last detected session {focus.get('session')} is no longer live "
                f"(ended {focus.get('ended_at')}).",
                f"  Call id: {call8 or 'never learned'}",
                "",
            ]
        else:
            lines += ["No live call is currently detected.", ""]

        if buf_ok:
            lines += [
                f"The close-out buffer is already running for {call8}"
                + (f" (pid {pid})" if pid else "") + ".",
                "Do not run start_buffer.sh again for this call.",
                f"Buffer: {self.buffer_root / call8}/",
                f"Auto record: {self.buffer_root / call8 / 'call_start_auto.json'}",
                "",
            ]
        elif call8 and focus and focus.get("status") == "live":
            lines += [
                f"Call id {call8} is known but the buffer did not start. Check the watcher log.",
                "",
            ]
        elif focus and focus.get("status") == "live":
            lines += [
                "The buffer has NOT been started. start_buffer.sh needs the 8-hex call id,",
                "and that id is not visible on the box until you are first woken (or the",
                "hangup JSON appears — which is too late to start the buffer).",
                "When you first wake, notify this watcher with the id from the voice channel:",
                f"  python3 {JOB / 'call_start_watcher.py'} notify <call8>",
                "or write a file named <call8> in:",
                f"  {self.drop_dir}/",
                "",
            ]
        lines += [
            "Call-start reading still owed on first wake (this watcher cannot load a snapshot",
            "into the voice side's head; only a request to you can do that):",
            "  1. /workspace/iris/ai-memory/hot/HOT_START.txt",
            "  2. /workspace/iris/ai-memory/hot/near_field_digest.txt",
            f"  3. Previous-call snapshot: {snap_s}",
            "     Treat it as the closed previous call, not the live thread.",
            "  4. If the buffer is not already running, start_buffer.sh <call8> — or notify",
            "     this watcher as above, which will start it.",
            "",
            "This watcher will not seal or close out. At hangup, stop_buffer.sh and the",
            "standing close-out stay yours. An end marker (call_end_auto.json) is written",
            "when the pipe session stops or the hangup JSON appears.",
            "",
            f"Live state: {self.current_path}",
        ]
        atomic_write_text(self.pending_path, "\n".join(lines) + "\n")
        self._refresh_current()

    def _refresh_current(self) -> None:
        # current.json already written in _write_pending; keep a cheap pointer
        if not self.current_path.is_file():
            atomic_write_json(self.current_path, {"updated_at": now_iso(), "live_sessions": []})

    def run_loop(self) -> int:
        self.auto.mkdir(parents=True, exist_ok=True)
        self.drop_dir.mkdir(parents=True, exist_ok=True)
        (JOB / "run").mkdir(parents=True, exist_ok=True)
        (JOB / "logs").mkdir(parents=True, exist_ok=True)
        self.load_state()
        if not self.state.get("bootstrapped"):
            self.bootstrap_seen()
            self.state["bootstrapped"] = True
            self.state["bootstrapped_at"] = now_iso()
            self.save_state()
        self._write_pending()
        poll = float(self.cfg.get("poll_seconds") or 2)
        self._lg(f"call-start watcher up; poll={poll}s")
        try:
            while not STOP_FILE.exists():
                with self.lock():
                    try:
                        self.tick()
                    except Exception as e:
                        self._lg(f"tick error: {type(e).__name__}: {e}")
                # check STOP more often than a long sleep
                slept = 0.0
                while slept < poll and not STOP_FILE.exists():
                    time.sleep(min(0.5, poll - slept))
                    slept += 0.5
        finally:
            self._lg("call-start watcher exiting")
            if STOP_FILE.exists():
                try:
                    STOP_FILE.unlink()
                except OSError:
                    pass
        return 0


def pid_is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_pid() -> int | None:
    if not PID_FILE.is_file():
        return None
    try:
        raw = PID_FILE.read_text(encoding="utf-8").strip()
        pid = int(raw)
    except (OSError, ValueError):
        return None
    if pid_is_running(pid):
        return pid
    return None


def cmd_run(cfg: dict) -> int:
    JOB.joinpath("run").mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()) + "\n", encoding="utf-8")
    try:
        return Watcher(cfg).run_loop()
    finally:
        try:
            if PID_FILE.is_file() and PID_FILE.read_text().strip() == str(os.getpid()):
                PID_FILE.unlink()
        except OSError:
            pass


def cmd_start(cfg: dict) -> int:
    existing = read_pid()
    if existing:
        print(f"already running: pid {existing}")
        return 0
    if STOP_FILE.exists():
        STOP_FILE.unlink()
    JOB.joinpath("run").mkdir(parents=True, exist_ok=True)
    JOB.joinpath("logs").mkdir(parents=True, exist_ok=True)
    # detach
    script = Path(__file__).resolve()
    conf = cfg.get("_config_path")
    args = [sys.executable, "-u", str(script), "run"]
    if conf:
        args += ["--config", str(conf)]
    # log() already writes watcher.log; do not also redirect stdout there
    # or every line is duplicated. Uncaught traces go to daemon.out.
    daemon = (JOB / "logs" / "daemon.out").open("a", encoding="utf-8")
    proc = subprocess.Popen(
        args,
        stdout=daemon,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        cwd=str(JOB),
    )
    # child rewrites the pid file; also write it now so status works immediately
    time.sleep(0.3)
    pid = read_pid() or proc.pid
    if not pid_is_running(pid):
        print(f"failed to stay up; see {LOG_FILE}", file=sys.stderr)
        return 1
    print("started call-start watcher")
    print(f"  pid:      {pid}")
    print(f"  pid file: {PID_FILE}")
    print(f"  stop:     {JOB / 'stop.sh'}   or   touch {STOP_FILE}")
    print(f"  log:      {LOG_FILE}")
    print(f"  pending:  {Path(cfg['auto_root']) / 'pending_start_steps.txt'}")
    return 0


def cmd_stop() -> int:
    STOP_FILE.write_text("stop\n", encoding="utf-8")
    pid = read_pid()
    if not pid:
        # maybe stale pid file
        if PID_FILE.is_file():
            PID_FILE.unlink()
        print("not running")
        return 0
    for _ in range(20):
        if not pid_is_running(pid):
            break
        time.sleep(0.2)
    if pid_is_running(pid):
        try:
            os.kill(pid, 15)
        except OSError:
            pass
        for _ in range(15):
            if not pid_is_running(pid):
                break
            time.sleep(0.2)
    if pid_is_running(pid):
        try:
            os.kill(pid, 9)
        except OSError:
            pass
    if PID_FILE.is_file():
        PID_FILE.unlink()
    if STOP_FILE.exists():
        try:
            STOP_FILE.unlink()
        except OSError:
            pass
    print(f"stopped call-start watcher (was pid {pid})")
    return 0


def cmd_status(cfg: dict) -> int:
    pid = read_pid()
    print(f"running: {bool(pid)}" + (f"  pid {pid}" if pid else ""))
    auto = Path(cfg["auto_root"])
    cur = auto / "current.json"
    if cur.is_file():
        print(cur.read_text(encoding="utf-8"))
    else:
        print("no current.json yet")
    return 0


def cmd_notify(cfg: dict, raw_id: str) -> int:
    call8 = normalize_call8(raw_id)
    drop = Path(cfg["drop_dir"])
    drop.mkdir(parents=True, exist_ok=True)
    path = drop / call8
    atomic_write_json(path, {"call8": call8, "notified_at": now_iso(), "source": "notify"})
    print(f"wrote drop {path}")
    # process immediately so the parent does not wait for the next poll
    w = Watcher(cfg)
    w.load_state()
    if not w.state.get("bootstrapped"):
        w.bootstrap_seen()
        w.state["bootstrapped"] = True
        w.state["bootstrapped_at"] = now_iso()
    with w.lock():
        w.tick()
    print(f"processed notify for {call8}")
    rec = w.state.get("started_buffers", {}).get(call8)
    if rec:
        print(json.dumps(rec, indent=2, default=str))
    pending = Path(cfg["auto_root"]) / "pending_start_steps.txt"
    if pending.is_file():
        print(f"pending note: {pending}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Box-side call-start watcher")
    ap.add_argument("--config", help="config json path")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="run in the foreground")
    sub.add_parser("start", help="start detached")
    sub.add_parser("stop", help="stop the detached watcher")
    sub.add_parser("status", help="show pid and current.json")
    p_n = sub.add_parser("notify", help="tell the watcher a call8 (parent, at first wake)")
    p_n.add_argument("call8")
    args = ap.parse_args(argv)
    cfg = load_config(Path(args.config) if args.config else None)
    if args.config:
        cfg["_config_path"] = args.config
    if args.cmd == "run":
        return cmd_run(cfg)
    if args.cmd == "start":
        return cmd_start(cfg)
    if args.cmd == "stop":
        return cmd_stop()
    if args.cmd == "status":
        return cmd_status(cfg)
    if args.cmd == "notify":
        return cmd_notify(cfg, args.call8)
    return 2


if __name__ == "__main__":
    sys.exit(main())
