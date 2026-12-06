#!/usr/bin/env python3
"""Audio-pipe watchdog: a drop during a live voice call is a red-flag failure, not a quiet log line.

Built 2026-11-27, about 4:58 PM MST, at Drayden's direction on voice call 7af6abd8.

What it watches (box side only; it does not start, stop, or edit audio_receiver.py or stream_box.py):
  * /dev/shm/iris-audio/status.json  — connected, packets, fan-out client count, paused, written
  * stream_box.py --live-pcm         — recognizer process alive
  * /dev/shm/iris-audio/words.jsonl  — word stream freshness (soft warning if packets flow but words stall)
  * live-call signals (see detect_live_call)

Recovery while a voice call is active and audio has stopped:
  1. The receiver already reconnects on its own (2 s backoff after a session that had packets).
  2. If there is still no audio after restart_after_seconds (default 30), send a sealed 'start'
     command to the PC helper over ntfy, in case the sender died. A powered-off PC cannot be
     started remotely; that command is a no-op until the PC and helper are on.
  3. If there is still no audio at grace_seconds (default 60) and the call still looks live,
     raise a RED alert.

A drop with no active call (typical hangup: Drayden shuts the PC) is logged as an expected
disconnect, not RED. If a hangup JSON appears during the grace window, the outage is expected.

Config: /workspace/iris/config/audio_pipe_alert.json  (enabled toggle, paths, thresholds for stale audio)
Timing + ownership (PC start 30 s, RED 60 s, resend gap): /workspace/iris/config/audio_pipe_maintenance.json
  (single maintenance config, 2026-11-27; see ai-memory/topics/Audio_Pipe_Maintenance_System.md)
Alerts: /workspace/iris/alerts/active/audio_pipe_<timestamp>.json
        /workspace/iris/alerts/alerts.log
        /workspace/iris/alerts/status.json     << routine check: active_red == true
        /workspace/iris/alerts/call_open.txt   << call-open / HOT_START flow should read this if present

Commands:
  python3 pipe_watchdog.py run
  python3 pipe_watchdog.py once
  python3 pipe_watchdog.py status
  python3 pipe_watchdog.py ack
  python3 pipe_watchdog.py maint     (read-only: timing in force + maintenance audit)
"""
from __future__ import annotations

import argparse
import subprocess
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "pc")]
import pipe_control  # noqa: E402

TZ = ZoneInfo("America/Phoenix")
DEFAULT_CONFIG = Path("/workspace/iris/config/audio_pipe_alert.json")
TOKEN_PATH = HERE / "secrets" / "features_token.txt"

DEFAULTS = {
    "enabled": True,
    "poll_seconds": 2.0,
    "grace_seconds": 60.0,
    "restart_after_seconds": 30.0,
    "packet_stale_seconds": 8.0,
    "status_stale_seconds": 15.0,
    "words_stale_seconds": 20.0,
    "call_fresh_seconds": 900.0,  # 15 min: mid-call agent work can go several minutes with no new relay
    "notice_hold_seconds": 900.0,
    "control_enabled": True,
    "control_min_interval_seconds": 20.0,
    "call_end_debounce_seconds": 30.0,  # 2026-11-27 11:41 PM: do not send call_end on a brief call_live flap
    # 2026-11-28 10:47 AM (IRI-91, Drayden 10:39 AM): system notices, inbound notices and call-end records are NOT
    # live-call evidence. 00:51 AM the "A background task was stopped after 50 minutes" notice (entry notice-254d...)
    # made call_live true with no call, which opened a RED and took the pipe into active mode.
    "non_call_entry_prefixes": ["notice-", "notice_", "inbound-", "inbound_", "callend", "call-end", "call_end", "system-"],
    "non_call_kinds": ["end", "notice", "inbound", "system", "call_end", "call-end"],
    "non_call_text_prefixes": ["a background task was stopped", "[inbound]", "inbound message", "call ended", "the call has ended"],
    "supervisor_recycle_skip_s": 15.0,
    "supervisor_recycle_path": "/dev/shm/iris-audio/supervisor_recycled.json",

    "status_path": "/dev/shm/iris-audio/status.json",
    "words_path": "/dev/shm/iris-audio/words.jsonl",
    "beats_path": "/dev/shm/iris-audio/beats.json",
    "alerts_dir": "/workspace/iris/alerts",
    "state_path": str(HERE / "state" / "pipe_watchdog.json"),
    "log_path": str(HERE / "logs" / "watchdog.log"),
    "receiver_log": str(HERE / "logs" / "receiver.log"),
    "stream_box_needle": "stream_box.py",
    "live_capture_dir": "/workspace/voice-monitor/live-capture",
    "search_index": "/home/box/sand-data/search-index.db",
    "voice_calls_dirs": [
        "/home/box/agent-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls",
        "/home/box/sand-data/agents/4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82/voice-calls",
    ],
    "closeout_run_dir": "/workspace/iris/jobs/closeout-buffer/run",
    "token_path": str(TOKEN_PATH),
}


def now_unix(clock=None):
    return float(clock()) if clock else time.time()


def iso(ts=None):
    t = datetime.fromtimestamp(ts if ts is not None else time.time(), TZ)
    return t.strftime("%Y-%m-%d %H:%M:%S MST")


def stamp_slug(ts=None):
    t = datetime.fromtimestamp(ts if ts is not None else time.time(), TZ)
    return t.strftime("%Y%m%d-%H%M%S")


def load_config(path: Path | None = None) -> dict:
    cfg = dict(DEFAULTS)
    p = Path(path or os.environ.get("IRIS_PIPE_WATCH_CONFIG") or DEFAULT_CONFIG)
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if v is not None})
        except (OSError, ValueError):
            pass
    # 2026-11-27 (call 7af6abd8): timing values (PC start, RED, start resend gap) come from the single
    # maintenance config, config/audio_pipe_maintenance.json. If it is missing or unreadable, the
    # values above (same numbers) stay in force. A bug in the maintenance module can never stop the watchdog.
    try:
        import pipe_maintenance  # noqa: E402
        maint = pipe_maintenance.load_maintenance()
        if maint:
            cfg.update(pipe_maintenance.timing_overlay(maint))
            cfg["_maintenance_loaded"] = True
    except Exception:
        pass
    return cfg


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def atomic_write(path: Path, obj, text=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = text if text is not None else (json.dumps(obj, indent=2, ensure_ascii=False) + "\n")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(raw, encoding="utf-8")
    tmp.replace(path)


def append_log(path: Path, line: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(line.rstrip() + "\n")


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def recognizer_alive(cfg, procs=None) -> bool:
    """True if stream_box.py (Nemotron live-pcm) appears to be running."""
    if procs is not None:
        return bool(procs.get("recognizer_alive"))
    needle = str(cfg.get("stream_box_needle") or "stream_box.py")
    me = str(os.getpid())
    proc = Path("/proc")
    if not proc.is_dir():
        return False
    for d in proc.iterdir():
        if not d.name.isdigit() or d.name == me:
            continue
        try:
            cmd = (d / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "ignore")
        except OSError:
            continue
        if needle in cmd and "live-pcm" in cmd:
            return True
        if needle in cmd:
            return True
    return False


def load_status(cfg) -> dict | None:
    return read_json(Path(cfg["status_path"]))


def packets_of(st) -> int:
    if not isinstance(st, dict):
        return 0
    try:
        return int(st.get("packets") or st.get("frames") or 0)
    except (TypeError, ValueError):
        return 0


def assess_pipe(cfg, st, now, last_packets, last_packet_ts, procs=None) -> dict:
    """Classify the pipe. Does not decide RED vs expected; that needs call-liveness."""
    # 2026-11-27 ~7:05 PM MST: also reads the pc_hosted_pull status file (browser capture page is now the source):
    # it has frames/t/reason instead of the old receiver's packets/written/paused.
    paused = bool(isinstance(st, dict) and (st.get("paused") or (st.get("fanout") or {}).get("paused")
                                            or str(st.get("reason") or "").startswith("paused")))
    clients = None
    if isinstance(st, dict) and isinstance(st.get("fanout"), dict):
        try:
            clients = int(st["fanout"].get("clients"))
        except (TypeError, ValueError):
            clients = None
    rec_ok = recognizer_alive(cfg, procs=procs)
    written = None
    if isinstance(st, dict):
        try:
            written = float(st.get("written") or st.get("t") or 0) or None
        except (TypeError, ValueError):
            written = None
    connected = bool(isinstance(st, dict) and st.get("connected"))
    pk = packets_of(st)
    status_age = None if written is None else (now - written)
    packet_age = None if last_packet_ts is None else (now - last_packet_ts)

    reasons = []
    kind = "ok"
    if paused:
        kind = "paused"
        reasons.append("Guest pause is on (not a drop)")
    elif st is None:
        kind = "no_status"
        reasons.append("status.json is missing")
    elif not connected:
        kind = "disconnected"
        reasons.append("receiver reports connected=false")
    elif status_age is not None and status_age > float(cfg["status_stale_seconds"]):
        kind = "status_stale"
        reasons.append(f"status.json not updated for {status_age:.0f}s")
    elif last_packet_ts is not None and pk == last_packets and packet_age is not None and packet_age > float(cfg["packet_stale_seconds"]):
        kind = "packets_stale"
        reasons.append(f"connected but no new packets for {packet_age:.0f}s")
    elif last_packet_ts is None and connected and pk == 0:
        # just connected, no packets yet — wait out packet_stale
        if status_age is not None and status_age > float(cfg["packet_stale_seconds"]):
            kind = "packets_stale"
            reasons.append("connected but no packets have arrived")

    if kind == "ok":
        if not rec_ok or clients == 0:
            kind = "recognizer_down"
            if not rec_ok:
                reasons.append("Nemotron recognizer process (stream_box.py) is not running")
            if clients == 0:
                reasons.append("fan-out client count is 0")

    words_warning = None
    if kind == "ok" and not paused:
        wp = Path(cfg["words_path"])
        try:
            wage = now - wp.stat().st_mtime
        except OSError:
            wage = None
        speech_expected = _speech_expected(cfg, now)
        if wage is not None and wage > float(cfg["words_stale_seconds"]) and speech_expected:
            words_warning = f"words.jsonl stale for {wage:.0f}s while packets are flowing and speech is expected"

    audio_ok = kind in ("ok",) and not paused
    # recognizer_down still has packets; audio path to the box is up, word path is not
    receiving = kind == "ok" or kind == "recognizer_down" or kind == "paused"
    if kind == "recognizer_down":
        receiving = True  # PCM is arriving; this is a word-path fault

    return {
        "kind": kind,
        "reasons": reasons,
        "paused": paused,
        "connected": connected,
        "packets": pk,
        "clients": clients,
        "recognizer_alive": rec_ok,
        "status_age_s": status_age,
        "packet_age_s": packet_age,
        "written": written,
        "words_warning": words_warning,
        "audio_ok": kind == "ok" or kind == "paused",
        "pcm_flowing": kind in ("ok", "recognizer_down"),
        "outage": kind in ("disconnected", "no_status", "status_stale", "packets_stale", "recognizer_down"),
    }


def _speech_expected(cfg, now) -> bool:
    """Soft hint: a recent beat marked speech, or a live call (speech is expected on a call)."""
    beats = read_json(Path(cfg.get("beats_path") or ""))
    if isinstance(beats, dict):
        rows = beats.get("beats") or beats.get("rows") or []
        # beats.json formats vary; accept a list of [t, level, speech, f0] or dicts
        cutoff = now - 3.0
        for b in rows[-90:]:
            if isinstance(b, (list, tuple)) and len(b) >= 3:
                t, speech = b[0], b[2]
                try:
                    if float(t) >= cutoff and speech:
                        return True
                except (TypeError, ValueError):
                    pass
            elif isinstance(b, dict) and b.get("speech"):
                try:
                    if float(b.get("t") or b.get("t_capture") or 0) >= cutoff:
                        return True
                except (TypeError, ValueError):
                    pass
    return False


def is_call_notice(cfg, entry_id=None, kind=None, text=None, thread=None) -> bool:
    """True for system/inbound notices and call-end records. They are never evidence that a call is live."""
    for v in (entry_id, thread):
        v = str(v or "").lower()
        if v and any(v.startswith(pfx) for pfx in cfg.get("non_call_entry_prefixes") or ()):
            return True
    if str(kind or "").lower() in (cfg.get("non_call_kinds") or ()):
        return True
    t = str(text or "").strip().lower()
    return bool(t) and any(t.startswith(pfx) for pfx in cfg.get("non_call_text_prefixes") or ())


def _recent_capture_end(cfg, now, since=None) -> dict | None:
    """Newest live-capture call-end record (kind 'end'). Counts only as a hangup, never as live evidence."""
    d = Path(cfg["live_capture_dir"])
    if not d.is_dir():
        return None
    window_start = since if since is not None else (now - 15 * 60)
    best = None
    for path in sorted(d.glob("day-*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:2]:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines[::-1][:400]:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if str(rec.get("kind") or "").lower() not in ("end", "call_end", "call-end"):
                continue
            ts = _parse_capture_time(rec, path)
            if ts is not None and ts >= window_start and (best is None or ts > best["at"]):
                best = {"source": "capture-end", "at": ts, "detail": f"{path.name} {rec.get('entry_id') or rec.get('kind')} (call end)"}
    return best


def _recent_live_capture(cfg, now) -> dict | None:
    d = Path(cfg["live_capture_dir"])
    if not d.is_dir():
        return None
    # Prefer today's file, then newest day-*.jsonl
    cands = sorted(d.glob("day-*.jsonl"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
    if not cands:
        return None
    cutoff = now - float(cfg["call_fresh_seconds"])
    best = None
    for path in cands[:2]:
        try:
            data = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in data.splitlines()[::-1]:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if is_call_notice(cfg, rec.get("entry_id"), rec.get("kind"), rec.get("text"), rec.get("thread")):
                continue
            if rec.get("kind") not in ("relay", "item") and "voice call" not in str(rec.get("speaker") or "").lower():
                # still accept captured_at/time if source looks like a voice relay
                if rec.get("kind") != "relay" and rec.get("role") not in ("user", "assistant"):
                    continue
            ts = _parse_capture_time(rec, path)
            if ts is None or ts < cutoff:
                # file is too old if even the last line is stale
                if ts is not None and ts < cutoff:
                    break
                continue
            # Prefer actual voice-call relays
            speaker = str(rec.get("speaker") or "")
            src = str(rec.get("source") or "")
            if "voice call" in speaker.lower() or rec.get("kind") == "relay" or "in_main_chat=0" in src:
                return {"source": "live-capture", "at": ts, "detail": f"{path.name} {rec.get('entry_id') or rec.get('kind')}"}
            if best is None:
                best = {"source": "live-capture", "at": ts, "detail": f"{path.name} {rec.get('entry_id') or rec.get('kind')}"}
        if best:
            return best
    return best


def _parse_capture_time(rec, path: Path) -> float | None:
    for key in ("captured_at", "time"):
        v = rec.get(key)
        if isinstance(v, (int, float)):
            # ms vs s
            return v / 1000.0 if v > 1e12 else float(v)
        if isinstance(v, str):
            for fmt in ("%Y-%m-%d %H:%M:%S MST", "%Y-%m-%d %H:%M:%S.%f MST"):
                try:
                    return datetime.strptime(v.strip(), fmt).replace(tzinfo=TZ).timestamp()
                except ValueError:
                    continue
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def _recent_search_index(cfg, now) -> dict | None:
    p = Path(cfg["search_index"])
    if not p.is_file():
        return None
    cutoff_ms = int((now - float(cfg["call_fresh_seconds"])) * 1000)
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=1.0)
        try:
            rows = con.execute(
                "SELECT timestamp_ms, entry_id, role, substr(body, 1, 160) FROM messages "
                "WHERE in_main_chat=0 AND timestamp_ms >= ? "
                "ORDER BY timestamp_ms DESC LIMIT 60",
                (cutoff_ms,),
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    row = next((r for r in rows if not is_call_notice(cfg, entry_id=r[1], text=r[3])), None)
    if not row:
        return None
    return {"source": "search-index", "at": row[0] / 1000.0, "detail": f"{row[2]} {row[1]}"}


def _unterminated_call_json(cfg, now) -> dict | None:
    cutoff = now - 3 * 3600
    best = None
    seen = set()
    for raw in cfg.get("voice_calls_dirs") or []:
        d = Path(raw)
        if not d.is_dir():
            continue
        try:
            files = list(d.glob("call-*.json"))
        except OSError:
            continue
        for f in files:
            if f.name in seen:
                continue
            seen.add(f.name)
            try:
                st = f.stat()
                if st.st_mtime < cutoff and st.st_mtime < now - 60:
                    continue
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if data.get("startedAtMs") and not data.get("endedAtMs"):
                ev = {"source": "voice-calls", "at": st.st_mtime, "detail": f"{f.name} has no end yet"}
                if best is None or ev["at"] > best["at"]:
                    best = ev
    return best


def _recent_hangup(cfg, now, since=None) -> dict | None:
    """Newest ended call JSON, if its end is recent (or after 'since')."""
    best = None
    seen = set()
    window_start = since if since is not None else (now - 15 * 60)
    for raw in cfg.get("voice_calls_dirs") or []:
        d = Path(raw)
        if not d.is_dir():
            continue
        try:
            files = list(d.glob("call-*.json"))
        except OSError:
            continue
        for f in files:
            if f.name in seen:
                continue
            seen.add(f.name)
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                ended = data.get("endedAtMs")
                if not ended:
                    continue
                ended_s = ended / 1000.0 if ended > 1e12 else float(ended)
            except (OSError, ValueError, TypeError):
                continue
            if ended_s >= window_start:
                ev = {"source": "hangup-json", "at": ended_s, "detail": f"{f.name} ended {iso(ended_s)}"}
                if best is None or ev["at"] > best["at"]:
                    best = ev
    return best


def _closeout_live(cfg) -> dict | None:
    rd = Path(cfg.get("closeout_run_dir") or "")
    if not rd.is_dir():
        return None
    for pf in rd.glob("*.pid"):
        try:
            pid = int(pf.read_text().strip())
        except (OSError, ValueError):
            continue
        if pid_alive(pid):
            return {"source": "closeout-buffer", "at": now_unix(), "detail": f"watcher pid {pid} alive ({pf.name})"}
    cur = rd / "current_call"
    if cur.is_file():
        try:
            c = cur.read_text().strip()[:8]
        except OSError:
            c = ""
        if c and (rd / f"{c}.pid").is_file():
            try:
                if pid_alive(int((rd / f"{c}.pid").read_text().strip())):
                    return {"source": "closeout-buffer", "at": now_unix(), "detail": f"current_call {c}"}
            except (OSError, ValueError):
                pass
    return None


def detect_live_call(cfg, now) -> dict:
    """Most reliable mid-call signal on the box: recent voice-monitor / search-index relays.

    The app voice-calls JSON is written at hangup, so it is a poor 'call is live' signal and
    a good 'call just ended' signal. closeout.py live_calls() is used as a backup.
    """
    evidence = []
    for fn in (_recent_live_capture, _recent_search_index, _unterminated_call_json):
        ev = fn(cfg, now)
        if ev:
            evidence.append(ev)
    ev = _closeout_live(cfg)
    if ev:
        evidence.append(ev)
    hangup = _recent_hangup(cfg, now)
    cend = _recent_capture_end(cfg, now)
    if cend and (hangup is None or cend["at"] > hangup["at"]):
        hangup = cend
    live = bool(evidence)
    # A hangup newer than all live evidence means the call has ended.
    if hangup and evidence:
        newest = max(e["at"] for e in evidence)
        if hangup["at"] >= newest:
            live = False
    elif hangup and not evidence:
        live = False
    return {
        "live": live,
        "evidence": evidence,
        "hangup": hangup,
        "summary": (evidence[0]["detail"] if live and evidence else (hangup["detail"] if hangup else "no live-call evidence")),
    }


def alerts_paths(cfg):
    root = Path(cfg["alerts_dir"])
    return {
        "root": root,
        "active": root / "active",
        "resolved": root / "resolved",
        "log": root / "alerts.log",
        "status": root / "status.json",
        "call_open": root / "call_open.txt",
        "call_open_last": root / "call_open_last.txt",
    }


def load_state(cfg) -> dict:
    st = read_json(Path(cfg["state_path"])) or {}
    st.setdefault("last_packets", None)
    st.setdefault("last_packet_ts", None)
    st.setdefault("outage_started_at", None)
    st.setdefault("outage_kind", None)
    st.setdefault("start_sent_at", None)
    st.setdefault("start_sent_nonce", None)
    st.setdefault("call_open_start_sent_at", None)
    st.setdefault("was_live", False)
    st.setdefault("active_alert", None)
    st.setdefault("notice_until", None)
    return st


def save_state(cfg, st):
    atomic_write(Path(cfg["state_path"]), st)


def active_status_doc(cfg, now, pipe, call, state, extra=None):
    alert = None
    if state.get("active_alert"):
        p = Path(state["active_alert"])
        alert = read_json(p)
    doc = {
        "updated": iso(now),
        "updated_unix": now,
        "enabled": bool(cfg.get("enabled")),
        "active_red": bool(alert and alert.get("active") and alert.get("severity") == "RED"),
        "alert_path": state.get("active_alert"),
        "severity": (alert or {}).get("severity"),
        "kind": (alert or {}).get("kind"),
        "opened_at": (alert or {}).get("opened_at"),
        "summary": (alert or {}).get("reason") or "",
        "pipe": pipe.get("kind") if pipe else None,
        "call_live": bool(call.get("live")) if call else False,
        "call_evidence": call.get("summary") if call else None,
        "routine_check": {
            "path": str(alerts_paths(cfg)["status"]),
            "condition": "active_red == true",
            "also": "any /workspace/iris/alerts/active/audio_pipe_*.json with active=true and severity=RED",
        },
    }
    # 2026-11-27 ~10:30 PM MST (audio supervisor, call 488d4e67): the supervisor writes its own RED alerts as
    # alerts/active/audio_pipe_sup_*.json. Surface them here too so the routine's active_red check sees them.
    try:
        sup = []
        for f in sorted((alerts_paths(cfg)["active"]).glob("audio_pipe_sup_*.json")):
            a = read_json(f) or {}
            if a.get("active") and a.get("severity") == "RED":
                sup.append({"path": str(f), "opened_at": a.get("opened_at"), "summary": a.get("reason")})
        doc["supervisor_red"] = sup
        if sup and not doc["active_red"]:
            doc.update(active_red=True, alert_path=sup[0]["path"], severity="RED", kind="audio_supervisor",
                       opened_at=sup[0]["opened_at"], summary=sup[0]["summary"] or "")
    except Exception:
        pass
    # 2026-11-28 5:03 PM MST (call 5221603d): box-keepalive writes shadow-pipeline stale
    # alerts as alerts/active/shadow_pipeline_stale_*.json. Surface them on status.json so
    # the flag is visible after this watchdog rewrite. Do NOT set active_red: that trips
    # the audio-pipe routine and the llama audio_guard, which are for an audio drop.
    try:
        sh = []
        for f in sorted((alerts_paths(cfg)["active"]).glob("shadow_pipeline_stale_*.json")):
            a = read_json(f) or {}
            if a.get("active") and a.get("severity") == "RED":
                sh.append({"path": str(f), "opened_at": a.get("opened_at"), "summary": a.get("reason")})
        doc["shadow_pipeline_red"] = sh
    except Exception:
        doc.setdefault("shadow_pipeline_red", [])
    if extra:
        doc.update(extra)
    return doc


def write_status(cfg, now, pipe, call, state, extra=None):
    atomic_write(alerts_paths(cfg)["status"], active_status_doc(cfg, now, pipe, call, state, extra))


def write_call_open(cfg, text):
    p = alerts_paths(cfg)["call_open"]
    atomic_write(p, None, text if text.endswith("\n") else text + "\n")



def classify_outage(cfg, pipe=None, lookup=False, receiver_log_text=None, sealed_url="__omit__", helper_status="__omit__"):
    """Read-only diagnosis of why the pipe is down. Never claims that the PC is offline.

    Distinguished cases (first match wins):
      pc_reachable_sender_down — helper recently reported running=false
      tunnel_502               — receiver.log has HTTP 502 after the last CONNECTED
      no_sealed_url            — latest_url is None (PC sender not publishing)
      unknown                  — fall back to the pipe's own reasons, with no offline claim

    Network lookups (latest_url, helper status, receiver.log file) run only when lookup=True,
    so unit tests stay offline. Tests pass hooks explicitly.
    """
    hooks = (cfg or {}).get("_outage_hooks") or {}
    if receiver_log_text is None:
        receiver_log_text = hooks.get("receiver_log_text")
    if sealed_url == "__omit__":
        sealed_url = hooks["sealed_url"] if "sealed_url" in hooks else "__omit__"
    if helper_status == "__omit__":
        helper_status = hooks["helper_status"] if "helper_status" in hooks else "__omit__"

    if lookup and helper_status == "__omit__":
        try:
            token = _token(cfg)
            helper_status = pipe_control.latest_helper_status(token, timeout=4, since="10m") if token else None
        except Exception:
            helper_status = None
    if lookup and sealed_url == "__omit__":
        try:
            import af_common  # noqa: WPS433
            token = _token(cfg)
            sealed_url = af_common.latest_url(token) if token else None
        except Exception:
            sealed_url = None
    if lookup and receiver_log_text is None:
        logp = Path(cfg.get("receiver_log") or "")
        try:
            receiver_log_text = logp.read_text(encoding="utf-8", errors="replace") if logp.is_file() else ""
        except OSError:
            receiver_log_text = ""

    if isinstance(helper_status, dict) and helper_status.get("running") is False:
        return {
            "code": "pc_reachable_sender_down",
            "text": "PC reachable but sender down",
        }

    # Lines after the last CONNECTED are the current outage; otherwise use the tail.
    log_lines = [ln.strip() for ln in (receiver_log_text or "").splitlines() if ln.strip()]
    after = []
    for ln in reversed(log_lines):
        if " | CONNECTED" in ln or ln.rstrip().endswith("CONNECTED"):
            break
        after.append(ln)
    after.reverse()
    scan = after or log_lines[-8:]
    for ln in reversed(scan):
        if "502" in ln or "InvalidStatus" in ln:
            return {
                "code": "tunnel_502",
                "text": "tunnel 502 (tunnel answered but the audio door is not serving)",
            }

    if sealed_url is None:
        return {
            "code": "no_sealed_url",
            "text": "no sealed URL (PC sender not publishing)",
        }

    reasons = (pipe or {}).get("reasons") or []
    text = "; ".join(reasons) if reasons else "pipe down; cause not classified"
    # Belt and braces: never let an offline claim through from reasons.
    lowered = text.lower()
    if "pc offline" in lowered or "pc is offline" in lowered:
        text = "pipe down; cause not classified"
    return {"code": "unknown", "text": text}


def raise_red(cfg, now, pipe, call, state, duration_so_far, lookup_outage=False):
    paths = alerts_paths(cfg)
    paths["active"].mkdir(parents=True, exist_ok=True)
    slug = stamp_slug(now)
    dest = paths["active"] / f"audio_pipe_{slug}.json"
    diag = classify_outage(cfg, pipe, lookup=lookup_outage)
    alert = {
        "id": f"audio_pipe_{slug}",
        "severity": "RED",
        "kind": "audio_pipe_drop",
        "flag": "red-flag-failure",
        "active": True,
        "opened_at": iso(now),
        "opened_unix": now,
        "call_live": True,
        "call_evidence": call.get("summary"),
        "pipe_kind": pipe.get("kind"),
        "reasons": pipe.get("reasons"),
        "outage_started_at": iso(state.get("outage_started_at") or now),
        "outage_started_unix": state.get("outage_started_at") or now,
        "silence_s": round(duration_so_far, 1),
        "diagnosis": diag,
        "reason": (
            f"Audio pipe {pipe.get('kind')} while a voice call was active; "
            f"no audio for {duration_so_far:.0f}s after the drop. "
            f"This is a perception-window break, not a quiet log line. "
            f"Diagnosed case: {diag['text']}. "
            f"Call evidence: {call.get('summary')}."
        ),
        "resolved_at": None,
        "duration_s": None,
        "paths": {
            "status": str(paths["status"]),
            "call_open": str(paths["call_open"]),
            "this": str(dest),
        },
    }
    atomic_write(dest, alert)
    append_log(
        paths["log"],
        json.dumps(
            {"at": iso(now), "event": "RED", "id": alert["id"], "path": str(dest), "reason": alert["reason"]},
            ensure_ascii=False,
        ),
    )
    notice = (
        f"RED FLAG: the audio pipe from Drayden's PC dropped at {alert['opened_at']} "
        f"while a voice call was active ({alert['reason']})\n"
        f"Active alert: {dest}\n"
        f"Machine status: {paths['status']}  (routine: active_red == true)\n"
        f"Diagnosed case: {diag['text']} (code {diag['code']}). "
        f"This is not a claim that the PC is offline.\n"
        f"Standing limit: a powered-off PC cannot be started remotely. "
        f"The box sends a sealed 'start' to the PC helper so the sender can come back without a manual step.\n"
    )
    write_call_open(cfg, notice)
    state["active_alert"] = str(dest)
    state["notice_until"] = now + float(cfg["notice_hold_seconds"])
    write_status(cfg, now, pipe, call, state)
    return dest, alert


def resolve_alert(cfg, now, pipe, call, state, how="audio resumed"):
    path = Path(state["active_alert"]) if state.get("active_alert") else None
    if not path:
        return None
    alert = read_json(path) or {}
    started = float(alert.get("outage_started_unix") or alert.get("opened_unix") or now)
    duration = max(0.0, now - started)
    alert["active"] = False
    alert["resolved_at"] = iso(now)
    alert["resolved_unix"] = now
    alert["duration_s"] = round(duration, 1)
    alert["resolved_how"] = how
    dest_dir = alerts_paths(cfg)["resolved"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / path.name
    atomic_write(dest, alert)
    try:
        if path.exists() and path.resolve() != dest.resolve():
            path.unlink()
    except OSError:
        pass
    append_log(
        alerts_paths(cfg)["log"],
        json.dumps(
            {"at": iso(now), "event": "RESOLVED", "id": alert.get("id"), "path": str(dest),
             "duration_s": alert["duration_s"], "how": how},
            ensure_ascii=False,
        ),
    )
    notice = (
        f"RESOLVED: audio pipe was down from {alert.get('outage_started_at') or alert.get('opened_at')} "
        f"to {alert['resolved_at']} ({alert['duration_s']:.0f}s) during a live call. {how}.\n"
        f"Record: {dest}\n"
        f"This notice is kept for the next call open, then cleared after a short hold.\n"
    )
    write_call_open(cfg, notice)
    # keep a copy as last
    try:
        shutil.copyfile(alerts_paths(cfg)["call_open"], alerts_paths(cfg)["call_open_last"])
    except OSError:
        pass
    state["active_alert"] = None
    state["notice_until"] = now + float(cfg["notice_hold_seconds"])
    write_status(cfg, now, pipe, call, state, extra={"last_resolved": str(dest), "last_duration_s": alert["duration_s"]})
    return dest


def maybe_clear_notice(cfg, now, pipe, call, state):
    p = alerts_paths(cfg)["call_open"]
    until = state.get("notice_until")
    if not p.exists():
        return
    if state.get("active_alert"):
        return
    if until is not None and now < float(until):
        return
    if call.get("live") and pipe.get("pcm_flowing"):
        try:
            p.unlink()
        except OSError:
            pass
        state["notice_until"] = None


def send_start(cfg, state, now, reason, publisher=None):
    """Publish a sealed start command. publisher is a hook for tests (no network)."""
    last = state.get("start_sent_at")
    if last is not None and (now - float(last)) < float(cfg["control_min_interval_seconds"]):
        return {"skipped": "min_interval"}
    # 2026-11-27 11:41 PM: if the supervisor just recycled a silent pull, do not also send start
    # (at 23:21 tonight the watchdog start won the min-interval and the supervisor never recycled).
    rec = read_json(Path(cfg.get("supervisor_recycle_path") or "/dev/shm/iris-audio/supervisor_recycled.json"))
    if isinstance(rec, dict) and rec.get("at") is not None:
        try:
            if now - float(rec["at"]) < float(cfg.get("supervisor_recycle_skip_s") or 15.0):
                return {"skipped": "supervisor_recycled"}
        except (TypeError, ValueError):
            pass
    if not cfg.get("control_enabled"):
        state["start_sent_at"] = now
        return {"skipped": "control_disabled"}
    payload = pipe_control.cmd_payload("start", src="box-watchdog")
    if publisher is not None:
        publisher(payload)
    else:
        token = _token(cfg)
        if not token:
            return {"error": "no_token"}
        try:
            pipe_control.publish(token, payload, timeout=8)
        except Exception as e:
            append_watch_log(cfg, now, f"start-command publish failed: {type(e).__name__}")
            return {"error": type(e).__name__}
    state["start_sent_at"] = now
    state["start_sent_nonce"] = payload.get("nonce")
    append_watch_log(cfg, now, f"sent sealed start command ({reason})")
    return {"sent": True, "reason": reason, "nonce": payload.get("nonce")}


def _token(cfg):
    p = Path(cfg.get("token_path") or TOKEN_PATH)
    try:
        t = p.read_text().strip()
    except OSError:
        return None
    return t if len(t) >= 32 else None


def append_watch_log(cfg, now, msg):
    append_log(Path(cfg["log_path"]), f"{iso(now)} | {msg}")


def tick(cfg, state, now=None, clock=None, procs=None, publisher=None, lookup_outage=False) -> dict:
    now = now if now is not None else now_unix(clock)
    if not cfg.get("enabled", True):
        write_status(cfg, now, {"kind": "disabled"}, {"live": False, "summary": "watchdog disabled"}, state)
        return {"action": "disabled"}

    st = load_status(cfg)
    pk = packets_of(st)
    if state.get("last_packets") is None or pk != state.get("last_packets"):
        if st is not None and (st.get("connected") or pk > (state.get("last_packets") or 0)):
            state["last_packet_ts"] = now if pk != state.get("last_packets") else state.get("last_packet_ts")
        if pk != state.get("last_packets"):
            # first observation of a packet count: if packets already exist and connected, treat as fresh
            if state.get("last_packets") is None and st and st.get("connected"):
                state["last_packet_ts"] = now
            elif pk > (state.get("last_packets") or 0):
                state["last_packet_ts"] = now
        state["last_packets"] = pk

    pipe = assess_pipe(cfg, st, now, state.get("last_packets"), state.get("last_packet_ts"), procs=procs)
    call = detect_live_call(cfg, now)
    result = {"pipe": pipe, "call": call, "action": "ok"}

    # Call-open auto-start: rising edge of a live call, or first sighting with no audio.
    if call["live"] and not state.get("was_live"):
        if not pipe.get("pcm_flowing") and not pipe.get("paused"):
            send_start(cfg, state, now, "call-open auto-start (pipe not receiving)", publisher=publisher)
            result["action"] = "call_open_start"
            state["call_open_start_sent_at"] = now
        else:
            result["action"] = "call_open_audio_ok"
        append_watch_log(cfg, now, f"call looks live ({call['summary']}); pipe={pipe['kind']}")
    if call["live"]:
        state["live_fell_at"] = None
        if not state.get("was_live"):
            pass  # rising edge handled above
        state["was_live"] = True
    elif state.get("was_live"):
        # Falling edge is debounced (30 s default, call 36357d6c 11:41 PM): a 6 s flap at 22:42:44
        # tonight sent call_end and took IrisCapture to idle during a still-live call.
        if state.get("live_fell_at") is None:
            state["live_fell_at"] = now
            append_watch_log(cfg, now, "call looks not live; waiting for call_end debounce")
        if now - float(state["live_fell_at"]) >= float(cfg.get("call_end_debounce_seconds") or 30.0):
            if cfg.get("control_enabled"):
                try:
                    payload = pipe_control.cmd_payload("call_end", src="box-watchdog")
                    if publisher is not None:
                        publisher(payload)
                        append_watch_log(cfg, now, "sent sealed call_end (call no longer live after debounce)")
                    else:
                        tk = _token(cfg)
                        if tk:
                            pipe_control.publish(tk, payload, timeout=8)
                            append_watch_log(cfg, now, "sent sealed call_end (call no longer live after debounce)")
                except Exception as e:
                    append_watch_log(cfg, now, f"call_end publish failed: {type(e).__name__}")
            state["was_live"] = False
            state["live_fell_at"] = None
        # else: keep was_live so a return to live cancels the pending call_end

    # Soft warning: words stale
    if pipe.get("words_warning"):
        append_watch_log(cfg, now, "WARNING: " + pipe["words_warning"])
        result["warning"] = pipe["words_warning"]

    outage = pipe["outage"] and not pipe.get("paused")
    if not outage:
        # healthy (or paused): close any outage timer; resolve RED if audio/words recovered as appropriate
        if pipe.get("kind") == "ok" or (pipe.get("pcm_flowing") and state.get("outage_kind") != "recognizer_down"):
            if state.get("active_alert") and pipe.get("kind") == "ok":
                resolve_alert(cfg, now, pipe, call, state, how="audio resumed")
                result["action"] = "resolved"
            elif state.get("active_alert") and pipe.get("pcm_flowing") and state.get("outage_kind") in (
                "disconnected", "no_status", "status_stale", "packets_stale",
            ):
                resolve_alert(cfg, now, pipe, call, state, how="audio resumed")
                result["action"] = "resolved"
            state["outage_started_at"] = None
            state["outage_kind"] = None
        elif pipe.get("kind") == "paused":
            if state.get("outage_started_at") and not state.get("active_alert"):
                append_watch_log(cfg, now, "outage cleared: Guest pause is on")
            state["outage_started_at"] = None
            state["outage_kind"] = None
        maybe_clear_notice(cfg, now, pipe, call, state)
        write_status(cfg, now, pipe, call, state)
        save_state(cfg, state)
        return result

    # Outage path
    if state.get("outage_started_at") is None:
        # If we arrived already mid-outage, backdate to status.written when it is credible.
        started = now
        if pipe.get("written"):
            age = now - float(pipe["written"])
            if age > 2:
                started = float(pipe["written"])
        state["outage_started_at"] = started
        state["outage_kind"] = pipe["kind"]
        append_watch_log(
            cfg, now,
            f"outage start ({pipe['kind']}): {'; '.join(pipe['reasons'])}; "
            f"call_live={call['live']} ({call['summary']})",
        )

    silence = now - float(state["outage_started_at"])
    result["silence_s"] = silence

    # Expected disconnect: no live call (hangup, or PC off after hangup)
    if not call["live"]:
        if state.get("active_alert"):
            # Keep the existing RED for the next call open; do not invent a new one.
            write_status(cfg, now, pipe, call, state)
            result["action"] = "red_held_after_call"
        else:
            append_watch_log(
                cfg, now,
                f"expected disconnect ({pipe['kind']}) after {silence:.0f}s; no active call"
                + (f"; {call['hangup']['detail']}" if call.get("hangup") else ""),
            )
            result["action"] = "expected_disconnect"
        # If a hangup landed, clear the outage timer so we don't later RED this hangup.
        if call.get("hangup"):
            state["outage_started_at"] = None
            state["outage_kind"] = None
        write_status(cfg, now, pipe, call, state)
        save_state(cfg, state)
        return result

    # Live call + outage: recovery sequence
    if silence >= float(cfg["restart_after_seconds"]) and not state.get("active_alert"):
        sent = send_start(cfg, state, now, f"no audio for {silence:.0f}s during live call", publisher=publisher)
        result["start"] = sent
        if sent.get("sent"):
            result["action"] = "start_sent"

    elif state.get("active_alert") and now - float(state.get("start_sent_at") or 0) >= 600.0:
        # 2026-11-27 8:2x PM: after RED the old code stopped nudging the PC for good. If the PC helper was down at call
        # start it never learned about the call. Keep nudging (one sealed start every 10 min) while the call is live.
        sent = send_start(cfg, state, now, f"still no audio after RED ({silence:.0f}s)", publisher=publisher)
        result["start"] = sent

    if silence >= float(cfg["grace_seconds"]):
        if not state.get("active_alert"):
            dest, alert = raise_red(cfg, now, pipe, call, state, silence, lookup_outage=lookup_outage)
            result["action"] = "RED"
            result["alert_path"] = str(dest)
            append_watch_log(cfg, now, f"RED {alert['id']}: {alert['reason']}")
        else:
            result["action"] = "red_active"
            write_status(cfg, now, pipe, call, state)
    else:
        write_status(cfg, now, pipe, call, state)

    save_state(cfg, state)
    return result



def _box_keepalive_tick():
    """Start missing Iris daemons; respects stop files. Does not touch pull/recognizer."""
    try:
        path = Path("/workspace/iris/jobs/box-keepalive/ensure_daemons.py")
        if not path.is_file():
            return
        env = dict(os.environ)
        env["BOX_KEEPALIVE_SOURCE"] = "pipe-watchdog"
        subprocess.Popen([sys.executable, "-B", str(path), "once"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True, env=env)
    except Exception:
        pass


def run_loop(cfg, stop=None):
    state = load_state(cfg)
    append_watch_log(cfg, time.time(), f"watchdog start enabled={cfg.get('enabled')} poll={cfg.get('poll_seconds')}s")
    while True:
        if stop is not None and Path(stop).exists():
            append_watch_log(cfg, time.time(), "stop file seen; exiting")
            break
        try:
            tick(cfg, state, lookup_outage=True)
        except Exception as e:
            append_watch_log(cfg, time.time(), f"tick error: {type(e).__name__}: {e}")
        _box_keepalive_tick()
        time.sleep(float(cfg.get("poll_seconds") or 2))


def cmd_status(cfg):
    state = load_state(cfg)
    paths = alerts_paths(cfg)
    doc = read_json(paths["status"])
    if doc is None:
        now = time.time()
        st = load_status(cfg)
        pipe = assess_pipe(cfg, st, now, state.get("last_packets"), state.get("last_packet_ts"))
        call = detect_live_call(cfg, now)
        doc = active_status_doc(cfg, now, pipe, call, state)
    print(json.dumps(doc, indent=2, ensure_ascii=False))
    return 0


def cmd_ack(cfg):
    state = load_state(cfg)
    now = time.time()
    if state.get("active_alert"):
        print("REFUSED: a RED alert is still active; ack only clears the call-open notice after it is resolved.")
        return 2
    p = alerts_paths(cfg)["call_open"]
    if p.exists():
        try:
            shutil.copyfile(p, alerts_paths(cfg)["call_open_last"])
            p.unlink()
        except OSError as e:
            print(f"could not clear notice: {e}")
            return 1
    state["notice_until"] = None
    save_state(cfg, state)
    print("cleared call_open.txt")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "once", "status", "ack", "maint"])
    ap.add_argument("--config", default=None)
    ap.add_argument("--stop-file", default=str(HERE / "state" / "WATCHDOG_STOP"))
    args = ap.parse_args(argv)
    cfg = load_config(Path(args.config) if args.config else None)
    if args.cmd == "run":
        run_loop(cfg, stop=args.stop_file)
        return 0
    if args.cmd == "once":
        state = load_state(cfg)
        result = tick(cfg, state, lookup_outage=True)
        # tick already saved state
        print(json.dumps({"action": result.get("action"), "pipe": result.get("pipe", {}).get("kind"),
                          "call_live": result.get("call", {}).get("live"),
                          "silence_s": result.get("silence_s"),
                          "alert_path": result.get("alert_path"),
                          "warning": result.get("warning")}, indent=2, default=str))
        return 0
    if args.cmd == "status":
        return cmd_status(cfg)
    if args.cmd == "ack":
        return cmd_ack(cfg)
    if args.cmd == "maint":
        import pipe_maintenance
        print(f"watchdog timing in force: PC start {cfg['restart_after_seconds']} s, RED {cfg['grace_seconds']} s, "
              f"start resend gap {cfg['control_min_interval_seconds']} s; maintenance config loaded: {bool(cfg.get('_maintenance_loaded'))}")
        return pipe_maintenance.main(["status"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
